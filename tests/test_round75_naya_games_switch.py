"""R75: «تفعيل/تعطيل العاب نايا» — مفتاح بميزات المجموعة لكل فعاليات نايا وألعابها."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import User
from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness

from zina import group_controls, handlers
from zina.command_locks import KNOWN_COMMANDS
from zina.social.events import core
from zina.social.events import router as ev_router


class SwitchTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")

    async def test_commands_toggle_flag(self):
        self.assertTrue(await group_controls.is_feature_enabled(GROUP.id, "naya_games"))      # مفعّل افتراضياً
        await self.say(self.owner, "تعطيل العاب نايا")
        self.assertFalse(await group_controls.is_feature_enabled(GROUP.id, "naya_games"))
        self.assertTrue(any("تعطيل العاب نايا" in r for r in self.replies()), self.replies())
        self.assertEqual(await ev_router._start(self.bot, GROUP.id, OWNER_ID, "proverb"), ev_router.GAMES_OFF)
        await self.say(self.owner, "تشغيل ألعاب نايا")
        self.assertTrue(await group_controls.is_feature_enabled(GROUP.id, "naya_games"))

    async def test_member_cannot_toggle(self):
        await self.say(self.member(), "تعطيل العاب نايا")
        self.assertTrue(await group_controls.is_feature_enabled(GROUP.id, "naya_games"))

    async def test_disabling_ends_running_event(self):
        ev = SimpleNamespace(kind="proverb", stage="done", card_id=0, data={})
        with patch.object(core, "running", return_value=ev), patch.object(core, "cancel", return_value=True) as cancel, \
             patch.object(core, "edit", new=AsyncMock()) as edit:
            await self.say(self.owner, "ايقاف فعاليات نايا")
        cancel.assert_called_once_with(GROUP.id)
        edit.assert_awaited_once()
        self.assertTrue(any("انتهت الفعالية" in r for r in self.replies()), self.replies())


class WiringTests(unittest.TestCase):
    def test_panel_and_commands(self):
        self.assertIn(("naya_games", "ألعاب نايا", True), handlers.FEATURE_PANEL_SETTINGS)
        self.assertEqual(group_controls.FEATURE_LABELS["naya_games"], "ألعاب نايا")
        for command, (feature, _on) in group_controls.TEXT_CONTROLS.items():
            if feature == "naya_games":
                self.assertIn(command, KNOWN_COMMANDS)
        self.assertEqual(group_controls.TEXT_CONTROLS["تعطيل العاب نايا"], ("naya_games", False))
        self.assertEqual(group_controls.TEXT_CONTROLS["تفعيل العاب نايا"], ("naya_games", True))


if __name__ == "__main__":
    unittest.main()
