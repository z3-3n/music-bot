import sqlite3
import unittest

from zina.developer_alerts import _link_target
from zina.db import SCHEMA


class DeveloperAlertTests(unittest.TestCase):
    def test_public_destination_link_parsing(self):
        self.assertEqual(_link_target("@zeena_alerts"), "@zeena_alerts")
        self.assertEqual(_link_target("https://t.me/zeena_alerts"), "@zeena_alerts")
        self.assertEqual(_link_target("t.me/zeena_alerts"), "@zeena_alerts")
        self.assertIsNone(_link_target("https://t.me/+privateInvite"))
        self.assertIsNone(_link_target("not-a-link"))

    def test_alert_destination_schema_is_persistent(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            columns = {
                row[1] for row in db.execute(
                    "PRAGMA table_info(developer_alert_destinations)"
                )
            }
            self.assertTrue(
                {"scope", "source_chat_id", "target_chat_id", "target_title", "target_username"}
                .issubset(columns)
            )
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
