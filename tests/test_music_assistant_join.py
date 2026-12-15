"""الجولة 32: «❌ فشل التجهيز: 'ChatInviteJoinResultOk' object has no attribute 'chats'».

خلل بمكتبة pyrogrammod: المساعد ينضم فعلاً بس المكتبة تطيح وهي تقرا الرد. الحين التشغيل يكمل بنفس الأمر.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina.music import engine as E

CHAT = -100321
JOIN_BUG = AttributeError("'ChatInviteJoinResultOk' object has no attribute 'chats'")


class AssistantJoinTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        E.ASSISTANT_READY.discard(CHAT)

    def tearDown(self):
        E.ASSISTANT_READY.discard(CHAT)

    def _bot(self, statuses):
        return SimpleNamespace(
            get_chat_member=AsyncMock(side_effect=[SimpleNamespace(status=s) for s in statuses]),
            get_chat=AsyncMock(return_value=SimpleNamespace(username=None, invite_link="https://t.me/+abcDEF123")),
            export_chat_invite_link=AsyncMock(),
        )

    async def test_join_library_bug_still_continues_in_one_command(self):
        bot = self._bot(["left", "member"])                        # قبل: مغادر — بعد الانضمام: عضو
        assistant = SimpleNamespace(join_chat=AsyncMock(side_effect=JOIN_BUG), resolve_peer=AsyncMock())
        with (
            patch.object(E, "BOT", bot), patch.object(E, "ASSISTANT", assistant),
            patch.object(E, "ASSISTANT_ID", 777), patch.object(E.asyncio, "sleep", new=AsyncMock()),
        ):
            await E.ensure_assistant(CHAT)
        assistant.join_chat.assert_awaited_once_with("https://t.me/+abcDEF123")
        self.assertIn(CHAT, E.ASSISTANT_READY)

    async def test_join_bug_but_not_joined_gives_clear_message(self):
        bot = self._bot(["left", "left", "left", "left"])
        assistant = SimpleNamespace(join_chat=AsyncMock(side_effect=JOIN_BUG), resolve_peer=AsyncMock())
        with (
            patch.object(E, "BOT", bot), patch.object(E, "ASSISTANT", assistant),
            patch.object(E, "ASSISTANT_ID", 777), patch.object(E.asyncio, "sleep", new=AsyncMock()),
        ):
            with self.assertRaises(E.MusicError) as ctx:
                await E.ensure_assistant(CHAT)
        self.assertNotIn("ChatInviteJoinResultOk", str(ctx.exception))
        self.assertNotIn(CHAT, E.ASSISTANT_READY)


if __name__ == "__main__":
    unittest.main()
