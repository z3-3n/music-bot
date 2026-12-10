"""نايا: اسمها بأي مكان بالرسالة · ردود السلام/المساء/الصباح بكل أشكالها (مزخرفة كمان)."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from zina import fixed_replies
from zina.social import addressing, service, settings

CHAT = -100777
MEMBER = 55
NAYA = 7000


def _msg(text, reply_to=None):
    return SimpleNamespace(text=text, chat=SimpleNamespace(id=CHAT, type="supergroup"), entities=None,
                           from_user=SimpleNamespace(id=MEMBER, is_bot=False),
                           reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=reply_to)) if reply_to else None)


class NameAnywhereTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings.ENABLED.add(CHAT)
        self.patches = [patch.object(service, "READY", True), patch.object(service, "ME_ID", NAYA),
                        patch.object(addressing, "_is_group_alias", return_value=False)]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.discard(CHAT)

    async def test_name_anywhere_is_for_her(self):
        for text in ("هلا نايا", "وش رايك يا نايا؟", "السلام عليكم نايا", "والله يانايا تعبت", "ونايا وينها"):
            self.assertTrue(await addressing.is_addressed(_msg(text)), text)

    async def test_commands_and_other_words_stay_with_zeena(self):
        for text in ("شغل اغنية نايا", "نايات", "كنايا حلوة", "هلا شباب"):
            self.assertFalse(await addressing.is_addressed(_msg(text)), text)

    async def test_reply_with_raqibi_bisamt_reaches_her(self):
        self.assertTrue(await addressing.is_addressed(_msg("راقبي بصمت", reply_to=NAYA)))


class GreetingTests(unittest.TestCase):
    def _group(self, text):
        index = fixed_replies.match_index(text)
        return None if index is None else fixed_replies.FIXED_REPLIES[index][0][0]

    def test_salam_in_every_form(self):
        for text in ("السلام عليكم", "سلام", "سلام عليكم", "سلام ياقوم", "سلاااام",
                     "السَلٱمٌ عـَلـْيگمّ ۈرحـْمّـٌة الله ۈبرگاتهہ", "السـلام عليـكـم", "سلامو عليكم"):
            self.assertEqual(self._group(text), "السلام عليكم ورحمة الله", text)

    def test_masa_and_sabah_in_every_form(self):
        for text in ("مساكم", "مساكم الله بالخير", "مسيتو", "مساء الخير", "مساء النور", "مساء الورد", "مسا الخير",
                     "مساء الفل يا حلوين"):
            self.assertEqual(self._group(text), "مساء الخير", text)
        for text in ("صباح الخير", "صباح النور", "صباحكم", "صباح الورد", "صبحكم الله بالخير", "صباح"):
            self.assertEqual(self._group(text), "صباح الخير", text)

    def test_normal_words_are_not_greetings(self):
        for text in ("سلامتك", "مساعدة لو سمحتوا", "صباحا رحت", "مسافر بكرة"):
            self.assertIsNone(fixed_replies.match_index(text), text)


if __name__ == "__main__":
    unittest.main()
