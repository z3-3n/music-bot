"""R69 — المرحلة 3: كل أمر يشتغل بالهاء والتاء المربوطة (حقيقه = حقيقة، اضف ردة = اضف رده)."""
import datetime
import importlib
import unittest
from unittest.mock import patch

from aiogram.types import Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, TARGET, DispatcherHarness
from zina import member_replies
from zina.command_locks import fold_taa, invalidate_command_lock_cache, taa_canonical
from zina.db import execute, one

importlib.import_module("main")   # يحمّل كل الموديولات عشان أوامر المعالجات الخاصة

OWNER = User(id=OWNER_ID, is_bot=False, first_name="Owner")


class TaaCanonicalTests(unittest.TestCase):
    def test_both_spellings_map_to_the_registered_one(self):
        cases = {
            "حقيقه": "حقيقة", "تفعيل الحمايه": "تفعيل الحماية", "قفل الدردشه": "قفل الدردشة",
            ".حاله البوت": ".حالة البوت", "اضف ردة @x": "اضف رده @x", "ضف ردة مميز": "ضف رده مميز",
            "منع كلمه زفت": "منع كلمة زفت", "مسح الصورة": "مسح الصوره", "لوحه التنظيف": "لوحة التنظيف",
            "اعاده تشغيل البوت": "اعادة تشغيل البوت", "رتبتة @user": "رتبته @user", "المفضله": "المفضلة",
        }
        for typed, expected in cases.items():
            self.assertEqual(taa_canonical(typed), expected, typed)

    def test_correct_spelling_and_normal_chat_are_untouched(self):
        for text in ("حقيقة", "همسه", "همسة", "كلمة السر", "كلمه السر", "مرحبا", "ة", "ه", "", "قهوة حلوة"):
            self.assertIsNone(taa_canonical(text), text)

    def test_private_needs_the_whole_message(self):
        self.assertIsNone(taa_canonical("حقيقه انك حلو", whole_only=True))
        self.assertEqual(taa_canonical("حاله البوت", whole_only=True), "حالة البوت")
        self.assertEqual(fold_taa("مسابقة"), "مسابقه")


class TaaFlowTests(DispatcherHarness):
    async def asyncSetUp(self):
        from zina import handlers

        handlers.flood.clear()
        member_replies.pending_replies.clear()
        await super().asyncSetUp()

    async def reply_to(self, user, text):
        replied = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=TARGET, text="رسالة")
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=GROUP,
                          from_user=user, text=text, reply_to_message=replied)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))

    async def test_toggle_with_haa(self):
        await self.say(OWNER, "تعطيل الحمايه")
        self.assertIn("⛔ تم تعطيل الحماية", self.replies()[-1])
        await self.say(OWNER, "تفعيل الحمايه")
        self.assertIn("✅ تم تفعيل الحماية", self.replies()[-1])

    async def test_add_his_reply_with_taa_and_folded_lock(self):
        await self.say(OWNER, "تفعيل ردود الاعضاء")
        await execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, 66, "مالك"))
        await execute("INSERT INTO command_locks(chat_id,command,min_role) VALUES(?,?,?)",
                      (GROUP.id, "اضف ردة", "مالك"))                # القفل مكتوب بالتاء
        invalidate_command_lock_cache(GROUP.id)
        malek = User(id=66, is_bot=False, first_name="Malek")
        await self.reply_to(malek, "ضف ردة مميز")
        await self.say(malek, "بدوري")
        row = await one("SELECT keyword,special FROM member_replies WHERE chat_id=? AND user_id=?", (GROUP.id, TARGET.id))
        self.assertEqual(row, ("بدوري", 1))

    async def test_lock_written_with_haa_applies_to_taa(self):
        await execute("INSERT INTO command_locks(chat_id,command,min_role) VALUES(?,?,?)",
                      (GROUP.id, "حقيقه", "مطور"))
        invalidate_command_lock_cache(GROUP.id)
        self.calls.clear()
        await self.say(self.member(), "حقيقة")
        self.assertTrue(any("مطور" in t for t in self.replies()), self.replies())

    async def test_private_status_with_haa(self):
        from zina import bot_stats

        with patch("zina.developers.is_developer", side_effect=lambda uid: uid == OWNER_ID):
            await self.say_private(OWNER, "حاله البوت")
            for task in list(getattr(bot_stats, "_BACKGROUND", ())):
                await task
        self.assertTrue(any("إحصائيات زينا" in t for t in self.replies()), self.replies())
