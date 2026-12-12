"""«المالك» يعرض مالك المجموعة (منفصل عن «المطور»)، و«تغير يوزر المالك» يحدد مالكها داخل البوت.

- «المالك»: صورة المالك + «👑 مالك المجموعة هو <اسمه كرابط>» — لا يوزر ولا آيدي.
- «تغير يوزر المالك» (مالك اساسي وفوق): البوت يطلب اليوزر، وصاحبه يصير مالك القروب في البوت بس
  (صلاحية مالك المجموعة حتى لو عضو عادي بتيليجرام). مالك تيليجرام الأصلي يصير بالبوت مثل المشرف.
"""
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, User

from zina.db import execute, one
from zina.member_names import member_label, member_link
from zina.roles import ROLE_POWER, bot_group_owner, clear_bot_owner_cache, power

router = Router()

SHOW_TEXTS = {"المالك", ".المالك"}
CHANGE_TEXTS = {"تغير يوزر المالك", ".تغير يوزر المالك"}
CHANGE_MIN_POWER = ROLE_POWER["مالك اساسي"]
PENDING_SECONDS = 300
# (chat_id, actor_id) → وقت انتهاء الانتظار
pending_owner_change: dict[tuple[int, int], float] = {}
_TARGET_TEXT = re.compile(r"^\s*(?:@([A-Za-z0-9_]{5,32})|([1-9][0-9]{4,19}))\s*$")


async def _directory_name(user_id: int, chat_id: int) -> str | None:
    row = await one(
        "SELECT display_name FROM user_group_directory WHERE user_id=? "
        "ORDER BY chat_id=? DESC, updated_at DESC LIMIT 1",
        (user_id, chat_id),
    )
    return row[0] if row and row[0] else None


async def current_owner(message: Message) -> tuple[int, str] | None:
    """(آيدي، اسم) مالك المجموعة: المحدد بالبوت، وإلا مالك تيليجرام (لو مو مخفي)."""
    chat_id = message.chat.id
    owner_id = await bot_group_owner(chat_id)
    if owner_id:
        name = None
        try:
            name = (await message.bot.get_chat_member(chat_id, owner_id)).user.full_name
        except TelegramAPIError:
            pass
        return owner_id, member_label(name or await _directory_name(owner_id, chat_id))
    try:
        admins = await message.bot.get_chat_administrators(chat_id)
    except TelegramAPIError:
        return None
    for member in admins:
        if getattr(member.status, "value", member.status) == "creator":
            if getattr(member, "is_anonymous", False):
                return None
            return member.user.id, member_label(member.user.full_name)
    return None


@router.message(F.text.in_(SHOW_TEXTS))
async def show_owner(message: Message):
    if message.chat.type == "private":
        await message.reply("هذا الأمر يعمل داخل المجموعة.")
        return
    owner = await current_owner(message)
    if not owner:
        await message.reply("ما قدرت أعرف مالك المجموعة (ممكن يكون مخفي).")
        return
    owner_id, name = owner
    caption = f"👑 مالك المجموعة هو {member_link(owner_id, name)}"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"👤 {name}"[:64], url=f"tg://user?id={owner_id}")
    ]])
    try:
        photos = await message.bot.get_user_profile_photos(owner_id, limit=1)
        if getattr(photos, "total_count", 0) and photos.photos:
            await message.reply_photo(photos.photos[0][-1].file_id, caption=caption, reply_markup=keyboard)
            return
    except TelegramAPIError:
        pass
    await message.reply(caption, reply_markup=keyboard)


@router.message(F.text.in_(CHANGE_TEXTS))
async def ask_new_owner(message: Message):
    if not message.from_user or message.chat.type == "private":
        await message.reply("هذا الأمر يعمل داخل المجموعة.")
        return
    if await power(message.bot, message.chat.id, message.from_user.id) < CHANGE_MIN_POWER:
        await message.reply("⛔ «تغير يوزر المالك» للمالك الأساسي وفوق بس.")
        return
    pending_owner_change[(message.chat.id, message.from_user.id)] = time.monotonic() + PENDING_SECONDS
    await message.reply("ارسل يوزر المالك الجديد (مثل @user).")


class PendingOwnerFilter(BaseFilter):
    """ياخذ بس رسالة شكلها يوزر/آيدي/منشن من نفس الشخص — باقي الكلام يمشي عادي."""

    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.chat.type == "private":
            return False
        key = (message.chat.id, message.from_user.id)
        expires = pending_owner_change.get(key)
        if not expires:
            return False
        if time.monotonic() > expires:
            pending_owner_change.pop(key, None)
            return False
        if any(getattr(e, "type", None) == "text_mention" and e.user for e in (message.entities or [])):
            return True
        return bool(_TARGET_TEXT.match(message.text or ""))


async def _resolve(message: Message) -> User | None:
    for entity in message.entities or []:
        if getattr(entity, "type", None) == "text_mention" and entity.user:
            return entity.user
    match = _TARGET_TEXT.match(message.text or "")
    if not match:
        return None
    if match.group(2):
        user_id = int(match.group(2))
        return User(id=user_id, is_bot=False, first_name=await _directory_name(user_id, message.chat.id) or "عضو")
    row = await one(
        "SELECT user_id,username,display_name FROM user_group_directory WHERE username=? COLLATE NOCASE "
        "ORDER BY chat_id=? DESC, updated_at DESC LIMIT 1",
        (match.group(1), message.chat.id),
    )
    if not row:
        return None
    return User(id=row[0], is_bot=False, first_name=row[2] or "عضو", username=row[1])


@router.message(PendingOwnerFilter())
async def save_new_owner(message: Message):
    key = (message.chat.id, message.from_user.id)
    if await power(message.bot, message.chat.id, message.from_user.id) < CHANGE_MIN_POWER:
        pending_owner_change.pop(key, None)
        await message.reply("⛔ «تغير يوزر المالك» للمالك الأساسي وفوق بس.")
        return
    target = await _resolve(message)
    if not target:
        await message.reply("ما لقيت صاحب اليوزر ذا 🤷‍♀️ خلّه يكتب أي شي بالقروب، وبعدها ارسل يوزره مرة ثانية.")
        return
    if target.is_bot:
        await message.reply("ما ينفع البوت يكون مالك المجموعة. ارسل يوزر شخص.")
        return
    pending_owner_change.pop(key, None)
    await execute(
        "INSERT INTO group_bot_owner(chat_id,user_id,set_by) VALUES(?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET user_id=excluded.user_id,set_by=excluded.set_by,set_at=CURRENT_TIMESTAMP",
        (message.chat.id, target.id, message.from_user.id),
    )
    await execute(
        "INSERT INTO audit(chat_id,actor,action,target) VALUES(?,?,?,?)",
        (message.chat.id, message.from_user.id, "تغير يوزر المالك", target.id),
    )
    clear_bot_owner_cache(message.chat.id)
    from zina import roles

    roles._MEMBER_STATUS_CACHE.clear()
    await message.reply(f"✅ صار {member_link(target.id, target.full_name)} مالك المجموعة في البوت.")
