import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina.roles import _MEMBER_STATUS_CACHE, ROLE_POWER, has_bot_role, power


class EffectiveRolePowerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _MEMBER_STATUS_CACHE.clear()

    async def test_any_assigned_zeena_rank_is_detected_as_protected(self):
        with patch("zina.roles.get_role", new=AsyncMock(return_value="مميز")):
            self.assertTrue(await has_bot_role(-1001, 55))
        with patch("zina.roles.get_role", new=AsyncMock(return_value=None)):
            self.assertFalse(await has_bot_role(-1001, 55))

    async def test_higher_custom_role_applies_to_telegram_administrator(self):
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator"))
        )
        with (
            patch("zina.roles.OWNER_IDS", set()),
            patch("zina.roles.get_role", new=AsyncMock(return_value="مالك اساسي")),
        ):
            self.assertEqual(await power(bot, -1001, 55), ROLE_POWER["مالك اساسي"])

    async def test_lower_custom_role_does_not_downgrade_telegram_creator(self):
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="creator"))
        )
        with (
            patch("zina.roles.OWNER_IDS", set()),
            patch("zina.roles.get_role", new=AsyncMock(return_value="مدير")),
        ):
            self.assertEqual(await power(bot, -1001, 55), ROLE_POWER["مالك المجموعة"])


if __name__ == "__main__":
    unittest.main()
