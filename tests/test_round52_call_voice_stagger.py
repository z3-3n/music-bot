"""R52: صوت المكالمة ما ينقطع بعد 5 ثواني — المفتاح الثاني يبدأ معه، وفحص صوت كل مفتاح."""
import asyncio
import base64
import unittest
from unittest.mock import patch

from zina.social import tts

ENV3 = {"GEMINI_API_KEY": "k1", "GEMINI_API_KEY_2": "k2", "GEMINI_API_KEY_3": "k3"}


class _Resp:
    def __init__(self, status=200, audio=True, text=""):
        self.status_code, self.audio, self.text = status, audio, text

    def json(self):
        data = base64.b64encode(b"\x10\x00" * 12000).decode() if self.audio else ""
        return {"steps": [{"content": [{"type": "audio", "mime_type": "audio/pcm", "data": data}]}]}


class _Client:
    def __init__(self, delays, answers=None):
        self.delays, self.answers, self.calls, self.finished = delays, answers or {}, [], []

    async def post(self, url, json=None, headers=None, **kw):
        key = headers["x-goog-api-key"]
        self.calls.append(key)
        await asyncio.sleep(self.delays.get(key, 0))
        self.finished.append(key)
        return self.answers.get(key) or _Resp()


def _reset():
    tts._USAGE.update(day="", count=0)
    tts._COOLED.clear()
    tts._SLOW.clear()
    tts._INFLIGHT.clear()


class StaggerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset()

    async def test_slow_key_not_cut_second_key_starts_with_it(self):
        """أول مفتاح ياخذ 0.3 (= أكثر من مهلة الانتظار) — ما ينقطع، والثاني يبدأ معه، وناخذ الأسرع."""
        client = _Client({"k1": 0.3, "k2": 0.05})
        with patch.object(tts, "_shared_client", return_value=client), patch.object(tts, "CALL_STAGGER", 0.1):
            wav = await tts.synthesize("هلا", ENV3, fast=True)
        self.assertGreater(tts.wav_seconds(wav), 0.2)
        self.assertEqual(client.calls, ["k1", "k2"])                  # k3 لـ«نايا صوت» ما انلمس
        self.assertEqual(client.finished[0], "k2")

    async def test_slow_but_only_key_still_answers(self):
        """قبل: كل مفتاح ينقطع بعد 5 ثواني ← «كل مزودين الصوت مو متاحين». الحين ينتظر لين يخلص."""
        client = _Client({"k1": 0.3, "k2": 0.3})
        with patch.object(tts, "_shared_client", return_value=client), patch.object(tts, "CALL_STAGGER", 0.05), \
                patch.object(tts, "CALL_TIMEOUT", 2.0):
            wav = await tts.synthesize("هلا", ENV3, fast=True)
        self.assertGreater(tts.wav_seconds(wav), 0.2)

    async def test_quota_error_moves_on_immediately(self):
        client = _Client({}, {"k1": _Resp(429)})
        with patch.object(tts, "_shared_client", return_value=client), patch.object(tts, "CALL_STAGGER", 5.0):
            started = asyncio.get_running_loop().time()
            await tts.synthesize("هلا", ENV3, fast=True)
        self.assertLess(asyncio.get_running_loop().time() - started, 1.0)
        self.assertEqual(client.calls, ["k1", "k2"])


class ProbeVoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset()

    async def test_each_key_reported_with_its_use(self):
        client = _Client({}, {"k2": _Resp(429, text='{"quotaId": "PerDay"}'), "k3": _Resp(401)})
        with patch.object(tts, "_shared_client", return_value=client):
            lines = await tts.probe_voice(ENV3)
        self.assertTrue(lines[0].startswith("✅ صوت مفتاح 1 (المكالمة)"))
        self.assertIn("خلص رصيد الصوت لليوم", lines[1])
        self.assertIn("«نايا صوت»", lines[2])
        self.assertIn("المفتاح غلط", lines[2])
        self.assertNotIn("k1", " ".join(lines))


if __name__ == "__main__":
    unittest.main()
