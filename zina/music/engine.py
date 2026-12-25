"""محرك الموسيقى داخل زينا.

زينا (aiogram / Bot API) يستقبل الأوامر ويرسل الرسائل والأزرار،
وحساب المساعد (Pyrogram + PyTgCalls) هو اللي يدخل المكالمة ويشغّل الصوت،
لأن تيليجرام ما يسمح للبوتات تدخل المكالمات الصوتية.

لو متغيرات المساعد ناقصة أو المكتبات غير مثبتة، الموسيقى تتعطل بهدوء
وباقي زينا يشتغل عادي.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import logging
import os
import random
import re
import secrets
import shutil
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from functools import partial
from pathlib import Path

from aiogram import Bot

from zina import ai_pool
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
)

try:  # مكتبات المكالمات — لو ناقصة، زينا يكمل بدون موسيقى
    from pyrogram import Client
    from pyrogram.errors import InviteRequestSent, RPCError, UserAlreadyParticipant
    from pytgcalls import PyTgCalls
    from pytgcalls import filters as call_filters
    from pytgcalls.exceptions import NoActiveGroupCall, NotInCallError
    from pytgcalls.types import (
        AudioQuality,
        ChatUpdate,
        GroupCallConfig,
        GroupCallParticipant,
        MediaStream,
        StreamEnded,
        VideoQuality,
    )
    from yt_dlp import YoutubeDL

    LIBS_ERROR: Exception | None = None
except Exception as _exc:  # noqa: BLE001
    LIBS_ERROR = _exc

log = logging.getLogger("zina.music")
for _noisy in ("pyrogram", "pytgcalls", "ntgcalls"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


# ═══════════════════════════ الإعدادات ═══════════════════════════
def _env_int(name: str, default: int = 0) -> int:
    value = (os.getenv(name) or "").strip()
    try:
        return int(value) if value else default
    except ValueError:
        return default


BASE_DIR = Path(__file__).resolve().parents[2]
DOWNLOADS_DIR = BASE_DIR / "downloads"
FAVORITES_FILE = Path(os.getenv("MUSIC_FAVORITES_FILE") or (BASE_DIR / "favorites.json"))
PLAYS_FILE = Path(os.getenv("MUSIC_PLAYS_FILE") or (BASE_DIR / "music_plays.json"))

SEARCH_PAGE_SIZE = 5
SEARCH_RESULTS = 25
FAV_PAGE_SIZE = 8
MAX_FAVORITES = 300          # لكل قائمة
MAX_FAV_LISTS = 20           # قوائم المفضلة لكل عضو
FAV_LIST_NAME_MAX = 30
DEFAULT_FAV_LIST = "مفضلتي"   # اسم القائمة القديمة (قبل تقسيم المفضلة لقوائم)
MAX_PLAY_STATS = 3000
SEEK_STEP = 10
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def _cfg():
    cookies = (os.getenv("COOKIES_FILE") or "cookies.txt").strip()
    if cookies and not os.path.isabs(cookies):
        cookies = str(BASE_DIR / cookies)
    return {
        "api_id": _env_int("API_ID"),
        "api_hash": (os.getenv("API_HASH") or "").strip(),
        "session": (os.getenv("SESSION_STRING") or "").strip(),
        # فاضي = نفس نماذج زينا (AI_MODEL ثم الاحتياطية). llama-3.3-70b صار للمؤسسات فقط بـ Groq.
        "groq_model": (os.getenv("MUSIC_AI_MODEL") or "").strip() or None,
        "max_duration": _env_int("MAX_DURATION", 3600),
        "cookies": cookies,
    }


CFG = _cfg()


# ═══════════════════════════ الحالة العامة ═══════════════════════════
BOT: Bot | None = None
ASSISTANT = None          # pyrogram.Client
CALLS = None              # pytgcalls.PyTgCalls
ASSISTANT_ID = 0
ASSISTANT_USERNAME = ""
ENABLED = False
DISABLED_REASON = "الموسيقى لسا ما اشتغلت."
DENO_PATH: str | None = None
_WATCHDOG: asyncio.Task | None = None
# مراقب سب المكالمات (voice_guard) يستبدل هذي:
KEEP_IN_CALL = lambda chat_id: False  # noqa: E731 — لو True: المساعد يبقى بالمكالمة بعد ما تخلص الأغاني
CALL_RESET_HOOKS: list = []            # تنادى لما المساعد يطلع/ينقطع من مكالمة


def _call_reset(chat_id: int) -> None:
    for hook in list(CALL_RESET_HOOKS):
        try:
            hook(chat_id)
        except Exception:  # noqa: BLE001
            log.exception("call reset hook")


class MusicError(Exception):
    """خطأ برسالة عربية جاهزة للعرض."""


# ═══════════════════════════ أدوات ═══════════════════════════
def esc(text) -> str:
    return html.escape(str(text or ""), quote=False)


def fmt_time(seconds) -> str:
    seconds = int(seconds or 0)
    if seconds <= 0:
        return "غير معروف"
    return fmt_clock(seconds)


def fmt_clock(seconds) -> str:
    seconds = max(0, int(seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def short(text, limit: int = 40) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def mention(user_id: int, name: str) -> str:
    if not user_id:
        return esc(name or "مجهول")
    return f'<a href="tg://user?id={user_id}">{esc(name or "عضو")}</a>'


def user_name(user) -> str:
    if not user:
        return "مجهول"
    return getattr(user, "full_name", None) or "عضو"     # الاسم بس — مش @يوزر ولا آيدي


# ألوان أزرار الميوزك (Bot API 9.4) — مختلفة عن أزرار الأوامر (الأوامر أغلبها أزرق):
#   التحكم بالأغاني: أخضر للتشغيل والتنقل، أحمر للإيقاف.
#   المفضلة ❤️: أحمر (لون القلب)، و«➕ جديدة» و«▶️ تشغيل الكل» أخضر.
GO, STOP, FAV = "success", "danger", "danger"


def btn(text: str, data: str, style: str | None = None) -> InlineKeyboardButton:
    data = "mu:" + data
    extra = {"style": style} if style else {}
    return InlineKeyboardButton(text=text, callback_data=data[:64], **extra)


def kb(rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def find_url(text: str | None) -> str | None:
    match = URL_RE.search(text or "")
    return match.group(0) if match else None


async def send(chat_id: int, text: str, markup=None, reply_to: int | None = None) -> Message | None:
    if not BOT:
        return None
    try:
        return await BOT.send_message(
            chat_id,
            text,
            reply_markup=markup,
            link_preview_options=NO_PREVIEW,
            reply_parameters=ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
            if reply_to else None,
        )
    except TelegramRetryAfter as exc:
        await asyncio.sleep(exc.retry_after)
        return await send(chat_id, text, markup, reply_to)
    except TelegramAPIError as exc:
        log.debug("send failed: %s", exc)
        return None


async def edit(chat_id: int, message_id: int | None, text: str, markup=None) -> bool:
    if not BOT or not message_id:
        return False
    try:
        await BOT.edit_message_text(
            text=text,
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=markup,
            link_preview_options=NO_PREVIEW,
        )
        return True
    except TelegramBadRequest as exc:
        return "not modified" in str(exc).lower()
    except TelegramRetryAfter as exc:
        await asyncio.sleep(exc.retry_after)
        return await edit(chat_id, message_id, text, markup)
    except TelegramAPIError as exc:
        log.debug("edit failed: %s", exc)
        return False


async def delete(chat_id: int, message_id: int | None) -> None:
    if not BOT or not message_id:
        return
    try:
        await BOT.delete_message(chat_id, message_id)
    except TelegramAPIError:
        pass


async def notify(chat_id: int, text: str, status: Message | None = None, markup=None) -> None:
    """يعدّل رسالة الحالة لو موجودة، وإلا يرسل رسالة جديدة."""
    if status and await edit(chat_id, status.message_id, text, markup):
        return
    await send(chat_id, text, markup)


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
PLAYS = JsonStore(PLAYS_FILE)


# ═══════════════════════════ الأغاني ═══════════════════════════
@dataclass
class Track:
    title: str
    url: str = ""            # يوتيوب/ساوندكلاود
    file_id: str = ""        # ملف تلجرام
    duration: int = 0
    performer: str = ""
    requester: str = ""
    requester_id: int = 0
    path: str = ""
    source: str = ""         # مصدر بديل (SoundCloud)
    tg_chat_id: int = 0      # لتحميل الملفات الكبيرة (>20MB) عن طريق المساعد
    tg_message_id: int = 0
    video: bool = False      # «بث»: صوت وصورة بالمكالمة
    uid: str = field(default_factory=lambda: secrets.token_hex(4))
    stream_url: str = ""     # R83: رابط الصوت المباشر (يشتغل بالمكالمة على طول بدون تحميل الملف كامل)
    stream_headers: dict = field(default_factory=dict)
    stream_at: float = 0.0
    timing: tuple = ()       # R84: (التجهيز، التشغيل بالمكالمة) بالثواني — لـ«فحص التحميل»
    query: str = ""          # R86: نص الطلب («شغل اسم») — مفتاح ذاكرة المصدر
    from_memory: bool = False  # R86: الصفحة جات من ذاكرة المصدر (بدون بحث)
    direct_failed: bool = False  # R86: الرابط المباشر انرفض/سكت ← هالأغنية من الملف
    direct_live: bool = False      # R86: آخر تشغيل كان من الرابط المباشر فعلاً (مو الملف)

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

    def copy_for(self, requester: str, requester_id: int) -> "Track":
        return register(Track(
            title=self.title, url=self.url, file_id=self.file_id, duration=self.duration,
            performer=self.performer, source=self.source, requester=requester,
            requester_id=requester_id, tg_chat_id=self.tg_chat_id, tg_message_id=self.tg_message_id,
            video=self.video,
        ))


TRACKS: "OrderedDict[str, Track]" = OrderedDict()


def register(track: Track) -> Track:
    TRACKS[track.uid] = track
    TRACKS.move_to_end(track.uid)
    while len(TRACKS) > 5000:
        TRACKS.popitem(last=False)
    return track


def track_from_media(message: Message, requester) -> Track | None:
    """ينشئ Track من رسالة فيها صوت/فويس/فيديو/ملف صوتي."""
    document = message.document
    if document and (document.mime_type or "").split("/")[0] not in ("audio", "video"):
        document = None
    media = message.audio or message.voice or message.video or message.video_note or document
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
    return register(Track(
        title=title,
        file_id=media.file_id,
        duration=int(getattr(media, "duration", 0) or 0),
        performer=performer,
        requester=user_name(requester),
        requester_id=requester.id if requester else 0,
        tg_chat_id=message.chat.id,
        tg_message_id=message.message_id,
    ))


# ═══════════════════════════ yt-dlp ═══════════════════════════
YT_BLOCK_MARKERS = ("Sign in to confirm", "not a bot", "confirm your age", "HTTP Error 403",
                    "Requested format is not available", "HTTP Error 429", "Too Many Requests",
                    "content isn't available", "content is not available", "Only images are available",
                    "challenge solving failed", "PO Token", "po_token", "Precondition", "nsig",
                    "Unable to extract", "Failed to extract any player response", "SABR")
# R74: «Video unavailable/Private» = المقطع نفسه مو موجود (مو حظر) — ما نضيع وقت بعملاء يوتيوب الثانيين
YT_GONE_MARKERS = ("Private video", "Video unavailable", "This video has been removed", "account associated",
                   "copyright claim", "is not available in your country")
# R84: البدائل حسب yt-dlp 2026.12: android_vr صار مرفوض (403 من 2026.08) و web_embedded/tv_simply/web_safari/mweb
# تحتاج PO Token (صيغها تنشال ← محاولات ضايعة). اللي ما تحتاج PO Token: tv و tv_downgraded و tv_samsung و ios_producer
YT_ALT_CLIENTS = (["ios_producer"], ["tv"], ["tv_downgraded"])
YT_ALT_CLIENTS_COOKIES = (["tv"], ["tv_samsung"])   # مع cookies.txt (عملاء يقبلون الكوكيز)
# R84: الطريقة السريعة: عميل visionos ما يحتاج سكربت يوتيوب (بدون deno ولا تحميل ملف المشغّل) وطلب واحد بدل عميلين.
# الافتراضي (tv_samsung + visionos) يشغّل deno لكل أغنية لحل تحدي يوتيوب ← ثواني زيادة على سيرفر ضعيف.
FAST_MODE = "fast"
JSLESS_CLIENT = ["ios_producer"]   # R85: بديل ثاني بدون deno (ينجرب قبل العادي)
FAST_FAILS_LIMIT = 2              # فشلت مرتين ورا بعض ← نوقفها فترة ونبدأ بالعادي
FAST_COOLDOWN = 20 * 60
# بدون مقاطع الـ30 ثانية (preview) ولا الملف «الأصلي» (download: للمسجلين بس، وممكن WAV ضخم).
# R87: الأول ملف واحد (http، غالباً mp3 128k) قبل HLS (عشرات المقاطع تنزل وحدة ورا وحدة ← أبطأ بالتحميل، وأكثر
# طلبات بالمكالمة). ما فيه ملف واحد ← نفس الاختيار القديم بالضبط.
_SC_OK = "[format_id!*=preview][format_id!=download]"
SC_FORMAT = f"bestaudio{_SC_OK}[protocol^=http]/bestaudio{_SC_OK}/best{_SC_OK}"
YT_BLOCK_COOLDOWN = 15 * 60       # يوتيوب حظر كل العملاء ← ربع ساعة نروح لساوندكلاود على طول (أسرع)
YT_STATE = {"blocked_until": float("-inf"), "last_ok": 0.0, "last_error": "", "last_error_at": 0.0,
            "last_source": "", "good_clients": None, "good_until": float("-inf"),
            "fast_fails": 0, "fast_off_until": float("-inf")}
# R82: سرعة التشغيل
YT_GOOD_TTL = 6 * 3600            # الطريقة اللي اشتغلت (عملاء يوتيوب) نبدأ فيها 6 ساعات بدل ما نعيد الفاشلة كل مرة
YT_BUDGET = 25.0                  # بعد 25 ثانية محاولات يوتيوب فاشلة ← ساوندكلاود على طول (قبل: ممكن دقايق)
YT_FAST = {"socket_timeout": 10, "retries": 1, "extractor_retries": 0}   # البدائل: محاولة سريعة وحدة
PREPARE_TIMEOUT = 150.0           # «جاري التجهيز» ما يعلق للأبد: بعدها رسالة خطأ واضحة
# خيوط خاصة بتحميل الأغاني (البحث/التحميل للأعضاء) — ما يزاحمها تجهيز مقاطع الألعاب ولا أي شي ثاني بالبوت
MUSIC_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="music-dl")
BACKGROUND_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="music-bg")   # تجهيز مقاطع بالخلفية
ACTIVE = {"downloads": 0}         # كم تحميل/بحث للأعضاء شغال الحين (الخلفية تنتظر لين يصير صفر)


async def run_music(func, *args, **kwargs):
    """تحميل/بحث لطلب عضو — بخيوط الموسيقى الخاصة."""
    ACTIVE["downloads"] += 1
    try:
        return await asyncio.get_running_loop().run_in_executor(MUSIC_POOL, partial(func, *args, **kwargs))
    finally:
        ACTIVE["downloads"] -= 1


async def run_background(func, *args, **kwargs):
    """شغل خلفية (مثل تجهيز مقاطع «اكتشف الأغنية») — خيط واحد بس، وما يلمس خيوط الأعضاء."""
    return await asyncio.get_running_loop().run_in_executor(BACKGROUND_POOL, partial(func, *args, **kwargs))


def music_busy() -> bool:
    """فيه عضو ينتظر أغنية تتحمل؟"""
    return ACTIVE["downloads"] > 0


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
    if has_cookies():
        opts["cookiefile"] = CFG["cookies"]
    if DENO_PATH:
        opts["js_runtimes"] = {"deno": {"path": DENO_PATH}}
        # حل تحدي يوتيوب (n/sig): لو مكتبة yt-dlp-ejs ناقصة بالسيرفر ينزّل السكربت من GitHub مرة وينحفظ
        opts["remote_components"] = {"ejs:github"}
    opts.update(extra)
    return opts


def has_cookies() -> bool:
    path = CFG.get("cookies") or ""
    return bool(path) and os.path.isfile(path) and os.path.getsize(path) > 0


def youtube_blocked() -> bool:
    return time.monotonic() < YT_STATE["blocked_until"]


# ═══════════════════ R86: ذاكرة مصدر الأغنية + حظر يوتيوب الواضح ═══════════════════
# «شغل اسم» نجحت ← نحفظ رابط **الصفحة** (يوتيوب/ساوندكلاود) مو رابط البث المؤقت. نفس الطلب مرة ثانية ← على طول
# من الصفحة المحفوظة بدون بحث (رابط البث يتجدد منها). الملف مستقل عن المفضلة ولا يلمسها.
SOURCES_FILE = BASE_DIR / "music_sources.json"
SOURCE_TTL = 30 * 86400
SOURCE_MAX = 500
YT_HARD_BLOCK = 6 * 3600          # حظر واضح (تحقق «مو روبوت» / 429): نوقف محاولات يوتيوب 6 ساعات (وبعد الريستارت)
YT_HARD_MARKERS = ("confirm you're not a bot", "confirm you’re not a bot", "confirm that you're not a bot",
                   "sign in to confirm", "http error 429", "too many requests")
_SOURCES_LOCK = threading.Lock()   # التحميل يشتغل بخيوط (run_music) ← كل تعديل وحفظ تحت القفل
_AR_NORMALIZE = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ـ": ""})
SOURCES: dict = {"songs": {}, "yt_block_until": 0.0, "yt_via": "", "yt_via_at": 0.0}


def source_key(query: str) -> str:
    text = (query or "").casefold().translate(_AR_NORMALIZE)
    text = re.sub(r"[\u064B-\u0652]", "", text)             # التشكيل
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())[:200]


def _page_url(url: str) -> bool:
    return bool(url) and url.startswith(("https://", "http://")) and "googlevideo.com" not in url \
        and "sndcdn.com" not in url


def _sources_save_locked() -> None:
    try:
        text = json.dumps(SOURCES, ensure_ascii=False)
        tmp = SOURCES_FILE.with_name(SOURCES_FILE.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, SOURCES_FILE)
    except (OSError, TypeError, ValueError) as exc:
        log.warning("تعذر حفظ ذاكرة مصادر الأغاني: %s", exc)


def _sources_prune_locked(now: float) -> None:
    songs = SOURCES["songs"]
    for key in [k for k, v in songs.items() if not isinstance(v, dict) or now - float(v.get("at") or 0) > SOURCE_TTL]:
        songs.pop(key, None)
    if len(songs) > SOURCE_MAX:
        for key in sorted(songs, key=lambda k: float(songs[k].get("at") or 0))[:len(songs) - SOURCE_MAX]:
            songs.pop(key, None)


def load_sources() -> None:
    try:
        data = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except Exception as exc:  # noqa: BLE001
        log.warning("ملف ذاكرة المصادر تالف (%s) — نبدأ من جديد", exc)
        data = {}
    with _SOURCES_LOCK:
        songs = data.get("songs") if isinstance(data, dict) else None
        SOURCES["songs"] = {k: v for k, v in (songs or {}).items()
                            if isinstance(k, str) and isinstance(v, dict) and _page_url(str(v.get("url") or ""))}
        SOURCES["yt_block_until"] = float((data or {}).get("yt_block_until") or 0) if isinstance(data, dict) else 0.0
        via = str((data or {}).get("yt_via") or "") if isinstance(data, dict) else ""        # R88
        at = float((data or {}).get("yt_via_at") or 0) if isinstance(data, dict) else 0.0
        fresh = via in NET_ADDR and 0 < time.time() - at < YT_V6_KEEP
        SOURCES["yt_via"], SOURCES["yt_via_at"] = (via, at) if fresh else ("", 0.0)
        YT_NET["via"] = SOURCES["yt_via"]
        _sources_prune_locked(time.time())
        left = SOURCES["yt_block_until"] - time.time()
        if left > 0:                                          # الحظر الواضح يكمل بعد إعادة التشغيل
            YT_STATE["blocked_until"] = max(YT_STATE["blocked_until"], time.monotonic() + left)


def recall_source(query: str) -> dict | None:
    key = source_key(query)
    if not key:
        return None
    with _SOURCES_LOCK:
        item = SOURCES["songs"].get(key)
        if not isinstance(item, dict):
            return None
        if time.time() - float(item.get("at") or 0) > SOURCE_TTL or not _page_url(str(item.get("url") or "")):
            SOURCES["songs"].pop(key, None)
            _sources_save_locked()
            return None
        return dict(item)


def remember_source(query: str, track: "Track") -> bool:
    """بعد ما اشتغلت فعلاً: نص الطلب ← صفحة المصدر (بدون روابط البث المؤقتة)."""
    key = source_key(query)
    if not key or track.file_id or not _page_url(track.url):
        return False
    item = {"url": track.url, "title": track.title or "", "duration": int(track.duration or 0),
            "performer": track.performer or "", "source": "SoundCloud" if _is_soundcloud(track.url) else "YouTube",
            "at": time.time()}
    with _SOURCES_LOCK:
        old = SOURCES["songs"].get(key)
        if isinstance(old, dict) and old.get("url") == item["url"] and time.time() - float(old.get("at") or 0) < 86400:
            return True                                       # نفس الشي من أقل من يوم ← بدون كتابة على القرص
        SOURCES["songs"][key] = item
        _sources_prune_locked(time.time())
        _sources_save_locked()
    return True


def forget_source(query: str) -> None:
    key = source_key(query)
    with _SOURCES_LOCK:
        if SOURCES["songs"].pop(key, None) is not None:
            _sources_save_locked()


def sources_count() -> int:
    with _SOURCES_LOCK:
        return len(SOURCES["songs"])


# ═══════════════════ R88: يوتيوب من عنوان السيرفر الثاني (IPv6/IPv4) لما الأول محظور ═══════════════════
# حظر «Sign in to confirm you're not a bot» يكون على عنوان IP واحد. كثير سيرفرات لها عنوانين (IPv4 وIPv6)، ويوتيوب
# يعاملهم كأنهم سيرفرين. yt-dlp يمشي على ترتيب النظام (IPv6 أول لو موجود)، فما ندري أي واحد انحظر ← نجرب IPv6 بالقوة،
# ولو حتى هو محظور نجرب IPv4 بالقوة. واحد اشتغل ← كل طلبات يوتيوب (الرابط/التحميل) منه، وينحفظ (بعد الريستارت يكمل).
# انحظر بعدين ← نطفيه ونرجع للطريقة العادية. بدون كوكيز ولا تسجيل.
YT_V6_EVERY = 60 * 60              # تجربة العنوان الثاني (لو ما اشتغل) بالكثير مرة بالساعة
YT_V6_KEEP = 7 * 86400             # اشتغل ← نكمل عليه أسبوع، ويتجدد مع كل نجاح
V6_ADDR = "::"                     # yt-dlp: source_address="::" = --force-ipv6
V4_ADDR = "0.0.0.0"                # = --force-ipv4
NET_ADDR = {"IPv6": V6_ADDR, "IPv4": V4_ADDR}
NO_V6 = "السيرفر ما عنده IPv6 شغال"
YT_NET = {"via": "", "v6_at": float("-inf"), "v6_result": ""}


def ipv6_on() -> bool:
    """فيه عنوان بديل شغال ليوتيوب (IPv6 أو IPv4 بالقوة)."""
    return bool(YT_NET["via"])


def _yt_net(url: str) -> dict:
    """خيارات الشبكة لطلبات يوتيوب (ساوندكلاود يمشي عادي — ممكن ما عنده IPv6)."""
    addr = NET_ADDR.get(YT_NET["via"])
    return {"source_address": addr} if addr and not _is_soundcloud(url) else {}


def set_ipv6(via: str | bool, why: str = "") -> None:
    via = "IPv6" if via is True else (via or "")
    YT_NET["via"] = via if via in NET_ADDR else ""
    with _SOURCES_LOCK:
        SOURCES["yt_via"] = YT_NET["via"]
        SOURCES["yt_via_at"] = time.time() if YT_NET["via"] else 0.0
        _sources_save_locked()
    if YT_NET["via"]:
        log.info("🌐 يوتيوب يشتغل عبر %s — كل طلبات يوتيوب تمشي منه", YT_NET["via"])
    elif why:
        log.warning("🌐 طفّينا العنوان البديل ليوتيوب: %s", why)


def try_ipv6(url: str = "") -> tuple[bool, str]:
    """طلب يوتيوب عبر IPv6 بالقوة، ولو حتى هو محظور عبر IPv4 بالقوة. واحد نجح ← لكل يوتيوب ونشيل الحظر."""
    YT_NET["v6_at"] = time.monotonic()
    notes = []
    for via in ("IPv6", "IPv4"):
        started = time.monotonic()
        try:
            _extract_once(url or PROBE_VIDEO, source_address=NET_ADDR[via], **YT_FAST)
        except Exception as exc:  # noqa: BLE001
            reason = v6_reason(exc)
            notes.append(f"{via}: {reason.replace('IPv6', via)}")
            if via == "IPv6" and reason == NO_V6:
                break                       # ما فيه IPv6 ← الطريقة العادية أصلاً IPv4 (المحظور)، ما نعيده
            continue
        YT_NET["v6_result"] = f"شغال عبر {via} ({time.monotonic() - started:.1f} ث)"
        set_ipv6(via)
        _youtube_ok(None)
        return True, YT_NET["v6_result"]
    YT_NET["v6_result"] = " • ".join(notes)
    log.info("🌐 تجربة العنوان البديل ليوتيوب: %s", YT_NET["v6_result"])
    return False, YT_NET["v6_result"]


def v6_reason(exc) -> str:
    text = str(exc)
    if any(m in text.lower() for m in ("cannot assign requested address", "network is unreachable",
                                       "address family not supported", "no route to host", "errno 99",
                                       "errno 101", "errno 97", "no remote ipv6 addresses")):
        return NO_V6
    if hard_blocked(exc):
        return "يوتيوب حاظر IPv6 بعد"
    return short_error(exc, 80)


def _v6_due() -> bool:
    return not ipv6_on() and time.monotonic() - YT_NET["v6_at"] >= YT_V6_EVERY


def hard_blocked(exc) -> bool:
    text = str(exc).casefold()
    return any(marker in text for marker in YT_HARD_MARKERS)


def mark_hard_block(exc) -> None:
    """يوتيوب قالها صريحة (تحقق «مو روبوت» / 429): 6 ساعات ساوندكلاود على طول بدون محاولات ضايعة.
    هذا ما يشيل الحظر — بس يوقف التكرار اللي يأخّر كل أغنية، ونرجع نجرب يوتيوب بعدها."""
    if ipv6_on():                          # R88: حتى العنوان البديل انحظر ← نطفيه (التجربة الجاية بعد ساعة)
        YT_NET["v6_at"] = time.monotonic()
        set_ipv6(False, short_error(exc, 80))
    YT_STATE["blocked_until"] = time.monotonic() + YT_HARD_BLOCK
    with _SOURCES_LOCK:
        SOURCES["yt_block_until"] = time.time() + YT_HARD_BLOCK
        _sources_save_locked()
    log.warning("🚫 يوتيوب حاظر السيرفر (%s) — 6 ساعات من ساوندكلاود", short_error(exc, 120))


def hard_block_left() -> int:
    with _SOURCES_LOCK:
        return max(0, int(SOURCES.get("yt_block_until", 0) - time.time()))


def _clear_hard_block() -> None:
    with _SOURCES_LOCK:
        if SOURCES.get("yt_block_until"):
            SOURCES["yt_block_until"] = 0.0
            _sources_save_locked()


# ═══════════════════ R86: الرابط المباشر انرفض/سكت ← من الملف ═══════════════════
DIRECT_FAILS_LIMIT = 2            # انرفض مرتين ورا بعض ← 20 دقيقة من الملف على طول (بدون انتظار الفحص كل مرة)
DIRECT_COOLDOWN = 20 * 60
DIRECT_STATE = {"fails": 0, "off_until": float("-inf"), "last": ""}
DIRECT_LOG: deque = deque(maxlen=5)   # R87: آخر أسباب رفض الرابط المباشر (تطلع بـ«فحص التحميل» ← نعرف السبب بالضبط)
DIRECT_REFRESH_AGE = 15.0         # R87: الرابط انرفض وعمره أكثر من كذا ← غالباً انتهى ← رابط جديد ونجرب مرة قبل الملف
DIRECT_REFRESH_TIMEOUT = 20.0
LINK_MARGIN = 90                  # R87: الرابط اللي باقي على انتهائه أقل من دقيقة ونص ← نجيب غيره قبل التشغيل
AUDIO_CHECK_DELAY = 8.0           # بعد بداية الرابط المباشر: هل فيه صوت يطلع فعلاً للمكالمة؟
# R87: «play» يرجع قبل ما يكتمل اتصال المكالمة (pytgcalls ما ينتظر Connected بالمكالمات الجماعية)، وntgcalls ما يفتح
# ffmpeg إلا بعد الاتصال ← أول تشغيل (دخول جديد) ممكن العداد يبقى صفر بعد 8 ث والصوت جاي بالطريق. قبل: نحسبه ساكت
# ونعيدها من الملف ← الصوت ينقطع («اشتغل متأخر وبعدين وقف»). الحين: صفر ← نعيد السؤال كل ثانيتين لين 25 ث.
AUDIO_CHECK_STEP = 2.0
AUDIO_CHECK_MAX = 25.0


def direct_available() -> bool:
    return time.monotonic() >= DIRECT_STATE["off_until"]


def _direct_failed(why: str, source: str = "", age: float | None = None) -> None:
    DIRECT_STATE["fails"] += 1
    DIRECT_STATE["last"] = why
    DIRECT_LOG.append({"at": time.time(), "why": (why or "")[:90], "source": source or "",
                       "age": None if age is None else round(age)})
    if DIRECT_STATE["fails"] >= DIRECT_FAILS_LIMIT:
        DIRECT_STATE["fails"] = 0
        DIRECT_STATE["off_until"] = time.monotonic() + DIRECT_COOLDOWN
        log.warning("🔇 الرابط المباشر انرفض مرتين — التشغيل من الملف %d دقيقة", DIRECT_COOLDOWN // 60)


def _direct_ok() -> None:
    DIRECT_STATE["fails"] = 0


def link_expiry(url: str) -> float | None:
    """R87: متى ينتهي رابط البث (من الرابط نفسه). يوتيوب ~6 ساعات، ساوندكلاود أقصر بكثير — كنا نحسب الكل 3 ساعات
    ← رابط ساوندكلاود المجهّز مسبقاً (للأغنية الجاية) ينتهي قبل دورها ← المكالمة ترفضه ← يتوقف الرابط المباشر 20 دقيقة."""
    try:
        query = parse_qs(urlsplit(url or "").query)
    except ValueError:
        return None

    def first(key: str) -> str:
        values = query.get(key)
        return values[0] if values else ""
    for key in ("expire", "Expires", "expires"):                 # googlevideo / CloudFront canned / عام
        value = first(key)
        if value.isdigit():
            return float(value)
    policy = first("Policy")                                     # CloudFront custom policy (ساوندكلاود)
    if policy:
        try:
            raw = base64.b64decode(policy.replace("-", "+").replace("_", "=").replace("~", "/") + "===")
            found = re.search(rb'"DateLessThan"\s*:\s*\{\s*"AWS:EpochTime"\s*:\s*(\d+)', raw)
            if found:
                return float(found.group(1))
        except (ValueError, TypeError):
            pass
    amz_date, amz_expires = first("X-Amz-Date"), first("X-Amz-Expires")
    if amz_date and amz_expires.isdigit():
        try:
            return datetime.strptime(amz_date, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp() \
                + int(amz_expires)
        except ValueError:
            pass
    return None


# ═══════════════════ R87: بعد الحظر الواضح — نتأكد من يوتيوب بالخلفية، مو بأغنية العضو ═══════════════════
# قبل: أول أغنية بعد ما تخلص الـ6 ساعات تجرب يوتيوب بكل عملائه (~10 ثواني) وبعدين ساوندكلاود ← «صعد وتأخر الصوت».
# الحين: لين يوتيوب ينجح فعلاً، الأغاني من ساوندكلاود على طول، وفحص خفيف واحد بالخلفية كل ربع ساعة يرجّعنا له.
PROBE_VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"   # «Me at the zoo» — 19 ثانية
YT_PROBE_EVERY = 15 * 60
_PROBE = {"at": float("-inf"), "running": False}
_PROBE_LOCK = threading.Lock()


def block_unverified() -> bool:
    """فيه حظر واضح انسجّل وما نجح يوتيوب بعده (حتى لو خلص وقته)."""
    with _SOURCES_LOCK:
        return bool(SOURCES.get("yt_block_until"))


def youtube_avoid() -> bool:
    return youtube_blocked() or block_unverified()


def maybe_probe_youtube() -> bool:
    if not block_unverified():
        return False
    v6_only = youtube_blocked()            # R88: الحظر شغال ← العادي أكيد محظور، نجرب العنوان الثاني بس (مرة بالساعة)
    if v6_only and not _v6_due():
        return False
    with _PROBE_LOCK:
        if _PROBE["running"] or (not v6_only and time.monotonic() - _PROBE["at"] < YT_PROBE_EVERY):
            return False
        _PROBE["running"] = True
        if v6_only:
            YT_NET["v6_at"] = time.monotonic()     # الساعة تنحسب من هنا (حتى لو التجربة علقت)
        else:                                      # (تجربة العنوان الثاني ما تأخر فحص ما بعد الحظر)
            _PROBE["at"] = time.monotonic()
    threading.Thread(target=_probe_youtube, args=(v6_only,), name="yt-probe", daemon=True).start()
    return True


def _probe_youtube(v6_only: bool = False) -> None:
    try:
        if v6_only:
            try_ipv6()
            return
        try:
            _extract_once(PROBE_VIDEO, **YT_FAST)
        except Exception as exc:  # noqa: BLE001
            if not hard_blocked(exc):
                log.info("فحص يوتيوب بالخلفية: %s", short_error(exc))
            elif not _v6_due() or not try_ipv6()[0]:     # R88: محظور ← العنوان الثاني قبل ما نحسبه حظر
                mark_hard_block(exc)
        else:
            log.info("✅ يوتيوب رجع يشتغل — الأغاني ترجع له")
            _youtube_ok(None)
    finally:
        _PROBE["running"] = False


load_sources()


def _remember_failure(exc: Exception | str) -> None:
    YT_STATE["last_error"] = short_error(exc)
    YT_STATE["last_error_at"] = time.time()


def short_error(exc: Exception | str, limit: int = 160) -> str:
    """سطر واحد مفهوم من خطأ yt-dlp (بدون ألوان ولا «ERROR:» ولا روابط طويلة)."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
    text = re.sub(r"^(ERROR:\s*)+", "", text.strip())
    text = re.sub(r"\s*(Use --cookies|See\s+https?://|please report this|\(caused by ).*$", "", text, flags=re.I | re.S)
    text = " ".join(text.split())
    return text[:limit] or (exc.__class__.__name__ if isinstance(exc, Exception) else "")


def _is_youtube(url: str) -> bool:
    return bool(re.search(r"(youtube\.com|youtu\.be)/", url or "")) or not URL_RE.match(url or "")


def _is_blocked(exc: Exception) -> bool:
    return any(marker in str(exc) for marker in YT_BLOCK_MARKERS)


def _is_gone(exc: Exception) -> bool:
    return any(marker in str(exc) for marker in YT_GONE_MARKERS)


def _is_soundcloud(url: str) -> bool:
    return "soundcloud.com/" in (url or "")


def soundcloud_search(query: str, limit: int = SEARCH_RESULTS) -> list[dict]:
    """R74: بديل بحث يوتيوب لو بحث yt-dlp فشل/انحظر — نفس شكل النتائج."""
    query = " ".join((query or "").split())[:100]
    if not query:
        return []
    with YoutubeDL(_ydl_opts(extract_flat="in_playlist", skip_download=True)) as ydl:
        result = ydl.extract_info(f"scsearch{min(limit, 15)}:{query}", download=False) or {}
    items = []
    for entry in result.get("entries") or []:
        url = (entry or {}).get("url") or (entry or {}).get("webpage_url")
        if not url:
            continue
        items.append({
            "id": str(entry.get("id") or url),
            "title": entry.get("title") or "بدون عنوان",
            "duration": int(entry.get("duration") or 0),
            "channel": entry.get("uploader") or "SoundCloud",
            "url": url,
        })
    return items


def ytdl_search(query: str, limit: int = SEARCH_RESULTS) -> list[dict]:
    with YoutubeDL(_ydl_opts(extract_flat="in_playlist", skip_download=True)) as ydl:
        result = ydl.extract_info(f"ytsearch{limit}:{query}", download=False) or {}
    items = []
    for entry in result.get("entries") or []:
        if not entry or not entry.get("id"):
            continue
        if entry.get("live_status") in ("is_live", "is_upcoming"):
            continue
        items.append({
            "id": entry["id"],
            "title": entry.get("title") or "بدون عنوان",
            "duration": int(entry.get("duration") or 0),
            "channel": entry.get("channel") or entry.get("uploader") or "",
            "url": f"https://www.youtube.com/watch?v={entry['id']}",
        })
    return items


# ═══════════════════════════ بحث يوتيوب الرسمي (YouTube Data API) ═══════════════════════════
# أسرع من yt-dlp وما ينحظر. الحصة المجانية 10,000 وحدة/يوم = تقريباً 100 بحث
# (البحث 100 وحدة + المدد 1). إذا خلصت أو فشل: نرجع تلقائياً لبحث yt-dlp.
YT_API_URL = "https://www.googleapis.com/youtube/v3"
_YT_API = {"cool_until": 0.0}
_SEARCH_CACHE: "OrderedDict[tuple[str, int], tuple[float, list[dict]]]" = OrderedDict()
SEARCH_CACHE_TTL = 6 * 3600
_HTTP: dict = {}


def youtube_api_key() -> str:
    return (os.getenv("YOUTUBE_API_KEY") or "").strip()


def _http():
    import httpx

    loop = asyncio.get_running_loop()
    client = _HTTP.get(id(loop))
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0))
        _HTTP.clear()
        _HTTP[id(loop)] = client
    return client


def _iso_duration(value: str) -> int:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _seconds_to_quota_reset() -> float:
    """حصة يوتيوب تتجدد منتصف الليل بتوقيت كاليفورنيا."""
    try:
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("America/Los_Angeles"))
        reset = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        return max(60.0, (reset - now).total_seconds())
    except Exception:  # noqa: BLE001
        return 3600.0


async def youtube_api_search(query: str, limit: int) -> list[dict] | None:
    """يرجّع النتائج، أو None إذا المفتاح مو موجود/الحصة خلصت/فشل (عشان نرجع لـ yt-dlp)."""
    key = youtube_api_key()
    if not key or time.monotonic() < _YT_API["cool_until"]:
        return None
    headers = {"X-Goog-Api-Key": key}  # بالهيدر مو بالرابط عشان المفتاح ما يطلع بالسجلات
    try:
        client = _http()
        resp = await client.get(f"{YT_API_URL}/search", headers=headers, params={
            "part": "snippet", "type": "video", "q": query[:200], "maxResults": max(1, min(limit + 3, 50)),
            "fields": "items(id/videoId,snippet(title,channelTitle,liveBroadcastContent))",
        })
        if resp.status_code != 200:
            body = resp.text[:400]
            if resp.status_code == 403 and ("quota" in body.lower() or "dailyLimit" in body):
                wait = _seconds_to_quota_reset()
                log.warning("🎵 حصة YouTube API اليومية خلصت — نرجع لبحث yt-dlp لين تتجدد (%d دقيقة)", wait // 60)
            else:
                wait = 3600.0
                log.error("🎵 YouTube API رفض الطلب (HTTP %s): %s — تأكد من YOUTUBE_API_KEY. "
                          "نرجع لبحث yt-dlp ساعة", resp.status_code, body.replace(key, "***")[:200])
            _YT_API["cool_until"] = time.monotonic() + wait
            return None
        items = [
            it for it in resp.json().get("items") or []
            if (it.get("id") or {}).get("videoId")
            and (it.get("snippet") or {}).get("liveBroadcastContent", "none") == "none"
        ]
        if not items:
            return []
        ids = [it["id"]["videoId"] for it in items]
        durations: dict[str, int] = {}
        try:
            info = await client.get(f"{YT_API_URL}/videos", headers=headers, params={
                "part": "contentDetails", "id": ",".join(ids), "fields": "items(id,contentDetails/duration)",
            })
            if info.status_code == 200:
                durations = {v["id"]: _iso_duration((v.get("contentDetails") or {}).get("duration", ""))
                             for v in info.json().get("items") or []}
        except Exception as exc:  # noqa: BLE001  المدد كماليات
            log.debug("YouTube durations: %s", exc)
        out = []
        for it in items:
            vid, sn = it["id"]["videoId"], it["snippet"]
            out.append({
                "id": vid,
                "title": html.unescape(sn.get("title") or "بدون عنوان"),
                "duration": durations.get(vid, 0),
                "channel": html.unescape(sn.get("channelTitle") or ""),
                "url": f"https://www.youtube.com/watch?v={vid}",
            })
        return out[:limit]
    except Exception as exc:  # noqa: BLE001
        log.warning("🎵 YouTube API فشل (%s) — نستخدم yt-dlp", exc.__class__.__name__)
        return None


def search_track(query: str, video: bool = False) -> "Track":
    """R83: «شغل اسم» بدون خطوة بحث لحالها: نتيجة محفوظة من قبل ← على طول، وإلا ytsearch1 (بحث + رابط الصوت بطلب واحد).
    R86: قبلها ذاكرة المصدر الدائمة — نفس الطلب اشتغل من قبل ← صفحته على طول (ولا بحث أبداً)."""
    query = " ".join((query or "").split())[:200]
    hit = recall_source(query)
    if hit and not (video and hit.get("source") == "SoundCloud"):       # «بث» يحتاج فيديو (ساوندكلاود صوت بس)
        return Track(title=hit.get("title") or query, url=hit["url"], duration=int(hit.get("duration") or 0),
                     performer=hit.get("performer") or "", query=query, from_memory=True,
                     source="SoundCloud" if hit.get("source") == "SoundCloud" else "")
    now = time.monotonic()
    for (key, _limit), (at, results) in reversed(_SEARCH_CACHE.items()):
        if key == query.casefold() and results and now - at < SEARCH_CACHE_TTL:
            r = results[0]
            return Track(title=r.get("title") or query, url=r["url"], duration=int(r.get("duration") or 0),
                         performer=r.get("channel") or "", query=query)
    return Track(title=query, url=SEARCH_PREFIX + query, query=query)


async def search_youtube(query: str, limit: int = SEARCH_RESULTS) -> list[dict]:
    """البحث المستخدم بكل الأوامر: كاش ← YouTube API ← yt-dlp."""
    query = " ".join((query or "").split())
    if not query:
        return []
    cache_key = (query.casefold(), limit)
    hit = _SEARCH_CACHE.get(cache_key)
    if hit and time.monotonic() - hit[0] < SEARCH_CACHE_TTL:
        _SEARCH_CACHE.move_to_end(cache_key)
        return list(hit[1])
    results = await youtube_api_search(query, limit)
    if results is None:
        results = []
        if not youtube_avoid():       # R86: يوتيوب حاظر ← بحث yt-dlp بيفشل بعد ثواني ← ساوندكلاود على طول
            try:
                results = await run_music(ytdl_search, query, limit)
            except Exception as exc:  # noqa: BLE001
                log.warning("بحث yt-dlp فشل (%s) — نجرب SoundCloud", short_error(exc))
                _remember_failure(exc)
                results = []
        if not results:          # R74: يوتيوب ما رجّع شي (حظر/خطأ) ← بحث ساوندكلاود بدل «ما لقيت»
            try:
                results = await run_music(soundcloud_search, query, limit)
            except Exception as exc:  # noqa: BLE001
                log.warning("بحث SoundCloud فشل: %s", short_error(exc))
                results = []
    if results:
        _SEARCH_CACHE[cache_key] = (time.monotonic(), list(results))
        while len(_SEARCH_CACHE) > 400:
            _SEARCH_CACHE.popitem(last=False)
    return results


def video_height() -> int:
    """أعلى دقة للبث (MUSIC_VIDEO_HEIGHT، الافتراضي 720). أقل = أخف على السيرفر."""
    height = _env_int("MUSIC_VIDEO_HEIGHT", 720)
    return min((1080, 720, 480, 360), key=lambda h: abs(h - height))


def video_format(height: int | None = None) -> str:
    h = height or video_height()
    return (f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/best[height<={h}][ext=mp4]/"
            f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best")


def video_quality():
    return {1080: VideoQuality.FHD_1080p, 720: VideoQuality.HD_720p,
            480: VideoQuality.SD_480p, 360: VideoQuality.SD_360p}[video_height()]


def _download_once(url: str, fmt: str = "bestaudio[ext=m4a]/bestaudio/best", tag: str = "",
                   max_seconds: int = 0, **extra) -> tuple[dict, str]:
    if _is_soundcloud(url) and fmt.startswith("bestaudio[ext=m4a]"):
        fmt = SC_FORMAT                            # روابط ساوندكلاود (من بديل البحث): بدون مقاطع الـ30 ثانية
    opts = _ydl_opts(
        format=fmt,
        outtmpl=str(DOWNLOADS_DIR / f"%(extractor_key)s_%(id)s{tag}.%(ext)s"),  # tag: ملف الفيديو غير ملف الصوت
        default_search="ytsearch",
        **{**_yt_net(url), **extra},         # R88: IPv6 ليوتيوب لو شغال
    )
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            raise MusicError("ما لقيت المقطع.")
        if info.get("entries") is not None:
            entries = [e for e in info["entries"] if e]
            if not entries:
                raise MusicError("ما لقيت نتائج.")
            info = entries[0]
        if info.get("is_live"):
            raise MusicError("البث المباشر غير مدعوم.")
        duration = int(info.get("duration") or 0)
        limit = CFG["max_duration"]
        if max_seconds and (not limit or max_seconds < limit):
            limit = max_seconds                    # «فيد»: أكبر مدة 10 دقايق (قبل التحميل)
        if limit and duration > limit:
            raise MusicError(f"مدة المقطع ({fmt_time(duration)}) أطول من الحد المسموح ({fmt_time(limit)}).")
        filename = ydl.prepare_filename(info)
        if not os.path.exists(filename):
            info = ydl.process_ie_result(info, download=True)
            downloads = info.get("requested_downloads") or []
            filename = downloads[0].get("filepath") if downloads else ydl.prepare_filename(info)
        if not filename or not os.path.exists(filename):
            raise MusicError("فشل التحميل.")
        return info, filename


def format_note(info: dict) -> str:
    """R87: وش الصيغة اللي انختارت (تطلع بـ«فحص التحميل» ← نقيس أثرها بدل ما نخمّن)."""
    if not info:
        return ""
    proto = str(info.get("protocol") or "")
    kind = "مقاطع HLS" if "m3u8" in proto else "ملف واحد" if proto.startswith("http") else proto
    abr = info.get("abr")
    parts = [info.get("format_id") or "", info.get("ext") or "", f"{int(abr)}k" if abr else "", kind]
    return " ".join(p for p in parts if p)


def soundcloud_download(query: str) -> tuple[dict, str] | None:
    """بديل يوتيوب: يدوّر الأغنية في ساوندكلاود."""
    query = re.sub(r"[\(\[].*?[\)\]]", " ", query or "")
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
        except MusicError:
            continue
        except Exception as exc:  # noqa: BLE001
            log.debug("SoundCloud item skipped: %s", exc)
            continue
        info["_source"] = "SoundCloud"
        return info, path
    return None


def _error_text(exc: Exception) -> str:
    text = str(exc)
    if "Video unavailable" in text or "Private video" in text:
        return "المقطع غير متاح أو خاص."
    return "تعذّر تحميل المقطع من المصدر."


def _known_clients() -> set[str] | None:
    try:
        from yt_dlp.extractor.youtube._base import INNERTUBE_CLIENTS
        return set(INNERTUBE_CLIENTS)
    except Exception:  # noqa: BLE001  نسخة ثانية من yt-dlp ← بدون فلترة
        return None


def alt_clients() -> list[list[str]]:
    """البدائل اللي موجودة بنسخة yt-dlp المثبتة (العميل المحذوف يخلي yt-dlp يرفض الطلب كله)."""
    known = _known_clients()
    pool = YT_ALT_CLIENTS_COOKIES if has_cookies() else YT_ALT_CLIENTS
    return [list(c) for c in pool if known is None or all(x in known for x in c)]


def _clients_args(clients) -> dict:
    if clients == FAST_MODE:
        # بدون كوكيز: yt-dlp يشيل العملاء اللي ما تقبل الكوكيز (visionos منهم) لو انرسلت
        return {"extractor_args": {"youtube": {"player_client": ["visionos"], "player_skip": ["configs", "js"]}},
                "cookiefile": None}
    return {"extractor_args": {"youtube": {"player_client": clients}}} if clients else {}


def _mode_label(clients) -> str:
    if clients == FAST_MODE:
        return "سريع"
    return ",".join(clients) if clients else ""


def fast_available() -> bool:
    return time.monotonic() >= YT_STATE.get("fast_off_until", float("-inf"))


def _fast_failed() -> None:
    YT_STATE["fast_fails"] = YT_STATE.get("fast_fails", 0) + 1
    if YT_STATE["fast_fails"] >= FAST_FAILS_LIMIT:
        YT_STATE["fast_fails"] = 0
        YT_STATE["fast_off_until"] = time.monotonic() + FAST_COOLDOWN
        log.info("⚡ الطريقة السريعة فشلت مرتين — نبدأ بالعادي %d دقيقة", FAST_COOLDOWN // 60)


def _youtube_ok(clients) -> None:
    """يوتيوب اشتغل: نحفظ الطريقة عشان الأغاني الجاية تبدأ فيها على طول."""
    label = _mode_label(clients)
    YT_STATE["blocked_until"] = float("-inf")
    _clear_hard_block()
    if ipv6_on():
        with _SOURCES_LOCK:                # R88: العنوان البديل لسا شغال ← نجدد الأسبوع
            SOURCES["yt_via_at"] = time.time()
    YT_STATE["last_ok"] = time.time()
    YT_STATE["last_source"] = "YouTube" + (f" ({label})" if label else "")
    if clients == FAST_MODE:
        YT_STATE["fast_fails"] = 0
        YT_STATE["good_clients"] = None          # السريعة تنجرب أول دايماً (ما تحتاج حفظ)
    else:
        YT_STATE["good_clients"] = list(clients) if clients else None
    YT_STATE["good_until"] = time.monotonic() + YT_GOOD_TTL


def _source_chain(url: str, query: str, once, soundcloud, *, video: bool = False,
                  budget: float = YT_BUDGET, **kind):
    """R74/R82: الطريقة اللي اشتغلت ← العادي ← عملاء يوتيوب ثانيين (بحد زمني) ← ساوندكلاود (للصوت).

    once(url, **opts) يحمّل أو يجيب الرابط المباشر بس؛ soundcloud(query) نفس الشي من ساوندكلاود.
    """
    youtube = _is_youtube(url)
    if youtube and not video and query and youtube_avoid():
        maybe_probe_youtube()                 # R87: يوتيوب يتجرب بالخلفية، مو بوقت العضو
        found = soundcloud(query)
        if found:
            YT_STATE["last_source"] = "SoundCloud"
            return found

    # R82: نبدأ بالطريقة اللي اشتغلت آخر مرة. R84: وقبلها الطريقة السريعة (بدون deno) للصوت
    good = YT_STATE.get("good_clients") if youtube and time.monotonic() < YT_STATE.get("good_until", float("-inf")) \
        else None
    modes: list = []
    if youtube:
        # R85: السريعة ← اللي اشتغلت آخر مرة ← ios_producer (بعد بدون deno) ← العادي (deno) ← البدائل
        jsless = [c for c in alt_clients() if c == JSLESS_CLIENT] if not video else []
        candidates = ([FAST_MODE] if not video and fast_available() else []) + ([good] if good else []) + jsless \
            + [None] + alt_clients()
        for mode in candidates:
            if mode not in modes:
                modes.append(mode)
    else:
        modes = [None]
    started = time.monotonic()
    first_error: Exception | None = None
    for index, mode in enumerate(modes):
        if index and time.monotonic() - started > budget:   # R82: يوتيوب طوّل ← البديل على طول
            log.info("⏱ محاولات يوتيوب طوّلت (%.0f ثانية) — نروح للبديل", time.monotonic() - started)
            break
        quick = mode == FAST_MODE or first_error is not None     # السريعة والبدائل: محاولة وحدة قصيرة
        try:
            result = once(url, **_clients_args(mode), **(YT_FAST if quick else {}), **kind)
            if youtube:
                _youtube_ok(mode)
                if index:
                    log.info("✅ يوتيوب اشتغل بطريقة %s", _mode_label(mode) or "default")
            return result
        except MusicError:
            raise
        except Exception as exc:  # noqa: BLE001
            # R86: حظر صريح من العميل العادي نفسه (تحقق «مو روبوت»/429) ← باقي العملاء بيرفضون بعد ← لا نضيع وقت.
            # من السريعة/ios_producer ما يكفي: يوتيوب أحياناً يحجز عميل واحد والعادي يشتغل.
            if youtube and mode is None and hard_blocked(exc):
                first_error = exc
                _remember_failure(exc)
                mark_hard_block(exc)
                break
            if mode == FAST_MODE:
                _fast_failed()                    # ما نحكم على المقطع من السريعة (مثلاً «للأطفال») ← نكمل للعادي
                log.info("⚡ الطريقة السريعة ما اشتغلت: %s", short_error(exc, 200))
                started = time.monotonic()        # وقت العادي يبدأ من هنا (ما ننحسب عليه وقت السريعة)
                continue
            if mode == JSLESS_CLIENT and mode != good:
                log.info("ios_producer ما اشتغل: %s", short_error(exc, 200))   # نفس الشي: العادي يقرر
                continue
            if first_error is None:
                first_error = exc
                _remember_failure(exc)
                log.warning("yt-dlp: %s", short_error(exc, 300))
                if not youtube or _is_gone(exc):
                    if youtube and not video and query:
                        found = soundcloud(query)     # مقطع يوتيوب مو متاح ← نفس الأغنية من ساوندكلاود
                        if found:
                            return found
                    raise MusicError(_error_text(exc)) from exc
            else:
                log.debug("YouTube clients %s failed: %s", mode, short_error(exc, 200))
    if first_error is None:
        first_error = RuntimeError("youtube attempts timed out")
    YT_STATE["blocked_until"] = max(YT_STATE["blocked_until"], time.monotonic() + YT_BLOCK_COOLDOWN)  # ما نقصّر الـ6 ساعات
    if video:
        raise MusicError("يوتيوب حاظر السيرفر حالياً وما قدرت أجيب الفيديو. جرّب <code>شغل</code> للصوت بس.") from first_error
    if query:
        log.info("🔁 يوتيوب ما اشتغل — جاري البحث في SoundCloud عن: %s", query)
        found = soundcloud(query)
        if found:
            YT_STATE["last_source"] = "SoundCloud"
            return found
    raise MusicError(
        "يوتيوب حاظر السيرفر حالياً وما لقيت الأغنية في SoundCloud. "
        "جرّب اسم ثاني، والمطور يقدر يكتب <code>فحص التحميل</code>."
    ) from first_error


def _query_of(url: str, fallback_query: str) -> str:
    if fallback_query:
        return fallback_query
    if url.startswith(SEARCH_PREFIX):
        return url[len(SEARCH_PREFIX):]
    return "" if URL_RE.match(url) else url


def ytdl_download(url: str, fallback_query: str = "", video: bool = False, *, height: int | None = None,
                  max_seconds: int = 0, tag: str = "_v", audio_format: str = "") -> tuple[dict, str]:
    """يحمّل الملف كامل (للخاص، «بث»/«فيد»، ومقاطع الألعاب، واحتياط لو الرابط المباشر ما اشتغل)."""
    kind = {"fmt": video_format(height), "tag": tag, "merge_output_format": "mp4"} if video else {}
    if audio_format and not video:
        kind = {"fmt": audio_format, "tag": "_clip"}  # R79: مقاطع الألعاب: صوت خفيف (أسرع) وملف مستقل
    if max_seconds:
        kind["max_seconds"] = max_seconds
    return _source_chain(url, _query_of(url, fallback_query), lambda u, **kw: _download_once(u, **kw),
                         lambda q: soundcloud_download(q), video=video, **kind)


# ═══════════════════════════ R83: التشغيل المباشر (بدون تحميل الملف كامل) ═══════════════════════════
SEARCH_PREFIX = "ytsearch1:"      # «شغل اسم»: بحث + رابط الصوت بطلب واحد (قبل: بحث، وبعدين تحميل الأغنية كاملة)
LIVE_FORMAT = "bestaudio[ext=m4a]/bestaudio/best"
STREAM_TTL = 3 * 3600             # روابط يوتيوب المباشرة تنتهي بعد ساعات ← نجددها لو قدمت
STREAM_BUDGET = 10.0              # محاولات يوتيوب للرابط المباشر: بعد 10 ثواني ← ساوندكلاود


def _extract_once(url: str, fmt: str = LIVE_FORMAT, max_seconds: int = 0, **extra) -> dict:
    """رابط الصوت المباشر بس (بدون تحميل)."""
    if _is_soundcloud(url):
        fmt = SC_FORMAT
    opts = _ydl_opts(format=fmt, default_search="ytsearch", skip_download=True, **{**_yt_net(url), **extra})
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise MusicError("ما لقيت المقطع.")
    if info.get("entries") is not None:
        entries = [e for e in info["entries"] if e]
        if not entries:
            raise MusicError("ما لقيت نتائج.")
        info = entries[0]
    if info.get("is_live"):
        raise MusicError("البث المباشر غير مدعوم.")
    duration = int(info.get("duration") or 0)
    limit = CFG["max_duration"]
    if limit and duration > limit:
        raise MusicError(f"مدة المقطع ({fmt_time(duration)}) أطول من الحد المسموح ({fmt_time(limit)}).")
    if not info.get("url"):
        raise RuntimeError("no direct audio url")
    return info


def soundcloud_stream_info(query: str) -> dict | None:
    """بديل يوتيوب للتشغيل المباشر: رابط الأغنية من ساوندكلاود."""
    query = re.sub(r"[\(\[].*?[\)\]]", " ", query or "")
    query = re.sub(r"(?i)\b(official|video|audio|lyrics|clip|hd|4k|mv)\b|فيديو|كليب|حصري|اوديو", " ", query)
    query = " ".join(query.split())[:100]
    if not query:
        return None
    for item in soundcloud_search(query, 5):
        try:
            info = _extract_once(item["url"], SC_FORMAT)
        except MusicError:
            continue
        except Exception as exc:  # noqa: BLE001
            log.debug("SoundCloud stream skipped: %s", exc)
            continue
        info["_source"] = "SoundCloud"
        return info
    return None


def ytdl_stream_info(url: str, fallback_query: str = "") -> dict:
    """رابط الصوت المباشر بنفس ترتيب البدائل (الطريقة الشغالة ← البدائل ← ساوندكلاود)، بحد زمني أقصر."""
    return _source_chain(url, _query_of(url, fallback_query), lambda u, **kw: _extract_once(u, **kw),
                         lambda q: soundcloud_stream_info(q), budget=STREAM_BUDGET)


def _apply_info(track: "Track", info: dict) -> None:
    searched = track.url.startswith(("ytsearch", "scsearch"))
    if info.get("_source"):
        track.source = info["_source"]
        track.title = info.get("title") or track.title
        track.duration = int(info.get("duration") or 0) or track.duration
        track.performer = info.get("uploader") or track.performer
    track.url = info.get("webpage_url") or track.url
    if searched or not track.title or track.title == track.url:
        track.title = info.get("title") or track.title
        track.duration = int(info.get("duration") or 0) or track.duration
        track.performer = info.get("uploader") or info.get("channel") or track.performer
    track.duration = track.duration or int(info.get("duration") or 0)
    track.performer = track.performer or info.get("uploader") or info.get("channel") or ""


def streamable(track: "Track") -> bool:
    """يوتيوب/ساوندكلاود صوت بالمكالمة ← رابط مباشر. ملفات تلجرام و«بث» (فيديو) ← تحميل مثل قبل."""
    return bool(track.url) and not track.video and not track.file_id and not (track.path and os.path.exists(track.path)) \
        and not track.direct_failed and direct_available()        # R86: انرفض/سكت ← من الملف


def stream_fresh(track: "Track") -> bool:
    if not track.stream_url:
        return False
    expires = link_expiry(track.stream_url)          # R87: وقت الانتهاء الحقيقي من الرابط لو موجود
    if expires is not None:
        return expires - time.time() > LINK_MARGIN
    return time.monotonic() - track.stream_at < STREAM_TTL


async def resolve_stream(track: "Track") -> None:
    """يجيب رابط الصوت المباشر (مرة وحدة لكل أغنية حتى لو انطلب من مكانين بنفس الوقت)."""
    if stream_fresh(track):
        return
    key = "s:" + track.uid
    task = _PREPARING.get(key)
    if task is None:
        async def run() -> None:
            fallback = "" if track.title == track.url else track.title
            info = await run_music(ytdl_stream_info, track.url, fallback)
            _apply_info(track, info)
            track.stream_url = info["url"]
            track.stream_headers = {str(k): str(v) for k, v in (info.get("http_headers") or {}).items()}
            track.stream_at = time.monotonic()

        task = asyncio.ensure_future(run())
        _PREPARING[key] = task
        task.add_done_callback(lambda _t: _PREPARING.pop(key, None))
    await asyncio.shield(task)


async def make_ready(track: "Track") -> None:
    """جاهزة للتشغيل: رابط مباشر (أسرع بكثير) ولو ما اشتغل ← تحميل الملف مثل قبل."""
    if streamable(track):
        try:
            # R84: بدون حد زمني خاص هنا. قبل: بعد 25 ثانية يبدأ تحميل ثاني والأول بعده شغال بخيطه ← عمليتين deno
            # تتزاحم على معالج السيرفر الضعيف وتبطّئ الاثنين. الحين ننتظر نفس الطلب (الحد العام PREPARE_TIMEOUT برا)
            await resolve_stream(track)
            return
        except MusicError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.info("🎵 الرابط المباشر ما اشتغل (%s) — نحمّل الملف", short_error(exc) if str(exc) else "timeout")
    await prepare(track)


_PREPARING: dict[str, asyncio.Future] = {}


async def prepare(track: Track) -> str:
    """يتأكد إن الأغنية محمّلة ويرجّع مسارها.

    R82: لو نفس الأغنية تتجهز أصلاً (مثلاً تجهيز مسبق للجاية) ننتظر نفس التحميل بدل ما نحمّلها مرتين.
    """
    if track.path and os.path.exists(track.path):
        return track.path
    task = _PREPARING.get(track.uid)
    if task is None:
        task = asyncio.ensure_future(_prepare(track))
        _PREPARING[track.uid] = task
        task.add_done_callback(lambda _t, uid=track.uid: _PREPARING.pop(uid, None))
    return await asyncio.shield(task)


def prefetch_next(st: "ChatState") -> None:
    """R82: الأغنية الجاية بالقائمة تتجهز بالخلفية وهذي شغالة ← التخطي وانتهاء الأغنية ينقلون على طول."""
    nxt = st.queue[0] if st.queue else None
    if nxt is None or (nxt.path and os.path.exists(nxt.path)) or stream_fresh(nxt) \
            or nxt.uid in _PREPARING or "s:" + nxt.uid in _PREPARING:
        return

    async def run() -> None:
        try:
            await make_ready(nxt)
        except Exception as exc:  # noqa: BLE001  وقت دورها تنعرض رسالة الخطأ عادي
            log.info("تجهيز الأغنية الجاية فشل: %s", short_error(exc))

    task = asyncio.ensure_future(run())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)


_BG_TASKS: set[asyncio.Future] = set()


async def cancel_background() -> None:
    """يوقف تجهيز الأغاني الجاية بالخلفية (عند الإيقاف وبالاختبارات)."""
    tasks = list(_BG_TASKS)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def _prepare(track: Track) -> str:
    if track.path and os.path.exists(track.path):
        return track.path
    DOWNLOADS_DIR.mkdir(exist_ok=True)

    if track.file_id:
        name = DOWNLOADS_DIR / f"tg_{hashlib.md5(track.file_id.encode()).hexdigest()[:16]}"
        if name.exists() and name.stat().st_size > 0:
            track.path = str(name)
            return track.path
        try:
            await BOT.download(track.file_id, destination=name, timeout=120)
            if name.exists() and name.stat().st_size > 0:
                track.path = str(name)
                return track.path
        except Exception as exc:  # noqa: BLE001
            log.info("تحميل ملف تلجرام عن طريق البوت فشل (%s) — نجرب عن طريق المساعد", exc)
        # البوت ما يقدر يحمّل ملفات أكبر من 20MB، فنحمّلها عن طريق المساعد
        if ASSISTANT and track.tg_chat_id and track.tg_message_id:
            try:
                msg = await ASSISTANT.get_messages(track.tg_chat_id, track.tg_message_id)
                path = await ASSISTANT.download_media(msg, file_name=str(name))
                if path and os.path.exists(path):
                    track.path = str(path)
                    return track.path
            except Exception as exc:  # noqa: BLE001
                log.warning("تحميل الملف عن طريق المساعد فشل: %s", exc)
        if not track.url:
            raise MusicError("تعذّر تحميل الملف من تلجرام.")

    if not track.url:
        raise MusicError("ما فيه مصدر للأغنية.")

    fallback = "" if track.title == track.url else track.title
    info, path = await run_music(ytdl_download, track.url, fallback, track.video)
    track.path = path
    _apply_info(track, info)
    return track.path


# ═══════════════════════════ Groq (البحث الذكي) ═══════════════════════════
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
    "للفنان الصحيح، وتجنّب الكفرات والريمكس والبث المباشر والمقاطع الطويلة جداً إلا إذا طلبها المستخدم. "
    'أجب بـ JSON فقط: {"index": رقم_النتيجة}'
)


def ai_ready() -> bool:
    return ai_pool.POOL.configured


def stt_ready() -> bool:
    """تحويل الصوت لنص (سب المكالمات) يحتاج مفتاح Groq."""
    return bool(ai_pool.POOL.providers)


def _json_from(text: str) -> dict | None:
    text = (text or "").strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        match = re.search(r"\{.*\}", text, re.S)  # بعض النماذج تحط كلام حول الـ JSON
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
        except ValueError:
            return None
    return parsed if isinstance(parsed, dict) else None


async def groq_json(system: str, user: str, max_tokens: int = 300) -> dict | None:
    if not ai_ready():
        return None
    try:
        res = await ai_pool.POOL.chat(
            model=CFG["groq_model"],
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.2,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
            reasoning="low",
            timeout=12.0,
        )
        return _json_from(res.choices[0].message.content)
    except Exception as exc:  # noqa: BLE001
        log.warning("الذكاء فشل (بحث الأغاني): %s", exc)
        return None


async def smart_search(hint: str) -> tuple[dict | None, dict | None]:
    guess = await groq_json(GUESS_PROMPT, hint)
    query = (guess or {}).get("query") or hint
    results = await search_youtube(str(query), 8)
    if not results and query != hint:
        results = await search_youtube(hint, 8)
    if not results:
        return None, guess
    index = 0
    if ai_ready() and len(results) > 1:
        listing = "\n".join(
            f"{i}. {r['title']} | القناة: {r['channel']} | المدة: {fmt_time(r['duration'])}"
            for i, r in enumerate(results)
        )
        guessed = f"\nالتخمين: {guess.get('song')} - {guess.get('artist', '')}" if guess and guess.get("song") else ""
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
# كم أغنية سابقة نحتفظ فيها (مع ملفاتها) عشان زر ⏮ السابق يشغّلها فوراً بدون تحميل
HISTORY_LIMIT = 5


class ChatState:
    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.queue: list[Track] = []
        self.current: Track | None = None
        self.history: list[Track] = []   # الأغاني اللي خلصت/انتخطت (الأحدث آخر شي)
        self.loop_mode = 0
        self.paused = False
        self.offset = 0.0
        self.started_at = 0.0
        self.paused_at = 0.0
        self.ignore_end_until = 0.0
        self.panel_id: int | None = None
        self.lock = asyncio.Lock()
        self.drops: list[float] = []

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
        for track in ([st.current] if st.current else []) + st.queue + st.history:
            if track.path == path:
                return True
    return False


def remember(st: ChatState, track: Track | None) -> None:
    """يحفظ الأغنية اللي خلصت بسجل «السابق» (وملفها يبقى لين تطلع من السجل)."""
    if not track:
        return
    st.history = [t for t in st.history if t is not track]
    st.history.append(track)
    while len(st.history) > HISTORY_LIMIT:
        cleanup_track(st.history.pop(0))


def cleanup_track(track: Track | None) -> None:
    if not track or not track.path or file_in_use(track.path):
        return
    try:
        os.remove(track.path)
    except OSError:
        pass
    track.path = ""


def clear_downloads(keep: set[str] | None = None) -> None:
    if not DOWNLOADS_DIR.exists():
        return
    keep = {os.path.abspath(path) for path in keep or ()}
    for item in DOWNLOADS_DIR.iterdir():
        try:
            if item.is_file() and os.path.abspath(str(item)) not in keep:
                item.unlink()
        except OSError:
            pass


# ═══════════════════════════ اللوحة والقوائم ═══════════════════════════
def panel_text(st: ChatState) -> str:
    track = st.current
    lines = [
        f"<b>{'⏸ متوقف مؤقتاً' if st.paused else ('📺 يتم البث الآن' if getattr(track, 'video', False) else '▶️ يتم التشغيل الآن')}</b>",
        "",
        f"🎵 <b>{track.html_title()}</b>",
        f"⏱ المدة: {fmt_time(track.duration)}",
        f"👤 بطلب: {mention(track.requester_id, track.requester)}",
    ]
    if track.source:
        lines.append(f"🎧 المصدر: {track.source}")
    lines.append(f"🔁 التكرار: {LOOP_NAMES[st.loop_mode]}  •  📜 بالانتظار: {len(st.queue)}")
    return "\n".join(lines)


def panel_markup(st: ChatState) -> InlineKeyboardMarkup:
    uid = st.current.uid if st.current else "0"
    return kb([
        [btn("▶️ تشغيل", "c:resume", GO), btn("⏸ ايقاف مؤقت", "c:pause", STOP)],
        [btn("⏮ السابق", "c:prev", GO), btn("⏹ ايقاف", "c:stop", STOP), btn("⏭ تخطي", "c:skip", GO)],
        [btn("⏪ -10 ث", "c:back", GO), btn("🔄 من البداية", "c:replay", GO), btn("⏩ +10 ث", "c:fwd", GO)],
        [btn(LOOP_BUTTONS[st.loop_mode], "c:loop", GO), btn("🔀 عشوائي", "c:shuffle", GO)],
        [btn("📜 قائمة الانتظار", "c:queue", GO), btn("❤️ مفضلة", f"fv:{uid}", FAV)],
    ])


def track_markup(track: Track, with_play: bool = False) -> InlineKeyboardMarkup:
    row = [btn("❤️ مفضلة", f"fv:{track.uid}", FAV)]
    if with_play:
        row.insert(0, btn("▶️ شغّل بالمكالمة", f"pl:{track.uid}", GO))
    return kb([row])


async def refresh_panel(st: ChatState) -> None:
    if st.panel_id and st.current:
        await edit(st.chat_id, st.panel_id, panel_text(st), panel_markup(st))


async def show_panel(st: ChatState, status: Message | None = None) -> None:
    old = st.panel_id
    text, markup = panel_text(st), panel_markup(st)
    new_id = None
    if status and await edit(st.chat_id, status.message_id, text, markup):
        new_id = status.message_id
    if not new_id:
        sent = await send(st.chat_id, text, markup)
        new_id = sent.message_id if sent else None
    if old and new_id and old != new_id:
        await delete(st.chat_id, old)
    st.panel_id = new_id


def queue_text(st: ChatState | None) -> str:
    if not st or not st.current:
        return "📭 ما فيه شي يشتغل حالياً."
    lines = [
        "📜 <b>قائمة التشغيل</b>",
        "",
        f"▶️ <b>الآن:</b> {st.current.html_title()} "
        f"[{fmt_clock(st.position())} / {fmt_time(st.current.duration)}]",
    ]
    if st.queue:
        lines += ["", f"⏳ <b>بالانتظار ({len(st.queue)}):</b>"]
        for i, track in enumerate(st.queue[:15], 1):
            lines.append(f"{i}. {esc(short(track.title, 50))} — {fmt_time(track.duration)}")
        if len(st.queue) > 15:
            lines.append(f"… و {len(st.queue) - 15} أغنية ثانية")
    else:
        lines.append("\nالقائمة فاضية بعد هذي الأغنية.")
    lines.append(f"\n🔁 التكرار: {LOOP_NAMES[st.loop_mode]}")
    return "\n".join(lines)


# ═══════════════════════════ المفضلة (لكل عضو لحاله، مقسمة لقوائم) ═══════════════════════════
# الشكل: {"<user_id>": {"lists": [{"id": 1, "name": "عود", "items": [...]}, ...], "next": 2}}
# الشكل القديم (قائمة وحدة): {"<user_id>": [...]} — يتحول تلقائياً لقائمة باسم «مفضلتي».
def _fav_user(user_id: int, create: bool = False) -> dict | None:
    key = str(user_id)
    data = FAVORITES.data.get(key)
    if isinstance(data, list):  # ترقية المفضلة القديمة بدون ما يضيع شي
        data = {"lists": [{"id": 1, "name": DEFAULT_FAV_LIST, "items": data}] if data else [], "next": 2}
        FAVORITES.data[key] = data
        FAVORITES.save()
    if not isinstance(data, dict):
        if not create:
            return None
        data = FAVORITES.data[key] = {"lists": [], "next": 1}
    return data


def fav_lists(user_id: int) -> list[dict]:
    data = _fav_user(user_id)
    return data["lists"] if data else []


def fav_get_list(user_id: int, list_id: int | None) -> dict | None:
    for fav in fav_lists(user_id):
        if fav["id"] == list_id:
            return fav
    return None


def clean_list_name(text: str | None) -> str:
    name = " ".join(str(text or "").split()).lstrip("./!").strip()
    return name[:FAV_LIST_NAME_MAX]


def fav_create_list(user_id: int, name: str) -> tuple[str, dict | None]:
    """يرجّع (created / exists / full / invalid، القائمة)."""
    name = clean_list_name(name)
    if not name:
        return "invalid", None
    data = _fav_user(user_id, create=True)
    for fav in data["lists"]:
        if fav["name"].casefold() == name.casefold():
            return "exists", fav
    if len(data["lists"]) >= MAX_FAV_LISTS:
        return "full", None
    fav = {"id": int(data.get("next") or 1), "name": name, "items": []}
    data["next"] = fav["id"] + 1
    data["lists"].append(fav)
    FAVORITES.save()
    return "created", fav


def fav_delete_list(user_id: int, list_id: int) -> dict | None:
    data = _fav_user(user_id)
    if not data:
        return None
    for index, fav in enumerate(data["lists"]):
        if fav["id"] == list_id:
            data["lists"].pop(index)
            if not data["lists"]:
                FAVORITES.data.pop(str(user_id), None)
            FAVORITES.save()
            return fav
    return None


def _default_list_id(user_id: int) -> int | None:
    lists = fav_lists(user_id)
    return lists[0]["id"] if lists else None


def fav_list(user_id: int, list_id: int | None = None) -> list[dict]:
    """أغاني قائمة وحدة، أو بدون list_id: كل أغاني العضو من كل قوائمه."""
    if list_id is None:
        return [item for fav in fav_lists(user_id) for item in fav["items"]]
    fav = fav_get_list(user_id, list_id)
    return fav["items"] if fav else []


def _same_track(item: dict, track: Track) -> bool:
    return (item.get("url") or item.get("file_id")) == track.key or bool(
        track.file_id and item.get("file_id") == track.file_id
    )


def fav_contains(user_id: int, list_id: int, track: Track) -> bool:
    return any(_same_track(item, track) for item in fav_list(user_id, list_id))


def fav_add(user_id: int, track: Track, list_id: int | None = None) -> str:
    """يرجّع added / exists / full / nolist. بدون list_id: أول قائمة (وتنشأ «مفضلتي» لو ما فيه)."""
    if list_id is None:
        list_id = _default_list_id(user_id)
        if list_id is None:
            list_id = fav_create_list(user_id, DEFAULT_FAV_LIST)[1]["id"]
    fav = fav_get_list(user_id, list_id)
    if not fav:
        return "nolist"
    items = fav["items"]
    for item in items:
        if _same_track(item, track):
            if track.file_id and not item.get("file_id"):
                item["file_id"] = track.file_id
                FAVORITES.save()
            return "exists"
    if len(items) >= MAX_FAVORITES:
        return "full"
    items.append(track.to_fav())
    FAVORITES.save()
    return "added"


def fav_remove(user_id: int, index: int, list_id: int | None = None) -> dict | None:
    if list_id is None:
        list_id = _default_list_id(user_id)
    fav = fav_get_list(user_id, list_id)
    if fav and 0 <= index < len(fav["items"]):
        removed = fav["items"].pop(index)
        FAVORITES.save()
        return removed
    return None


FAV_NAME_EXAMPLES = "مثلاً: عود، جلسات يمني، قرآن، خليجي، زوامل — أو أي اسم تبيه."


def fav_menu(user_id: int, name: str):
    """صفحة «مفضلاتي»: أزرار القوائم، وتحتها زر إضافة مفضلة جديدة."""
    lists = fav_lists(user_id)
    rows = [[btn(f"📂 {short(fav['name'], 28)} ({len(fav['items'])})", f"fo:{user_id}:{fav['id']}:0:0", FAV)]
            for fav in lists]
    if len(lists) < MAX_FAV_LISTS:
        rows.append([btn("➕ إضافة مفضلة جديدة", f"fn:{user_id}", GO)])
    rows.append([btn("❌ إغلاق", "x", FAV)])
    if lists:
        total = sum(len(fav["items"]) for fav in lists)
        text = (f"❤️ <b>مفضلاتي</b>\n👤 {mention(user_id, name)} — {len(lists)} قائمة، {total} مقطع\n"
                "📂 اختر القائمة اللي تبي تفتحها:")
    else:
        text = (f"💔 {mention(user_id, name)} ما عندك قوائم مفضلة للحين.\n"
                f"اضغط «➕ إضافة مفضلة جديدة» وسمّها.\n{FAV_NAME_EXAMPLES}")
    return text, kb(rows)


def fav_page(user_id: int, name: str, page: int, delete_mode: bool = False, list_id: int | None = None):
    """أغاني قائمة وحدة: أزرار الأغاني، وآخرها «مسح اغنية» و«تشغيل الكل»."""
    if list_id is None:
        list_id = _default_list_id(user_id)
    fav = fav_get_list(user_id, list_id)
    if not fav:
        return (
            f"💔 {mention(user_id, name)} ما عندك أغاني بالمفضلة.\n"
            "اضغط زر ❤️ مفضلة تحت أي أغنية عشان تنحفظ لك.",
            None,
        )
    items = fav["items"]
    lid = fav["id"]
    title = esc(short(fav["name"], 30))
    if not items:
        rows = [
            [btn("🗑 حذف القائمة", f"fr:{user_id}:{lid}:0", FAV)],
            [btn("🔙 رجوع لقوائمي", f"fm:{user_id}", FAV)],
        ]
        return (f"📂 <b>{title}</b>\n👤 {mention(user_id, name)}\n"
                f"القائمة فاضية؛ اضغط ❤️ مفضلة تحت أي أغنية واختر «{title}».", kb(rows))
    pages = max(1, (len(items) + FAV_PAGE_SIZE - 1) // FAV_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * FAV_PAGE_SIZE
    mode = 1 if delete_mode else 0
    rows = []
    for i, item in enumerate(items[start: start + FAV_PAGE_SIZE], start):
        label = f"{i + 1}. {short(item.get('title'), 38)}"
        rows.append([btn(f"🗑 {label}", f"fx:{user_id}:{lid}:{i}:{page}", FAV)] if delete_mode
                    else [btn(f"🎵 {label}", f"fq:{user_id}:{lid}:{i}", FAV)])
    nav = []
    if page > 0:
        nav.append(btn("⬅️ السابق", f"fo:{user_id}:{lid}:{page - 1}:{mode}", FAV))
    if page < pages - 1:
        nav.append(btn("التالي ➡️", f"fo:{user_id}:{lid}:{page + 1}:{mode}", FAV))
    if nav:
        rows.append(nav)
    if delete_mode:
        rows.append([btn("🗑 حذف القائمة كلها", f"fr:{user_id}:{lid}:0", FAV)])
        rows.append([btn("✅ تم (رجوع للقائمة)", f"fo:{user_id}:{lid}:{page}:0", GO)])
        header, hint = f"🗑 <b>اضغط على الأغنية اللي تبي تمسحها من «{title}»</b>", ""
    else:
        rows.append([btn("🗑 مسح اغنية", f"fo:{user_id}:{lid}:{page}:1", FAV),
                     btn(f"▶️ تشغيل الكل ({len(items)})", f"fz:{user_id}:{lid}", GO)])
        rows.append([btn("🔙 رجوع لقوائمي", f"fm:{user_id}", FAV)])
        header = f"📂 <b>{title}</b>"
        hint = "\n🎵 اضغط أي أغنية تنضاف لقائمة الانتظار (وتشتغل فوراً لو ما فيه شي شغال)"
    text = f"{header}\n👤 {mention(user_id, name)} — {len(items)} مقطع\n📄 صفحة {page + 1} من {pages}{hint}"
    return text, kb(rows)


def fav_delete_confirm(user_id: int, list_id: int):
    fav = fav_get_list(user_id, list_id)
    if not fav:
        return None, None
    text = (f"⚠️ متأكد تبي تحذف قائمة «<b>{esc(short(fav['name'], 30))}</b>» "
            f"وفيها {len(fav['items'])} مقطع؟")
    return text, kb([
        [btn("✅ ايوه احذفها", f"fr:{user_id}:{list_id}:1", FAV), btn("↩️ لا", f"fo:{user_id}:{list_id}:0:0", GO)],
    ])


def fav_picker(user_id: int, name: str, track: Track):
    """لما يضغط ❤️: يختار القائمة اللي يحفظ فيها المقطع."""
    lists = fav_lists(user_id)
    rows = []
    for fav in lists:
        mark = "✅ " if fav_contains(user_id, fav["id"], track) else "📂 "
        rows.append([btn(f"{mark}{short(fav['name'], 28)} ({len(fav['items'])})",
                         f"fs:{user_id}:{track.uid}:{fav['id']}", FAV)])
    if len(lists) < MAX_FAV_LISTS:
        rows.append([btn("➕ قائمة جديدة", f"fw:{user_id}:{track.uid}", GO)])
    rows.append([btn("❌ إلغاء", "x", FAV)])
    text = (f"❤️ {mention(user_id, name)} وين تبي تحفظ:\n🎵 <b>{esc(short(track.title, 60))}</b>\n"
            "اختر القائمة (✅ = موجودة فيها):")
    return text, kb(rows)


# ═══════════════════════════ إحصائيات عامة للتوب (كل القروبات) ═══════════════════════════
def _song_key(item: dict) -> str:
    return item.get("url") or item.get("file_id") or (item.get("title") or "").casefold()


def fav_global_top(limit: int = 10) -> list[tuple[str, int]]:
    """أكثر الأغاني اللي الأعضاء حطوها بمفضلتهم. العضو ينحسب مرة وحدة لكل أغنية."""
    counts: dict[str, list] = {}
    for key in list(FAVORITES.data):
        try:
            user_id = int(key)
        except ValueError:
            continue
        seen = set()
        for item in fav_list(user_id):
            song = _song_key(item)
            if not song or song in seen:
                continue
            seen.add(song)
            entry = counts.setdefault(song, [item.get("title") or "بدون عنوان", 0])
            entry[1] += 1
    ranked = sorted(counts.values(), key=lambda entry: (-entry[1], entry[0]))
    return [(title, count) for title, count in ranked[:limit]]


def _stats_bump(kind: str, chat_id: int) -> None:
    try:
        from zina.bot_stats import bump

        bump(kind, chat_id)
    except Exception:  # noqa: BLE001
        pass


def record_play(track: Track) -> None:
    """عداد التشغيل العام (كل القروبات) لتوب «الأكثر تشغيل». ما يكسر التشغيل أبداً."""
    try:
        key = track.url or track.file_id or (track.title or "").casefold()
        if not key:
            return
        entry = PLAYS.data.get(key)
        if not isinstance(entry, dict):
            entry = PLAYS.data[key] = {"title": track.title or "بدون عنوان", "count": 0}
        entry["count"] = int(entry.get("count") or 0) + 1
        entry["title"] = track.title or entry.get("title") or "بدون عنوان"
        entry["last"] = int(time.time())
        if len(PLAYS.data) > MAX_PLAY_STATS:  # نخلي الأعلى بس عشان الملف ما يكبر
            keep = sorted(PLAYS.data.items(), key=lambda kv: -int((kv[1] or {}).get("count") or 0))
            PLAYS.data = dict(keep[: MAX_PLAY_STATS // 2])
        PLAYS.save()
    except Exception:  # noqa: BLE001
        log.warning("تعذر حفظ عداد التشغيل", exc_info=True)


def plays_top(limit: int = 10) -> list[tuple[str, int]]:
    rows = [(v.get("title") or "بدون عنوان", int(v.get("count") or 0))
            for v in PLAYS.data.values() if isinstance(v, dict)]
    rows.sort(key=lambda row: (-row[1], row[0]))
    return rows[:limit]


# ═══════════════════════════ نتائج البحث ═══════════════════════════
SEARCHES: "OrderedDict[str, dict]" = OrderedDict()


def save_search(query: str, results: list[dict], user_id: int) -> str:
    sid = secrets.token_hex(4)
    SEARCHES[sid] = {"query": query, "results": results, "user": user_id}
    while len(SEARCHES) > 500:
        SEARCHES.popitem(last=False)
    return sid


def search_page(sid: str, page: int):
    data = SEARCHES.get(sid)
    if not data:
        return "⌛ انتهت صلاحية البحث، ابحث من جديد.", None
    results = data["results"]
    pages = max(1, (len(results) + SEARCH_PAGE_SIZE - 1) // SEARCH_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * SEARCH_PAGE_SIZE
    rows = [
        [btn(f"{i + 1}. {short(item['title'], 34)} ({fmt_time(item['duration'])})", f"sp:{sid}:{i}", GO)]
        for i, item in enumerate(results[start: start + SEARCH_PAGE_SIZE], start)
    ]
    nav = []
    if page > 0:
        nav.append(btn("⬅️ السابق", f"sn:{sid}:{page - 1}", GO))
    if page < pages - 1:
        nav.append(btn("التالي ➡️", f"sn:{sid}:{page + 1}", GO))
    if nav:
        rows.append(nav)
    rows.append([btn("❌ إغلاق", "x", STOP)])
    text = (
        f"🔎 نتائج البحث عن: <b>{esc(short(data['query'], 60))}</b>\n"
        f"📄 صفحة {page + 1} من {pages} — اضغط على أي نتيجة وتختار 🎵 صوت أو 🎬 فيديو"
    )
    return text, kb(rows)


# ═══════════════════════════ حساب المساعد ═══════════════════════════
ASSISTANT_READY: set[int] = set()


async def _assistant_joined(chat_id: int, tries: int = 3) -> bool:
    """بعد الانضمام: يتأكد من زينا إن المساعد صار عضو (تلجرام أحياناً يتأخر ثانية)."""
    for attempt in range(tries):
        try:
            member = await BOT.get_chat_member(chat_id, ASSISTANT_ID)
            status = str(getattr(member, "status", ""))
            if not status.endswith(("left", "kicked")):
                return True
        except TelegramAPIError:
            pass
        if attempt + 1 < tries:
            await asyncio.sleep(1)
    return False


async def ensure_assistant(chat_id: int) -> None:
    """يتأكد إن حساب المساعد موجود بالقروب، ولو مو موجود زينا يضيفه برابط دعوة."""
    if chat_id in ASSISTANT_READY:
        return
    need_join = False
    try:
        member = await BOT.get_chat_member(chat_id, ASSISTANT_ID)
        status = str(getattr(member, "status", ""))
        if status.endswith("kicked"):
            try:
                await BOT.unban_chat_member(chat_id, ASSISTANT_ID, only_if_banned=True)
            except TelegramAPIError as exc:
                raise MusicError("حساب المساعد محظور بالقروب، فكّوا الحظر عنه أو ارفعوا زينا مشرف.") from exc
            need_join = True
        elif status.endswith("left"):
            need_join = True
    except MusicError:
        raise
    except TelegramAPIError:
        need_join = True

    if need_join:
        try:
            chat = await BOT.get_chat(chat_id)
            link = (f"@{chat.username}" if chat.username else None) or chat.invite_link
            if not link:
                link = await BOT.export_chat_invite_link(chat_id)
        except TelegramAPIError as exc:
            raise MusicError(
                "ارفعوا زينا مشرف بصلاحية (دعوة المستخدمين) عشان يضيف حساب المساعد"
                f"{' @' + ASSISTANT_USERNAME if ASSISTANT_USERNAME else ''}، أو ضيفوه يدوياً."
            ) from exc
        try:
            await ASSISTANT.join_chat(link.lstrip("@") if link.startswith("@") else link)
        except UserAlreadyParticipant:
            pass
        except AttributeError as exc:
            # خلل بمكتبة pyrogrammod: تلجرام صار يرجّع ChatInviteJoinResultOk (ما فيه .chats) — الانضمام نفسه تم.
            # قبل: تطلع «❌ فشل التجهيز» ويحتاج تعيد الأمر. الحين نتأكد إنه دخل ونكمل التشغيل بنفس الأمر.
            if not await _assistant_joined(chat_id):
                raise MusicError("تعذّر إضافة حساب المساعد للقروب، أعد المحاولة بعد شوي.") from exc
        except InviteRequestSent:
            try:
                await BOT.approve_chat_join_request(chat_id, ASSISTANT_ID)
            except TelegramAPIError as exc:
                raise MusicError("وافقوا على طلب انضمام حساب المساعد للقروب.") from exc
        except RPCError as exc:
            raise MusicError(f"تعذّر إضافة حساب المساعد للقروب: {exc}") from exc
        await asyncio.sleep(1)

    try:
        await ASSISTANT.resolve_peer(chat_id)
    except Exception:  # noqa: BLE001
        async for dialog in ASSISTANT.get_dialogs():
            if dialog.chat and dialog.chat.id == chat_id:
                break
    ASSISTANT_READY.add(chat_id)


# ═══════════════════════════ التشغيل ═══════════════════════════
def _call_problem(exc: Exception) -> bool:
    """مشكلة بالمكالمة نفسها (مو بمصدر الأغنية) ← ما ينفع نجرب التحميل."""
    text = str(exc)
    return isinstance(exc, NoActiveGroupCall) or "CHAT_ADMIN_REQUIRED" in text or "GROUPCALL_FORBIDDEN" in text


PLAY_TIMES: "deque[dict]" = deque(maxlen=5)    # R84: أوقات آخر التشغيلات (بدون أسماء ولا أرقام أعضاء)


def note_timing(track: Track, prepare_secs: float | None = None) -> None:
    prep, call = (track.timing + (0.0, 0.0))[:2]
    PLAY_TIMES.append({"prepare": round(prepare_secs if prepare_secs is not None else prep, 1),
                       "call": round(call, 1), "source": track.source or YT_STATE.get("last_source") or "",
                       "direct": bool(track.stream_url), "at": time.time()})
    log.info("⏱ تشغيل: التجهيز %.1f ث • المكالمة %.1f ث • %s", PLAY_TIMES[-1]["prepare"], PLAY_TIMES[-1]["call"],
             "رابط مباشر" if track.stream_url else "ملف")


async def _refresh_link(track: Track) -> bool:
    track.stream_url = ""
    try:
        await asyncio.wait_for(resolve_stream(track), DIRECT_REFRESH_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        log.info("🎵 تجديد الرابط المباشر فشل: %s", short_error(exc) or type(exc).__name__)
        return False
    return bool(track.stream_url)


async def stream(st: ChatState, track: Track, seek: int = 0) -> None:
    began = time.monotonic()
    try:   # R82: التخطي/الأغنية الجاية ما يعلقون للأبد على تحميل
        await asyncio.wait_for(make_ready(track), PREPARE_TIMEOUT)
    except asyncio.TimeoutError:
        raise MusicError("التحميل طوّل وايد، تخطيتها.") from None
    ready_at = time.monotonic()
    track.timing = (ready_at - began, 0.0)
    ffmpeg_seek = f"-ss {int(seek)}" if seek > 0 else None
    track.direct_live = False
    attempt = 0
    while streamable(track) and stream_fresh(track) and attempt < 2:
        # R83: الصوت يشتغل من الرابط المباشر على طول (ffmpeg يقرأ وهو يشغّل) بدل ما ننتظر الأغنية تتحمل كاملة
        attempt += 1
        st.ignore_end_until = time.monotonic() + 5
        try:
            await CALLS.play(st.chat_id, MediaStream(
                track.stream_url,
                audio_parameters=AudioQuality.HIGH,
                # R86: الصوت «إجباري». بدونه: لو يوتيوب رفض الرابط (403) pytgcalls ما يطلّع خطأ — يدخل المكالمة
                # بدون صوت أبداً (microphone=None) والبوت يحسبها اشتغلت ← «صاعد يغني ومافي صوت»
                audio_flags=MediaStream.Flags.REQUIRED,
                video_flags=MediaStream.Flags.IGNORE,
                headers=track.stream_headers or None,
                ffmpeg_parameters=ffmpeg_seek,
            ), GroupCallConfig(auto_start=True))
            st.ignore_end_until = time.monotonic() + 1.5
            track.timing = (ready_at - began, time.monotonic() - ready_at)
            track.direct_live = True
            return
        except Exception as exc:  # noqa: BLE001
            if _call_problem(exc):
                raise
            why = short_error(exc) or type(exc).__name__
            age = time.monotonic() - track.stream_at
            # R87: رابط قديم انرفض ← غالباً انتهى (مو حظر) ← رابط جديد ونجرب مرة. أسرع بكثير من تحميل الملف كامل
            if attempt == 1 and age > DIRECT_REFRESH_AGE and await _refresh_link(track):
                log.info("🎵 الرابط المباشر انرفض وعمره %.0f ث (%s) — جبت رابط جديد ونجرب", age, why)
                continue
            log.warning("🎵 الرابط المباشر بدون صوت/انرفض (%s) — نحمّل الملف", why)
            _direct_failed(why, track.source, age)
            track.stream_url = ""
            track.direct_failed = True
            break
    try:
        path = await asyncio.wait_for(prepare(track), PREPARE_TIMEOUT)
    except asyncio.TimeoutError:
        raise MusicError("التحميل طوّل وايد، تخطيتها.") from None
    st.ignore_end_until = time.monotonic() + 5
    if track.video:                                 # «بث»: صوت وصورة (لو الملف بدون صورة يكمل صوت بس)
        media = MediaStream(
            path,
            audio_parameters=AudioQuality.HIGH,
            video_parameters=video_quality(),
            video_flags=MediaStream.Flags.AUTO_DETECT,
            ffmpeg_parameters=ffmpeg_seek,
        )
    else:
        media = MediaStream(
            path,
            audio_parameters=AudioQuality.HIGH,
            audio_flags=MediaStream.Flags.REQUIRED,   # R86: ملف بدون صوت ← خطأ واضح بدل مكالمة ساكتة
            video_flags=MediaStream.Flags.IGNORE,
            ffmpeg_parameters=ffmpeg_seek,
        )
    await CALLS.play(st.chat_id, media, GroupCallConfig(auto_start=True))
    st.ignore_end_until = time.monotonic() + 1.5
    track.timing = (ready_at - began, time.monotonic() - ready_at)


async def start_track(st: ChatState, track: Track, status: Message | None = None,
                      waited: float | None = None) -> str:
    """يرجّع: ok / skip (مشكلة بالأغنية) / fatal (مشكلة بالمكالمة)."""
    try:
        await stream(st, track)
    except MusicError as exc:
        if track.from_memory:
            forget_source(track.query)            # R86: الصفحة المحفوظة ما عادت تشتغل ← المرة الجاية بحث جديد
        await notify(st.chat_id, f"❌ {esc(short(track.title, 60))}: {esc(exc)}", status)
        return "skip"
    except NoActiveGroupCall:
        await notify(
            st.chat_id,
            "❌ ما فيه مكالمة صوتية شغالة، وحساب المساعد ما عنده صلاحية يفتحها.\n"
            "افتحوا المكالمة الصوتية أو ارفعوا حساب المساعد مشرف (إدارة المكالمات).",
            status,
        )
        return "fatal"
    except FileNotFoundError:
        await notify(st.chat_id, f"❌ ملف الأغنية غير موجود: {esc(short(track.title, 60))}", status)
        return "skip"
    except Exception as exc:  # noqa: BLE001
        log.exception("خطأ أثناء التشغيل")
        text = str(exc)
        if "CHAT_ADMIN_REQUIRED" in text or "GROUPCALL_FORBIDDEN" in text:
            await notify(st.chat_id, "❌ حساب المساعد يحتاج صلاحية إدارة المكالمات الصوتية.", status)
        else:
            await notify(st.chat_id, f"❌ صار خطأ أثناء التشغيل:\n<code>{esc(text[:300])}</code>", status)
        return "fatal"
    st.current = track
    st.mark_started(0)
    note_timing(track, waited)
    if track.query:
        remember_source(track.query, track)       # R86: اشتغلت فعلاً ← نحفظ صفحة المصدر للمرة الجاية
    if track.direct_live:
        watch_audio(st, track)                    # R86: «دخل المكالمة» مو دليل إن الصوت يطلع ← نتأكد
    prefetch_next(st)
    cancel_auto_leave(st.chat_id)
    record_play(track)
    _stats_bump("music", st.chat_id)
    await show_panel(st, status)
    return "ok"


_AUDIO_WATCH: set[asyncio.Task] = set()


def watch_audio(st: ChatState, track: Track) -> None:
    task = asyncio.ensure_future(_audio_watch(st, track))
    _AUDIO_WATCH.add(task)
    task.add_done_callback(_AUDIO_WATCH.discard)


async def _audio_watch(st: ChatState, track: Track) -> None:
    """R86: بعد ثواني من بداية الرابط المباشر نسأل المكالمة كم ثانية صوت طلعت فعلاً (CALLS.time).
    صفر والأغنية نفسها شغالة ومو موقفة ← الرابط ساكت (يوتيوب قطعه/ffmpeg علق) ← نعيدها من الملف مرة وحدة.
    أي شي ما نقدر نتأكد منه (المكالمة انتهت، خطأ بالقراءة) ← ما نسوي شي."""
    waited = AUDIO_CHECK_DELAY
    try:
        await asyncio.sleep(AUDIO_CHECK_DELAY)
        while True:
            if st.current is not track or st.paused or not track.direct_live or not CALLS:
                return
            played = await CALLS.time(st.chat_id)
            if not isinstance(played, (int, float)) or isinstance(played, bool):
                return
            if played >= 1:
                if waited > AUDIO_CHECK_DELAY:
                    log.info("🔊 الصوت بدأ متأخر (بعد ~%.0f ث) — الرابط سليم", waited)
                _direct_ok()
                return
            if waited >= AUDIO_CHECK_MAX:
                break
            await asyncio.sleep(AUDIO_CHECK_STEP)       # R87: صفر ≠ ساكت (الاتصال/ffmpeg لسا يبدأ)
            waited += AUDIO_CHECK_STEP
    except asyncio.CancelledError:
        return
    except Exception as exc:  # noqa: BLE001
        log.debug("audio watch: %s", exc)
        return
    log.warning("🔇 الرابط المباشر ما طلّع صوت بعد %.0f ثانية — نعيدها من الملف", waited)
    _direct_failed(f"ما طلع صوت خلال {waited:.0f} ث", track.source)
    failed = False
    async with st.lock:
        if st.current is not track or st.paused or not track.direct_live:
            return
        track.direct_failed = True
        track.stream_url = ""
        try:
            await stream(st, track)
            st.mark_started(0)
            note_timing(track)
        except Exception as exc:  # noqa: BLE001
            log.warning("🔇 إعادة الأغنية من الملف فشلت: %s", short_error(exc) or type(exc).__name__)
            failed = True
    if failed:
        await notify(st.chat_id, f"❌ {esc(short(track.title, 60))}: ما قدرت أشغّل صوتها، تخطيتها.")
        await play_next(st.chat_id, skip=True)


async def leave(chat_id: int, force: bool = False) -> None:
    cancel_call_grace(chat_id)          # R87: «ايقاف»/خطأ ← يطلع الحين، وما يبقى مؤقت قديم
    if not CALLS:
        return
    if not force and KEEP_IN_CALL(chat_id):
        try:  # نوقف الصوت بس، والمساعد يبقى يراقب السب
            await CALLS.play(chat_id, None)
            return
        except Exception as exc:  # noqa: BLE001
            log.debug("stop audio (keep in call): %s", exc)
    try:
        await CALLS.leave_call(chat_id)
    except (NotInCallError, NoActiveGroupCall):
        pass
    except Exception as exc:  # noqa: BLE001
        log.debug("leave_call: %s", exc)
    _call_reset(chat_id)


# ═══════════════════════ خروج المساعد من القروب بعد انتهاء التشغيل ═══════════════════════
# بعد ما يخلص التشغيل بخمس دقايق (ASSISTANT_LEAVE_MINUTES، 0 = يبقى دائماً) المساعد يطلع من القروب،
# ولو انطلبت أغنية قبلها ينلغي المؤقت. يرجع تلقائياً برابط الدعوة أول ما أحد يشغّل.
ASSISTANT_LEAVE_SECONDS = max(0, _env_int("ASSISTANT_LEAVE_MINUTES", 5)) * 60
_LEAVE_TASKS: dict[int, asyncio.Task] = {}


def _status_name(member) -> str:
    status = getattr(member, "status", "")
    return str(getattr(status, "value", status)).lower()


def cancel_auto_leave(chat_id: int) -> None:
    task = _LEAVE_TASKS.pop(chat_id, None)
    if task and not task.done() and task is not asyncio.current_task():
        task.cancel()


def schedule_auto_leave(chat_id: int) -> None:
    if not ASSISTANT or ASSISTANT_LEAVE_SECONDS <= 0:
        return
    cancel_auto_leave(chat_id)
    _LEAVE_TASKS[chat_id] = asyncio.create_task(
        _auto_leave_after(chat_id, ASSISTANT_LEAVE_SECONDS), name=f"assistant-leave-{chat_id}"
    )


async def _auto_leave_after(chat_id: int, delay: float) -> None:
    try:
        await asyncio.sleep(delay)
        await auto_leave_now(chat_id)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        log.exception("خروج المساعد التلقائي من %s", chat_id)
    finally:
        if _LEAVE_TASKS.get(chat_id) is asyncio.current_task():
            _LEAVE_TASKS.pop(chat_id, None)


async def auto_leave_now(chat_id: int) -> bool:
    """يطلع المساعد من القروب لو ما فيه تشغيل. يرجّع True لو طلع فعلاً."""
    if not ASSISTANT:
        return False
    st = STATES.get(chat_id)
    if st and (st.current or st.queue or st.lock.locked()):
        return False
    if KEEP_IN_CALL(chat_id):  # مراقبة سب المكالمات مفعلة: لازم يبقى
        return False
    status = ""
    if BOT:
        try:
            status = _status_name(await BOT.get_chat_member(chat_id, ASSISTANT_ID))
        except TelegramAPIError:
            status = ""
    if status in ("creator", "administrator"):
        # مرفوع مشرف/مالك: لو طلع بيخسر الإشراف (ويحتاجه لفتح المكالمة)، فيبقى.
        return False
    if status in ("left", "kicked"):
        ASSISTANT_READY.discard(chat_id)
        return False
    if CALLS:
        try:
            await CALLS.leave_call(chat_id)
        except Exception:  # noqa: BLE001 — غالباً مو داخل مكالمة أصلاً
            pass
    try:
        await ASSISTANT.leave_chat(chat_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("تعذّر خروج المساعد من %s: %s", chat_id, exc)
        return False
    ASSISTANT_READY.discard(chat_id)
    _call_reset(chat_id)
    if st and not st.current and not st.queue:
        STATES.pop(chat_id, None)
    log.info("🚪 المساعد طلع من %s بعد انتهاء التشغيل", chat_id)
    return True


# ═══════════════ R87: بعد آخر أغنية المساعد يبقى بالمكالمة شوي (بدون صوت) ═══════════════
# قبل: آخر أغنية تخلص ← يطلع على طول ← العضو يطلب الجاية ← دخول من جديد (إنشاء الاتصال + Telegram + WebRTC، 2–4 ث)
# وأول صوت بعد دخول جديد هو اللي يتأخر. الحين: يوقف الصوت ويبقى CALL_GRACE ثانية؛ أغنية خلالها ← بدون دخول جديد
# (pytgcalls يبدّل المصدر بس). ما انطلب شي ← يطلع مثل قبل. «ايقاف» وأي خطأ ← يطلع على طول مثل قبل.
CALL_GRACE = 60.0
_CALL_GRACE_TASKS: dict[int, asyncio.Task] = {}


def cancel_call_grace(chat_id: int) -> None:
    task = _CALL_GRACE_TASKS.pop(chat_id, None)
    if task and not task.done() and task is not asyncio.current_task():
        task.cancel()


async def leave_soon(chat_id: int) -> None:
    if not CALLS:
        return
    if KEEP_IN_CALL(chat_id):              # مراقبة السب: أصلاً يبقى
        await leave(chat_id)
        return
    try:
        await CALLS.play(chat_id, None)    # نوقف الصوت بس (نفس اللي تسويه مراقبة السب)
    except Exception as exc:  # noqa: BLE001
        log.debug("stop audio (grace): %s", exc)
        await leave(chat_id)
        return
    cancel_call_grace(chat_id)
    _CALL_GRACE_TASKS[chat_id] = asyncio.ensure_future(_leave_after_grace(chat_id))


async def _leave_after_grace(chat_id: int) -> None:
    try:
        await asyncio.sleep(CALL_GRACE)
        st = STATES.get(chat_id)
        if st is None:
            await leave(chat_id)
            return
        async with st.lock:                # ما نطلع وسط تشغيل أغنية جديدة
            if st.current or st.queue:
                return
            await leave(chat_id)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        log.exception("leave after grace")
    finally:
        if _CALL_GRACE_TASKS.get(chat_id) is asyncio.current_task():
            _CALL_GRACE_TASKS.pop(chat_id, None)


async def reset_state(st: ChatState, text: str, do_leave: bool = True) -> None:
    old_tracks = ([st.current] if st.current else []) + st.queue + st.history
    st.current = None
    st.queue = []
    st.history = []
    st.paused = False
    if do_leave:
        await leave(st.chat_id)
    if st.panel_id:
        await edit(st.chat_id, st.panel_id, text)
        st.panel_id = None
    for track in old_tracks:
        cleanup_track(track)
    schedule_auto_leave(st.chat_id)


async def play_next(chat_id: int, skip: bool = False, from_event: bool = False) -> None:
    st = STATES.get(chat_id)
    if not st:
        return
    async with st.lock:
        if from_event and (not st.current or time.monotonic() < st.ignore_end_until):
            return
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
                    await reset_state(st, "✅ انتهت قائمة التشغيل.", do_leave=False)
                    await leave_soon(chat_id)      # R87: يبقى دقيقة؛ الأغنية الجاية بدون دخول جديد
                    return
                nxt = st.queue.pop(0)
                remember(st, prev)  # عشان زر ⏮ السابق يرجّعها
            st.current = None
            skip = False
            result = await start_track(st, nxt)
            if result == "ok":
                return
            st.history = [t for t in st.history if t is not nxt]
            cleanup_track(nxt)
            if result == "fatal":
                await reset_state(st, "⏹ توقف التشغيل.")
                return
        await reset_state(st, "⏹ توقف التشغيل (تعذّر تشغيل الأغاني).")


async def enqueue(chat_id: int, track: Track, status: Message | None) -> None:
    """يشغّل فوراً لو ما فيه تشغيل، أو يضيف لقائمة الانتظار."""
    st = get_state(chat_id)
    cancel_auto_leave(chat_id)  # طلب جديد: لا يطلع المساعد أثناء التحميل
    cancel_call_grace(chat_id)  # R87: ولا يطلع من المكالمة (نكمل فيها بدون دخول جديد)
    began = time.monotonic()
    ready = asyncio.ensure_future(asyncio.wait_for(make_ready(track), PREPARE_TIMEOUT))   # R83: بنفس وقت المساعد
    try:
        try:
            await ensure_assistant(chat_id)
        except BaseException:
            ready.cancel()
            raise
        try:
            await ready
        except asyncio.TimeoutError:
            raise MusicError("التحميل طوّل وايد (مصدر الأغاني بطيء حالياً). جرّب مرة ثانية أو اسم ثاني.") from None
    except MusicError as exc:
        await notify(chat_id, f"❌ {esc(exc)}", status)
        if not st.current:
            schedule_auto_leave(chat_id)
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("فشل التجهيز")
        await notify(chat_id, f"❌ فشل التجهيز: <code>{esc(str(exc)[:200])}</code>", status)
        if not st.current:
            schedule_auto_leave(chat_id)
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
            await notify(chat_id, text, status, track_markup(track))
            await refresh_panel(st)
            return
        if await start_track(st, track, status, waited=time.monotonic() - began) != "ok":
            cleanup_track(track)
            schedule_auto_leave(chat_id)


async def enqueue_many(chat_id: int, tracks: list[Track], status: Message | None) -> None:
    if not tracks:
        return
    st = get_state(chat_id)
    if st.current:
        async with st.lock:
            st.queue.extend(tracks)
            prefetch_next(st)
        await notify(chat_id, f"➕ تمت إضافة {len(tracks)} أغنية لقائمة الانتظار.", status)
        await refresh_panel(st)
        return
    await enqueue(chat_id, tracks[0], status)
    if len(tracks) > 1:
        async with st.lock:
            st.queue.extend(tracks[1:])
            if st.current:
                prefetch_next(st)
        await refresh_panel(st)


async def deliver_audio(chat_id: int, track: Track, reply_to: int | None, status: Message | None,
                        caption_extra: str = "", is_private: bool = False) -> None:
    """يرسل الأغنية كملف صوتي (يوت / البحث بالخاص)."""
    try:
        if status:
            await edit(chat_id, status.message_id, f"⬇️ جاري تحميل: <b>{esc(short(track.title, 60))}</b>")
        await prepare(track)
        caption = f"🎵 <b>{track.html_title()}</b>\n⏱ المدة: {fmt_time(track.duration)}"
        if track.source:
            caption += f"\n🎧 المصدر: {track.source}"
        if track.requester:
            caption += f"\n👤 بطلب: {mention(track.requester_id, track.requester)}"
        caption += caption_extra
        sent = await BOT.send_audio(
            chat_id,
            FSInputFile(track.path),
            caption=caption[:1024],
            duration=track.duration or None,
            performer=short(track.performer, 60) or None,
            title=short(track.title, 60),
            reply_parameters=ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
            if reply_to else None,
            reply_markup=None if is_private else track_markup(track, with_play=True),
            request_timeout=300,
        )
        if sent and sent.audio:
            track.file_id = sent.audio.file_id  # المرات الجاية من تلجرام بدل يوتيوب
        record_play(track)
        _stats_bump("music", chat_id)
        if status:
            await delete(chat_id, status.message_id)
    except MusicError as exc:
        await notify(chat_id, f"❌ {esc(exc)}", status)
    except Exception as exc:  # noqa: BLE001
        log.exception("فشل إرسال الملف الصوتي")
        await notify(chat_id, f"❌ فشل الإرسال: <code>{esc(str(exc)[:200])}</code>", status)
    finally:
        cleanup_track(track)


VIDEO_FILE_MAX_SECONDS = 10 * 60               # «فيد»: أكبر مدة 10 دقايق
VIDEO_FILE_MAX_BYTES = 50 * 1024 * 1024         # وأكبر حجم 50 ميجا (حد رفع البوتات بتلجرام)
VIDEO_FILE_HEIGHTS = (720, 480, 360)            # لو طلع أكبر من 50 ميجا نجرب دقة أقل


def download_video_file(url: str, fallback_query: str = "") -> tuple[dict, str]:
    """يحمّل فيديو لـ«فيد»: ≤10 دقايق و≤50 ميجا. يبدأ 720 ولو كبر الحجم ينزل للدقة الأقل."""
    for height in VIDEO_FILE_HEIGHTS:
        info, path = ytdl_download(url, fallback_query, True, height=height,
                                   max_seconds=VIDEO_FILE_MAX_SECONDS, tag=f"_f{height}")
        if os.path.getsize(path) <= VIDEO_FILE_MAX_BYTES:
            return info, path
        try:
            os.remove(path)
        except OSError:
            pass
    raise MusicError("حجم الفيديو أكبر من 50 ميجا حتى بأقل دقة.")


async def deliver_video(chat_id: int, track: Track, reply_to: int | None, status: Message | None,
                        caption_extra: str = "", is_private: bool = False) -> None:
    """«فيد» / اختيار فيديو من «بحث»: يرسل المقطع كفيديو (≤10 دقايق، ≤50 ميجا)."""
    path = ""
    try:
        if track.duration and track.duration > VIDEO_FILE_MAX_SECONDS:
            raise MusicError(f"مدة المقطع ({fmt_time(track.duration)}) أطول من 10 دقايق.")
        if not track.url:
            raise MusicError("ما فيه رابط للمقطع.")
        if status:
            await edit(chat_id, status.message_id, f"⬇️ جاري تحميل الفيديو: <b>{esc(short(track.title, 60))}</b>")
        fallback = "" if track.title == track.url else track.title
        info, path = await run_music(download_video_file, track.url, fallback)
        track.url = info.get("webpage_url") or track.url
        if not track.title or track.title == track.url:
            track.title = info.get("title") or track.title
        track.duration = track.duration or int(info.get("duration") or 0)
        caption = f"🎬 <b>{track.html_title()}</b>\n⏱ المدة: {fmt_time(track.duration)}"
        if track.requester:
            caption += f"\n👤 بطلب: {mention(track.requester_id, track.requester)}"
        caption += caption_extra
        await BOT.send_video(
            chat_id,
            FSInputFile(path),
            caption=caption[:1024],
            duration=track.duration or None,
            width=int(info.get("width") or 0) or None,
            height=int(info.get("height") or 0) or None,
            supports_streaming=True,
            reply_parameters=ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
            if reply_to else None,
            request_timeout=300,
        )
        if status:
            await delete(chat_id, status.message_id)
    except MusicError as exc:
        await notify(chat_id, f"❌ {esc(exc)}", status)
    except Exception as exc:  # noqa: BLE001
        log.exception("فشل إرسال الفيديو")
        await notify(chat_id, f"❌ فشل إرسال الفيديو: <code>{esc(str(exc)[:200])}</code>", status)
    finally:
        if path and not file_in_use(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ═══════════════════════════ التحكم ═══════════════════════════
async def control(chat_id: int, action: str) -> tuple[str, bool]:
    """ينفّذ أمر تحكم (الصلاحيات يتحقق منها الراوتر). يرجّع (النص, تنبيه منبثق؟)."""
    st = STATES.get(chat_id)
    if not st or not st.current:
        return "📭 ما فيه شي يشتغل حالياً.", True

    if action == "pause":
        if st.paused:
            return "⏸ متوقف مؤقتاً أصلاً.", False
        await CALLS.pause(chat_id)
        st.mark_paused()
        await refresh_panel(st)
        return "⏸ تم الإيقاف المؤقت.", False

    if action == "resume":
        if not st.paused:
            return "▶️ شغّال أصلاً.", False
        await CALLS.resume(chat_id)
        st.mark_resumed()
        await refresh_panel(st)
        return "▶️ تم استئناف التشغيل.", False

    if action == "skip":
        await play_next(chat_id, skip=True)
        return "⏭ تم التخطي.", False

    if action == "prev":
        restart_current = False
        async with st.lock:
            if not st.current:
                return "📭 ما فيه شي يشتغل.", True
            if not st.history:
                return "⏮ ما فيه أغنية سابقة.", True
            target = st.history.pop()
            current = st.current
            # مثل الجوال: السابقة تشتغل الحين، والحالية ترجع أول قائمة الانتظار، والباقي بمكانه
            st.queue = [t for t in st.queue if t is not target]
            st.current = None
            result = await start_track(st, target)
            if result == "ok":
                if current is not target:
                    st.queue.insert(0, current)
                await refresh_panel(st)
                return f"⏮ رجعنا للسابقة: {short(target.title, 60)}", False
            cleanup_track(target)
            st.queue.insert(0, current)
            if result == "fatal":
                await reset_state(st, "⏹ توقف التشغيل.")
                return "❌ تعذّر تشغيل الأغنية السابقة.", True
            restart_current = True
        if restart_current:  # السابقة فشلت: نرجع للحالية
            await play_next(chat_id)
        return "❌ تعذّر تشغيل الأغنية السابقة، رجعنا للحالية.", True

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
                target = st.position() + (SEEK_STEP if action == "fwd" else -SEEK_STEP)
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


# ═══════════════════════════ أحداث المكالمة ═══════════════════════════
DROP_HELP = (
    "⏹ حساب المساعد طلع من المكالمة أكثر من مرة، فوقفت التشغيل.\n\n"
    "<b>الأسباب الشائعة:</b>\n"
    "• حساب المساعد هو نفس حسابك وأنت داخل المكالمة من جوالك — تلجرام يسمح بدخول "
    "<b>جهاز واحد بس</b> لكل حساب. الحل: رقم ثاني للمساعد.\n"
    "• مشرف طرد حساب المساعد من المكالمة.\n"
    "• مشكلة في اتصال السيرفر."
)


async def on_stream_end(_, update) -> None:
    st = STATES.get(update.chat_id)
    if not st or not st.current or time.monotonic() < st.ignore_end_until:
        return
    await play_next(update.chat_id, from_event=True)


async def on_left_call(_, update) -> None:
    _call_reset(update.chat_id)
    st = STATES.get(update.chat_id)
    if st and st.current:
        await reset_state(st, "⏹ المكالمة انقفلت أو انطرد حساب المساعد — توقف التشغيل.", do_leave=False)
    if update.status & ChatUpdate.Status.KICKED or update.status & ChatUpdate.Status.LEFT_GROUP:
        ASSISTANT_READY.discard(update.chat_id)


async def handle_call_drop(chat_id: int, kicked: bool = False) -> None:
    """المساعد طلع فجأة: نرجّعه ونكمل من نفس الثانية، ولو تكرر نوقف ونشرح."""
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
        _call_reset(chat_id)  # الاتصال الجديد يحتاج يرجع يسمع (مراقبة السب)
        try:
            await stream(st, st.current, seek=position)
        except Exception as exc:  # noqa: BLE001
            log.warning("rejoin failed: %s", exc)
            await reset_state(st, DROP_HELP)
            return
        st.mark_started(position)
    await refresh_panel(st)
    await send(chat_id, f"🔄 حساب المساعد طلع من المكالمة — رجّعته وكمّلت من {fmt_clock(position)}")


async def on_participant_left(_, update) -> None:
    if not ASSISTANT_ID or update.participant.user_id != ASSISTANT_ID:
        return
    kicked = bool(update.action & GroupCallParticipant.Action.KICKED)
    await asyncio.sleep(1)
    await handle_call_drop(update.chat_id, kicked)


async def call_watchdog() -> None:
    """كل 6 ثواني: يتأكد إن المساعد فعلاً داخل المكالمة (لو انقطع الاتصال بصمت)."""
    while True:
        await asyncio.sleep(6)
        try:
            active = await CALLS.group_calls
        except Exception as exc:  # noqa: BLE001
            log.debug("watchdog: %s", exc)
            continue
        for chat_id, st in list(STATES.items()):
            if (st.current and not st.lock.locked()
                    and time.monotonic() > st.ignore_end_until + 4 and chat_id not in active):
                try:
                    await handle_call_drop(chat_id)
                except Exception:  # noqa: BLE001
                    log.exception("watchdog drop handling")


# ═══════════════════════════ التشغيل والإيقاف ═══════════════════════════
def _find_deno() -> str | None:
    path = shutil.which("deno")
    if path:
        return path
    try:
        import deno

        return deno.find_deno_bin()
    except Exception:  # noqa: BLE001
        return None


async def start_music(bot: Bot) -> bool:
    """يشغّل حساب المساعد. ما يرمي أخطاء أبداً — لو فشل، زينا يكمل بدون موسيقى."""
    global BOT, ASSISTANT, CALLS, ASSISTANT_ID, ASSISTANT_USERNAME, ENABLED, DISABLED_REASON
    global DENO_PATH, CFG, _WATCHDOG
    BOT = bot
    CFG = _cfg()
    if LIBS_ERROR is not None:
        DISABLED_REASON = "مكتبات الموسيقى غير مثبتة على السيرفر."
        log.warning("🎵 الموسيقى متوقفة: المكتبات ناقصة (%s)", LIBS_ERROR)
        return False
    missing = [name for name, value in (("API_ID", CFG["api_id"]), ("API_HASH", CFG["api_hash"]),
                                        ("SESSION_STRING", CFG["session"])) if not value]
    if missing:
        DISABLED_REASON = "الموسيقى غير مفعّلة: ناقص " + "، ".join(missing) + " في ملف .env"
        log.warning("🎵 الموسيقى متوقفة: ناقص %s", ", ".join(missing))
        return False
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        log.error("🎵 ffmpeg/ffprobe غير موجود على السيرفر — التشغيل بالمكالمة ما راح يشتغل.")
    DENO_PATH = await asyncio.to_thread(_find_deno)
    DOWNLOADS_DIR.mkdir(exist_ok=True)
    try:  # أغاني كانت شغالة قبل التحديث/الريستارت: ملفاتها تبقى عشان ترجع تكمل على طول
        from zina import runtime_state

        keep = runtime_state.resume_paths()
    except Exception:  # noqa: BLE001
        keep = set()
    clear_downloads(keep)
    try:
        ASSISTANT = Client(
            name="zeena_assistant",
            api_id=CFG["api_id"],
            api_hash=CFG["api_hash"],
            session_string=CFG["session"],
            in_memory=True,
        )
        CALLS = PyTgCalls(ASSISTANT)
        CALLS.on_update(call_filters.stream_end(StreamEnded.Type.AUDIO))(on_stream_end)
        CALLS.on_update(call_filters.chat_update(ChatUpdate.Status.LEFT_CALL))(on_left_call)
        CALLS.on_update(call_filters.call_participant(
            GroupCallParticipant.Action.LEFT | GroupCallParticipant.Action.KICKED))(on_participant_left)
        await CALLS.start()
        me = await ASSISTANT.get_me()
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        if "USER_DEACTIVATED" in text:
            DISABLED_REASON = "حساب المساعد (SESSION_STRING) محذوف أو محظور من تلجرام."
        elif any(code in text for code in ("AUTH_KEY_UNREGISTERED", "SESSION_REVOKED", "SESSION_EXPIRED",
                                           "AUTH_KEY_DUPLICATED")):
            DISABLED_REASON = "SESSION_STRING انتهى أو انحذف — استخرج واحد جديد."
        elif "API_ID" in text:
            DISABLED_REASON = "API_ID أو API_HASH غلط."
        else:
            DISABLED_REASON = f"تعذّر تشغيل حساب المساعد: {text[:150]}"
        log.error("🎵 الموسيقى متوقفة: %s", DISABLED_REASON)
        ASSISTANT = CALLS = None
        return False
    ASSISTANT_ID = me.id
    ASSISTANT_USERNAME = me.username or ""
    ENABLED = True
    _WATCHDOG = asyncio.create_task(call_watchdog(), name="music-watchdog")
    try:  # رسائل دردشة المكالمة (غير دردشة القروب) يشوفها المساعد بس
        from zina.music import call_chat_guard

        call_chat_guard.register(ASSISTANT)
    except Exception:  # noqa: BLE001
        log.exception("💬 حماية دردشة المكالمة ما اشتغلت")
    try:
        from zina.music import voice_guard

        await voice_guard.start()
    except Exception:  # noqa: BLE001
        log.exception("🎙 مراقبة سب المكالمات ما اشتغلت")
    log.info("🎵 الموسيقى شغالة — المساعد: %s (%s) | Groq: %s | بحث YouTube API: %s | deno: %s",
             ASSISTANT_USERNAME or "-", ASSISTANT_ID, "شغال" if ai_ready() else "متوقف",
             "شغال" if youtube_api_key() else "متوقف (yt-dlp بس)",
             "موجود" if DENO_PATH else "غير موجود")
    return True


async def stop_music() -> None:
    global ENABLED
    ENABLED = False
    if _WATCHDOG:
        _WATCHDOG.cancel()
    for chat_id in list(_LEAVE_TASKS):
        cancel_auto_leave(chat_id)
    await cancel_background()
    try:
        from zina.music import voice_guard

        listening = set(voice_guard.LISTENING)
        await voice_guard.stop_all()
    except Exception:  # noqa: BLE001
        listening = set()
    for chat_id in set(STATES) | listening:
        await leave(chat_id, force=True)
    if ASSISTANT:
        try:
            await ASSISTANT.stop()
        except Exception:  # noqa: BLE001
            pass
