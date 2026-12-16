"""الجولة 44: «ضع قروب الانذارات» ينكتب بالقروب الجديد + رابط القديم ← إنذارات القديم توصل الجديد.
و«ضع قروب المطور» يقبل الرابط الخاص (+) والآيدي بأي شكل والأمر لحاله داخل القروب."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.enums import ChatMemberStatus

from test_log_channels import DbCase, _bot, _message
from zina import developer_alerts as DA
from zina.db import execute, one

OLD = SimpleNamespace(id=-1007770001, type="supergroup", title="القروب الكبير", username="big_group")
NEW_ID = -1008880002


def _new_group_message(text, bot, user_id=77):
    message = _message(text, bot=bot, chat_id=NEW_ID, user_id=user_id)
    message.chat.title = "قروب الانذارات"
    return message


class LogDirectionTests(DbCase):
    async def test_written_in_new_group_with_old_group_link(self):
        bot = _bot(get_chat=AsyncMock(return_value=OLD))
        message = _new_group_message("ضع قروب الانذارات https://t.me/big_group", bot)
        with patch.object(DA, "power", new=AsyncMock(return_value=800)):
            await DA.set_group_alerts(message)
        row = await one("SELECT source_chat_id,target_chat_id FROM developer_alert_destinations WHERE scope='group'")
        self.assertEqual(row, (OLD.id, NEW_ID))
        self.assertIn("بتوصل هنا", message.reply.await_args.args[0])
        self.assertEqual(bot.send_message.await_args.args[0], NEW_ID)               # الترحيب بالقروب الجديد
        self.assertIn("القروب الكبير", bot.send_message.await_args.args[1])
        # إنذار من القروب القديم ← يروح للجديد
        bot.send_message.reset_mock()
        bot.get_chat_administrators = AsyncMock(return_value=[])
        await DA._group_alert(bot, OLD.id, "حظر عضو")
        self.assertEqual(bot.send_message.await_args.args[0], NEW_ID)

    async def test_must_manage_the_old_group(self):
        bot = _bot(get_chat=AsyncMock(return_value=OLD),
                   get_chat_member=AsyncMock(return_value=SimpleNamespace(status=ChatMemberStatus.ADMINISTRATOR)))
        message = _new_group_message("ضع قروب الانذارات -1007770001", bot)

        async def fake_power(_bot, chat_id, _user):
            return 1100 if chat_id == NEW_ID else 300                    # مالك القروب الجديد بس، مو القديم
        with patch.object(DA, "power", new=fake_power):
            await DA.set_group_alerts(message)
        self.assertIsNone(await one("SELECT 1 FROM developer_alert_destinations"))
        self.assertIn("مالك القروب القديم", message.reply.await_args.args[0])

    async def test_channel_destination_still_works_the_old_way(self):
        channel = SimpleNamespace(id=-1009000001, type="channel", title="Logs", username="logs_ch")
        message = _message("ضع قناة السجل @logs_ch", bot=_bot(get_chat=AsyncMock(return_value=channel)))
        with patch.object(DA, "power", new=AsyncMock(return_value=800)):
            await DA.set_group_alerts(message)
        row = await one("SELECT source_chat_id,target_chat_id FROM developer_alert_destinations WHERE scope='group'")
        self.assertEqual(row, (-100555, -1009000001))

    async def test_delete_from_either_group(self):
        await execute("INSERT INTO developer_alert_destinations VALUES('group',?,?,'N',NULL)", (OLD.id, NEW_ID))
        message = _new_group_message("حذف قروب الانذارات", _bot())
        with patch.object(DA, "power", new=AsyncMock(return_value=800)):
            await DA.remove_group_alerts(message)
        self.assertIsNone(await one("SELECT 1 FROM developer_alert_destinations"))

    async def test_ids_in_any_format(self):
        self.assertEqual(DA._any_id("-1001234567890"), -1001234567890)
        self.assertEqual(DA._any_id("1001234567890"), -1001234567890)
        self.assertEqual(DA._any_id("1234567890"), -1001234567890)
        self.assertIsNone(DA._any_id("abc"))


class DevGroupTests(DbCase):
    async def test_private_link_inside_the_dev_group_uses_this_group(self):
        here = SimpleNamespace(id=-100555, type="supergroup", title="قروب المطورين", username=None, invite_link=None)
        bot = _bot(get_chat=AsyncMock(return_value=here))
        message = _message("ضع قروب المطور https://t.me/+Ob34i_iwguczOTJk", bot=bot)
        with patch.object(DA, "OWNER_IDS", {77}), \
                patch("zina.developer_blocks._resolve_private_link", new=AsyncMock(return_value=None)):
            await DA.set_developer_alerts(message)
        row = await one("SELECT target_chat_id FROM developer_alert_destinations WHERE scope='developers'")
        self.assertEqual(row[0], -100555)
        self.assertIn("✅", message.reply.await_args.args[0])

    async def test_bare_command_inside_group_and_id_without_minus(self):
        here = SimpleNamespace(id=-100555, type="supergroup", title="قروب المطورين", username=None)
        bot = _bot(get_chat=AsyncMock(return_value=here))
        with patch.object(DA, "OWNER_IDS", {77}):
            await DA.set_developer_alerts(_message("ضع قروب المطور", bot=bot))
            self.assertEqual((await one("SELECT target_chat_id FROM developer_alert_destinations"))[0], -100555)
            await DA.set_developer_alerts(_message("ضع قروب المطور 1234567890", bot=bot))
        bot.get_chat.assert_awaited_with(-1001234567890)

    async def test_private_link_for_log_needs_id(self):
        bot = _bot(get_chat=AsyncMock(return_value=SimpleNamespace(id=NEW_ID, type="supergroup", invite_link=None)))
        message = _new_group_message("ضع قروب الانذارات https://t.me/+abcdEFG", bot)
        with patch.object(DA, "power", new=AsyncMock(return_value=800)), \
                patch("zina.developer_blocks._resolve_private_link", new=AsyncMock(return_value=None)):
            await DA.set_group_alerts(message)
        self.assertIn("/id", message.reply.await_args.args[0])
