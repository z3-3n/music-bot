"""R50: نايا ما تطلع من المكالمة وأنت موجود (كاتم بين الكلام) — تطلع بس لو فاضية أو كاتمين ومحد تكلم 3 دقايق."""
import time
import unittest
from unittest.mock import AsyncMock, patch

from zina.social import voice_call

NAYA, MEMBER = 900, 55


class StayWhenMutedTests(unittest.IsolatedAsyncioTestCase):
    async def check(self, rows, session):
        with patch.object(voice_call, "people", new=AsyncMock(return_value=rows)), \
                patch.object(voice_call, "_account_ids", return_value={NAYA}), \
                patch.object(voice_call.service, "ME_ID", 0):
            return await voice_call._check_people(session, time.monotonic())

    def session(self, joined_ago=600.0):
        return voice_call.Session(chat_id=-1001, joined_at=time.monotonic() - joined_ago)

    async def test_muted_between_talking_stays(self):
        session = self.session()
        session.active_at = time.monotonic() - 20          # تكلم قبل 20 ثانية وكتم
        session.empty_since = time.monotonic() - 120        # الفحص صادف وهو كاتم من دقيقتين
        self.assertTrue(await self.check([(MEMBER, True, 5), (NAYA, False, 9)], session))

    async def test_she_just_replied_stays(self):
        session = self.session()
        session.empty_since = time.monotonic() - 120
        session.convo[MEMBER] = time.monotonic() - 30       # ردت عليه قبل نص دقيقة
        self.assertTrue(await self.check([(MEMBER, True, 5)], session))

    async def test_she_is_speaking_stays(self):
        session = self.session()
        session.empty_since = time.monotonic() - 999
        session.speaking = True
        self.assertTrue(await self.check([(MEMBER, True, 5)], session))

    async def test_all_muted_and_silent_three_minutes_leaves(self):
        session = self.session()
        session.active_at = time.monotonic() - 200
        session.empty_since = time.monotonic() - 200
        self.assertFalse(await self.check([(MEMBER, True, 5)], session))

    async def test_nobody_left_leaves_after_a_minute_even_if_recent_talk(self):
        session = self.session()
        session.active_at = time.monotonic() - 10
        session.empty_since = time.monotonic() - 70
        self.assertFalse(await self.check([(NAYA, False, 9)], session))   # بس هي ← فاضية

    async def test_open_mic_resets(self):
        session = self.session()
        session.empty_since = time.monotonic() - 999
        self.assertTrue(await self.check([(MEMBER, False, 5)], session))
        self.assertIsNone(session.empty_since)

    def test_loud_voice_marks_activity(self):
        session = self.session()
        loud = (b"\xff\x7f\x00\x80" * 480)
        voice_call.feed_frame(session, 5, loud, 123.0)
        self.assertEqual(session.active_at, 123.0)

    def test_announce_mentions_three_minutes(self):
        self.assertIn("3 دقايق", voice_call.announce_text("invite", -1001))


if __name__ == "__main__":
    unittest.main()
