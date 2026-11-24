import sqlite3
import unittest

import aiosqlite

from zina.bank import apply_points_in_transaction, transfer_points_in_transaction
from zina.db import SCHEMA
from zina.games import (
    GAME_ALIASES,
    GAME_PACK,
    SAFE_ENTERTAINMENT,
    format_game_prompt,
    is_correct_answer,
    normalize_answer,
)


class SharedBankTransactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_reward_is_idempotent_and_ledger_matches_balance(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            first = await apply_points_in_transaction(db, -100, 7, 5, "فوز لعبة", "game:1:7")
            duplicate = await apply_points_in_transaction(db, -100, 7, 5, "فوز لعبة", "game:1:7")
            await db.commit()
            self.assertTrue(first)
            self.assertFalse(duplicate)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=? AND user_id=?", (-100, 7))
            self.assertEqual((await cur.fetchone())[0], 5)
            cur = await db.execute("SELECT COUNT(*) FROM points_ledger WHERE tx_key=?", ("game:1:7",))
            self.assertEqual((await cur.fetchone())[0], 1)

    async def test_transfer_moves_points_once_between_two_members(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            await db.execute("INSERT INTO points(chat_id,user_id,points) VALUES(-100,7,40)")
            first = await transfer_points_in_transaction(db, -100, 7, 8, 15, "transfer:test")
            duplicate = await transfer_points_in_transaction(db, -100, 7, 8, 15, "transfer:test")
            await db.commit()
            self.assertTrue(first)
            self.assertFalse(duplicate)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=-100 AND user_id=7")
            self.assertEqual((await cur.fetchone())[0], 25)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=-100 AND user_id=8")
            self.assertEqual((await cur.fetchone())[0], 15)

    async def test_negative_adjustment_cannot_overdraw_balance(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ValueError):
                await apply_points_in_transaction(db, -100, 7, -1, "خصم", "debit:1")
            await db.rollback()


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
        self.assertTrue(is_correct_answer("المريخ", "عطارد|الزهرة|المريخ"))
        self.assertFalse(is_correct_answer("الأرض", "عطارد|الزهرة|المريخ"))

    def test_game_prompt_uses_real_line_breaks_and_escapes_html(self):
        prompt = format_game_prompt("لغز<&", "سؤال <اختبار>", 5, "3 دقائق")
        self.assertIn("\n", prompt)
        self.assertNotIn("\\n", prompt)
        self.assertIn("&lt;اختبار&gt;", prompt)

    def test_safe_entertainment_commands_are_registered(self):
        self.assertTrue({".روليت", ".أحكام", ".عقاب", ".كت تويت", ".زووم"}.issubset(SAFE_ENTERTAINMENT))
        self.assertTrue(all(SAFE_ENTERTAINMENT.values()))

    def test_initial_game_catalog_and_aliases(self):
        self.assertGreaterEqual(len(GAME_PACK), 10)
        self.assertEqual(GAME_ALIASES["حزورة"], "لغز")
        self.assertEqual(GAME_ALIASES["معاني"], "إنجليزي")
        self.assertEqual(GAME_ALIASES["بات"], "الأسرع")
        self.assertIn("المختلف", GAME_PACK)
        self.assertIn("الأسرع", GAME_PACK)
        self.assertIn("ترتيب", GAME_PACK)


class XOGameTests(unittest.TestCase):
    def test_winner_detection_all_directions(self):
        from zina.games import XO_COMMAND_PATTERN, xo_winner
        self.assertIsNotNone(XO_COMMAND_PATTERN.fullmatch(".اكس او"))
        self.assertIsNotNone(XO_COMMAND_PATTERN.fullmatch("اكس او"))
        self.assertEqual(xo_winner("XXX------"), "X")
        self.assertEqual(xo_winner("O---O---O"), "O")
        self.assertEqual(xo_winner("X---X---X"), "X")
        self.assertEqual(xo_winner("X-O-X-O--"), None)

    def test_xo_game_table_is_persistent(self):
        import sqlite3

        from zina.db import SCHEMA
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            columns = {row[1] for row in db.execute("PRAGMA table_info(xo_games)")}
            self.assertTrue({"chat_id", "message_id", "board", "status", "player_x", "player_o", "turn_user_id"}.issubset(columns))
            indexes = {row[1] for row in db.execute("PRAGMA index_list(xo_games)")}
            self.assertIn("idx_one_open_xo_game_per_group", indexes)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
