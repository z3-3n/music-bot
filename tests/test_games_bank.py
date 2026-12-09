import json
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite
from aiogram.exceptions import TelegramAPIError
from aiogram.methods import SendMessage

from zina.bank import (
    apply_points_in_transaction,
    record_message_activity,
    transfer_points_in_transaction,
)
from zina.db import SCHEMA
from zina.games import (
    GAME_ALIASES,
    GAME_PACK,
    SAFE_ENTERTAINMENT,
    ActiveGameFilter,
    format_game_prompt,
    game_answer_button,
    is_correct_answer,
    normalize_answer,
    start_game,
)


class SharedBankTransactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_message_count_and_points_share_one_idempotent_transaction(self):
        import zina.db as db_module

        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/activity.sqlite3"
            with patch.object(db_module, "DB_PATH", path):
                async with aiosqlite.connect(path) as connection:
                    await connection.executescript(SCHEMA)
                await record_message_activity(-100, 7, 123)
                await record_message_activity(-100, 7, 123)
                self.assertEqual(
                    await db_module.one("SELECT messages FROM stats WHERE chat_id=-100 AND user_id=7"),
                    (2,),
                )
                await record_message_activity(-200, 7, 456)
                self.assertEqual(
                    await db_module.one("SELECT points FROM points WHERE chat_id=0 AND user_id=7"),
                    (2,),
                )
                self.assertEqual(
                    await db_module.one("SELECT COUNT(*) FROM points_ledger WHERE tx_key='message:-100:123'"),
                    (1,),
                )

    async def test_reward_is_idempotent_and_ledger_matches_balance(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            first = await apply_points_in_transaction(db, -100, 7, 5, "فوز لعبة", "game:1:7")
            duplicate = await apply_points_in_transaction(db, -100, 7, 5, "فوز لعبة", "game:1:7")
            await db.commit()
            self.assertTrue(first)
            self.assertFalse(duplicate)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (7,))
            self.assertEqual((await cur.fetchone())[0], 5)
            cur = await db.execute("SELECT COUNT(*) FROM points_ledger WHERE tx_key=?", ("game:1:7",))
            self.assertEqual((await cur.fetchone())[0], 1)

    async def test_transfer_moves_points_once_between_two_members(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            await db.execute("INSERT INTO points(chat_id,user_id,points) VALUES(0,7,40)")
            first = await transfer_points_in_transaction(db, -100, 7, 8, 15, "transfer:test")
            duplicate = await transfer_points_in_transaction(db, -100, 7, 8, 15, "transfer:test")
            await db.commit()
            self.assertTrue(first)
            self.assertFalse(duplicate)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=0 AND user_id=7")
            self.assertEqual((await cur.fetchone())[0], 25)
            cur = await db.execute("SELECT points FROM points WHERE chat_id=0 AND user_id=8")
            self.assertEqual((await cur.fetchone())[0], 15)

    async def test_negative_adjustment_cannot_overdraw_balance(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.executescript(SCHEMA)
            await db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ValueError):
                await apply_points_in_transaction(db, -100, 7, -1, "خصم", "debit:1")
            await db.rollback()


class GameExpiryTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def message(answer):
        return SimpleNamespace(
            chat=SimpleNamespace(id=-10077, type="supergroup"),
            from_user=SimpleNamespace(id=77),
            answer=answer,
        )

    async def test_starting_a_new_game_expires_an_old_stale_session(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/games.sqlite3"
            async with aiosqlite.connect(db_path) as db:
                await db.executescript(SCHEMA)
                await db.execute(
                    "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at) "
                    "VALUES(-10077,'لغز','قديم','جواب',1,5,?)",
                    (time.time() - 1,),
                )
                await db.commit()
            answer = AsyncMock()
            with patch("zina.games.DB_PATH", db_path):
                await start_game(self.message(answer), "لغز")
            answer.assert_awaited_once()
            async with aiosqlite.connect(db_path) as db:
                rows = await (await db.execute(
                    "SELECT status FROM game_sessions WHERE chat_id=-10077 ORDER BY id"
                )).fetchall()
            self.assertEqual([row[0] for row in rows], ["expired", "active"])

    async def test_failed_game_announcement_cancels_the_active_session(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/games.sqlite3"
            async with aiosqlite.connect(db_path) as db:
                await db.executescript(SCHEMA)
            error = TelegramAPIError(SendMessage(chat_id=-10077, text="game"), "send failed")
            answer = AsyncMock(side_effect=error)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.logging.exception"),
            ):
                await start_game(self.message(answer), "لغز")
            answer.assert_awaited_once()
            async with aiosqlite.connect(db_path) as db:
                rows = await (await db.execute(
                    "SELECT status FROM game_sessions WHERE chat_id=-10077"
                )).fetchall()
            self.assertEqual([row[0] for row in rows], ["cancelled"])


    async def test_general_question_uses_four_choice_buttons_and_stores_the_answer(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-buttons.sqlite3"
            async with aiosqlite.connect(db_path) as db:
                await db.executescript(SCHEMA)
            send = AsyncMock(return_value=SimpleNamespace(message_id=321))
            message = self.message(send)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
                patch("zina.games.random.choice", return_value=(
                    "ما الغاز الذي تحتاجه النباتات في البناء الضوئي؟", "ثاني أكسيد الكربون"
                )),
                patch("zina.games.random.shuffle", side_effect=lambda options: None),
            ):
                await start_game(message, "سؤال")
            send.assert_awaited_once()
            self.assertIn("اختر الإجابة من الأزرار", send.await_args.args[0])
            markup = send.await_args.kwargs["reply_markup"]
            buttons = [button for row in markup.inline_keyboard for button in row]
            self.assertEqual([button.text for button in buttons], [
                "ثاني أكسيد الكربون", "الأكسجين", "النيتروجين", "الهيدروجين"
            ])
            self.assertEqual(
                [button.callback_data for button in buttons],
                ["gameanswer:1:0", "gameanswer:1:1", "gameanswer:1:2", "gameanswer:1:3"],
            )
            async with aiosqlite.connect(db_path) as db:
                row = await (await db.execute(
                    "SELECT answer,options_json,message_id FROM game_sessions WHERE id=1"
                )).fetchone()
            self.assertEqual(row[0], "ثاني أكسيد الكربون")
            self.assertEqual(json.loads(row[1]), [button.text for button in buttons])
            self.assertEqual(row[2], 321)

    async def _create_general_button_game(self, db_path):
        async with aiosqlite.connect(db_path) as db:
            await db.executescript(SCHEMA)
            await db.execute(
                "INSERT INTO game_sessions(chat_id,game_name,question,answer,created_by,reward,expires_at,"
                "options_json,message_id) VALUES(-10077,'عامة','سؤال؟','ثاني أكسيد الكربون',77,5,?,?,321)",
                (time.time() + 60, json.dumps([
                    "ثاني أكسيد الكربون", "الأكسجين", "النيتروجين", "الهيدروجين"
                ], ensure_ascii=False)),
            )
            await db.commit()

    @staticmethod
    def _game_callback(option_id):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-10077, type="supergroup"),
            message_id=321,
            edit_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
            answer=AsyncMock(),
        )
        return SimpleNamespace(
            data=f"gameanswer:1:{option_id}",
            message=message,
            from_user=SimpleNamespace(id=88, is_bot=False, full_name="المجيب"),
            answer=AsyncMock(),
        )

    async def test_general_button_wrong_answer_reveals_correct_option(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-wrong.sqlite3"
            await self._create_general_button_game(db_path)
            query = self._game_callback(1)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
            ):
                await game_answer_button(query)
            query.message.edit_reply_markup.assert_awaited_once_with(reply_markup=None)
            query.message.answer.assert_awaited_once_with(
                "خطأ ياتنح روح قوي معلوماتك اكثر وارجع تعال عندي اسأل😏😜\n"
                "الإجابة الصحيحة هي: <b>ثاني أكسيد الكربون</b>"
            )
            async with aiosqlite.connect(db_path) as db:
                row = await (await db.execute(
                    "SELECT status,winner_id FROM game_sessions WHERE id=1"
                )).fetchone()
            self.assertEqual(row, ("completed", None))

    async def test_general_button_correct_answer_awards_group_bank_points(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-correct.sqlite3"
            await self._create_general_button_game(db_path)
            query = self._game_callback(0)
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
            ):
                await game_answer_button(query)
            query.message.edit_text.assert_awaited_once_with(
                "✅ صحيح! أضيفت 5 نقاط إلى بنكك.", reply_markup=None
            )
            async with aiosqlite.connect(db_path) as db:
                points = await (await db.execute(
                    "SELECT points FROM points WHERE chat_id=0 AND user_id=88"
                )).fetchone()
            self.assertEqual(points, (5,))

    async def test_text_answer_handler_does_not_consume_button_game_answers(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/general-filter.sqlite3"
            await self._create_general_button_game(db_path)
            message = SimpleNamespace(
                text="ثاني أكسيد الكربون",
                chat=SimpleNamespace(id=-10077, type="supergroup"),
                from_user=SimpleNamespace(id=88, is_bot=False),
            )
            with (
                patch("zina.games.DB_PATH", db_path),
                patch("zina.games.is_feature_enabled", new=AsyncMock(return_value=True)),
            ):
                self.assertFalse(await ActiveGameFilter()(message))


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


class XOAITests(unittest.IsolatedAsyncioTestCase):
    def test_ai_wins_blocks_and_never_loses_when_perfect(self):
        import random

        from zina import games
        rng = random.Random(1)
        self.assertEqual(games.xo_ai_move("OO-XX----", "O", rng), 2)   # يكسب
        self.assertEqual(games.xo_ai_move("XX-O-----", "O", rng), 2)   # يسد
        with patch.object(games, "XO_AI_MISTAKE", 0):
            def human_turns(board):  # كل حركات الإنسان الممكنة
                if games.xo_winner(board) or "-" not in board:
                    return [board]
                out = []
                for i, cell in enumerate(board):
                    if cell == "-":
                        after = board[:i] + "X" + board[i + 1:]
                        if games.xo_winner(after) or "-" not in after:
                            out.append(after)
                            continue
                        j = games.xo_ai_move(after, "O", rng)
                        out.extend(human_turns(after[:j] + "O" + after[j + 1:]))
                return out
            self.assertNotIn("X", {games.xo_winner(b) for b in human_turns("---------")})

    def test_mode_choice_buttons(self):
        from zina.games import xo_keyboard
        data = [b.callback_data for row in xo_keyboard(5, "---------", "waiting", None, None).inline_keyboard for b in row]
        self.assertEqual(data, ["xo:j:5", "xo:ai:5"])

    async def test_ai_game_flow(self):
        from zina import db, games
        with tempfile.TemporaryDirectory() as tmp, patch.object(db, "DB_PATH", f"{tmp}/x.db"):
            await db.init_db()
            game_id = (await db.execute(
                "INSERT INTO xo_games(chat_id,message_id,board,status) VALUES(-1,9,'---------','waiting')"
            )).lastrowid

            def query(data, uid=7):
                return SimpleNamespace(
                    data=data, from_user=SimpleNamespace(id=uid), answer=AsyncMock(),
                    message=SimpleNamespace(chat=SimpleNamespace(id=-1), message_id=9, edit_text=AsyncMock()),
                )
            q = query(f"xo:ai:{game_id}")
            await games.xo_callback(q)
            row = await db.one("SELECT player_x,player_o,status,turn_user_id FROM xo_games WHERE id=?", (game_id,))
            self.assertEqual(row, (7, games.XO_AI, "active", 7))
            self.assertIn("🤖 زينا", q.message.edit_text.await_args.args[0])
            other = query(f"xo:m:{game_id}:0", uid=8)
            await games.xo_callback(other)
            self.assertIn("ليس دورك", other.answer.await_args.args[0])
            await games.xo_callback(query(f"xo:m:{game_id}:4"))
            board, turn = await db.one("SELECT board,turn_user_id FROM xo_games WHERE id=?", (game_id,))
            self.assertEqual(board[4], "X")
            self.assertEqual(board.count("O"), 1)   # الذكاء رد على طول
            self.assertEqual(turn, 7)

    async def test_stale_game_is_replaced(self):
        from zina import db, games
        with tempfile.TemporaryDirectory() as tmp, patch.object(db, "DB_PATH", f"{tmp}/x.db"):
            await db.init_db()
            await db.execute("INSERT INTO xo_games(chat_id,message_id,status,player_x,player_o,turn_user_id,created_at) "
                             "VALUES(-1,9,'active',7,-1,7,datetime('now','-1 hour'))")
            message = SimpleNamespace(chat=SimpleNamespace(id=-1, type="supergroup"), reply=AsyncMock(),
                                      answer=AsyncMock(return_value=SimpleNamespace(message_id=10)))
            await games.start_xo_game(message)
            message.reply.assert_not_awaited()
            self.assertEqual((await db.one("SELECT COUNT(*) FROM xo_games WHERE status='waiting'"))[0], 1)


if __name__ == "__main__":
    unittest.main()
