import logging

from aiogram import F, Router
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.filters import BaseFilter
from aiogram.methods import SendMediaGroup, SendPhoto
from aiogram.types import Message

from zina.db import execute, one
from zina.roles import ROLE_POWER, power

router = Router()
logger = logging.getLogger(__name__)


async def outgoing_photo_upload(message: Message, file_id: str):
    """Pass the original photo through; the request middleware adds Telegram's spoiler overlay."""
    return file_id


class OutgoingPhotoBlurMiddleware(BaseRequestMiddleware):
    """Use Telegram's native tap-to-reveal spoiler on outgoing group photos."""

    async def __call__(self, make_request, bot, method):
        if not isinstance(method, (SendPhoto, SendMediaGroup)):
            return await make_request(bot, method)
        try:
            chat_id = int(method.chat_id)
        except (TypeError, ValueError):
            return await make_request(bot, method)
        if chat_id >= 0:
            return await make_request(bot, method)
        if isinstance(method, SendPhoto) and method.has_spoiler:
            return await make_request(bot, method)
        if isinstance(method, SendMediaGroup) and all(
            item.type != "photo" or item.has_spoiler
            for item in method.media
        ):
            return await make_request(bot, method)

        try:
            setting = await one(
                "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='auto_blur'",
                (chat_id,),
            )
            if not setting or not setting[0]:
                return await make_request(bot, method)
            if isinstance(method, SendPhoto):
                method = method.model_copy(update={"has_spoiler": True})
            else:
                media = [
                    item.model_copy(update={"has_spoiler": True})
                    if item.type == "photo" and not item.has_spoiler
                    else item
                    for item in method.media
                ]
                method = method.model_copy(update={"media": media})
        except Exception:
            # Fail closed: do not silently send an unspoilered photo when auto-blur is enabled.
            logger.exception("Could not apply Telegram spoiler to outgoing photo in chat %s", chat_id)
            raise
        return await make_request(bot, method)


async def _set_auto_blur(message: Message, enabled: bool):
    if not message.from_user or message.chat.type == "private" or await power(
        message.bot, message.chat.id, message.from_user.id
    ) < ROLE_POWER["مدير"]:
        await message.answer("إعداد التشويش التلقائي متاح للمدير والرتب الأعلى داخل المجموعة.")
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'auto_blur',?,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, int(enabled), message.from_user.id),
    )
    await message.answer("✅ تم تفعيل تشويش الصور تلقائياً." if enabled else "⛔ تم تعطيل التشويش التلقائي.")



@router.message(F.text.in_({".تفعيل التشويش", "تفعيل التشويش"}))
async def enable_auto_blur(message: Message):
    # التشويش يطبّق على صور البوت الصادرة فقط عبر OutgoingPhotoBlurMiddleware.
    # لا نعيد إرسال صور الأعضاء إطلاقاً.
    await _set_auto_blur(message, True)


@router.message(F.text.in_({".تعطيل التشويش", "تعطيل التشويش"}))
async def disable_auto_blur(message: Message):
    await _set_auto_blur(message, False)

