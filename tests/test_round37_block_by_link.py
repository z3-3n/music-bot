"""الجولة 37: «منع زينا» برابط/يوزر قروب زينا مو داخله ← ينحفظ، وأول ما تنضاف تحفظ الآيدي وتغادر (حتى لو غيروا الرابط)."""
import datetime
from unittest.mock import patch

from aiogram import methods as M
from aiogram.types import Chat, ChatMemberAdministrator, ChatMemberLeft, ChatMemberUpdated, Update, User

from dispatcher_harness import OWNER_ID, DispatcherHarness
from zina import developer_blocks as DB_


class BlockByLinkTests(DispatcherHarness):
    async def asyncSetUp(self):
        self._p = patch.object(DB_, "OWNER_IDS", {OWNER_ID})
        self._p.start()
        DB_.reset_cache()
        await super().asyncSetUp()
        self.owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._p.stop()
        DB_.reset_cache()

    def added(self, chat_id, adder, username=None):
        me = User(id=999, is_bot=True, first_name="Zeena")
        return Update(update_id=next(self.ids), my_chat_member=ChatMemberUpdated(
            chat=Chat(id=chat_id, type="supergroup", title="Spam", username=username), from_user=adder,
            date=datetime.datetime.now(), old_chat_member=ChatMemberLeft(user=me, status="left"),
            new_chat_member=ChatMemberAdministrator(user=me, status="administrator", can_be_edited=False,
                                                    is_anonymous=False, can_manage_chat=True, can_delete_messages=True,
                                                    can_manage_video_chats=True, can_restrict_members=True,
                                                    can_promote_members=False, can_change_info=True,
                                                    can_invite_users=True, can_post_stories=False,
                                                    can_edit_stories=False, can_delete_stories=False)))

    async def add_and_left(self, chat_id, username=None):
        self.calls.clear()
        with patch.object(DB_, "owner_link", return_value="Dev"):
            await self.dp.feed_update(self.bot, self.added(chat_id, self.member(), username))
        return bool([c for c in self.calls if isinstance(c, M.LeaveChat)])

    async def test_link_of_group_zeena_is_not_in_is_saved_then_id_after_first_add(self):
        await self.say_private(self.owner, "منع زينا https://t.me/SpamGroup")
        self.assertTrue(any("تم منع زينا" in t and "@spamgroup" in t for t in self.replies()), self.replies())
        self.assertFalse(await self.add_and_left(-100777, "OtherGroup"))           # قروب ثاني عادي
        self.assertTrue(await self.add_and_left(-100555, "spamgroup"))             # نفس اليوزر ← تغادر
        self.assertTrue(await self.add_and_left(-100555, "NewLink"))               # غيروا الرابط ← الآيدي محفوظ
        self.calls.clear()
        await self.say_private(self.owner, "القروبات الممنوعة")
        self.assertTrue(any("-100555" in t for t in self.replies()), self.replies())
        self.calls.clear()
        await self.say_private(self.owner, "الغاء منع زينا @SpamGroup")
        self.assertTrue(any("تم الغاء منع زينا" in t for t in self.replies()), self.replies())
        self.assertFalse(await self.add_and_left(-100555, "spamgroup"))

    async def test_private_invite_link_and_id_without_minus(self):
        await self.say_private(self.owner, "منع زينا https://t.me/+AbCdEf123")
        self.assertTrue(any("تم منع زينا" in t for t in self.replies()), self.replies())
        self.assertIn("+AbCdEf123", await DB_.blocked_refs())
        self.assertEqual(DB_._parse_chat_id("1001234567890"), -1001234567890)
        self.assertEqual(DB_._parse_chat_id("1234567890"), -1001234567890)
        self.calls.clear()
        await self.say_private(self.owner, "منع زينا 1001234567890")
        self.assertTrue(await self.add_and_left(-1001234567890))
