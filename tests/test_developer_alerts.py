import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.enums import ChatMemberStatus

from zina.db import SCHEMA
from zina.developer_alerts import _link_target, call_developer, set_developer_alerts


class DeveloperAlertTests(unittest.TestCase):
    def test_public_destination_link_parsing(self):
        self.assertEqual(_link_target("@zeena_alerts"), "@zeena_alerts")
        self.assertEqual(_link_target("https://t.me/zeena_alerts"), "@zeena_alerts")
        self.assertEqual(_link_target("t.me/zeena_alerts"), "@zeena_alerts")
        self.assertIsNone(_link_target("https://t.me/+privateInvite"))
        self.assertIsNone(_link_target("not-a-link"))

    def test_alert_destination_schema_is_persistent(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(SCHEMA)
            columns = {
                row[1] for row in db.execute(
                    "PRAGMA table_info(developer_alert_destinations)"
                )
            }
            self.assertTrue(
                {"scope", "source_chat_id", "target_chat_id", "target_title", "target_username"}
                .issubset(columns)
            )
        finally:
            db.close()


class DeveloperAlertRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_can_set_public_group_as_developer_alert_destination(self):
        message = SimpleNamespace(
            text="ضع اشعارات المطورين @zeena_alerts",
            chat=SimpleNamespace(id=-1001, type="supergroup"),
            from_user=SimpleNamespace(id=77),
            bot=SimpleNamespace(
                get_chat=AsyncMock(return_value=SimpleNamespace(
                    id=-100500, type="supergroup", title="Alerts", username="zeena_alerts"
                )),
                get_me=AsyncMock(return_value=SimpleNamespace(id=9000)),
                get_chat_member=AsyncMock(return_value=SimpleNamespace(status=ChatMemberStatus.ADMINISTRATOR)),
                send_message=AsyncMock(),
            ),
            reply=AsyncMock(),
        )
        with (
            patch("zina.developer_alerts.OWNER_IDS", {77}),
            patch("zina.developer_alerts.execute", new=AsyncMock()) as execute,
        ):
            await set_developer_alerts(message)
        execute.assert_awaited_once()
        self.assertEqual(
            execute.await_args.args[1],
            ("developers", 0, -100500, "Alerts", "zeena_alerts"),
        )
        message.bot.get_chat.assert_awaited_once_with("@zeena_alerts")
        message.reply.assert_awaited_once()

    async def test_developer_call_is_forwarded_to_configured_destination(self):
        bot = SimpleNamespace(send_message=AsyncMock())
        message = SimpleNamespace(
            text="نادي المطور",
            chat=SimpleNamespace(id=-1001, type="supergroup", title="Source group", username=None),
            from_user=SimpleNamespace(id=22, full_name="Requester", username="requester"),
            message_id=55,
            bot=bot,
            reply=AsyncMock(),
        )
        with (
            patch("zina.developer_alerts.OWNER_IDS", {77}),
            patch("zina.developer_alerts.one", new=AsyncMock(return_value=(-100500,))) as one,
            patch("zina.developer_alerts._send_owner_dm", new=AsyncMock()),
        ):
            await call_developer(message)
        one.assert_awaited_once()
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], -100500)
        self.assertIn("نداء جديد للمطور", bot.send_message.await_args.args[1])
        self.assertIn("Requester", bot.send_message.await_args.args[1])
        message.reply.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
