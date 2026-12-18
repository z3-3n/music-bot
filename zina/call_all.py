"""«نادهم» / «ناديهم»: نداء كل أعضاء القروب بمنشن مخفي.

- أي عضو يكتب الكلمة داخل القروب.
- رسالة أساسية: صورة الشخص + نفس بطاقة «ايدي» + زر باسمه يفتح حسابه.
- المنشن مخفي (حرف غير مرئي داخل رابط tg://user?id=) فما يبان اسم ولا يوزر ولا آيدي.
- R65: النداء على 3 رسائل بالكثير: البطاقة فيها أول جزء من المنشنات، والباقي يتوزع على ردين
  مكتوب فيهم «📣 تكملة النداء (2/3)» (مو فاضية) — بدل رد كل 5 أعضاء.
- ما نقدر نذكر إلا الأعضاء المسجلين عند البوت (اللي تفاعلوا/انضافوا) — Bot API ما يعطي قائمة الأعضاء.
"""

import asyncio
import logging
import os
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import Message

from zina.blur_commands import outgoing_photo_upload
from zina.db import all_rows
from zina.rank_commands import identity_card

router = Router(name="call_all")
logger = logging.getLogger(__name__)

CALL_ALL_PATTERN = re.compile(r"^\.?(?:نادهم|ناديهم)$")
INVISIBLE = "\u200c"
NOTIFY_PER_MESSAGE = 5  # حد تيليجرام: أول 5 منشن بس يوصلهم إشعار
CALL_ALL_GAP = 3.1      # ثواني بين رسائل النداء


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


CALL_ALL_MAX = _env_int("CALL_ALL_MAX", 200, 5, 1000)
CALL_ALL_COOLDOWN = _env_int("CALL_ALL_COOLDOWN", 60, 0, 3600)

_running: set[int] = set()
_last_call: dict[int, float] = {}


async def _sleep(seconds: float):
    await asyncio.sleep(seconds)


def hidden_mentions(user_ids) -> str:
    return "".join(f'<a href="tg://user?id={int(uid)}">{INVISIBLE}</a>' for uid in user_ids)


def chunked(items, size: int = NOTIFY_PER_MESSAGE):
    return [items[i:i + size] for i in range(0, len(items), size)]


MAX_MESSAGES = 3


def split_parts(items, parts: int = MAX_MESSAGES):
    """يوزّع القائمة على ``parts`` رسائل بالكثير (بالتساوي تقريباً، وما فيه جزء فاضي)."""
    items = list(items)
    if not items:
        return []
    count = min(parts, max(1, -(-len(items) // NOTIFY_PER_MESSAGE)))
    size = -(-len(items) // count)
    return [items[i:i + size] for i in range(0, len(items), size)]


async def _member_ids(chat_id: int, exclude: set[int]) -> list[int]:
    rows = await all_rows(
        "SELECT user_id FROM user_group_directory WHERE chat_id=? ORDER BY updated_at DESC",
        (chat_id,),
    )
    ids = []
    for (uid,) in rows:
        uid = int(uid)
        if uid > 0 and uid not in exclude and uid not in ids:
            ids.append(uid)
        if len(ids) >= CALL_ALL_MAX:
            break
    return ids


async def _retrying(call):
    for attempt in range(2):
        try:
            return await call()
        except TelegramRetryAfter as error:
            if attempt:
                raise
            await _sleep(float(getattr(error, "retry_after", 5)) + 0.5)
    return None


async def _send_head(m: Message, card: str, keyboard, first_batch) -> Message | None:
    header = f"📣 <b>نداء للجميع</b>{hidden_mentions(first_batch)}\n"
    text = header + card
    try:
        photos = await m.bot.get_user_profile_photos(m.from_user.id, limit=1)
        if photos.photos:
            upload = await outgoing_photo_upload(m, photos.photos[0][-1].file_id)
            return await _retrying(lambda: m.answer_photo(upload, caption=text, reply_markup=keyboard))
    except (TelegramAPIError, OSError, ValueError):
        # بدون صورة أو الشرح أطول من 1024 → نفس البطاقة كنص
        logger.debug("call-all photo failed in %s; sending text card", m.chat.id, exc_info=True)
    return await _retrying(lambda: m.answer(text, reply_markup=keyboard, disable_web_page_preview=True))


async def _send_rest(m: Message, head: Message | None, parts):
    reply_to = getattr(head, "message_id", None)
    total = len(parts) + 1
    for index, part in enumerate(parts, 2):
        await _sleep(CALL_ALL_GAP)
        text = f"📣 تكملة النداء ({index}/{total}) ⬆️{hidden_mentions(part)}"
        try:
            await _retrying(lambda: m.bot.send_message(
                m.chat.id, text, reply_to_message_id=reply_to, allow_sending_without_reply=True,
            ))
        except TelegramAPIError:
            logger.info("call-all part failed in %s", m.chat.id, exc_info=True)


@router.message(F.text.regexp(CALL_ALL_PATTERN))
async def call_everyone(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.reply("هذا الأمر داخل القروب بس.")
        return
    chat_id = m.chat.id
    now = time.monotonic()
    wait = CALL_ALL_COOLDOWN - (now - _last_call.get(chat_id, float("-inf")))
    if chat_id in _running or wait > 0:
        seconds = max(1, int(wait)) if wait > 0 else CALL_ALL_COOLDOWN
        await m.reply(f"⏳ فيه نداء قبل شوي، جرّب بعد {seconds} ثانية.")
        return
    _running.add(chat_id)
    try:
        bot_id = getattr(await m.bot.get_me(), "id", 0)
        ids = await _member_ids(chat_id, {m.from_user.id, int(bot_id or 0)})
        parts = split_parts(ids)
        card, keyboard = await identity_card(m.bot, chat_id, m.from_user)
        head = await _send_head(m, card, keyboard, parts[0] if parts else [])
        await _send_rest(m, head, parts[1:])
    except TelegramAPIError:
        logger.exception("call-all failed in %s", chat_id)
    finally:
        _running.discard(chat_id)
        _last_call[chat_id] = time.monotonic()
