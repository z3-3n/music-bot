"""الجولة 29: تنبيهات المطور + قناة المطور + قناة سجل القروب + تقرير النشاط اليومي."""
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite
from aiogram.enums import ChatMemberStatus

import zina.db as db_module
from zina import developer_alerts, group_reports, member_replies, owner_notify
from zina.db import SCHEMA, execute, one


def _bot(**extra):
    base = dict(
        get_chat=AsyncMock(return_value=SimpleNamespace(id=-1009000001, type="channel", title="Logs", username=None)),
        get_me=AsyncMock(return_value=SimpleNamespace(id=9000)),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status=ChatMemberStatus.ADMINISTRATOR)),
        send_message=AsyncMock(),
    )
    base.update(extra)
    return SimpleNamespace(**base)


def _message(text, bot=None, chat_id=-100555, user_id=77, **extra):
    return SimpleNamespace(
        text=text, bot=bot or _bot(), message_id=5,
        chat=SimpleNamespace(id=chat_id, type="supergroup", title="Group", username=None),
        from_user=SimpleNamespace(id=user_id, full_name="Someone", username=None, is_bot=False),
        reply=AsyncMock(), answer=AsyncMock(), **extra,
    )


class DbCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = f"{self.tmp.name}/z.sqlite3"
        self.db_patch = patch.object(db_module, "DB_PATH", self.path)
        self.db_patch.start()
        async with aiosqlite.connect(self.path) as conn:
            await conn.executescript(SCHEMA)
        developer_alerts._PENDING.clear()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()


class OwnerNotSpammedTests(unittest.IsolatedAsyncioTestCase):
    async def test_member_reply_keyword_does_not_dm_bot_owner(self):
        message = _message("كلمة", user_id=22)
        with patch("zina.config.OWNER_IDS", {77}):
            await member_replies._notify_reply_owner(message, 77)
        message.bot.send_message.assert_not_awaited()
        message.answer.assert_not_awaited()

    async def test_member_reply_keyword_still_dms_normal_members(self):
        message = _message("كلمة", user_id=22)
        with patch("zina.config.OWNER_IDS", {77}):
            await member_replies._notify_reply_owner(message, 33)
        message.bot.send_message.assert_awaited_once()
        self.assertEqual(message.bot.send_message.await_args.args[0], 33)

    async def test_owner_mention_goes_to_group_log_not_dm(self):
        message = _message("@owner", user_id=22)
        with (
            patch.object(developer_alerts, "_send_owner_dm", new=AsyncMock()) as dm,
            patch.object(developer_alerts, "_group_alert", new=AsyncMock()) as alert,
        ):
            with self.assertRaises(developer_alerts.SkipHandler):
                await developer_alerts.owner_mention_monitor(message)
        dm.assert_not_awaited()
        alert.assert_awaited_once()


class DestinationTests(DbCase):
    async def test_private_channel_by_numeric_id(self):
        self.assertEqual(developer_alerts._link_target("-1001234567890"), -1001234567890)
        message = _message("ضع قناة المطور -1009000001")
        with patch.object(developer_alerts, "OWNER_IDS", {77}):
            await developer_alerts.set_developer_alerts(message)
        row = await one("SELECT target_chat_id FROM developer_alert_destinations WHERE scope='developers'")
        self.assertEqual(row[0], -1009000001)
        message.bot.get_chat.assert_awaited_once_with(-1009000001)
        self.assertEqual(message.bot.send_message.await_args.args[0], -1009000001)    # منشور ترحيب بالقناة

    async def test_bare_command_then_forwarded_post(self):
        message = _message("ضع قناة السجل")
        with patch.object(developer_alerts, "power", new=AsyncMock(return_value=800)):
            await developer_alerts.set_group_alerts(message)
        self.assertIn("حوّل", message.reply.await_args.args[0])
        forwarded = _message("منشور", bot=message.bot,
                             forward_origin=SimpleNamespace(chat=SimpleNamespace(id=-1009000001)))
        self.assertTrue(await developer_alerts.PendingForwardFilter()(forwarded))
        await developer_alerts.pending_forward(forwarded)
        row = await one("SELECT target_chat_id FROM developer_alert_destinations WHERE scope='group' "
                        "AND source_chat_id=-100555")
        self.assertEqual(row[0], -1009000001)
        self.assertFalse(await developer_alerts.PendingForwardFilter()(forwarded))      # مرة وحدة بس

    async def test_group_names_and_group_destination(self):
        group = SimpleNamespace(id=-1009000002, type="supergroup", title="Log group", username="log_group")
        message = _message("ضع قروب السجل @log_group", bot=_bot(get_chat=AsyncMock(return_value=group)))
        with patch.object(developer_alerts, "power", new=AsyncMock(return_value=800)):
            await developer_alerts.set_group_alerts(message)
        row = await one("SELECT source_chat_id,target_chat_id FROM developer_alert_destinations WHERE scope='group'")
        self.assertEqual(row, (-1009000002, -100555))      # R44: الرابط قروب ← هو المصدر، واللي انكتب فيه الأمر الوجهة
        dev = _message("ضع قروب المطور -1009000002", bot=_bot(get_chat=AsyncMock(return_value=group)))
        with patch.object(developer_alerts, "OWNER_IDS", {77}):
            await developer_alerts.set_developer_alerts(dev)
        row = await one("SELECT target_chat_id FROM developer_alert_destinations WHERE scope='developers'")
        self.assertEqual(row[0], -1009000002)
        for text in ("ضع قروب السجل", "حذف قروب السجل", "ضع قروب المطور", "حذف قروب المطور", "ضع قناة السجل @x_chan"):
            pattern = (developer_alerts.GROUP_SET_RE, developer_alerts.GROUP_DEL_RE,
                       developer_alerts.DEV_SET_RE, developer_alerts.DEV_DEL_RE)
            self.assertTrue(any(p.match(text) for p in pattern), text)

    def test_only_group_log_is_in_zeena_features(self):
        from zina import command_menu

        children = command_menu.NODES["feat"].children
        self.assertIn("f_log", children)
        self.assertIn("ضع قروب السجل", command_menu.NODES["f_log"].text)
        self.assertNotIn("المطور", command_menu.NODES["f_log"].text)

    async def test_group_log_needs_basic_or_creator(self):
        bot = _bot(get_chat_member=AsyncMock(return_value=SimpleNamespace(status=ChatMemberStatus.MEMBER)))
        message = _message("ضع قناة السجل @logs_channel", bot=bot)
        with patch.object(developer_alerts, "power", new=AsyncMock(return_value=500)):
            await developer_alerts.set_group_alerts(message)
        self.assertIsNone(await one("SELECT 1 FROM developer_alert_destinations"))
        self.assertIn("الأساسي", message.reply.await_args.args[0])

    async def test_developer_channel_owner_only_and_delete(self):
        message = _message("ضع قناة المطور @x_channel", user_id=5)
        with patch.object(developer_alerts, "OWNER_IDS", {77}):
            await developer_alerts.set_developer_alerts(message)
            self.assertIsNone(await one("SELECT 1 FROM developer_alert_destinations"))
            await execute("INSERT INTO developer_alert_destinations VALUES('developers',0,-1009000001,'L',NULL)")
            await developer_alerts.remove_developer_alerts(_message("حذف قناة المطور"))
        self.assertIsNone(await one("SELECT 1 FROM developer_alert_destinations"))

    async def test_bot_events_reach_developer_channel_and_dm(self):
        await execute("INSERT INTO developer_alert_destinations VALUES('developers',0,-1009000001,'L',NULL)")
        bot = _bot()
        with patch.object(owner_notify, "OWNER_IDS", {77}):
            self.assertTrue(await owner_notify._dm_owners(bot, "⛔ تم حظر زينا"))
        targets = [call.args[0] for call in bot.send_message.await_args_list]
        self.assertEqual(targets, [-1009000001, 77])

    async def test_shout_at_owner_reaches_developer_channel(self):
        await execute("INSERT INTO developer_alert_destinations VALUES('developers',0,-1009000001,'L',NULL)")
        message = _message("صيح", user_id=22)
        with patch.object(developer_alerts, "OWNER_IDS", {77}):
            await developer_alerts.notify_owner_shout(message.bot, message, 77)
            await developer_alerts.notify_owner_shout(message.bot, message, 33)     # مو المطور ← لا
        message.bot.send_message.assert_awaited_once()
        self.assertIn("صيح للمطور", message.bot.send_message.await_args.args[1])

    async def test_group_log_respects_disable(self):
        await execute("INSERT INTO developer_alert_destinations VALUES('group',-100555,-1009000001,'L',NULL)")
        bot = _bot()
        self.assertTrue(await developer_alerts.send_group_log(bot, -100555, "تقرير"))
        await execute("INSERT INTO group_alert_settings(chat_id,enabled) VALUES(-100555,0)")
        self.assertFalse(await developer_alerts.send_group_log(bot, -100555, "تقرير"))
        bot.send_message.assert_awaited_once()


class DailyReportTests(DbCase):
    async def test_daily_report_lists_top_members_and_actions(self):
        await execute("INSERT INTO developer_alert_destinations VALUES('group',-100555,-1009000001,'L',NULL)")
        await execute("INSERT INTO user_group_directory(chat_id,user_id,display_name) VALUES(-100555,11,'Ali')")
        now = time.time()
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - 3600))
        for i in range(3):
            await execute("INSERT INTO points_ledger(chat_id,user_id,delta,reason,tx_key,created_at) "
                          "VALUES(-100555,11,1,'مشاركة برسالة',?,?)", (f"a{i}", when))
        await execute("INSERT INTO points_ledger(chat_id,user_id,delta,reason,tx_key,created_at) "
                      "VALUES(-100555,12,1,'مشاركة برسالة','b',?)", (when,))
        await execute("INSERT INTO audit(chat_id,actor,action,target,created_at) VALUES(-100555,1,'ban',12,?)", (when,))
        await execute("INSERT INTO audit(chat_id,actor,action,target,created_at) "
                      "VALUES(-100555,1,'رفع رتبة مدير',12,?)", (when,))
        text = await group_reports.build(-100555, now - 86400, now)
        self.assertIn("الرسائل: 4", text)
        self.assertIn("المتفاعلين: 2", text)
        self.assertIn('tg://user?id=11">Ali</a> — 3', text)
        self.assertIn("حظر 1", text)
        self.assertIn("رفع رتب 1", text)
        self.assertIsNone(await group_reports.build(-100777, now - 86400, now))       # يوم فاضي ← ما يرسل

    async def test_tick_sends_once_per_day_in_the_night_window(self):
        await execute("INSERT INTO developer_alert_destinations VALUES('group',-100555,-1009000001,'L',NULL)")
        bot = _bot()
        with (
            patch("zina.social.stars.local_hour", return_value=1),
            patch.object(group_reports, "build", new=AsyncMock(return_value="📊 تقرير")),
        ):
            self.assertEqual(await group_reports.tick(bot), 1)
            self.assertEqual(await group_reports.tick(bot), 0)
        with patch("zina.social.stars.local_hour", return_value=14):
            await execute("DELETE FROM group_daily_reports")
            self.assertEqual(await group_reports.tick(bot), 0)                       # بالنهار ما يرسل
        bot.send_message.assert_awaited_once_with(-1009000001, "📊 تقرير", disable_web_page_preview=True)


if __name__ == "__main__":
    unittest.main()


class DispatcherRoutingTests(__import__("dispatcher_harness").DispatcherHarness):
    async def test_commands_reach_their_handlers(self):
        from dispatcher_harness import OWNER_ID
        from aiogram.types import User

        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        await self.say(owner, "ضع قناة السجل")              # مالك القروب (creator)
        self.assertTrue(any("حوّل" in (t or "") for t in self.replies()), self.replies())
        self.calls.clear()
        await self.say(self.member(), "ضع قناة السجل")
        self.assertTrue(any("الأساسي" in (t or "") for t in self.replies()), self.replies())
        self.calls.clear()
        with patch.object(developer_alerts, "OWNER_IDS", {OWNER_ID}):
            await self.say(owner, "حذف قروب المطور")
        self.assertTrue(any("إشعارات المطور" in (t or "") for t in self.replies()), self.replies())
        self.calls.clear()
        await self.say(owner, "ضع قروب السجل")
        self.assertTrue(any("حوّل" in (t or "") for t in self.replies()), self.replies())
