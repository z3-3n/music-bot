"""الجولة 41: «وو» وأمثالها تنحسب بس لو الكلمة لحالها — «ووووووياشيخ» ما تنحسب، «وو ياشيخ» و«وو، ياشيخ» تنحسب."""
import re
import unittest

from dispatcher_harness import DispatcherHarness
from zina.handlers import DEFAULT_WORD_REACTIONS, _select_word_reaction


class ReactionWordTests(unittest.TestCase):
    def pick(self, text, rows=DEFAULT_WORD_REACTIONS):
        return _select_word_reaction(text, rows)

    def test_wo_only_as_its_own_word(self):
        for text in ("وو", "وو ياشيخ", "وو، ياشيخ", "ياشيخ وو", "وو.", "ههههههه", "متتتت"):
            self.assertEqual(self.pick(text), "🤣", text)
        for text in ("ووووووياشيخ", "طووول", "ووين رحت", "شوووو", "هههههيه", "كيفك", "وووووو", "و", "ووو"):   # R73
            self.assertIsNone(self.pick(text), text)

    def test_other_words_and_phrases(self):
        self.assertEqual(self.pick("يا بوت"), "❤️")
        self.assertEqual(self.pick("زينا تعالي"), "❤️")
        self.assertIsNone(self.pick("زيناااا تعالي"))                   # R90: نفس الحروف بالضبط
        self.assertIsNone(self.pick("بوتات كثير"))
        rows = [("صباح الخير", "🔥"), ("😂", "😂")]
        self.assertEqual(self.pick("صباح الخير يا حلوين", rows), "🔥")
        self.assertIsNone(self.pick("صباح الخيرات", rows))
        self.assertEqual(self.pick("هلا😂😂", rows), "😂")              # الإيموجي ينحسب حتى لو لاصق


class ShortCommandTests(DispatcherHarness):
    async def test_avatar_and_kashf_need_the_word_alone(self):
        avatar = re.compile(r"^\.?(?:افتار|افتاري|اا|صورتي)(?:\s|$)")
        kashf = re.compile(r"^\.?كشف(?:\s|$)")
        for text in ("اا", ".اا", "اا @user", "افتار", "صورتي", ".افتار 123"):
            self.assertTrue(avatar.match(text), text)
        for text in ("ااااه", "اامس", "صورتيه حلوة", "افتارات"):
            self.assertIsNone(avatar.match(text), text)
        self.assertTrue(kashf.match("كشف @user"))
        self.assertIsNone(kashf.match("كشفت السالفة"))
        member = self.member()
        await self.say(member, "ااااه والله")
        self.assertFalse([c for c in self.calls if type(c).__name__ == "SendPhoto"])
        self.assertFalse([t for t in self.replies() if "صورة" in t or "افتار" in t])
        self.calls.clear()
        await self.say(member, "اا")
        self.assertTrue(self.calls, "اا لحالها لازم تشتغل")


class SpecialReplyWordTests(unittest.IsolatedAsyncioTestCase):
    """«الردود المميزة» نفس القاعدة: الكلمة لحالها بس."""

    def test_trigger_needs_the_whole_word(self):
        from zina.handlers import _special_trigger_match as match

        for text in ("وو", "وو ياشيخ", "وو، ياشيخ", "هلا وو"):
            self.assertTrue(match("وو", text), text)
        for text in ("ووووووياشيخ", "طووول", "ووين", "ووووو", "و"):   # R73: وو بالضبط
            self.assertFalse(match("وو", text), text)
        self.assertTrue(match("صباح الخير", "صباح الخير يا جماعة"))
        self.assertFalse(match("صباح الخير", "صباح الخيرات"))


class SpecialReplyFlowTests(DispatcherHarness):
    async def test_saved_special_reply_needs_the_word_alone(self):
        from dispatcher_harness import GROUP
        from zina.db import execute

        await execute("INSERT INTO special_replies(chat_id,keyword,answer,created_by) VALUES(?,?,?,?)",
                      (GROUP.id, "وو", "رد مميز 🤣", 1))
        member = self.member()
        await self.say(member, "ووووووياشيخ")
        self.assertNotIn("رد مميز 🤣", self.replies())
        self.calls.clear()
        await self.say(member, "وو، ياشيخ")
        self.assertIn("رد مميز 🤣", self.replies())
