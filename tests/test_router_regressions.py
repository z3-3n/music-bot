import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import Chat, Message, Update, User

from zina.developer_alerts import (
    OwnerMentionFilter,
    owner_mention_monitor,
    router as developer_alerts_router,
)
from zina.handlers import (
    BOT_CALL_PATTERN,
    BOT_CHANNEL_URL,
    ZEENA_PROFILE_PATTERN,
    bot_call_reply,
    help_command,
    router as core_router,
    settings_callback,
    settings_keyboard,
    start_settings_callback,
    submenu_keyboard,
    zeena_profile_call,
)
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
        self.assertIn("zina:security", callbacks)
        self.assertIn("zina:toggle:welcome", callbacks)
        query.answer.assert_awaited_once()

    async def test_settings_callback_denies_non_manager_before_database_access(self):
        query = SimpleNamespace(
            message=SimpleNamespace(chat=SimpleNamespace(id=-10055, type="group")),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:toggle:welcome",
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

    async def test_settings_toggle_persists_and_refreshes_current_action(self):
        query = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-10055, type="group"),
                edit_text=AsyncMock(),
            ),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(),
            data="zina:toggle:welcome",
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
        self.assertIn("🩵 تشغيل الترحيب", labels)
        query.answer.assert_awaited_once_with("تم حفظ الإعداد.")

    def test_settings_keyboard_callbacks_have_matching_routes(self):
        callbacks = {
            button.callback_data
            for keyboard in (
                settings_keyboard((1, 1, 0)),
                *(submenu_keyboard(section, (1, 1, 0)) for section in (
                    "security", "moderation", "roles", "rules", "responses",
                    "welcome", "links", "ai", "fun", "points", "locks", "stats",
                )),
            )
            for row in keyboard.inline_keyboard
            for button in row
        }
        route_actions = {
            "security", "moderation", "roles", "rules", "responses", "welcome",
            "links", "ai", "fun", "points", "locks", "stats", "refresh",
            "toggle:welcome", "toggle:antiflood", "toggle:anti_links",
            "bot_permissions", "moderation_info", "roles_list", "roles_info",
            "locks_list", "locks_info", "edit_rules", "show_rules", "add_reply",
            "delete_reply", "ai_toggle", "ai_info", "fun_info", "points_me",
            "points_top", "points_info",
        }
        self.assertTrue(all(callback.startswith("zina:") for callback in callbacks))
        self.assertLessEqual(
            {callback.split(":", 1)[1] for callback in callbacks}, route_actions
        )

    async def test_unrelated_messages_do_not_match_owner_alert_filter(self):
        message = self.message("ordinary group message")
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
        ):
            with self.assertRaises(SkipHandler):
                await owner_mention_monitor(message)
        send_dm.assert_awaited_once()
        group_alert.assert_awaited_once()

    async def test_member_add_tracking_does_not_block_welcome_router(self):
        message = self.message("", bot=SimpleNamespace())
        message.from_user = SimpleNamespace(id=1, is_bot=False)
        message.new_chat_members = [SimpleNamespace(id=2, is_bot=False)]
        with patch("zina.rank_commands.execute", new=AsyncMock()) as execute:
            with self.assertRaises(SkipHandler):
                await record_added_members(message)
        execute.assert_awaited_once_with(
            "INSERT OR IGNORE INTO contact_additions(chat_id,added_user_id,added_by) VALUES(?,?,?)",
            (-10055, 2, 1),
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
                date=datetime.now(timezone.utc),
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
            self.assertEqual(buttons[0].callback_data, "zinastart:settings")
            self.assertIn("startgroup=true", buttons[1].url)
        finally:
            await bot.session.close()

    async def test_help_text_uses_a_real_newline_after_owner_alerts(self):
        message = SimpleNamespace(answer=AsyncMock())
        await help_command(message)
        text = message.answer.await_args.args[0]
        self.assertIn(
            "(للأساسي أو مالك المجموعة/القناة).\n<b>القوانين والردود:</b>",
            text,
        )
        self.assertNotIn(r"\n<b>القوانين والردود:</b>", text)


if __name__ == "__main__":
    unittest.main()
