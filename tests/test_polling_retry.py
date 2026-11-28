import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetMe


class PollingRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_dns_failure_retries_and_reuses_open_bot_session(self):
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
        self.assertFalse(polling.await_args.kwargs["close_bot_session"])
        sleep.assert_awaited_once_with(module.POLLING_RETRY_DELAY_SECONDS)
        self.assertIn("retrying", logs.output[0])


if __name__ == "__main__":
    unittest.main()
