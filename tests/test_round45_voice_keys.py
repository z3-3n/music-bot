"""R45: صوت المكالمة على مفتاح، و«نايا صوت» على مفتاح ثاني — والصوت ما يتغير لو خلص رصيد مفتاح."""
import asyncio
import base64
import io
import unittest
import wave
from unittest.mock import patch

from zina.social import tts


def _pcm_b64(seconds=0.5, rate=24000):
    return base64.b64encode(b"\x10\x00" * int(rate * seconds)).decode()


def _wav(seconds=0.5, rate=24000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x10\x00" * int(rate * seconds))
    return out.getvalue()


class _Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text

    def json(self):
        return {"steps": [{"content": [{"type": "audio", "data": _pcm_b64(), "mime_type": "audio/pcm"}]}]}


class _Client:
    """يسجّل كل طلب (المفتاح + النموذج) ويرد حسب جدول."""

    def __init__(self, answers=None, delay=0.0):
        self.calls, self.answers, self.delay = [], answers or {}, delay

    async def post(self, url, json=None, headers=None, **kwargs):
        key, model = headers["x-goog-api-key"], json.get("model")
        self.calls.append((key, model))
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.answers.get((key, model)) or self.answers.get(key) or _Resp(200)


ENV3 = {"GEMINI_API_KEY": "k1", "GEMINI_API_KEY_2": "k2", "GEMINI_API_KEY_3": "k3"}


def _reset():
    tts._USAGE.update(day="", count=0)
    tts._COOLED.clear()
    tts._SLOW.clear()
    tts._INFLIGHT.clear()


class KeyPoolTests(unittest.TestCase):
    def test_default_split_last_key_for_say_rest_for_call(self):
        self.assertEqual(tts.key_pools(3, {}), {"call": [0, 1], "note": [2]})
        self.assertEqual(tts.key_pools(2, {}), {"call": [0], "note": [1]})
        self.assertEqual(tts.key_pools(1, {}), {"call": [0], "note": [0]})      # مفتاح واحد = مشترك

    def test_custom_env_numbers(self):
        env = {"SOCIAL_CALL_TTS_KEYS": "2", "SOCIAL_SAY_TTS_KEYS": "1"}
        self.assertEqual(tts.key_pools(3, env), {"call": [1], "note": [0]})
        self.assertEqual(tts.key_pools(3, {"SOCIAL_CALL_TTS_KEYS": "3"}), {"call": [2], "note": [0, 1]})
        self.assertEqual(tts.key_pools(2, {"SOCIAL_CALL_TTS_KEYS": "9"}), {"call": [0], "note": [1]})  # رقم غلط = الافتراضي

    def test_one_voice_uses_one_model_only(self):
        _reset()
        self.assertEqual(len(tts.voice_models({})), 1)
        self.assertEqual(len(tts.voice_models({"SOCIAL_TTS_ONE_MODEL": "0"})), 2)
        self.assertEqual(len(tts.voice_models({"SOCIAL_TTS_ONE_VOICE": "0"})), 2)


class KeyRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset()

    async def test_call_speech_never_touches_say_key(self):
        client = _Client({"k1": _Resp(429), "k2": _Resp(429)})
        with patch.object(tts, "_shared_client", return_value=client):
            with self.assertRaises(tts.TTSUnavailable):
                await tts.synthesize("هلا", ENV3, fast=True)
        self.assertEqual({key for key, _ in client.calls}, {"k1", "k2"})       # k3 لـ«نايا صوت» محفوظ
        self.assertEqual(len({model for _, model in client.calls}), 1)          # نفس النموذج = نفس الصوت

    async def test_say_uses_its_own_key_first(self):
        client = _Client()
        with patch.object(tts, "_shared_client", return_value=client):
            await tts.synthesize("هلا", ENV3, calm=True)
        self.assertEqual([key for key, _ in client.calls], ["k3"])
        client = _Client({"k3": _Resp(429)})
        _reset()
        with patch.object(tts, "_shared_client", return_value=client):
            wav = await tts.synthesize("هلا", ENV3, calm=True)               # R53: خلص مفتاحها ← تستلف (نفس الصوت)
        self.assertGreater(tts.wav_seconds(wav), 0.2)
        self.assertEqual([key for key, _ in client.calls], ["k3", "k1"])

    async def test_call_never_uses_say_key(self):
        client = _Client({"k1": _Resp(429), "k2": _Resp(429)})
        with patch.object(tts, "_shared_client", return_value=client):
            with self.assertRaises(tts.TTSUnavailable):
                await tts.synthesize("هلا", ENV3, fast=True)
        self.assertNotIn("k3", {key for key, _ in client.calls})               # المكالمة ما تخلّص رصيد «نايا صوت»

    async def test_second_try_waits_for_the_same_request(self):
        client = _Client(delay=0.3)
        with patch.object(tts, "_shared_client", return_value=client), patch.object(tts, "CALL_TIMEOUT", 0.05):
            with self.assertRaises(tts.TTSUnavailable):
                await tts.synthesize("هلا", ENV3, fast=True)                     # تأخر ← الانتظار وقف بس
            wav = await tts.synthesize("هلا", ENV3, timeout=5, patient=True)    # المحاولة الثانية
        self.assertGreater(tts.wav_seconds(wav), 0.2)
        self.assertEqual(len(client.calls), 1)                                  # طلب واحد بس من الرصيد

    async def test_daily_quota_cools_key_for_hours(self):
        client = _Client({"k1": _Resp(429, '{"quotaId": "GenerateRequestsPerDayPerProjectPerModel"}')})
        with patch.object(tts, "_shared_client", return_value=client):
            await tts.synthesize("هلا", ENV3, fast=True)
        slot = [name for name in tts._COOLED if name.startswith("gemini#1/")][0]
        import time
        self.assertGreater(tts._COOLED[slot] - time.monotonic(), 3600)

    async def test_missing_model_moves_to_next_model(self):
        first, second = tts.gemini_models({})[:2]
        client = _Client({("k3", first): _Resp(404), ("k1", first): _Resp(404), ("k2", first): _Resp(404)})
        with patch.object(tts, "_shared_client", return_value=client):
            await tts.synthesize("هلا", ENV3)
        self.assertEqual(client.calls, [("k3", first), ("k1", second)])       # النموذج المفقود ما يتجرب ثاني

    def test_status_line_shows_key_split(self):
        with patch.dict("os.environ", ENV3, clear=False):
            self.assertIn("مفاتيح المكالمة: 1،2 · نايا صوت: 3", tts.status_line())


if __name__ == "__main__":
    unittest.main()
