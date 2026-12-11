"""«رده/رتبته/تفاعله/نقاطه…» بالرد أو اليوزر، و«اضف رده» للأساسي وفوق — والعضو ينذكر باسمه كرابط."""
import unittest

from aiogram import methods as M
from aiogram.types import User

import zina.db as zina_db
from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina.member_lookup import is_lookup_command

LINK = '<a href="tg://user?id=8">Badr</a>'


class LookupTextTests(unittest.TestCase):
    def test_only_bare_word_or_word_plus_target_is_a_command(self):
        for text in ("رتبته", "رده", ".تفاعله", "رتبته @badr_x", "رصيده 123456789", "تفاعلي"):
            self.assertTrue(is_lookup_command(text), text)
        for text in ("اسمه احمد", "رده كان حلو", "رصيده خلص", "تفاعلي @badr_x", "رتبتهم", "اسم"):
            self.assertFalse(is_lookup_command(text), text)


class MemberLookupFlowTests(DispatcherHarness):
    async def ask(self, text, reply=False):
        self.calls.clear()
        await self.say(self.member(), text, reply=reply)
        return self.replies()

    async def test_rank_by_reply_and_username(self):
        for text, reply in (("رتبته", True), ("رتبته @badr_x", False), (".رتبته @badr_x", False)):
            out = await self.ask(text, reply)
            self.assertEqual(len(out), 1, text)
            self.assertIn(LINK, out[0])
            self.assertIn("الرتبة: <b>عضو</b>", out[0])
            self.assertNotIn("@badr_x", out[0])

    async def test_interaction_points_balance_reputation_name(self):
        out = await self.ask("تفاعله @badr_x")
        self.assertIn(LINK, out[0])
        row = await zina_db.one("SELECT messages FROM stats WHERE chat_id=? AND user_id=8", (GROUP.id,))
        self.assertIn(f"الرسائل: <b>{row[0] if row else 0}</b>", out[0])
        for text, marker in (("نقاطه", "نقاط"), ("رصيده", "رصيد"), ("سمعته", "سمعة"), ("اسمه", "اسم")):
            out = await self.ask(text, reply=True)
            self.assertEqual(len(out), 1, text)
            self.assertIn(marker, out[0])
            self.assertIn(LINK, out[0])
        self.assertIn("<b>Badr</b>", (await self.ask("اسمه @badr_x"))[0])

    async def test_my_interaction(self):
        out = await self.ask("تفاعلي")
        self.assertIn("📊 تفاعل", out[0])
        self.assertNotIn("Badr", out[0])

    async def test_normal_chat_is_not_caught(self):
        for text in ("اسمه احمد", "رده كان حلو", "رصيده خلص"):
            out = await self.ask(text, reply=True)
            self.assertFalse([r for r in out if "Badr" in r or "رد على رسالة العضو" in r], text)

    async def test_missing_target_and_unknown_username(self):
        self.assertEqual(await self.ask("رتبته"), ["رد على رسالة العضو أو اكتب يوزره، مثل: رتبته @user"])
        self.assertIn("ما لقيت صاحب اليوزر", (await self.ask("رتبته @nobody_here"))[0])

    async def test_add_reply_for_member_is_basic_plus(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        await self.say(owner, "تفعيل ردود الاعضاء")
        self.assertEqual(await self.ask("اضف رده @badr_x"), ["⛔ «اضف رده» للأساسي وفوق بس."])
        self.assertEqual(await self.ask("رده", reply=True), [f"{LINK} ما عنده رد محفوظ."])

        await zina_db.execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, 77, "اساسي"))
        basic = User(id=77, is_bot=False, first_name="Basic")
        self.calls.clear()
        await self.say(basic, "اضف رده @badr_x")
        self.assertIn(LINK, self.replies()[0])
        self.calls.clear()
        await self.say(basic, "بدور")
        self.assertIn(f"تم حفظ رد {LINK}", self.replies()[0])
        row = await zina_db.one("SELECT user_id,keyword,content_type FROM member_replies WHERE chat_id=?", (GROUP.id,))
        self.assertEqual(row, (8, "بدور", "profile"))
        self.assertIsNone(await zina_db.one("SELECT 1 FROM member_replies WHERE user_id=77"))

        out = await self.ask("ردود الاعضاء")
        self.assertIn(f"• {LINK} — <code>بدور</code>", out[0])               # الاسم — مش الآيدي
        await self.ask("رده @badr_x")
        cards = [c.text for c in self.calls if isinstance(c, M.SendMessage) and c.chat_id == GROUP.id]
        self.assertTrue(any('href="tg://user?id=8"' in t and "يوزر:" in t for t in cards), cards)


if __name__ == "__main__":
    unittest.main()
