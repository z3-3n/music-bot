import sqlite3
import unittest
from itertools import pairwise

from zina.db import SCHEMA
from zina.developers import (
    DEV_ROLE_NAMES,
    DEV_ROLE_POWER,
    can_manage_dev_role,
    developer_power,
    normalize_dev_role,
)


class DeveloperRoleTests(unittest.TestCase):
    def test_all_global_team_roles_are_ordered(self):
        self.assertEqual(len(DEV_ROLE_NAMES), 15)
        for higher, lower in pairwise(DEV_ROLE_NAMES):
            with self.subTest(higher=higher, lower=lower):
                self.assertGreater(DEV_ROLE_POWER[higher], DEV_ROLE_POWER[lower])

    def test_global_developer_ranks_are_separate_and_have_no_group_power(self):
        self.assertEqual(developer_power(555, "مطور"), DEV_ROLE_POWER["مطور"])
        self.assertEqual(developer_power(555, None), 0)

    def test_role_normalization(self):
        self.assertEqual(normalize_dev_role("منشئ اساسي"), "منشئ أساسي")
        self.assertEqual(normalize_dev_role("vip"), "VIP")
        self.assertEqual(normalize_dev_role("مسؤول صيانة"), "مسؤول صيانة")
        self.assertIsNone(normalize_dev_role("مالك المجموعة"))

    def test_higher_role_can_manage_only_lower_roles(self):
        self.assertTrue(can_manage_dev_role(DEV_ROLE_POWER["منشئ"], DEV_ROLE_POWER["مطور"]))
        self.assertFalse(can_manage_dev_role(DEV_ROLE_POWER["مطور"], DEV_ROLE_POWER["منشئ"]))
        self.assertFalse(can_manage_dev_role(DEV_ROLE_POWER["مطور"], DEV_ROLE_POWER["مطور"]))
        self.assertFalse(
            can_manage_dev_role(
                DEV_ROLE_POWER["منشئ"],
                DEV_ROLE_POWER["عضو الفريق"],
                "منشئ",
            )
        )
        self.assertTrue(
            can_manage_dev_role(
                DEV_ROLE_POWER["منشئ"],
                DEV_ROLE_POWER["عضو الفريق"],
                "مطور",
            )
        )

    def test_developer_team_and_audit_tables_are_persistent_schema(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            tables = {
                row[0]
                for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            self.assertIn("developer_team", tables)
            self.assertIn("developer_audit", tables)
            columns = {
                row[1] for row in db.execute("PRAGMA table_info(developer_audit)")
            }
            self.assertTrue({"actor", "target", "action", "old_role", "new_role"}.issubset(columns))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
