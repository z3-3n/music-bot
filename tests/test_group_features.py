import unittest

from zina.handlers import TAG_ALL_PATTERN, TAG_CALL_PATTERN, TAG_ROLE_PATTERN
from zina.profile_commands import BIO_REPLY_PATTERN


class GroupFeaturePatternTests(unittest.TestCase):
    def test_everyone_tag_forms(self):
        self.assertIsNotNone(TAG_ALL_PATTERN.fullmatch(".تاك للكل مرحباً بالجميع"))
        self.assertEqual(TAG_ALL_PATTERN.fullmatch(".@all أهلاً").group(1), "أهلاً")
        self.assertIsNotNone(TAG_CALL_PATTERN.fullmatch(".نداء"))

    def test_role_tag_forms(self):
        for command in (
            ".تاك للمشرفين", ".تاك للمالكين", ".تاك للاساسيين",
            ".تاك للمنشئين", ".تاك للمدراء", ".تاك للمميزين",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(TAG_ROLE_PATTERN.fullmatch(command))

    def test_bio_reply_forms(self):
        self.assertIsNotNone(BIO_REPLY_PATTERN.fullmatch(".بايو بالرد"))
        self.assertIsNotNone(BIO_REPLY_PATTERN.fullmatch(".نبذته بالرد"))
        self.assertIsNone(BIO_REPLY_PATTERN.fullmatch(".نبذتي"))


if __name__ == "__main__":
    unittest.main()
