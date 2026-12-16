"""R49: تأخير نايا بالمكالمة (30 ثانية) + النطق حسب المعنى («قلب اسود» = اللون مش جمع أسد)."""
import asyncio
import unittest
from unittest.mock import patch

import httpx

from zina.social import ai, tts, voice

ENV2 = {"GEMINI_API_KEY": "k1", "GEMINI_API_KEY_2": "k2", "GEMINI_API_KEY_3": "k3"}


class _Resp:
    def __init__(self, status=200, content="هلا"):
        self.status_code, self._content, self.text, self.headers = status, content, "", {}

    def json(self):
        if self._content is None:
            import base64
            return {"steps": [{"content": [{"type": "audio", "mime_type": "audio/pcm",
                                            "data": base64.b64encode(b"\x10\x00" * 12000).decode()}]}]}
        return {"choices": [{"message": {"content": self._content}}]}


def _reset():
    tts._USAGE.update(day="", count=0)
    tts._COOLED.clear()
    tts._SLOW.clear()
    tts._INFLIGHT.clear()


class CallVoiceSpeedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset()

    async def test_hung_key_is_dropped_and_next_key_answers(self):
        """مفتاح علّق ← مهلته 9 ثواني (مش 25) ويصير «بطيء» وننتقل لمفتاح ثاني بنفس الصوت."""
        calls, timeouts = [], []

        class Client:
            async def post(self, url, json=None, headers=None, **kw):
                calls.append(headers["x-goog-api-key"])
                if headers["x-goog-api-key"] == "k1":
                    raise httpx.ReadTimeout("slow")
                return _Resp(200, None)

        def shared(timeout):
            timeouts.append(timeout)
            return Client()

        with patch.object(tts, "_shared_client", new=shared):
            wav = await tts.synthesize("هلا", ENV2, fast=True)
            self.assertGreater(tts.wav_seconds(wav), 0.2)
            self.assertEqual(calls, ["k1", "k2"])
            self.assertEqual(timeouts, [tts.CALL_SLOT_TIMEOUT])
            self.assertLessEqual(tts.CALL_SLOT_TIMEOUT, 5)
            calls.clear()
            await tts.synthesize("هلا ثاني", ENV2, fast=True)   # المرة الجاية: البطيء يتخطى على طول
            self.assertEqual(calls, ["k2"])

    async def test_pronounce_hint_in_every_voice_request(self):
        bodies = []

        class Client:
            async def post(self, url, json=None, headers=None, **kw):
                bodies.append(json)
                return _Resp(200, None)

        with patch.object(tts, "_shared_client", return_value=Client()):
            await tts.synthesize("قلب اسود", ENV2, fast=True)
            await tts.synthesize("قلب اسود", ENV2, calm=True)
        for body in bodies:
            self.assertIn("aswad", str(body))
            self.assertIn("context", str(body))
        self.assertIn("softly", str(bodies[1]))                     # «نايا صوت» تبقى هادية


class PronounceHintTests(unittest.TestCase):
    def test_voice_hints_ask_for_tashkeel(self):
        for hint in (voice.VOICE_HINT, voice.HELP_VOICE_HINT):
            self.assertIn("التشكيل", hint)
            self.assertIn("أَسْوَد", hint)

    def test_speakable_keeps_tashkeel(self):
        self.assertEqual(tts.speakable("قلب أَسْوَد 🖤"), "قلب أَسْوَد")


class NvidiaFailFastTests(unittest.IsolatedAsyncioTestCase):
    async def test_quick_nvidia_failure_falls_to_gemini(self):
        """NVIDIA رد 429 بسرعة ← Gemini يرد على طول (قبل كانت نايا تسكت)."""
        pool = ai.build_pool({"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "nv", "NVIDIA_MODELS": "a"})
        sent = []

        async def fake_post(provider, path, timeout, json=None, **kw):
            name = provider.name.split("#")[0]
            sent.append(name)
            return _Resp(429, "") if name == "nvidia" else _Resp(200, "هلا والله")

        with patch.object(ai, "pool", return_value=pool), patch.object(pool, "_post", new=fake_post), \
                patch.object(ai, "budget_left", return_value=100), patch.dict("os.environ", {}, clear=False):
            started = asyncio.get_running_loop().time()
            text = await ai.chat([{"role": "user", "content": "نايا"}], hedge_after=2.0)
            took = asyncio.get_running_loop().time() - started
        self.assertEqual(text, "هلا والله")
        self.assertEqual(sent[0], "nvidia")
        self.assertIn("gemini", sent)
        self.assertLess(took, 1.5)                                   # ما انتظر الثانيتين


if __name__ == "__main__":
    unittest.main()
