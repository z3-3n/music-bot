from io import BytesIO

from aiogram import Router, F
from aiogram.types import BufferedInputFile, Message
from PIL import Image, ImageFilter

router = Router()


@router.message(F.text.in_({".تفعيل التشويش", "تفعيل التشويش"}))
@router.message(F.caption.in_({".تفعيل التشويش", "تفعيل التشويش"}))
async def blur_replied_photo(message: Message):
    source = message.reply_to_message if message.reply_to_message and message.reply_to_message.photo else message
    if not source.photo:
        await message.reply("رد على صورة ثم اكتب «تفعيل التشويش»، أو أرسل الأمر مع صورة.")
        return
    photo = max(source.photo, key=lambda item: item.width * item.height)
    downloaded = BytesIO()
    try:
        await message.bot.download(photo.file_id, destination=downloaded)
        downloaded.seek(0)
        with Image.open(downloaded) as original:
            image = original.convert("RGB")
            image.thumbnail((1280, 1280))
            radius = max(10, min(image.size) / 14)
            blurred = image.filter(ImageFilter.GaussianBlur(radius=radius))
            output = BytesIO()
            blurred.save(output, format="JPEG", quality=88, optimize=True)
            photo_file = BufferedInputFile(output.getvalue(), filename="zeena-blurred.jpg")
        await message.answer_photo(photo_file, caption="🌀 تم تطبيق التشويش بواسطة زينا.")
    except Exception:
        await message.reply("تعذر معالجة الصورة. جرّب صورة أصغر أو أعد إرسالها.")
