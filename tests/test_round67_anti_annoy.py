"""R67 — المرحلة 1 «منع الإزعاج»: الردود العامة مقفلة، السب ما يمسك المزح أو أجزاء الكلمات،
«منع كلمة»، والتاك رسالتين بالكثير."""
import datetime
import unittest

from aiogram import methods as M
from aiogram.types import Chat, Message, User

from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina import db as zina_db
from zina.command_locks import message_content_types
from zina.group_controls import FEATURE_DEFAULTS
from zina.profanity import find_insult

CREATOR = User(id=OWNER_ID, is_bot=False, first_name="Owner")


def _msg(text, chat_id=-100991):
    return Message(
        message_id=1, date=datetime.datetime.now(), text=text,
        chat=Chat(id=chat_id, type="supergroup", title="g"),
        from_user=User(id=7, is_bot=False, first_name="m"),
    )


class SwearListTests(unittest.TestCase):
    def test_joking_words_are_not_insults(self):
        for text in ("الله يلعنك", "يلعنك", "ملعون", "يا ملعون", "يا لعين", "يلعن ابوك",
                     "يا كلب", "كلب", "يا كلاب", "ابن الكلب", "ولد كلب", "يا كلبه"):
            self.assertIsNone(find_insult(text), text)
            self.assertNotIn("insults", message_content_types(_msg(text)), text)

    def test_real_insults_are_still_caught(self):
        for text in ("يا حمار", "انت حيوان", "يا شرموط"):
            self.assertIn("insults", message_content_types(_msg(text)), text)

    def test_parts_of_normal_words_are_not_caught(self):
        for text in ("كلبي ضاع", "لا تحقير لأحد", "غيرت كفرات السيارة", "حمارة الحي", "الغبية"):
            found = message_content_types(_msg(text))
            self.assertFalse(found & {"insults", "blasphemy", "adult"}, text)

    def test_blasphemy_whole_word(self):
        self.assertIn("blasphemy", message_content_types(_msg("انت كافر")))
        self.assertNotIn("blasphemy", message_content_types(_msg("استغفر الله")))


class GroupRepliesDefaultTests(unittest.TestCase):
    def test_default_is_off(self):
        self.assertFalse(FEATURE_DEFAULTS["group_replies"])


class Round67FlowTests(DispatcherHarness):
    async def asyncSetUp(self):
        from zina import fixed_replies, handlers

        handlers.flood.clear()               # عداد التكرار عام بين الاختبارات
        fixed_replies._LAST_SENT.clear()
        await super().asyncSetUp()

    def zeena_texts(self):
        return [c.text for c in self.calls if isinstance(c, M.SendMessage)]

    async def test_general_replies_are_silent_by_default(self):
        member = self.member()
        for text in ("السلام عليكم", "صباح الخير", "زينا السلام عليكم", "يا زينا"):
            self.calls.clear()
            await self.say(member, text)
            self.assertEqual(self.zeena_texts(), [], text)

    async def test_owner_can_turn_them_back_on(self):
        await self.say(CREATOR, "تفعيل الردود العامة")
        self.calls.clear()
        await self.say(self.member(), "السلام عليكم")
        self.assertTrue(any("وعليكم السلام" in t for t in self.zeena_texts()))

    async def test_migration_turns_existing_groups_off_once(self):
        await zina_db.execute(
            "INSERT OR REPLACE INTO feature_settings(chat_id,feature,enabled) VALUES(?,?,1)",
            (GROUP.id, "group_replies"),
        )
        await zina_db.execute("DELETE FROM app_migrations WHERE name='group_replies_off_v1'")
        await zina_db.init_db()
        self.assertIsNone(await zina_db.one(
            "SELECT 1 FROM feature_settings WHERE feature='group_replies'"))
        # بعد الترحيل: لو المالك فعّلها ترجع وما ينمسح اختياره بإعادة التشغيل
        await zina_db.execute(
            "INSERT OR REPLACE INTO feature_settings(chat_id,feature,enabled) VALUES(?,?,1)",
            (GROUP.id, "group_replies"),
        )
        await zina_db.init_db()
        self.assertEqual(await zina_db.one(
            "SELECT enabled FROM feature_settings WHERE feature='group_replies'"), (1,))

    async def test_joking_and_normal_messages_are_not_deleted(self):
        member = self.member()
        for text in ("الله يلعنك 😂", "يا كلب", "كلبي ضاع", "غيرت كفرات السيارة"):
            self.calls.clear()
            await self.say(member, text)
            self.assertFalse([c for c in self.calls if isinstance(c, M.DeleteMessage)], text)
            self.assertFalse([c for c in self.calls if isinstance(c, M.RestrictChatMember)], text)

    async def test_real_insult_is_still_deleted(self):
        await self.say(self.member(), "يا حمار")
        self.assertTrue([c for c in self.calls if isinstance(c, M.DeleteMessage)])

    async def test_ban_word_command_needs_kalima(self):
        await self.say(CREATOR, "منع زفت")
        self.assertIsNone(await zina_db.one("SELECT 1 FROM banned_words WHERE chat_id=?", (GROUP.id,)))
        await self.say(CREATOR, "منع كلمة زفت")
        self.assertEqual(await zina_db.one("SELECT word FROM banned_words WHERE chat_id=?", (GROUP.id,)), ("زفت",))
        self.calls.clear()
        await self.say(self.member(), "زفتها ببيتي")          # جزء من كلمة ← ما تنحذف
        self.assertFalse([c for c in self.calls if isinstance(c, M.DeleteMessage)])
        await self.say(self.member(), "يا زفت")
        self.assertTrue([c for c in self.calls if isinstance(c, M.DeleteMessage)])

    async def test_tag_all_big_group_two_messages(self):
        for index in range(300):
            await zina_db.execute(
                "INSERT INTO user_group_directory(chat_id,user_id,display_name) VALUES(?,?,?)",
                (GROUP.id, 7000 + index, f"m{index}"),
            )
        self.calls.clear()
        await self.say(CREATOR, "تاك للكل")
        tags = [t for t in self.zeena_texts() if t.startswith("📢")]
        self.assertEqual(len(tags), 2)
        self.assertLessEqual(sum(t.count("tg://user?id=") for t in tags), 240)


if __name__ == "__main__":
    unittest.main()
