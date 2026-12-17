"""R61: حساب نايا ينضاف لقروب/قناة زينا مو فيها ← ترسل «التحكم فيني عن طريق بوت زينا…» وتطلع."""
import contextlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import developer_blocks as DB_
from zina.social import control, service, voice_call


def _chat(chat_id, kind):
    return SimpleNamespace(id=chat_id, type=SimpleNamespace(value=kind))


class _Client:
    def __init__(self, chats):
        self.chats = chats

    async def get_dialogs(self):
        for chat in self.chats:
            yield SimpleNamespace(chat=chat)


class NayaOnlyWithZeenaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        control._PRESENT_OK.clear()
        control._EXPLAINED.clear()

    async def run_check(self, chats, present):
        bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="z3_3nbot")))
        sent = []

        async def fake_send(chat_id, text, **kw):
            sent.append((chat_id, text))
            return 1

        async def fake_present(_bot, chat_id):
            return present.get(chat_id)

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(service, "READY", True))
            stack.enter_context(patch.object(service, "CLIENT", _Client(chats)))
            stack.enter_context(patch.object(service, "send", new=fake_send))
            stack.enter_context(patch.object(service, "leave", new=AsyncMock()))
            stack.enter_context(patch.object(voice_call, "leave", new=AsyncMock()))
            stack.enter_context(patch.object(control, "zeena_present", new=fake_present))
            stack.enter_context(patch.object(control.asyncio, "sleep", new=AsyncMock()))
            stack.enter_context(patch.object(DB_, "blocked_chats", new=AsyncMock(return_value={-40})))
            gone = await control.leave_where_zeena_absent(bot)
            left = sorted(c.args[0] for c in service.leave.await_args_list)
        return gone, left, sent

    async def test_leaves_groups_and_channels_without_zeena_with_message(self):
        chats = [_chat(-10, "supergroup"), _chat(-20, "channel"), _chat(-30, "supergroup"), _chat(-40, "group"),
                 _chat(-50, "supergroup"), _chat(7, "private")]
        present = {-10: False, -20: False, -30: True, -50: None}
        gone, left, sent = await self.run_check(chats, present)
        self.assertEqual(gone, 2)
        self.assertEqual(left, [-20, -10])                   # زينا موجودة/ما ندري/ممنوعة/خاص ← ما تطلع
        self.assertEqual(len(sent), 2)
        text = sent[0][1]
        self.assertIn("عن طريق بوت زينا @z3_3nbot", text)
        self.assertIn("مشرفة", text)
        self.assertIn("تفعيل نايا", text)

    async def test_zeena_present_is_cached(self):
        calls = []

        async def present(_bot, chat_id):
            calls.append(chat_id)
            return True
        with patch.object(control, "zeena_present", new=present):
            await control.check_chat(SimpleNamespace(), -30)
            await control.check_chat(SimpleNamespace(), -30)
        self.assertEqual(calls, [-30])

    async def test_message_sent_once_per_chat(self):
        chats = [_chat(-10, "supergroup")]
        await self.run_check(chats, {-10: False})
        _, _, sent = await self.run_check(chats, {-10: False})
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
