"""المساعد يطلع من القروب بعد 5 دقايق من انتهاء التشغيل."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.enums import ChatMemberStatus

from zina.music import engine as E


def track(title):
    return E.Track(title=title, url=f"https://x/{title}", duration=100, requester="u", requester_id=1)


class AutoLeaveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = SimpleNamespace(pause=AsyncMock(), resume=AsyncMock(), play=AsyncMock(),
                                     leave_call=AsyncMock())
        self.assistant = SimpleNamespace(leave_chat=AsyncMock())
        self.member_status = ChatMemberStatus.MEMBER
        self.bot = SimpleNamespace(get_chat_member=AsyncMock(
            side_effect=lambda chat, user: SimpleNamespace(status=self.member_status)))
        self.patches = [
            patch.object(E, "CALLS", self.calls),
            patch.object(E, "ASSISTANT", self.assistant),
            patch.object(E, "BOT", self.bot),
            patch.object(E, "ASSISTANT_ID", 6718096038),
            patch.object(E, "ASSISTANT_LEAVE_SECONDS", 0.05),
            patch.object(E, "KEEP_IN_CALL", lambda chat_id: False),
            patch.object(E, "send", new=AsyncMock()),
            patch.object(E, "edit", new=AsyncMock(return_value=True)),
            patch.object(E, "delete", new=AsyncMock()),
            patch.object(E, "prepare", new=AsyncMock(return_value="/tmp/x.m4a")),
            patch.object(E, "resolve_stream", new=AsyncMock(side_effect=RuntimeError("offline"))),   # R83: طريق الملف
            patch.object(E, "record_play", new=lambda track: None),
            patch.object(E, "ensure_assistant", new=AsyncMock()),
        ]
        for p in self.patches:
            p.start()
        self.st = E.get_state(-7)
        E.ASSISTANT_READY.add(-7)

    async def asyncTearDown(self):
        for chat_id in list(E._LEAVE_TASKS):
            E.cancel_auto_leave(chat_id)
        await E.cancel_background()          # R83
        for p in reversed(self.patches):
            p.stop()
        E.STATES.pop(-7, None)
        E.ASSISTANT_READY.discard(-7)

    async def test_leaves_group_after_queue_finishes(self):
        self.st.current = track("A")
        await E.play_next(-7)                      # آخر أغنية خلصت
        self.assertIsNone(self.st.current)
        self.assistant.leave_chat.assert_not_awaited()   # مو فوراً
        await asyncio.sleep(0.15)
        self.assistant.leave_chat.assert_awaited_once_with(-7)
        self.assertNotIn(-7, E.ASSISTANT_READY)    # المرة الجاية يرجع يدخل برابط الدعوة

    async def test_new_song_before_timeout_cancels_leaving(self):
        self.st.current = track("A")
        await E.play_next(-7)
        await asyncio.sleep(0.02)
        await E.enqueue(-7, track("B"), None)       # أحد طلب أغنية قبل الخمس دقايق
        self.assertEqual(self.st.current.title, "B")
        await asyncio.sleep(0.15)
        self.assistant.leave_chat.assert_not_awaited()

    async def test_stop_command_also_schedules_leaving(self):
        self.st.current = track("A")
        await E.control(-7, "stop")
        await asyncio.sleep(0.15)
        self.assistant.leave_chat.assert_awaited_once_with(-7)

    async def test_stays_when_admin_or_swear_monitor_or_playing(self):
        self.member_status = ChatMemberStatus.ADMINISTRATOR
        self.assertFalse(await E.auto_leave_now(-7))
        self.member_status = ChatMemberStatus.MEMBER
        with patch.object(E, "KEEP_IN_CALL", lambda chat_id: True):
            self.assertFalse(await E.auto_leave_now(-7))
        self.st.current = track("A")
        self.assertFalse(await E.auto_leave_now(-7))
        self.assistant.leave_chat.assert_not_awaited()
        self.st.current = None
        self.assertTrue(await E.auto_leave_now(-7))

    async def test_zero_minutes_disables(self):
        with patch.object(E, "ASSISTANT_LEAVE_SECONDS", 0):
            E.schedule_auto_leave(-7)
        self.assertNotIn(-7, E._LEAVE_TASKS)

    async def test_failed_request_still_leaves_later(self):
        E.prepare.side_effect = E.MusicError("x")
        await E.enqueue(-7, track("Bad"), None)
        await asyncio.sleep(0.15)
        self.assistant.leave_chat.assert_awaited_once_with(-7)


if __name__ == "__main__":
    unittest.main()
