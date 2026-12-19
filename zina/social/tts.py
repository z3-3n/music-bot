"""صوت نايا (تحويل نص ← كلام).

الترتيب (يتغير من SOCIAL_TTS_ORDER):
  1. Gemini TTS — نفس مفاتيح GEMINI_API_KEY (مجاني). النموذج SOCIAL_GEMINI_TTS_MODELS،
     والصوت SOCIAL_GEMINI_VOICE (صوت جاهز مثل Leda، أو صوت مصمم voice_... من Google AI Studio).
  2. Groq Orpheus (لهجة سعودية) — نفس مفاتيح GROQ_API_KEY. حده 200 حرف للطلب، وحوالي 100 طلب باليوم.

- حد يومي لكل الصوت (SOCIAL_TTS_DAILY_LIMIT) عشان نبقى داخل المجاني.
- لو مفتاح رجّع «حد/زحمة» يتبرّد شوية ونجرب اللي بعده.
- النتيجة دايم WAV (24kHz غالباً)، و to_ogg يحوّلها لرسالة صوتية تلجرام (Opus).
- المفاتيح ما تنطبع بالسجل أبداً.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import io
import logging
import os
import re
import shutil
import time
import wave

import httpx

from zina.ai_pool import _split, _unique, error_snippet, groq_key_names, groq_keys

log = logging.getLogger("zina.social.tts")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
DEFAULT_GEMINI_MODELS = "gemini-3.8-flash-lite-tts,gemini-3.8-flash-tts"
DEFAULT_GEMINI_VOICE = "Leda"             # صوت أنثوي شبابي
DEFAULT_STYLE = "casual, playful and confident, natural colloquial Yemeni Arabic"
# «نايا صوت / صوت+»: بنت تحكي بهدوء وبالهداوة، بدون عجلة (SOCIAL_SAY_STYLE / SOCIAL_SAY_TEMPO تغيّره)
CALM_STYLE = ("a young girl speaking softly, calmly and gently, slow relaxed pace with soft natural pauses, "
              "warm and sweet feminine tone, never rushed, natural colloquial Yemeni Arabic")
DEFAULT_SAY_TEMPO = 0.9                    # أبطأ 10% (نفس طبقة الصوت — ffmpeg atempo)
GROQ_URL = "https://api.groq.com/openai/v1/audio/speech"
GROQ_MODEL = "canopylabs/orpheus-arabic-saudi"
DEFAULT_GROQ_VOICE = "noura"               # أصوات أنثوية: noura / lulwa / aisha
GROQ_MAX_CHARS = 200
GROQ_MAX_PARTS = 2                         # كل جزء = طلب من حد الـ100 اليومي
DEFAULT_ORDER = "gemini,groq"
DEFAULT_DAILY_LIMIT = 500                 # حد داخلي بس؛ حدود المزودين نفسها (429) تبرّد المفتاح وتنتقل للي بعده
MAX_TEXT = 420                             # الرد الصوتي يكون قصير
COOLDOWN_SECONDS = 600.0
PCM_RATE = 24000

_USAGE = {"day": "", "count": 0}
_COOLED: dict[str, float] = {}             # (مزود#رقم المفتاح/النموذج) ← لين متى مبرّد
LAST_OK = {"provider": ""}


class TTSUnavailable(Exception):
    """ما قدرنا نطلع صوت (حد/خطأ/ما فيه مفاتيح)."""


def _numbered(env, base: str) -> list[str]:
    from zina.social.ai import _numbered_keys

    return [key for key in _numbered_keys(env, base) if key]


def one_voice(env=None) -> bool:
    """صوت واحد ما يتغير (الافتراضي): مزود واحد بس — Gemini «Leda» وGroq «noura» صوتين مختلفين تماماً،
    فما ننتقل بينهم. لو خلص رصيد مفتاح ننتقل لمفتاح ثاني لنفس المزود (نفس الصوت). SOCIAL_TTS_ONE_VOICE=0 يرجّع التبديل."""
    env = os.environ if env is None else env
    return str(env.get("SOCIAL_TTS_ONE_VOICE", "1")).strip().lower() not in {"0", "false", "no", "off"}


def _has_keys(name: str, env) -> bool:
    return bool(_numbered(env, "GEMINI_API_KEY")) if name == "gemini" else bool(groq_keys(env))


def order(env=None) -> list[str]:
    env = os.environ if env is None else env
    names = [name.lower() for name in _split(env.get("SOCIAL_TTS_ORDER", DEFAULT_ORDER))
             if name.lower() in {"gemini", "groq"}]
    if one_voice(env):
        ready = [name for name in names if _has_keys(name, env)]
        return ready[:1] or names[:1]
    return names


def gemini_models(env=None) -> list[str]:
    env = os.environ if env is None else env
    return _unique([*_split(env.get("SOCIAL_GEMINI_TTS_MODELS")), *_split(DEFAULT_GEMINI_MODELS)])


def voice_models(env=None) -> list[str]:
    """النماذج اللي يتكلم فيها الصوت. صوت واحد (الافتراضي): نموذج واحد بس — نموذج ثاني بنفس «Leda»
    يطلع نبرة مختلفة شوي. ننتقل للي بعده بس لو الأول مو موجود أصلاً (400/404)، مش لو خلص رصيده."""
    env = os.environ if env is None else env
    models = gemini_models(env)
    if not one_voice(env) or str(env.get("SOCIAL_TTS_ONE_MODEL", "1")).strip().lower() in {"0", "false", "no", "off"}:
        return models
    now = time.monotonic()
    usable = [model for model in models if not _cooled(f"gemini-model/{model}", now)]
    return (usable or models)[:1]


def configured(env=None) -> bool:
    env = os.environ if env is None else env
    names = order(env)
    return ("gemini" in names and bool(_numbered(env, "GEMINI_API_KEY"))) or \
        ("groq" in names and bool(groq_keys(env)))


def daily_limit() -> int:
    try:
        return max(0, int(os.getenv("SOCIAL_TTS_DAILY_LIMIT") or DEFAULT_DAILY_LIMIT))
    except ValueError:
        return DEFAULT_DAILY_LIMIT


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def used_today() -> int:
    if _USAGE["day"] != _today():
        _USAGE.update(day=_today(), count=0)
    return _USAGE["count"]


def budget_left() -> int:
    return max(0, daily_limit() - used_today())


_SLOW: dict[str, float] = {}               # مزود تأخر (timeout) — يتخطاه الرد السريع بس، والمحاولة الثانية تجربه
_PATIENT: contextvars.ContextVar[bool] = contextvars.ContextVar("tts_patient", default=False)
_CALM: contextvars.ContextVar[bool] = contextvars.ContextVar("tts_calm", default=False)
_PURPOSE: contextvars.ContextVar[str] = contextvars.ContextVar("tts_purpose", default="note")
_INFLIGHT: dict[tuple, asyncio.Task] = {}   # نفس الكلام قيد التجهيز ← ننتظره بدل طلب ثاني (الطلب الملغي ينحسب من الرصيد)


def _key_numbers(env, name: str, count: int) -> list[int]:
    picked = []
    for part in _split(env.get(name) or ""):
        if part.strip().isdigit() and 1 <= int(part) <= count and int(part) - 1 not in picked:
            picked.append(int(part) - 1)
    return picked


def key_pools(count: int, env=None) -> dict[str, list[int]]:
    """مفاتيح صوت المكالمة غير مفاتيح «نايا صوت»/البصمات — عشان المكالمة ما تخلّص رصيد «نايا صوت».
    الافتراضي (بدون إعداد): لو فيه مفتاحين أو أكثر ← آخر مفتاح لـ«نايا صوت»، والباقي للمكالمة. مفتاح واحد ← مشترك.
    اختياري: SOCIAL_CALL_TTS_KEYS=1,2 و SOCIAL_SAY_TTS_KEYS=3 (أرقام المفاتيح بالترتيب)."""
    env = os.environ if env is None else env
    every = list(range(count))
    call = _key_numbers(env, "SOCIAL_CALL_TTS_KEYS", count)
    note = _key_numbers(env, "SOCIAL_SAY_TTS_KEYS", count)
    if not call and not note:
        if count >= 2:
            note, call = [count - 1], every[:-1]
        else:
            call = note = every
    elif not call:
        call = [i for i in every if i not in note] or note
    elif not note:
        note = [i for i in every if i not in call] or call
    return {"call": call, "note": note}


def _allowed_keys(keys: list[str], env) -> list[tuple[int, str]]:
    """المكالمة: مفاتيحها بس. «نايا صوت»: مفتاحها أول، ولو خلص رصيده (أو فشل) تستلف من مفاتيح المكالمة —
    نفس الصوت ونفس النموذج، فصوتها ما يتغير (R53: قبل كانت تقول «ما قدرت أسجل» ومفاتيح المكالمة شغالة)."""
    pools = key_pools(len(keys), env)
    purpose = _PURPOSE.get()
    picked = list(pools[purpose])
    if purpose == "note":
        picked += [index for index in pools["call"] if index not in picked]
    return [(index, keys[index]) for index in picked if 0 <= index < len(keys)]


def say_tempo(env=None) -> float:
    env = os.environ if env is None else env
    try:
        value = float(env.get("SOCIAL_SAY_TEMPO") or DEFAULT_SAY_TEMPO)
    except ValueError:
        value = DEFAULT_SAY_TEMPO
    return min(1.0, max(0.7, value))
PATIENT_TIMEOUT = 25.0


def _cooled(key: str, now: float) -> bool:
    if _COOLED.get(key, 0.0) > now:
        return True
    return not _PATIENT.get() and _SLOW.get(key, 0.0) > now


def _cool(key: str, seconds: float = COOLDOWN_SECONDS) -> None:
    _COOLED[key] = time.monotonic() + seconds


# ═══════════════════════════ تجهيز النص ═══════════════════════════
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d\u2B00-\u2BFF]+")


def speakable(text: str) -> str:
    """نشيل الإيموجي والروابط والرموز (ما تنقرى صح)، ونقصّر الطويل عند آخر جملة."""
    text = re.sub(r"https?://\S+|@\w+", " ", text or "")
    text = _EMOJI.sub(" ", text)
    text = re.sub(r"[*_`~<>|#\[\]{}]", " ", text)
    text = " ".join(text.split())
    if len(text) <= MAX_TEXT:
        return text
    cut = text[:MAX_TEXT]
    stop = max(cut.rfind(mark) for mark in ".!؟?،,")
    return (cut[:stop + 1] if stop > MAX_TEXT // 2 else cut.rsplit(" ", 1)[0]).strip()


def split_for_groq(text: str, limit: int = GROQ_MAX_CHARS, parts: int = GROQ_MAX_PARTS) -> list[str]:
    """Orpheus يقبل 200 حرف بس: نقسم عند نهاية جملة أو كلمة."""
    out: list[str] = []
    rest = text.strip()
    while rest and len(out) < parts:
        if len(rest) <= limit:
            out.append(rest)
            break
        cut = rest[:limit]
        stop = max(cut.rfind(mark) for mark in ".!؟?،,")
        if stop < limit // 3:
            stop = cut.rfind(" ")
        if stop <= 0:
            stop = limit - 1
        out.append(rest[:stop + 1].strip())
        rest = rest[stop + 1:].strip()
    return [part for part in out if part]


# ═══════════════════════════ WAV ═══════════════════════════
def pcm_to_wav(pcm: bytes, rate: int = PCM_RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return out.getvalue()


def wav_seconds(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data)) as wav:
            return wav.getnframes() / float(wav.getframerate() or 1)
    except Exception:  # noqa: BLE001
        return 0.0


def join_wavs(chunks: list[bytes]) -> bytes:
    """يلصق أجزاء WAV بنفس الإعدادات (لو اختلفت ناخذ الأول بس)."""
    if len(chunks) == 1:
        return chunks[0]
    frames: list[bytes] = []
    params = None
    for chunk in chunks:
        try:
            with wave.open(io.BytesIO(chunk)) as wav:
                current = (wav.getnchannels(), wav.getsampwidth(), wav.getframerate())
                if params is None:
                    params = current
                elif current != params:
                    break
                frames.append(wav.readframes(wav.getnframes()))
        except Exception:  # noqa: BLE001
            break
    if params is None:
        return chunks[0]
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(params[0])
        wav.setsampwidth(params[1])
        wav.setframerate(params[2])
        wav.writeframes(b"".join(frames))
    return out.getvalue()


def _as_wav(data: bytes) -> bytes:
    return data if data[:4] == b"RIFF" else pcm_to_wav(data)


def find_audio(payload) -> bytes | None:
    """يدور على الصوت (base64) برد Gemini: steps[].content[].data (أو output_audio)."""
    stack = [payload]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            data = node.get("data")
            kind = str(node.get("type") or node.get("mime_type") or node.get("mimeType") or "")
            if isinstance(data, str) and data and ("audio" in kind or not kind):
                try:
                    return base64.b64decode(data)
                except Exception:  # noqa: BLE001
                    pass
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return None


# ═══════════════════════════ المزودين ═══════════════════════════
def _gemini_body(text: str, model: str, voice: str, style: str) -> dict:
    item: dict = {"type": "text", "text": text}
    if style:
        item["annotations"] = [{"type": "speech_metadata", "style": style}]
    return {
        "model": model,
        "input": [{"type": "user_input", "content": [item]}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }


def _voice_style(env) -> tuple[str, str]:
    voice = (env.get("SOCIAL_GEMINI_VOICE") or DEFAULT_GEMINI_VOICE).strip()
    style = env.get("SOCIAL_GEMINI_TTS_STYLE")
    style = DEFAULT_STYLE if style is None else style.strip()
    if _CALM.get():
        style = (env.get("SOCIAL_SAY_STYLE") or CALM_STYLE).strip()
    return voice, style


def _gemini_slots(env) -> list[tuple[int, str, str]]:
    now = time.monotonic()
    return [(index, key, model) for index, key in _allowed_keys(_numbered(env, "GEMINI_API_KEY"), env)
            for model in voice_models(env) if not _cooled(f"gemini#{index + 1}/{model}", now)]


async def _gemini_try(client, text: str, env, index: int, key: str, model: str) -> bytes | None:
    """طلب واحد (مفتاح + نموذج). يبرّد المفتاح حسب الخطأ ويرجّع None لو ما زبط."""
    voice, style = _voice_style(env)
    slot = f"gemini#{index + 1}/{model}"
    try:
        resp = await client.post(GEMINI_URL, json=_gemini_body(text, model, voice, style),
                                 headers={"x-goog-api-key": key})
    except httpx.HTTPError as exc:
        log.info("🎙 Gemini TTS (%s): %s", slot, exc.__class__.__name__)
        if isinstance(exc, httpx.TimeoutException):
            _SLOW[slot] = time.monotonic() + 120                    # بطيء الحين: ننتقل للي بعده بدل ما ننتظره كل مرة
        return None
    if resp.status_code == 200:
        try:
            audio = find_audio(resp.json())
        except ValueError:
            audio = None
        if audio:
            LAST_OK["provider"] = f"Gemini ({model}) مفتاح {index + 1}"
            return _as_wav(audio)
        log.info("🎙 Gemini TTS (%s): رد بدون صوت", slot)
        _cool(slot, 120)
        return None
    log.info("🎙 Gemini TTS (%s): HTTP %s", slot, resp.status_code)
    if resp.status_code in (400, 404):          # النموذج/الصوت غلط عند هذا المفتاح: نبرّده طويل
        _cool(slot, 6 * 3600)
        if resp.status_code == 404:             # النموذج نفسه مو موجود ← الصوت الواحد ينتقل للي بعده
            _cool(f"gemini-model/{model}", 6 * 3600)
    elif resp.status_code in (401, 403):        # المفتاح نفسه فيه مشكلة
        for other in gemini_models(env):
            _cool(f"gemini#{index + 1}/{other}", 3600)
    else:                                       # 429 / 5xx
        _cool(slot, _quota_cooldown(resp))
    return None


async def _gemini(client: httpx.AsyncClient, text: str, env) -> bytes | None:
    for index, key in _allowed_keys(_numbered(env, "GEMINI_API_KEY"), env):
        for model in voice_models(env):                     # كل مفتاح من جديد: نموذج طلع مو موجود (404) يتخطى
            if _cooled(f"gemini#{index + 1}/{model}", time.monotonic()):
                continue
            audio = await _gemini_try(client, text, env, index, key, model)
            if audio:
                return audio
    return None


CALL_STAGGER = 5.0          # R52: مفتاح ما خلص الصوت خلال 5 ثواني ← نبدأ اللي بعده معه (بدون ما نقطع الأول)
CALL_REQUEST_TIMEOUT = 25.0  # أقصى عمر لطلب صوت واحد


async def _gemini_call(client, text: str, env) -> bytes | None:
    """المكالمة: مفتاح، ولو ما خلص خلال CALL_STAGGER نبدأ المفتاح اللي بعده معه وناخذ الأسرع
    (نفس النموذج والصوت). قبل كنا نقطع بعد 5 ثواني — وGemini كثير ياخذ أكثر لجملة كاملة،
    فكانت كل المفاتيح تنقطع ونايا تسكت («كل مزودين الصوت مو متاحين»)."""
    waiting = _gemini_slots(env)
    running: set[asyncio.Task] = set()
    launch = True
    try:
        while waiting or running:
            if waiting and (launch or not running):
                index, key, model = waiting.pop(0)
                running.add(asyncio.create_task(_gemini_try(client, text, env, index, key, model)))
            done, running = await asyncio.wait(running, timeout=CALL_STAGGER if waiting else None,
                                               return_when=asyncio.FIRST_COMPLETED)
            launch = not done                      # تأخر ← نبدأ اللي بعده معه
            for task in done:
                audio = None if task.cancelled() or task.exception() else task.result()
                if audio and wav_seconds(audio) > 0.2:
                    return audio
                launch = True                      # فشل (حد/خطأ) ← اللي بعده على طول
        return None
    finally:
        for task in running:
            task.cancel()


LAST_QUOTA: dict = {"kind": "", "until": 0.0}     # آخر «خلص الرصيد» (عشان نقول للعضو متى يرجع الصوت)


def seconds_to_daily_reset(now: float | None = None) -> float:
    """رصيد Gemini اليومي يتجدد نص الليل بتوقيت كاليفورنيا = 08:00 UTC (11 الصبح بتوقيت اليمن)."""
    now = time.time() if now is None else now
    day = 86400.0
    left = (8 * 3600.0 - now % day) % day
    return left or day


def quota_info(resp) -> tuple[str, float]:
    """429 من Gemini: («day» أو «minute»، كم ثانية لين يرجع). يقرا quotaId وretryDelay من الرد."""
    try:
        body = resp.text or ""
    except Exception:  # noqa: BLE001
        body = ""
    flat = body.lower().replace("_", "")
    retry = 0.0
    match = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
    if match:
        retry = float(match.group(1))
    if "perday" in flat:
        return "day", seconds_to_daily_reset()
    return "minute", min(120.0, max(15.0, retry or 60.0))


def quota_detail(resp) -> str:
    """تفاصيل الحد من رد جوجل (بدون مفاتيح): نوع الحد ورقمه، مثل «GenerateRequestsPerDay… · الحد 10»."""
    try:
        body = resp.text or ""
    except Exception:  # noqa: BLE001
        return ""
    quota = re.search(r'"quotaId"\s*:\s*"([A-Za-z0-9_\-]+)"', body)
    limit = re.search(r'"quotaValue"\s*:\s*"?(\d+)', body) or re.search(r"limit:\s*(\d+)", body)
    parts = [quota.group(1)] if quota else []
    if limit:
        parts.append(f"الحد {limit.group(1)}" + (" (صفر = هذا النموذج ما له رصيد مجاني بهذا المشروع)"
                                                   if limit.group(1) == "0" else ""))
    return " · ".join(parts)


def _quota_cooldown(resp) -> float:
    """R59: حد الدقيقة ← نستنى بس اللي يقوله جوجل (15–120 ثانية) بدل 10 دقايق — قبل كان مفتاح واحد يوقف
    «نايا صوت» 10 دقايق كاملة بعد بصمة وحدة. خلص رصيد اليوم ← لين يتجدد (11 الصبح بتوقيت اليمن)."""
    if getattr(resp, "status_code", 0) != 429:
        return COOLDOWN_SECONDS
    kind, wait = quota_info(resp)
    LAST_QUOTA.update(kind=kind, until=time.time() + wait)
    return wait


def quota_message() -> str | None:
    """رسالة للعضو لو الصوت واقف بسبب الرصيد: متى يرجع بالضبط. None لو مو هذا السبب."""
    left = LAST_QUOTA["until"] - time.time()
    if left <= 0 or not LAST_QUOTA["kind"]:
        return None
    if LAST_QUOTA["kind"] == "day":
        hours = int(left // 3600)
        rest = f"بعد {hours} ساعة تقريباً" if hours >= 1 else f"بعد {max(1, int(left // 60))} دقيقة"
        return f"خلص رصيد صوتي لليوم 😔 يرجع الساعة 11 الصبح بتوقيت اليمن ({rest})."
    return f"صوتي تعبان شوي 😅 جرب بعد {max(5, round(left))} ثانية."


async def _groq(client: httpx.AsyncClient, text: str, env) -> bytes | None:
    voice = (env.get("SOCIAL_GROQ_VOICE") or DEFAULT_GROQ_VOICE).strip().lower()
    parts = split_for_groq(text)
    if not parts:
        return None
    now = time.monotonic()
    keys = list(groq_keys(env))
    # R60: البصمات ما تستخدم Groq (صوتها Gemini) ← المكالمة تاخذ كل مفاتيح Groq
    allowed = list(enumerate(keys)) if _PURPOSE.get() == "call" and "groq" not in order(env) else _allowed_keys(keys, env)
    for index, key in allowed:
        slot = f"groq#{index + 1}"
        if _cooled(slot, now):
            continue
        chunks: list[bytes] = []
        for part in parts:
            try:
                resp = await client.post(GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json={
                    "model": GROQ_MODEL, "input": part, "voice": voice, "response_format": "wav"})
            except httpx.HTTPError as exc:
                log.info("🎙 Groq TTS (%s): %s", slot, exc.__class__.__name__)
                break
            if resp.status_code != 200 or not resp.content:
                log.info("🎙 Groq TTS (%s): HTTP %s", slot, resp.status_code)
                _cool(slot, 3600 if resp.status_code in (400, 401, 403, 404) else COOLDOWN_SECONDS)
                break
            chunks.append(_as_wav(resp.content))
        if len(chunks) == len(parts):
            LAST_OK["provider"] = "Groq (Orpheus)"
            return join_wavs(chunks)
    return None


CALL_TIMEOUT = 5.0                         # بالمكالمة: أي مزود يتأخر أكثر من كذا ننتقل للي بعده (R51: 5 ثواني بس)
CALL_HEDGE_AFTER = 1.5                     # بالمكالمة: الأول ما رد خلال كذا ← نبدأ الثاني معه وناخذ اللي يخلص أول
_CLIENTS: dict = {}


class _Timed:
    """اتصال واحد مفتوح لمزودين الصوت (بدل اتصال جديد كل رد = توفير نص ثانية تقريباً) بمهلة لكل طلب."""

    def __init__(self, client: httpx.AsyncClient, timeout: float):
        self._client, self._timeout = client, timeout

    async def post(self, url: str, **kwargs):
        kwargs.setdefault("timeout", httpx.Timeout(self._timeout, connect=5.0))
        return await self._client.post(url, **kwargs)


def _shared_client(timeout: float) -> _Timed:
    # نقارن الكائنات نفسها (مش id) — الـid ممكن يتكرر بعد ما ينحذف الكائن القديم فيرجع اتصال حلقة ميتة
    loop, factory = asyncio.get_running_loop(), httpx.AsyncClient
    cached = _CLIENTS.get("current")
    client = cached[2] if cached and cached[0] is loop and cached[1] is factory else None
    if client is None or client.is_closed:
        _CLIENTS.clear()
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=5.0),
            limits=httpx.Limits(max_keepalive_connections=6, keepalive_expiry=120))
        _CLIENTS["current"] = (loop, factory, client)
    return _Timed(client, timeout)


def call_order(env=None) -> list[str]:
    """ترتيب مزودين الصوت بالمكالمة.
    R60 (طلب المالك): المكالمة بصوت Groq — وصوت Gemini الثابت يبقى لـ«نايا صوت»/البصمات بس، فرصيده ما يخلص
    بالمكالمات. Gemini احتياط بالمكالمة بس لو عنده مفاتيح مكالمة غير مفتاح «نايا صوت» (مفتاحين أو أكثر).
    SOCIAL_CALL_TTS_ORDER يحدد الترتيب يدوي، وSOCIAL_CALL_VOICE=gemini يرجّع المكالمة لنفس صوت البصمات."""
    env = os.environ if env is None else env
    custom = [name.lower() for name in _split(env.get("SOCIAL_CALL_TTS_ORDER", ""))
              if name.lower() in {"gemini", "groq"}]
    if custom:
        return custom
    if str(env.get("SOCIAL_CALL_VOICE", "groq")).strip().lower() == "gemini" or not groq_keys(env):
        return order(env)
    names = ["groq"]
    gemini_count = len(_numbered(env, "GEMINI_API_KEY"))
    pools = key_pools(gemini_count, env) if gemini_count else {"call": [], "note": []}
    if any(index not in pools["note"] for index in pools["call"]):
        names.append("gemini")                     # احتياط: مفاتيح المكالمة بس (مفتاح «نايا صوت» ما ينلمس)
    return names


async def synthesize(text: str, env=None, *, timeout: float = 40.0, fast: bool = False,
                     patient: bool = False, calm: bool = False) -> bytes:
    """يرجّع WAV. يرمي TTSUnavailable لو ما قدر (حد/خطأ/ما فيه مفاتيح).
    fast=True (المكالمة): مهلة قصيرة لكل مزود وترتيب المكالمة.
    patient=True (محاولة ثانية بالمكالمة): ترتيب المكالمة واحد ورا الثاني، وتجرب حتى اللي تأخر قبل شوي."""
    env = os.environ if env is None else env
    purpose = "call" if (fast or patient) else "note"
    if _PURPOSE.get() != purpose:
        token = _PURPOSE.set(purpose)
        try:
            return await synthesize(text, env, timeout=timeout, fast=fast, patient=patient, calm=calm)
        finally:
            _PURPOSE.reset(token)
    if fast or patient:
        started = time.monotonic()
        audio = await _shared_call_speech(text, env, timeout, patient)
        log.info("🎙 صوت المكالمة جاهز بعد %.1f ثانية (%s)", time.monotonic() - started, LAST_OK["provider"])
        return audio
    if calm:                                       # «نايا صوت»: هادي وبالهداوة
        token = _CALM.set(True)
        try:
            return await synthesize(text, env, timeout=timeout, fast=fast, patient=patient)
        finally:
            _CALM.reset(token)
    if patient:
        token = _PATIENT.set(True)
        try:
            return await _synthesize(text, env, timeout, call_order(env))
        finally:
            _PATIENT.reset(token)
    if fast:
        timeout = min(timeout, CALL_TIMEOUT)
    text = speakable(text)
    if not text:
        raise TTSUnavailable("نص فاضي")
    if budget_left() <= 0:
        raise TTSUnavailable("خلص حد الصوت اليومي")
    providers = {"gemini": _gemini, "groq": _groq}
    client = _shared_client(timeout)
    if fast:
        audio = await _race(client, [providers[name] for name in call_order(env)], text, env)
        if audio:
            used_today()
            _USAGE["count"] += 1
            return audio
        raise TTSUnavailable("كل مزودين الصوت مو متاحين الحين")
    return await _synthesize(text, env, timeout, order(env))


async def _shared_call_speech(text: str, env, timeout: float, patient: bool) -> bytes:
    """المكالمة: الطلب ما ينلغي لو تأخر (تلجرام/جوجل يحسبونه حتى لو لغيناه). نوقف الانتظار بس،
    والمحاولة الثانية («patient») تنتظر نفس الطلب بدل ما ترسل طلب جديد = نص الاستهلاك تقريباً."""
    spoken = speakable(text)
    key = (spoken, _CALM.get())
    task = _INFLIGHT.get(key)
    if task is None or task.done():
        task = asyncio.create_task(_call_request(spoken, env, patient))
        _INFLIGHT[key] = task

        def _forget(done: asyncio.Task, key=key) -> None:
            if _INFLIGHT.get(key) is done:
                _INFLIGHT.pop(key, None)
            if not done.cancelled():
                done.exception()                    # ما يطلع «exception was never retrieved»
        task.add_done_callback(_forget)
    wait = max(timeout, PATIENT_TIMEOUT) if patient else min(timeout, CALL_TIMEOUT)
    try:
        return await asyncio.wait_for(asyncio.shield(task), wait)
    except asyncio.TimeoutError:
        raise TTSUnavailable("الصوت تأخر") from None




async def _call_request(text: str, env, patient: bool = False) -> bytes:
    if not text:
        raise TTSUnavailable("نص فاضي")
    if budget_left() <= 0:
        raise TTSUnavailable("خلص حد الصوت اليومي")
    providers = {"gemini": _gemini_call, "groq": _groq}
    # R52: كل مفتاح ياخذ وقته (لين 25 ثانية)، بس لو ما خلص بـ5 ثواني يبدأ المفتاح اللي بعده معه.
    token = _PATIENT.set(patient)
    try:
        audio = await _race(_shared_client(CALL_REQUEST_TIMEOUT), [providers[name] for name in call_order(env)],
                            text, env)
    finally:
        _PATIENT.reset(token)
    if audio:
        used_today()
        _USAGE["count"] += 1
        return audio
    raise TTSUnavailable("كل مزودين الصوت مو متاحين الحين")


async def _synthesize(text: str, env, timeout: float, names: list[str]) -> bytes:
    text = speakable(text)
    if not text:
        raise TTSUnavailable("نص فاضي")
    if budget_left() <= 0:
        raise TTSUnavailable("خلص حد الصوت اليومي")
    providers = {"gemini": _gemini, "groq": _groq}
    client = _shared_client(timeout)
    for name in names:
        audio = await providers[name](client, text, env)
        if audio and wav_seconds(audio) > 0.2:
            used_today()
            _USAGE["count"] += 1
            return audio
    raise TTSUnavailable("كل مزودين الصوت مو متاحين الحين")


async def _race(client: httpx.AsyncClient, makers: list, text: str, env) -> bytes | None:
    """المكالمة: نبدأ بالأول، ولو ما خلص خلال CALL_HEDGE_AFTER (أو فشل) نبدأ اللي بعده معه.
    أول صوت سليم يوصل ناخذه ونلغي الباقي — عشان الرد ما يتأخر لو مزود واحد بطيء."""
    waiting = list(makers)
    running: set[asyncio.Task] = set()
    try:
        while waiting or running:
            if waiting:
                running.add(asyncio.create_task(waiting.pop(0)(client, text, env)))
            done, running = await asyncio.wait(running, timeout=CALL_HEDGE_AFTER if waiting else None,
                                               return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                audio = None if task.cancelled() or task.exception() else task.result()
                if audio and wav_seconds(audio) > 0.2:
                    return audio
        return None
    finally:
        for task in running:
            task.cancel()


# ═══════════════════════════ «فحص الذكاء»: صوت كل مفتاح ═══════════════════════════
async def _probe_groq_voice(env, client) -> list[str]:
    """صوت المكالمة (Groq Orpheus): طلب صغير لكل مفتاح — شغال، أو السبب (الشروط مو موافق عليها، خلص الرصيد…).

    R77: كل مفتاح لحاله باسمه (GROQ_API_KEY / GROQ_API_KEY_2 …): الشروط تنقبل لكل حساب Groq لحاله.
    """
    keys = list(groq_keys(env))
    if not keys or "groq" not in call_order(env):
        return []
    names = groq_key_names(env)
    voice = (env.get("SOCIAL_GROQ_VOICE") or DEFAULT_GROQ_VOICE).strip().lower()
    lines, any_ok = [], False
    for index, key in enumerate(keys[:6]):
        name = names[index] if index < len(names) else f"مفتاح {index + 1}"
        label = "صوت المكالمة (Groq)" if len(keys) == 1 else f"صوت المكالمة (Groq · {name})"
        started = time.monotonic()
        try:
            resp = await client.post(GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json={
                "model": GROQ_MODEL, "input": "هلا", "voice": voice, "response_format": "wav"})
        except httpx.HTTPError as exc:
            lines.append(f"❌ {label}: ما رد ({exc.__class__.__name__})")
            continue
        if resp.status_code == 200 and resp.content:
            any_ok = True
            lines.append(f"✅ {label} شغال — {time.monotonic() - started:.1f} ثانية")
            continue
        try:
            body = (resp.text or "").lower()
        except Exception:  # noqa: BLE001
            body = ""
        if "terms" in body:
            reason = ("لازم توافق على شروط نموذج الصوت بحساب Groq اللي طلع منه هذا المفتاح "
                      "(لو وافقت: المفتاح من حساب/منظمة ثانية)")
        elif resp.status_code == 429:
            reason = "خلص رصيد صوت Groq الحين"
        else:
            reason = VOICE_PROBE_REASONS.get(resp.status_code, "خطأ بالخدمة")
            detail = error_snippet(resp, 90)
            reason += f" — {detail}" if detail else ""
        lines.append(f"❌ {label}: {reason} (HTTP {resp.status_code})")
    if any_ok and len(lines) > 1:
        lines.append("ℹ️ المكالمة تستخدم المفاتيح الشغالة بس (المرفوض يتبرد ساعة)")
    return lines


VOICE_PROBE_REASONS = {400: "الطلب مرفوض (النموذج أو الصوت)", 401: "المفتاح غلط", 403: "المفتاح مرفوض",
                       404: "نموذج الصوت مو موجود", 429: "خلص رصيد الصوت الحين"}


async def probe_voice(env=None, timeout: float = 30.0) -> list[str]:
    """طلب صوت صغير («هلا») لكل مفتاح Gemini — يقول شغال وكم أخذ، أو السبب. ما يطبع المفاتيح."""
    env = os.environ if env is None else env
    keys = _numbered(env, "GEMINI_API_KEY")
    if not keys:
        return ["⚪ صوت: ما فيه مفتاح Gemini"]
    pools = key_pools(len(keys), env)
    voice, style = _voice_style(env)
    model = voice_models(env)[0]
    client = _shared_client(timeout)
    lines = []
    for index, key in enumerate(keys):
        use = ("المكالمة و«نايا صوت»" if index in pools["call"] and index in pools["note"]
               else "المكالمة" if index in pools["call"] else "«نايا صوت»")
        if "gemini" not in call_order(env):              # R60: المكالمة بصوت Groq ← Gemini لـ«نايا صوت» بس
            use = "«نايا صوت»"
        started = time.monotonic()
        try:
            resp = await client.post(GEMINI_URL, json=_gemini_body("هلا", model, voice, style),
                                     headers={"x-goog-api-key": key})
        except httpx.HTTPError as exc:
            lines.append(f"❌ صوت مفتاح {index + 1} ({use}): ما رد ({exc.__class__.__name__})")
            continue
        took = time.monotonic() - started
        audio = None
        if resp.status_code == 200:
            try:
                audio = find_audio(resp.json())
            except ValueError:
                audio = None
        if audio:
            lines.append(f"✅ صوت مفتاح {index + 1} ({use}) شغال — {took:.1f} ثانية")
        else:
            reason = VOICE_PROBE_REASONS.get(resp.status_code, "رد بدون صوت" if resp.status_code == 200 else "خطأ بالخدمة")
            if resp.status_code == 429:
                kind, wait = quota_info(resp)
                reason = (f"خلص رصيد الصوت لليوم — يرجع 11 الصبح بتوقيت اليمن (بعد {wait / 3600:.0f} ساعة تقريباً)"
                          if kind == "day" else f"وصل حد الدقيقة — يرجع بعد {wait:.0f} ثانية")
                if detail := quota_detail(resp):
                    reason += f" [{detail}]"
            lines.append(f"❌ صوت مفتاح {index + 1} ({use}): {reason} (HTTP {resp.status_code})")
    lines.extend(await _probe_groq_voice(env, client))
    labels = {"gemini": "Gemini", "groq": "Groq"}
    lines.append("🔊 صوت المكالمة: " + " ← ".join(labels[name] for name in call_order(env)) +
                 " · «نايا صوت»: Gemini (صوت ثابت ما يتغير)")
    if len(keys) == 1:
        lines.append("💡 عندك مفتاح صوت واحد بس، ورصيد الصوت المجاني صغير مرة. ضيف GEMINI_API_KEY_2 و GEMINI_API_KEY_3 "
                     "من مشاريع جوجل ثانية (Create API key in new project) — كل مشروع له رصيده.")
    return lines


# ═══════════════════════════ رسالة صوتية تلجرام ═══════════════════════════
def ffmpeg_ready() -> bool:
    return bool(shutil.which("ffmpeg"))


async def _ffmpeg(args: list[str], data: bytes, timeout: float = 30.0) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-loglevel", "error", *args,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise TTSUnavailable("ffmpeg علّق")
    if proc.returncode != 0 or not out:
        raise TTSUnavailable(f"ffmpeg: {err.decode(errors='ignore')[:120]}")
    return out


async def to_ogg(wav_data: bytes, tempo: float = 1.0) -> bytes:
    """WAV ← OGG/Opus (شكل الرسالة الصوتية بتلجرام). tempo<1 = أبطأ بنفس طبقة الصوت."""
    slow = ["-filter:a", f"atempo={tempo:.2f}"] if 0.5 <= tempo < 1.0 else []
    return await _ffmpeg(["-f", "wav", "-i", "pipe:0", *slow, "-ac", "1", "-ar", "48000", "-c:a", "libopus",
                          "-b:a", "32k", "-application", "voip", "-f", "ogg", "pipe:1"], wav_data)


async def to_wav16k(audio: bytes) -> bytes:
    """أي صوت (بصمة OGG) ← WAV 16kHz للتحويل لنص."""
    return await _ffmpeg(["-i", "pipe:0", "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"], audio)


def status_line() -> str:
    if not configured():
        return "ما فيه مفاتيح صوت"
    labels = {"gemini": "Gemini", "groq": "Groq"}
    line = " ← ".join(labels[name] for name in order())
    count = len(_numbered(os.environ, "GEMINI_API_KEY")) if order()[:1] == ["gemini"] else len(list(groq_keys(os.environ)))
    if count:
        pools = key_pools(count)
        nums = lambda items: "،".join(str(i + 1) for i in items)  # noqa: E731
        line += f" | مفاتيح المكالمة: {nums(pools['call'])} · نايا صوت: {nums(pools['note'])}"
    extra = f" | آخر شغّال: {LAST_OK['provider']}" if LAST_OK["provider"] else ""
    return f"{line} | اليوم {used_today()}/{daily_limit()}{extra}"
