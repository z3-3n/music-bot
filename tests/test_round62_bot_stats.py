"""R62: «حالة البوت» / «إحصائيات زينا» — إحصائيات كاملة لفريق التطوير."""
import asyncio
import datetime
from unittest.mock import patch

from aiogram.types import (Chat, ChatMemberAdministrator, ChatMemberBanned, ChatMemberLeft, ChatMemberMember,
                           ChatMemberUpdated, Update, User)

from dispatcher_harness import BOT_USER, GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import bot_stats


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)
    if bot_stats._BACKGROUND:
        await asyncio.gather(*list(bot_stats._BACKGROUND), return_exceptions=True)


def _admin():
    return ChatMemberAdministrator(user=BOT_USER, status="administrator", can_be_edited=False, is_anonymous=False,
                                   can_manage_chat=True, can_delete_messages=True, can_manage_video_chats=True,
                                   can_restrict_members=True, can_promote_members=False, can_change_info=True,
                                   can_invite_users=True, can_post_stories=False, can_edit_stories=False,
                                   can_delete_stories=False)


class BotStatsTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        bot_stats._SEEN.clear()
        self.dev = patch("zina.developers.is_developer", side_effect=lambda uid: uid == OWNER_ID)
        self.dev.start()

    async def asyncTearDown(self):
        self.dev.stop()
        await _settle()
        await super().asyncTearDown()

    def owner(self):
        return User(id=OWNER_ID, is_bot=False, first_name="Owner")

    async def status_event(self, chat, old, new, user=None):
        event = ChatMemberUpdated(chat=chat, from_user=user or TARGET, date=datetime.datetime.now(),
                                  old_chat_member=old, new_chat_member=new)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), my_chat_member=event))
        await _settle()

    async def test_full_report_counts_everything(self):
        other = Chat(id=-100555, type="supergroup", title="قروب الأغاني")
        channel = Chat(id=-100666, type="channel", title="قناتي")
        await self.status_event(GROUP, ChatMemberLeft(user=BOT_USER, status="left"), _admin())
        await self.status_event(other, ChatMemberLeft(user=BOT_USER, status="left"),
                                ChatMemberMember(user=BOT_USER, status="member"))
        await self.status_event(channel, ChatMemberLeft(user=BOT_USER, status="left"), _admin())
        gone = Chat(id=-100777, type="supergroup", title="طردوها")
        await self.status_event(gone, ChatMemberMember(user=BOT_USER, status="member"),
                                ChatMemberBanned(user=BOT_USER, status="kicked", until_date=0))
        private = Chat(id=TARGET.id, type="private", first_name="b")
        await self.status_event(private, ChatMemberMember(user=BOT_USER, status="member"),
                                ChatMemberBanned(user=BOT_USER, status="kicked", until_date=0))
        for _ in range(3):
            await self.say(TARGET, "الاوامر")
        bot_stats.bump("music", other.id)
        bot_stats.bump("music", other.id)
        bot_stats.bump("naya", GROUP.id)
        await _settle()
        self.calls.clear()
        await self.say_private(self.owner(), "حالة البوت")
        text = self.replies()[-1]
        self.assertIn("📊 <b>إحصائيات زينا</b>", text)
        self.assertIn("قروبات زينا فيها: <b>2</b> (مشرفة في 1)", text)
        self.assertIn("قنوات: <b>1</b>", text)
        self.assertIn("طلعت/انطردت منها: 1", text)
        self.assertIn("حاظرين البوت: <b>1</b>", text)
        self.assertIn("🥇 g — 3 أمر", text)                                  # أكثر قروب بأوامر البوت
        self.assertIn("🥇 قروب الأغاني — 2 تشغيل", text)
        self.assertIn("بنايا:\n  🥇 g — 1 رسالة", text)
        self.assertIn("شغال الحين في: <b>0</b> مكالمة", text)

    async def test_unblock_and_members_cannot_see(self):
        bot_stats.private_blocked(77)
        bot_stats.private_blocked(77, False)
        await _settle()
        self.assertEqual(await bot_stats._count("SELECT COUNT(*) FROM bot_private_blocks"), 0)
        self.calls.clear()
        await self.say_private(self.member(), "حالة البوت")
        await _settle()
        replies = self.replies()
        # (ممكن يوصل إشعار «مشترك جديد» بالخلفية بعد الرد ← ندور بكل الردود)
        self.assertTrue(any("فريق تطوير" in text for text in replies), replies)
        self.assertFalse(any("📊" in text for text in replies), replies)

    async def test_block_unblock_writes_stay_in_order(self):
        """R76: كانت الكتابتين تتسابق (اختبار فك الحظر كان يطيح أحياناً بـ CI)."""
        for uid in range(100, 140):
            bot_stats.private_blocked(uid)
            bot_stats.private_blocked(uid, False)
        bot_stats.private_blocked(200, False)
        bot_stats.private_blocked(200)
        await _settle()
        self.assertEqual(await bot_stats._count("SELECT COUNT(*) FROM bot_private_blocks"), 1)

    async def test_aliases(self):
        for command in ("احصائيات البوت", "إحصائيات زينا"):
            self.calls.clear()
            await self.say_private(self.owner(), command)
            self.assertTrue(any("📊" in text for text in self.replies()), self.replies())

