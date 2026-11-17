import sqlite3
import unittest
from types import SimpleNamespace

from zina.db import SCHEMA
from zina.extra import AI_TOGGLE_PATTERN
from zina.roles import ROLE_POWER
from zina.command_locks import normalize_command
from zina.extra import parse_poll_payload
from zina.handlers import contains_link


class ZinaCoreTests(unittest.TestCase):
    def test_rank_hierarchy(self):
        self.assertGreater(ROLE_POWER["أساسي"], ROLE_POWER["منشئ أساسي"])
        self.assertGreater(ROLE_POWER["منشئ أساسي"], ROLE_POWER["منشئ"])
        self.assertGreater(ROLE_POWER["منشئ"], ROLE_POWER["مدير"])
        self.assertGreater(ROLE_POWER["مدير"], ROLE_POWER["مشرف"])
        self.assertGreater(ROLE_POWER["مشرف"], ROLE_POWER["مطور"])
        self.assertGreater(ROLE_POWER["مطور"], ROLE_POWER["مطور ثانوي"])

    def test_ai_toggle_commands(self):
        for command in (
            ".تشغيل الذكاء",
            ".ايقاف الذكاء",
            ".تشغيل الذكاء للكل",
            ".ايقاف الذكاء للكل",
            ".تشغيل الذكاء للجميع",
            ".ايقاف الذكاء للجميع",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(AI_TOGGLE_PATTERN.fullmatch(command))
        self.assertIsNone(AI_TOGGLE_PATTERN.fullmatch("تشغيل الذكاء"))
        self.assertIsNone(AI_TOGGLE_PATTERN.fullmatch(".تشغيل الذكاء لل الكل"))

    def test_command_lock_normalizes_telegram_mentions(self):
        self.assertEqual(normalize_command("/stats@ZeenaBot"), "/stats")
        self.assertEqual(normalize_command(".نكتة"), ".نكتة")
        self.assertEqual(normalize_command("  /settings@my_bot extra"), "/settings")
        self.assertEqual(normalize_command(""), "")

    def test_link_detection_in_text_and_hidden_entities(self):
        self.assertTrue(contains_link("visit https://example.com"))
        self.assertTrue(contains_link("open this", [SimpleNamespace(type="text_link")]))
        self.assertTrue(contains_link("t.me/example"))
        self.assertFalse(contains_link("رسالة عادية بدون رابط"))

    def test_poll_payload_validation(self):
        question, options = parse_poll_payload("سؤال؟ | نعم | لا")
        self.assertEqual(question, "سؤال؟")
        self.assertEqual(options, ["نعم", "لا"])
        with self.assertRaises(ValueError):
            parse_poll_payload("سؤال؟ | نعم")
        with self.assertRaises(ValueError):
            parse_poll_payload("| نعم | لا")

    def test_database_schema_initializes(self):
        connection = sqlite3.connect(":memory:")
        try:
            connection.executescript(SCHEMA)
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            for table in (
                "groups_cfg", "roles", "warns", "filters",
                "points", "stats", "audit", "votes", "command_locks", "ai_settings",
            ):
                self.assertIn(table, tables)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
