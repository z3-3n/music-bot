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
from zina.handlers import help_command, router as core_router
from zina.rank_commands import record_added_members


class RouterPropagationTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def message(text, *, chat_type="group", entities=None, caption_entities=None, bot=None):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=55, is_bot=False),
            chat=SimpleNamespace(id=-10055, type=chat_type, title="Test group"),
            text=text,
            caption=None,
            entities=entities or [],
            caption_entities=caption_entities or [],
            bot=bot or SimpleNamespace(get_chat=AsyncMock()),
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
