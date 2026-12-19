"""R77: «فحص الذكاء» — صوت Groq لكل مفتاح باسمه، وسبب رفض NVIDIA من رد المزود نفسه."""
import json
import unittest
from unittest.mock import patch

from zina import ai_pool
from zina.social import ai, tts


class Resp:
    def __init__(self, status, body=None, content=b""):
        self.status_code, self._body, self.content = status, body, content
        self.text = json.dumps(body) if isinstance(body, (dict, list)) else (body or "")

    def json(self):
        if isinstance(self._body, (dict, list)):
            return self._body
        raise ValueError("not json")


class SnippetTests(unittest.TestCase):
    def test_messages(self):
        self.assertEqual(ai_pool.error_snippet(Resp(400, {"error": {"message": "max_tokens too large"}})),
                         "max_tokens too large")
        self.assertEqual(ai_pool.error_snippet(Resp(400, {"detail": "Function not found for account"})),
                         "Function not found for account")
        self.assertEqual(ai_pool.error_snippet(Resp(400, "plain  bad\nrequest")), "plain bad request")
        self.assertNotIn("nvapi-abcdef123456", ai_pool.error_snippet(Resp(401, {"error": "bad key nvapi-abcdef123456"})))

    def test_key_names_follow_key_order(self):
        env = {"GROQ_API_KEY": "a", "GROQ_API_KEY_3": "c", "GROQ_API_KEY_2": "b", "GROQ_API_KEY_4": "a"}
        self.assertEqual(ai_pool.groq_keys(env), ["a", "b", "c"])
        self.assertEqual(ai_pool.groq_key_names(env), ["GROQ_API_KEY", "GROQ_API_KEY_2", "GROQ_API_KEY_3"])


class GroqVoiceProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_key_reported(self):
        class Client:
            async def post(self, url, json=None, headers=None, **kw):
                if headers["Authorization"].endswith("good"):
                    return Resp(200, content=b"RIFF")
                return Resp(400, {"error": {"message": "requires terms acceptance", "code": "model_terms_required"}})

        env = {"GROQ_API_KEY": "bad", "GROQ_API_KEY_2": "good"}
        lines = await tts._probe_groq_voice(env, Client())
        text = "\n".join(lines)
        self.assertIn("❌ صوت المكالمة (Groq · GROQ_API_KEY): لازم توافق", text)
        self.assertIn("✅ صوت المكالمة (Groq · GROQ_API_KEY_2) شغال", text)
        self.assertNotIn("good", text.replace("Groq", ""))


class NvidiaProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_reason_from_provider(self):
        pool = ai.build_pool({"NVIDIA_API_KEY": "nv"})

        async def fake_post(provider, path, timeout, json=None, **kw):
            return Resp(400, {"error": {"message": f"Model {json['model']} does not support reasoning"}})

        with patch.object(ai, "pool", return_value=pool), patch.object(pool, "_post", new=fake_post):
            lines = await ai.probe(families=("nvidia",))
        self.assertIn("❌ NVIDIA: خطأ بالخدمة (HTTP 400)", lines[0])
        self.assertIn("does not support reasoning", lines[0])


if __name__ == "__main__":
    unittest.main()
