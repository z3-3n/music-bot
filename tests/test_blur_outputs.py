import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import BufferedInputFile
from PIL import Image

from zina import blur_commands, rank_commands


class OutgoingProfileBlurTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def message(*, text="", chat_type="supergroup", user=None):
        return SimpleNamespace(
            text=text,
            chat=SimpleNamespace(id=-100123, type=chat_type),
            from_user=user or SimpleNamespace(id=55, full_name="Test User", username="tester"),
            reply_to_message=None,
            bot=SimpleNamespace(get_user_profile_photos=AsyncMock()),
            answer_photo=AsyncMock(),
            answer=AsyncMock(),
            reply=AsyncMock(),
        )

    async def test_outgoing_profile_photo_is_blurred_when_group_setting_is_enabled(self):
        image = io.BytesIO()
        Image.new("RGB", (64, 64), color="red").save(image, format="JPEG")
        image_bytes = image.getvalue()

        async def download(_file_id, destination):
            destination.write(image_bytes)
            return destination

        message = self.message()
        message.bot.download = download
        with patch.object(blur_commands, "one", new=AsyncMock(return_value=(1,))):
            upload = await blur_commands.outgoing_photo_upload(message, "profile-photo")

        self.assertIsInstance(upload, BufferedInputFile)
        self.assertEqual(upload.filename, "zeena-blurred.jpg")
        with Image.open(io.BytesIO(upload.data)) as result:
            self.assertEqual(result.size, (64, 64))

    async def test_outgoing_profile_photo_remains_original_when_blur_is_disabled(self):
        message = self.message()
        message.bot.download = AsyncMock()
        with patch.object(blur_commands, "one", new=AsyncMock(return_value=(0,))):
            upload = await blur_commands.outgoing_photo_upload(message, "profile-photo")
        self.assertEqual(upload, "profile-photo")
        message.bot.download.assert_not_awaited()

    async def test_avatar_command_uses_blurred_upload(self):
        user = SimpleNamespace(id=55, full_name="Test User", username="tester")
        message = self.message(text=".افتار", user=user)
        message.bot.get_user_profile_photos.return_value = SimpleNamespace(
            photos=[[SimpleNamespace(file_id="profile-photo")]],
        )
        blurred = BufferedInputFile(b"blurred", filename="zeena-blurred.jpg")
        with patch.object(rank_commands, "outgoing_photo_upload", new=AsyncMock(return_value=blurred)) as prepare:
            await rank_commands.member_avatar(message)
        prepare.assert_awaited_once_with(message, "profile-photo")
        self.assertIs(message.answer_photo.await_args.args[0], blurred)

    async def test_id_photo_command_uses_blurred_upload(self):
        user = SimpleNamespace(id=55, full_name="Test User", username="tester")
        message = self.message(text=".ا", user=user)
        message.bot.get_user_profile_photos.return_value = SimpleNamespace(
            photos=[[SimpleNamespace(file_id="profile-photo")]],
        )
        blurred = BufferedInputFile(b"blurred", filename="zeena-blurred.jpg")
        with (
            patch.object(rank_commands, "one", new=AsyncMock(return_value=(1,))),
            patch.object(rank_commands, "render_reply_template", new=AsyncMock(return_value="ID card")),
            patch.object(rank_commands, "outgoing_photo_upload", new=AsyncMock(return_value=blurred)) as prepare,
        ):
            await rank_commands.text_id_command(message)
        prepare.assert_awaited_once_with(message, "profile-photo")
        self.assertIs(message.answer_photo.await_args.args[0], blurred)


if __name__ == "__main__":
    unittest.main()
