"""R47: مخ نايا بالمكالمة NVIDIA أول (يسابقه Gemini)، والبصمات/الكتابة Gemini أول + أمر «فحص الذكاء»."""
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import methods as M
from aiogram.types import User

from dispatcher_harness import OWNER_ID, DispatcherHarness
from zina.command_locks import KNOWN_COMMANDS
from zina import command_menu
from zina.social import ai
from zina.social import commands as social_commands

ENV = {"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "nv", "GROQ_API_KEY": "q",
       "NVIDIA_MODELS": "moonshotai/kimi-k3.1-pro,minimaxai/minimax-m3.1-flash"}


class _Resp:
    def __init__(self, status, content="هلا"):
        self.status_code, self._content, self.text, self.headers = status, content, "", {}

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def _names(pool, call=False, backup=False):
    tokens = [ai._CALL_MODE.set(call), ai._SKIP_GEMINI.set(backup)]
    try:
        return [(p.name.split("#")[0], m) for p, m in pool.candidates()]
    finally:
        ai._SKIP_GEMINI.reset(tokens[1])
        ai._CALL_MODE.reset(tokens[0])


class CallBrainOrderTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict("os.environ", {}, clear=False)
        self.env.start()
        self.pool = ai.build_pool(ENV)

    def tearDown(self):
        self.env.stop()

    def test_call_primary_is_nvidia_fast_model_first(self):
        names = _names(self.pool, call=True)
        self.assertEqual({n for n, _m in names}, {"nvidia"})
        self.assertIn("flash", names[0][1])

    def test_call_backup_is_gemini_then_rest_without_nvidia(self):
        names = _names(self.pool, call=True, backup=True)
        self.assertEqual(names[0][0], "gemini")
        self.assertNotIn("nvidia", {n for n, _m in names})
        token = ai._CALL_MODE.set(True)
        try:
            self.assertTrue(self.pool.has_backup())
        finally:
            ai._CALL_MODE.reset(token)

    def test_voice_notes_and_chat_gemini_first(self):
        names = _names(self.pool)
        self.assertEqual(names[0][0], "gemini")
        self.assertIn("nvidia", {n for n, _m in names})            # احتياطي بعده

    def test_env_can_return_calls_to_gemini(self):
        with patch.dict("os.environ", {"SOCIAL_CALL_AI": "gemini"}):
            names = _names(self.pool, call=True)
        self.assertEqual(names[0][0], "gemini")

    def test_without_nvidia_key_calls_unchanged(self):
        pool = ai.build_pool({"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"})
        self.assertEqual(_names(pool, call=True)[0][0], "gemini")
        self.assertEqual(_names(pool, call=True, backup=True)[0][0], "groq")

    def test_nvidia_never_gets_audio(self):
        provider = [p for p, _m in self.pool.routes if p.name.startswith("nvidia")][0]
        messages = ai.with_audio([{"role": "user", "content": "نايا كيفك"}], b"RIFFxxxx")
        payload = self.pool._payload(provider, "m", {"messages": messages, "max_tokens": 50}, "low")
        self.assertEqual(payload["messages"][-1]["content"], "نايا كيفك")
        gemini = [p for p, _m in self.pool.routes if p.name.startswith("gemini")][0]
        self.assertIsInstance(self.pool._payload(gemini, "m", {"messages": messages}, "low")["messages"][-1]["content"],
                              list)

    def test_nvidia_win_does_not_pause_gemini_audio(self):
        ai._AUDIO_STATE.update(fails=0, off_until=float("-inf"))
        for _ in range(5):
            ai._audio_result("nvidia#1")
        self.assertEqual(ai._AUDIO_STATE["fails"], 0)
        self.assertEqual(ai._AUDIO_STATE["off_until"], float("-inf"))


class CallChatUsesNvidiaTests(unittest.IsolatedAsyncioTestCase):
    async def test_call_reply_comes_from_nvidia(self):
        pool = ai.build_pool(ENV)
        sent = []

        async def fake_post(provider, path, timeout, json=None, **kw):
            sent.append(provider.name.split("#")[0])
            return _Resp(200, "هلا والله")

        with patch.object(ai, "pool", return_value=pool), patch.object(pool, "_post", new=fake_post), \
                patch.object(ai, "budget_left", return_value=100):
            text = await ai.chat([{"role": "user", "content": "نايا"}], hedge_after=2.0)
            self.assertEqual(text, "هلا والله")
            self.assertEqual(sent, ["nvidia"])
            sent.clear()
            await ai.chat([{"role": "user", "content": "نايا"}])          # بصمة/كتابة
            self.assertEqual(sent, ["gemini"])


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_reports_each_provider(self):
        pool = ai.build_pool({"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "nv"})
        answers = {"nvidia": _Resp(200), "gemini": _Resp(401)}

        async def fake_post(provider, path, timeout, json=None, **kw):
            return answers[provider.name.split("#")[0]]

        with patch.object(ai, "pool", return_value=pool), patch.object(pool, "_post", new=fake_post):
            lines = await ai.probe()
        self.assertTrue(lines[0].startswith("✅ NVIDIA شغال"))
        self.assertIn("المفتاح غلط", lines[1])
        self.assertIn("ما فيه مفتاح", lines[2])                       # Groq
        self.assertNotIn("nv", " ".join(lines).replace("NVIDIA", ""))   # المفتاح ما ينطبع


class ProbeCommandTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.p = [patch.object(social_commands, "OWNER_IDS", {OWNER_ID}),
                  patch.object(ai, "probe", new=AsyncMock(return_value=["✅ NVIDIA شغال — kimi (1.0 ثانية)"])),
                  patch("zina.social.tts.probe_voice", new=AsyncMock(return_value=["✅ صوت مفتاح 1 (المكالمة) شغال"]))]
        for p in self.p:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.p):
            p.stop()
        await super().asyncTearDown()

    def edits(self):
        return [c.text for c in self.calls if isinstance(c, M.EditMessageText)]

    async def test_owner_private_and_group(self):
        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")
        await self.say_private(owner, "فحص نفيديا")
        self.assertTrue(any("NVIDIA شغال" in t for t in self.edits()))
        self.calls.clear()
        await self.say(owner, "فحص الذكاء")
        self.assertTrue(any("NVIDIA شغال" in t for t in self.edits()))

    async def test_others_refused(self):
        await self.say(self.member(), "فحص الذكاء")
        self.assertIn("هذا الأمر للمطور الأساسي بس.", self.replies())
        ai.probe.assert_not_called()

    def test_listed(self):
        self.assertIn("فحص الذكاء", KNOWN_COMMANDS)
        self.assertIn("<code>فحص الذكاء</code>", str(command_menu.NODES["d_owner"]))


if __name__ == "__main__":
    unittest.main()
