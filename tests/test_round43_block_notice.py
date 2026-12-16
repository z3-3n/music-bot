"""الجولة 43: زينا تغادر الممنوع ← تنبيه بخاص المطور وقروب المطورين، والاعتذار يحدد «القناة» أو «المجموعة»."""
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import methods as M
from aiogram.types import Chat, ChatMemberAdministrator, ChatMemberLeft, ChatMemberUpdated, Update, User

from dispatcher_harness import OWNER_ID, DispatcherHarness
from zina import developer_blocks as DB_
from zina import owner_notify


class BlockNoticeTests(DispatcherHarness):
    async def asyncSetUp(self):
        self._p = [patch.object(DB_, "OWNER_IDS", {OWNER_ID}), patch.object(owner_notify, "OWNER_IDS", {OWNER_ID})]
        for p in self._p:
            p.start()
        DB_.reset_cache()
        await super().asyncSetUp()
        self.owner = User(id=OWNER_ID, is_bot=False, first_name="Dev")

    async def asyncTearDown(self):
        await super().asyncTearDown()
        for p in reversed(self._p):
            p.stop()
        DB_.reset_cache()

    def added(self, chat_id, kind, adder):
        me = User(id=999, is_bot=True, first_name="Zeena")
        return Update(update_id=next(self.ids), my_chat_member=ChatMemberUpdated(
            chat=Chat(id=chat_id, type=kind, title="Spam Place"), from_user=adder, date=datetime.datetime.now(),
            old_chat_member=ChatMemberLeft(user=me, status="left"),
            new_chat_member=ChatMemberAdministrator(user=me, status="administrator", can_be_edited=False,
                                                    is_anonymous=False, can_manage_chat=True, can_delete_messages=True,
                                                    can_manage_video_chats=True, can_restrict_members=True,
                                                    can_promote_members=False, can_change_info=True,
                                                    can_invite_users=True, can_post_stories=False,
                                                    can_edit_stories=False, can_delete_stories=False)))

    async def feed_add(self, chat_id, kind):
        adder = self.member()
        self.calls.clear()
        with patch.object(DB_, "owner_link", return_value="Dev"), \
                patch("zina.developer_alerts._send_dev_channel", new=AsyncMock(return_value=True)) as dev:
            await self.dp.feed_update(self.bot, self.added(chat_id, kind, adder))
        sends = [c for c in self.calls if isinstance(c, M.SendMessage)]
        return sends, dev, adder

    async def test_channel_apology_and_owner_plus_dev_group_notice(self):
        await self.say_private(self.owner, "منع زينا -1001112223")
        sends, dev, adder = await self.feed_add(-1001112223, "channel")
        apology = [c for c in sends if c.chat_id == -1001112223]
        self.assertTrue(apology[0].text.startswith("اسفة🌹 تم منعي من الانضمام لهذه القناة من قبل"), apology[0].text)
        self.assertNotIn("او القناة", apology[0].text)
        notice = [c for c in sends if c.chat_id == OWNER_ID]
        self.assertEqual(len(notice), 1, [c.text for c in notice])                 # تنبيه واحد بس (مو إضافة/إزالة)
        self.assertIn("زينا غادرت القناة الممنوعة", notice[0].text)
        self.assertIn("Spam Place", notice[0].text)
        self.assertIn(str(adder.id), notice[0].text)
        dev.assert_awaited_once()                                                    # وقروب المطورين
        self.assertIn("زينا غادرت القناة الممنوعة", dev.await_args.args[1])

    async def test_group_apology_says_group(self):
        await self.say_private(self.owner, "منع زينا -1004445556")
        sends, _dev, _adder = await self.feed_add(-1004445556, "supergroup")
        apology = [c for c in sends if c.chat_id == -1004445556]
        self.assertTrue(apology[0].text.startswith("اسفة🌹 تم منعي من الانضمام لهذه المجموعة من قبل"))
        self.assertTrue(any("زينا غادرت المجموعة الممنوعة" in c.text for c in sends if c.chat_id == OWNER_ID))

    async def test_apology_text_unknown_type_defaults_to_group(self):
        bot = SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(full_name="D", username="")))
        with patch.object(DB_, "OWNER_IDS", {OWNER_ID}):
            self.assertIn("لهذه المجموعة", await DB_.apology_text(bot, -1))
            self.assertIn("لهذه القناة", await DB_.apology_text(bot, -1, SimpleNamespace(type="channel")))
