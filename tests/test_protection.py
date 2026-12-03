import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import RestrictChatMember

from zina.protection import apply_protection_punishment


class ProtectionPunishmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_telegram_admin_rejection_is_logged_as_a_skip_not_an_error_traceback(self):
        bot = SimpleNamespace(
            restrict_chat_member=AsyncMock(
                side_effect=TelegramBadRequest(
                    method=RestrictChatMember(chat_id=-10055, user_id=77, permissions={}),
                    message="Bad Request: user is an administrator of the chat",
                )
            )
        )
        with (
            patch("zina.protection.one", new=AsyncMock(return_value=None)),
            self.assertLogs("zina.protection", level="DEBUG") as captured,
        ):
            await apply_protection_punishment(bot, -10055, 77)
        self.assertIn("Skipped restrict protection punishment", captured.output[0])
        bot.restrict_chat_member.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
