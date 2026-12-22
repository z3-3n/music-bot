"""«اكتشف الأغنية 🎵» (R71): زينا ينزل بداية أغنية معروفة (بصمة 20 ثانية بس) والأعضاء يكتبوا اسم الأغنية.

- الأغنية من data/songs.json (أغاني معروفة ومؤكدة). المقطع: يوتيوب ← ساوندكلاود (نفس تحميل الأغاني)،
  وبعدها ffmpeg يقص أول CLIP_SECONDS ثانية بس. المقاطع تنحفظ (downloads/song_clips) عشان المرة الجاية تكون فورية.
- تلميحات كل 40 ثانية: المغني ← أول كلمة من الأغنية وعدد حروفها ← بعدها تنكشف.
- أول واحد يكتب اسم الأغنية صح يفوز: 3 نقاط قبل أي تلميح، 2 بعد تلميح المغني، 1 بعد الثاني (تنحسب بنجوم القروب).
- اللي يكتب المغني بس: زينا يقول «المغني صح! بس وش اسم الأغنية؟» مرة وحدة بالجولة (ما يزعج).
- الرسائل الغلط تكمل عادي لزينا.
"""
from __future__ import annotations

import array
import asyncio
import hashlib
import json
import logging
import math
import os
import random
import sys
from collections import deque
from functools import lru_cache
from pathlib import Path

from zina.social.events import core
from zina.social.events.guess import normalize

log = logging.getLogger("zina.social.events")

KIND = "song"
TITLE = "اكتشف الأغنية 🎵"
HINT_SECONDS = 40
CLIP_SECONDS = 20
FETCH_TIMEOUT = 90
CLIP_FORMAT = "bestaudio[abr<=96]/bestaudio/best"   # R79: 20 ثانية ما تحتاج جودة عالية ← تحميل أخف وأسرع
TRIES = 3                                         # لو أغنية ما نزلت، نجرب غيرها
# R79: بداية الموسيقى نفسها (مو عصافير/ريح/سكوت): نحلل أول SCAN_SECONDS ثانية بنوافذ ربع ثانية
SCAN_SECONDS = 75
SCAN_RATE = 8000
WINDOW = 0.25
MAX_INTRO = 55                                    # أكثر من كذا = غالباً التحليل غلط ← من البداية
CLIP_VERSION = "v2"                               # تغيّرت طريقة القص ← مقاطع جديدة
WARM_DELAY = 180                                  # بعد تشغيل نايا بـ3 دقايق نبدأ نجهز المقاطع بالخلفية
WARM_GAP = 20                                     # بين كل أغنية وأغنية (ما نضغط السيرفر/يوتيوب)
_WARM: dict = {"task": None}
PATH = Path(__file__).resolve().parents[1] / "data" / "songs.json"
_USED: dict[int, deque] = {}
_BUSY: set[int] = set()                           # قروب يجهّز مقطع دحين (ما نبدأ ثنتين)


@lru_cache(maxsize=1)
def songs() -> tuple[dict, ...]:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        return tuple(s for s in data.get("songs", []) if s.get("name") and s.get("aliases") and s.get("query"))
    except (OSError, ValueError):
        return ()


def _contains(text: str, names) -> bool:
    message = f" {normalize(text)} "
    if len(message.split()) > 8:
        return False
    return any(f" {normalize(name)} " in message for name in names if normalize(name))


def matches(text: str, song: dict) -> bool:
    return _contains(text, song["aliases"])


def artist_only(text: str, song: dict) -> bool:
    return not matches(text, song) and _contains(text, song.get("artist_aliases") or (song.get("artist", ""),))


def pick(chat_id: int, rng=random, exclude: set[str] | None = None) -> dict:
    used = _USED.setdefault(chat_id, deque(maxlen=max(1, len(songs()) - 5)))
    exclude = exclude or set()
    pool = [s for s in songs() if s["name"] not in used and s["name"] not in exclude] \
        or [s for s in songs() if s["name"] not in exclude] or list(songs())
    ready = [s for s in pool if is_cached(s)]      # R79: المقطع جاهز ← يطلع على طول بدون تحميل
    choice = rng.choice(ready or pool)
    used.append(choice["name"])
    return choice


def first_word_hint(song: dict) -> str:
    words = song["name"].split()
    first = words[0]
    rest = len("".join(words[1:]))
    tail = f" + {len(words) - 1} كلمة ({rest} حرف)" if len(words) > 1 else ""
    return f"أول كلمة «{first}»{tail}" if len(words) > 1 else f"كلمة وحدة من {len(first)} حروف وتبدأ بـ«{first[0]}»"


# ── المقطع ──
def clips_dir() -> Path:
    from zina.music import engine

    return engine.DOWNLOADS_DIR / "song_clips"


def _cache_path(song: dict) -> Path:
    key = hashlib.sha1(f"{song['query']}|{song.get('start', 'auto')}|{CLIP_SECONDS}|{CLIP_VERSION}"
                       .encode()).hexdigest()[:16]
    return clips_dir() / f"{key}.ogg"


def is_cached(song: dict) -> bool:
    try:
        path = _cache_path(song)
        return path.exists() and path.stat().st_size > 0
    except OSError:
        return False


def window_levels(pcm: bytes, rate: int = SCAN_RATE, window: float = WINDOW) -> list[float]:
    """قوة الصوت (RMS) لكل ربع ثانية من PCM s16le أحادي."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    size = max(1, int(rate * window))
    levels = []
    for start in range(0, len(samples) - size + 1, size):
        chunk = samples[start:start + size]
        levels.append(math.sqrt(sum(x * x for x in chunk) / size))
    return levels


def detect_music_start(levels: list[float], window: float = WINDOW) -> float:
    """أول مكان تبدأ فيه الموسيقى بقوة (ثانيتين متواصلة قريبة من مستوى الأغنية).

    العصافير والريح والسكوت أضعف بكثير من الألحان والإيقاع، فنتخطاها. يرجّع 0 لو ما وضح شي.
    """
    need = max(2, int(round(2.0 / window)))
    if len(levels) < need:
        return 0.0
    ref = sorted(levels)[int(len(levels) * 0.85)]
    if ref < 300:                                  # كلها هادية/سكوت ← ما نعرف، من البداية
        return 0.0
    threshold = ref * 0.45
    for index in range(len(levels) - need + 1):
        if levels[index] >= threshold and sum(1 for level in levels[index:index + need] if level >= threshold) >= need - 1:
            start = max(0.0, index * window - 0.3)
            return start if start <= MAX_INTRO else 0.0
    return 0.0


async def find_music_start(source: str, base: float = 0.0) -> float:
    """ffmpeg يفك أول SCAN_SECONDS ثانية ← وين تبدأ الموسيقى (بالثواني من بداية الملف)."""
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, base):.2f}", "-t", str(SCAN_SECONDS),
        "-i", source, "-vn", "-ac", "1", "-ar", str(SCAN_RATE), "-f", "s16le", "pipe:1",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, _err = await process.communicate()
    if process.returncode != 0 or not out:
        return base
    levels = await asyncio.to_thread(window_levels, out)
    return base + detect_music_start(levels)


def _in_use(path: str) -> bool:
    from zina.music import engine

    target = os.path.abspath(path)
    for state in list(engine.STATES.values()):
        for track in [state.current, *state.queue]:
            if track is not None and track.path and os.path.abspath(track.path) == target:
                return True
    return False


async def cut(source: str, start: float = 0, seconds: int = CLIP_SECONDS) -> bytes:
    """ffmpeg: من start لمدة seconds ← ogg/opus (بصمة تلجرام)، مع دخول ناعم (بدون طقة)."""
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, float(start)):.2f}", "-t", str(seconds),
        "-i", source, "-vn", "-af", "afade=t=in:d=0.4", "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "48k",
        "-f", "ogg", "pipe:1",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate()
    if process.returncode != 0 or not out:
        raise RuntimeError((err or b"").decode(errors="ignore")[:200] or "ffmpeg failed")
    return out


async def fetch_clip(song: dict, background: bool = False) -> bytes | None:
    """أول 20 ثانية من الأغنية (من الكاش لو موجودة)."""
    cache = _cache_path(song)
    if cache.exists() and cache.stat().st_size > 0:
        return cache.read_bytes()
    from zina.music import engine

    path = ""
    try:
        # R82: التجهيز بالخلفية بخيط خاص فيه؛ ولعبة يطلبها عضو بخيوط الموسيقى (قبل: الكل يتزاحم بنفس الخيوط)
        run = engine.run_background if background else engine.run_music
        _info, path = await asyncio.wait_for(
            run(engine.ytdl_download, song["query"], song["query"], audio_format=CLIP_FORMAT),
            FETCH_TIMEOUT)
        start = song.get("start")
        if start is None:                          # R79: بداية الموسيقى نفسها (مو العصافير/الريح)
            try:
                start = await find_music_start(path)
            except Exception as exc:  # noqa: BLE001
                log.info("🎵 تحليل بداية «%s» فشل: %s", song["name"], exc)
                start = 0
        clip = await cut(path, start)
    except Exception as exc:  # noqa: BLE001
        log.info("🎵 مقطع «%s» ما نزل: %s", song["name"], str(exc)[:200])
        return None
    finally:
        if path and os.path.exists(path) and not _in_use(path):
            try:
                os.remove(path)                    # الأغنية كاملة ما نحتاجها (المقطع يكفي)
            except OSError:
                pass
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(clip)
    except OSError:
        pass
    return clip


def schedule_warmup(delay: float = WARM_DELAY) -> None:
    """R79: يجهّز مقاطع كل الأغاني بالخلفية (وحدة وحدة) عشان اللعبة تطلع على طول بدل ما تنتظر التحميل."""
    task = _WARM.get("task")
    if task is not None and not task.done():
        return
    if os.getenv("SOCIAL_SONG_WARMUP", "1").strip().lower() in {"0", "false", "no", "off"}:
        return
    _WARM["task"] = asyncio.create_task(_warm(delay), name="song-clips-warmup")


async def _warm(delay: float) -> None:
    import shutil

    await asyncio.sleep(delay)
    if not shutil.which("ffmpeg"):
        return
    pending = [s for s in songs() if not is_cached(s)]
    random.shuffle(pending)
    done = 0
    from zina.music import engine

    for item in pending:
        while engine.music_busy():                 # R82: فيه عضو ينتظر أغنية ← التجهيز بالخلفية يوقف لين تخلص
            await asyncio.sleep(5)
        if is_cached(item):
            continue
        try:
            if await fetch_clip(item, background=True):
                done += 1
        except Exception:  # noqa: BLE001
            log.debug("🎵 تجهيز مقطع فشل", exc_info=True)
        await asyncio.sleep(WARM_GAP)
    if pending:
        log.info("🎵 جهزت %s مقطع لـ«اكتشف الأغنية» (من %s)", done, len(pending))


async def send_clip(chat_id: int, clip: bytes, caption: str) -> int:
    """زينا يرسل المقطع بصمة. يرجّع رقم الرسالة (0 لو فشل)."""
    from aiogram.types import BufferedInputFile

    from zina.social import service

    if service.BOT is None:
        return 0
    try:
        message = await service.BOT.send_voice(chat_id, BufferedInputFile(clip, "song.ogg"),
                                               caption=caption, duration=CLIP_SECONDS)
        return int(message.message_id)
    except Exception as exc:  # noqa: BLE001
        log.info("🎵 زينا ما قدر يرسل المقطع في %s: %s", chat_id, exc)
        return 0


CARD = ("🎵 <b>اكتشف الأغنية</b>\nاسمعوا البداية واكتبوا اسم الأغنية بالشات — "
        "كل ما بدري جاوبت أخذت نقاط أكثر (3 ← 1)")


async def start(chat_id: int, started_by: int = 0, song: dict | None = None) -> core.Event | None:
    if chat_id in _BUSY or not songs():
        return None
    _BUSY.add(chat_id)
    try:
        waiting = await core.send(chat_id, "🎵 لحظة أجهّز لكم المقطع…")
        tried: set[str] = set()
        clip = None
        for _ in range(1 if song else TRIES):
            song = song or pick(chat_id, exclude=tried)
            tried.add(song["name"])
            clip = await fetch_clip(song)
            if clip:
                break
            song = None
        if not clip or core.running(chat_id):
            if waiting:
                await core.edit(core.Event(KIND, chat_id, card_id=waiting), "🎵 ما قدرت أجيب مقطع دحين 😑 جربوا بعد شوي")
            return None
        ev = core.Event(KIND, chat_id, started_by, data={"song": song, "hint": 0, "artist_hinted": False})
        ev.card_id = await send_clip(chat_id, clip, CARD)
        if waiting:
            await _delete(chat_id, waiting)
        if not ev.card_id:
            return None
        return core.begin(ev, timeline)
    finally:
        _BUSY.discard(chat_id)


async def _delete(chat_id: int, message_id: int) -> None:
    from zina.social import service

    try:
        await service.BOT.delete_message(chat_id, message_id)
    except Exception:  # noqa: BLE001
        pass


async def timeline(ev: core.Event) -> None:
    core.comment(ev.chat_id, "الفعالية: «اكتشف الأغنية» — زينا نزّل بداية أغنية وأول واحد يكتب اسمها يفوز. "
                 "حمسيهم يسمعوا ويخمنوا (بدون ما تعطي أي تلميح أو اسم).", reply_to=ev.card_id)
    song = ev.data["song"]
    hints = (f"🎤 التلميح 1/2: المغني <b>{core.esc(song['artist'])}</b>",
             f"🔤 التلميح 2/2: {core.esc(first_word_hint(song))}")
    for index, hint in enumerate(hints, start=1):
        await core.sleep(HINT_SECONDS)
        if ev.stage != "open":
            return
        ev.data["hint"] = index
        await core.send(ev.chat_id, hint, reply_to=ev.card_id)
    await core.sleep(HINT_SECONDS)
    if ev.stage != "open":
        return
    ev.stage = "closed"
    await core.send(ev.chat_id, f"🎵 محد عرفها! كانت <b>{core.esc(song['name'])}</b> — {core.esc(song['artist'])}",
                    reply_to=ev.card_id)
    core.comment(ev.chat_id, f"انتهت «اكتشف الأغنية» ومحد عرف إنها {song['name']} لـ{song['artist']}. علّقي بمزح خفيف.")
    await core.record(ev, 0, detail=song["name"])


async def answer(ev: core.Event, message) -> bool:
    """إجابة صح (اسم الأغنية)."""
    if ev.stage != "open":
        return False
    ev.stage = "won"
    song, hint = ev.data["song"], ev.data["hint"]
    points = 3 - hint
    name = core.name_of(message.from_user)
    await core.send(ev.chat_id, f"✅ صح! <b>{core.esc(name)}</b> عرفها: {core.esc(song['name'])} — "
                    f"{core.esc(song['artist'])} (+{points} نقاط)", reply_to=message.message_id)
    core.comment(ev.chat_id, f"{name} عرف أغنية «{song['name']}» لـ{song['artist']} في «اكتشف الأغنية». باركي له بخفة دم.")
    await core.record(ev, 1, {message.from_user.id: points}, detail=song["name"])
    if ev.task and not ev.task.done():
        ev.task.cancel()
    core.finish(ev)
    return True


async def artist_hint(ev: core.Event, message) -> None:
    """كتب المغني بس ← مرة وحدة بالجولة."""
    if ev.stage != "open" or ev.data.get("artist_hinted") or ev.data["hint"] >= 1:
        return
    ev.data["artist_hinted"] = True
    await core.send(ev.chat_id, "🎤 المغني صح! بس وش اسم الأغنية؟", reply_to=message.message_id)
