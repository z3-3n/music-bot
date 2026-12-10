"""نايا — المرحلة 2: الذكاء متعدد المزودين، النبرة، السياق، والرد."""
import asyncio
import os
import random
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

import zina.db as zina_db
from zina.ai_pool import AIUnavailable
from zina.social import ai, context, persona, service, settings, style, talk

CHAT = -100555
MEMBER = 66
NAYA = 7000


def _env(**extra):
    base = {"GEMINI_API_KEY": "g1", "GEMINI_API_KEY_2": "g2", "OPENROUTER_API_KEY": "o1",
            "GROQ_API_KEY": "q1", "AI_MODEL": "openai/gpt-oss-20b", "AI_FALLBACK_MODELS": ""}
    base.update(extra)
    return base


class PoolTests(unittest.IsolatedAsyncioTestCase):
    def test_order_gemini_openrouter_then_groq_last(self):
        pool = ai.build_pool(_env())
        names = [p.name for p, _m in pool.routes]
        self.assertEqual(names, ["gemini#1", "gemini#2", "openrouter#1", "groq#1"])
        providers = [p.name.split("#")[0] for p, _m in pool.candidates()]
        self.assertEqual(providers[0], "gemini")
        self.assertEqual(providers[-1], "groq")
        self.assertIn("Gemini (2)", pool.describe())
        self.assertNotIn("g1", pool.describe())                          # المفاتيح ما تنطبع

    def test_gemini_model_from_env_first_with_fallbacks(self):
        pool = ai.build_pool(_env(GEMINI_MODEL="gemini-3.5-flash-lite"))
        self.assertEqual(pool.routes[0][1][:3], ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-flash-latest"])
        pool = ai.build_pool(_env(SOCIAL_GEMINI_MODELS="a,b", GEMINI_MODEL="ignored"))
        self.assertEqual(pool.routes[0][1][:2], ["a", "b"])
        self.assertEqual(ai.build_pool(_env()).routes[0][1], ["gemini-flash-lite-latest", "gemini-flash-latest",
                                                              "gemini-3.1-flash-lite", "gemini-3.6-flash",
                                                              "gemini-3.8-flash"])

    def test_more_models_so_a_finished_quota_moves_to_the_next(self):
        pool = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY=""))
        groq = [m for p, m in pool.routes if p.name.startswith("groq")][0]
        self.assertEqual(groq, ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"])
        provider = pool.routes[-1][0]
        pool._handle_error(provider, "openai/gpt-oss-120b", 429,
                           "Rate limit reached for model on tokens per day (TPD): Limit 200000", {"retry-after": "30"})
        left = [m for p, m in pool.candidates() if p is provider]
        self.assertEqual(left, ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"])
        self.assertGreater(pool.cooldown[(provider.name, "openai/gpt-oss-120b")] - __import__("time").monotonic(), 3000)
        gemini = pool.routes[0][0]
        pool._handle_error(gemini, "gemini-flash-lite-latest", 429,
                           '{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}', {})
        self.assertNotIn("gemini-flash-lite-latest", [m for p, m in pool.candidates() if p is gemini])
        self.assertTrue(ai._daily_exhausted("requests per day (RPD)"))
        self.assertFalse(ai._daily_exhausted("requests per minute (RPM)"))

    async def test_gemini_transcribes_audio_when_asked(self):
        current = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY=""))
        sent = []

        async def fake_post(provider, path, timeout, **kwargs):
            sent.append((provider.name, path, kwargs["json"]))
            if kwargs["json"]["model"] == "gemini-flash-lite-latest":
                return httpx.Response(429, text="quota per day", headers={})
            return httpx.Response(200, json={"choices": [{"message": {"content": "هلا يا نايا"}}]})

        with patch.object(ai, "POOL", current), patch.object(current, "_post", side_effect=fake_post):
            self.assertEqual(await ai.transcribe(b"RIFFwav"), "هلا يا نايا")
        self.assertTrue(all(name.startswith("gemini") for name, _p, _j in sent))
        self.assertEqual(sent[-1][1], "/chat/completions")
        parts = sent[-1][2]["messages"][0]["content"]
        self.assertEqual(parts[1]["type"], "input_audio")
        self.assertEqual(parts[1]["input_audio"]["format"], "wav")
        self.assertIn("lite", sent[-1][2]["model"])                    # الأخف أول (أسرع)

        async def silent(provider, path, timeout, **kwargs):
            return httpx.Response(200, json={"choices": [{"message": {"content": "-"}}]})
        with patch.object(ai, "POOL", current), patch.object(current, "_post", side_effect=silent):
            self.assertEqual(await ai.transcribe(b"RIFFwav"), "")

    def test_keys_rotate_inside_a_provider(self):
        pool = ai.build_pool(_env())
        first = [p.name for p, _m in pool.candidates()][0]
        second = [p.name for p, _m in pool.candidates()][0]
        self.assertEqual({first, second}, {"gemini#1", "gemini#2"})

    def test_groq_only_still_works_and_custom_order(self):
        pool = ai.build_pool({"GROQ_API_KEY": "q1"})
        self.assertTrue(pool.configured)
        self.assertEqual([p.name for p, _m in pool.routes], ["groq#1"])
        self.assertFalse(ai.build_pool({}).configured)
        pool = ai.build_pool(_env(SOCIAL_AI_ORDER="groq,gemini"))
        self.assertEqual(pool.routes[0][0].name, "groq#1")
        self.assertNotIn("openrouter#1", [p.name for p, _m in pool.routes])

    def test_cooled_provider_is_skipped(self):
        pool = ai.build_pool(_env(GEMINI_API_KEY_2=""))
        gemini = pool.routes[0][0]
        for model in pool.routes[0][1]:
            pool._cool(gemini, model, 600, "test")
        self.assertNotIn("gemini#1", [p.name for p, _m in pool.candidates()])

    async def test_gemini_payload_has_no_groq_only_fields_and_fails_over(self):
        pool = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY=""))
        sent = []

        async def fake_post(provider, path, timeout, **kwargs):
            sent.append((provider.name, kwargs["json"]))
            if provider.name.startswith("gemini"):
                return httpx.Response(429, text="quota per day", headers={})
            return httpx.Response(200, json={"choices": [{"message": {"content": "هلا والله"}}]})

        with patch.object(pool, "_post", side_effect=fake_post), patch.object(ai, "POOL", pool), \
                patch.dict(os.environ, {"SOCIAL_AI_DAILY_LIMIT": "50"}):
            ai._USAGE.update(day="", count=0)
            self.assertEqual(await ai.chat([{"role": "user", "content": "x"}]), "هلا والله")
        gemini_payload = sent[0][1]
        self.assertTrue(sent[0][0].startswith("gemini"))
        self.assertNotIn("reasoning_format", gemini_payload)
        self.assertEqual(gemini_payload["reasoning_effort"], "low")     # تفكير قليل = رد أسرع (مدعوم بكل Gemini)
        self.assertEqual(sent[-1][0], "groq#1")
        self.assertEqual(sent[-1][1]["reasoning_effort"], "low")

    async def test_gemini_thinking_low_with_self_healing(self):
        """Gemini 2.5 ← بدون تفكير؛ ولو نموذج رفض reasoning_effort نرسل له بدونه بعدها (بدون تبريد)."""
        pool = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY="", GROQ_API_KEY="",
                                  GEMINI_MODEL="gemini-2.5-flash-lite,gemini-9-x"))
        gemini = pool.routes[0][0]
        self.assertEqual(pool._payload(gemini, "gemini-2.5-flash-lite", {}, "low")["reasoning_effort"], "none")
        self.assertEqual(pool._payload(gemini, "gemini-9-x", {}, "low")["reasoning_effort"], "low")
        self.assertNotIn("reasoning_effort", pool._payload(gemini, "gemini-9-x", {}, None))
        ai.NO_REASONING.discard("gemini-9-x")
        sent = []

        async def fake_post(provider, path, timeout, **kwargs):
            sent.append(dict(kwargs["json"]))
            if "reasoning_effort" in kwargs["json"]:
                return httpx.Response(400, text='{"error": "thinking level is not supported"}', headers={})
            return httpx.Response(200, json={"choices": [{"message": {"content": "هلا"}}]})

        with patch.object(pool, "_post", side_effect=fake_post), patch.object(ai, "POOL", pool), \
                patch.dict(os.environ, {"SOCIAL_AI_DAILY_LIMIT": "50", "GEMINI_MODEL": "gemini-9-x"}):
            pool.routes = [(gemini, ["gemini-9-x"])]
            ai._USAGE.update(day="", count=0)
            with self.assertRaises(AIUnavailable):
                await ai.chat([{"role": "user", "content": "x"}])          # أول مرة رفض
            self.assertEqual(await ai.chat([{"role": "user", "content": "x"}]), "هلا")   # بعدها بدونه
        self.assertIn("gemini-9-x", ai.NO_REASONING)
        self.assertFalse(pool._cooled(gemini, "gemini-9-x", ai.time.monotonic()))
        self.assertNotIn("reasoning_effort", sent[-1])
        ai.NO_REASONING.discard("gemini-9-x")

    async def test_call_hedge_backup_wins_when_gemini_slow(self):
        """بالمكالمة: Gemini بطيء ← الاحتياطي يبدأ معه بعد hedge_after وأسرع واحد ياخذ الرد."""
        pool = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY=""))
        calls = []

        async def fake_post(provider, path, timeout, **kwargs):
            calls.append(provider.name)
            if provider.name.startswith("gemini"):
                await asyncio.sleep(5)
                return httpx.Response(200, json={"choices": [{"message": {"content": "متأخر"}}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "سريع"}}]})

        with patch.object(pool, "_post", side_effect=fake_post), patch.object(ai, "POOL", pool), \
                patch.dict(os.environ, {"SOCIAL_AI_DAILY_LIMIT": "50"}):
            ai._USAGE.update(day="", count=0)
            started = asyncio.get_running_loop().time()
            self.assertEqual(await ai.chat([{"role": "user", "content": "x"}], hedge_after=0.05), "سريع")
            self.assertLess(asyncio.get_running_loop().time() - started, 1.0)
        self.assertEqual(calls[0].split("#")[0], "gemini")
        self.assertEqual(calls[1], "groq#1")

    async def test_call_hedge_keeps_gemini_when_fast_and_when_backup_fails(self):
        pool = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY=""))
        calls = []

        async def fast_gemini(provider, path, timeout, **kwargs):
            calls.append(provider.name)
            if provider.name.startswith("gemini"):
                return httpx.Response(200, json={"choices": [{"message": {"content": "جيميناي"}}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "احتياطي"}}]})

        async def slow_gemini_backup_down(provider, path, timeout, **kwargs):
            calls.append(provider.name)
            if provider.name.startswith("gemini"):
                await asyncio.sleep(0.2)
                return httpx.Response(200, json={"choices": [{"message": {"content": "جيميناي"}}]})
            return httpx.Response(503, text="busy", headers={})

        with patch.object(ai, "POOL", pool), patch.dict(os.environ, {"SOCIAL_AI_DAILY_LIMIT": "50"}):
            ai._USAGE.update(day="", count=0)
            with patch.object(pool, "_post", side_effect=fast_gemini):
                self.assertEqual(await ai.chat([{"role": "user", "content": "x"}], hedge_after=1.0), "جيميناي")
            self.assertEqual([c.split("#")[0] for c in calls], ["gemini"])   # ما احتجنا الاحتياطي
            pool.cooldown.clear()
            with patch.object(pool, "_post", side_effect=slow_gemini_backup_down):
                self.assertEqual(await ai.chat([{"role": "user", "content": "x"}], hedge_after=0.05), "جيميناي")
        pool.cooldown.clear()

    async def test_call_audio_goes_to_gemini_and_text_only_to_others(self):
        """صوت المكالمة يوصل لـGemini مع النص؛ اللي بعده (Groq) ياخذ النص بس."""
        pool = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY=""))
        sent = []

        async def fake_post(provider, path, timeout, **kwargs):
            sent.append((provider.name, kwargs["json"]))
            if provider.name.startswith("gemini"):
                return httpx.Response(503, text="busy", headers={})
            return httpx.Response(200, json={"choices": [{"message": {"content": "هلا"}}]})

        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "كيفك يا نايا"}]
        ai._AUDIO_STATE.update(fails=0, off_until=float("-inf"))
        with patch.object(pool, "_post", side_effect=fake_post), patch.object(ai, "POOL", pool), \
                patch.dict(os.environ, {"SOCIAL_AI_DAILY_LIMIT": "50"}):
            ai._USAGE.update(day="", count=0)
            self.assertEqual(await ai.chat(messages, audio=b"RIFFxx"), "هلا")
        gemini_last = sent[0][1]["messages"][-1]["content"]
        self.assertEqual(gemini_last[0], {"type": "text", "text": "كيفك يا نايا"})
        self.assertEqual(gemini_last[-1]["type"], "input_audio")
        self.assertEqual(gemini_last[-1]["input_audio"]["format"], "wav")
        self.assertEqual(sent[-1][0], "groq#1")
        self.assertEqual(sent[-1][1]["messages"][-1]["content"], "كيفك يا نايا")
        self.assertEqual(messages[-1]["content"], "كيفك يا نايا")          # الأصل ما تغير
        ai._AUDIO_STATE.update(fails=0, off_until=float("-inf"))

    def test_audio_paused_after_gemini_keeps_missing_it(self):
        pool = ai.build_pool(_env(GEMINI_API_KEY_2="", OPENROUTER_API_KEY=""))
        ai._AUDIO_STATE.update(fails=0, off_until=float("-inf"))
        with patch.object(ai, "POOL", pool):
            self.assertTrue(ai.audio_on())
            for _ in range(ai.AUDIO_FAILS_LIMIT):
                ai._audio_result("groq#1")
            self.assertFalse(ai.audio_on())                                  # ساعة بالنص بس
            ai._AUDIO_STATE.update(fails=0, off_until=float("-inf"))
            ai._audio_result("groq#1")
            ai._audio_result("gemini#1")                                     # Gemini رد: العداد يرجع صفر
            self.assertEqual(ai._AUDIO_STATE["fails"], 0)
        with patch.object(ai, "POOL", ai.build_pool({"GROQ_API_KEY": "q"})):
            self.assertFalse(ai.audio_on())                                  # ما فيه Gemini أصلاً
        ai._AUDIO_STATE.update(fails=0, off_until=float("-inf"))

    async def test_daily_budget_and_empty_reply_retry(self):
        pool = ai.build_pool({"GROQ_API_KEY": "q1", "SOCIAL_GROQ_MODELS": "m1,m2"})
        replies = iter([
            SimpleNamespace(provider="groq#1", model="m1",
                            choices=[SimpleNamespace(message=SimpleNamespace(content=""))]),
            SimpleNamespace(provider="groq#1", model="m2",
                            choices=[SimpleNamespace(message=SimpleNamespace(content="تمام"))]),
        ])
        with patch.object(ai, "POOL", pool), patch.object(pool, "chat", new=AsyncMock(side_effect=lambda **k: next(replies))), \
                patch.dict(os.environ, {"SOCIAL_AI_DAILY_LIMIT": "3"}):
            ai._USAGE.update(day="", count=0)
            self.assertEqual(await ai.chat([]), "تمام")
            self.assertIn("آخر رد من: groq / m2", ai.status_line())
            self.assertTrue(pool._cooled(pool.routes[0][0], "m1", ai.time.monotonic()))
            ai._USAGE["count"] = 3
            with self.assertRaises(AIUnavailable):
                await ai.chat([])


class ToneTests(unittest.TestCase):
    def setUp(self):
        style._FLIRT_LOG.clear()

    def test_flirt_escalates_to_firm_and_joke_clarification_resets(self):
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "احبك يا نايا", now=0), "flirt")
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "تتزوجيني؟", now=60), "flirt")
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "يا قمر 😍😘", now=120), "firm")
        self.assertEqual(style.detect_tone(CHAT, 99, "احبك", now=120), "flirt")      # عضو ثاني مستقل
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "خلاص والله امزح", now=180), "clarified")
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "احبك", now=240), "flirt")

    def test_flirt_window_expires(self):
        for t in (0, 10):
            style.detect_tone(CHAT, MEMBER, "احبك", now=t)
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "احبك", now=style.FLIRT_WINDOW + 100), "flirt")

    def test_compliment_is_not_flirt(self):
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "ذوق والله، تسلمي"), "warm")
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "هههههه قوية"), "joke")
        self.assertEqual(style.detect_tone(CHAT, MEMBER, "وش رايك بالموضوع؟"), "normal")
        self.assertFalse(style._FLIRT_LOG)


class CleanReplyTests(unittest.TestCase):
    def test_cleaning_rules(self):
        self.assertEqual(style.clean_reply("نايا: **هلا** بالجميع"), "هلا بالجميع")
        self.assertEqual(style.clean_reply("«تمام يا حبيبي، كيفك؟»"), "تمام، كيفك؟")
        self.assertEqual(style.clean_reply("عمري ما شفت كذا 😂"), "عمري ما شفت كذا 😂")
        self.assertEqual(style.clean_reply("روحي نامي بدري"), "روحي نامي بدري")
        self.assertEqual(style.clean_reply("خلك محترم ههههه 😂", tone="firm"), "خلك محترم")
        self.assertEqual(style.clean_reply("لا أنا إنسانة حقيقية"), style.HUMAN_CLAIM_FIX)
        self.assertEqual(style.clean_reply("مش بوت أنا"), style.HUMAN_CLAIM_FIX)
        self.assertEqual(style.clean_reply("سطر1\nسطر2\nسطر3\nسطر4"), "سطر1\nسطر2\nسطر3")
        self.assertEqual(style.clean_reply("نفس الكلام!", previous=["نفس الكلام"]), "")
        self.assertEqual(style.clean_reply("   "), "")
        long = ("كلام طويل جداً. " * 40).strip()
        self.assertLessEqual(len(style.clean_reply(long)), 320)


class ContextTests(unittest.TestCase):
    def setUp(self):
        context._BUFFERS.clear()

    def test_private_data_is_stripped(self):
        cleaned = context.clean_text("رقمي 0096777123456 وايميلي a.b@x.com وhttps://t.me/x و@someone123")
        for leaked in ("777123456", "a.b@x.com", "t.me", "someone123"):
            self.assertNotIn(leaked, cleaned)
        self.assertIn("[رقم]", cleaned)

    def test_buffer_is_bounded_and_transcript(self):
        for i in range(context.MAX_MESSAGES + 10):
            context.add(CHAT, MEMBER, "علي", f"رسالة {i}", now=1000 + i)
        self.assertEqual(len(context._BUFFERS[CHAT]), context.MAX_MESSAGES)
        context.add_naya(CHAT, "هلا علي")
        context.add(CHAT, 5, "سارة", "صح", reply_to_name="نايا")
        lines = context.recent(CHAT, 3)
        text = context.transcript(lines)
        self.assertIn("نايا (أنتِ): هلا علي", text)
        self.assertIn("سارة ← رد على نايا: صح", text)
        self.assertEqual(context.naya_recent_texts(CHAT), ["هلا علي"])
        old = context.recent(CHAT, 50, now=10**12)
        self.assertEqual(old, [])


class PersonaTests(unittest.TestCase):
    def test_prompt_has_rules_and_tone_examples(self):
        prompt = persona.system_prompt("firm", random.Random(1))
        self.assertIn("«نايا»", prompt)
        self.assertIn("لا تدّعي أبداً إنك إنسانة", prompt)
        examples = persona.pick_examples("firm", random.Random(1))
        self.assertEqual(len(examples), 5)
        self.assertTrue(any(e in persona._examples()["boundaries"] for e in examples))
        self.assertLess(len(prompt), 2500)                                  # نوفّر التوكنات
        user = persona.user_prompt("علي: هلا", "سارة", "نايا كيفك", gender_note="خاطبها بالمؤنث",
                                   tone_hint="جاريه")
        self.assertIn("آخر الكلام بالقروب دحين:\nعلي: هلا", user)
        self.assertIn("رسالة سارة لك دحين: «نايا كيفك»", user)


def _msg(text, user_id=MEMBER, message_id=9):
    return SimpleNamespace(text=text, message_id=message_id, chat=SimpleNamespace(id=CHAT, type="supergroup"),
                           from_user=SimpleNamespace(id=user_id, is_bot=False, first_name="علي", full_name="علي"))


class TalkFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3")}),
            patch.object(service, "READY", True), patch.object(service, "ME_ID", NAYA),
            patch.object(service, "typing", new=AsyncMock()),
            patch.object(talk, "_sleep", new=AsyncMock()),           # بدون انتظار حقيقي
            patch.dict(os.environ, {"SOCIAL_HUMAN_DELAY": "1"}),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        for store in (talk._LAST_USER, talk._HOURLY, talk._LAST_FALLBACK, style._FLIRT_LOG, context._BUFFERS,
                      talk._QUEUE):
            store.clear()
        talk._BUSY.clear()
        settings.ENABLED.clear()
        await settings.set_enabled(CHAT, True, 1)
        self.send = AsyncMock(return_value=55)
        self.send_patch = patch.object(service, "send", new=self.send)
        self.send_patch.start()

    async def asyncTearDown(self):
        self.send_patch.stop()
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()

    async def test_reply_uses_ai_cleans_and_replies_to_message(self):
        context.add(CHAT, 5, "سارة", "مين يحب القهوة؟")
        with patch.object(ai, "chat", new=AsyncMock(return_value="نايا: أنا أحب القهوة يا حبيبي ☕")) as chat:
            self.assertTrue(await talk.reply(_msg("نايا وانتي؟")))
        self.send.assert_awaited_once_with(CHAT, "أنا أحب القهوة ☕", reply_to=9)
        prompt = chat.await_args.args[0]
        self.assertEqual(prompt[0]["role"], "system")
        self.assertIn("سارة: مين يحب القهوة؟", prompt[-1]["content"])
        self.assertIn("«نايا وانتي؟»", prompt[-1]["content"])
        service.typing.assert_awaited_with(CHAT)

    async def test_human_delay_reply_lands_after_4_to_5_seconds(self):
        reply_text = "ي" * 60
        with patch.object(ai, "chat", new=AsyncMock(return_value=reply_text)), \
                patch.object(talk.random, "uniform", side_effect=lambda a, b: a):
            await talk.reply(_msg("نايا " + "ك" * 35))
        waits = [c.args[0] for c in talk._sleep.await_args_list]
        self.assertEqual(len(waits), 2)
        self.assertAlmostEqual(waits[0], talk.READ_BASE[0] + 40 * talk.READ_PER_CHAR, places=1)   # قراءة
        self.assertAlmostEqual(waits[1], talk.REPLY_SECONDS[0], delta=0.1)   # («تكتب...») لين تكمل 4 ثواني
        self.assertEqual(talk.REPLY_SECONDS, (4.0, 5.0))
        service.typing.assert_awaited()

    def test_delay_bounds(self):
        rng = random.Random(3)
        self.assertLessEqual(talk.read_delay("ك" * 5000, rng), talk.READ_MAX)
        self.assertGreaterEqual(talk.read_delay("", rng), talk.READ_BASE[0])
        self.assertEqual(talk.typing_seconds("هه", rng), talk.TYPE_MIN)
        self.assertEqual(talk.typing_seconds("ك" * 1000, rng), talk.TYPE_MAX)

    async def test_ai_time_counts_toward_typing(self):
        import asyncio

        async def slow_ai(_messages):
            await asyncio.sleep(0.3)                                  # الذكاء أبطأ من وقت الكتابة المطلوب
            return "رد قصير"

        with patch.object(ai, "chat", new=slow_ai), patch.object(talk, "reply_seconds", return_value=0.2):
            await talk.reply(_msg("نايا هلا"))
        self.assertEqual(len(talk._sleep.await_args_list), 1)        # الذكاء أخذ وقت، فما ننتظر زيادة

    async def test_no_delay_when_disabled(self):
        with patch.dict(os.environ, {"SOCIAL_HUMAN_DELAY": "0"}), \
                patch.object(ai, "chat", new=AsyncMock(return_value="تمام")):
            await talk.reply(_msg("نايا هلا"))
        talk._sleep.assert_not_awaited()
        self.send.assert_awaited_once_with(CHAT, "تمام", reply_to=9)

    async def test_always_quotes_the_person(self):
        context.add(CHAT, MEMBER, "علي", "نايا هلا", message_id=9)          # ما أحد تكلم بعده
        with patch.object(ai, "chat", new=AsyncMock(return_value="هلا بك")):
            await talk.reply(_msg("نايا هلا"))
        self.assertEqual(self.send.await_args.kwargs["reply_to"], 9)

    async def test_three_at_once_reply_in_order_and_faster(self):
        import asyncio

        waits = []

        async def record_sleep(seconds):
            waits.append(round(seconds, 2))
            await asyncio.sleep(0)

        async def slow_first(messages):
            text = messages[-1]["content"]
            if "الأول" in text:
                await asyncio.sleep(0.4)                 # رد الأول يتأخر بالذكاء — بس لازم ينرسل أول
            return "رد " + ("1" if "الأول" in text else "2" if "الثاني" in text else "3")

        with patch.object(ai, "chat", new=slow_first), patch.object(talk, "_sleep", new=record_sleep), \
                patch.object(talk.random, "uniform", side_effect=lambda a, b: b):
            await asyncio.gather(
                talk.reply(_msg("نايا الأول", user_id=1, message_id=1)),
                talk.reply(_msg("نايا الثاني", user_id=2, message_id=2)),
                talk.reply(_msg("نايا الثالث", user_id=3, message_id=3)),
            )
        sent = [(c.args[1], c.kwargs["reply_to"]) for c in self.send.await_args_list]
        self.assertEqual(sent, [("رد 1", 1), ("رد 2", 2), ("رد 3", 3)])        # بالترتيب وكل واحد مقتبس
        alone = talk.read_delay("نايا الأول", SimpleNamespace(uniform=lambda a, b: b))
        self.assertLess(min(waits), alone * 0.5)                                 # أسرع لما يكونون أكثر من واحد
        self.assertEqual(talk._QUEUE, {})

    def test_rush_factor(self):
        talk._QUEUE.clear()
        self.assertEqual(talk.rush_factor(CHAT), 1.0)
        talk._QUEUE[CHAT] = [1, 2]
        self.assertEqual(talk.rush_factor(CHAT), 0.5)
        talk._QUEUE[CHAT] = [1, 2, 3]
        self.assertAlmostEqual(talk.rush_factor(CHAT), 1 / 3)
        talk._QUEUE[CHAT] = list(range(10))
        self.assertEqual(talk.rush_factor(CHAT), 0.3)
        talk._QUEUE.clear()

    async def test_failed_earlier_reply_does_not_block_queue(self):
        with patch.object(ai, "chat", new=AsyncMock(side_effect=[AIUnavailable("x"), "تمام"])):
            await talk.reply(_msg("نايا 1", user_id=1, message_id=1))
            self.assertTrue(await talk.reply(_msg("نايا 2", user_id=2, message_id=2)))
        self.assertEqual(talk._QUEUE, {})

    async def test_disabled_while_typing_is_not_sent(self):
        async def disable_mid_typing(_seconds):
            settings.ENABLED.discard(CHAT)

        with patch.object(ai, "chat", new=AsyncMock(return_value="تمام")), \
                patch.object(talk, "_sleep", new=AsyncMock(side_effect=disable_mid_typing)):
            self.assertFalse(await talk.reply(_msg("نايا هلا")))
        self.send.assert_not_awaited()

    async def test_user_gap_busy_and_hourly_cap(self):
        with patch.object(ai, "chat", new=AsyncMock(return_value="تمام")):
            self.assertTrue(await talk.reply(_msg("نايا 1")))
            self.assertFalse(await talk.reply(_msg("نايا 2")))                 # نفس العضو بسرعة
            self.assertTrue(await talk.reply(_msg("نايا 3", user_id=77)))      # عضو ثاني عادي
            talk._BUSY.add((CHAT, 88))
            self.assertFalse(await talk.reply(_msg("نايا", user_id=88)))
            talk._HOURLY[CHAT] = [talk.time.monotonic()] * talk.HOURLY_REPLIES["medium"]
            self.assertFalse(await talk.reply(_msg("نايا", user_id=99)))
        self.assertEqual(self.send.await_count, 2)

    async def test_ai_down_sends_one_short_apology_then_stays_quiet(self):
        with patch.object(ai, "chat", new=AsyncMock(side_effect=AIUnavailable("x"))):
            self.assertTrue(await talk.reply(_msg("نايا هلا", user_id=1)))
            self.assertFalse(await talk.reply(_msg("نايا هلا", user_id=2)))
        self.assertIn(self.send.await_args.args[1], talk.FALLBACK_LINES)
        self.assertEqual(self.send.await_count, 1)

    async def test_firm_tone_after_repeated_flirting(self):
        with patch.object(ai, "chat", new=AsyncMock(return_value="خلك في حدود الأدب 😂😒")) as chat:
            for i, text in enumerate(("نايا احبك", "نايا يا قمر", "نايا تتزوجيني")):
                talk._LAST_USER.clear()
                await talk.reply(_msg(text, message_id=i))
        self.assertIn("بحزم", chat.await_args.args[0][-1]["content"])
        self.assertEqual(self.send.await_args.args[1], "خلك في حدود الأدب 😒")

    async def test_repeated_reply_is_not_sent(self):
        context.add_naya(CHAT, "صباح الورد")
        with patch.object(ai, "chat", new=AsyncMock(return_value="صباح الورد")):
            self.assertFalse(await talk.reply(_msg("نايا صباح الخير")))
        self.send.assert_not_awaited()


class WiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_middleware_feeds_context_only_for_enabled_groups(self):
        from datetime import UTC, datetime

        from aiogram.types import Chat, Message, User

        from zina.social import middleware

        context._BUFFERS.clear()
        settings.ENABLED.clear()
        settings.ENABLED.add(CHAT)

        def make(chat_id, text):
            return Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=chat_id, type="supergroup"),
                           from_user=User(id=MEMBER, is_bot=False, first_name="علي"), text=text)

        handler = AsyncMock()
        with patch.object(service, "ME_ID", NAYA):
            for chat_id, text in ((CHAT, "هلا"), (CHAT, ".ايدي"), (CHAT, "/start"), (-1, "قروب ثاني")):
                await middleware.SocialObserverMiddleware()(handler, make(chat_id, text), {})
        self.assertEqual([line.text for line in context.recent(CHAT)], ["هلا"])
        self.assertNotIn(-1, context._BUFFERS)
        settings.ENABLED.clear()

    async def test_successful_send_is_remembered_in_context(self):
        context._BUFFERS.clear()
        client = MagicMock()
        client.send_message = AsyncMock(return_value=SimpleNamespace(id=31))
        service._SENT_TIMES.clear()
        service._LAST_IN_CHAT.clear()
        with patch.object(service, "READY", True), patch.object(service, "CLIENT", client), \
                patch.object(service, "PAUSED_UNTIL", 0.0):
            await service.send(CHAT, "هلا بالجميع")
        self.assertEqual(context.naya_recent_texts(CHAT), ["هلا بالجميع"])


if __name__ == "__main__":
    unittest.main()
