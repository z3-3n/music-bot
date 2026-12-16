"""R60: صوت نايا بالمكالمة من Groq، وصوت Gemini الثابت لـ«نايا صوت» بس (رصيده ما يخلص بالمكالمات)."""
import base64
import io
import unittest
import wave
from unittest.mock import patch

from zina.social import tts


def _wav(seconds=0.5):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x10\x00" * int(24000 * seconds))
    return buf.getvalue()


class _Resp:
    def __init__(self, status=200, content=b"", data=None, text=""):
        self.status_code, self.content, self._data, self.text = status, content, data, text

    def json(self):
        return self._data


def _gemini_ok():
    data = base64.b64encode(b"\x10\x00" * 12000).decode()
    return _Resp(200, data={"steps": [{"content": [{"type": "audio", "mime_type": "audio/pcm", "data": data}]}]})


class _Client:
    def __init__(self, groq_status=200):
        self.calls, self.groq_status = [], groq_status

    async def post(self, url, json=None, headers=None, **kw):
        if "groq" in url:
            self.calls.append("groq")
            if self.groq_status != 200:
                return _Resp(self.groq_status, text='{"error":{"message":"model_terms_required: accept terms"}}')
            return _Resp(200, content=_wav())
        self.calls.append("gemini:" + headers["x-goog-api-key"])
        return _gemini_ok()


def _reset():
    tts._USAGE.update(day="", count=0)
    for store in (tts._COOLED, tts._SLOW, tts._INFLIGHT):
        store.clear()


class CallOrderTests(unittest.TestCase):
    def test_call_is_groq_and_never_touches_the_only_gemini_key(self):
        self.assertEqual(tts.call_order({"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"}), ["groq"])

    def test_gemini_backup_only_with_separate_call_keys(self):
        env = {"GEMINI_API_KEY": "g1", "GEMINI_API_KEY_2": "g2", "GROQ_API_KEY": "q"}
        self.assertEqual(tts.call_order(env), ["groq", "gemini"])

    def test_no_groq_key_falls_back_to_gemini(self):
        self.assertEqual(tts.call_order({"GEMINI_API_KEY": "g"}), ["gemini"])


class SynthesizeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset()

    async def test_call_speaks_with_groq_and_note_with_gemini(self):
        env = {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"}
        client = _Client()
        with patch.object(tts, "_shared_client", return_value=client):
            await tts.synthesize("هلا", env, fast=True)
            self.assertEqual(client.calls, ["groq"])
            await tts.synthesize("هلا", env, calm=True)
        self.assertEqual(client.calls, ["groq", "gemini:g"])

    async def test_groq_down_uses_call_gemini_key_not_say_key(self):
        env = {"GEMINI_API_KEY": "g1", "GEMINI_API_KEY_2": "g2", "GROQ_API_KEY": "q"}
        client = _Client(groq_status=400)
        with patch.object(tts, "_shared_client", return_value=client):
            await tts.synthesize("هلا", env, fast=True)
        self.assertIn("gemini:g1", client.calls)
        self.assertNotIn("gemini:g2", client.calls)                   # مفتاح «نايا صوت» محفوظ


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset()

    async def test_probe_reports_groq_terms(self):
        with patch.object(tts, "_shared_client", return_value=_Client(groq_status=400)):
            lines = await tts.probe_voice({"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"})
        text = "\n".join(lines)
        self.assertIn("«نايا صوت»", lines[0])
        self.assertIn("شروط", text)
        self.assertIn("🔊 صوت المكالمة: Groq", text)
        self.assertNotIn("q\n", text + "\n")


if __name__ == "__main__":
    unittest.main()
