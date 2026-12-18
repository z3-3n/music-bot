"""«منع كلمة + الكلمة» (item 3؛ المرحلة 1: الأمر صار «منع كلمة» والمطابقة كلمة كاملة)."""
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher, Router
from aiogram.types import Chat, Message, Update, User

from zina import banned_words as BW
from zina import db
from zina.command_locks import CommandTextMiddleware

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
GROUP = Chat(id=-100123, type="supergroup", title="G")


def make_message(text, user_id=55, message_id=1):
    return Message(
        message_id=message_id, date=datetime.now(UTC), chat=GROUP,
        from_user=User(id=user_id, is_bot=False, first_name="Tester"), text=text,
    )


class MatchingTests(unittest.TestCase):
    def test_normalized_whole_word_matching(self):
        self.assertEqual(BW.find_banned("يا كَلِمـة سيئة", ["كلمة"]), "كلمة")
        self.assertEqual(BW.find_banned("أهلاً", ["اهلا"]), "اهلا")
        self.assertIsNone(BW.find_banned("رسالة عادية", ["كلمة"]))
        self.assertIsNone(BW.find_banned("", ["كلمة"]))

    def test_part_of_a_word_is_not_banned(self):
        self.assertIsNone(BW.find_banned("انكسر الكاس", ["كس"]))
        self.assertIsNone(BW.find_banned("زفتها", ["زفت"]))
        self.assertEqual(BW.find_banned("يا زفت", ["زفت"]), "زفت")
        self.assertEqual(BW.find_banned("والزفت", ["زفت"]), "زفت")
        self.assertEqual(BW.find_banned("هذا كلام زفت مره", ["كلام زفت"]), "كلام زفت")

    def test_word_commands_are_never_deleted_by_the_filter(self):
        self.assertTrue(BW._is_word_command("منع كلمة زفت"))
        self.assertTrue(BW._is_word_command("منع كلمه زفت"))
        self.assertTrue(BW._is_word_command("الغاء منع كلمة زفت"))
        self.assertTrue(BW._is_word_command("الغاء منع زفت"))
        self.assertFalse(BW._is_word_command("منع زفت"))
        self.assertFalse(BW._is_word_command("كلمة"))


class BannedWordsFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "bw.sqlite3"))
        self.db_patch.start()
        await db.init_db()
        BW._CACHE.clear()
        self.bot = Bot(TOKEN)
        self.dp = Dispatcher()
        self.dp.message.outer_middleware(CommandTextMiddleware())
        self.dp.message.outer_middleware(BW.BannedWordsMiddleware())
        self.dp.include_router(BW.router)
        self.downstream = []
        tail = Router()

        @tail.message()
        async def _catch_all(message: Message):
            self.downstream.append(message.text)

        self.tail = tail
        self.dp.include_router(tail)
        self.deleted, self.replies = [], []

        async def fake_delete(message, *a, **k):
            self.deleted.append(message.text)
            return True

        async def fake_reply(message, text, **k):
            self.replies.append(text)

        self.power = AsyncMock(return_value=0)
        self.patches = [
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks._cached_rows", new=AsyncMock(return_value=[])),
            patch.object(Message, "delete", new=fake_delete),
            patch.object(Message, "reply", new=fake_reply),
            patch.object(Message, "answer", new=fake_reply),
            patch.object(BW, "power", new=self.power),
            patch.object(BW, "can_manage_exemptions", new=AsyncMock(return_value=False)),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        BW.router._parent_router = None
        await self.bot.session.close()
        self.db_patch.stop()
        self.tmp.cleanup()

    async def feed(self, text, user_id=55):
        await self.dp.feed_update(self.bot, Update(update_id=1, message=make_message(text, user_id)))

    async def test_manager_bans_word_and_member_message_is_deleted(self):
        self.power.return_value = 300
        await self.feed("منع كلمة زفت")
        self.assertEqual(await db.one("SELECT word FROM banned_words WHERE chat_id=-100123"), ("زفت",))
        self.assertIn("منع كلمة زفت", self.deleted)  # the command itself is hidden
        self.power.return_value = 0
        self.deleted.clear()
        await self.feed("انت زفت والله", user_id=77)
        self.assertEqual(self.deleted, ["انت زفت والله"])
        self.assertNotIn("انت زفت والله", self.downstream)

    async def test_exempt_member_is_spared(self):
        await db.execute("INSERT INTO banned_words(chat_id,word) VALUES(-100123,'زفت')")
        await db.execute("INSERT INTO exemptions(chat_id,user_id) VALUES(-100123,77)")
        await self.feed("زفت", user_id=77)
        self.assertEqual(self.deleted, [])
        self.assertIn("زفت", self.downstream)

    async def test_normal_member_cannot_ban_and_text_flows_on(self):
        await self.feed("منع التجول بكرة")
        self.assertEqual(await db.one("SELECT COUNT(*) FROM banned_words"), (0,))
        self.assertIn("منع التجول بكرة", self.downstream)
        self.assertEqual(self.replies, [])

    async def test_existing_link_and_flood_toggles_are_not_captured(self):
        self.power.return_value = 900
        await self.feed("منع الروابط تشغيل")
        await self.feed("منع التكرار ايقاف")
        self.assertEqual(await db.one("SELECT COUNT(*) FROM banned_words"), (0,))
        self.assertEqual(self.downstream, [".منع الروابط تشغيل", ".منع التكرار ايقاف"])

    async def test_old_form_without_kalima_no_longer_bans(self):
        self.power.return_value = 300
        await self.feed("منع الدخول بدون اذن")
        self.assertEqual(await db.one("SELECT COUNT(*) FROM banned_words"), (0,))
        self.assertIn("منع الدخول بدون اذن", self.downstream)

    async def test_unban_and_list(self):
        self.power.return_value = 300
        await self.feed("منع كلمة زفت")
        await self.feed("الكلمات الممنوعة")
        self.assertIn("زفت", self.replies[-1])
        await self.feed("الغاء منع كلمة زفت")
        self.assertEqual(await db.one("SELECT COUNT(*) FROM banned_words"), (0,))
        self.assertIn("ألغيت", self.replies[-1])

    async def test_old_word_can_still_be_unbanned_without_kalima(self):
        self.power.return_value = 300
        await db.execute("INSERT INTO banned_words(chat_id,word) VALUES(-100123,'زفت')")
        await self.feed("الغاء منع زفت")
        self.assertEqual(await db.one("SELECT COUNT(*) FROM banned_words"), (0,))

    async def test_edited_message_is_checked_too(self):
        await db.execute("INSERT INTO banned_words(chat_id,word) VALUES(-100123,'زفت')")
        middleware = BW.BannedWordsMiddleware()
        handler = AsyncMock()
        message = make_message("عدلتها زفت", user_id=77)
        await middleware(handler, message, {})
        handler.assert_not_awaited()
        self.assertEqual(self.deleted, ["عدلتها زفت"])


if __name__ == "__main__":
    unittest.main()
