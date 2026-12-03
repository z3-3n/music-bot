import json
import unittest
from unittest.mock import patch

import httpx

from zina import ai_pool
from zina.ai_pool import AIUnavailable, Pool, build_pool, groq_keys


def ok(content):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


class FakeServer:
    """يسجّل كل طلب (المفتاح والنموذج) ويرد حسب دالة."""

    def __init__(self, decide):
        self.decide, self.calls = decide, []

    def __call__(self, request: httpx.Request):
        key = request.headers["authorization"].split()[-1]
        if request.url.path.endswith("/audio/transcriptions"):
            model = request.content.split(b'name="model"\r\n\r\n')[1].split(b"\r\n")[0].decode()
            body = {}
        else:
            body = json.loads(request.content)
            model = body["model"]
        self.calls.append((request.url.host, key, model, body))
        return self.decide(key, model, body)


def pool_with(server, env):
    pool = build_pool(env)
    client = httpx.AsyncClient(transport=httpx.MockTransport(server))
    pool._http = lambda: client
    return pool


ENV = {"GROQ_API_KEY": "k1", "GROQ_API_KEY_2": "k2", "AI_MODEL": "openai/gpt-oss-20b",
       "AI_FALLBACK_MODELS": "openai/gpt-oss-120b,qwen/qwen3.8-27b"}
MSG = [{"role": "user", "content": "هلا"}]


class KeyConfigTests(unittest.TestCase):
    def test_keys_are_collected_deduplicated_and_ordered(self):
        env = {"GROQ_API_KEY": "a", "GROQ_API_KEY_3": "c", "GROQ_API_KEY_2": "b", "GROQ_API_KEYS": "b, d",
               "GROQ_API_KEY_10": ""}
        self.assertEqual(groq_keys(env), ["a", "b", "c", "d"])

    def test_no_keys_means_no_client_like_before(self):
        with patch.object(ai_pool, "POOL", build_pool({})):
            self.assertIsNone(ai_pool.client())

    def test_extra_provider_needs_base_url(self):
        self.assertIsNone(build_pool({"EXTRA_AI_API_KEY": "x"}).extra)
        pool = build_pool({"EXTRA_AI_API_KEY": "x", "EXTRA_AI_BASE_URL": "https://e.example/v1",
                           "EXTRA_AI_MODEL": "m1"})
        self.assertTrue(pool.configured)
        self.assertEqual(pool.extra_models, ["m1"])

    def test_default_models_are_current_free_groq_models(self):
        self.assertEqual(build_pool({"GROQ_API_KEY": "k"}).models,
                         ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"])


class FallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_requests_rotate_between_keys(self):
        server = FakeServer(lambda key, model, body: ok(key))
        pool = pool_with(server, ENV)
        answers = [(await pool.chat(messages=MSG)).choices[0].message.content for _ in range(4)]
        self.assertEqual(answers, ["k1", "k2", "k1", "k2"])

    async def test_rate_limited_key_falls_to_second_key_then_is_skipped(self):
        def decide(key, model, body):
            if key == "k1":
                return httpx.Response(429, headers={"retry-after": "30"}, text="Rate limit reached (RPM)")
            return ok("من المفتاح الثاني")
        server = FakeServer(decide)
        pool = pool_with(server, ENV)
        res = await pool.chat(messages=MSG)
        self.assertEqual(res.choices[0].message.content, "من المفتاح الثاني")
        server.calls.clear()
        await pool.chat(messages=MSG)
        await pool.chat(messages=MSG)
        # k1 مبرّد: ما ينضيع عليه وقت
        self.assertTrue(all(call[1] == "k2" for call in server.calls))

    async def test_daily_limit_on_both_keys_moves_to_next_model(self):
        def decide(key, model, body):
            if model == "openai/gpt-oss-20b":
                return httpx.Response(429, text="Rate limit reached on tokens per day (TPD)")
            return ok(model)
        server = FakeServer(decide)
        pool = pool_with(server, ENV)
        res = await pool.chat(messages=MSG, model="openai/gpt-oss-20b")
        self.assertEqual(res.choices[0].message.content, "openai/gpt-oss-120b")
        self.assertGreaterEqual(pool.cooldown[("groq#1", "openai/gpt-oss-20b")] - ai_pool.time.monotonic(), 500)

    async def test_retired_model_is_skipped_for_hours(self):
        def decide(key, model, body):
            if model == "llama-3.3-70b-versatile":
                return httpx.Response(404, json={"error": {"code": "model_not_found",
                                                           "message": "The model does not exist"}})
            return ok("تمام")
        server = FakeServer(decide)
        pool = pool_with(server, ENV)
        res = await pool.chat(messages=MSG, model="llama-3.3-70b-versatile")
        self.assertEqual(res.choices[0].message.content, "تمام")
        server.calls.clear()
        await pool.chat(messages=MSG, model="llama-3.3-70b-versatile")
        self.assertNotIn("llama-3.3-70b-versatile", [c[2] for c in server.calls])

    async def test_bad_key_is_ignored_and_extra_provider_is_last_resort(self):
        def decide(key, model, body):
            if key in ("k1", "k2"):
                return httpx.Response(401, text="Invalid API Key")
            return ok("الاحتياطي")
        server = FakeServer(decide)
        env = {**ENV, "EXTRA_AI_API_KEY": "kx", "EXTRA_AI_BASE_URL": "https://extra.example/v1",
               "EXTRA_AI_MODEL": "extra-model"}
        pool = pool_with(server, env)
        res = await pool.chat(messages=MSG, response_format={"type": "json_object"}, reasoning="low")
        self.assertEqual(res.choices[0].message.content, "الاحتياطي")
        host, key, model, body = server.calls[-1]
        self.assertEqual((host, key, model), ("extra.example", "kx", "extra-model"))
        self.assertNotIn("reasoning_effort", body)       # إعدادات Groq الخاصة ما تروح للمزوّد الثاني
        self.assertNotIn("response_format", body)
        server.calls.clear()
        await pool.chat(messages=MSG)
        self.assertEqual({c[1] for c in server.calls}, {"kx"})   # المفاتيح المرفوضة ما تتجرب كل مرة

    async def test_reasoning_and_qwen_params_and_think_tags(self):
        def decide(key, model, body):
            if model == "openai/gpt-oss-20b":
                return httpx.Response(500, text="boom")
            return ok("<think>افكر</think>الجواب")
        server = FakeServer(decide)
        pool = pool_with(server, {"GROQ_API_KEY": "k1", "AI_FALLBACK_MODELS": "qwen/qwen3.8-27b"})
        res = await pool.chat(messages=MSG, reasoning="low", max_tokens=50, temperature=None)
        self.assertEqual(res.choices[0].message.content, "الجواب")
        first, second = server.calls[0][3], server.calls[1][3]
        self.assertEqual(first["reasoning_effort"], "low")
        self.assertNotIn("temperature", first)
        self.assertNotIn("reasoning_effort", second)
        self.assertEqual(second["reasoning_format"], "hidden")

    async def test_everything_down_raises_clear_error(self):
        server = FakeServer(lambda key, model, body: httpx.Response(429, text="limit"))
        pool = pool_with(server, ENV)
        with self.assertRaises(AIUnavailable):
            await pool.chat(messages=MSG)
        with self.assertRaises(AIUnavailable):  # كله مبرّد: يرجع فوراً بدون طلبات
            calls = len(server.calls)
            await pool.chat(messages=MSG)
        self.assertEqual(len(server.calls), calls)

    async def test_timeout_moves_on(self):
        def decide(key, model, body):
            if key == "k1":
                raise httpx.ReadTimeout("slow")
            return ok("سريع")
        pool = pool_with(FakeServer(decide), ENV)
        self.assertEqual((await pool.chat(messages=MSG)).choices[0].message.content, "سريع")

    async def test_client_wrapper_keeps_asyncgroq_shape(self):
        server = FakeServer(lambda key, model, body: ok("هلا"))
        pool = pool_with(server, ENV)
        client = ai_pool.AIClient(pool, timeout=10, reasoning="low")
        res = await client.chat.completions.create(model="openai/gpt-oss-20b", messages=MSG, max_tokens=20)
        self.assertEqual(res.choices[0].message.content, "هلا")
        self.assertEqual(server.calls[0][3]["reasoning_effort"], "low")
        self.assertNotIn("timeout", server.calls[0][3])

    async def test_transcription_rotates_keys_and_models(self):
        def decide(key, model, body):
            if (key, model) == ("k1", "whisper-large-v3-turbo"):
                return httpx.Response(429, text="audio seconds per day (ASD)")
            return httpx.Response(200, json={"text": f" {key} {model} "})
        server = FakeServer(decide)
        pool = pool_with(server, {"GROQ_API_KEY": "k1", "GROQ_API_KEY_2": "k2"})
        pool._turn = 0
        self.assertEqual(await pool.transcribe(b"RIFF", language="ar"), "k2 whisper-large-v3-turbo")


class MusicAndGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_music_search_uses_pool_and_tolerates_text_around_json(self):
        from zina.music import engine as E

        server = FakeServer(lambda key, model, body: ok('تفضل: {"query": "فيروز نسم علينا الهوى"}'))
        pool = pool_with(server, ENV)
        with patch.object(ai_pool, "POOL", pool), patch.dict(E.CFG, {"groq_model": None}):
            result = await E.groq_json("sys", "فيروز نسم")
        self.assertEqual(result, {"query": "فيروز نسم علينا الهوى"})
        self.assertEqual(server.calls[0][2], "openai/gpt-oss-20b")
        self.assertEqual(server.calls[0][3]["response_format"], {"type": "json_object"})

    async def test_music_search_without_keys_returns_none(self):
        from zina.music import engine as E

        with patch.object(ai_pool, "POOL", build_pool({})):
            self.assertIsNone(await E.groq_json("sys", "x"))
            self.assertFalse(E.stt_ready())

    async def test_voice_guard_transcribe_goes_through_pool(self):
        from zina.music import voice_guard as G

        server = FakeServer(lambda key, model, body: httpx.Response(200, json={"text": "يا كلب"}))
        pool = pool_with(server, ENV)
        with patch.object(ai_pool, "POOL", pool), patch.object(G, "_rate_limit", return_value=True) as limit:
            async def allow():
                return True
            limit.side_effect = allow
            self.assertEqual(await G.transcribe(b"\0\0" * 100), "يا كلب")


class PoolDataclassTests(unittest.TestCase):
    def test_describe_never_prints_keys(self):
        pool = build_pool({**ENV, "EXTRA_AI_API_KEY": "secret-x", "EXTRA_AI_BASE_URL": "https://e/v1",
                           "EXTRA_AI_MODEL": "m"})
        text = pool.describe()
        for secret in ("k1", "k2", "secret-x"):
            self.assertNotIn(secret, text)
        self.assertIsInstance(Pool(), Pool)


if __name__ == "__main__":
    unittest.main()
