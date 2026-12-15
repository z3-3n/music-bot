"""الجولة 38: نايا تشتغل بس بالقروبات اللي فيها زينا — زينا تنطرد/تغادر/تنمنع ← نايا تتعطل وتطلع."""
import contextlib
import datetime
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import GetChatMember
from aiogram.types import Chat, ChatMemberAdministrator, ChatMemberLeft, ChatMemberUpdated, Update, User

from dispatcher_harness import OWNER_ID, DispatcherHarness
from zina import developer_blocks as DB_
from zina.social import control, service, settings, voice_call


def _patches():
    return [patch.object(service, "READY", True), patch.object(service, "leave", new=AsyncMock()),
            patch.object(voice_call, "leave", new=AsyncMock())]


class ZeenaGoneTests(unittest.IsolatedAsyncioTestCase):
    async def test_disables_and_leaves_group_and_call(self):
        with contextlib.ExitStack() as stack:
            for p in _patches():
                stack.enter_context(p)
            stack.enter_context(patch.object(settings, "ensure_loaded", new=AsyncMock()))
            off = stack.enter_context(patch.object(control, "_switch_off", new=AsyncMock()))
            settings.ENABLED.add(-100321)
            try:
                await control.zeena_gone(-100321)
            finally:
                settings.ENABLED.discard(-100321)
            off.assert_awaited_once_with(-100321, None)
            voice_call.leave.assert_awaited_once_with(-100321)
            service.leave.assert_awaited_once_with(-100321)

    async def test_presence_check_and_startup_sweep(self):
        forbidden = TelegramForbiddenError(method=GetChatMember(chat_id=1, user_id=1), message="kicked")
        bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=9)))
        statuses = {-1: SimpleNamespace(status="administrator"), -2: SimpleNamespace(status="left")}

        async def member(chat_id, _uid):
            if chat_id == -3:
                raise forbidden
            if chat_id == -5:
                raise RuntimeError("network")
            return statuses.get(chat_id, SimpleNamespace(status="member"))
        bot.get_chat_member = member
        self.assertTrue(await control.zeena_present(bot, -1))
        self.assertFalse(await control.zeena_present(bot, -2))
        self.assertFalse(await control.zeena_present(bot, -3))
        self.assertIsNone(await control.zeena_present(bot, -5))          # خطأ مؤقت ← ما تطلع
        with patch.object(settings, "ensure_loaded", new=AsyncMock()), \
                patch.object(settings, "ENABLED", {-1, -2, -3, -5}), \
                patch.object(DB_, "blocked_chats", new=AsyncMock(return_value={-4})), \
                patch.object(control.asyncio, "sleep", new=AsyncMock()), \
                patch.object(control, "zeena_gone", new=AsyncMock()) as gone:
            self.assertEqual(await control.sweep_zeena_absent(bot), 3)
        self.assertEqual(sorted(c.args[0] for c in gone.await_args_list), [-4, -3, -2])


class KickedEventTests(DispatcherHarness):
    async def asyncSetUp(self):
        self._p = patch.object(DB_, "OWNER_IDS", {OWNER_ID})
        self._p.start()
        DB_.reset_cache()
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._p.stop()
        DB_.reset_cache()

    def event(self, chat_id, new):
        me = User(id=999, is_bot=True, first_name="Zeena")
        admin = ChatMemberAdministrator(user=me, status="administrator", can_be_edited=False, is_anonymous=False,
                                        can_manage_chat=True, can_delete_messages=True, can_manage_video_chats=True,
                                        can_restrict_members=True, can_promote_members=False, can_change_info=True,
                                        can_invite_users=True, can_post_stories=False, can_edit_stories=False,
                                        can_delete_stories=False)
        left = ChatMemberLeft(user=me, status="left")
        return Update(update_id=next(self.ids), my_chat_member=ChatMemberUpdated(
            chat=Chat(id=chat_id, type="supergroup", title="G"), from_user=self.member(),
            date=datetime.datetime.now(), old_chat_member=admin if new == "left" else left,
            new_chat_member=left if new == "left" else admin))

    async def test_zeena_removed_makes_naya_leave_but_added_does_not(self):
        with patch.object(control, "spawn_zeena_gone") as gone:
            await self.dp.feed_update(self.bot, self.event(-100444, "added"))
            gone.assert_not_called()
            await self.dp.feed_update(self.bot, self.event(-100444, "left"))
            gone.assert_called_once_with(-100444)

    async def test_blocked_group_naya_leaves_too(self):
        await self.say_private(User(id=OWNER_ID, is_bot=False, first_name="Dev"), "منع زينا -1009998887")
        with patch.object(control, "zeena_gone", new=AsyncMock()) as gone, \
                patch.object(DB_, "owner_link", return_value="Dev"):
            await self.dp.feed_update(self.bot, self.event(-1009998887, "added"))
        gone.assert_any_await(-1009998887)
