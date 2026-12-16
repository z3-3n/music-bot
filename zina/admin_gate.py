"""R55: زينا ما تشتغل بالقروب إلا إذا كانت مشرفة.

قبل أي شي (حتى نايا والحماية والأغاني): لو زينا مو مشرفة بالقروب ← تتجاهل الرسالة/الزر.
لو أحد كتب أمر أو كلّمها ← تنبّه مرة كل 10 دقايق: «ارفعوني مشرفة». ولما تنضاف كعضو تنبّه على طول،
ولما يرفعونها مشرفة تقول إنها اشتغلت. الخاص والقنوات ما يتأثرون.
ZEENA_REQUIRE_ADMIN=0 بالـ .env يرجّع الوضع القديم (تشتغل حتى لو مو مشرفة).
"""
import logging
import os
import time

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message

log = logging.getLogger(__name__)

CACHE_SECONDS = 300.0            # نحفظ حالة الإشراف 5 دقايق (وتتحدث على طول لما يرفعونها/ينزلونها)
WARN_EVERY = 600.0               # التنبيه بالقروب مرة كل 10 دقايق بالكثير
ADMIN_STATUSES = {"administrator", "creator"}
GROUP_TYPES = {"group", "supergroup"}

NEED_ADMIN = "⚠️ ما أشتغل بالقروب إلا إذا كنت مشرفة.\nارفعوني مشرفة وبعدها كل الأوامر تشتغل 🌹"
NOW_ADMIN = "✅ تم رفعي مشرفة، الحين أشتغل بالقروب 🌹"

_STATUS: dict[int, tuple[bool, float]] = {}
_WARNED: dict[int, float] = {}


def enabled() -> bool:
    return str(os.getenv("ZEENA_REQUIRE_ADMIN", "1")).strip().lower() not in {"0", "false", "no", "off"}


def _status_text(member) -> str:
    status = getattr(member, "status", None)
    return str(getattr(status, "value", status) or "")


def remember(chat_id: int, member) -> None:
    status = _status_text(member)
    if status:
        _STATUS[chat_id] = (status in ADMIN_STATUSES, time.monotonic())


def clear() -> None:
    _STATUS.clear()
    _WARNED.clear()


async def bot_is_admin(bot, chat_id: int) -> bool | None:
    """True/False، أو None لو ما قدرنا نعرف (خطأ شبكة…) — وقتها ما نوقف البوت."""
    cached = _STATUS.get(chat_id)
    if cached and time.monotonic() - cached[1] < CACHE_SECONDS:
        return cached[0]
    try:
        me = await bot.me()
        member = await bot.get_chat_member(chat_id, me.id)
    except TelegramAPIError as exc:
        log.info("admin gate: ما قدرت أعرف إشرافي في %s: %s", chat_id, exc.__class__.__name__)
        return None
    except Exception:  # noqa: BLE001
        log.exception("admin gate check failed for %s", chat_id)
        return None
    if not _status_text(member):
        return None
    remember(chat_id, member)
    return _STATUS[chat_id][0]


async def _blocked(chat_id: int) -> bool:
    try:
        from zina.developer_blocks import blocked_chats

        return chat_id in await blocked_chats()
    except Exception:  # noqa: BLE001
        return False


async def _warn(bot, chat_id: int, reply_to: int | None = None) -> None:
    now = time.monotonic()
    if now - _WARNED.get(chat_id, float("-inf")) < WARN_EVERY:
        return
    _WARNED[chat_id] = now
    try:
        await bot.send_message(chat_id, NEED_ADMIN, reply_to_message_id=reply_to,
                               allow_sending_without_reply=True)
    except TelegramAPIError:
        pass


class AdminOnlyMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if not enabled():
            return await handler(event, data)
        bot = data.get("bot") or getattr(event, "bot", None)
        if isinstance(event, ChatMemberUpdated):                         # حالة زينا نفسها تغيرت
            return await self._my_status(handler, event, data, bot)
        chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
        if bot is None or chat is None or str(getattr(chat.type, "value", chat.type)) not in GROUP_TYPES:
            return await handler(event, data)
        if await bot_is_admin(bot, chat.id) is not False:
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            try:
                await event.answer(NEED_ADMIN, show_alert=True)
            except TelegramAPIError:
                pass
        elif isinstance(event, Message) and not await _blocked(chat.id):
            from zina.developer_blocks import _looks_like_command

            if _looks_like_command(event.text or event.caption or ""):
                await _warn(bot, chat.id, event.message_id)
        return None

    async def _my_status(self, handler, event: ChatMemberUpdated, data, bot):
        result = await handler(event, data)
        chat = event.chat
        if str(getattr(chat.type, "value", chat.type)) not in GROUP_TYPES:
            return result
        remember(chat.id, event.new_chat_member)
        status, old = _status_text(event.new_chat_member), _status_text(event.old_chat_member)
        if await _blocked(chat.id):
            return result
        try:
            if status in ADMIN_STATUSES and old in ("member", "restricted"):
                await bot.send_message(chat.id, NOW_ADMIN)
            elif status in ("member", "restricted") and old not in ("member", "restricted"):
                _WARNED.pop(chat.id, None)                               # انضافت أو انزلت من الإشراف ← تنبّه الحين
                await _warn(bot, chat.id)
        except TelegramAPIError:
            pass
        return result
