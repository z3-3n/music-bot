import importlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite


class StartupSmokeTests(unittest.IsolatedAsyncioTestCase):
    def test_dotenv_fills_blank_host_token_without_exposing_it(self):
        from main import load_runtime_environment

        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("BOT_TOKEN=test-token-only", encoding="utf-8")
            with patch.dict(os.environ, {"BOT_TOKEN": ""}):
                load_runtime_environment(env_file)
                self.assertEqual(os.environ["BOT_TOKEN"], "test-token-only")

    def test_nonempty_host_token_takes_precedence_over_dotenv(self):
        from main import load_runtime_environment

        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("BOT_TOKEN=dotenv-token", encoding="utf-8")
            with patch.dict(os.environ, {"BOT_TOKEN": "host-token"}):
                load_runtime_environment(env_file)
                self.assertEqual(os.environ["BOT_TOKEN"], "host-token")

    def test_main_and_all_registered_routers_import(self):
        module = importlib.import_module("main")
        self.assertTrue(callable(module.main))

    async def test_temporary_telegram_dns_failure_does_not_abort_startup_command_sync(self):
        from aiogram.exceptions import TelegramNetworkError
        from aiogram.methods import GetMe

        module = importlib.import_module("main")
        bot = SimpleNamespace(
            set_my_commands=AsyncMock(
                side_effect=TelegramNetworkError(method=GetMe(), message="temporary DNS failure")
            )
        )
        with self.assertLogs("main", level="WARNING") as logs:
            await module._set_bot_commands(bot)
        bot.set_my_commands.assert_awaited_once()
        self.assertIn("continuing startup", logs.output[0])

    async def test_polling_retries_after_temporary_telegram_dns_failure(self):
        from aiogram.exceptions import TelegramNetworkError
        from aiogram.methods import GetMe

        module = importlib.import_module("main")
        polling = AsyncMock(
            side_effect=[
                TelegramNetworkError(method=GetMe(), message="temporary DNS failure"),
                None,
            ]
        )
        dispatcher = SimpleNamespace(
            start_polling=polling,
            resolve_used_update_types=lambda: ["message"],
        )
        with (
            self.assertLogs("main", level="WARNING") as logs,
            patch("main.asyncio.sleep", new=AsyncMock()) as sleep,
        ):
            await module._run_polling_with_retry(dispatcher, object())
        self.assertEqual(polling.await_count, 2)
        self.assertEqual(polling.await_args.kwargs["close_bot_session"], False)
        sleep.assert_awaited_once_with(module.POLLING_RETRY_DELAY_SECONDS)
        self.assertIn("retrying", logs.output[0])


class DatabaseMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_group_points_are_merged_into_global_balances_once(self):
        from zina import db

        with tempfile.TemporaryDirectory() as directory:
            database_path = str(Path(directory) / "legacy-points.sqlite3")
            async with aiosqlite.connect(database_path) as connection:
                await connection.execute(
                    "CREATE TABLE points(chat_id INTEGER,user_id INTEGER,points INTEGER,"
                    "PRIMARY KEY(chat_id,user_id))"
                )
                await connection.executemany(
                    "INSERT INTO points(chat_id,user_id,points) VALUES(?,?,?)",
                    [(-100, 7, 12), (-200, 7, 8), (-100, 9, 5)],
                )
                await connection.commit()
            with patch("zina.db.DB_PATH", database_path):
                await db.init_db()
                await db.init_db()
                rows = await db.all_rows("SELECT chat_id,user_id,points FROM points ORDER BY user_id")
            self.assertEqual(rows, [(0, 7, 20), (0, 9, 5)])

    async def test_existing_user_directory_gets_display_name_column(self):
        from zina import db

        with tempfile.TemporaryDirectory() as directory:
            database_path = str(Path(directory) / "legacy.sqlite3")
            async with aiosqlite.connect(database_path) as connection:
                await connection.execute(
                    "CREATE TABLE user_group_directory("
                    "chat_id INTEGER NOT NULL,user_id INTEGER NOT NULL,username TEXT,"
                    "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(chat_id,user_id))"
                )
                await connection.commit()
            with patch("zina.db.DB_PATH", database_path):
                await db.init_db()
                async with aiosqlite.connect(database_path) as connection:
                    cursor = await connection.execute("PRAGMA table_info(user_group_directory)")
                    columns = {row[1] for row in await cursor.fetchall()}
            self.assertIn("display_name", columns)


if __name__ == "__main__":
    unittest.main()
