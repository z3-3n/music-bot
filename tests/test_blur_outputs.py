import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
            reply_photo=AsyncMock(),
            answer=AsyncMock(),
            reply=AsyncMock(),
        )


    async def test_enabling_blur_never_resends_a_replied_member_photo(self):
        message = self.message(text="تفعيل التشويش")
        message.reply_to_message = SimpleNamespace(photo=[SimpleNamespace(file_id="member-photo")])
        with patch.object(blur_commands, "_set_auto_blur", new=AsyncMock()) as enable:
            await blur_commands.enable_auto_blur(message)
        enable.assert_awaited_once_with(message, True)
        message.answer_photo.assert_not_awaited()
        message.reply_photo.assert_not_awaited()

    async def test_profile_photo_helper_preserves_original_for_native_spoiler_delivery(self):
        message = self.message()
        upload = await blur_commands.outgoing_photo_upload(message, "profile-photo")
        self.assertEqual(upload, "profile-photo")

    async def test_photo_helper_does_not_reprocess_or_query_the_database(self):
        message = self.message()
        lookup = AsyncMock()
        with patch.object(blur_commands, "one", new=lookup):
            upload = await blur_commands.outgoing_photo_upload(message, "profile-photo")
        self.assertEqual(upload, "profile-photo")
        lookup.assert_not_awaited()

    async def test_avatar_command_uses_blurred_upload(self):
        user = SimpleNamespace(id=55, full_name="Test User", username="tester")
        message = self.message(text=".افتار", user=user)
        message.bot.get_user_profile_photos.return_value = SimpleNamespace(
            photos=[[SimpleNamespace(file_id="profile-photo")]],
        )
        blurred = "profile-photo"
        with (
            patch.object(rank_commands, "outgoing_photo_upload", new=AsyncMock(return_value=blurred)) as prepare,
            patch.object(rank_commands, "one", new=AsyncMock(return_value=(0,))),
        ):
            await rank_commands.member_avatar(message)
        prepare.assert_awaited_once_with(message, "profile-photo")
        self.assertIs(message.reply_photo.await_args.args[0], blurred)
        caption = message.reply_photo.await_args.kwargs["caption"]
        self.assertIn("عدد الافتارات في ملفه: <b>1</b>", caption)
        self.assertIn("tg://user?id=55", caption)
        self.assertNotIn("🆔", caption)
        self.assertIn("🖤 إعجاب (0)", message.reply_photo.await_args.kwargs["reply_markup"].inline_keyboard[1][0].text)

    async def test_id_photo_command_uses_blurred_upload(self):
        user = SimpleNamespace(id=55, full_name="Test User", username="tester")
        message = self.message(text=".ا", user=user)
        message.bot.get_user_profile_photos.return_value = SimpleNamespace(
            photos=[[SimpleNamespace(file_id="profile-photo")]],
        )
        blurred = "profile-photo"
        with (
            patch.object(rank_commands, "one", new=AsyncMock(return_value=(1,))),
            patch.object(rank_commands, "render_reply_template", new=AsyncMock(return_value="ID card")),
            patch.object(rank_commands, "outgoing_photo_upload", new=AsyncMock(return_value=blurred)) as prepare,
        ):
            await rank_commands.text_id_command(message)
        prepare.assert_awaited_once_with(message, "profile-photo")
        self.assertIs(message.reply_photo.await_args.args[0], blurred)


if __name__ == "__main__":
    unittest.main()
