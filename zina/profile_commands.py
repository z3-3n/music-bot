import html
import re

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

router = Router()
BIO_REPLY_PATTERN = re.compile(r"^\.?(?:بايو|نبذته) بالرد$")


async def _send_bio(message: Message, user):
    try:
        profile = await message.bot.get_chat(user.id)
        bio = getattr(profile, "bio", None)
    except TelegramAPIError:
        bio = None
    name = html.escape(user.full_name)
    if bio:
        await message.reply(f"📝 <b>نبذة {name}</b>\n{html.escape(bio)}")
    else:
        await message.reply(
            f"لم أتمكن من جلب نبذة {name}. قد لا تكون بيانات المحادثة الخاصة متاحة للبوت."
        )


@router.message(F.text.in_({".البايو", "البايو", ".بايو", "بايو", ".نبذتي", "نبذتي"}))
async def own_bio(message: Message):
    if not message.from_user:
        return
    target = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    await _send_bio(message, target)


@router.message(F.text.regexp(BIO_REPLY_PATTERN))
async def replied_user_bio(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply("استخدم الأمر بالرد على رسالة الشخص: بايو بالرد")
        return
    await _send_bio(message, message.reply_to_message.from_user)
