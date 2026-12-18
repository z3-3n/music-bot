import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import group_controls


class GroupControlCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_general_group_replies_are_off_by_default_but_respect_saved_on(self):
        # المرحلة 1 (R67 منع الإزعاج): الافتراضي مقفل، والقروب اللي يفعّلها بنفسه تشتغل له
        from zina.handlers import FEATURE_PANEL_SETTINGS

        with patch("zina.group_controls.one", new=AsyncMock(return_value=None)):
            self.assertFalse(await group_controls.is_feature_enabled(-10055, "group_replies"))
        with patch("zina.group_controls.one", new=AsyncMock(return_value=(1,))):     # قروب فعّلها بنفسه
            self.assertTrue(await group_controls.is_feature_enabled(-10055, "group_replies"))
        self.assertFalse(group_controls.FEATURE_DEFAULTS["group_replies"])
        self.assertFalse({key: default for key, _label, default in FEATURE_PANEL_SETTINGS}["group_replies"])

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
                # ينفّذ ويأكد بس: بدون زرّين تفعيل/تعطيل تحت الرد
                self.assertNotIn("reply_markup", message.reply.await_args.kwargs)
                # تأكيد قصير يكرر الأمر نفسه («✅ تم تفعيل سب المكالمات») بدون شرح طريقة العمل
                reply = message.reply.await_args.args[0]
                self.assertTrue(reply.startswith(("✅ تم " if enabled else "⛔ تم ") + command), reply)
                self.assertNotIn("Groq", reply)
                self.assertNotIn("بتدخل أي مكالمة", reply)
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


class PersonalReplyToggleTests(unittest.IsolatedAsyncioTestCase):
    async def test_toggle_my_reply_just_runs_without_buttons(self):
        from zina import member_replies

        for text, expected in (("تفعيل ردي", (1, 1)), ("تعطيل ردي", (0, 1)), ("تعطيل ردي بالصورة", (1, 0))):
            message = SimpleNamespace(text=text, chat=SimpleNamespace(id=-10055, type="supergroup"),
                                      from_user=SimpleNamespace(id=55), reply=AsyncMock())
            with patch.object(member_replies, "_personal_settings", new=AsyncMock(return_value=(True, True))), \
                    patch.object(member_replies, "execute", new=AsyncMock()) as execute:
                await member_replies.toggle_personal_reply(message)
            self.assertEqual(execute.await_args.args[1][2:], expected)
            message.reply.assert_awaited_once_with("✅ تم تحديث إعداد ردك.")
