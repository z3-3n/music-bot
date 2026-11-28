import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.methods import SendPhoto
from aiogram.types import BufferedInputFile, InputMediaPhoto

from zina import blur_commands, handlers


class AutoBlurOutgoingMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def test_group_photo_gets_tap_to_reveal_spoiler_without_reencoding(self):
        method = SendPhoto(chat_id=-100321, photo="telegram-file-id", caption="caption")
        make_request = AsyncMock(return_value="sent")
        with patch.object(blur_commands, "one", new=AsyncMock(return_value=(1,))) as lookup:
            result = await blur_commands.OutgoingPhotoBlurMiddleware()(
                make_request, SimpleNamespace(), method
            )

        self.assertEqual(result, "sent")
        sent_method = make_request.await_args.args[1]
        self.assertEqual(sent_method.photo, "telegram-file-id")
        self.assertTrue(sent_method.has_spoiler)
        self.assertFalse(method.has_spoiler)
        lookup.assert_awaited_once_with(
            "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='auto_blur'",
            (-100321,),
        )

    async def test_outgoing_private_photo_is_not_changed_or_queried(self):
        method = SendPhoto(chat_id=123, photo="private-file-id")
        make_request = AsyncMock(return_value="sent")
        lookup = AsyncMock()
        with patch.object(blur_commands, "one", new=lookup):
            await blur_commands.OutgoingPhotoBlurMiddleware()(make_request, SimpleNamespace(), method)
        self.assertIs(make_request.await_args.args[1], method)
        lookup.assert_not_awaited()

    async def test_photo_items_in_outgoing_album_receive_spoiler_flag(self):
        from aiogram.methods import SendMediaGroup

        method = SendMediaGroup(
            chat_id=-100321,
            media=[InputMediaPhoto(media="file-a"), InputMediaPhoto(media="file-b")],
        )
        make_request = AsyncMock(return_value="sent")
        with patch.object(blur_commands, "one", new=AsyncMock(return_value=(1,))):
            await blur_commands.OutgoingPhotoBlurMiddleware()(
                make_request, SimpleNamespace(), method,
            )
        sent_method = make_request.await_args.args[1]
        self.assertEqual([item.media for item in sent_method.media], ["file-a", "file-b"])
        self.assertTrue(all(item.has_spoiler for item in sent_method.media))
        self.assertTrue(all(not item.has_spoiler for item in method.media))

    async def test_already_spoilered_photo_is_not_looked_up_again(self):
        method = SendPhoto(chat_id=-100321, photo="photo-id", has_spoiler=True)
        make_request = AsyncMock(return_value="sent")
        lookup = AsyncMock()
        with patch.object(blur_commands, "one", new=lookup):
            await blur_commands.OutgoingPhotoBlurMiddleware()(make_request, SimpleNamespace(), method)
        self.assertIs(make_request.await_args.args[1], method)
        lookup.assert_not_awaited()


class TapToRevealCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_blur_sends_original_photo_with_spoiler(self):
        message = SimpleNamespace(
            reply_to_message=SimpleNamespace(
                photo=[SimpleNamespace(file_id="original-id", width=80, height=80)],
                document=None,
            ),
            photo=None,
            document=None,
            answer_photo=AsyncMock(),
            answer=AsyncMock(),
        )
        await blur_commands.blur_replied_photo(message)
        message.answer_photo.assert_awaited_once_with(
            "original-id",
            caption="🌀 اضغط على الصورة لإظهارها.",
            has_spoiler=True,
        )

    async def test_image_document_is_uploaded_as_a_spoiler_photo_without_pixel_blurring(self):
        payload = b"original-image-bytes"

        async def download(_file_id, destination):
            destination.write(payload)
            return destination

        message = SimpleNamespace(
            photo=None,
            document=SimpleNamespace(
                file_id="document-id", mime_type="image/png", file_name="original.png"
            ),
            bot=SimpleNamespace(download=download),
        )
        upload = await blur_commands._spoiler_photo_input(message)
        self.assertIsInstance(upload, BufferedInputFile)
        self.assertEqual(upload.data, payload)
        self.assertEqual(upload.filename, "original.png")

    async def test_auto_blur_filter_reply_uses_spoiler_instead_of_reencoded_blur(self):
        message = SimpleNamespace(
            photo=[SimpleNamespace(file_id="source-id", width=64, height=64)],
            document=None,
            reply_photo=AsyncMock(),
            reply=AsyncMock(),
        )
        await blur_commands.auto_blur_photos(message)
        message.reply_photo.assert_awaited_once_with(
            "source-id",
            caption="🌀 اضغط على الصورة لإظهارها.",
            has_spoiler=True,
        )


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
