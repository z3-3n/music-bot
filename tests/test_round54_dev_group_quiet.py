"""R54: قروب المطورين ما توصله إنذارات كل القروبات (الإجراءات الإدارية وتعديل الإعدادات/التثبيت) —
تروح لسجل القروب نفسه بس. «نادي المطور» و«صيح» وإضافة/إزالة زينا تبقى توصل."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import developer_alerts as da


def _chat():
    return SimpleNamespace(id=-1001234567890, title="قروب", username=None, type="supergroup")


def _user(uid=5):
    return SimpleNamespace(id=uid, full_name="عضو", username=None)


class DevGroupQuietTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_action_goes_to_group_log_only(self):
        with patch.object(da, "_send_dev_channel", new=AsyncMock()) as dev, \
                patch.object(da, "_group_alert", new=AsyncMock()) as group:
            await da.notify_group_event(object(), _chat(), _user(), _user(6), "تحذير")
        group.assert_awaited_once()
        dev.assert_not_awaited()

    async def test_pin_and_rename_go_to_group_log_only(self):
        message = SimpleNamespace(chat=_chat(), from_user=_user(), bot=object(), new_chat_title=None,
                                  new_chat_photo=None, delete_chat_photo=None, pinned_message=object())
        with patch.object(da, "_send_dev_channel", new=AsyncMock()) as dev, \
                patch.object(da, "_group_alert", new=AsyncMock()) as group:
            await da.group_settings_audit(message)
        group.assert_awaited_once()
        dev.assert_not_awaited()

    async def test_shout_still_reaches_dev_group(self):
        message = SimpleNamespace(chat=_chat(), from_user=_user())
        owner = next(iter(da.OWNER_IDS), 1)
        with patch.object(da, "OWNER_IDS", {owner}), \
                patch.object(da, "_send_dev_channel", new=AsyncMock()) as dev:
            await da.notify_owner_shout(object(), message, owner)
        dev.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
