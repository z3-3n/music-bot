from io import BytesIO

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import BufferedInputFile, Message
from PIL import Image, ImageFilter, UnidentifiedImageError

from zina.db import execute, one
from zina.roles import ROLE_POWER, power

router = Router()


async def _blur_image(bot, file_id):
    downloaded = BytesIO()
    await bot.download(file_id, destination=downloaded)
    downloaded.seek(0)
    with Image.open(downloaded) as original:
        image = original.convert("RGB")
        image.thumbnail((1280, 1280))
        radius = max(10, min(image.size) / 14)
        blurred = image.filter(ImageFilter.GaussianBlur(radius=radius))
        output = BytesIO()
        output.name = "zeena-blurred.jpg"
        blurred.save(output, format="JPEG", quality=88, optimize=True)
        output.seek(0)
        return output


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
    return BufferedInputFile(output.getvalue(), filename="zeena-blurred.jpg")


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
        photo_file = BufferedInputFile(output.getvalue(), filename="zeena-blurred.jpg")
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
        photo_file = BufferedInputFile(output.getvalue(), filename="zeena-blurred.jpg")
        await message.reply_photo(photo_file, caption="🌀 تم تشويش الصورة تلقائياً.")
    except (TelegramAPIError, UnidentifiedImageError, OSError, ValueError):
        await message.reply("تعذر تطبيق التشويش على هذه الصورة.")
