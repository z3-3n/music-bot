import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.methods import SendPhoto
from aiogram.types import BufferedInputFile
from PIL import Image

from zina import blur_commands, handlers


class AutoBlurOutgoingMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_outgoing_group_photo_is_transformed_when_enabled(self):
        image = io.BytesIO()
        Image.new("RGB", (40, 40), color="blue").save(image, format="JPEG")
        payload = image.getvalue()

        async def download(_file_id, destination):
            destination.write(payload)
            return destination

        bot = SimpleNamespace(download=download)
        method = SendPhoto(chat_id=-100321, photo="telegram-file-id", caption="caption")
        make_request = AsyncMock(return_value="sent")
        with patch.object(blur_commands, "one", new=AsyncMock(return_value=(1,))):
            result = await blur_commands.OutgoingPhotoBlurMiddleware()(make_request, bot, method)

        self.assertEqual(result, "sent")
        sent_method = make_request.await_args.args[1]
        self.assertIsInstance(sent_method.photo, BufferedInputFile)
        self.assertEqual(sent_method.photo.filename, blur_commands.BLURRED_FILENAME)
        with Image.open(io.BytesIO(sent_method.photo.data)) as blurred:
            self.assertEqual(blurred.size, (40, 40))

    async def test_outgoing_private_photo_is_not_changed_or_queried(self):
        method = SendPhoto(chat_id=123, photo="private-file-id")
        make_request = AsyncMock(return_value="sent")
        lookup = AsyncMock()
        with patch.object(blur_commands, "one", new=lookup):
            await blur_commands.OutgoingPhotoBlurMiddleware()(make_request, SimpleNamespace(), method)
        self.assertIs(make_request.await_args.args[1], method)
        lookup.assert_not_awaited()

    async def test_photo_items_in_outgoing_album_are_blurred(self):
        from aiogram.methods import SendMediaGroup
        from aiogram.types import InputMediaPhoto

        image = io.BytesIO()
        Image.new("RGB", (24, 24), color="green").save(image, format="JPEG")
        payload = image.getvalue()

        async def download(_file_id, destination):
            destination.write(payload)
            return destination

        method = SendMediaGroup(
            chat_id=-100321,
            media=[InputMediaPhoto(media="file-a"), InputMediaPhoto(media="file-b")],
        )
        make_request = AsyncMock(return_value="sent")
        with patch.object(blur_commands, "one", new=AsyncMock(return_value=(1,))):
            await blur_commands.OutgoingPhotoBlurMiddleware()(
                make_request, SimpleNamespace(download=download), method,
            )
        sent_method = make_request.await_args.args[1]
        self.assertTrue(all(item.media.filename == blur_commands.BLURRED_FILENAME for item in sent_method.media))


class WelcomeMessageTests(unittest.IsolatedAsyncioTestCase):
    def make_bot(self):
        return SimpleNamespace(
            get_user_profile_photos=AsyncMock(return_value=SimpleNamespace(
                total_count=1,
                photos=[[SimpleNamespace(file_id="member-profile-photo", width=100, height=100)]],
            )),
            send_photo=AsyncMock(),
            send_message=AsyncMock(),
        )

    async def test_group_welcome_includes_custom_header_group_name_and_profile_photo(self):
        user = SimpleNamespace(id=42, is_bot=False, full_name="عضو جديد", username="new_member")
        chat = SimpleNamespace(id=-10045, type="supergroup", title="قروب الاختبار")
        bot = self.make_bot()
        message = SimpleNamespace(chat=chat, bot=bot, new_chat_members=[user])
        with (
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(return_value=(1,))),
        ):
            await handlers.welcome(message)

        bot.send_photo.assert_awaited_once()
        sent = bot.send_photo.await_args
        self.assertEqual(sent.args[:2], (-10045, "member-profile-photo"))
        caption = sent.kwargs["caption"]
        self.assertIn("حيا وقوا يا <b>عضو جديد</b>، نورت <b>قروب الاختبار</b>", caption)
        self.assertIn("لا تدفع لا إيجار ولا شي 😹🌹", caption)
        bot.send_message.assert_not_awaited()

    async def test_channel_join_sends_photo_welcome_and_allows_audit_handlers_to_continue(self):
        user = SimpleNamespace(id=43, is_bot=False, full_name="مشترك جديد", username=None)
        chat = SimpleNamespace(id=-10055, type="channel", title="قناة الاختبار")
        bot = self.make_bot()
        update = SimpleNamespace(
            chat=chat,
            bot=bot,
            old_chat_member=SimpleNamespace(status="left", is_member=False),
            new_chat_member=SimpleNamespace(status="member", is_member=True, user=user),
        )
        with (
            patch.object(handlers, "ensure_group", new=AsyncMock()),
            patch.object(handlers, "one", new=AsyncMock(return_value=(1,))),
            self.assertRaises(SkipHandler),
        ):
            await handlers.welcome_channel_member(update)

        bot.send_photo.assert_awaited_once()
        caption = bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("نورت <b>قناة الاختبار</b>", caption)
        self.assertIn("حيا وقوا يا <b>مشترك جديد</b>", caption)

    async def test_channel_role_change_does_not_send_duplicate_welcome(self):
        user = SimpleNamespace(id=44, is_bot=False, full_name="عضو", username=None)
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-10055, type="channel", title="قناة الاختبار"),
            bot=self.make_bot(),
            old_chat_member=SimpleNamespace(status="member", is_member=True),
            new_chat_member=SimpleNamespace(status="administrator", is_member=True, user=user),
        )
        with self.assertRaises(SkipHandler):
            await handlers.welcome_channel_member(update)
        update.bot.send_photo.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
