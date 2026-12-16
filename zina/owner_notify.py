"""تنبيهات خاص المالك (OWNER_IDS) عن عضوية زينا نفسها.

- انضافت لقروب/قناة.
- انطردت/انحظرت/انشالت من قروب أو قناة.
- أحد حظرها في الخاص.
- انرفعت مشرفة (عشان يوصل رابط القروب/القناة الخاصة).
- مشترك جديد ضغط Start في خاصها (أول مرة).
"""

import asyncio
import html
import logging

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import CommandStart
from aiogram.types import ChatMemberUpdated, Message

from zina.config import OWNER_IDS
from zina.db import execute, one

logger = logging.getLogger(__name__)
router = Router(name="owner_notify")
_tasks: set[asyncio.Task] = set()

_PRESENT = {"member", "administrator", "creator"}
_CHAT_KIND = {"group": "مجموعة", "supergroup": "مجموعة", "channel": "قناة"}


def _status(member) -> str:
    status = getattr(member, "status", "")
    return str(getattr(status, "value", status) or "")


def _present(member) -> bool:
    status = _status(member)
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    return status in _PRESENT


def _person(user) -> str:
    if not user:
        return "غير معروف"
    name = html.escape(getattr(user, "full_name", None) or str(user.id))
    text = f'<a href="tg://user?id={user.id}">{name}</a>'
    if getattr(user, "username", None):
        text += f" (@{html.escape(user.username)})"
    return text + f" — <code>{user.id}</code>"


def _chat_lines(chat) -> str:
    kind = _CHAT_KIND.get(str(getattr(chat.type, "value", chat.type)), "محادثة")
    lines = [
        f"النوع: {kind}",
        f"الاسم: <b>{html.escape(chat.title or 'بدون اسم')}</b>",
        f"الآيدي: <code>{chat.id}</code>",
    ]
    return "\n".join(lines)


async def chat_link(bot, chat) -> str:
    """رابط القروب/القناة: العام إن وجد، وإلا رابط الدعوة (لازم زينا مشرفة بصلاحية الدعوة)."""
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}"
    try:
        full = await bot.get_chat(chat.id)
        if getattr(full, "invite_link", None):
            return full.invite_link
    except TelegramAPIError:
        pass
    try:
        link = await bot.create_chat_invite_link(chat.id, name="زينا")
        return link.invite_link
    except TelegramAPIError:
        return ""


def build_notice(event: ChatMemberUpdated) -> str | None:
    """يرجع نص التنبيه أو None لو التغيير ما يهم (مثل رفع/تنزيل صلاحيات)."""
    chat = event.chat
    old, new = event.old_chat_member, event.new_chat_member
    new_status = _status(new)
    if str(getattr(chat.type, "value", chat.type)) == "private":
        if new_status == "kicked" and _status(old) != "kicked":
            return f"🚫 <b>أحد حظر زينا في الخاص</b>\nالشخص: {_person(event.from_user or chat)}"
        return None
    was, now = _present(old), _present(new)
    if not was and now:
        role = "مشرف" if new_status in ("administrator", "creator") else "عضو"
        return (
            "➕ <b>تمت إضافة زينا</b>\n"
            f"{_chat_lines(chat)}\n"
            f"الرتبة: {role}\n"
            f"بواسطة: {_person(event.from_user)}"
        )
    if was and now and new_status == "administrator" and _status(old) != "administrator":
        return (
            "⬆️ <b>رفعوا زينا مشرفة</b>\n"
            f"{_chat_lines(chat)}\n"
            f"بواسطة: {_person(event.from_user)}"
        )
    if was and not now:
        title = "⛔ <b>تم حظر زينا</b>" if new_status == "kicked" else "➖ <b>تمت إزالة زينا</b>"
        return f"{title}\n{_chat_lines(chat)}\nبواسطة: {_person(event.from_user)}"
    return None


async def notify_owner_membership(event: ChatMemberUpdated, bot) -> bool:
    text = build_notice(event)
    if not text:
        return False
    chat = event.chat
    try:                                    # قروب ممنوع: يوصله تنبيه «غادرت الممنوعة» بداله (مو إضافة/إزالة)
        from zina.developer_blocks import blocked_chats

        if chat.id in await blocked_chats():
            return False
    except Exception:  # noqa: BLE001
        pass
    if str(getattr(chat.type, "value", chat.type)) != "private":
        present = _present(event.new_chat_member)
        link = await chat_link(bot, chat) if present else (
            f"https://t.me/{chat.username}" if getattr(chat, "username", None) else ""
        )
        if link:
            text += f"\nالرابط: {html.escape(link)}"
        elif present:
            text += "\nالرابط: خاص — ارفع زينا مشرفة بصلاحية «إضافة أعضاء» ويوصلك"
        if present and (count := await _member_count(event, bot)):
            text += f"\nعدد الأعضاء: {count}"
    return await _dm_owners(bot, text, skip=chat.id)


async def _dm_owners(bot, text: str, skip: int | None = None) -> bool:
    """خاص مالك البوت (مثل قبل) + قناة إشعارات المطور لو محددة («ضع قناة المطور»)."""
    sent = False
    try:
        from zina.developer_alerts import _send_dev_channel

        sent = await _send_dev_channel(bot, text)
    except Exception as exc:  # noqa: BLE001 — القناة إضافة؛ ما توقف الخاص
        logger.info("قناة إشعارات المطور ما وصلت: %s", exc)
    for owner_id in OWNER_IDS:
        if owner_id == skip:  # المالك نفسه هو صاحب الحدث → ما نراسله عن نفسه
            continue
        try:
            await bot.send_message(owner_id, text, disable_web_page_preview=True)
            sent = True
        except TelegramAPIError:
            logger.info("Could not DM owner %s", owner_id)
    return sent


async def _member_count(event: ChatMemberUpdated, bot) -> int | None:
    try:
        return int(await bot.get_chat_member_count(event.chat.id))
    except (TelegramAPIError, TypeError, ValueError):
        return None


async def register_subscriber(bot, user) -> bool:
    """يسجل المشترك؛ لو أول مرة يبلغ المالك. يرجع True لو جديد."""
    if not user or getattr(user, "is_bot", False):
        return False
    if await one("SELECT 1 FROM bot_subscribers WHERE user_id=?", (user.id,)):
        return False
    await execute(
        "INSERT OR IGNORE INTO bot_subscribers(user_id,username,display_name) VALUES(?,?,?)",
        (user.id, getattr(user, "username", None), getattr(user, "full_name", None)),
    )
    if user.id in OWNER_IDS:
        return True
    total = await one("SELECT COUNT(*) FROM bot_subscribers")
    text = f"👤 <b>مشترك جديد بالبوت</b>\nالشخص: {_person(user)}"
    if total:
        text += f"\nعدد المشتركين: {total[0]}"
    await _dm_owners(bot, text)
    return True


@router.message(CommandStart(), F.chat.type == "private")
async def track_start(message: Message):
    async def _run():
        try:
            await register_subscriber(message.bot, message.from_user)
        except Exception:  # noqa: BLE001 — التنبيه ما يأخر ولا يكسر /start
            logger.exception("subscriber notice failed")

    task = asyncio.create_task(_run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    raise SkipHandler
