"""الردود العامة الثابتة لزينا (بداية الرسالة فقط، بدون ذكاء)."""
import unittest

from zina import fixed_replies as F


class FixedRepliesTests(unittest.TestCase):
    def setUp(self):
        F._LAST_SENT.clear()

    def test_matches_only_at_start_and_whole_words(self):
        self.assertIsNotNone(F.match_index("السلام عليكم ورحمة الله"))
        self.assertIsNotNone(F.match_index("سلااام"))
        self.assertIsNotNone(F.match_index("زينا صباح الخير"))
        self.assertIsNotNone(F.match_index("مَسَاءُ الخَيْر"))
        self.assertIsNone(F.match_index("سلامات"))
        self.assertIsNone(F.match_index("قلت سلام"))
        self.assertIsNone(F.match_index(".سلام"))
        self.assertIsNone(F.match_index("بايك"))

    def test_name_only(self):
        self.assertTrue(F.is_name_only("يا زينا"))
        self.assertTrue(F.is_name_only("زينا!"))
        self.assertFalse(F.is_name_only("زيناتي"))
        self.assertFalse(F.is_name_only("زينا سلام"))

    def test_same_member_gets_the_same_reply_once_a_minute(self):
        self.assertIsNotNone(F.pick_reply(1, 2, "سلام", now=100.0))
        self.assertIsNone(F.pick_reply(1, 2, "السلام عليكم", now=130.0))
        self.assertIsNotNone(F.pick_reply(1, 3, "سلام", now=130.0))      # عضو ثاني
        self.assertIsNotNone(F.pick_reply(1, 2, "صباح الخير", now=130.0))  # رد مختلف
        self.assertIsNotNone(F.pick_reply(1, 2, "سلام", now=161.0))

    def test_every_trigger_has_a_reply(self):
        for triggers, replies in F.FIXED_REPLIES:
            self.assertTrue(replies)
            for trigger in triggers:
                self.assertIsNotNone(F.match_index(trigger), trigger)


if __name__ == "__main__":
    unittest.main()
