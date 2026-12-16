"""R58: منشورات القناة المربوطة (Telegram 777000) والمشرف المخفي مو «مخالفة»، تقرير الإجراء بدون «غير معروفغير محدد»،
وزر «👁 مراقبة القروبات» بقسم Dev."""
import datetime
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import Chat, Message, User

from zina import command_locks, command_menu
from zina import developer_alerts as da

GROUP = Chat(id=-1004474549996, type="supergroup", title="g")
CHANNEL = Chat(id=-1009998887776, type="channel", title="قناة")
TELEGRAM = User(id=777000, is_bot=False, first_name="Telegram")
ANON = User(id=1087968824, is_bot=True, first_name="Group", username="GroupAnonymousBot")
MEMBER = User(id=5, is_bot=False, first_name="m")


def _msg(user, **kw):
    return Message(message_id=1, date=datetime.datetime.now(), chat=GROUP, from_user=user,
                   text="https://t.me/x", **kw)


class ChannelPostTests(unittest.TestCase):
    def test_linked_channel_and_anonymous_admin_skipped(self):
        self.assertTrue(command_locks.is_channel_or_anonymous_admin(_msg(TELEGRAM, sender_chat=CHANNEL,
                                                                         is_automatic_forward=True)))
        self.assertTrue(command_locks.is_channel_or_anonymous_admin(_msg(TELEGRAM, sender_chat=CHANNEL)))  # تعديل
        self.assertTrue(command_locks.is_channel_or_anonymous_admin(_msg(ANON, sender_chat=GROUP)))

    def test_member_and_send_as_own_channel_still_checked(self):
        self.assertFalse(command_locks.is_channel_or_anonymous_admin(_msg(MEMBER)))
        own = User(id=136817688, is_bot=True, first_name="Channel")
        self.assertFalse(command_locks.is_channel_or_anonymous_admin(_msg(own, sender_chat=CHANNEL)))


class EditedChannelPostTests(unittest.IsolatedAsyncioTestCase):
    async def test_edited_channel_post_not_deleted_or_reported(self):
        from zina import handlers

        message = _msg(TELEGRAM, sender_chat=CHANNEL, is_automatic_forward=True)
        with patch.object(handlers, "protection_is_enabled", new=AsyncMock(return_value=True)) as enabled, \
                patch.object(handlers, "notify_group_event", new=AsyncMock()) as notify:
            await handlers.edited_message_protection(message)
        enabled.assert_not_awaited()
        notify.assert_not_awaited()


class ReportTextTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_target_shows_dash(self):
        with patch.object(da, "_group_alert", new=AsyncMock()) as group:
            await da.notify_group_event(object(), SimpleNamespace(id=GROUP.id, title="g", username=None),
                                        SimpleNamespace(id=5, full_name="m", username=None), None, "x")
        text = group.await_args.args[2]
        self.assertNotIn("غير معروفغير محدد", text)
        self.assertIn("المستهدف: —", text)


class DevMenuTests(unittest.TestCase):
    def test_watch_button_in_dev(self):
        self.assertIn("d_watch", command_menu.NODES["dev"].children)
        body = str(command_menu.NODES["d_watch"])
        for command in ("قروبات الموضوعات", "مراقبة قروب", "القروبات المراقبة", "الغاء مراقبة قروب"):
            self.assertIn(f"<code>{command}</code>", body)
        self.assertIn("d_watch", command_menu.DEV_NODES)


if __name__ == "__main__":
    unittest.main()
