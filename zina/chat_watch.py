"""R56: «مراقبة قروب» — لمطور البوت الأساسي بس (OWNER_IDS).

قروب تشك فيه (مثلاً صاحب بوت ثاني ضاف زينا بقروب «موضوعات» عشان ينسخ ميزاتها): زينا ترسل لخاصك
كل أمر ينكتب لها هناك، وكل رد على رسائلها، وكل زر ينضغط — مع اسم الشخص (رابط) والموضوع (التوبك).
وسوالف الأعضاء: بس لو تدل إنهم يحكون عن زينا/ميزاتها/نسخها (about_zeena) — غيرها ما يوصلك.

الأوامر (بالخاص أو أي مكان):
  مراقبة قروب + آيدي/يوزر/رابط        ← تبدأ المراقبة
  الغاء مراقبة قروب + آيدي/يوزر/رابط  ← توقف
  القروبات المراقبة                    ← القائمة
  قروبات الموضوعات                     ← القروبات اللي فيها زينا ومفعّل فيها «الموضوعات» (مع الآيدي)
"""
import asyncio
import html
import logging
import re
import time

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from zina import config
from zina.db import all_rows, execute

router = Router(name="chat_watch")
log = logging.getLogger(__name__)

WATCH_RE = r"^\.?مراقبة (?:قروب|القروب|مجموعة)(?:\s+(\S+))?$"
UNWATCH_RE = r"^\.?(?:الغاء|إلغاء|وقف) مراقبة (?:قروب|القروب|مجموعة)(?:\s+(\S+))?$"
LIST_RE = r"^\.?(?:القروبات المراقبة|المراقبة)$"
FORUMS_RE = r"^\.?(?:قروبات الموضوعات|القروبات اللي فيها موضوعات)$"

PER_MINUTE = 25                     # أقصى عدد تنبيهات بالدقيقة لكل قروب (عشان ما ينغرق خاصك)
FORUM_SCAN_LIMIT = 400

_WATCHED: dict[int, str] | None = None
_SENT: dict[int, list[float]] = {}
_DROPPED: dict[int, int] = {}


def _owners() -> set[int]:
    return set(config.OWNER_IDS)


class OwnerOnly(BaseFilter):
    async def __call__(self, event) -> bool:
        user = getattr(event, "from_user", None)
        return bool(user) and user.id in _owners()


async def watched() -> dict[int, str]:
    global _WATCHED
    if _WATCHED is None:
        try:
            _WATCHED = {int(r[0]): r[1] or "" for r in await all_rows("SELECT chat_id, title FROM zeena_watched_chats")}
        except Exception:  # noqa: BLE001 — مشكلة بالقاعدة ما توقف البوت
            log.exception("ما قدرت أقرا القروبات المراقبة")
            return {}
    return _WATCHED


def reset_cache() -> None:
    global _WATCHED
    _WATCHED = None
    _SENT.clear()
    _DROPPED.clear()


# ═══════════════════════════ التعرّف على القروب ═══════════════════════════
_ID = re.compile(r"^-?\d{6,20}$")
_LINK = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{5,})/?$")


def _ref(raw: str):
    raw = (raw or "").strip()
    if _ID.match(raw):
        if raw.startswith("-"):
            return int(raw)
        return -int(raw) if raw.startswith("100") and len(raw) >= 13 else int("-100" + raw)
    if raw.startswith("@") and re.fullmatch(r"@[A-Za-z0-9_]{5,}", raw):
        return raw
    match = _LINK.fullmatch(raw)
    return "@" + match.group(1) if match else None


HOW = ("اكتب آيدي القروب (-100…) أو يوزره أو رابطه العام بعد الأمر.\n"
       "ما تعرف الآيدي؟ اكتب <code>قروبات الموضوعات</code> وتطلع لك القروبات اللي فيها «الموضوعات» مع آيديها، "
       "أو شوف تنبيه «تمت إضافة زينا» بخاصك (فيه الآيدي).")


async def _chat_info(bot, chat) -> str:
    lines = [f"الاسم: <b>{html.escape(getattr(chat, 'title', None) or 'بدون اسم')}</b>",
             f"الآيدي: <code>{chat.id}</code>"]
    if getattr(chat, "username", None):
        lines.append(f"اليوزر: @{html.escape(chat.username)}")
    lines.append("الموضوعات: " + ("✅ مفعّلة" if getattr(chat, "is_forum", False) else "❌ مو مفعّلة"))
    lines.append("الرابط: " + (html.escape(await group_link(bot, chat)) or NO_LINK))
    try:
        lines.append(f"الأعضاء: {await bot.get_chat_member_count(chat.id)}")
    except TelegramAPIError:
        pass
    try:
        admins = await bot.get_chat_administrators(chat.id)
        creator = next((m.user for m in admins if str(getattr(m.status, "value", m.status)) == "creator"), None)
        bots = [m.user for m in admins if m.user.is_bot and m.user.id != bot.id]
        if creator:
            lines.append(f"المالك: {_person(creator)}")
        if bots:
            lines.append("بوتات مشرفة ثانية: " + "، ".join(
                f"@{html.escape(b.username)}" if b.username else html.escape(b.full_name) for b in bots[:10]))
    except TelegramAPIError:
        pass
    return "\n".join(lines)


NO_LINK = ("ما قدرت أجيبه 🔒 — تلجرام ما يعطي رابط القروب الخاص إلا لو زينا مشرفة بصلاحية «إضافة أعضاء». "
           "أول ما يرفعونها مشرفة يوصلك الرابط بخاصك على طول.")


async def group_link(bot, chat) -> str:
    """الرابط العام، أو رابط الدعوة لو موجود، أو نسوي رابط (يحتاج زينا مشرفة بصلاحية الدعوة)."""
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}"
    if isinstance(getattr(chat, "invite_link", None), str):
        return chat.invite_link
    try:
        from zina.owner_notify import chat_link

        return await chat_link(bot, chat) or ""
    except Exception:  # noqa: BLE001
        return ""


def _person(user) -> str:
    if not user:
        return "غير معروف"
    name = html.escape(getattr(user, "full_name", None) or str(user.id))
    text = f'<a href="tg://user?id={user.id}">{name}</a>'
    if getattr(user, "username", None):
        text += f" (@{html.escape(user.username)})"
    return text + f" — <code>{user.id}</code>"


# ═══════════════════════════ الأوامر ═══════════════════════════
@router.message(OwnerOnly(), F.text.regexp(WATCH_RE))
async def watch_command(message: Message):
    raw = re.match(WATCH_RE, message.text.strip()).group(1)
    chat = message.chat if (not raw and message.chat.type in ("group", "supergroup")) else None
    target = chat.id if chat else _ref(raw or "")
    if target is None:
        await message.reply("👁 " + HOW)
        return
    title, info = "", f"الآيدي: <code>{target}</code>"
    try:
        full = await message.bot.get_chat(target)
        if not isinstance(getattr(full, "id", None), int):
            raise TelegramAPIError(method=None, message="no chat")
        target, title = full.id, full.title or ""
        info = await _chat_info(message.bot, full)
    except TelegramAPIError:
        if not isinstance(target, int):
            await message.reply("ما لقيت القروب 🙁 تأكد من اليوزر، أو اكتب الآيدي.\n" + HOW)
            return
        info += "\n(زينا مو داخله الحين — أول ما تنضاف له تبدأ المراقبة)"
    await execute("INSERT INTO zeena_watched_chats(chat_id,title,by_user) VALUES(?,?,?) "
                  "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title", (target, title, message.from_user.id))
    (await watched())[target] = title
    await message.reply("✅ تم تفعيل مراقبة القروب 👁\n" + info +
                        "\n\nبيوصلك بالخاص: كل أمر ينكتب لزينا، كل رد على رسائلها، كل زر ينضغط، وأي كلام بين الأعضاء يحكون فيه "
                        "عن زينا أو ميزاتها أو نسخها — مع اسم الشخص والموضوع.\n"
                        "توقفها بـ: <code>الغاء مراقبة قروب " + str(target) + "</code>")


@router.message(OwnerOnly(), F.text.regexp(UNWATCH_RE))
async def unwatch_command(message: Message):
    raw = re.match(UNWATCH_RE, message.text.strip()).group(1)
    target = message.chat.id if (not raw and message.chat.type in ("group", "supergroup")) else _ref(raw or "")
    if isinstance(target, str):
        try:
            target = getattr(await message.bot.get_chat(target), "id", None)
        except TelegramAPIError:
            target = None
    if target is None:
        await message.reply("👁 " + HOW)
        return
    items = await watched()
    if target not in items:
        await message.reply("هذا القروب مو مراقب أصلاً.")
        return
    await execute("DELETE FROM zeena_watched_chats WHERE chat_id=?", (target,))
    title = items.pop(target, "")
    await message.reply(f"⛔ تم تعطيل مراقبة «{html.escape(title or str(target))}».")


@router.message(OwnerOnly(), F.text.regexp(LIST_RE))
async def list_command(message: Message):
    items = await watched()
    if not items:
        await message.reply("ما فيه قروبات مراقبة.\nتبدأ بـ: <code>مراقبة قروب</code> + الآيدي أو اليوزر.")
        return
    lines = [f"• {html.escape(title or 'بدون اسم')} — <code>{chat_id}</code>" for chat_id, title in items.items()]
    await message.reply("👁 <b>القروبات المراقبة</b>\n" + "\n".join(lines))


@router.message(OwnerOnly(), F.text.regexp(FORUMS_RE))
async def forums_command(message: Message):
    wait = await message.reply("🔎 أدور على القروبات اللي فيها «الموضوعات» ...")
    rows = await all_rows("SELECT chat_id FROM groups_cfg ORDER BY rowid DESC LIMIT ?", (FORUM_SCAN_LIMIT,))
    found = []

    async def check(chat_id: int):
        try:
            chat = await message.bot.get_chat(chat_id)
        except TelegramAPIError:
            return
        if getattr(chat, "is_forum", False):
            found.append(chat)

    ids = [int(r[0]) for r in rows if int(r[0]) < 0]
    for start in range(0, len(ids), 15):
        await asyncio.gather(*(check(chat_id) for chat_id in ids[start:start + 15]))
    if not found:
        text = "ما لقيت قروب فيه «الموضوعات» من القروبات اللي فيها زينا."
    else:
        items = await watched()
        lines = [f"{'👁' if chat.id in items else '•'} {html.escape(chat.title or 'بدون اسم')} — <code>{chat.id}</code>"
                 for chat in found[:50]]
        text = ("🗂 <b>قروبات فيها «الموضوعات»</b> (👁 = مراقب)\n" + "\n".join(lines) +
                "\n\nتراقب واحد: انسخ الآيدي واكتب <code>مراقبة قروب</code> + الآيدي")
    try:
        await wait.edit_text(text)
    except TelegramAPIError:
        await message.reply(text)


# ═══════════════════════════ المراقبة نفسها ═══════════════════════════
def _topic(message: Message) -> str:
    thread = getattr(message, "message_thread_id", None)
    if not thread or not getattr(message, "is_topic_message", False):
        return "العام" if getattr(message.chat, "is_forum", False) else ""
    created = getattr(getattr(message, "reply_to_message", None), "forum_topic_created", None)
    name = getattr(created, "name", None)
    return f"{html.escape(name)} (#{thread})" if name else f"#{thread}"


def _wanted(message: Message, bot_id: int) -> bool:
    """أمر للبوت، أو رد على رسالة البوت، أو منشن له — مش أي كلام بين الأعضاء."""
    text = (message.text or message.caption or "").strip()
    reply = getattr(message, "reply_to_message", None)
    if reply is not None and getattr(getattr(reply, "from_user", None), "id", None) == bot_id \
            and not getattr(reply, "forum_topic_created", None):
        return True
    if not text:
        return False
    if text.startswith("/") or "@z3_3nbot" in text.lower():
        return True
    from zina.developer_blocks import _looks_like_command

    return _looks_like_command(text)


# ═══════════════════════════ كلام الأعضاء عن زينا ═══════════════════════════
def _norm(text: str) -> str:
    text = re.sub("[\u064B-\u0652\u0640]", "", (text or "").lower())          # تشكيل وتطويل
    return text.translate(str.maketrans("أإآىةؤئ", "اااهءءء"))


_ZEENA = re.compile(r"(?<![\w])(?:زينا|زيـنا|ziena|zeena|zina|z3_3n\w*|زينابوت)(?![\w])")
_BOT = re.compile(r"(?<![\w])(?:ال)?(?:بوت|بوتات|بوتك|بوتي|بوتها|بوته|بوتكم|bot)(?![\w])")
_FEATURE = re.compile(r"(?:ميز|خاصي|خواص|امر|اوامر|كود|سورس|source|ملفات|ملف|برمج|نسخ|انسخ|اسرق|سرق|ناخذ|اخذ|"
                      r"نفس|مثل|يشبه|زي |تقليد|نقلد|اقلد|فكره|فكرت|طريقه|تصميم|ازرار|زر |لوحه|مطور|صاحب|github|جيت|"
                      r"احسن|افضل|اقوى)")
_STEAL = re.compile(r"(?:سورس|source|كود البوت|ملفات البوت|اسرق|نسرق|سرقت|سرقه|انسخ ميز|ننسخ|نسخت|"
                    r"نفس ميزات|نفس الميزات|نفس الخاصي|نقلد|تقليد البوت|github|جيت هب)")


def about_zeena(text: str) -> str | None:
    """كلام بين الأعضاء يدل إنهم يحكون عن زينا أو ميزاتها أو نسخها — يرجع السبب، أو None."""
    clean = _norm(text)
    if not clean.strip():
        return None
    if _ZEENA.search(clean):
        return "ذكروا زينا"
    if _STEAL.search(clean):
        return "كلام عن نسخ/سرقة"
    if _BOT.search(clean) and _FEATURE.search(clean):
        return "يحكون عن بوت وميزاته"
    return None


def _allowed_now(chat_id: int) -> bool:
    now = time.monotonic()
    sent = [t for t in _SENT.get(chat_id, []) if now - t < 60]
    _SENT[chat_id] = sent
    if len(sent) >= PER_MINUTE:
        _DROPPED[chat_id] = _DROPPED.get(chat_id, 0) + 1
        return False
    sent.append(now)
    return True


def _button_label(query: CallbackQuery) -> str:
    markup = getattr(getattr(query, "message", None), "reply_markup", None)
    for row in getattr(markup, "inline_keyboard", None) or []:
        for button in row:
            if getattr(button, "callback_data", None) == query.data:
                return button.text
    return query.data or "?"


async def _notify(bot, text: str) -> None:
    for owner_id in _owners():
        try:
            await bot.send_message(owner_id, text, disable_web_page_preview=True)
        except TelegramAPIError:
            log.info("مراقبة: ما قدرت أرسل لخاص المطور %s", owner_id)


async def report(bot, event) -> None:
    chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
    if chat is None or chat.type not in ("group", "supergroup"):
        return
    items = await watched()
    if chat.id not in items:
        return
    user = getattr(event, "from_user", None)
    if user is None or user.id in _owners():
        return
    if isinstance(event, CallbackQuery):
        what = f"🔘 ضغط زر: <b>{html.escape(_button_label(event)[:100])}</b>"
        topic = _topic(event.message) if isinstance(getattr(event, "message", None), Message) else ""
    else:
        me = await bot.me()
        if user.id == me.id:
            return
        body = (event.text or event.caption or "").strip()
        if _wanted(event, me.id):
            what = (f"💬 <code>{html.escape(body[:400])}</code>" if body
                    else f"📎 رد على زينا ({html.escape(str(getattr(event, 'content_type', 'ملف')))})")
        elif reason := about_zeena(body):                     # سوالف الأعضاء: بس لو تدل إنهم يحكون عن زينا
            what = f"🚨 <b>كلام عن زينا</b> ({reason}):\n<code>{html.escape(body[:600])}</code>"
            quoted = getattr(event, "reply_to_message", None)
            quoted_text = (getattr(quoted, "text", None) or getattr(quoted, "caption", None) or "").strip()
            if quoted_text and not getattr(quoted, "forum_topic_created", None):
                what += (f"\n↩️ رد على {_person(getattr(quoted, 'from_user', None))}:\n"
                         f"<code>{html.escape(quoted_text[:300])}</code>")
        else:
            return
        topic = _topic(event)
    if not _allowed_now(chat.id):
        return
    title = html.escape(chat.title or items.get(chat.id) or "القروب")
    lines = [f"👁 <b>مراقبة: {title}</b>", f"الشخص: {_person(user)}"]
    if topic:
        lines.append(f"الموضوع: {topic}")
    lines.append(what)
    dropped = _DROPPED.pop(chat.id, 0)
    if dropped:
        lines.append(f"(+{dropped} طلب ثاني بالدقيقة اللي فاتت ما أرسلته عشان ما أغرق خاصك)")
    await _notify(bot, "\n".join(lines))


class WatchMiddleware(BaseMiddleware):
    """أول شي: لو القروب مراقب نرسل للمطور، وبعدها نكمل عادي (ما يوقف أي شي)."""

    async def __call__(self, handler, event, data):
        bot = data.get("bot") or getattr(event, "bot", None)
        if bot is not None:
            try:
                await report(bot, event)
            except Exception:  # noqa: BLE001 — المراقبة ما تكسر البوت
                log.exception("chat watch failed")
        return await handler(event, data)
