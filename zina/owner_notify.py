"""تنبيهات خاص المالك (OWNER_IDS) عن عضوية زينا نفسها.

- انضافت لقروب/قناة.
- انطردت/انحظرت/انشالت من قروب أو قناة.
- أحد حظرها في الخاص.
"""

import html
import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatMemberUpdated

from zina.config import OWNER_IDS

logger = logging.getLogger(__name__)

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
    if getattr(chat, "username", None):
        lines.append(f"الرابط: @{html.escape(chat.username)}")
    return "\n".join(lines)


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
    if was and not now:
        title = "⛔ <b>تم حظر زينا</b>" if new_status == "kicked" else "➖ <b>تمت إزالة زينا</b>"
        return f"{title}\n{_chat_lines(chat)}\nبواسطة: {_person(event.from_user)}"
    return None


async def notify_owner_membership(event: ChatMemberUpdated, bot) -> bool:
    text = build_notice(event)
    if not text:
        return False
    if now_count := await _member_count(event, bot):
        text += f"\nعدد الأعضاء: {now_count}"
    sent = False
    for owner_id in OWNER_IDS:
        if owner_id == event.chat.id:  # المالك نفسه حظر البوت → ما نقدر نراسله أصلاً
            continue
        try:
            await bot.send_message(owner_id, text, disable_web_page_preview=True)
            sent = True
        except TelegramAPIError:
            logger.info("Could not DM owner %s about bot membership change", owner_id)
    return sent


async def _member_count(event: ChatMemberUpdated, bot) -> int | None:
    if not _present(event.new_chat_member):
        return None
    try:
        return int(await bot.get_chat_member_count(event.chat.id))
    except (TelegramAPIError, TypeError, ValueError):
        return None
