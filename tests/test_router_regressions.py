import json
import time
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import Chat, ChatPermissions, Message, PhotoSize, Update, User

import zina.handlers as handlers_module
from zina.command_locks import (
    CONTENT_LOCK_TYPES,
    CommandLockMiddleware,
    CommandTextMiddleware,
    message_content_types,
)
from zina.developer_alerts import (
    OwnerMentionFilter,
    owner_mention_monitor,
)
from zina.developer_alerts import (
    router as developer_alerts_router,
)
from zina.handlers import (
    BOT_CALL_PATTERN,
    BOT_CHANNEL_URL,
    FEATURE_PANEL_SETTINGS,
    ZEENA_PROFILE_PATTERN,
    bot_call_reply,
    edited_message_protection,
    help_command,
    restore_mute_permissions,
    save_mute_permission_snapshot,
    settings_callback,
    settings_keyboard,
    start_settings_callback,
    submenu_keyboard,
    text_handler,
    welcome,
    zeena_profile_call,
)
from zina.handlers import (
    router as core_router,
)
from zina.owner_commands import (
    command_menu_callback,
    command_menu_slash,
    show_command_menu,
)
from zina.owner_commands import router as owner_router
from zina.rank_commands import record_added_members


class RouterPropagationTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def message(text, *, chat_type="group", entities=None, caption_entities=None, bot=None):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=55, is_bot=False, first_name="Tester"),
            chat=SimpleNamespace(id=-10055, type=chat_type, title="Test group"),
            text=text,
            caption=None,
            entities=entities or [],
            caption_entities=caption_entities or [],
            bot=bot or SimpleNamespace(get_chat=AsyncMock()),
        )

    async def test_plain_bot_call_replies_without_a_keyboard(self):
        message = self.message("بوت")
        message.reply = AsyncMock()
        await bot_call_reply(message)
        message.reply.assert_awaited_once_with("هلا Tester 🖤 أنا زينا، كيف أقدر أساعدك؟")
        self.assertNotIn("reply_markup", message.reply.await_args.kwargs)
        self.assertTrue(BOT_CALL_PATTERN.fullmatch("بوت"))
        self.assertTrue(BOT_CALL_PATTERN.fullmatch("يا بوت"))
        self.assertFalse(BOT_CALL_PATTERN.fullmatch("اكتب بوت"))

    async def test_zeena_bot_call_returns_profile_and_channel_button(self):
        photo = SimpleNamespace(file_id="zeena-photo", width=320, height=320)
        bot = SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(id=999)),
            get_my_short_description=AsyncMock(
                return_value=SimpleNamespace(short_description="نبذة زينا")
            ),
            get_my_description=AsyncMock(return_value=SimpleNamespace(description="")),
            get_user_profile_photos=AsyncMock(
                return_value=SimpleNamespace(total_count=1, photos=[[photo]])
            ),
        )
        message = self.message("زينا", bot=bot)
        message.reply_photo = AsyncMock()
        message.reply = AsyncMock()

        await zeena_profile_call(message)

        message.reply_photo.assert_awaited_once()
        args = message.reply_photo.await_args
        self.assertEqual(args.args[0], "zeena-photo")
        self.assertIn("نبذة زينا", args.kwargs["caption"])
        button = args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.text, "♛ ZEENA | زينا")
        self.assertEqual(button.url, BOT_CHANNEL_URL)
        self.assertTrue(ZEENA_PROFILE_PATTERN.fullmatch("زينا"))
        self.assertFalse(ZEENA_PROFILE_PATTERN.fullmatch("يا زينا"))
        self.assertFalse(ZEENA_PROFILE_PATTERN.fullmatch("زينا البوت"))
        message.reply.assert_not_awaited()

    async def test_profile_call_uses_full_description_if_short_bio_is_empty(self):
        bot = SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(id=999)),
            get_my_short_description=AsyncMock(
                return_value=SimpleNamespace(short_description="")
            ),
            get_my_description=AsyncMock(
                return_value=SimpleNamespace(description="الوصف الكامل")
            ),
            get_user_profile_photos=AsyncMock(
                return_value=SimpleNamespace(total_count=0, photos=[])
            ),
        )
        message = self.message("زينا", bot=bot)
        message.reply_photo = AsyncMock()
        message.reply = AsyncMock()

        await zeena_profile_call(message)

        self.assertIn("الوصف الكامل", message.reply.await_args.args[0])
        bot.get_my_description.assert_awaited_once()

    async def test_profile_call_degrades_gracefully_when_profile_data_is_unavailable(self):
        bot = SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(id=999)),
            get_my_short_description=AsyncMock(
                return_value=SimpleNamespace(short_description="")
            ),
            get_my_description=AsyncMock(return_value=SimpleNamespace(description=None)),
            get_user_profile_photos=AsyncMock(
                return_value=SimpleNamespace(total_count=0, photos=[])
            ),
        )
        message = self.message("زينا", bot=bot)
        message.reply_photo = AsyncMock()
        message.reply = AsyncMock()

        await zeena_profile_call(message)

        message.reply.assert_awaited_once()
        self.assertIn("النبذة غير متاحة", message.reply.await_args.args[0])
        self.assertEqual(
            message.reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url,
            BOT_CHANNEL_URL,
        )

    async def test_start_settings_button_opens_group_panel_for_authorized_manager(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()) as ensure_group,
            patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
        ):
            await start_settings_callback(query)

        ensure_group.assert_awaited_once_with(-10055)
        query.message.edit_text.assert_awaited_once()
        keyboard = query.message.edit_text.await_args.kwargs["reply_markup"]
        callbacks = {
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        }
        self.assertIn("zina:55:security", callbacks)
        self.assertNotIn("zina:55:toggle:welcome", callbacks)
        query.answer.assert_awaited_once()

    async def test_commands_entry_sends_inline_keyboard_not_text_only(self):
        message = SimpleNamespace(answer=AsyncMock())
        await command_menu_slash(message)
        message.answer.assert_awaited_once()
        keyboard = message.answer.await_args.kwargs["reply_markup"]
        callbacks = {
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        }
        self.assertIn("cmdmenu:0:section:moderation", callbacks)
        self.assertIn("cmdmenu:0:page:1", callbacks)
        self.assertIn("cmdmenu:0:panel", callbacks)

    async def test_developer_category_is_hidden_and_rejects_unauthorized_callback(self):
        message = SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=55))
        with patch("zina.owner_commands._menu_developer_access", new=AsyncMock(return_value=False)):
            for page in range(4):
                await show_command_menu(message, page=page)
        callbacks = {
            button.callback_data
            for call in message.answer.await_args_list
            for row in call.kwargs["reply_markup"].inline_keyboard
            for button in row
        }
        self.assertNotIn("cmdmenu:0:section:developers", callbacks)

        authorized = SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=56))
        with patch("zina.owner_commands._menu_developer_access", new=AsyncMock(return_value=True)):
            await show_command_menu(authorized, page=3)
        authorized_callbacks = {
            button.callback_data
            for row in authorized.answer.await_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        }
        self.assertIn("cmdmenu:56:section:developers", authorized_callbacks)

        query = SimpleNamespace(
            data="cmdmenu:55:section:developers",
            from_user=SimpleNamespace(id=55),
            answer=AsyncMock(),
        )
        with patch("zina.owner_commands._menu_developer_access", new=AsyncMock(return_value=False)):
            await command_menu_callback(query)
        query.answer.assert_awaited_once_with("هذا القسم مخصص لفريق ZEENA.", show_alert=True)

    async def test_shortcuts_section_shows_builtins_and_live_group_aliases(self):
        aliases = [(f"alias{i}", "ا") for i in range(9)]
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-10055, type="supergroup"),
            answer=AsyncMock(),
            from_user=None,
        )
        with (
            patch("zina.owner_commands._menu_developer_access", new=AsyncMock(return_value=False)),
            patch("zina.owner_commands.all_rows", new=AsyncMock(return_value=aliases)),
        ):
            await show_command_menu(message, "shortcuts", 0)
            first_body = message.answer.await_args.args[0]
            first_keyboard = message.answer.await_args.kwargs["reply_markup"]
            await show_command_menu(message, "shortcuts", 1)
            second_body = message.answer.await_args.args[0]
            second_keyboard = message.answer.await_args.kwargs["reply_markup"]
        self.assertIn("<code>ا</code> ← <code>ايدي</code>", first_body)
        self.assertIn("<code>اا</code> ← <code>افتار</code>", first_body)
        self.assertIn("<code>alias0</code> ← <code>ا</code>", first_body)
        self.assertNotIn("alias8", first_body)
        self.assertIn("<code>alias8</code> ← <code>ا</code>", second_body)
        first_callbacks = [
            button.callback_data
            for row in first_keyboard.inline_keyboard
            for button in row
        ]
        second_callbacks = [
            button.callback_data
            for row in second_keyboard.inline_keyboard
            for button in row
        ]
        self.assertIn("cmdmenu:0:section:shortcuts:1", first_callbacks)
        self.assertIn("cmdmenu:0:section:shortcuts:0", second_callbacks)

    async def test_category_pages_include_only_real_action_shortcuts(self):
        from zina.owner_commands import COMMAND_MENU_ACTIONS

        for section, (label, callback) in COMMAND_MENU_ACTIONS.items():
            message = SimpleNamespace(answer=AsyncMock(), from_user=None)
            with patch("zina.owner_commands._menu_developer_access", new=AsyncMock(return_value=False)):
                await show_command_menu(message, section)
            keyboard = message.answer.await_args.kwargs["reply_markup"]
            buttons = [button for row in keyboard.inline_keyboard for button in row]
            expected_callback = callback
            if callback.startswith("zina:"):
                expected_callback = "zina:0:" + callback.split(":", 1)[1]
            elif callback.startswith("cmdmenu:"):
                expected_callback = "cmdmenu:0:" + callback.split(":", 1)[1]
            elif callback.startswith("comp:"):
                expected_callback = "comp:owner:0:" + callback.split(":", 1)[1]
            self.assertIn((label, expected_callback), {(button.text, button.callback_data) for button in buttons})

    async def test_command_menu_callbacks_route_sections_and_custom_aliases(self):
        for callback_data, expected in (
            ("cmdmenu:55:section:moderation", "moderation"),
            ("cmdmenu:55:custom", "custom"),
            ("cmdmenu:55:home", None),
        ):
            query = SimpleNamespace(data=callback_data, from_user=SimpleNamespace(id=55), answer=AsyncMock())
            with (
                patch("zina.owner_commands.show_command_menu", new=AsyncMock()) as show,
                patch("zina.owner_commands._menu_developer_access", new=AsyncMock(return_value=False)),
            ):
                await command_menu_callback(query)
            if ":section:" in callback_data or callback_data.endswith(":custom"):
                show.assert_awaited_once_with(query, expected)
            else:
                show.assert_awaited_once_with(query)

    async def test_group_commands_phrase_reaches_command_menu_not_settings(self):
        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        dispatcher = Dispatcher()
        dispatcher.message.outer_middleware(CommandTextMiddleware())
        dispatcher.include_router(owner_router)
        try:
            for update_id, command_text in enumerate(("الأوامر", "الاوامر", "اوامر"), 1):
                message = Message(
                    message_id=update_id,
                    date=datetime.now(UTC),
                    chat=Chat(id=-10055, type="supergroup"),
                    from_user=User(id=55, is_bot=False, first_name="Tester"),
                    text=command_text,
                ).as_(bot)
                with (
                    patch("zina.command_locks.record_group_message", new=AsyncMock()),
                    patch("zina.owner_commands.show_command_menu", new=AsyncMock()) as show,
                ):
                    await dispatcher.feed_update(
                        bot, Update(update_id=update_id, message=message)
                    )
                show.assert_awaited_once()
                self.assertEqual(show.await_args.args[0].chat.id, -10055)
        finally:
            await bot.session.close()

    async def test_group_owner_cannot_use_another_users_command_menu_buttons(self):
        from zina.owner_commands import command_menu_callback

        query = SimpleNamespace(
            data="cmdmenu:55:section:moderation",
            from_user=SimpleNamespace(id=99),
            answer=AsyncMock(),
        )
        with patch("zina.owner_commands.show_command_menu", new=AsyncMock()) as show:
            await command_menu_callback(query)
        show.assert_not_awaited()
        query.answer.assert_awaited_once_with(
            "هذه الأزرار تخص صاحب الأمر الذي فتح القائمة.", show_alert=True
        )

    async def test_command_menu_controls_button_opens_settings_keyboard(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="cmdmenu:55:panel",
            answer=AsyncMock(),
        )
        with (
            patch("zina.roles.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.db.ensure_group", new=AsyncMock()) as ensure_group,
            patch("zina.owner_commands.one", new=AsyncMock(return_value=(1, 0, 1))),
        ):
            await command_menu_callback(query)

        ensure_group.assert_awaited_once_with(-10055)
        query.message.edit_text.assert_awaited_once()
        self.assertIn("أزرار التحكم", query.message.edit_text.await_args.args[0])
        keyboard = query.message.edit_text.await_args.kwargs["reply_markup"]
        callbacks = {
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        }
        self.assertIn("zina:55:security", callbacks)
        self.assertIn("zina:55:locks", callbacks)
        query.answer.assert_awaited_once()

    async def test_group_owner_cannot_page_another_users_reply_lists(self):
        from zina.member_replies import member_reply_list_page_callback
        from zina.owner_commands import owner_reply_list_page_callback

        for callback, handler in (
            ("orlist:55:normal:-10055:1", owner_reply_list_page_callback),
            ("mrlist:55:-10055:1", member_reply_list_page_callback),
        ):
            query = SimpleNamespace(
                data=callback,
                from_user=SimpleNamespace(id=99),
                message=SimpleNamespace(chat=SimpleNamespace(id=-10055), edit_text=AsyncMock()),
                answer=AsyncMock(),
            )
            with patch("zina.owner_commands.all_rows", new=AsyncMock()) as owner_rows, patch(
                "zina.member_replies.all_rows", new=AsyncMock()
            ) as member_rows:
                await handler(query)
            owner_rows.assert_not_awaited()
            member_rows.assert_not_awaited()
            query.answer.assert_awaited_once_with("هذه القائمة تخص صاحب الأمر فقط.", show_alert=True)

    async def test_settings_callback_denies_non_manager_before_database_access(self):
        query = SimpleNamespace(
            message=SimpleNamespace(chat=SimpleNamespace(id=-10055, type="group")),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:55:toggle:welcome",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=False)),
            patch("zina.handlers.one", new=AsyncMock()) as one,
        ):
            await settings_callback(query)
        query.answer.assert_awaited_once_with(
            "هذه اللوحة للمخولين فقط.", show_alert=True
        )
        one.assert_not_awaited()

    async def test_group_owner_cannot_use_another_managers_settings_buttons(self):
        query = SimpleNamespace(
            message=SimpleNamespace(chat=SimpleNamespace(id=-10055, type="group")),
            from_user=SimpleNamespace(id=99),
            bot=SimpleNamespace(),
            data="zina:55:toggle:welcome",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()) as ensure_group,
        ):
            await settings_callback(query)
        ensure_group.assert_not_awaited()
        query.answer.assert_awaited_once_with(
            "هذه الأزرار تخص صاحب الأمر الذي فتح اللوحة.", show_alert=True
        )

    async def test_response_type_button_edits_panel_and_keeps_owner_binding(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
                answer=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:55:response_type:special",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
        ):
            await settings_callback(query)
        query.message.edit_text.assert_awaited_once()
        self.assertIn("الردود المميزة", query.message.edit_text.await_args.args[0])
        buttons = [
            button
            for row in query.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        callbacks = {button.callback_data for button in buttons}
        self.assertIn("orlist:55:special:-10055:0", callbacks)
        self.assertIn("zina:55:responses", callbacks)
        query.message.answer.assert_not_awaited()

    async def test_settings_explanation_edits_existing_message_and_hides_group_owner_rank(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
                answer=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:55:roles_info",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
        ):
            await settings_callback(query)
        query.message.answer.assert_not_awaited()
        query.message.edit_text.assert_awaited_once()
        self.assertNotIn("مالك المجموعة", query.message.edit_text.await_args.args[0])
        keyboard = query.message.edit_text.await_args.kwargs["reply_markup"]
        self.assertEqual(keyboard.inline_keyboard[0][0].callback_data, "zina:55:roles")

    async def test_settings_toggle_persists_and_refreshes_current_action(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:55:toggle:welcome",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch(
                "zina.handlers.one",
                new=AsyncMock(side_effect=[(1, 1, 0), (1,), (0, 1, 0)]),
            ),
            patch("zina.handlers.execute", new=AsyncMock()) as execute,
        ):
            await settings_callback(query)
        execute.assert_awaited_once_with(
            "UPDATE groups_cfg SET welcome=? WHERE chat_id=?", (0, -10055)
        )
        keyboard = query.message.edit_text.await_args.kwargs["reply_markup"]
        labels = [button.text for row in keyboard.inline_keyboard for button in row]
        self.assertIn("❌ الترحيب: معطّل · اضغط للتفعيل", labels)
        query.answer.assert_awaited_once_with("تم حفظ الإعداد.")

    async def test_feature_set_callback_persists_and_refreshes_feature_menu(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:55:feature_set:member_replies:1",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
            patch("zina.handlers._feature_panel_state", new=AsyncMock(return_value={"member_replies": True})),
            patch("zina.handlers.set_feature_enabled", new=AsyncMock()) as set_feature,
        ):
            await settings_callback(query)
        set_feature.assert_awaited_once_with(-10055, "member_replies", True, 55)
        keyboard = query.message.edit_text.await_args.kwargs["reply_markup"]
        labels = [button.text for row in keyboard.inline_keyboard for button in row]
        self.assertIn("✅ مفعّل ردود الأعضاء", labels)
        query.answer.assert_awaited_once_with("تم حفظ الإعداد.")

    async def test_each_feature_and_content_state_button_persists_its_explicit_value(self):
        from zina.handlers import CONTENT_LOCK_TYPES

        set_feature = AsyncMock()
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
            patch("zina.handlers._feature_panel_state", new=AsyncMock(return_value={})),
            patch("zina.handlers.set_feature_enabled", new=set_feature),
        ):
            for feature, _label, _default in FEATURE_PANEL_SETTINGS:
                for value in (0, 1):
                    query = SimpleNamespace(
                        message=SimpleNamespace(
                            chat=SimpleNamespace(id=-10055, type="group"),
                            edit_text=AsyncMock(),
                        ),
                        from_user=SimpleNamespace(id=55),
                        bot=SimpleNamespace(),
                        data=f"zina:55:feature_set:{feature}:{value}",
                        answer=AsyncMock(),
                    )
                    await settings_callback(query)
                    set_feature.assert_awaited_with(-10055, feature, bool(value), 55)
        self.assertEqual(set_feature.await_count, 2 * len(FEATURE_PANEL_SETTINGS))

        execute = AsyncMock()
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
            patch("zina.handlers.all_rows", new=AsyncMock(return_value=[])),
            patch("zina.handlers.execute", new=execute),
        ):
            for content_type, _label in CONTENT_LOCK_TYPES:
                for value in (0, 1):
                    query = SimpleNamespace(
                        message=SimpleNamespace(
                            chat=SimpleNamespace(id=-10055, type="group"),
                            edit_text=AsyncMock(),
                        ),
                        from_user=SimpleNamespace(id=55),
                        bot=SimpleNamespace(),
                        data=f"zina:55:content_set:{content_type}:{value}",
                        answer=AsyncMock(),
                    )
                    await settings_callback(query)
                    self.assertEqual(execute.await_args.args[1], (-10055, content_type, value, 55))
        self.assertEqual(execute.await_count, 2 * len(CONTENT_LOCK_TYPES))

    async def test_each_command_lock_role_button_persists_and_unlock_respects_rank(self):
        from zina.handlers import (
            COMMAND_LOCK_ROLES,
            command_lock_menu_callback,
            command_role_sessions,
        )

        execute = AsyncMock()
        key = (-10055, 55)
        with (
            patch.dict(command_role_sessions, {}, clear=True),
            patch("zina.handlers.power", new=AsyncMock(return_value=1000)),
            patch("zina.handlers.execute", new=execute),
            patch("zina.handlers.invalidate_command_lock_cache") as invalidate,
        ):
            for index, role in enumerate(COMMAND_LOCK_ROLES):
                token = f"role-{index}"
                command_role_sessions[key] = {
                    "token": token,
                    "command": "ايدي",
                    "expires": time.monotonic() + 30,
                }
                query = SimpleNamespace(
                    message=SimpleNamespace(
                        chat=SimpleNamespace(id=-10055, type="group"),
                        edit_text=AsyncMock(),
                    ),
                    from_user=SimpleNamespace(id=55),
                    bot=SimpleNamespace(),
                    data=f"cmdctl:role:{token}:{index}",
                    answer=AsyncMock(),
                )
                await command_lock_menu_callback(query)
                self.assertEqual(execute.await_args.args[1], (-10055, "ايدي", role, 55))
            self.assertEqual(execute.await_count, len(COMMAND_LOCK_ROLES))
            self.assertEqual(invalidate.call_count, len(COMMAND_LOCK_ROLES))

        from zina.handlers import command_menu_sessions
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="cmdctl:pick:unlock-token:0",
            answer=AsyncMock(),
        )
        command_menu_sessions[key] = {
            "token": "unlock-token", "mode": "unlock", "commands": ["ايدي"],
            "locks": {"ايدي": "مطور"}, "expires": time.monotonic() + 30,
        }
        with (
            patch("zina.handlers.power", new=AsyncMock(side_effect=[800, 800])) ,
            patch("zina.handlers.one", new=AsyncMock(return_value=("مطور",))),
            patch("zina.handlers.execute", new=AsyncMock()) as execute_unlock,
        ):
            await command_lock_menu_callback(query)
        execute_unlock.assert_not_awaited()
        query.answer.assert_awaited_once_with("فتح هذا الأمر يتطلب رتبة مطور أو أعلى.", show_alert=True)

        with (
            patch("zina.handlers.power", new=AsyncMock(side_effect=[900, 900])),
            patch("zina.handlers.one", new=AsyncMock(return_value=("مطور",))),
            patch("zina.handlers.execute", new=AsyncMock()) as execute_unlock,
            patch("zina.handlers.invalidate_command_lock_cache") as invalidate,
        ):
            await command_lock_menu_callback(query)
        execute_unlock.assert_awaited_once_with(
            "DELETE FROM command_locks WHERE chat_id=? AND command=?", (-10055, "ايدي")
        )
        invalidate.assert_called_once_with(-10055)

    async def test_ai_protection_and_punishment_buttons_apply_the_selected_state(self):
        for value in (0, 1):
            ai_query = SimpleNamespace(
                message=SimpleNamespace(
                    chat=SimpleNamespace(id=-10055, type="group"),
                    edit_text=AsyncMock(),
                ),
                from_user=SimpleNamespace(id=55),
                bot=SimpleNamespace(),
                data=f"zina:55:ai_set:{value}",
                answer=AsyncMock(),
            )
            ai_execute = AsyncMock()
            with (
                patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
                patch("zina.handlers.ensure_group", new=AsyncMock()),
                patch("zina.handlers.power", new=AsyncMock(return_value=800)),
                patch("zina.handlers.one", new=AsyncMock(side_effect=[(1, 1, 0), None, (1,)])),
                patch("zina.handlers.execute", new=ai_execute),
            ):
                await settings_callback(ai_query)
            self.assertEqual(ai_execute.await_args.args[1], (-10055, value))

            protection_query = SimpleNamespace(
                message=SimpleNamespace(
                    chat=SimpleNamespace(id=-10055, type="group"),
                    edit_text=AsyncMock(),
                ),
                from_user=SimpleNamespace(id=55),
                bot=SimpleNamespace(),
                data=f"zina:55:protection_set:{value}",
                answer=AsyncMock(),
            )
            save_feature = AsyncMock()
            with (
                patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
                patch("zina.handlers.ensure_group", new=AsyncMock()),
                patch("zina.handlers.one", new=AsyncMock(side_effect=[(1, 1, 0), ("kick",)])),
                patch("zina.handlers.set_feature_enabled", new=save_feature),
            ):
                await settings_callback(protection_query)
            save_feature.assert_awaited_once_with(-10055, "protection_master", bool(value), 55)
            self.assertIn("الأقفال التفصيلية محفوظة", protection_query.message.edit_text.await_args.args[0])

        for punishment in ("restrict", "kick"):
            query = SimpleNamespace(
                message=SimpleNamespace(
                    chat=SimpleNamespace(id=-10055, type="group"),
                    edit_text=AsyncMock(),
                ),
                from_user=SimpleNamespace(id=55),
                bot=SimpleNamespace(),
                data=f"zina:55:punishment:{punishment}",
                answer=AsyncMock(),
            )
            execute = AsyncMock()
            with (
                patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
                patch("zina.handlers.ensure_group", new=AsyncMock()),
                patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
                patch("zina.handlers.execute", new=execute),
                patch("zina.handlers.is_feature_enabled", new=AsyncMock(return_value=False)),
            ):
                await settings_callback(query)
            self.assertEqual(execute.await_args.args[1], (-10055, punishment, 55))
            self.assertIn("معطّلة؛ الأقفال محفوظة", query.message.edit_text.await_args.args[0])

    async def test_locks_panel_button_opens_command_catalog_buttons(self):
        from zina.handlers import command_menu_sessions

        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                from_user=SimpleNamespace(is_bot=True),
                message_id=99,
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:55:lock_command",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(1, 1, 0))),
            patch("zina.handlers.power", new=AsyncMock(return_value=800)),
            patch("zina.handlers._command_catalog", new=AsyncMock(return_value=(["ايدي"], {}))),
        ):
            await settings_callback(query)
        self.assertEqual(command_menu_sessions[(-10055, 55)]["mode"], "lock")
        markup = query.message.edit_text.await_args.kwargs["reply_markup"]
        callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
        self.assertTrue(any(callback.startswith("cmdctl:pick:") for callback in callbacks))

    def test_settings_keyboard_callbacks_have_matching_routes(self):
        callbacks = {
            button.callback_data
            for keyboard in (
                settings_keyboard((1, 1, 0), owner_id=55),
                *(submenu_keyboard(section, (1, 1, 0), owner_id=55) for section in (
                    "security", "moderation", "roles", "rules", "responses",
                    "welcome", "links", "ai", "fun", "points", "locks", "stats",
                    "content_locks", "features", "alerts",
                )),
            )
            for row in keyboard.inline_keyboard
            for button in row
        }
        route_actions = {
            "security", "moderation", "roles", "rules", "responses", "welcome",
            "links", "ai", "fun", "points", "locks", "stats", "features", "alerts", "refresh", "social",
            "toggle:welcome", "toggle:antiflood", "toggle:anti_links",
            "bot_permissions", "moderation_info", "roles_list", "roles_info",
            "lock_command", "unlock_command", "locks_list", "locks_info", "edit_rules", "show_rules", "add_reply",
            "delete_reply", "response_type:normal", "response_type:special", "response_type:markdown", "response_type:personal", "ai_toggle", "ai_info", "fun_info", "points_me",
            "points_top", "points_info", "content_locks", "owner_alerts_toggle",
            *(f"feature_set:{key}:{value}" for key, _label, _default in FEATURE_PANEL_SETTINGS for value in (0, 1)),
            *(f"content_set:{key}:{value}" for key, _label in CONTENT_LOCK_TYPES for value in (0, 1)),
            "ai_set:0", "ai_set:1", "protection_set:0", "protection_set:1",
            "punishment:restrict", "punishment:kick",
        }
        self.assertTrue(all(callback.startswith("zina:") for callback in callbacks))
        self.assertLessEqual(
            {":".join(callback.split(":")[2:]) for callback in callbacks}, route_actions
        )
        self.assertTrue(all(callback.startswith("zina:55:") for callback in callbacks))

    def test_panel_has_no_duplicate_quick_toggles_or_content_lock_submenu(self):
        root = settings_keyboard((1, 0, 1), owner_id=55)
        root_callbacks = [button.callback_data for row in root.inline_keyboard for button in row]
        self.assertFalse(any(callback.endswith(("toggle:welcome", "toggle:antiflood", "toggle:anti_links")) for callback in root_callbacks))
        security = submenu_keyboard("security", (1, 0, 1), owner_id=55)
        locks = submenu_keyboard("locks", (1, 0, 1), owner_id=55)
        security_callbacks = [button.callback_data for row in security.inline_keyboard for button in row]
        locks_callbacks = [button.callback_data for row in locks.inline_keyboard for button in row]
        self.assertEqual(sum(callback.endswith("content_locks") for callback in security_callbacks), 1)
        self.assertFalse(any("content_locks" in callback for callback in locks_callbacks))

    def test_response_types_have_distinct_buttons(self):
        keyboard = submenu_keyboard("responses", (1, 1, 0), owner_id=55)
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(
            callbacks[:-1],
            [
                "zina:55:response_type:normal", "zina:55:response_type:special",
                "zina:55:response_type:markdown", "zina:55:response_type:personal",
            ],
        )

    def test_feature_toggle_rows_place_enable_before_disable(self):
        keyboard = submenu_keyboard("features", (1, 1, 0), owner_id=55)
        for row in keyboard.inline_keyboard[:-1]:
            self.assertTrue(row[0].callback_data.endswith(":1"))
            self.assertTrue(row[1].callback_data.endswith(":0"))
            self.assertTrue("مفعّل" in row[0].text or "تفعيل" in row[0].text)
            self.assertTrue("معطّل" in row[1].text or "تعطيل" in row[1].text)
            self.assertEqual(sum("✅" in b.text for b in row), 1)

    def test_content_lock_keyboard_covers_supported_per_group_types(self):
        keyboard = submenu_keyboard(
            "content_locks", (1, 1, 0), content_lock_state={"photos": True}, owner_id=55
        )
        first_action_row = keyboard.inline_keyboard[0]
        self.assertTrue(first_action_row[0].callback_data.endswith(":1"))
        self.assertTrue(first_action_row[1].callback_data.endswith(":0"))
        self.assertIn("قفل", first_action_row[0].text)
        self.assertTrue("فتح" in first_action_row[1].text or "مفتوح" in first_action_row[1].text)
        buttons = [button for row in keyboard.inline_keyboard for button in row]
        callback_types = {
            button.callback_data.split(":")[3]
            for button in buttons
            if button.callback_data and button.callback_data.startswith("zina:55:content_set:")
        }
        self.assertEqual(callback_types, {key for key, _label in CONTENT_LOCK_TYPES})
        labels = [button.text for button in buttons]
        self.assertIn("✅ مقفول الصور", labels)
        self.assertIn("🔒 قفل الفيديو", labels)
        self.assertIn("✅ مفتوح الفيديو", labels)

    def test_content_type_detection_covers_forward_photo_and_mention(self):
        message = SimpleNamespace(
            forward_origin=object(),
            forward_date=None,
            photo=[object()],
            video=None,
            audio=None,
            voice=None,
            video_note=None,
            sticker=None,
            animation=None,
            document=None,
            contact=None,
            game=None,
            poll=None,
            location=None,
            venue=None,
            entities=[SimpleNamespace(type="mention")],
            caption_entities=[],
        )
        self.assertEqual(
            message_content_types(message),
            {"forwards", "photos", "mentions", "media", "selfies"},
        )

    def test_content_lock_detection_covers_each_configured_api_type(self):
        def classify(**overrides):
            values = {
                "chat": SimpleNamespace(id=-10055),
                "from_user": SimpleNamespace(id=55), "message_id": 99,
                "text": None, "caption": None, "entities": [], "caption_entities": [],
                "forward_origin": None, "forward_date": None, "photo": None, "video": None,
                "audio": None, "voice": None, "video_note": None, "sticker": None,
                "animation": None, "document": None, "contact": None, "game": None, "poll": None,
                "location": None, "venue": None, "pinned_message": None, "new_chat_members": None,
                "via_bot": None, "reply_to_message": None, "edit_date": None,
            }
            values.update(overrides)
            return message_content_types(SimpleNamespace(**values))

        entities = lambda kind: [SimpleNamespace(type=kind)]
        cases = {
            "links": {"text": "https://example.com"},
            "identifiers": {"text": "@sample_name"},
            "mentions": {"text": "hello", "entities": entities("mention")},
            "explanations": {"text": "شرح: تفصيل"},
            "edited": {"text": "edited", "edit_date": object()},
            "animations": {"animation": object()}, "documents": {"document": object()},
            "photos": {"photo": [object()]}, "videos": {"video": object()},
            "markdown": {"text": "bold", "entities": entities("bold")},
            "bots": {"new_chat_members": [SimpleNamespace(is_bot=True)]}, "stickers": {"sticker": object()},
            "inline": {"via_bot": object()}, "quotes": {"reply_to_message": object()},
            "forwards": {"forward_origin": object()}, "songs": {"audio": object()},
            "audios": {"audio": object()}, "contacts": {"contact": object()},
            "pin": {"pinned_message": object()}, "notifications": {"new_chat_title": "renamed"},
            "media": {"video": object()}, "insults": {"text": "يا غبي"},
            "persian": {"text": "پ"}, "english": {"text": "hello"},
            "blasphemy": {"text": "كفر"}, "adult": {"text": "محتوى إباحي"},
            "join": {"new_chat_members": [SimpleNamespace(is_bot=False)]},
            "custom_stickers": {"entities": [SimpleNamespace(type=SimpleNamespace(value="custom_emoji"))]},
            "voice": {"voice": object()}, "video_notes": {"video_note": object()},
            "polls": {"poll": object()}, "games": {"game": object()},
            "locations": {"location": object()}, "spoiler": {"text": "spoiler", "entities": entities("spoiler")},
            "selfies": {"photo": [object()]},
        }
        for lock_type, overrides in cases.items():
            with self.subTest(lock_type=lock_type):
                self.assertIn(lock_type, classify(**overrides))
        self.assertEqual({key for key, _label in CONTENT_LOCK_TYPES}, set(cases) | {"chat", "repetition", "copy_paste", "all"})

        repeated_text = "نص متكرر للاختبار"
        classify(text=repeated_text)
        self.assertIn("repetition", classify(text=repeated_text))
        copy_paste = "ا" * 260 + "ب" * 5
        self.assertIn("copy_paste", classify(text=copy_paste))
        self.assertIn("chat", classify(text="رسالة"))

    async def test_builtin_and_custom_aliases_preserve_arguments(self):
        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        handler = AsyncMock()
        try:
            for text, aliases, expected in (
                ("مت 25", [], ".المتفاعلين 25"),
                ("short count", [("short", "المتفاعلين")], ".المتفاعلين count"),
                ("الأوامر", [("الأوامر", "settings")], ".الأوامر"),
            ):
                message = Message(
                    message_id=1,
                    date=datetime.now(UTC),
                    chat=Chat(id=-10055, type="supergroup"),
                    from_user=User(id=55, is_bot=False, first_name="Tester"),
                    text=text,
                ).as_(bot)
                with (
                    patch("zina.command_locks.record_group_message", new=AsyncMock()),
                    patch("zina.command_locks.execute", new=AsyncMock()),
                    patch("zina.command_locks.all_rows", new=AsyncMock(return_value=aliases)),
                ):
                    await CommandTextMiddleware()(handler, message, {})
                self.assertEqual(handler.await_args.args[0].text, expected)
                self.assertEqual(message.text, text)
        finally:
            await bot.session.close()

    async def test_middlewares_never_apply_content_deletion_to_bot_authored_group_messages(self):
        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=-10055, type="supergroup"),
            from_user=User(id=bot.id, is_bot=True, first_name="ZEENA"),
            photo=[PhotoSize(file_id="photo-id", file_unique_id="unique", width=20, height=20)],
        ).as_(bot)
        handler = AsyncMock()
        try:
            with (
                patch("zina.command_locks.record_group_message", new=AsyncMock()) as record,
                patch("zina.command_locks.all_rows", new=AsyncMock(return_value=[("photos",)])) as rows,
            ):
                await CommandTextMiddleware()(handler, message, {})
                await CommandLockMiddleware()(handler, message, {})
            record.assert_not_awaited()
            rows.assert_not_awaited()
            handler.assert_awaited()
        finally:
            await bot.session.close()

    async def test_mute_snapshot_restores_preexisting_user_restrictions(self):
        original = ChatPermissions(can_send_messages=False, can_send_photos=False)
        until_date = datetime.now(UTC) + timedelta(hours=1)
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(return_value=SimpleNamespace(
                status="restricted", permissions=original, until_date=until_date,
            )),
            get_chat=AsyncMock(return_value=SimpleNamespace(
                permissions=ChatPermissions(can_send_messages=True, can_send_photos=True),
            )),
            restrict_chat_member=AsyncMock(),
        )
        execute = AsyncMock(return_value=SimpleNamespace(rowcount=1))
        with (
            patch("zina.handlers.one", new=AsyncMock(return_value=None)),
            patch("zina.handlers.execute", new=execute),
        ):
            created = await save_mute_permission_snapshot(bot, -10055, 77)
        self.assertTrue(created)
        saved_payload = json.loads(execute.await_args.args[1][2])
        self.assertFalse(saved_payload["can_send_messages"])
        self.assertFalse(saved_payload["can_send_photos"])
        self.assertAlmostEqual(execute.await_args.args[1][3], until_date.timestamp(), delta=1)

        with (
            patch("zina.handlers.one", new=AsyncMock(return_value=(
                json.dumps(saved_payload), until_date.timestamp(),
            ))),
            patch("zina.handlers.execute", new=AsyncMock()) as execute_restore,
        ):
            await restore_mute_permissions(bot, -10055, 77)
        restored = bot.restrict_chat_member.await_args.kwargs
        self.assertFalse(restored["permissions"].can_send_messages)
        self.assertFalse(restored["permissions"].can_send_photos)
        self.assertEqual(restored["until_date"].timestamp(), until_date.timestamp())
        self.assertIn("DELETE FROM mute_permission_snapshots", execute_restore.await_args.args[0])

    async def test_unmute_restores_group_default_permissions(self):
        target = SimpleNamespace(id=77, full_name="Target")
        defaults = ChatPermissions(can_send_messages=True, can_send_photos=False)
        bot = SimpleNamespace(
            set_message_reaction=AsyncMock(),
            get_chat=AsyncMock(return_value=SimpleNamespace(permissions=defaults)),
            restrict_chat_member=AsyncMock(),
        )
        message = SimpleNamespace(
            text=".فك كتم",
            caption=None,
            chat=SimpleNamespace(id=-10055, type="supergroup", title="Test group"),
            from_user=SimpleNamespace(id=55, is_bot=False),
            bot=bot,
            message_id=124,
            entities=[],
            caption_entities=[],
            reply_to_message=SimpleNamespace(from_user=target),
            reply=AsyncMock(),
        )
        with (
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(side_effect=[(0, 0), None])),
            patch("zina.handlers.all_rows", new=AsyncMock(return_value=[])),
            patch("zina.handlers.execute", new=AsyncMock()),
            patch("zina.handlers.record_message_activity", new=AsyncMock()),
            patch("zina.handlers.require_moderator", new=AsyncMock(return_value=True)),
            patch("zina.handlers.require_moderation_role", new=AsyncMock(return_value=True)),
            patch("zina.handlers.target_reply", new=AsyncMock(return_value=target)),
            patch("zina.handlers.get_role", new=AsyncMock(return_value=None)),
            patch("zina.handlers.power", new=AsyncMock(side_effect=[500, 0])),
            patch("zina.handlers.notify_group_event", new=AsyncMock()),
        ):
            await text_handler(message)
        bot.restrict_chat_member.assert_awaited_once()
        self.assertEqual(bot.restrict_chat_member.await_args.kwargs["permissions"], defaults)
        self.assertTrue(bot.restrict_chat_member.await_args.kwargs["permissions"].can_send_messages)
        self.assertFalse(bot.restrict_chat_member.await_args.kwargs["permissions"].can_send_photos)

    async def test_third_warning_ban_resets_warning_counter(self):
        target = SimpleNamespace(id=77, full_name="Target")
        bot = SimpleNamespace(
            set_message_reaction=AsyncMock(),
            ban_chat_member=AsyncMock(),
        )
        message = SimpleNamespace(
            text=".تحذير",
            caption=None,
            chat=SimpleNamespace(id=-10055, type="supergroup", title="Test group"),
            from_user=SimpleNamespace(id=55, is_bot=False),
            bot=bot,
            message_id=123,
            entities=[],
            caption_entities=[],
            reply_to_message=SimpleNamespace(from_user=target),
            reply=AsyncMock(),
        )
        execute = AsyncMock()
        with (
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(side_effect=[(0, 0), (3,)])),
            patch("zina.handlers.all_rows", new=AsyncMock(return_value=[])),
            patch("zina.handlers.execute", new=execute),
            patch("zina.handlers.record_message_activity", new=AsyncMock()),
            patch("zina.handlers.require_moderator", new=AsyncMock(return_value=True)),
            patch("zina.handlers.require_moderation_role", new=AsyncMock(return_value=True)),
            patch("zina.handlers.target_reply", new=AsyncMock(return_value=target)),
            patch("zina.handlers.get_role", new=AsyncMock(return_value=None)),
            patch("zina.handlers.power", new=AsyncMock(side_effect=[500, 0])),
            patch("zina.handlers.notify_group_event", new=AsyncMock()),
        ):
            await text_handler(message)
        bot.ban_chat_member.assert_awaited_once_with(-10055, 77)
        self.assertTrue(any(
            call.args[0] == "DELETE FROM warns WHERE chat_id=? AND user_id=?"
            for call in execute.await_args_list
        ))

    async def test_pending_alias_input_is_cancelled_after_owner_rank_is_lost(self):
        message = self.message("new alias")
        message.reply = AsyncMock()
        key = (-10055, 55)
        with (
            patch.dict("zina.handlers.pending_custom_command", {key: ("new", "نكتة", time.monotonic() + 300)}, clear=True),
            patch("zina.handlers.require_owner_basic", new=AsyncMock(return_value=False)),
        ):
            await text_handler(message)
            self.assertNotIn(key, handlers_module.pending_custom_command)

    async def test_pending_reaction_input_is_cancelled_after_rank_is_lost(self):
        message = self.message("❤️")
        message.reply = AsyncMock()
        key = (-10055, 55)
        with (
            patch.dict("zina.handlers.pending_word_reaction", {key: ("زينا", time.monotonic() + 300)}, clear=True),
            patch("zina.handlers._can_manage_word_reactions", new=AsyncMock(return_value=False)),
        ):
            await text_handler(message)
            self.assertNotIn(key, handlers_module.pending_word_reaction)
        message.reply.assert_awaited_once()

    async def test_content_lock_middleware_deletes_and_stops_locked_media(self):
        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=-10055, type="supergroup"),
            from_user=User(id=55, is_bot=False, first_name="Tester"),
            photo=[PhotoSize(file_id="photo", file_unique_id="photo", width=10, height=10)],
        ).as_(bot)
        handler = AsyncMock()
        try:
            with (
                patch("zina.command_locks.all_rows", new=AsyncMock(return_value=[("photos",)])),
                patch("zina.command_locks.can_manage_group", new=AsyncMock(return_value=False)),
                patch("zina.command_locks.has_bot_role", new=AsyncMock(return_value=False)),
                patch("zina.command_locks.protection_is_enabled", new=AsyncMock(return_value=True)),
                patch("zina.command_locks.apply_protection_punishment", new=AsyncMock()),
                patch.object(Message, "delete", new=AsyncMock()) as delete,
            ):
                await CommandLockMiddleware()(handler, message, {})
            delete.assert_awaited_once()
            handler.assert_not_awaited()
        finally:
            await bot.session.close()

    async def test_content_lock_preserves_messages_from_zeena_rank_holders(self):
        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        message = Message(
            message_id=2,
            date=datetime.now(UTC),
            chat=Chat(id=-10055, type="supergroup"),
            from_user=User(id=56, is_bot=False, first_name="Ranked"),
            photo=[PhotoSize(file_id="photo-2", file_unique_id="photo-2", width=10, height=10)],
        ).as_(bot)
        handler = AsyncMock(return_value="passed")
        try:
            with (
                patch("zina.command_locks.all_rows", new=AsyncMock(return_value=[("photos",)])),
                patch("zina.command_locks.has_bot_role", new=AsyncMock(return_value=True)),
                patch("zina.command_locks.can_manage_group", new=AsyncMock(return_value=False)),
                patch.object(Message, "delete", new=AsyncMock()) as delete,
            ):
                result = await CommandLockMiddleware()(handler, message, {})
            self.assertEqual(result, "passed")
            handler.assert_awaited_once()
            delete.assert_not_awaited()
        finally:
            await bot.session.close()

    async def test_content_lock_toggle_is_persisted_per_group_and_refreshed(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:55:content_toggle:photos",
            answer=AsyncMock(),
        )
        with (
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=True)),
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(side_effect=[(1, 1, 0), (0,)])),
            patch("zina.handlers.all_rows", new=AsyncMock(return_value=[("photos", 1)])),
            patch("zina.handlers.execute", new=AsyncMock()) as execute,
        ):
            await settings_callback(query)
        execute.assert_awaited_once()
        self.assertIn("content_locks", execute.await_args.args[0])
        self.assertEqual(execute.await_args.args[1], (-10055, "photos", 1, 55))
        keyboard = query.message.edit_text.await_args.kwargs["reply_markup"]
        self.assertIn(
            "✅ مقفول الصور",
            [button.text for row in keyboard.inline_keyboard for button in row],
        )

    async def test_edited_content_lock_removes_newly_added_locked_media(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=55),
            chat=SimpleNamespace(id=-10055, type="group", title="Test group"),
            bot=SimpleNamespace(),
            text=None,
            caption=None,
            entities=[],
            caption_entities=[],
            photo=[object()],
            video=None,
            audio=None,
            voice=None,
            video_note=None,
            sticker=None,
            animation=None,
            document=None,
            contact=None,
            game=None,
            poll=None,
            location=None,
            venue=None,
            forward_origin=None,
            forward_date=None,
            delete=AsyncMock(),
        )
        with (
            patch("zina.handlers.one", new=AsyncMock(return_value=(0,))),
            patch("zina.handlers.all_rows", new=AsyncMock(return_value=[("photos",)])),
            patch("zina.handlers.has_bot_role", new=AsyncMock(return_value=False)),
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=False)),
            patch("zina.handlers.apply_protection_punishment", new=AsyncMock()),
            patch("zina.handlers.notify_group_event", new=AsyncMock()) as notify,
        ):
            await edited_message_protection(message)
        message.delete.assert_awaited_once()
        notify.assert_awaited_once()

    async def test_edited_link_guard_removes_links_added_after_original_message(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=55),
            chat=SimpleNamespace(id=-10055, type="group", title="Test group"),
            bot=SimpleNamespace(),
            text="new telegram.me/spam link",
            caption=None,
            entities=[],
            caption_entities=[],
            delete=AsyncMock(),
        )
        with (
            patch("zina.handlers.one", new=AsyncMock(return_value=(1,))),
            patch("zina.handlers.all_rows", new=AsyncMock(return_value=[])),
            patch("zina.handlers.has_bot_role", new=AsyncMock(return_value=False)),
            patch("zina.handlers.can_manage_group", new=AsyncMock(return_value=False)),
            patch("zina.handlers.apply_protection_punishment", new=AsyncMock()),
            patch("zina.handlers.notify_group_event", new=AsyncMock()) as notify,
        ):
            await edited_message_protection(message)
        message.delete.assert_awaited_once()
        notify.assert_awaited_once()

    async def test_unrelated_messages_do_not_match_owner_alert_filter(self):
        message = self.message("ordinary group message")
        with patch("zina.developer_alerts.OWNER_IDS", {123}):
            self.assertFalse(await OwnerMentionFilter()(message))
        message.bot.get_chat.assert_not_awaited()

    async def test_random_whisper_command_username_is_not_reported_as_owner_callout(self):
        message = self.message(
            "اهمسلي @ownername",
            bot=SimpleNamespace(get_chat=AsyncMock()),
        )
        with patch("zina.developer_alerts.OWNER_IDS", {123}):
            self.assertFalse(await OwnerMentionFilter()(message))
        message.bot.get_chat.assert_not_awaited()

    async def test_owner_username_match_requires_complete_username(self):
        message = self.message(
            "hello @ownernameExtra",
            bot=SimpleNamespace(
                get_chat=AsyncMock(return_value=SimpleNamespace(username="ownername"))
            ),
        )
        with patch("zina.developer_alerts.OWNER_IDS", {123}):
            self.assertFalse(await OwnerMentionFilter()(message))
        message.bot.get_chat.assert_awaited_once_with(123)

    async def test_exact_configured_owner_username_is_detected(self):
        message = self.message(
            "hello @ownername!",
            bot=SimpleNamespace(
                get_chat=AsyncMock(return_value=SimpleNamespace(username="ownername"))
            ),
        )
        with patch("zina.developer_alerts.OWNER_IDS", {123}):
            self.assertTrue(await OwnerMentionFilter()(message))

    async def test_owner_mention_handler_is_filtered_and_yields_after_alert(self):
        handler = next(
            item for item in developer_alerts_router.message.handlers
            if item.callback is owner_mention_monitor
        )
        self.assertTrue(any(isinstance(item.callback, OwnerMentionFilter) for item in handler.filters))

        message = self.message("@ownername")
        with (
            patch("zina.developer_alerts._format_person", new=AsyncMock(return_value="sender")),
            patch("zina.developer_alerts._chat_link", return_value="https://t.me/test"),
            patch("zina.developer_alerts._send_owner_dm", new=AsyncMock()) as send_dm,
            patch("zina.developer_alerts._group_alert", new=AsyncMock()) as group_alert,
            self.assertRaises(SkipHandler),
        ):
            await owner_mention_monitor(message)
        send_dm.assert_awaited_once()
        group_alert.assert_awaited_once()

    async def test_welcome_greeting_uses_escaped_group_title(self):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-10055, title="أصدقاء <المدينة>"),
            new_chat_members=[SimpleNamespace(id=2, is_bot=False, full_name="عضو جديد", username=None)],
            bot=SimpleNamespace(
                get_user_profile_photos=AsyncMock(return_value=SimpleNamespace(total_count=0, photos=[])),
                send_message=AsyncMock(),
                send_photo=AsyncMock(),
            ),
        )
        with (
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(1,))),
        ):
            await welcome(message)
        greeting = message.bot.send_message.await_args.args[1]
        self.assertIn("نورت <b>أصدقاء &lt;المدينة&gt;</b>", greeting)
        self.assertIn("حيا وقوا يا <b>عضو جديد</b>", greeting)
        self.assertNotIn("أهلاً بك في زينا", greeting)

    async def test_moderation_cannot_ban_or_mute_member_with_zeena_rank(self):
        target = SimpleNamespace(id=88, full_name="عضو برتبة")
        bot = SimpleNamespace(
            ban_chat_member=AsyncMock(),
            restrict_chat_member=AsyncMock(),
            set_message_reaction=AsyncMock(),
        )
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-10055, type="supergroup", title="Test group"),
            from_user=SimpleNamespace(id=55, is_bot=False),
            text=".حظر",
            caption=None,
            entities=[],
            caption_entities=[],
            message_id=88,
            reply_to_message=SimpleNamespace(from_user=target),
            bot=bot,
            reply=AsyncMock(),
        )
        with (
            patch("zina.handlers.ensure_group", new=AsyncMock()),
            patch("zina.handlers.one", new=AsyncMock(return_value=(0, 0))),
            patch("zina.handlers.all_rows", new=AsyncMock(return_value=[])),
            patch("zina.handlers.execute", new=AsyncMock()),
            patch("zina.handlers.record_message_activity", new=AsyncMock()),
            patch("zina.handlers.require_moderator", new=AsyncMock(return_value=True)),
            patch("zina.handlers.require_moderation_role", new=AsyncMock(return_value=True)),
            patch("zina.handlers.target_reply", new=AsyncMock(return_value=target)),
            patch("zina.handlers.get_role", new=AsyncMock(return_value="مميز")),
        ):
            await handlers_module.text_handler(message)
        message.reply.assert_awaited_once()
        self.assertIn("صاحب رتبة زينا", message.reply.await_args.args[0])
        bot.ban_chat_member.assert_not_awaited()
        bot.restrict_chat_member.assert_not_awaited()

    async def test_member_add_tracking_does_not_block_welcome_router(self):
        message = self.message("", bot=SimpleNamespace())
        message.from_user = SimpleNamespace(id=1, is_bot=False)
        message.new_chat_members = [SimpleNamespace(id=2, is_bot=False)]
        with (
            patch("zina.rank_commands.execute", new=AsyncMock()) as execute,
            self.assertRaises(SkipHandler),
        ):
            await record_added_members(message)
        self.assertEqual(execute.await_count, 2)
        self.assertEqual(execute.await_args_list[0].args[0],
            "INSERT INTO user_group_directory(chat_id,user_id,username,display_name) "
            "VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET "
            "username=excluded.username,display_name=excluded.display_name,updated_at=CURRENT_TIMESTAMP",
        )
        self.assertEqual(execute.await_args_list[0].args[1], (-10055, 2, None, ""))
        self.assertEqual(
            execute.await_args_list[1].args,
            (
                "INSERT OR IGNORE INTO contact_additions(chat_id,added_user_id,added_by) VALUES(?,?,?)",
                (-10055, 2, 1),
            ),
        )

    async def test_start_reaches_core_router_and_builds_buttons(self):
        dispatcher = Dispatcher()
        dispatcher.include_router(developer_alerts_router)
        dispatcher.include_router(core_router)

        bot = Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        update = Update(
            update_id=10,
            message=Message(
                message_id=1,
                date=datetime.now(UTC),
                chat=Chat(id=55, type="private"),
                from_user=User(id=55, is_bot=False, first_name="Tester"),
                text="/start",
            ),
        )
        answer = AsyncMock()
        get_me = AsyncMock(return_value=SimpleNamespace(username="zeena_bot"))
        try:
            with patch.object(Message, "answer", answer), patch.object(Bot, "get_me", get_me):
                await dispatcher.feed_update(bot, update)
            answer.assert_awaited_once()
            keyboard = answer.await_args.kwargs["reply_markup"]
            buttons = [button for row in keyboard.inline_keyboard for button in row]
            self.assertEqual(len(buttons), 2)
            self.assertEqual(buttons[0].callback_data, "cmdmenu:home")
            self.assertIn("startgroup=true", buttons[1].url)
        finally:
            await bot.session.close()

    async def test_help_opens_the_paginated_commands_menu_without_developer_section(self):
        message = SimpleNamespace(answer=AsyncMock())
        await help_command(message)
        keyboard = message.answer.await_args.kwargs["reply_markup"]
        callbacks = {
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        }
        self.assertIn("cmdmenu:0:section:moderation", callbacks)
        self.assertNotIn("cmdmenu:0:section:developers", callbacks)


if __name__ == "__main__":
    unittest.main()
