import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import BufferedInputFile, FSInputFile, InputFile

from zina import blur_commands
from zina.db import execute, one
from zina.developer_alerts import OwnerMentionFilter
from zina.media_commands import FUN_RANKS
from zina.rank_commands import record_added_members


class RouterPropagationRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_insert_ids_are_read_from_the_insert_cursor(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "audit.sqlite3")
            with patch("zina.db.DB_PATH", db_path):
                await execute("CREATE TABLE sample(id INTEGER PRIMARY KEY AUTOINCREMENT)")
                cursor = await execute("INSERT INTO sample DEFAULT VALUES")
                self.assertGreater(cursor.lastrowid, 0)
                self.assertEqual(await one("SELECT id FROM sample"), (cursor.lastrowid,))
                # last_insert_rowid() is connection-local; `one()` opens a new
                # connection and therefore cannot retrieve the prior insert ID.
                self.assertEqual(await one("SELECT last_insert_rowid()"), (0,))

    async def test_owner_mention_filter_does_not_match_unrelated_messages(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=55),
            chat=SimpleNamespace(type="group"),
            text="ordinary group conversation",
            caption=None,
            entities=[],
            caption_entities=[],
            bot=SimpleNamespace(get_chat=AsyncMock()),
        )
        with patch("zina.developer_alerts.OWNER_IDS", (123,)):
            self.assertFalse(await OwnerMentionFilter()(message))
        message.bot.get_chat.assert_not_awaited()

    async def test_owner_username_match_has_a_real_word_boundary(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=55),
            chat=SimpleNamespace(type="group"),
            text="prefix@ownername and @someone_else",
            caption=None,
            entities=[],
            caption_entities=[],
            bot=SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(username="ownername"))),
        )
        with patch("zina.developer_alerts.OWNER_IDS", (123,)):
            self.assertFalse(await OwnerMentionFilter()(message))
        message.bot.get_chat.assert_awaited_once_with(123)

    async def test_member_add_tracker_yields_to_welcome_handler(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=1, is_bot=False),
            chat=SimpleNamespace(id=-1001, type="group"),
            new_chat_members=[SimpleNamespace(id=2, is_bot=False)],
        )
        with (
            patch("zina.rank_commands.execute", new=AsyncMock()) as execute,
            self.assertRaises(SkipHandler),
        ):
            await record_added_members(message)
        self.assertEqual(execute.await_count, 2)
        self.assertEqual(execute.await_args_list[0].args[1], (-1001, 2, None, ""))
        self.assertEqual(
            execute.await_args_list[1].args,
            (
                "INSERT OR IGNORE INTO contact_additions(chat_id,added_user_id,added_by) VALUES(?,?,?)",
                (-1001, 2, 1),
            ),
        )

    async def test_enable_blur_on_a_member_photo_does_not_resend_it(self):
        """#64: زينا ما تعيد إرسال صور الأعضاء — «تفعيل التشويش» بالرد على صورة يفعّل الإعداد بس."""
        message = SimpleNamespace(
            reply_to_message=SimpleNamespace(photo=[SimpleNamespace(file_id="photo-id", width=24, height=24)]),
            photo=None,
            answer_photo=AsyncMock(),
            reply_photo=AsyncMock(),
            answer=AsyncMock(),
        )
        with patch.object(blur_commands, "_set_auto_blur", new=AsyncMock()) as set_blur:
            await blur_commands.enable_auto_blur(message)
        set_blur.assert_awaited_once_with(message, True)
        message.answer_photo.assert_not_awaited()
        message.reply_photo.assert_not_awaited()


class ContentRegressionTests(unittest.TestCase):
    def test_aiogram_322_file_types_use_supported_public_names(self):
        # aiogram 3.22 exports FSInputFile (not FSInput) and
        # BufferedInputFile for in-memory photo uploads such as image documents.
        self.assertTrue(issubclass(FSInputFile, InputFile))
        self.assertTrue(issubclass(BufferedInputFile, InputFile))

    def test_fun_rank_index_has_no_duplicate_entries(self):
        self.assertEqual(len(FUN_RANKS), len(set(FUN_RANKS)))


if __name__ == "__main__":
    unittest.main()
