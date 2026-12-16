"""R59: حد الدقيقة بالصوت ما يوقف «نايا صوت» 10 دقايق، والرسالة تقول متى يرجع الصوت."""
import time
import unittest
from unittest.mock import patch

from zina.social import tts


class _Resp:
    def __init__(self, text, status=429):
        self.status_code, self.text = status, text


MINUTE = ('{"error":{"code":429,"details":[{"violations":[{"quotaId":"GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},'
          '{"@type":"type.googleapis.com/google.rpc.RetryInfo","retryDelay":"23s"}]}}')
DAY = '{"error":{"details":[{"violations":[{"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}'


class QuotaTests(unittest.TestCase):
    def setUp(self):
        tts.LAST_QUOTA.update(kind="", until=0.0)

    def tearDown(self):
        tts.LAST_QUOTA.update(kind="", until=0.0)

    def test_say_failure_tells_when_voice_returns(self):
        tts.LAST_QUOTA.update(kind="day", until=time.time() + 3 * 3600 + 60)
        self.assertIn("بعد 3 ساعة", tts.quota_message())

    def test_minute_limit_waits_only_what_google_says(self):
        self.assertEqual(tts._quota_cooldown(_Resp(MINUTE)), 23.0)
        self.assertRegex(tts.quota_message(), r"2[23] ثانية")
        self.assertIn("ثانية", tts.quota_message())

    def test_day_limit_waits_until_reset(self):
        wait = tts._quota_cooldown(_Resp(DAY))
        self.assertGreater(wait, 0)
        self.assertLessEqual(wait, 86400)
        self.assertIn("11 الصبح", tts.quota_message())

    def test_reset_is_8_utc(self):
        base = 1_800_000_000 - (1_800_000_000 % 86400)          # نص الليل UTC
        self.assertEqual(tts.seconds_to_daily_reset(base + 7 * 3600), 3600)
        self.assertEqual(tts.seconds_to_daily_reset(base + 9 * 3600), 23 * 3600)

    def test_no_quota_problem_no_message(self):
        self.assertIsNone(tts.quota_message())
        tts.LAST_QUOTA.update(kind="minute", until=time.time() - 1)
        self.assertIsNone(tts.quota_message())


class DetailTests(unittest.TestCase):
    def test_detail_shows_quota_and_limit(self):
        body = DAY.replace('"quotaId"', '"quotaValue":"10","quotaId"')
        self.assertEqual(tts.quota_detail(_Resp(body)), "GenerateRequestsPerDayPerProjectPerModel-FreeTier · الحد 10")
        zero = tts.quota_detail(_Resp('{"message":"Quota exceeded ... limit: 0, model: x"}'))
        self.assertIn("صفر", zero)


class ProbeHintTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_key_gets_hint_and_minute_reason(self):
        class Client:
            async def post(self, *a, **kw):
                return _Resp(MINUTE)

        with patch.object(tts, "_shared_client", return_value=Client()):
            lines = await tts.probe_voice({"GEMINI_API_KEY": "k1"})
        self.assertIn("حد الدقيقة", lines[0])
        self.assertIn("GEMINI_API_KEY_2", lines[-1])
        self.assertNotIn("k1", " ".join(lines))


if __name__ == "__main__":
    unittest.main()
