import sqlite3
import unittest

from zina.db import SCHEMA
from zina.games import normalize_answer, GAME_PACK, GAME_ALIASES


class SharedBankAndGamesTests(unittest.TestCase):
    def test_shared_bank_ledger_schema(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("points", tables)
            self.assertIn("points_ledger", tables)
            columns = {r[1] for r in db.execute("PRAGMA table_info(points_ledger)")}
            self.assertTrue({"chat_id", "user_id", "delta", "reason", "tx_key"}.issubset(columns))
        finally:
            db.close()

    def test_game_sessions_are_isolated_by_group_and_one_active_per_group(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                "VALUES(1,'لغز','سؤال','جواب',2,5,9999999999)"
            )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                    "VALUES(1,'رياضيات','سؤال آخر','جواب',3,5,9999999999)"
                )
            db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                "VALUES(2,'لغز','سؤال','جواب',2,5,9999999999)"
            )
        finally:
            db.close()

    def test_arabic_answer_normalization(self):
        self.assertEqual(normalize_answer("  إِجابة   صحيحة "), normalize_answer("اجابة صحيحة"))
        self.assertEqual(normalize_answer("على"), normalize_answer("علي"))

    def test_initial_game_catalog_and_aliases(self):
        self.assertGreaterEqual(len(GAME_PACK), 10)
        self.assertEqual(GAME_ALIASES["حزورة"], "لغز")
        self.assertEqual(GAME_ALIASES["معاني"], "إنجليزي")


if __name__ == "__main__":
    unittest.main()
