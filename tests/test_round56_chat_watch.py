"""R56: «مراقبة قروب» — مطور البوت يوصله بخاصه كل طلب لزينا بالقروب المراقب (أوامر، ردود عليها، أزرار)."""
import datetime
import unittest
from unittest.mock import patch

from aiogram import methods as M
from aiogram.types import (CallbackQuery, Chat, ForumTopicCreated, InlineKeyboardButton, InlineKeyboardMarkup,
                           Message, Update)

from dispatcher_harness import BOT_USER, GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import chat_watch, config


class ChatWatchTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.cfg = patch.object(config, "OWNER_IDS", {OWNER_ID})
        self.cfg.start()
        chat_watch.reset_cache()

    async def asyncTearDown(self):
        self.cfg.stop()
        chat_watch.reset_cache()
        await super().asyncTearDown()

    def owner(self):
        from aiogram.types import User
        return User(id=OWNER_ID, is_bot=False, first_name="Owner")

    def dms(self):
        return [c.text for c in self.calls if isinstance(c, M.SendMessage) and c.chat_id == OWNER_ID]

    async def watch(self):
        await self.say_private(self.owner(), f"مراقبة قروب {GROUP.id}")
        self.calls.clear()

    async def test_owner_starts_watch_and_commands_reach_dm(self):
        await self.say_private(self.owner(), f"مراقبة قروب {GROUP.id}")
        self.assertIn("✅ تم تفعيل مراقبة القروب", self.replies()[-1])
        self.assertIn(GROUP.id, await chat_watch.watched())
        self.calls.clear()
        await self.say(TARGET, "الاوامر")
        dm = self.dms()
        self.assertEqual(len(dm), 1)
        self.assertIn("الاوامر", dm[0])
        self.assertIn(f"tg://user?id={TARGET.id}", dm[0])                    # الاسم رابط

    async def test_normal_chat_not_sent(self):
        await self.watch()
        await self.say(TARGET, "هلا والله كيفكم")
        self.assertEqual(self.dms(), [])

    async def test_other_groups_not_watched(self):
        await self.watch()
        other = Chat(id=-100999111, type="supergroup", title="ثاني")
        message = Message(message_id=500, date=datetime.datetime.now(), chat=other, from_user=TARGET, text="الاوامر")
        await self.dp.feed_update(self.bot, Update(update_id=501, message=message))
        self.assertEqual(self.dms(), [])

    async def test_topic_name_and_button_press(self):
        await self.watch()
        forum = Chat(id=GROUP.id, type="supergroup", title="g", is_forum=True)
        topic = Message(message_id=40, date=datetime.datetime.now(), chat=forum, from_user=TARGET,
                        forum_topic_created=ForumTopicCreated(name="تجارب", icon_color=1))
        message = Message(message_id=41, date=datetime.datetime.now(), chat=forum, from_user=TARGET, text="ايدي",
                          message_thread_id=40, is_topic_message=True, reply_to_message=topic)
        await self.dp.feed_update(self.bot, Update(update_id=601, message=message))
        self.assertIn("الموضوع: تجارب", self.dms()[-1])
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎵 الأغاني", callback_data="zzx")]])
        bot_msg = Message(message_id=42, date=datetime.datetime.now(), chat=forum, from_user=BOT_USER, text="x",
                          reply_markup=markup)
        query = CallbackQuery(id="9", from_user=TARGET, chat_instance="c", data="zzx", message=bot_msg)
        await self.dp.feed_update(self.bot, Update(update_id=602, callback_query=query))
        self.assertIn("🎵 الأغاني", self.dms()[-1])

    async def test_non_owner_cannot_watch(self):
        await self.say_private(self.member(), f"مراقبة قروب {GROUP.id}")
        self.assertNotIn(GROUP.id, await chat_watch.watched())

    async def test_unwatch_and_list(self):
        await self.watch()
        await self.say_private(self.owner(), "القروبات المراقبة")
        self.assertIn(str(GROUP.id), self.replies()[-1])
        await self.say_private(self.owner(), f"الغاء مراقبة قروب {GROUP.id}")
        self.assertIn("⛔ تم تعطيل مراقبة", self.replies()[-1])
        self.calls.clear()
        await self.say(TARGET, "الاوامر")
        self.assertEqual(self.dms(), [])

    async def test_members_talking_about_zeena_reported(self):
        await self.watch()
        await self.say(TARGET, "عطني سورس البوت ذا ابي انسخ ميزاته")
        dm = self.dms()
        self.assertEqual(len(dm), 1)
        self.assertIn("🚨", dm[0])
        self.assertIn("سورس البوت", dm[0])
        await self.say(TARGET, "شفتو زينا؟", reply=True)
        self.assertIn("ذكروا زينا", self.dms()[-1])
        self.assertIn("↩️ رد على", self.dms()[-1])                            # الرسالة اللي رد عليها

    async def test_chat_about_other_things_not_reported(self):
        await self.watch()
        for text in ("هلا والله", "الجو زين اليوم", "وش أخبارك"):
            await self.say(TARGET, text)
        self.assertEqual(self.dms(), [])

    def test_detection_words(self):
        for text in ("وش رايكم بالبوت الجديد يشبه بوتي", "خلونا ننسخ الاوامر حقته", "@z3_3nbot حلو",
                     "البوت حقه فيه خاصية حلوة", "بوتي احسن من ذا"):
            self.assertIsNotNone(chat_watch.about_zeena(text), text)
        for text in ("زين والله", "شغل اغنية", "تعال نلعب"):
            self.assertIsNone(chat_watch.about_zeena(text), text)

    async def test_flood_is_capped(self):
        await self.watch()
        with patch.object(chat_watch, "PER_MINUTE", 2):
            for _ in range(4):
                await self.say(self.member(), "ايدي")
        self.assertEqual(len(self.dms()), 2)


if __name__ == "__main__":
    unittest.main()
