import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import MessageEntity

from zina import db, whispers


class WhisperTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "whispers.sqlite3"
        self.db_patch = patch.object(db, "DB_PATH", str(self.db_path))
        self.db_patch.start()
        await db.init_db()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    async def make_whisper(self, *, state="draft_ready", content_type="text", content="secret", sender=11, recipient=22):
        cursor = await db.execute(
            "INSERT INTO whispers(group_id,group_name,sender_id,recipient_id,sender_name,"
            "recipient_name,state,content_type,text_content,media_file_id,caption) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (99, "اختبار", sender, recipient, "المرسل", "المستلم", state,
             content_type, content if content_type == "text" else "", "file-id" if content_type != "text" else None,
             "تعليق" if content_type != "text" else ""),
        )
        return cursor.lastrowid

    async def test_schema_has_persistent_whisper_state_and_delivery_fields(self):
        columns = {row[1] for row in await db.all_rows("PRAGMA table_info(whispers)")}
        self.assertTrue({"group_id", "sender_id", "recipient_id", "state", "content_type",
                         "pending_content_type", "entities_json", "pending_entities_json",
                         "notification_message_id", "read_message_id",
                         "sent_at", "read_at"}.issubset(columns))

    async def test_delivery_is_owner_claimed_and_persists_private_notice(self):
        whisper_id = await self.make_whisper()
        notice = SimpleNamespace(message_id=700)
        with patch.object(whispers, "_send_whisper_notice", new=AsyncMock(return_value=notice)) as send:
            self.assertTrue(await whispers._deliver_whisper(AsyncMock(), whisper_id, 11))
            self.assertFalse(await whispers._deliver_whisper(AsyncMock(), whisper_id, 11))
        send.assert_awaited_once()
        state, notice_id, sent_at = await db.one(
            "SELECT state,notification_message_id,sent_at FROM whispers WHERE id=?", (whisper_id,)
        )
        self.assertEqual((state, notice_id), ("sent", 700))
        self.assertIsNotNone(sent_at)

    async def test_only_recipient_can_open_and_read_event_notifies_sender(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute(
            "UPDATE whispers SET notification_message_id=701,sent_at=1 WHERE id=?", (whisper_id,)
        )
        query, bot = self.callback_fixture(whisper_id, user_id=22, chat_id=22, action="read")
        content = SimpleNamespace(message_id=702)
        with patch.object(whispers, "_send_content", new=AsyncMock(return_value=content)):
            await whispers.whisper_callback(query)
        state, read_message_id, read_at = await db.one(
            "SELECT state,read_message_id,read_at FROM whispers WHERE id=?", (whisper_id,)
        )
        self.assertEqual((state, read_message_id), ("sent", 702))
        self.assertIsNotNone(read_at)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 11)
        query.answer.assert_awaited_once()

    async def test_confirmed_delete_retracts_only_selected_delivery_and_record(self):
        whisper_id = await self.make_whisper(state="sent")
        await db.execute(
            "UPDATE whispers SET notification_message_id=801,read_message_id=802 WHERE id=?",
            (whisper_id,),
        )
        query, bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="delete_yes")
        bot.delete_message = AsyncMock()
        await whispers.whisper_callback(query)
        self.assertIsNone(await db.one("SELECT id FROM whispers WHERE id=?", (whisper_id,)))
        self.assertEqual(bot.delete_message.await_count, 2)
        self.assertEqual(bot.delete_message.await_args_list[0].args, (22, 801))
        self.assertEqual(bot.delete_message.await_args_list[1].args, (22, 802))

    async def test_media_delivery_maps_each_supported_type_to_telegram_method(self):
        methods = {
            "photo": "send_photo", "video": "send_video", "video_note": "send_video_note",
            "audio": "send_audio", "voice": "send_voice", "document": "send_document",
            "animation": "send_animation", "sticker": "send_sticker",
        }
        bot = SimpleNamespace(**{name: AsyncMock() for name in methods.values()})
        for content_type, method_name in methods.items():
            with self.subTest(content_type=content_type):
                await whispers._send_content(bot, 22, content_type, "", "file-id", "caption")
                getattr(bot, method_name).assert_awaited()
                self.assertEqual(getattr(bot, method_name).await_args.kwargs[content_type], "file-id")

    async def test_non_recipient_gets_private_ownership_error_and_sender_alert(self):
        whisper_id = await self.make_whisper(state="sent")
        query, bot = self.callback_fixture(whisper_id, user_id=33, chat_id=33, action="read")
        await whispers.whisper_callback(query)
        query.answer.assert_awaited_once_with("الهمسة لا تخصك.", show_alert=True)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 11)
        self.assertEqual((await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0], "sent")

    async def test_text_input_and_confirmed_edit_update_persistent_content(self):
        whisper_id = await self.make_whisper(state="awaiting_text", content="old")
        await db.execute("UPDATE whispers SET expires_at=9999999999 WHERE id=?", (whisper_id,))
        message = self.input_message(text="new private text")
        with patch.object(whispers, "_present_whisper", new=AsyncMock(return_value=True)):
            await whispers.whisper_content_input(message)
        state, content = await db.one("SELECT state,text_content FROM whispers WHERE id=?", (whisper_id,))
        self.assertEqual((state, content), ("draft_ready", "new private text"))

        await db.execute(
            "UPDATE whispers SET state='confirm_edit',pending_content_type='text',pending_text='replacement' WHERE id=?",
            (whisper_id,),
        )
        query, _bot = self.callback_fixture(whisper_id, user_id=11, chat_id=11, action="confirm_edit")
        with patch.object(whispers, "_present_whisper", new=AsyncMock(return_value=True)):
            await whispers.whisper_callback(query)
        state, content = await db.one("SELECT state,text_content FROM whispers WHERE id=?", (whisper_id,))
        self.assertEqual((state, content), ("draft_ready", "replacement"))

    async def test_expired_input_is_not_saved_and_reopens_type_selection(self):
        whisper_id = await self.make_whisper(state="awaiting_text")
        await db.execute("UPDATE whispers SET expires_at=1 WHERE id=?", (whisper_id,))
        message = self.input_message(text="late private text")
        accepted = await whispers.PendingWhisperInputFilter()(message)
        self.assertTrue(accepted)
        state = (await db.one("SELECT state FROM whispers WHERE id=?", (whisper_id,)))[0]
        self.assertEqual(state, "choosing_type")
        message.answer.assert_awaited_once()

    async def test_whispers_can_be_disabled_and_custom_emoji_entities_are_preserved(self):
        self.assertTrue(await whispers._whispers_enabled(99))
        await db.execute(
            "INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(99,'whispers',0)"
        )
        self.assertFalse(await whispers._whispers_enabled(99))
        source = MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id="emoji-file")
        raw = whispers._serialize_entities([source])
        restored = whispers._message_entities(raw)
        self.assertEqual(restored[0].type, "custom_emoji")
        self.assertEqual(restored[0].custom_emoji_id, "emoji-file")
        bot = SimpleNamespace(send_message=AsyncMock())
        await whispers._send_content(bot, 22, "text", "🙂", None, "", raw)
        self.assertEqual(bot.send_message.await_args.kwargs["entities"][0].custom_emoji_id, "emoji-file")
        self.assertIsNone(bot.send_message.await_args.kwargs["parse_mode"])

    async def test_media_selection_has_real_type_specific_callbacks(self):
        keyboard = whispers._type_keyboard(42)
        values = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(values, ["wh:type:42:t", "wh:type:42:m", "wh:delete:42"])
        self.assertEqual(len(keyboard.inline_keyboard[0]), 2)
        media = SimpleNamespace(
            photo=[SimpleNamespace(width=100, height=100, file_id="photo-id")], caption="صورة",
            caption_entities=None,
            video=None, video_note=None, audio=None, voice=None, document=None, animation=None,
            sticker=None, text=None,
        )
        self.assertEqual(whispers._extract_message_content(media), ("photo", "", "photo-id", "صورة", "[]"))
        sticker = SimpleNamespace(
            photo=None, video=None, video_note=None, audio=None, voice=None, document=None,
            animation=None, text=None, sticker=SimpleNamespace(file_id="animated-sticker"),
            caption=None, caption_entities=None,
        )
        self.assertEqual(
            whispers._extract_message_content(sticker),
            ("sticker", "", "animated-sticker", "", "[]"),
        )

    @staticmethod
    def input_message(*, text):
        return SimpleNamespace(
            text=text,
            photo=None, video=None, video_note=None, audio=None, voice=None,
            document=None, animation=None, caption=None, entities=None, caption_entities=None,
            chat=SimpleNamespace(type="private", id=11),
            from_user=SimpleNamespace(id=11, is_bot=False),
            reply=AsyncMock(), answer=AsyncMock(), delete=AsyncMock(),
            bot=SimpleNamespace(),
        )

    @staticmethod
    def callback_fixture(whisper_id, *, user_id, chat_id, action):
        query = SimpleNamespace(
            from_user=SimpleNamespace(id=user_id),
            data=f"wh:{action}:{whisper_id}",
            message=SimpleNamespace(
                chat=SimpleNamespace(id=chat_id, type="private"),
                edit_text=AsyncMock(), edit_reply_markup=AsyncMock(),
            ),
            answer=AsyncMock(),
        )
        bot = SimpleNamespace(send_message=AsyncMock())
        query.bot = bot
        return query, bot


if __name__ == "__main__":
    unittest.main()
