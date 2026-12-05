import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import group_controls


class GroupControlCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_general_group_replies_are_on_by_default_but_respect_saved_off(self):
        from zina.handlers import FEATURE_PANEL_SETTINGS

        with patch("zina.group_controls.one", new=AsyncMock(return_value=None)):
            self.assertTrue(await group_controls.is_feature_enabled(-10055, "group_replies"))
        with patch("zina.group_controls.one", new=AsyncMock(return_value=(0,))):     # قروب عطّلها بنفسه
            self.assertFalse(await group_controls.is_feature_enabled(-10055, "group_replies"))
        self.assertTrue(group_controls.FEATURE_DEFAULTS["group_replies"])
        self.assertTrue({key: default for key, _label, default in FEATURE_PANEL_SETTINGS}["group_replies"])

    async def test_every_undotted_feature_command_saves_its_group_setting(self):
        with (
            patch("zina.group_controls._authorized", new=AsyncMock(return_value=True)),
            patch("zina.group_controls.set_feature_enabled", new=AsyncMock()) as save,
            patch("zina.group_controls.execute", new=AsyncMock()) as execute,
        ):
            for command, (feature, enabled) in group_controls.TEXT_CONTROLS.items():
                message = SimpleNamespace(
                    text=command,
                    chat=SimpleNamespace(id=-10055, type="supergroup"),
                    from_user=SimpleNamespace(id=55),
                    reply=AsyncMock(),
                )
                await group_controls.group_control_command(message)
                save.assert_awaited_with(-10055, feature, enabled, 55)
                buttons = [
                    button
                    for row in message.reply.await_args.kwargs["reply_markup"].inline_keyboard
                    for button in row
                ]
                values = {button.callback_data for button in buttons}
                action_row = message.reply.await_args.kwargs["reply_markup"].inline_keyboard[0]
                self.assertEqual(action_row[0].callback_data, f"gctl:-10055:{feature}:55:1")
                self.assertEqual(action_row[1].callback_data, f"gctl:-10055:{feature}:55:0")
                self.assertTrue("مفعّل" in action_row[0].text or "تفعيل" in action_row[0].text)
                self.assertTrue("معطّل" in action_row[1].text or "تعطيل" in action_row[1].text)
                self.assertEqual(
                    values,
                    {f"gctl:-10055:{feature}:55:0", f"gctl:-10055:{feature}:55:1"},
                )
                self.assertTrue(sum("✅" in button.text for button in buttons) == 1)
                message.reply.reset_mock()
            self.assertEqual(save.await_count, len(group_controls.TEXT_CONTROLS))
            self.assertEqual(
                execute.await_count,
                sum(feature == "anti_links" for feature, _enabled in group_controls.TEXT_CONTROLS.values()),
            )

    async def test_every_content_command_persists_and_invalidates_its_content_type(self):
        with (
            patch("zina.group_controls._authorized", new=AsyncMock(return_value=True)),
            patch("zina.group_controls.execute", new=AsyncMock()) as execute,
            patch("zina.group_controls.invalidate_content_lock_cache") as invalidate,
        ):
            for command, (content_type, enabled) in group_controls.CONTENT_CONTROL_COMMANDS.items():
                message = SimpleNamespace(
                    text=command,
                    chat=SimpleNamespace(id=-10055, type="supergroup"),
                    from_user=SimpleNamespace(id=55),
                    reply=AsyncMock(),
                )
                await group_controls.content_lock_command(message)
                self.assertEqual(
                    execute.await_args.args[1],
                    (-10055, content_type, int(enabled), 55),
                )
                self.assertIn(
                    "قفل" if enabled else "فتح",
                    message.reply.await_args.args[0],
                )
            self.assertEqual(execute.await_count, len(group_controls.CONTENT_CONTROL_COMMANDS))
            self.assertEqual(invalidate.call_count, len(group_controls.CONTENT_CONTROL_COMMANDS))

    async def test_group_owner_cannot_use_another_users_control_button(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="supergroup"),
                edit_reply_markup=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=99),
            bot=SimpleNamespace(),
            data="gctl:-10055:games_enabled:55:0",
            answer=AsyncMock(),
        )
        with patch("zina.group_controls.set_feature_enabled", new=AsyncMock()) as save:
            await group_controls.group_control_callback(query)
        save.assert_not_awaited()
        query.answer.assert_awaited_once_with(
            "هذا الزر لا يخصك أو لا يخص هذه المجموعة.", show_alert=True
        )

    async def test_inline_feature_button_saves_state_for_its_own_group(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="supergroup"),
                edit_reply_markup=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="gctl:-10055:games_enabled:55:0",
            answer=AsyncMock(),
        )
        with (
            patch("zina.group_controls.power", new=AsyncMock(return_value=300)),
            patch("zina.group_controls.set_feature_enabled", new=AsyncMock()) as save,
        ):
            await group_controls.group_control_callback(query)
        save.assert_awaited_once_with(-10055, "games_enabled", False, 55)
        query.message.edit_reply_markup.assert_awaited_once()
        query.answer.assert_awaited_once_with("تم التعطيل مع حفظ بقية إعداداتك.")


if __name__ == "__main__":
    unittest.main()
