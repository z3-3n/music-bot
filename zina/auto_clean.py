"""التنظيف التلقائي والذكي.

- **التنظيف التلقائي**: كل رسالة من الأنواع المختارة تنحذف بعد «وقت التنظيف».
- **التنظيف الذكي**: يجمع رسائل الأنواع المختارة ويحذفها دفعة واحدة إذا وصل
  عددها «عدد التنظيف» أو مر «وقت التنظيف» على أول رسالة — أيهما أسبق — ثم
  يرسل «رسالة التنظيف» (إن وُضعت) وتنحذف بعد ثوانٍ.
- **تنظيف القنوات**: يحذف فوراً الرسائل المرسلة باسم قناة.
- **إخفاء الأمر**: يحذف رسالة أمر التنظيف بعد تنفيذه.
- ``مسح + النوع``: يحذف الرسائل الحديثة من ذلك النوع التي شافها البوت.

كل الأنواع افتراضياً «لا». المستثنون (رفع استثناء) وصاحب القروب/الأساسي لا
تنحذف رسائلهم. فتح اللوحة (اختيار الأنواع) لصاحب القروب أو الأساسي، وبعدها
التفعيل والتعطيل بالأوامر لأصحاب الرتب (ادمن فما فوق)، والوقت/العدد/الرسالة
و«مسح + النوع» للمالك فما فوق.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections import deque

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.db import all_rows, execute, one
from zina.roles import ROLE_POWER, can_manage_exemptions, is_exempt, power

router = Router(name="auto_clean")
log = logging.getLogger(__name__)

PANEL_POWER = ROLE_POWER["اساسي"]  # group owner (creator) or «اساسي»
COMMAND_POWER = ROLE_POWER["مالك"]  # الوقت/العدد/الرسالة/مسح + النوع
# بعد ما يجهّز الأساسي الأنواع من اللوحة، أصحاب الرتب (ادمن فما فوق + مشرفي تيليجرام)
# يفعّلون ويعطّلون التنظيف عادي.
TOGGLE_POWER = ROLE_POWER["ادمن"]
DEFAULT_DELAY = 300
DEFAULT_COUNT = 50
MIN_DELAY, MAX_DELAY = 10, 24 * 3600
MIN_COUNT, MAX_COUNT = 2, 1000
NOTICE_SECONDS = 10
TRACK_PER_CHAT = 3000
TRACK_MAX_AGE = 47 * 3600  # Telegram only deletes messages younger than 48h

CLEAN_TYPES = (
    ("videos", "الفيديو"), ("stickers", "الملصقات"), ("premium_stickers", "الملصقات المميزة"),
    ("animations", "المتحركة"), ("voice", "البصمات"), ("audios", "الصوت"),
    ("documents", "الملفات"), ("photos", "الصور"), ("links", "الروابط"),
    ("usernames", "المعرفات"), ("spoiler", "التشويش"), ("quotes", "الاقتباس"),
    ("forwards", "التوجيه"), ("edited", "الرسائل المعدلة"),
)
TYPE_LABELS = dict(CLEAN_TYPES)
# Words accepted after «مسح» (exact phrase) → type key.
TYPE_WORDS = {
    **{label: key for key, label in CLEAN_TYPES},
    "الفيديوهات": "videos", "الفديو": "videos", "الستيكرات": "stickers", "الملصقات البريميوم": "premium_stickers",
    "الملصقات المميزه": "premium_stickers", "المتحركات": "animations", "الصور المتحركة": "animations",
    "البصمه": "voice", "الفويسات": "voice", "الاغاني": "audios", "الأغاني": "audios", "الصوتيات العامة": "audios",
    "الصوره": "photos", "الرابط": "links", "اليوزرات": "usernames", "المعرفات واليوزرات": "usernames",
    "الاقتباسات": "quotes", "الردود المقتبسة": "quotes", "المحول": "forwards", "التحويل": "forwards",
    "المعدله": "edited", "المعدلة": "edited", "التعديل": "edited", "الرسائل المعدله": "edited",
}
_LINK_RE = re.compile(r"(?:https?://|www\.|t\.me/|telegram\.me/)", re.IGNORECASE)
_USERNAME_RE = re.compile(r"(?<![\w])@[A-Za-z][A-Za-z0-9_]{3,31}")

_SETTINGS_CACHE: dict[int, tuple[float, dict]] = {}
_CACHE_TTL = 30.0
_TRACK: dict[int, deque] = {}
_FLUSH_LOCKS: dict[int, asyncio.Lock] = {}
_tasks: set = set()

SETTINGS_TEXTS = {"التنظيف", "اعدادات التنظيف", "إعدادات التنظيف", "لوحة التنظيف"}
TOGGLES = {
    "التنظيف التلقائي": "auto_enabled",
    "التنظيف الذكي": "smart_enabled",
    "تنظيف القنوات": "channels",
    "اخفاء الامر": "hide_command", "إخفاء الأمر": "hide_command", "اخفاء الأمر": "hide_command", "إخفاء الامر": "hide_command",
}
TOGGLE_RE = re.compile(r"^\.?(تفعيل|تعطيل)\s+(" + "|".join(map(re.escape, TOGGLES)) + r")\s*$")
DELAY_RE = re.compile(r"^\.?ضع\s+وقت\s+التنظيف\s+([0-9٠-٩]+)\s*(ثانيه|ثانية|ثواني|ث|دقيقه|دقيقة|دقايق|دقائق|د|ساعه|ساعة|ساعات|س)?\s*$")
COUNT_RE = re.compile(r"^\.?ضع\s+عدد\s+التنظيف\s+([0-9٠-٩]+)\s*$")
MESSAGE_RE = re.compile(r"^\.?ضع\s+رسالة\s+التنظيف\s+(.{1,300})$", re.S)
MESSAGE_CLEAR = {"حذف رسالة التنظيف", "مسح رسالة التنظيف", "الغاء رسالة التنظيف"}
WIPE_RE = re.compile(r"^\.?مسح\s+(.+?)\s*$")
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _spawn(coro):
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def init_auto_clean_db():
    await execute("""CREATE TABLE IF NOT EXISTS clean_settings(
        chat_id INTEGER PRIMARY KEY,
        auto_enabled INTEGER NOT NULL DEFAULT 0,
        smart_enabled INTEGER NOT NULL DEFAULT 0,
        channels INTEGER NOT NULL DEFAULT 0,
        hide_command INTEGER NOT NULL DEFAULT 0,
        delay_seconds INTEGER NOT NULL DEFAULT 300,
        smart_count INTEGER NOT NULL DEFAULT 50,
        clean_message TEXT,
        auto_types TEXT NOT NULL DEFAULT '',
        smart_types TEXT NOT NULL DEFAULT ''
    )""")
    await execute("""CREATE TABLE IF NOT EXISTS clean_queue(
        chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, due_at REAL NOT NULL,
        PRIMARY KEY(chat_id,message_id))""")
    await execute("CREATE INDEX IF NOT EXISTS idx_clean_queue_due ON clean_queue(due_at)")
    await execute("""CREATE TABLE IF NOT EXISTS clean_smart_buffer(
        chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, created_at REAL NOT NULL,
        PRIMARY KEY(chat_id,message_id))""")


# ---------------------------------------------------------------- settings
def _defaults(chat_id: int) -> dict:
    return {
        "chat_id": chat_id, "auto_enabled": False, "smart_enabled": False, "channels": False,
        "hide_command": False, "delay_seconds": DEFAULT_DELAY, "smart_count": DEFAULT_COUNT,
        "clean_message": None, "auto_types": set(), "smart_types": set(),
    }


async def get_settings(chat_id: int) -> dict:
    now = time.monotonic()
    cached = _SETTINGS_CACHE.get(chat_id)
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    row = await one(
        "SELECT auto_enabled,smart_enabled,channels,hide_command,delay_seconds,smart_count,clean_message,auto_types,smart_types "
        "FROM clean_settings WHERE chat_id=?", (chat_id,),
    )
    settings = _defaults(chat_id)
    if row:
        settings.update({
            "auto_enabled": bool(row[0]), "smart_enabled": bool(row[1]), "channels": bool(row[2]),
            "hide_command": bool(row[3]), "delay_seconds": int(row[4]), "smart_count": int(row[5]),
            "clean_message": row[6],
            "auto_types": {t for t in (row[7] or "").split(",") if t in TYPE_LABELS},
            "smart_types": {t for t in (row[8] or "").split(",") if t in TYPE_LABELS},
        })
    if len(_SETTINGS_CACHE) > 4096:
        _SETTINGS_CACHE.clear()
    _SETTINGS_CACHE[chat_id] = (now, settings)
    return settings


async def update_settings(chat_id: int, **values) -> dict:
    await execute("INSERT OR IGNORE INTO clean_settings(chat_id) VALUES(?)", (chat_id,))
    for column, value in values.items():
        if column in {"auto_types", "smart_types"}:
            value = ",".join(sorted(value))
        elif isinstance(value, bool):
            value = int(value)
        await execute(f"UPDATE clean_settings SET {column}=? WHERE chat_id=?", (value, chat_id))
    _SETTINGS_CACHE.pop(chat_id, None)
    return await get_settings(chat_id)


# ---------------------------------------------------------------- classify
def clean_types(message) -> set[str]:
    found: set[str] = set()
    text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    entities = list(getattr(message, "entities", None) or []) + list(getattr(message, "caption_entities", None) or [])
    entity_types = {getattr(getattr(e, "type", None), "value", getattr(e, "type", None)) for e in entities}
    if getattr(message, "video", None):
        found.add("videos")
    sticker = getattr(message, "sticker", None)
    if sticker:
        found.add("stickers")
        if getattr(sticker, "premium_animation", None) or getattr(sticker, "custom_emoji_id", None):
            found.add("premium_stickers")
    if "custom_emoji" in entity_types:
        found.add("premium_stickers")
    animation = getattr(message, "animation", None)
    if animation:
        found.add("animations")
    if getattr(message, "voice", None):
        found.add("voice")
    if getattr(message, "audio", None):
        found.add("audios")
    if getattr(message, "document", None) and not animation:
        found.add("documents")
    if getattr(message, "photo", None):
        found.add("photos")
    if entity_types & {"url", "text_link"} or (text and _LINK_RE.search(text)):
        found.add("links")
    if entity_types & {"mention", "text_mention"} or (text and _USERNAME_RE.search(text)):
        found.add("usernames")
    if "spoiler" in entity_types or getattr(message, "has_media_spoiler", None):
        found.add("spoiler")
    if getattr(message, "quote", None) or getattr(message, "reply_to_message", None):
        found.add("quotes")
    if getattr(message, "forward_origin", None) or getattr(message, "forward_date", None):
        found.add("forwards")
    if getattr(message, "edit_date", None):
        found.add("edited")
    return found


def _is_channel_post(message) -> bool:
    sender_chat = getattr(message, "sender_chat", None)
    if not sender_chat or getattr(sender_chat, "type", None) != "channel":
        return False
    if getattr(message, "is_automatic_forward", None):
        return False  # the group's own linked channel posts
    return sender_chat.id != message.chat.id


def _track(message, types: set[str]) -> None:
    chat_id = message.chat.id
    bucket = _TRACK.get(chat_id)
    if bucket is None:
        if len(_TRACK) > 2000:
            _TRACK.clear()
        bucket = _TRACK[chat_id] = deque(maxlen=TRACK_PER_CHAT)
    user_id = message.from_user.id if message.from_user else 0
    bucket.append((message.message_id, frozenset(types), user_id, time.time()))


async def _spared(bot, chat_id: int, user) -> bool:
    if not user or getattr(user, "is_bot", False):
        return True
    if await is_exempt(chat_id, user.id):
        return True
    try:
        return await can_manage_exemptions(bot, chat_id, user.id)
    except TelegramAPIError:
        return False


async def _delete_many(bot, chat_id: int, message_ids: list[int]) -> int:
    deleted = 0
    ids = list(dict.fromkeys(message_ids))
    for start in range(0, len(ids), 100):
        chunk = ids[start:start + 100]
        try:
            await bot.delete_messages(chat_id, chunk)
            deleted += len(chunk)
        except TelegramAPIError:
            for message_id in chunk:
                try:
                    await bot.delete_message(chat_id, message_id)
                    deleted += 1
                except TelegramAPIError:
                    pass
    return deleted


async def _notice(bot, chat_id: int, text: str, ttl: float = NOTICE_SECONDS):
    try:
        sent = await bot.send_message(chat_id, text)
    except TelegramAPIError:
        return
    async def _later():
        await asyncio.sleep(ttl)
        try:
            await bot.delete_message(chat_id, sent.message_id)
        except TelegramAPIError:
            pass
    _spawn(_later())


async def flush_smart(bot, chat_id: int) -> int:
    lock = _FLUSH_LOCKS.setdefault(chat_id, asyncio.Lock())
    async with lock:
        rows = await all_rows("SELECT message_id FROM clean_smart_buffer WHERE chat_id=?", (chat_id,))
        if not rows:
            return 0
        ids = [row[0] for row in rows]
        await execute("DELETE FROM clean_smart_buffer WHERE chat_id=?", (chat_id,))
    deleted = await _delete_many(bot, chat_id, ids)
    settings = await get_settings(chat_id)
    if settings["clean_message"] and deleted:
        text = settings["clean_message"].replace("{العدد}", str(deleted)).replace("{count}", str(deleted))
        await _notice(bot, chat_id, html.escape(text))
    return deleted


async def process_message(bot, message) -> None:
    if message.chat.type not in ("group", "supergroup"):
        return
    settings = await get_settings(message.chat.id)
    if settings["channels"] and _is_channel_post(message):
        await _delete_many(bot, message.chat.id, [message.message_id])
        return
    types = clean_types(message)
    if not types:
        return
    _track(message, types)
    auto = settings["auto_enabled"] and bool(types & settings["auto_types"])
    smart = settings["smart_enabled"] and bool(types & settings["smart_types"])
    if not (auto or smart):
        return
    if await _spared(bot, message.chat.id, message.from_user):
        return
    now = time.time()
    if auto:
        await execute(
            "INSERT OR IGNORE INTO clean_queue(chat_id,message_id,due_at) VALUES(?,?,?)",
            (message.chat.id, message.message_id, now + settings["delay_seconds"]),
        )
    if smart:
        await execute(
            "INSERT OR IGNORE INTO clean_smart_buffer(chat_id,message_id,created_at) VALUES(?,?,?)",
            (message.chat.id, message.message_id, now),
        )
        count = await one("SELECT COUNT(*) FROM clean_smart_buffer WHERE chat_id=?", (message.chat.id,))
        if count and count[0] >= settings["smart_count"]:
            await flush_smart(bot, message.chat.id)


async def run_due(bot, now: float | None = None) -> None:
    """One worker tick: delete due auto-clean messages and time-expired smart buffers."""
    now = time.time() if now is None else now
    rows = await all_rows("SELECT chat_id,message_id FROM clean_queue WHERE due_at<=? ORDER BY due_at LIMIT 500", (now,))
    by_chat: dict[int, list[int]] = {}
    for chat_id, message_id in rows:
        by_chat.setdefault(chat_id, []).append(message_id)
    for chat_id, ids in by_chat.items():
        await execute(
            f"DELETE FROM clean_queue WHERE chat_id=? AND message_id IN ({','.join('?' * len(ids))})", (chat_id, *ids)
        )
        await _delete_many(bot, chat_id, ids)
    smart_rows = await all_rows("SELECT chat_id,MIN(created_at) FROM clean_smart_buffer GROUP BY chat_id")
    for chat_id, oldest in smart_rows:
        settings = await get_settings(chat_id)
        if not settings["smart_enabled"] or oldest + settings["delay_seconds"] <= now:
            if settings["smart_enabled"]:
                await flush_smart(bot, chat_id)
            else:
                await execute("DELETE FROM clean_smart_buffer WHERE chat_id=?", (chat_id,))
    await execute("DELETE FROM clean_queue WHERE due_at<?", (now - 48 * 3600,))


async def auto_clean_worker(bot):
    while True:
        try:
            await run_due(bot)
        except Exception:
            log.exception("Auto-clean worker iteration failed")
        await asyncio.sleep(5)


class AutoCleanMiddleware(BaseMiddleware):
    """Outer middleware (message + edited_message). Never blocks other handlers."""

    async def __call__(self, handler, event, data):
        if isinstance(event, Message) and event.chat.type in ("group", "supergroup"):
            try:
                await process_message(data.get("bot") or event.bot, event)
            except Exception:
                log.exception("Auto-clean failed for message in %s", event.chat.id)
        return await handler(event, data)


# ---------------------------------------------------------------- panel
def _yes(value: bool) -> str:
    return "نعم ✅" if value else "لا"


def _human_delay(seconds: int) -> str:
    if seconds % 3600 == 0:
        return f"{seconds // 3600} ساعة"
    if seconds % 60 == 0:
        return f"{seconds // 60} دقيقة"
    return f"{seconds} ثانية"


def panel_text(settings: dict) -> str:
    return (
        "🧹 <b>إعدادات التنظيف</b>\n"
        f"التنظيف التلقائي: {_yes(settings['auto_enabled'])} — يحذف الأنواع المختارة بعد {_human_delay(settings['delay_seconds'])}\n"
        f"التنظيف الذكي: {_yes(settings['smart_enabled'])} — يحذف دفعة عند {settings['smart_count']} رسالة أو {_human_delay(settings['delay_seconds'])} (أيهما أسبق)\n"
        f"تنظيف القنوات: {_yes(settings['channels'])}\n"
        f"إخفاء الأمر: {_yes(settings['hide_command'])}\n"
        f"رسالة التنظيف: {html.escape(settings['clean_message']) if settings['clean_message'] else 'لا'}\n\n"
        "المستثنون (رفع استثناء) ما تنحذف رسائلهم."
    )


def panel_keyboard(settings: dict, owner_id: int):
    chat_id = settings["chat_id"]
    cb = lambda action: f"acl:{owner_id}:{chat_id}:{action}"  # noqa: E731
    return _kb([
        [InlineKeyboardButton(text=f"🧹 التلقائي: {_yes(settings['auto_enabled'])}", callback_data=cb("t:auto_enabled")),
         InlineKeyboardButton(text=f"🧠 الذكي: {_yes(settings['smart_enabled'])}", callback_data=cb("t:smart_enabled"))],
        [InlineKeyboardButton(text=f"📢 تنظيف القنوات: {_yes(settings['channels'])}", callback_data=cb("t:channels")),
         InlineKeyboardButton(text=f"🙈 إخفاء الأمر: {_yes(settings['hide_command'])}", callback_data=cb("t:hide_command"))],
        [InlineKeyboardButton(text="📂 أنواع التنظيف التلقائي", callback_data=cb("types:auto")),
         InlineKeyboardButton(text="📂 أنواع التنظيف الذكي", callback_data=cb("types:smart"))],
        [InlineKeyboardButton(text=f"⏱ وقت التنظيف: {_human_delay(settings['delay_seconds'])}", callback_data=cb("delay")),
         InlineKeyboardButton(text=f"🔢 عدد التنظيف: {settings['smart_count']}", callback_data=cb("count"))],
        [InlineKeyboardButton(text="💬 رسالة التنظيف", callback_data=cb("msg"))],
        [InlineKeyboardButton(text="✖️ إغلاق", callback_data=cb("close"))],
    ])


def types_keyboard(settings: dict, owner_id: int, mode: str):
    chat_id = settings["chat_id"]
    selected = settings[f"{mode}_types"]
    rows = []
    pairs = list(CLEAN_TYPES)
    for index in range(0, len(pairs), 2):
        rows.append([
            InlineKeyboardButton(
                text=f"{label}: {'نعم' if key in selected else 'لا'}",
                callback_data=f"acl:{owner_id}:{chat_id}:ty:{mode}:{key}",
            )
            for key, label in pairs[index:index + 2]
        ])
    rows.append([InlineKeyboardButton(text="↩️ رجوع", callback_data=f"acl:{owner_id}:{chat_id}:home")])
    return _kb(rows)


DELAY_PRESETS = (30, 60, 300, 900, 3600, 6 * 3600, 24 * 3600)
COUNT_PRESETS = (10, 25, 50, 100, 200, 500)


def presets_keyboard(settings: dict, owner_id: int, kind: str):
    chat_id = settings["chat_id"]
    values = DELAY_PRESETS if kind == "delay" else COUNT_PRESETS
    current = settings["delay_seconds"] if kind == "delay" else settings["smart_count"]
    buttons = [
        InlineKeyboardButton(
            text=("✅ " if value == current else "") + (_human_delay(value) if kind == "delay" else str(value)),
            callback_data=f"acl:{owner_id}:{chat_id}:set:{kind}:{value}",
        )
        for value in values
    ]
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    rows.append([InlineKeyboardButton(text="↩️ رجوع", callback_data=f"acl:{owner_id}:{chat_id}:home")])
    return _kb(rows)


async def _can(bot, chat_id: int, user_id: int, needed: int) -> bool:
    try:
        return await power(bot, chat_id, user_id) >= needed
    except TelegramAPIError:
        return False


async def _hide_command(message: Message, settings: dict):
    if settings["hide_command"]:
        try:
            await message.delete()
        except TelegramAPIError:
            pass


async def _answer(message: Message, settings: dict, text: str):
    """Reply; when «إخفاء الأمر» is on, the command and the reply both vanish."""
    if settings["hide_command"]:
        await _hide_command(message, settings)
        await _notice(message.bot, message.chat.id, text)
    else:
        await message.reply(text)


_GROUP = F.chat.type.in_({"group", "supergroup"})


def _plain(text: str | None) -> str:
    return (text or "").strip().lstrip(".").strip()


@router.message(_GROUP, F.text.func(lambda t: _plain(t) in SETTINGS_TEXTS))
async def open_panel(message: Message):
    if not message.from_user or not await _can(message.bot, message.chat.id, message.from_user.id, PANEL_POWER):
        await message.reply("لوحة التنظيف لصاحب القروب أو الأساسي فقط.")
        return
    settings = await get_settings(message.chat.id)
    await message.answer(panel_text(settings), reply_markup=panel_keyboard(settings, message.from_user.id))


@router.message(_GROUP, F.text.regexp(TOGGLE_RE))
async def toggle_command(message: Message):
    if not message.from_user or not await _can(message.bot, message.chat.id, message.from_user.id, TOGGLE_POWER):
        await message.reply("تفعيل وتعطيل التنظيف لأصحاب الرتب (ادمن فما فوق).")
        return
    verb, name = TOGGLE_RE.match(message.text.strip()).groups()
    column = TOGGLES[name]
    settings = await update_settings(message.chat.id, **{column: verb == "تفعيل"})
    extra = ""
    if verb == "تفعيل" and column in {"auto_enabled", "smart_enabled"}:
        mode = "auto" if column == "auto_enabled" else "smart"
        if not settings[f"{mode}_types"]:
            extra = "\nما فيه أنواع مختارة للحين؛ اخترها من «التنظيف» ← «📂 الأنواع»."
    await _answer(message, settings, f"✅ تم {verb} {name}.{extra}")


@router.message(_GROUP, F.text.regexp(DELAY_RE))
async def delay_command(message: Message):
    if not message.from_user or not await _can(message.bot, message.chat.id, message.from_user.id, COMMAND_POWER):
        await message.reply("أوامر التنظيف للمالك فما فوق.")
        return
    number, unit = DELAY_RE.match(message.text.strip().translate(_ARABIC_DIGITS)).groups()
    seconds = int(number)
    if not unit or unit.startswith("د"):
        seconds *= 60  # «ضع وقت التنظيف 5» = 5 دقائق
    elif unit.startswith("س"):
        seconds *= 3600
    if not MIN_DELAY <= seconds <= MAX_DELAY:
        await message.reply("الوقت لازم يكون بين 10 ثواني و24 ساعة. مثال: ضع وقت التنظيف 5 دقائق")
        return
    settings = await update_settings(message.chat.id, delay_seconds=seconds)
    await _answer(message, settings, f"⏱ وقت التنظيف صار {_human_delay(seconds)}.")


@router.message(_GROUP, F.text.regexp(COUNT_RE))
async def count_command(message: Message):
    if not message.from_user or not await _can(message.bot, message.chat.id, message.from_user.id, COMMAND_POWER):
        await message.reply("أوامر التنظيف للمالك فما فوق.")
        return
    count = int(COUNT_RE.match(message.text.strip().translate(_ARABIC_DIGITS)).group(1))
    if not MIN_COUNT <= count <= MAX_COUNT:
        await message.reply(f"العدد لازم يكون بين {MIN_COUNT} و{MAX_COUNT}.")
        return
    settings = await update_settings(message.chat.id, smart_count=count)
    await _answer(message, settings, f"🔢 عدد التنظيف الذكي صار {count} رسالة.")


@router.message(_GROUP, F.text.func(lambda t: bool(MESSAGE_RE.match((t or "").strip())) or _plain(t) in MESSAGE_CLEAR))
async def message_command(message: Message):
    if not message.from_user or not await _can(message.bot, message.chat.id, message.from_user.id, COMMAND_POWER):
        await message.reply("أوامر التنظيف للمالك فما فوق.")
        return
    if _plain(message.text) in MESSAGE_CLEAR:
        settings = await update_settings(message.chat.id, clean_message=None)
        await _answer(message, settings, "تم حذف رسالة التنظيف.")
        return
    text = MESSAGE_RE.match(message.text.strip()).group(1).strip()
    settings = await update_settings(message.chat.id, clean_message=text)
    await _answer(message, settings, "💬 تم حفظ رسالة التنظيف. تقدر تكتب {العدد} وبيتبدل بعدد الرسائل المحذوفة.")


def _wipe_type(text: str | None) -> str | None:
    match = WIPE_RE.match((text or "").strip())
    return TYPE_WORDS.get(match.group(1)) if match else None


@router.message(_GROUP, F.text.func(lambda t: _wipe_type(t) is not None))
async def wipe_type_command(message: Message):
    if not message.from_user or not await _can(message.bot, message.chat.id, message.from_user.id, COMMAND_POWER):
        await message.reply("أوامر التنظيف للمالك فما فوق.")
        return
    kind = _wipe_type(message.text)
    cutoff = time.time() - TRACK_MAX_AGE
    bucket = _TRACK.get(message.chat.id) or deque()
    spared_cache: dict[int, bool] = {}
    targets = []
    for message_id, types, user_id, seen_at in list(bucket):
        if kind not in types or seen_at < cutoff:
            continue
        if user_id not in spared_cache:
            spared_cache[user_id] = await _spared(message.bot, message.chat.id, SimpleUser(user_id))
        if not spared_cache[user_id]:
            targets.append(message_id)
    deleted = await _delete_many(message.bot, message.chat.id, targets) if targets else 0
    if targets:
        drop = set(targets)
        _TRACK[message.chat.id] = deque((item for item in bucket if item[0] not in drop), maxlen=TRACK_PER_CHAT)
    settings = await get_settings(message.chat.id)
    label = TYPE_LABELS[kind]
    text = f"🧹 تم مسح {deleted} من {label}." if deleted else f"ما لقيت {label} حديثة أقدر أمسحها."
    await _answer(message, settings, text)


class SimpleUser:
    __slots__ = ("id", "is_bot")

    def __init__(self, user_id: int):
        self.id = user_id
        self.is_bot = False


@router.callback_query(F.data.startswith("acl:"))
async def panel_callbacks(query: CallbackQuery):
    parts = (query.data or "").split(":")
    try:
        owner_id, chat_id = int(parts[1]), int(parts[2])
        action = parts[3]
    except (IndexError, ValueError):
        await query.answer("زر غير صالح.", show_alert=True)
        return
    if query.from_user.id != owner_id:
        await query.answer("هذه اللوحة تخص من فتحها.", show_alert=True)
        return
    if not await _can(query.bot, chat_id, query.from_user.id, PANEL_POWER):
        await query.answer("لوحة التنظيف لصاحب القروب أو الأساسي فقط.", show_alert=True)
        return
    settings = await get_settings(chat_id)
    markup = None
    text = panel_text(settings)
    if action == "close":
        await query.answer()
        try:
            await query.message.delete()
        except (TelegramAPIError, AttributeError):
            pass
        return
    if action == "home":
        markup = panel_keyboard(settings, owner_id)
    elif action == "t" and len(parts) > 4 and parts[4] in {"auto_enabled", "smart_enabled", "channels", "hide_command"}:
        settings = await update_settings(chat_id, **{parts[4]: not settings[parts[4]]})
        text, markup = panel_text(settings), panel_keyboard(settings, owner_id)
    elif action == "types" and len(parts) > 4 and parts[4] in {"auto", "smart"}:
        mode = parts[4]
        text = f"📂 <b>أنواع التنظيف {'التلقائي' if mode == 'auto' else 'الذكي'}</b>\nاضغط النوع لتبديله بين «لا» و«نعم»."
        markup = types_keyboard(settings, owner_id, mode)
    elif action == "ty" and len(parts) > 5 and parts[4] in {"auto", "smart"} and parts[5] in TYPE_LABELS:
        mode, key = parts[4], parts[5]
        selected = set(settings[f"{mode}_types"])
        selected.symmetric_difference_update({key})
        settings = await update_settings(chat_id, **{f"{mode}_types": selected})
        text = f"📂 <b>أنواع التنظيف {'التلقائي' if mode == 'auto' else 'الذكي'}</b>\nاضغط النوع لتبديله بين «لا» و«نعم»."
        markup = types_keyboard(settings, owner_id, mode)
    elif action in {"delay", "count"}:
        text = (
            "⏱ اختر وقت التنظيف (أو اكتب: ضع وقت التنظيف 10 دقائق)" if action == "delay"
            else "🔢 اختر عدد التنظيف الذكي (أو اكتب: ضع عدد التنظيف 30)"
        )
        markup = presets_keyboard(settings, owner_id, action)
    elif action == "set" and len(parts) > 5 and parts[4] in {"delay", "count"}:
        try:
            value = int(parts[5])
        except ValueError:
            value = 0
        if parts[4] == "delay" and value in DELAY_PRESETS:
            settings = await update_settings(chat_id, delay_seconds=value)
        elif parts[4] == "count" and value in COUNT_PRESETS:
            settings = await update_settings(chat_id, smart_count=value)
        text, markup = panel_text(settings), panel_keyboard(settings, owner_id)
    elif action == "msg":
        text = (
            "💬 <b>رسالة التنظيف</b>\nتنرسل بعد كل تنظيف ذكي وتنحذف بعد ثوانٍ.\n"
            "لوضعها اكتب: <code>ضع رسالة التنظيف تم تنظيف {العدد} رسالة 🧹</code>\n"
            "ولحذفها: <code>حذف رسالة التنظيف</code>\n\n"
            f"الحالية: {html.escape(settings['clean_message']) if settings['clean_message'] else 'لا'}"
        )
        markup = _kb([[InlineKeyboardButton(text="↩️ رجوع", callback_data=f"acl:{owner_id}:{chat_id}:home")]])
    else:
        await query.answer("إجراء غير معروف.", show_alert=True)
        return
    await query.answer()
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except (TelegramAPIError, AttributeError):
        pass
