import logging
from io import BytesIO

from aiogram import F, Router
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.methods import SendMediaGroup, SendPhoto
from aiogram.types import BufferedInputFile, InputFile, Message
from PIL import Image, ImageFilter, UnidentifiedImageError

from zina.db import execute, one
from zina.roles import ROLE_POWER, power

router = Router()
logger = logging.getLogger(__name__)
BLURRED_FILENAME = "zeena-blurred.jpg"


def _blur_bytes(data: bytes) -> bytes:
    with Image.open(BytesIO(data)) as original:
        image = original.convert("RGB")
        image.thumbnail((1280, 1280))
        radius = max(10, min(image.size) / 14)
        blurred = image.filter(ImageFilter.GaussianBlur(radius=radius))
        output = BytesIO()
        blurred.save(output, format="JPEG", quality=88, optimize=True)
        return output.getvalue()


async def _blur_image(bot, file_id):
    downloaded = BytesIO()
    await bot.download(file_id, destination=downloaded)
    return BytesIO(_blur_bytes(downloaded.getvalue()))


async def outgoing_photo_upload(message: Message, file_id: str):
    """Return the original photo or a blurred upload when group auto-blur is enabled."""
    if message.chat.type == "private":
        return file_id
    setting = await one(
        "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='auto_blur'",
        (message.chat.id,),
    )
    if not setting or not setting[0]:
        return file_id
    output = await _blur_image(message.bot, file_id)
    return BufferedInputFile(output.getvalue(), filename=BLURRED_FILENAME)


async def _blur_outgoing_source(bot, source):
    """Download/consume an aiogram photo source and return a blurred upload."""
    if getattr(source, "filename", None) == BLURRED_FILENAME:
        return source
    if isinstance(source, str):
        downloaded = BytesIO()
        await bot.download(source, destination=downloaded)
        data = downloaded.getvalue()
    elif isinstance(source, InputFile):
        downloaded = BytesIO()
        async for chunk in source.read(bot):
            downloaded.write(chunk)
        data = downloaded.getvalue()
    else:
        return source
    return BufferedInputFile(_blur_bytes(data), filename=BLURRED_FILENAME)


class OutgoingPhotoBlurMiddleware(BaseRequestMiddleware):
    """Apply a group's auto-blur setting to every outgoing Telegram photo upload."""

    async def __call__(self, make_request, bot, method):
        if not isinstance(method, (SendPhoto, SendMediaGroup)):
            return await make_request(bot, method)
        try:
            chat_id = int(method.chat_id)
        except (TypeError, ValueError):
            return await make_request(bot, method)
        if chat_id >= 0:
            return await make_request(bot, method)
        if isinstance(method, SendPhoto) and getattr(method.photo, "filename", None) == BLURRED_FILENAME:
            return await make_request(bot, method)
        if isinstance(method, SendMediaGroup) and all(
            item.type != "photo" or getattr(item.media, "filename", None) == BLURRED_FILENAME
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
                photo = await _blur_outgoing_source(bot, method.photo)
                if photo is not method.photo:
                    method = method.model_copy(update={"photo": photo})
            else:
                transformed = []
                changed = False
                for item in method.media:
                    if item.type == "photo":
                        photo = await _blur_outgoing_source(bot, item.media)
                        if photo is not item.media:
                            item = item.model_copy(update={"media": photo})
                            changed = True
                    transformed.append(item)
                if changed:
                    method = method.model_copy(update={"media": transformed})
        except Exception:
            # Never send an unblurred image when the group explicitly enabled auto-blur.
            logger.exception("Auto-blur failed for outgoing photo in chat %s", chat_id)
            raise
        return await make_request(bot, method)


def _image_file_id(message: Message):
    if message is None:
        return None
    if message.photo:
        return max(message.photo, key=lambda item: item.width * item.height).file_id
    document = message.document
    if document and (document.mime_type or "").startswith("image/"):
        return document.file_id
    return None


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
@router.message(F.caption.in_({".تفعيل التشويش", "تفعيل التشويش"}))
async def blur_replied_photo(message: Message):
    source = (
        message.reply_to_message
        if message.reply_to_message and _image_file_id(message.reply_to_message)
        else message
    )
    file_id = _image_file_id(source)
    if not file_id:
        await _set_auto_blur(message, True)
        return
    try:
        output = await _blur_image(message.bot, file_id)
        photo_file = BufferedInputFile(output.getvalue(), filename=BLURRED_FILENAME)
        await message.answer_photo(photo_file, caption="🌀 تم تطبيق التشويش بواسطة زينا.")
    except (TelegramAPIError, UnidentifiedImageError, OSError, ValueError):
        await message.answer("تعذر معالجة الصورة. جرّب صورة أصغر أو أعد إرسالها.")


@router.message(F.text.in_({".تعطيل التشويش", "تعطيل التشويش"}))
async def disable_auto_blur(message: Message):
    await _set_auto_blur(message, False)


class AutoBlurFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if message.chat.type == "private" or not _image_file_id(message):
            return False
        setting = await one(
            "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='auto_blur'",
            (message.chat.id,),
        )
        return bool(setting and setting[0])


@router.message(AutoBlurFilter())
async def auto_blur_photos(message: Message):
    try:
        file_id = _image_file_id(message)
        if not file_id:
            return
        output = await _blur_image(message.bot, file_id)
        photo_file = BufferedInputFile(output.getvalue(), filename=BLURRED_FILENAME)
        await message.reply_photo(photo_file, caption="🌀 تم تشويش الصورة تلقائياً.")
    except (TelegramAPIError, UnidentifiedImageError, OSError, ValueError):
        await message.reply("تعذر تطبيق التشويش على هذه الصورة.")
