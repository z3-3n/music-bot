#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🎵 بوت موسيقى تلجرام
Pyrogram (PyrogramMod) + PyTgCalls + yt-dlp + Groq

كل المفاتيح تُقرأ من متغيرات البيئة فقط (أو من ملف .env محلي):
BOT_TOKEN, API_ID, API_HASH, SESSION_STRING, GROQ_API_KEY
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import os
import random
import re
import secrets
import shutil
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

try:  # ملف .env اختياري (للتجربة المحلية)
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

# ⚠️ لازم ننشئ الـ event loop قبل إنشاء العملاء (PyTgCalls يحفظ الـ loop وقت الإنشاء)
LOOP = asyncio.new_event_loop()
asyncio.set_event_loop(LOOP)

import aiohttp  # noqa: E402
from pyrogram import Client, enums, filters, idle  # noqa: E402
from pyrogram.errors import (  # noqa: E402
    ChatAdminRequired,
    FloodWait,
    InviteRequestSent,
    MessageNotModified,
    RPCError,
    UserAlreadyParticipant,
    UserNotParticipant,
)
from pyrogram.types import (  # noqa: E402
    BotCommand,
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from pytgcalls import PyTgCalls  # noqa: E402
from pytgcalls import filters as call_filters  # noqa: E402
from pytgcalls.exceptions import NoActiveGroupCall, NotInCallError  # noqa: E402
from pytgcalls.types import (  # noqa: E402
    AudioQuality,
    ChatUpdate,
    GroupCallConfig,
    GroupCallParticipant,
    UpdatedGroupCallParticipant,
    MediaStream,
    StreamEnded,
)
from yt_dlp import YoutubeDL  # noqa: E402

# ═══════════════════════════ السجلات ═══════════════════════════
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
for _noisy in ("pyrogram", "pytgcalls", "ntgcalls", "aiohttp"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
log = logging.getLogger("music-bot")


# ═══════════════════════════ الإعدادات ═══════════════════════════
def env_str(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def env_int(name: str, default: int = 0) -> int:
    value = env_str(name)
    try:
        return int(value) if value else default
    except ValueError:
        log.warning("قيمة غير صحيحة للمتغير %s: %r", name, value)
        return default


def env_bool(name: str, default: bool = False) -> bool:
    value = env_str(name).lower()
    if not value:
        return default
    return value in ("1", "true", "yes", "on", "نعم")


BOT_TOKEN = env_str("BOT_TOKEN")
API_ID = env_int("API_ID")
API_HASH = env_str("API_HASH")
SESSION_STRING = env_str("SESSION_STRING")
GROQ_API_KEY = env_str("GROQ_API_KEY")

# اختيارية
GROQ_MODEL = env_str("GROQ_MODEL", "llama-3.3-70b-versatile")
LOG_CHAT_ID = env_int("LOG_CHAT_ID")          # قروب السجل (Log) — ايدي يبدأ بـ -100
MUTE_MINUTES = env_int("MUTE_MINUTES", 60)    # مدة الميوت بالدقائق (0 = دائم)
MAX_DURATION = env_int("MAX_DURATION", 3600)  # أقصى مدة للمقطع بالثواني (0 = بلا حد)
ADMIN_ONLY = env_bool("ADMIN_ONLY", False)    # التحكم بالتشغيل للمشرفين فقط
COOKIES_FILE = env_str("COOKIES_FILE", "cookies.txt")

BASE_DIR = Path(__file__).resolve().parent
DOWNLOADS_DIR = BASE_DIR / "downloads"
SESSIONS_DIR = BASE_DIR / "sessions"
FAVORITES_FILE = BASE_DIR / "favorites.json"
WORDS_FILE = BASE_DIR / "words.txt"
WARNINGS_FILE = BASE_DIR / "warnings.json"
if COOKIES_FILE and not os.path.isabs(COOKIES_FILE):
    COOKIES_FILE = str(BASE_DIR / COOKIES_FILE)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
SEARCH_PAGE_SIZE = 5
SEARCH_RESULTS = 25
FAV_PAGE_SIZE = 8
MAX_FAVORITES = 300
SEEK_STEP = 10

_missing = [
    name
    for name, value in (
        ("BOT_TOKEN", BOT_TOKEN),
        ("API_ID", API_ID),
        ("API_HASH", API_HASH),
        ("SESSION_STRING", SESSION_STRING),
    )
    if not value
]
if _missing:
    log.critical(
        "❌ متغيرات البيئة التالية ناقصة: %s — انسخ .env.example وعبّي القيم "
        "أو أضفها من لوحة الاستضافة (Startup / Variables).",
        ", ".join(_missing),
    )
    sys.exit(1)
if not GROQ_API_KEY:
    log.warning("⚠️ GROQ_API_KEY غير موجود — البحث الذكي في (يوت) بيشتغل كبحث عادي.")

DOWNLOADS_DIR.mkdir(exist_ok=True)
SESSIONS_DIR.mkdir(exist_ok=True)


# ═══════════════════════════ ffmpeg / deno ═══════════════════════════
def ensure_ffmpeg() -> bool:
    """PyTgCalls يحتاج ffmpeg و ffprobe. إذا الاستضافة ما فيها، ننزّل نسخة ثابتة."""
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return True
    try:
        import static_ffmpeg

        log.info("⬇️ ffmpeg غير موجود بالنظام — جاري تجهيز نسخة static-ffmpeg ...")
        static_ffmpeg.add_paths(weak=True)
    except Exception as exc:  # noqa: BLE001
        log.error("ffmpeg غير موجود ومكتبة static-ffmpeg غير مثبّتة (%s)", exc)
    ok = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    if not ok:
        log.error("❌ ffmpeg/ffprobe غير متوفر — التشغيل في المكالمة ما راح يشتغل.")
    return ok


def find_deno() -> str | None:
    """yt-dlp يحتاج JS runtime (deno) لروابط يوتيوب. نستخدم حزمة deno من pip."""
    path = shutil.which("deno")
    if path:
        return path
    try:
        import deno

        return deno.find_deno_bin()
    except Exception:  # noqa: BLE001
        return None


DENO_PATH = find_deno()


# ═══════════════════════════ العملاء ═══════════════════════════
bot = Client(
    name=f"bot_{BOT_TOKEN.split(':', 1)[0]}",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    workdir=str(SESSIONS_DIR),
)
assistant = Client(
    name="assistant",
    api_id=API_ID,
    api_hash=API_HASH,
    session_string=SESSION_STRING,
    in_memory=True,
    no_updates=False,
)
calls = PyTgCalls(assistant)

ASSISTANT_ID = 0
ASSISTANT_USERNAME = ""
BOT_USERNAME = ""


# ═══════════════════════════ أدوات عامة ═══════════════════════════
class BotError(Exception):
    """خطأ برسالة عربية جاهزة للعرض للمستخدم."""


def esc(text) -> str:
    return html.escape(str(text or ""), quote=False)


def fmt_time(seconds: int | float | None) -> str:
    seconds = int(seconds or 0)
    if seconds <= 0:
        return "غير معروف"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_clock(seconds: int | float | None) -> str:
    seconds = max(0, int(seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def short(text: str, limit: int = 40) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def mention(user_id: int, name: str) -> str:
    if not user_id:
        return esc(name or "مجهول")
    return f'<a href="tg://user?id={user_id}">{esc(name or "عضو")}</a>'


def user_name(user) -> str:
    if not user:
        return "مجهول"
    name = " ".join(x for x in (user.first_name, user.last_name) if x)
    return name or (user.username or str(user.id))


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data[:64])


URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def find_url(text: str | None) -> str | None:
    if not text:
        return None
    match = URL_RE.search(text)
    return match.group(0) if match else None


async def safe_edit(message: Message | None, text: str, markup=None) -> Message | None:
    if not message:
        return None
    try:
        return await message.edit_text(
            text, reply_markup=markup, disable_web_page_preview=True
        )
    except MessageNotModified:
        return message
    except FloodWait as exc:
        await asyncio.sleep(exc.value)
        return await safe_edit(message, text, markup)
    except RPCError as exc:
        log.debug("تعذّر تعديل الرسالة: %s", exc)
        return None


async def safe_delete(message: Message | None) -> None:
    if not message:
        return
    try:
        await message.delete()
    except RPCError:
        pass


async def reply_or_edit(m: Message, status: Message | None, text: str, markup=None):
    if status:
        edited = await safe_edit(status, text, markup)
        if edited:
            return edited
    return await m.reply_text(text, reply_markup=markup, disable_web_page_preview=True)


# ═══════════════════════════ تخزين JSON ═══════════════════════════
class JsonStore:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict = self._load()

    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception as exc:  # noqa: BLE001
            log.error("ملف %s تالف (%s) — بنبدأ بملف فاضي ونحفظ نسخة احتياطية.", self.path.name, exc)
            try:
                shutil.copy(self.path, f"{self.path}.broken")
            except OSError:
                pass
            return {}

    def save(self) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)


FAVORITES = JsonStore(FAVORITES_FILE)
WARNINGS = JsonStore(WARNINGS_FILE)


# ═══════════════════════════ الأغاني (Track) ═══════════════════════════
@dataclass
class Track:
    title: str
    url: str = ""            # رابط يوتيوب (أو أي موقع يدعمه yt-dlp)
    file_id: str = ""        # ملف تلجرام (صوت/فيديو/فويس)
    duration: int = 0
    performer: str = ""
    requester: str = ""
    requester_id: int = 0
    path: str = ""           # المسار المحلي بعد التحميل
    source: str = ""         # مصدر بديل (مثلاً SoundCloud لو يوتيوب حاظر السيرفر)
    uid: str = field(default_factory=lambda: secrets.token_hex(4))

    @property
    def key(self) -> str:
        return self.url or self.file_id

    def html_title(self) -> str:
        title = esc(short(self.title, 80))
        return f'<a href="{esc(self.url)}">{title}</a>' if self.url else title

    def to_fav(self) -> dict:
        return {
            "title": self.title,
            "url": self.url,
            "file_id": self.file_id,
            "duration": self.duration,
            "performer": self.performer,
            "added": int(time.time()),
        }

    @classmethod
    def from_fav(cls, data: dict, requester: str = "", requester_id: int = 0) -> "Track":
        return cls(
            title=data.get("title") or "بدون عنوان",
            url=data.get("url") or "",
            file_id=data.get("file_id") or "",
            duration=int(data.get("duration") or 0),
            performer=data.get("performer") or "",
            requester=requester,
            requester_id=requester_id,
        )


TRACKS: "OrderedDict[str, Track]" = OrderedDict()


def register(track: Track) -> Track:
    """نحفظ الأغنية بالذاكرة عشان أزرار (❤️ مفضلة / ▶️ تشغيل) تقدر توصل لها."""
    TRACKS[track.uid] = track
    TRACKS.move_to_end(track.uid)
    while len(TRACKS) > 5000:
        TRACKS.popitem(last=False)
    return track


# ═══════════════════════════ yt-dlp ═══════════════════════════
def _ydl_opts(**extra) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "geo_bypass": True,
        "socket_timeout": 20,
        "retries": 3,
        "extractor_retries": 2,
        "noprogress": True,
    }
    if COOKIES_FILE and os.path.isfile(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    if DENO_PATH:
        opts["js_runtimes"] = {"deno": {"path": DENO_PATH}}
    opts.update(extra)
    return opts


def _yt_error_text(exc: Exception) -> str:
    text = str(exc)
    if "Sign in to confirm" in text or "not a bot" in text:
        return "يوتيوب طلب تسجيل دخول (حماية ضد البوتات). أضف ملف cookies.txt — شوف README."
    if "Video unavailable" in text or "Private video" in text:
        return "المقطع غير متاح أو خاص."
    return "تعذّر تحميل المقطع من المصدر."


def ytdl_search(query: str, limit: int = SEARCH_RESULTS) -> list[dict]:
    """بحث سريع في يوتيوب (بدون تحميل)."""
    with YoutubeDL(_ydl_opts(extract_flat="in_playlist", skip_download=True)) as ydl:
        result = ydl.extract_info(f"ytsearch{limit}:{query}", download=False) or {}
    items = []
    for entry in result.get("entries") or []:
        if not entry or not entry.get("id"):
            continue
        if entry.get("live_status") in ("is_live", "is_upcoming"):
            continue
        items.append(
            {
                "id": entry["id"],
                "title": entry.get("title") or "بدون عنوان",
                "duration": int(entry.get("duration") or 0),
                "channel": entry.get("channel") or entry.get("uploader") or "",
                "url": f"https://www.youtube.com/watch?v={entry['id']}",
            }
        )
    return items


YT_BLOCK_MARKERS = ("Sign in to confirm", "not a bot", "confirm your age", "HTTP Error 403", "Requested format is not available")
YT_ALT_CLIENTS = (["android_vr", "tv_simply"], ["web_safari", "mweb"])
SC_FORMAT = "bestaudio[format_id!*=preview]/best[format_id!*=preview]"  # بدون مقاطع الـ 30 ثانية


def _is_youtube(url: str) -> bool:
    return bool(re.search(r"(youtube\.com|youtu\.be)/", url or "")) or not URL_RE.match(url or "")


def _is_blocked(exc: Exception) -> bool:
    text = str(exc)
    return any(marker in text for marker in YT_BLOCK_MARKERS)


def _download_once(url: str, fmt: str = "bestaudio[ext=m4a]/bestaudio/best", **extra) -> tuple[dict, str]:
    opts = _ydl_opts(
        format=fmt,
        outtmpl=str(DOWNLOADS_DIR / "%(extractor_key)s_%(id)s.%(ext)s"),
        default_search="ytsearch",
        **extra,
    )
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            raise BotError("ما لقيت المقطع.")
        if info.get("entries") is not None:
            entries = [e for e in info["entries"] if e]
            if not entries:
                raise BotError("ما لقيت نتائج.")
            info = entries[0]
        if info.get("is_live"):
            raise BotError("البث المباشر غير مدعوم.")
        duration = int(info.get("duration") or 0)
        if MAX_DURATION and duration > MAX_DURATION:
            raise BotError(
                f"مدة المقطع ({fmt_time(duration)}) أطول من الحد المسموح ({fmt_time(MAX_DURATION)})."
            )
        filename = ydl.prepare_filename(info)
        if not os.path.exists(filename):
            info = ydl.process_ie_result(info, download=True)
            downloads = info.get("requested_downloads") or []
            filename = downloads[0].get("filepath") if downloads else ydl.prepare_filename(info)
        if not filename or not os.path.exists(filename):
            raise BotError("فشل التحميل.")
        return info, filename


def soundcloud_download(query: str) -> tuple[dict, str] | None:
    """بديل يوتيوب: يدوّر الأغنية في ساوندكلاود (ما فيه حماية ضد السيرفرات)."""
    query = re.sub(r"[\(\[].*?[\)\]]", " ", query or "")  # نشيل (Official Video) [HD] ...
    query = re.sub(r"(?i)\b(official|video|audio|lyrics|clip|hd|4k|mv)\b|فيديو|كليب|حصري|اوديو", " ", query)
    query = " ".join(query.split())[:100]
    if not query:
        return None
    try:
        with YoutubeDL(_ydl_opts(extract_flat="in_playlist", skip_download=True)) as ydl:
            result = ydl.extract_info(f"scsearch6:{query}", download=False) or {}
    except Exception as exc:  # noqa: BLE001
        log.warning("SoundCloud search: %s", exc)
        return None
    for entry in result.get("entries") or []:
        url = (entry or {}).get("url") or (entry or {}).get("webpage_url")
        if not url:
            continue
        try:
            info, path = _download_once(url, SC_FORMAT)
        except BotError:
            continue
        except Exception as exc:  # noqa: BLE001
            log.debug("SoundCloud item skipped: %s", exc)
            continue
        info["_source"] = "SoundCloud"
        return info, path
    return None


def ytdl_download(url: str, fallback_query: str = "") -> tuple[dict, str]:
    """تحميل الصوت فقط. يرجّع (المعلومات, المسار).
    لو يوتيوب حظر السيرفر: يجرّب عملاء يوتيوب ثانيين ← بعدها ساوندكلاود."""
    try:
        return _download_once(url)
    except BotError:
        raise
    except Exception as exc:  # noqa: BLE001
        first_error = exc
        log.warning("yt-dlp: %s", str(exc)[:300])

    if _is_youtube(url) and _is_blocked(first_error):
        for clients in YT_ALT_CLIENTS:
            try:
                info, path = _download_once(url, extractor_args={"youtube": {"player_client": clients}})
                log.info("✅ نجح التحميل من يوتيوب بالعملاء %s", clients)
                return info, path
            except BotError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.debug("YouTube clients %s failed: %s", clients, str(exc)[:200])

        query = fallback_query or ("" if URL_RE.match(url) else url)
        if query:
            log.info("🔁 يوتيوب حاظر السيرفر — جاري البحث في SoundCloud عن: %s", query)
            found = soundcloud_download(query)
            if found:
                return found
        raise BotError(
            "يوتيوب حاظر السيرفر حالياً وما لقيت الأغنية في SoundCloud. "
            "جرّب اسم ثاني، أو أضف ملف cookies.txt (الطريقة في README)."
        ) from first_error

    raise BotError(_yt_error_text(first_error)) from first_error


async def prepare(track: Track) -> str:
    """يتأكد إن الأغنية محمّلة محلياً ويرجّع مسارها."""
    if track.path and os.path.exists(track.path):
        return track.path

    if track.file_id:
        name = DOWNLOADS_DIR / f"tg_{hashlib.md5(track.file_id.encode()).hexdigest()[:16]}"
        if name.exists() and name.stat().st_size > 0:
            track.path = str(name)
            return track.path
        try:
            path = await bot.download_media(track.file_id, file_name=str(name))
            if path and os.path.exists(path):
                track.path = str(path)
                return track.path
        except Exception as exc:  # noqa: BLE001
            log.warning("فشل تحميل ملف تلجرام: %s", exc)
            if not track.url:
                raise BotError("تعذّر تحميل الملف من تلجرام.") from exc

    if not track.url:
        raise BotError("ما فيه مصدر للأغنية.")

    fallback = "" if track.title == track.url else track.title
    info, path = await asyncio.to_thread(ytdl_download, track.url, fallback)
    track.path = path
    if info.get("_source"):
        track.source = info["_source"]
        track.title = info.get("title") or track.title
        track.duration = int(info.get("duration") or 0) or track.duration
        track.performer = info.get("uploader") or track.performer
    track.url = info.get("webpage_url") or track.url
    if not track.title or track.title == track.url:
        track.title = info.get("title") or track.title
    track.duration = track.duration or int(info.get("duration") or 0)
    track.performer = track.performer or info.get("uploader") or info.get("channel") or ""
    return track.path


def track_from_media(message: Message, requester) -> Track | None:
    """ينشئ Track من رسالة فيها صوت/فويس/فيديو/ملف صوتي."""
    media = (
        message.audio
        or message.voice
        or message.video
        or message.video_note
        or (
            message.document
            if message.document
            and (message.document.mime_type or "").split("/")[0] in ("audio", "video")
            else None
        )
    )
    if not media:
        return None
    title = (
        getattr(media, "title", None)
        or getattr(media, "file_name", None)
        or ("رسالة صوتية" if message.voice else "ملف صوتي")
    )
    performer = getattr(media, "performer", None) or ""
    if performer and getattr(media, "title", None):
        title = f"{performer} - {title}"
    return register(
        Track(
            title=title,
            file_id=media.file_id,
            duration=int(getattr(media, "duration", 0) or 0),
            performer=performer,
            requester=user_name(requester),
            requester_id=requester.id if requester else 0,
        )
    )


# ═══════════════════════════ Groq (البحث الذكي) ═══════════════════════════
async def groq_json(system: str, user: str, max_tokens: int = 300) -> dict | None:
    if not GROQ_API_KEY:
        return None
    payload = {
        "model": GROQ_MODEL,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(GROQ_URL, json=payload, headers=headers) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200:
                    log.warning("Groq HTTP %s: %s", resp.status, str(data)[:300])
                    return None
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:  # noqa: BLE001
        log.warning("Groq فشل: %s", exc)
        return None


GUESS_PROMPT = (
    "أنت خبير موسيقى عربية وخليجية ويمنية وعالمية. المستخدم بيعطيك اسم أغنية ناقص، "
    "أو فيه أخطاء إملائية، أو مجرد تلميح (مقطع من الكلمات، اسم الفنان، وصف، لهجة). "
    "خمّن الأغنية الحقيقية الأكثر احتمالاً. أجب بـ JSON فقط بهذا الشكل: "
    '{"song": "اسم الأغنية", "artist": "اسم الفنان", '
    '"query": "أفضل نص بحث في يوتيوب للوصول للأغنية الأصلية", "confidence": 0.0}. '
    "اكتب أسماء الأغاني العربية بالحروف العربية. إذا ما عرفت، خلّ query هو نص المستخدم بعد تصحيحه."
)

PICK_PROMPT = (
    "أنت تختار أفضل نتيجة يوتيوب تطابق طلب المستخدم. فضّل النسخة الأصلية الرسمية "
    "(Official / الفيديو الرسمي / الصوت الأصلي) للفنان الصحيح، وتجنّب الكفرات والريمكس "
    "والبث المباشر والمقاطع الطويلة جداً إلا إذا طلبها المستخدم. "
    'أجب بـ JSON فقط: {"index": رقم_النتيجة}'
)


async def smart_search(hint: str) -> tuple[dict | None, dict | None]:
    """يفهم التلميح بالذكاء الاصطناعي، يبحث في يوتيوب، ويختار أنسب نتيجة."""
    guess = await groq_json(GUESS_PROMPT, hint)
    query = (guess or {}).get("query") or hint
    results = await asyncio.to_thread(ytdl_search, str(query), 8)
    if not results and query != hint:
        results = await asyncio.to_thread(ytdl_search, hint, 8)
    if not results:
        return None, guess
    index = 0
    if GROQ_API_KEY and len(results) > 1:
        listing = "\n".join(
            f"{i}. {r['title']} | القناة: {r['channel']} | المدة: {fmt_time(r['duration'])}"
            for i, r in enumerate(results)
        )
        guessed = ""
        if guess and guess.get("song"):
            guessed = f"\nالتخمين: {guess.get('song')} - {guess.get('artist', '')}"
        pick = await groq_json(PICK_PROMPT, f"طلب المستخدم: {hint}{guessed}\n\nالنتائج:\n{listing}", 50)
        try:
            index = int((pick or {}).get("index", 0))
        except (TypeError, ValueError):
            index = 0
        if not 0 <= index < len(results):
            index = 0
    return results[index], guess


# ═══════════════════════════ حالة كل قروب ═══════════════════════════
LOOP_NAMES = {0: "بدون", 1: "اغنية واحدة", 2: "الكل"}
LOOP_BUTTONS = {0: "➡️ تكرار: بدون", 1: "🔂 تكرار: اغنية", 2: "🔁 تكرار: الكل"}


class ChatState:
    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.queue: list[Track] = []
        self.current: Track | None = None
        self.loop_mode = 0           # 0 بدون → 1 اغنية واحدة → 2 الكل
        self.paused = False
        self.offset = 0.0            # من وين بدأ التشغيل (بعد التقديم/التأخير)
        self.started_at = 0.0
        self.paused_at = 0.0
        self.ignore_end_until = 0.0  # تجاهل حدث انتهاء البث القديم عند التبديل
        self.panel: Message | None = None
        self.lock = asyncio.Lock()
        self.drops: list[float] = []  # أوقات خروج المساعد المفاجئ من المكالمة

    def mark_started(self, offset: float = 0) -> None:
        self.offset = float(offset)
        self.started_at = time.monotonic()
        self.paused = False
        self.paused_at = 0.0

    def mark_paused(self) -> None:
        if not self.paused:
            self.paused = True
            self.paused_at = time.monotonic()

    def mark_resumed(self) -> None:
        if self.paused:
            self.started_at += time.monotonic() - self.paused_at
            self.paused = False
            self.paused_at = 0.0

    def position(self) -> int:
        if not self.current:
            return 0
        now = self.paused_at if self.paused else time.monotonic()
        return max(0, int(self.offset + now - self.started_at))


STATES: dict[int, ChatState] = {}


def get_state(chat_id: int) -> ChatState:
    if chat_id not in STATES:
        STATES[chat_id] = ChatState(chat_id)
    return STATES[chat_id]


def file_in_use(path: str) -> bool:
    for st in STATES.values():
        for track in ([st.current] if st.current else []) + st.queue:
            if track.path == path:
                return True
    return False


def cleanup_track(track: Track | None) -> None:
    """يحذف ملف الأغنية إذا ما عاد أحد يستخدمه (توفير مساحة الاستضافة)."""
    if not track or not track.path or file_in_use(track.path):
        return
    try:
        os.remove(track.path)
    except OSError:
        pass
    track.path = ""


def clear_downloads() -> None:
    for item in DOWNLOADS_DIR.iterdir():
        try:
            if item.is_file():
                item.unlink()
        except OSError:
            pass


# ═══════════════════════════ لوحة التحكم ═══════════════════════════
def panel_text(st: ChatState) -> str:
    track = st.current
    status = "⏸ متوقف مؤقتاً" if st.paused else "▶️ يتم التشغيل الآن"
    lines = [
        f"<b>{status}</b>",
        "",
        f"🎵 <b>{track.html_title()}</b>",
        f"⏱ المدة: {fmt_time(track.duration)}",
        f"👤 بطلب: {mention(track.requester_id, track.requester)}",
        *([f"🎧 المصدر: {track.source}"] if track.source else []),
        f"🔁 التكرار: {LOOP_NAMES[st.loop_mode]}  •  📜 بالانتظار: {len(st.queue)}",
    ]
    return "\n".join(lines)


def panel_markup(st: ChatState) -> InlineKeyboardMarkup:
    uid = st.current.uid if st.current else "0"
    return InlineKeyboardMarkup(
        [
            [
                btn("▶️ تشغيل", "c:resume"),
                btn("⏸ ايقاف مؤقت", "c:pause"),
            ],
            [
                btn("⏭ تخطي", "c:skip"),
                btn("⏹ ايقاف", "c:stop"),
            ],
            [
                btn("⏪ -10 ث", "c:back"),
                btn("🔄 من البداية", "c:replay"),
                btn("⏩ +10 ث", "c:fwd"),
            ],
            [
                btn(LOOP_BUTTONS[st.loop_mode], "c:loop"),
                btn("🔀 عشوائي", "c:shuffle"),
            ],
            [
                btn("📜 قائمة الانتظار", "c:queue"),
                btn("❤️ مفضلة", f"fv:{uid}"),
            ],
        ]
    )


def track_markup(track: Track, with_play: bool = False) -> InlineKeyboardMarkup:
    row = [btn("❤️ مفضلة", f"fv:{track.uid}")]
    if with_play:
        row.insert(0, btn("▶️ شغّل بالمكالمة", f"pl:{track.uid}"))
    return InlineKeyboardMarkup([row])


async def refresh_panel(st: ChatState) -> None:
    if st.panel and st.current:
        await safe_edit(st.panel, panel_text(st), panel_markup(st))


async def show_panel(st: ChatState, status: Message | None = None) -> None:
    old = st.panel
    text, markup = panel_text(st), panel_markup(st)
    panel = None
    if status:
        panel = await safe_edit(status, text, markup)
    if not panel:
        try:
            panel = await bot.send_message(
                st.chat_id, text, reply_markup=markup, disable_web_page_preview=True
            )
        except RPCError as exc:
            log.warning("تعذّر إرسال لوحة التشغيل: %s", exc)
    if old and panel and old.id != panel.id:
        await safe_delete(old)
    st.panel = panel


def queue_text(st: ChatState) -> str:
    if not st.current:
        return "📭 ما فيه شي يشتغل حالياً."
    lines = [
        "📜 <b>قائمة التشغيل</b>",
        "",
        f"▶️ <b>الآن:</b> {st.current.html_title()} "
        f"[{fmt_clock(st.position())} / {fmt_time(st.current.duration)}]",
    ]
    if st.queue:
        lines.append("")
        lines.append(f"⏳ <b>بالانتظار ({len(st.queue)}):</b>")
        for i, track in enumerate(st.queue[:15], 1):
            lines.append(f"{i}. {esc(short(track.title, 50))} — {fmt_time(track.duration)}")
        if len(st.queue) > 15:
            lines.append(f"… و {len(st.queue) - 15} أغنية ثانية")
    else:
        lines.append("\nالقائمة فاضية بعد هذي الأغنية.")
    lines.append(f"\n🔁 التكرار: {LOOP_NAMES[st.loop_mode]}")
    return "\n".join(lines)


# ═══════════════════════════ المساعد (الحساب اللي يدخل المكالمة) ═══════════════════════════
ASSISTANT_READY: set[int] = set()


async def cache_assistant_peer(chat_id: int) -> None:
    try:
        await assistant.resolve_peer(chat_id)
        return
    except Exception:  # noqa: BLE001
        pass
    async for dialog in assistant.get_dialogs():
        if dialog.chat and dialog.chat.id == chat_id:
            return


async def ensure_assistant(chat_id: int) -> None:
    """يتأكد إن حساب المساعد موجود بالقروب، ولو مو موجود يضيفه برابط دعوة."""
    if chat_id in ASSISTANT_READY:
        return
    need_join = False
    try:
        member = await bot.get_chat_member(chat_id, ASSISTANT_ID)
        if member.status == enums.ChatMemberStatus.BANNED:
            try:
                await bot.unban_chat_member(chat_id, ASSISTANT_ID)
            except ChatAdminRequired as exc:
                raise BotError("حساب المساعد محظور بالقروب، فكّوا الحظر عنه أو ارفعوني مشرف.") from exc
            need_join = True
        elif member.status == enums.ChatMemberStatus.LEFT:
            need_join = True
    except UserNotParticipant:
        need_join = True
    except BotError:
        raise
    except RPCError as exc:
        log.debug("get_chat_member(assistant): %s", exc)
        need_join = True

    if need_join:
        try:
            chat = await bot.get_chat(chat_id)
            link = chat.username or chat.invite_link
            if not link:
                link = await bot.export_chat_invite_link(chat_id)
        except ChatAdminRequired as exc:
            raise BotError(
                "لازم ترفعوني مشرف بصلاحية (دعوة المستخدمين) عشان أضيف حساب المساعد"
                f"{' @' + ASSISTANT_USERNAME if ASSISTANT_USERNAME else ''}، أو ضيفوه يدوياً."
            ) from exc
        try:
            await assistant.join_chat(link)
        except UserAlreadyParticipant:
            pass
        except InviteRequestSent:
            try:
                await bot.approve_chat_join_request(chat_id, ASSISTANT_ID)
            except RPCError as exc:
                raise BotError("وافقوا على طلب انضمام حساب المساعد للقروب.") from exc
        except RPCError as exc:
            raise BotError(f"تعذّر إضافة حساب المساعد للقروب: {exc.MESSAGE if hasattr(exc, 'MESSAGE') else exc}") from exc
        await asyncio.sleep(1)

    await cache_assistant_peer(chat_id)
    ASSISTANT_READY.add(chat_id)


# ═══════════════════════════ التشغيل ═══════════════════════════
async def stream(st: ChatState, track: Track, seek: int = 0) -> None:
    path = await prepare(track)
    st.ignore_end_until = time.monotonic() + 5
    media = MediaStream(
        path,
        audio_parameters=AudioQuality.HIGH,
        video_flags=MediaStream.Flags.IGNORE,
        ffmpeg_parameters=f"-ss {int(seek)}" if seek > 0 else None,
    )
    await calls.play(st.chat_id, media, GroupCallConfig(auto_start=True))
    st.ignore_end_until = time.monotonic() + 1.5


async def start_track(st: ChatState, track: Track, status: Message | None = None) -> str:
    """يشغّل أغنية. يرجّع: ok / skip (مشكلة بالأغنية) / fatal (مشكلة بالمكالمة)."""
    try:
        await stream(st, track)
    except BotError as exc:
        await notify(st.chat_id, f"❌ {esc(short(track.title, 60))}: {esc(exc)}", status)
        return "skip"
    except NoActiveGroupCall:
        await notify(
            st.chat_id,
            "❌ ما فيه مكالمة صوتية شغالة، ومافي صلاحية لحساب المساعد يفتحها.\n"
            "افتحوا المكالمة الصوتية أو ارفعوا حساب المساعد مشرف (إدارة المكالمات).",
            status,
        )
        return "fatal"
    except ChatAdminRequired:
        await notify(st.chat_id, "❌ حساب المساعد يحتاج صلاحية إدارة المكالمات الصوتية.", status)
        return "fatal"
    except FileNotFoundError:
        await notify(st.chat_id, f"❌ ملف الأغنية غير موجود: {esc(short(track.title, 60))}", status)
        return "skip"
    except Exception as exc:  # noqa: BLE001
        log.exception("خطأ أثناء التشغيل")
        await notify(st.chat_id, f"❌ صار خطأ أثناء التشغيل:\n<code>{esc(str(exc)[:300])}</code>", status)
        return "fatal"
    st.current = track
    st.mark_started(0)
    await show_panel(st, status)
    return "ok"


async def notify(chat_id: int, text: str, status: Message | None = None) -> None:
    if status and await safe_edit(status, text):
        return
    try:
        await bot.send_message(chat_id, text, disable_web_page_preview=True)
    except RPCError:
        pass


async def leave(chat_id: int) -> None:
    try:
        await calls.leave_call(chat_id)
    except (NotInCallError, NoActiveGroupCall):
        pass
    except Exception as exc:  # noqa: BLE001
        log.debug("leave_call: %s", exc)


async def reset_state(st: ChatState, text: str, do_leave: bool = True) -> None:
    old_tracks = ([st.current] if st.current else []) + st.queue
    st.current = None
    st.queue = []
    st.paused = False
    if do_leave:
        await leave(st.chat_id)
    if st.panel:
        await safe_edit(st.panel, text)
        st.panel = None
    for track in old_tracks:
        cleanup_track(track)


async def play_next(chat_id: int, skip: bool = False, from_event: bool = False) -> None:
    st = STATES.get(chat_id)
    if not st:
        return
    async with st.lock:
        if from_event and (not st.current or time.monotonic() < st.ignore_end_until):
            return  # حدث قديم وصل أثناء تبديل/تقديم الأغنية
        attempts = len(st.queue) + 2
        while attempts > 0:
            attempts -= 1
            prev = st.current
            if prev and st.loop_mode == 1 and not skip:
                nxt = prev
            else:
                if prev and st.loop_mode == 2:
                    st.queue.append(prev)
                if not st.queue:
                    await reset_state(st, "✅ انتهت قائمة التشغيل، طلعت من المكالمة.")
                    return
                nxt = st.queue.pop(0)
            st.current = None
            skip = False
            result = await start_track(st, nxt)
            if result == "ok":
                if prev is not nxt:
                    cleanup_track(prev)
                return
            cleanup_track(prev)
            if result == "fatal":
                await reset_state(st, "⏹ توقف التشغيل.")
                return
        await reset_state(st, "⏹ توقف التشغيل (تعذّر تشغيل الأغاني).")


async def enqueue(chat_id: int, track: Track, status: Message | None) -> None:
    """يشغّل الأغنية فوراً لو ما فيه تشغيل، أو يضيفها لقائمة الانتظار."""
    st = get_state(chat_id)
    try:
        await ensure_assistant(chat_id)
        if status:
            await safe_edit(status, f"⬇️ جاري تجهيز: <b>{esc(short(track.title, 60))}</b>")
        await prepare(track)
    except BotError as exc:
        await notify(chat_id, f"❌ {esc(exc)}", status)
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("فشل التجهيز")
        await notify(chat_id, f"❌ فشل التجهيز: <code>{esc(str(exc)[:200])}</code>", status)
        return

    async with st.lock:
        if st.current:
            st.queue.append(track)
            text = (
                f"➕ <b>تمت الإضافة لقائمة الانتظار</b> (#{len(st.queue)})\n\n"
                f"🎵 {track.html_title()}\n"
                f"⏱ المدة: {fmt_time(track.duration)}\n"
                f"👤 بطلب: {mention(track.requester_id, track.requester)}"
            )
            if not status or not await safe_edit(status, text, track_markup(track)):
                await bot.send_message(
                    chat_id, text, reply_markup=track_markup(track), disable_web_page_preview=True
                )
            await refresh_panel(st)
            return
        result = await start_track(st, track, status)
        if result != "ok":
            cleanup_track(track)


async def enqueue_many(chat_id: int, tracks: list[Track], status: Message | None) -> None:
    """يضيف عدة أغاني (تشغيل الكل من المفضلة). التحميل يصير وقت دور كل أغنية."""
    if not tracks:
        return
    first, rest = tracks[0], tracks[1:]
    st = get_state(chat_id)
    if st.current:
        async with st.lock:
            st.queue.extend(tracks)
        await notify(chat_id, f"➕ تمت إضافة {len(tracks)} أغنية لقائمة الانتظار.", status)
        await refresh_panel(st)
        return
    await enqueue(chat_id, first, status)
    if rest:
        async with st.lock:
            st.queue.extend(rest)
        await refresh_panel(st)


async def deliver_audio(chat_id: int, track: Track, reply_to: int | None, status: Message | None, caption_extra: str = "") -> None:
    """يرسل الأغنية كملف صوتي (للخاص وأمر يوت)."""
    try:
        if status:
            await safe_edit(status, f"⬇️ جاري تحميل: <b>{esc(short(track.title, 60))}</b>")
        await prepare(track)
        caption = (
            f"🎵 <b>{track.html_title()}</b>\n"
            f"⏱ المدة: {fmt_time(track.duration)}"
        )
        if track.requester:
            caption += f"\n👤 بطلب: {mention(track.requester_id, track.requester)}"
        caption += caption_extra
        sent = await bot.send_audio(
            chat_id,
            track.path,
            caption=caption,
            duration=track.duration,
            performer=short(track.performer, 60) or None,
            title=short(track.title, 60),
            reply_to_message_id=reply_to,
            reply_markup=None if chat_id > 0 else track_markup(track, with_play=True),
        )
        if sent and sent.audio:  # نحفظ file_id عشان المرات الجاية ما نحمّل من يوتيوب
            track.file_id = sent.audio.file_id
        await safe_delete(status)
    except BotError as exc:
        await notify(chat_id, f"❌ {esc(exc)}", status)
    except Exception as exc:  # noqa: BLE001
        log.exception("فشل إرسال الملف الصوتي")
        await notify(chat_id, f"❌ فشل الإرسال: <code>{esc(str(exc)[:200])}</code>", status)
    finally:
        cleanup_track(track)


def is_private(message: Message) -> bool:
    return message.chat.type in (enums.ChatType.PRIVATE, enums.ChatType.BOT)


async def play_track_here(message: Message, track: Track, status: Message | None, reply_to: int | None = None) -> None:
    """بالقروب: تشغيل بالمكالمة. بالخاص: إرسال الملف الصوتي."""
    if is_private(message):
        await deliver_audio(message.chat.id, track, reply_to, status)
    else:
        await enqueue(message.chat.id, track, status)


# ═══════════════════════════ المفضلة ═══════════════════════════
def fav_list(user_id: int) -> list[dict]:
    return FAVORITES.data.get(str(user_id), [])


def fav_add(user_id: int, track: Track) -> str:
    items = FAVORITES.data.setdefault(str(user_id), [])
    key = track.key
    for item in items:
        if (item.get("url") or item.get("file_id")) == key or (
            track.file_id and item.get("file_id") == track.file_id
        ):
            if track.file_id and not item.get("file_id"):
                item["file_id"] = track.file_id
                FAVORITES.save()
            return "exists"
    if len(items) >= MAX_FAVORITES:
        return "full"
    items.append(track.to_fav())
    FAVORITES.save()
    return "added"


def fav_remove(user_id: int, index: int) -> dict | None:
    items = FAVORITES.data.get(str(user_id), [])
    if 0 <= index < len(items):
        removed = items.pop(index)
        if not items:
            FAVORITES.data.pop(str(user_id), None)
        FAVORITES.save()
        return removed
    return None


def fav_page(user_id: int, name: str, page: int, delete_mode: bool = False):
    items = fav_list(user_id)
    if not items:
        return (
            f"💔 {mention(user_id, name)} ما عندك أغاني بالمفضلة.\n"
            "اضغط زر ❤️ مفضلة تحت أي أغنية عشان تنحفظ لك.",
            None,
        )
    pages = max(1, (len(items) + FAV_PAGE_SIZE - 1) // FAV_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * FAV_PAGE_SIZE
    mode = 1 if delete_mode else 0
    rows = []
    for i, item in enumerate(items[start : start + FAV_PAGE_SIZE], start):
        label = f"{i + 1}. {short(item.get('title'), 38)}"
        if delete_mode:
            rows.append([btn(f"🗑 {label}", f"fd:{user_id}:{i}:{page}")])
        else:
            rows.append([btn(f"🎵 {label}", f"fp:{user_id}:{i}")])
    nav = []
    if page > 0:
        nav.append(btn("⬅️ السابق", f"fl:{user_id}:{page - 1}:{mode}"))
    if page < pages - 1:
        nav.append(btn("التالي ➡️", f"fl:{user_id}:{page + 1}:{mode}"))
    if nav:
        rows.append(nav)
    if delete_mode:
        rows.append([btn("✅ تم (رجوع للقائمة)", f"fl:{user_id}:{page}:0")])
    else:
        rows.append([btn("🗑 مسح اغنية", f"fl:{user_id}:{page}:1")])
        rows.append([btn(f"▶️ تشغيل الكل ({len(items)})", f"fa:{user_id}")])
    if delete_mode:
        header = "🗑 <b>اضغط على الأغنية اللي تبي تمسحها من مفضلتك</b>"
        hint = ""
    else:
        header = "❤️ <b>مفضلاتي</b>"
        hint = "\n🎵 اضغط أي أغنية تنضاف لقائمة الانتظار (وتشتغل فوراً لو ما فيه شي شغال)"
    text = (
        f"{header}\n👤 {mention(user_id, name)} — {len(items)} أغنية\n"
        f"📄 صفحة {page + 1} من {pages}{hint}"
    )
    return text, InlineKeyboardMarkup(rows)


# ═══════════════════════════ البحث بالأزرار ═══════════════════════════
SEARCHES: "OrderedDict[str, dict]" = OrderedDict()


def search_page(sid: str, page: int):
    data = SEARCHES.get(sid)
    if not data:
        return "⌛ انتهت صلاحية البحث، ابحث من جديد.", None
    results = data["results"]
    pages = max(1, (len(results) + SEARCH_PAGE_SIZE - 1) // SEARCH_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * SEARCH_PAGE_SIZE
    rows = []
    for i, item in enumerate(results[start : start + SEARCH_PAGE_SIZE], start):
        rows.append(
            [btn(f"{i + 1}. {short(item['title'], 34)} ({fmt_time(item['duration'])})", f"sp:{sid}:{i}")]
        )
    nav = []
    if page > 0:
        nav.append(btn("⬅️ السابق", f"sn:{sid}:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("التالي ➡️", f"sn:{sid}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("❌ إغلاق", "x")])
    text = (
        f"🔎 نتائج البحث عن: <b>{esc(short(data['query'], 60))}</b>\n"
        f"📄 صفحة {page + 1} من {pages} — اضغط على أي أغنية لتشغيلها"
    )
    return text, InlineKeyboardMarkup(rows)


# ═══════════════════════════ الأوامر (عربي + انجليزي) ═══════════════════════════
PREFIXES = ("/", "!", ".")
# أوامر عربية تشتغل بدون "/" كمان (مثال: يوت فيروز)
BARE_ALLOWED = {"يوت", "بحث", "شغل", "تشغيل", "مفضلاتي", "مفضلتي", "تخطي", "ايقاف", "القائمة", "الانتظار"}


def parse_command(text: str | None) -> tuple[str, str, bool] | None:
    if not text:
        return None
    text = text.strip()
    if not text:
        return None
    has_prefix = text[0] in PREFIXES
    if has_prefix:
        text = text[1:]
    parts = text.split(maxsplit=1)
    if not parts:
        return None
    cmd = parts[0].lower()
    if "@" in cmd:
        cmd, _, target = cmd.partition("@")
        if target and BOT_USERNAME and target != BOT_USERNAME.lower():
            return None
    args = parts[1].strip() if len(parts) > 1 else ""
    return cmd, args, has_prefix


def cmd_args(message: Message) -> str:
    parsed = parse_command(message.text or message.caption)
    return parsed[1] if parsed else ""


def is_bare(message: Message) -> bool:
    parsed = parse_command(message.text or message.caption)
    return bool(parsed and not parsed[2])


def command(*names: str):
    names_set = {n.lower() for n in names}

    async def func(flt, _client, message: Message):
        parsed = parse_command(message.text or message.caption)
        if not parsed:
            return False
        cmd, _, has_prefix = parsed
        if cmd not in flt.names:
            return False
        return has_prefix or (cmd in BARE_ALLOWED and bool(message.text))

    return filters.create(func, "ArabicCommand", names=names_set)


HELP_TEXT = """🎵 <b>بوت الموسيقى — الأوامر</b>

<b>▶️ التشغيل بالمكالمة الصوتية:</b>
• <code>/play</code> أو <code>/شغل</code> + اسم/رابط
• رد على أغنية أو ملف صوتي واكتب <code>/شغل</code> أو <code>/play</code>
• <code>/queue</code> أو <code>/القائمة</code> — قائمة الانتظار
• <code>/skip</code> <code>/تخطي</code> • <code>/stop</code> <code>/ايقاف</code>
• <code>/pause</code> <code>/مؤقت</code> • <code>/resume</code> <code>/كمل</code>

<b>🔎 البحث:</b>
• <code>يوت</code> + اسم أو تلميح — بحث ذكي بالـ AI ويرسل لك الأغنية
• <code>بحث</code> + كلمة — 5 نتائج بأزرار مع التالي/السابق

<b>❤️ المفضلة (داخل القروب):</b>
• زر ❤️ مفضلة تحت أي أغنية يحفظها لك أنت بس
• <code>/مفضلاتي</code> — أغانيك بأزرار، اضغط أي أغنية تنضاف لقائمة الانتظار
• تحت القائمة: التالي/السابق • 🗑 مسح اغنية • ▶️ تشغيل الكل

<b>🛡 الحماية:</b> السب = تنبيه ← ميوت ← طرد
• للمشرفين: <code>/تحذيرات</code> و <code>/سماح</code> بالرد على العضو

<b>🆔</b> <code>/ايدي</code> — يعطيك ايدي القروب (لقروب السجل)"""


@bot.on_message(command("start", "help", "مساعدة", "الاوامر", "اوامر"))
async def cmd_help(client: Client, m: Message):
    markup = None
    if is_private(m) and BOT_USERNAME:
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("➕ أضفني لقروبك", url=f"https://t.me/{BOT_USERNAME}?startgroup=true")]]
        )
    await m.reply_text(HELP_TEXT, reply_markup=markup, disable_web_page_preview=True)


@bot.on_message(command("play", "p", "شغل", "تشغيل"))
async def cmd_play(client: Client, m: Message):
    args = cmd_args(m)
    reply = m.reply_to_message
    requester = m.from_user
    track: Track | None = None
    query = ""

    if reply:  # تشغيل بالرد على أغنية / ملف صوتي
        track = track_from_media(reply, requester)
    if not track:
        query = args
        if not query and reply:  # رد على رسالة نصية فيها رابط أو اسم أغنية
            query = find_url(reply.text or reply.caption) or (reply.text or reply.caption or "").strip()

    if not track and not query:
        if is_bare(m):
            return  # كلمة "شغل" لحالها بدون رد — نتجاهلها
        await m.reply_text(
            "🎵 الاستخدام:\n• <code>/شغل اسم الأغنية</code>\n• <code>/play رابط</code>\n"
            "• أو رد على أغنية/ملف صوتي واكتب <code>/شغل</code>"
        )
        return

    status = await m.reply_text("🔎 جاري البحث ...")
    if not track:
        url = find_url(query)
        if url:
            track = Track(title=url, url=url)
        else:
            try:
                results = await asyncio.to_thread(ytdl_search, query, 1)
            except Exception as exc:  # noqa: BLE001
                log.warning("بحث: %s", exc)
                results = []
            if not results:
                await safe_edit(status, f"❌ ما لقيت شي باسم: <b>{esc(short(query, 60))}</b>")
                return
            r = results[0]
            track = Track(title=r["title"], url=r["url"], duration=r["duration"], performer=r["channel"])
        track.requester = user_name(requester)
        track.requester_id = requester.id if requester else 0
        register(track)

    await play_track_here(m, track, status, reply_to=m.id)


@bot.on_message(command("yt", "يوت", "song"))
async def cmd_yt(client: Client, m: Message):
    hint = cmd_args(m)
    if not hint and m.reply_to_message:
        hint = (m.reply_to_message.text or m.reply_to_message.caption or "").strip()
    if not hint:
        if not is_bare(m):
            await m.reply_text("🎧 اكتب: <code>يوت</code> + اسم الأغنية أو أي تلميح عنها\nمثال: <code>يوت اغنية فيروز الصباح</code>")
        return
    status = await m.reply_text(f"🤖 جاري فهم طلبك والبحث عن: <b>{esc(short(hint, 60))}</b> ...")

    url = find_url(hint)
    guess = None
    if url:
        track = Track(title=url, url=url)
    else:
        try:
            result, guess = await smart_search(hint)
        except Exception as exc:  # noqa: BLE001
            log.warning("smart_search: %s", exc)
            result = None
        if not result:
            await safe_edit(status, f"❌ ما لقيت أغنية تطابق: <b>{esc(short(hint, 60))}</b>")
            return
        track = Track(
            title=result["title"],
            url=result["url"],
            duration=result["duration"],
            performer=result["channel"],
        )
    track.requester = user_name(m.from_user)
    track.requester_id = m.from_user.id if m.from_user else 0
    register(track)

    extra = ""
    if guess and guess.get("song"):
        artist = guess.get("artist") or ""
        extra = f"\n🤖 فهمت إنك تقصد: <i>{esc(guess['song'])}{' - ' + esc(artist) if artist else ''}</i>"
    await deliver_audio(m.chat.id, track, m.id, status, extra)


@bot.on_message(command("search", "s", "بحث"))
async def cmd_search(client: Client, m: Message):
    query = cmd_args(m)
    if not query:
        if not is_bare(m):
            await m.reply_text("🔎 اكتب: <code>بحث</code> + كلمة\nمثال: <code>بحث عبدالمجيد عبدالله</code>")
        return
    status = await m.reply_text(f"🔎 جاري البحث عن: <b>{esc(short(query, 60))}</b> ...")
    try:
        results = await asyncio.to_thread(ytdl_search, query, SEARCH_RESULTS)
    except Exception as exc:  # noqa: BLE001
        log.warning("search: %s", exc)
        results = []
    if not results:
        await safe_edit(status, "❌ ما لقيت نتائج.")
        return
    sid = secrets.token_hex(4)
    SEARCHES[sid] = {"query": query, "results": results, "user": m.from_user.id if m.from_user else 0}
    while len(SEARCHES) > 500:
        SEARCHES.popitem(last=False)
    text, markup = search_page(sid, 0)
    await safe_edit(status, text, markup)


@bot.on_message(command("queue", "q", "القائمة", "الانتظار", "قائمة"))
async def cmd_queue(client: Client, m: Message):
    st = STATES.get(m.chat.id)
    text = queue_text(st) if st else "📭 ما فيه شي يشتغل حالياً."
    await m.reply_text(text, disable_web_page_preview=True)


FAV_GROUP_ONLY = (
    "❤️ المفضلة كلها تشتغل داخل القروب:\n"
    "• زر ❤️ مفضلة تحت الأغنية يحفظها لك\n"
    "• اكتب /مفضلاتي بالقروب تطلع لك أغانيك بأزرار\n"
    "• تضغط أي أغنية تنضاف لقائمة الانتظار، وتحت القائمة زر ▶️ تشغيل الكل"
)


def add_to_group_markup() -> InlineKeyboardMarkup | None:
    if not BOT_USERNAME:
        return None
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("➕ أضفني لقروبك", url=f"https://t.me/{BOT_USERNAME}?startgroup=true")]]
    )


@bot.on_message(command("favorites", "fav", "favs", "مفضلاتي", "مفضلتي", "المفضلة"))
async def cmd_favorites(client: Client, m: Message):
    if not m.from_user:
        return
    if is_private(m):
        await m.reply_text(FAV_GROUP_ONLY, reply_markup=add_to_group_markup())
        return
    text, markup = fav_page(m.from_user.id, user_name(m.from_user), 0)
    await m.reply_text(text, reply_markup=markup, disable_web_page_preview=True)


async def can_control(chat_id: int, user_id: int) -> bool:
    if not ADMIN_ONLY:
        return True
    st = STATES.get(chat_id)
    if st and st.current and st.current.requester_id == user_id:
        return True
    return await is_admin(chat_id, user_id)


async def control_action(chat_id: int, user_id: int, action: str) -> tuple[str, bool]:
    """ينفّذ أمر تحكم. يرجّع (نص الرد, تنبيه منبثق؟)."""
    st = STATES.get(chat_id)
    if not st or not st.current:
        return "📭 ما فيه شي يشتغل حالياً.", True
    if action not in ("queue",) and not await can_control(chat_id, user_id):
        return "🚫 التحكم للمشرفين وصاحب الطلب بس.", True

    if action == "pause":
        if st.paused:
            return "⏸ متوقف مؤقتاً أصلاً.", False
        await calls.pause(chat_id)
        st.mark_paused()
        await refresh_panel(st)
        return "⏸ تم الإيقاف المؤقت.", False

    if action == "resume":
        if not st.paused:
            return "▶️ شغّال أصلاً.", False
        await calls.resume(chat_id)
        st.mark_resumed()
        await refresh_panel(st)
        return "▶️ تم استئناف التشغيل.", False

    if action == "skip":
        await play_next(chat_id, skip=True)
        return "⏭ تم التخطي.", False

    if action == "stop":
        async with st.lock:
            await reset_state(st, "⏹ تم إيقاف التشغيل ومسح القائمة.")
        return "⏹ تم الإيقاف.", False

    if action in ("replay", "fwd", "back"):
        async with st.lock:
            if not st.current:
                return "📭 ما فيه شي يشتغل.", True
            if action == "replay":
                target = 0
            else:
                step = SEEK_STEP if action == "fwd" else -SEEK_STEP
                target = st.position() + step
                if st.current.duration:
                    if action == "fwd" and target >= st.current.duration - 5:
                        return "⏩ قربنا من النهاية، ما أقدر أقدّم أكثر.", True
                    target = min(target, st.current.duration - 5)
                target = max(0, target)
            try:
                await stream(st, st.current, seek=target)
            except Exception as exc:  # noqa: BLE001
                log.warning("seek: %s", exc)
                return "❌ تعذّر التقديم/التأخير.", True
            st.mark_started(target)
        await refresh_panel(st)
        if action == "replay":
            return "🔄 رجعنا من البداية.", False
        return f"{'⏩' if action == 'fwd' else '⏪'} الموضع الحالي: {fmt_clock(target)}", False

    if action == "loop":
        st.loop_mode = (st.loop_mode + 1) % 3
        await refresh_panel(st)
        return f"🔁 التكرار: {LOOP_NAMES[st.loop_mode]}", False

    if action == "shuffle":
        if len(st.queue) < 2:
            return "🔀 لازم يكون بالانتظار أغنيتين أو أكثر.", True
        random.shuffle(st.queue)
        await refresh_panel(st)
        return "🔀 تم خلط قائمة الانتظار.", False

    return "❔ أمر غير معروف.", True


async def run_control_command(m: Message, action: str):
    if is_private(m):
        await m.reply_text("هذا الأمر يشتغل بالقروبات بس.")
        return
    text, _ = await control_action(m.chat.id, m.from_user.id if m.from_user else 0, action)
    await m.reply_text(text)


@bot.on_message(command("skip", "next", "تخطي", "التالي"))
async def cmd_skip(_, m: Message):
    await run_control_command(m, "skip")


@bot.on_message(command("stop", "end", "ايقاف", "إيقاف", "وقف", "انهاء"))
async def cmd_stop(_, m: Message):
    await run_control_command(m, "stop")


@bot.on_message(command("pause", "مؤقت", "توقف"))
async def cmd_pause(_, m: Message):
    await run_control_command(m, "pause")


@bot.on_message(command("resume", "كمل", "استئناف", "استمرار"))
async def cmd_resume(_, m: Message):
    await run_control_command(m, "resume")


@bot.on_message(command("loop", "repeat", "تكرار"))
async def cmd_loop(_, m: Message):
    await run_control_command(m, "loop")


@bot.on_message(command("shuffle", "عشوائي"))
async def cmd_shuffle(_, m: Message):
    await run_control_command(m, "shuffle")


# ═══════════════════════════ الأزرار (Callbacks) ═══════════════════════════
async def answer(cq: CallbackQuery, text: str = "", alert: bool = False) -> None:
    try:
        await cq.answer(text[:190], show_alert=alert)
    except RPCError:
        pass


@bot.on_callback_query()
async def on_callback(client: Client, cq: CallbackQuery):
    data = cq.data or ""
    if isinstance(data, bytes):
        data = data.decode(errors="ignore")
    parts = data.split(":")
    kind = parts[0]
    user = cq.from_user
    message = cq.message
    try:
        # ── لوحة التحكم
        if kind == "c" and len(parts) == 2 and message:
            if parts[1] == "queue":
                st = STATES.get(message.chat.id)
                await answer(cq)
                await message.reply_text(
                    queue_text(st) if st else "📭 ما فيه شي يشتغل حالياً.",
                    reply_markup=InlineKeyboardMarkup([[btn("❌ إغلاق", "x")]]),
                    disable_web_page_preview=True,
                )
                return
            text, alert = await control_action(message.chat.id, user.id, parts[1])
            await answer(cq, text, alert)
            return

        # ── إغلاق رسالة
        if kind == "x":
            await answer(cq)
            await safe_delete(message)
            return

        # ── ❤️ إضافة للمفضلة (لكل عضو لحاله)
        if kind == "fv" and len(parts) == 2:
            if message and is_private(message):
                await answer(cq, "❤️ الإضافة للمفضلة تكون من داخل القروب.", True)
                return
            track = TRACKS.get(parts[1])
            if not track:
                await answer(cq, "⌛ الزر قديم (البوت أعاد التشغيل). اطلب الأغنية من جديد.", True)
                return
            result = fav_add(user.id, track)
            if result == "added":
                await answer(cq, f"❤️ انحفظت بمفضلتك: {short(track.title, 60)}", False)
            elif result == "exists":
                await answer(cq, "💡 هذي الأغنية موجودة بمفضلتك من قبل.", False)
            else:
                await answer(cq, f"📦 وصلت الحد الأقصى ({MAX_FAVORITES}). امسح بعض الأغاني.", True)
            return

        # ── ▶️ تشغيل أغنية من رسالة الملف الصوتي
        if kind == "pl" and len(parts) == 2 and message:
            track = TRACKS.get(parts[1])
            if not track:
                await answer(cq, "⌛ الزر قديم. اطلب الأغنية من جديد.", True)
                return
            if is_private(message):
                await answer(cq, "🎧 التشغيل بالمكالمة يشتغل بالقروبات بس.", True)
                return
            await answer(cq, "⏳ جاري التشغيل ...")
            new = register(
                Track(
                    title=track.title, url=track.url, file_id=track.file_id,
                    duration=track.duration, performer=track.performer,
                    requester=user_name(user), requester_id=user.id,
                )
            )
            status = await message.reply_text("⏳ جاري التجهيز ...")
            await enqueue(message.chat.id, new, status)
            return

        # ── قائمة المفضلة: صفحات / وضع المسح
        if kind in ("fl", "fp", "fd", "fa"):
            if not message or is_private(message):
                await answer(cq, "❤️ التحكم بالمفضلة يكون من داخل القروب، اكتب /مفضلاتي هناك.", True)
                return
            owner = int(parts[1]) if len(parts) > 1 and parts[1].lstrip("-").isdigit() else 0
            if user.id != owner:
                await answer(cq, "🔒 هذي مفضلات عضو ثاني. اكتب /مفضلاتي عشان تشوف مفضلاتك.", True)
                return
            name = user_name(user)

            if kind == "fl":
                page = int(parts[2]) if len(parts) > 2 else 0
                delete_mode = len(parts) > 3 and parts[3] == "1"
                text, markup = fav_page(owner, name, page, delete_mode)
                await safe_edit(message, text, markup)
                await answer(cq)
                return

            if kind == "fd":
                index, page = int(parts[2]), int(parts[3])
                removed = fav_remove(owner, index)
                await answer(cq, f"🗑 انمسحت: {short(removed['title'], 60)}" if removed else "❔ الأغنية مو موجودة.")
                text, markup = fav_page(owner, name, page, delete_mode=bool(fav_list(owner)))
                await safe_edit(message, text, markup)
                return

            items = fav_list(owner)
            if kind == "fp":
                index = int(parts[2])
                if not 0 <= index < len(items):
                    await answer(cq, "❔ الأغنية مو موجودة، افتح /مفضلاتي من جديد.", True)
                    return
                track = register(Track.from_fav(items[index], name, owner))
                st = STATES.get(message.chat.id)
                busy = bool(st and st.current)
                await answer(cq, f"{'➕ للانتظار' if busy else '▶️ تشغيل'}: {short(track.title, 60)}")
                status = await message.reply_text(
                    f"⏳ {mention(owner, name)} — جاري تجهيز: <b>{esc(short(track.title, 60))}</b>"
                )
                await enqueue(message.chat.id, track, status)
                return

            if kind == "fa":
                if not items:
                    await answer(cq, "💔 مفضلتك فاضية.", True)
                    return
                tracks = [register(Track.from_fav(item, name, owner)) for item in items]
                await answer(cq, f"▶️ تشغيل {len(tracks)} أغنية ...")
                status = await message.reply_text(f"⏳ جاري تجهيز {len(tracks)} أغنية من مفضلتك ...")
                await enqueue_many(message.chat.id, tracks, status)
                return

        # ── نتائج البحث
        if kind == "sn" and len(parts) == 3:
            text, markup = search_page(parts[1], int(parts[2]))
            await safe_edit(message, text, markup)
            await answer(cq)
            return

        if kind == "sp" and len(parts) == 3 and message:
            data_ = SEARCHES.get(parts[1])
            index = int(parts[2])
            if not data_ or not 0 <= index < len(data_["results"]):
                await answer(cq, "⌛ انتهت صلاحية البحث، ابحث من جديد.", True)
                return
            r = data_["results"][index]
            track = register(
                Track(
                    title=r["title"], url=r["url"], duration=r["duration"], performer=r["channel"],
                    requester=user_name(user), requester_id=user.id,
                )
            )
            await answer(cq, f"▶️ {short(track.title, 60)}")
            status = await message.reply_text("⏳ جاري التجهيز ...")
            await play_track_here(message, track, status)
            return

        await answer(cq)
    except FloodWait as exc:
        await answer(cq, f"⏳ انتظر {exc.value} ثانية.", True)
    except Exception as exc:  # noqa: BLE001
        log.exception("callback error")
        await answer(cq, f"❌ خطأ: {str(exc)[:150]}", True)


# ═══════════════════════════ الحماية من السب ═══════════════════════════
_AR_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_INVISIBLE = re.compile(r"[\u200B-\u200F\u202A-\u202E\u2060-\u2064\uFEFF]")
_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي", "گ": "ك", "ک": "ك", "ی": "ي"})
# بادئات/لواحق مختارة بعناية عشان ما نمسك كلمات عادية (مثل: بكس، زبون)
_PREFIX = r"(?:وال|ال|يا|و)?"
_SUFFIX = r"(?:ه|ها|هم|ك|كم|ين|ات|s|es|ed|er|ing)?"


def normalize(text: str) -> str:
    text = _INVISIBLE.sub("", text or "")
    text = _AR_DIACRITICS.sub("", text)
    text = text.lower().translate(_AR_MAP)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _word_pattern(word: str) -> str:
    """كل حرف ممكن يتكرر (كلللب = كلب)، وبين كلمات العبارة أي مسافة."""
    pieces = []
    for token in word.split():
        groups = re.findall(r"((.)\2*)", token)
        pieces.append("".join(f"{re.escape(ch)}{{{len(run)},}}" for run, ch in groups))
    return r"\s+".join(pieces)


class WordFilter:
    def __init__(self, path: Path):
        self.path = path
        self.mtime = None
        self.patterns: list[tuple[str, re.Pattern]] = []

    def _reload_if_changed(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self.patterns, self.mtime = [], None
            return
        if mtime == self.mtime:
            return
        self.mtime = mtime
        patterns = []
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                word = line.strip()
                if not word or word.startswith("#"):
                    continue
                norm = normalize(word)
                if not norm:
                    continue
                regex = re.compile(rf"(?<!\w){_PREFIX}{_word_pattern(norm)}{_SUFFIX}(?!\w)")
                patterns.append((word, regex))
        self.patterns = patterns
        log.info("🛡 تم تحميل %d كلمة من words.txt", len(patterns))

    def check(self, text: str) -> str | None:
        self._reload_if_changed()
        if not self.patterns or not text:
            return None
        norm = normalize(text)
        for word, regex in self.patterns:
            if regex.search(norm):
                return word
        return None


WORD_FILTER = WordFilter(WORDS_FILE)
ADMIN_CACHE: dict[int, tuple[float, set[int]]] = {}


async def is_admin(chat_id: int, user_id: int) -> bool:
    cached = ADMIN_CACHE.get(chat_id)
    if not cached or time.monotonic() - cached[0] > 300:
        admins: set[int] = set()
        try:
            async for member in bot.get_chat_members(chat_id, filter=enums.ChatMembersFilter.ADMINISTRATORS):
                if member.user:
                    admins.add(member.user.id)
        except RPCError as exc:
            log.debug("get admins: %s", exc)
        cached = (time.monotonic(), admins)
        ADMIN_CACHE[chat_id] = cached
    return user_id in cached[1]


def warn_count(chat_id: int, user_id: int) -> int:
    return int(WARNINGS.data.get(str(chat_id), {}).get(str(user_id), 0))


def set_warn(chat_id: int, user_id: int, value: int) -> None:
    chat = WARNINGS.data.setdefault(str(chat_id), {})
    if value <= 0:
        chat.pop(str(user_id), None)
        if not chat:
            WARNINGS.data.pop(str(chat_id), None)
    else:
        chat[str(user_id)] = value
    WARNINGS.save()


LOG_CHAT_OK = False


async def resolve_log_chat() -> None:
    """يتأكد من قروب السجل. لو الايدي ناقص -100 يجرّبه تلقائياً."""
    global LOG_CHAT_ID, LOG_CHAT_OK
    if not LOG_CHAT_ID:
        log.info("ℹ️ LOG_CHAT_ID فاضي — سجل الحماية متوقف. اكتب /ايدي في قروب السجل وحط الرقم في .env")
        return
    candidates = [LOG_CHAT_ID]
    raw = str(abs(LOG_CHAT_ID))
    if not raw.startswith("100"):
        candidates.append(int(f"-100{raw}"))
    for chat_id in candidates:
        try:
            chat = await bot.get_chat(chat_id)
        except RPCError:
            continue
        if chat_id != LOG_CHAT_ID:
            log.warning("ℹ️ الايدي الصحيح لقروب السجل هو %s — عدّل LOG_CHAT_ID في .env", chat_id)
        LOG_CHAT_ID, LOG_CHAT_OK = chat_id, True
        log.info("✅ قروب السجل: %s (%s)", chat.title, chat_id)
        return
    log.warning(
        "⚠️ ما قدرت أوصل لقروب السجل %s. تأكد إن البوت عضو فيه (ومشرف)، "
        "واكتب /ايدي داخل القروب عشان تاخذ الرقم الصحيح.",
        LOG_CHAT_ID,
    )


async def send_log(text: str) -> None:
    if not LOG_CHAT_ID:
        return
    try:
        await bot.send_message(LOG_CHAT_ID, text, disable_web_page_preview=True)
    except RPCError as exc:
        log.warning("تعذّر الإرسال لقروب السجل (%s): %s", LOG_CHAT_ID, exc)


@bot.on_message(command("id", "ايدي", "الايدي"))
async def cmd_id(_, m: Message):
    lines = [f"🆔 ايدي هذي المحادثة: <code>{m.chat.id}</code>"]
    if m.from_user:
        lines.append(f"👤 ايديك: <code>{m.from_user.id}</code>")
    if m.reply_to_message and m.reply_to_message.from_user:
        target = m.reply_to_message.from_user
        lines.append(f"↩️ ايدي {mention(target.id, user_name(target))}: <code>{target.id}</code>")
    if not is_private(m):
        lines.append("\n💡 لقروب السجل: انسخ ايدي المحادثة وحطه في <code>LOG_CHAT_ID</code> داخل ملف .env")
    await m.reply_text("\n".join(lines))


async def moderate(client: Client, m: Message):
    user = m.from_user
    if not user or user.is_bot or m.sender_chat:
        return
    text = m.text or m.caption
    if not text:
        return
    word = WORD_FILTER.check(text)
    if not word:
        return
    chat_id = m.chat.id
    if await is_admin(chat_id, user.id) or user.id == ASSISTANT_ID:
        return

    try:
        await m.delete()
    except RPCError:
        pass

    count = warn_count(chat_id, user.id) + 1
    who = mention(user.id, user_name(user))
    action = ""
    try:
        if count == 1:
            set_warn(chat_id, user.id, 1)
            action = "⚠️ تنبيه أول"
            await bot.send_message(
                chat_id,
                f"⚠️ {who} <b>تنبيه أول!</b>\nالسب ممنوع بالقروب. المرة الجاية <b>ميوت</b> 🔇",
            )
        elif count == 2:
            set_warn(chat_id, user.id, 2)
            until = datetime.now() + timedelta(minutes=MUTE_MINUTES) if MUTE_MINUTES > 0 else None
            if until:
                await bot.restrict_chat_member(chat_id, user.id, ChatPermissions(can_send_messages=False), until)
            else:
                await bot.restrict_chat_member(chat_id, user.id, ChatPermissions(can_send_messages=False))
            duration = f"لمدة {MUTE_MINUTES} دقيقة" if MUTE_MINUTES > 0 else "بشكل دائم"
            action = f"🔇 ميوت {duration}"
            await bot.send_message(
                chat_id,
                f"🔇 {who} <b>تم كتمك {duration}</b> بسبب تكرار السب.\nالمرة الجاية <b>طرد</b> 🚫",
            )
        else:
            set_warn(chat_id, user.id, 0)
            await bot.ban_chat_member(chat_id, user.id)
            await asyncio.sleep(1)
            try:
                await bot.unban_chat_member(chat_id, user.id)  # طرد (يقدر يرجع برابط)
            except RPCError:
                pass
            action = "🚫 طرد"
            await bot.send_message(chat_id, f"🚫 {who} <b>تم طرده</b> بسبب تكرار السب للمرة الثالثة.")
    except ChatAdminRequired:
        action += " (❌ البوت يحتاج صلاحيات مشرف: حذف + حظر)"
        await bot.send_message(chat_id, "❌ أحتاج صلاحيات مشرف (حذف الرسائل + حظر الأعضاء) عشان الحماية تشتغل.")
    except RPCError as exc:
        action += f" (❌ {exc})"
        log.warning("moderation: %s", exc)

    chat_title = esc(m.chat.title or str(chat_id))
    await send_log(
        "🛡 <b>سجل الحماية</b>\n\n"
        f"👥 القروب: {chat_title} (<code>{chat_id}</code>)\n"
        f"👤 العضو: {who} (<code>{user.id}</code>)\n"
        f"🔢 المخالفة رقم: {count}\n"
        f"⚖️ الإجراء: {action}\n"
        f"🔤 الكلمة: <tg-spoiler>{esc(word)}</tg-spoiler>\n"
        f"💬 الرسالة: <tg-spoiler>{esc(short(text, 300))}</tg-spoiler>\n"
        f"🕒 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    )
    m.stop_propagation()


@bot.on_message(filters.group & (filters.text | filters.caption), group=-1)
async def on_group_message(client: Client, m: Message):
    await moderate(client, m)


@bot.on_edited_message(filters.group & (filters.text | filters.caption), group=-1)
async def on_group_edit(client: Client, m: Message):
    await moderate(client, m)


@bot.on_message(command("warns", "تحذيرات") & filters.group)
async def cmd_warns(_, m: Message):
    target = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    if not target:
        return
    count = warn_count(m.chat.id, target.id)
    await m.reply_text(f"📋 {mention(target.id, user_name(target))} عنده {count} من 3 مخالفات.")


@bot.on_message(command("unwarn", "سماح", "مسح_التحذيرات") & filters.group)
async def cmd_unwarn(_, m: Message):
    if not m.from_user or not await is_admin(m.chat.id, m.from_user.id):
        await m.reply_text("🚫 هذا الأمر للمشرفين بس.")
        return
    if not m.reply_to_message or not m.reply_to_message.from_user:
        await m.reply_text("↩️ رد على رسالة العضو واكتب /سماح")
        return
    target = m.reply_to_message.from_user
    set_warn(m.chat.id, target.id, 0)
    try:
        await bot.restrict_chat_member(
            m.chat.id,
            target.id,
            ChatPermissions(
                can_send_messages=True, can_send_media_messages=True, can_send_other_messages=True,
                can_send_polls=True, can_add_web_page_previews=True, can_invite_users=True,
            ),
        )
    except RPCError:
        pass
    await m.reply_text(f"✅ تم مسح مخالفات {mention(target.id, user_name(target))} وفك الكتم.")
    await send_log(f"✅ <b>سماح</b>: {mention(m.from_user.id, user_name(m.from_user))} مسح مخالفات "
                   f"{mention(target.id, user_name(target))} في {esc(m.chat.title)} (<code>{m.chat.id}</code>)")


# ═══════════════════════════ أحداث المكالمة ═══════════════════════════
@calls.on_update(call_filters.stream_end(StreamEnded.Type.AUDIO))
async def on_stream_end(_, update: StreamEnded):
    st = STATES.get(update.chat_id)
    if not st or not st.current:
        return
    if time.monotonic() < st.ignore_end_until:
        return
    await play_next(update.chat_id, from_event=True)


@calls.on_update(call_filters.chat_update(ChatUpdate.Status.LEFT_CALL))
async def on_left_call(_, update: ChatUpdate):
    st = STATES.get(update.chat_id)
    if st and st.current:
        await reset_state(st, "⏹ المكالمة انقفلت أو انطرد حساب المساعد — توقف التشغيل.", do_leave=False)
    if update.status & ChatUpdate.Status.KICKED or update.status & ChatUpdate.Status.LEFT_GROUP:
        ASSISTANT_READY.discard(update.chat_id)


DROP_HELP = (
    "⏹ حساب المساعد طلع من المكالمة أكثر من مرة، فوقفت التشغيل.\n\n"
    "<b>الأسباب الشائعة:</b>\n"
    "• حساب المساعد هو نفس حسابك وأنت داخل المكالمة من جوالك — تلجرام يسمح بدخول "
    "<b>جهاز واحد بس</b> لكل حساب، فيطرد واحد منكم. الحل: استخدم رقم ثاني للمساعد.\n"
    "• مشرف طرد حساب المساعد من المكالمة.\n"
    "• مشكلة في اتصال السيرفر."
)


async def handle_call_drop(chat_id: int, kicked: bool = False) -> None:
    """المساعد طلع من المكالمة فجأة: نرجّعه ونكمل من نفس المكان، ولو تكرر نوقف ونشرح السبب."""
    st = STATES.get(chat_id)
    if not st or not st.current or st.lock.locked():
        return
    async with st.lock:
        if not st.current or time.monotonic() < st.ignore_end_until:
            return
        now = time.monotonic()
        st.drops = [t for t in st.drops if now - t < 120] + [now]
        log.warning("⚠️ حساب المساعد طلع من مكالمة %s (kicked=%s, مرات=%d)", chat_id, kicked, len(st.drops))
        if kicked:
            await reset_state(st, "⏹ مشرف طرد حساب المساعد من المكالمة — توقف التشغيل.")
            return
        if len(st.drops) > 2:
            await reset_state(st, DROP_HELP)
            return
        position = st.position()
        try:
            await stream(st, st.current, seek=position)
        except Exception as exc:  # noqa: BLE001
            log.warning("rejoin failed: %s", exc)
            await reset_state(st, DROP_HELP)
            return
        st.mark_started(position)
    await refresh_panel(st)
    await notify(chat_id, f"🔄 حساب المساعد طلع من المكالمة — رجّعته وكمّلت من {fmt_clock(position)}")


@calls.on_update(call_filters.call_participant(GroupCallParticipant.Action.LEFT | GroupCallParticipant.Action.KICKED))
async def on_participant_left(_, update: UpdatedGroupCallParticipant):
    if not ASSISTANT_ID or update.participant.user_id != ASSISTANT_ID:
        return
    kicked = bool(update.action & GroupCallParticipant.Action.KICKED)
    await asyncio.sleep(1)
    await handle_call_drop(update.chat_id, kicked)


async def call_watchdog() -> None:
    """كل 6 ثواني: يتأكد إن المساعد فعلاً داخل المكالمة في كل قروب شغّال فيه (لو انقطع الاتصال بصمت)."""
    while True:
        await asyncio.sleep(6)
        try:
            active = await calls.group_calls
        except Exception as exc:  # noqa: BLE001
            log.debug("watchdog: %s", exc)
            continue
        for chat_id, st in list(STATES.items()):
            if (
                st.current
                and not st.lock.locked()
                and time.monotonic() > st.ignore_end_until + 4
                and chat_id not in active
            ):
                try:
                    await handle_call_drop(chat_id)
                except Exception:  # noqa: BLE001
                    log.exception("watchdog drop handling")


# ═══════════════════════════ التشغيل الرئيسي ═══════════════════════════
async def main() -> None:
    global ASSISTANT_ID, ASSISTANT_USERNAME, BOT_USERNAME

    await asyncio.to_thread(ensure_ffmpeg)
    if not DENO_PATH:
        log.info("ℹ️ deno غير مثبّت (توفير مساحة) — لو يوتيوب رفض مقاطع، فعّل deno في requirements.txt")
    clear_downloads()

    try:
        await bot.start()
    except Exception as exc:
        exc._stage = "bot"
        raise
    me = await bot.get_me()
    BOT_USERNAME = me.username or ""

    try:
        await calls.start()  # يشغّل حساب المساعد كمان
    except Exception as exc:
        exc._stage = "assistant"
        raise
    assistant_me = await assistant.get_me()
    ASSISTANT_ID = assistant_me.id
    ASSISTANT_USERNAME = assistant_me.username or ""

    try:
        await bot.set_bot_commands(
            [
                BotCommand("play", "تشغيل أغنية (اسم/رابط/رد على ملف)"),
                BotCommand("yt", "بحث ذكي وإرسال الأغنية"),
                BotCommand("search", "بحث بالأزرار"),
                BotCommand("queue", "قائمة الانتظار"),
                BotCommand("favorites", "مفضلاتي"),
                BotCommand("skip", "تخطي"),
                BotCommand("pause", "إيقاف مؤقت"),
                BotCommand("resume", "استئناف"),
                BotCommand("stop", "إيقاف التشغيل"),
                BotCommand("help", "المساعدة"),
            ]
        )
    except RPCError as exc:
        log.warning("set_bot_commands: %s", exc)

    log.info("✅ البوت شغال: @%s | المساعد: %s (%s)", BOT_USERNAME, ASSISTANT_USERNAME or "-", ASSISTANT_ID)
    log.info("Groq (البحث الذكي): %s", "شغال" if GROQ_API_KEY else "متوقف - GROQ_API_KEY فاضي")
    await resolve_log_chat()
    watchdog = asyncio.create_task(call_watchdog())
    if LOG_CHAT_OK:
        await send_log(f"✅ <b>البوت اشتغل</b> — @{BOT_USERNAME}")

    await idle()

    log.info("⏹ جاري الإيقاف ...")
    watchdog.cancel()
    for chat_id in list(STATES):
        await leave(chat_id)
    for client in (bot, assistant):
        try:
            await client.stop()
        except Exception:  # noqa: BLE001
            pass


def explain_startup_error(exc: Exception) -> str | None:
    """يحوّل أخطاء تسجيل الدخول الشائعة لرسائل عربية واضحة."""
    from pyrogram import errors as e

    stage = getattr(exc, "_stage", "")
    if stage == "bot":
        if isinstance(exc, e.UserDeactivated):
            return ("❌ البوت محذوف أو محظور من تلجرام (USER_DEACTIVATED).\n"
                    "   الحل: سوّ بوت جديد من @BotFather بأمر /newbot وحط التوكن الجديد في BOT_TOKEN داخل ملف .env")
        if isinstance(exc, (e.AccessTokenInvalid, e.AccessTokenExpired)):
            return ("❌ توكن البوت غلط أو انتهى (BOT_TOKEN).\n"
                    "   الحل: من @BotFather ← /mybots ← البوت ← API Token ← انسخ التوكن وحطه في .env")
    if stage == "assistant":
        if isinstance(exc, (e.UserDeactivated, e.UserDeactivatedBan)):
            return ("❌ حساب المساعد (صاحب SESSION_STRING) محذوف أو محظور من تلجرام.\n"
                    "   الحل: استخدم حساب ثاني واستخرج له SESSION_STRING جديد (الطريقة في README)")
        if isinstance(exc, (e.AuthKeyUnregistered, e.SessionRevoked, e.SessionExpired, e.AuthKeyDuplicated)):
            return ("❌ SESSION_STRING انتهى أو انحذف (سجّلت خروج من الجهاز؟).\n"
                    "   الحل: استخرج SESSION_STRING جديد وحطه في .env")
    if isinstance(exc, (e.ApiIdInvalid, e.ApiIdPublishedFlood)):
        return "❌ API_ID أو API_HASH غلط. خذهم من https://my.telegram.org ← API development tools"
    if isinstance(exc, e.Unauthorized):
        return f"❌ تلجرام رفض تسجيل الدخول ({'البوت' if stage == 'bot' else 'حساب المساعد'}): {exc}"
    return None


if __name__ == "__main__":
    try:
        LOOP.run_until_complete(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001
        message = explain_startup_error(exc)
        if not message:
            raise
        log.critical("\n\n%s\n", message)
        sys.exit(1)
