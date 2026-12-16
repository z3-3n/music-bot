"""R46: مفتاح NVIDIA المجاني القوي + «فيد» (فيديو ≤10 دقايق ≤50 ميجا) + «بحث» يسأل صوت ولا فيديو."""
import os
import tempfile
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.types import CallbackQuery, Chat, Message, User

from zina import ai_pool, command_menu
from zina.command_locks import KNOWN_COMMANDS
from zina.music import commands as R
from zina.music import engine as E
from zina.social import ai as social_ai

GROUP = Chat(id=-100123, type="supergroup", title="G")


def make_message(text, user_id=55):
    return Message(message_id=1, date=datetime.now(UTC), chat=GROUP,
                   from_user=User(id=user_id, is_bot=False, first_name="T"), text=text)


class _Resp:
    def __init__(self, status, content="", text=""):
        self.status_code, self._content, self.text, self.headers = status, content, text, {}

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


# ═══════════════════════════ NVIDIA ═══════════════════════════
class NvidiaPoolTests(unittest.IsolatedAsyncioTestCase):
    def test_naya_order_gemini_then_nvidia(self):
        pool = social_ai.build_pool({"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "nv", "GROQ_API_KEY": "q"})
        names = [p.name for p, _m in pool.routes]
        self.assertEqual(names, ["gemini#1", "nvidia#1", "groq#1"])
        nvidia_models = dict((p.name, m) for p, m in pool.routes)["nvidia#1"]
        self.assertEqual(nvidia_models[0], "moonshotai/kimi-k3.1-pro")

    def test_old_custom_order_still_gets_nvidia_after_main(self):
        env = {"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "nv", "OPENROUTER_API_KEY": "o",
               "SOCIAL_AI_ORDER": "gemini,openrouter"}
        names = [p.name for p, _m in social_ai.build_pool(env).routes]
        self.assertEqual(names, ["gemini#1", "nvidia#1", "openrouter#1"])

    def test_no_key_no_nvidia(self):
        names = [p.name for p, _m in social_ai.build_pool({"GEMINI_API_KEY": "g"}).routes]
        self.assertEqual(names, ["gemini#1"])

    def test_call_backup_puts_nvidia_last(self):
        pool = social_ai.build_pool({"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "nv", "GROQ_API_KEY": "q"})
        token = social_ai._SKIP_GEMINI.set(True)
        try:
            order = [p.name for p, _m in pool.candidates()]
        finally:
            social_ai._SKIP_GEMINI.reset(token)
        self.assertEqual(order[0], "groq#1")
        self.assertEqual(order[-1], "nvidia#1")

    def test_zeena_pool_uses_nvidia_as_backup(self):
        pool = ai_pool.build_pool({"GROQ_API_KEY": "q", "NVIDIA_API_KEY": "nv"})
        self.assertEqual(pool.extra.name, "nvidia#1")
        self.assertEqual(pool.extra.base_url, ai_pool.NVIDIA_BASE_URL)
        self.assertIn("moonshotai/kimi-k3.1-pro", pool.extra_models)
        custom = ai_pool.build_pool({"GROQ_API_KEY": "q", "NVIDIA_API_KEY": "nv",
                                     "EXTRA_AI_API_KEY": "e", "EXTRA_AI_BASE_URL": "https://x/v1", "EXTRA_AI_MODEL": "m"})
        self.assertEqual(custom.extra.name, "extra")                  # الإعداد القديم ما يتغير

    def test_payload_gives_thinking_room(self):
        provider = ai_pool.Provider("nvidia#1", ai_pool.NVIDIA_BASE_URL, "nv", is_groq=False)
        payload = ai_pool.Pool._payload(provider, "m", {"max_tokens": 220, "messages": []}, "low")
        self.assertEqual(payload["max_tokens"], ai_pool.NVIDIA_MIN_TOKENS)
        groq = ai_pool.Provider("groq#1", ai_pool.GROQ_BASE_URL, "q")
        self.assertEqual(ai_pool.Pool._payload(groq, "m", {"max_tokens": 220}, None)["max_tokens"], 220)

    async def test_empty_or_gone_model_moves_on(self):
        pool = social_ai.build_pool({"NVIDIA_API_KEY": "nv", "SOCIAL_AI_ORDER": "nvidia",
                                     "NVIDIA_MODELS": "a,b,c"})
        answers = {"a": _Resp(410, text="gone"), "b": _Resp(200, ""), "c": _Resp(200, "هلا")}
        sent = []

        async def fake_post(provider, path, timeout, json=None, **kw):
            sent.append(json["model"])
            return answers.get(json["model"], _Resp(404, text="not found"))

        with patch.object(pool, "_post", new=fake_post):
            result = await pool.chat(messages=[], max_tokens=50)
        self.assertEqual(result.choices[0].message.content, "هلا")
        self.assertEqual(sent[:3], ["a", "b", "c"])
        self.assertNotIn("a", [m for _p, m in pool.candidates()])     # 410 = انشال ← مبرّد


# ═══════════════════════════ «فيد» ═══════════════════════════
class VideoFileCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.replies, self.spawned = [], []

        async def fake_reply(message, text, **kwargs):
            self.replies.append(text)
            return SimpleNamespace(message_id=99, chat=message.chat)

        def fake_spawn(coro):
            self.spawned.append(coro.cr_code.co_name)
            coro.close()

        self.patches = [patch.object(Message, "reply", new=fake_reply), patch.object(R, "spawn", new=fake_spawn),
                        patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True))]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()

    async def test_filter_and_handler(self):
        bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="ZeenaBot")))
        flt = R.MusicCommand(R.VIDEO_FILE_WORDS)
        self.assertEqual((await flt(make_message("فيد فيروز"), bot))["music_args"], "فيروز")
        self.assertFalse(await flt(make_message("فيديو حلو"), bot))
        await R.music_video_file(make_message("فيد فيروز"), "فيروز", True)
        self.assertEqual(self.spawned, ["_video_file_flow"])
        self.spawned.clear()
        await R.music_video_file(make_message("فيد"), "", True)                 # لحالها: سكوت
        self.assertEqual((self.spawned, len(self.replies)), ([], 1))

    async def test_flow_skips_results_longer_than_ten_minutes(self):
        results = [{"title": "حفلة", "url": "https://youtu.be/long", "duration": 3600, "channel": "c"},
                   {"title": "كليب", "url": "https://youtu.be/ok", "duration": 240, "channel": "c"}]
        deliver = AsyncMock()
        with patch.object(E, "search_youtube", new=AsyncMock(return_value=results)), \
                patch.object(E, "deliver_video", new=deliver):
            await R._video_file_flow(make_message("فيد x"), "x", SimpleNamespace(message_id=9))
        self.assertEqual(deliver.call_args.args[1].url, "https://youtu.be/ok")

    async def test_flow_all_too_long(self):
        results = [{"title": "حفلة", "url": "u", "duration": 3600, "channel": "c"}]
        edit = AsyncMock()
        with patch.object(E, "search_youtube", new=AsyncMock(return_value=results)), patch.object(E, "edit", new=edit):
            await R._video_file_flow(make_message("فيد x"), "x", SimpleNamespace(message_id=9))
        self.assertIn("10 دقايق", edit.call_args.args[2])

    def test_listed_everywhere(self):
        self.assertIn("فيد", KNOWN_COMMANDS)
        self.assertIn("فيد", R.MUSIC_BARE_COMMANDS)
        self.assertIn("<code>فيد</code>", R.HELP_TEXT)
        self.assertIn("<code>فيد</code>", str(command_menu.NODES["g_music"]))


class VideoFileEngineTests(unittest.IsolatedAsyncioTestCase):
    def test_lower_quality_when_over_50mb(self):
        tmp = tempfile.mkdtemp()
        heights = []

        def fake_download(url, fallback, video, *, height, max_seconds, tag):
            heights.append((height, max_seconds, tag))
            path = os.path.join(tmp, f"{height}.mp4")
            with open(path, "wb") as f:
                f.truncate(60 * 1024 * 1024 if height == 720 else 10 * 1024 * 1024)
            return {"title": "t"}, path

        with patch.object(E, "ytdl_download", new=fake_download):
            _info, path = E.download_video_file("https://youtu.be/a")
        self.assertEqual(heights, [(720, 600, "_f720"), (480, 600, "_f480")])
        self.assertTrue(path.endswith("480.mp4"))
        self.assertFalse(os.path.exists(os.path.join(tmp, "720.mp4")))        # الكبير انحذف

    def test_too_big_even_lowest(self):
        tmp = tempfile.mkdtemp()

        def fake_download(url, fallback, video, *, height, max_seconds, tag):
            path = os.path.join(tmp, f"{height}.mp4")
            with open(path, "wb") as f:
                f.truncate(51 * 1024 * 1024)
            return {}, path

        with patch.object(E, "ytdl_download", new=fake_download):
            with self.assertRaises(E.MusicError):
                E.download_video_file("u")

    def test_download_once_rejects_long_before_downloading(self):
        ydl = MagicMock()
        ydl.__enter__.return_value = ydl
        ydl.extract_info.return_value = {"duration": 700, "title": "x"}
        with patch.object(E, "YoutubeDL", return_value=ydl):
            with self.assertRaises(E.MusicError):
                E._download_once("u", max_seconds=600)
        ydl.process_ie_result.assert_not_called()

    async def test_deliver_video_sends_video_and_cleans(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "v.mp4")
        open(path, "wb").write(b"x")
        bot = SimpleNamespace(send_video=AsyncMock())
        with patch.object(E, "download_video_file", return_value=({"width": 1280, "height": 720, "duration": 200}, path)), \
                patch.object(E, "BOT", bot), patch.object(E, "edit", new=AsyncMock()), \
                patch.object(E, "delete", new=AsyncMock()), patch.object(E, "file_in_use", return_value=False):
            await E.deliver_video(-1, E.Track(title="x", url="https://youtu.be/a", duration=200), 5,
                                  SimpleNamespace(message_id=9))
        kwargs = bot.send_video.call_args.kwargs
        self.assertTrue(kwargs["supports_streaming"])
        self.assertEqual((kwargs["width"], kwargs["height"]), (1280, 720))
        self.assertFalse(os.path.exists(path))

    async def test_deliver_video_rejects_long_track(self):
        notify, download = AsyncMock(), MagicMock()
        with patch.object(E, "notify", new=notify), patch.object(E, "download_video_file", new=download):
            await E.deliver_video(-1, E.Track(title="x", url="u", duration=900), None, None)
        download.assert_not_called()
        self.assertIn("10 دقايق", notify.call_args.args[1])


# ═══════════════════════════ «بحث» يسأل صوت ولا فيديو ═══════════════════════════
class SearchChoiceTests(unittest.IsolatedAsyncioTestCase):
    def cq(self, data, user_id=55):
        return CallbackQuery(id="1", from_user=User(id=user_id, is_bot=False, first_name="U"),
                             chat_instance="c", data=data, message=make_message("x"))

    async def run_cb(self, data, user_id=55):
        spawned, answers = [], []
        send = AsyncMock()

        async def fake_answer(cq, text=None, alert=False):
            answers.append((text, alert))

        with patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True)), \
                patch.object(R, "answer", new=fake_answer), patch.object(E, "send", new=send), \
                patch.object(E, "delete", new=AsyncMock()), \
                patch.object(R, "spawn", new=lambda c: (spawned.append(c.cr_code.co_name), c.close())):
            await R.music_callback(self.cq(data, user_id), bot=None)
        return spawned, answers, send

    def setUp(self):
        self.sid = E.save_search("q", [{"title": "قصير", "duration": 200, "channel": "c", "url": "https://youtu.be/a"},
                                       {"title": "طويل", "duration": 1200, "channel": "c", "url": "https://youtu.be/b"}], 55)

    async def test_pick_asks_audio_or_video(self):
        spawned, _answers, send = await self.run_cb(f"mu:sp:{self.sid}:0")
        self.assertEqual(spawned, [])
        datas = [b.callback_data for row in send.call_args.args[2].inline_keyboard for b in row]
        self.assertIn(f"mu:sa:{self.sid}:0:55", datas)
        self.assertIn(f"mu:sv:{self.sid}:0:55", datas)
        self.assertTrue(all(len(d.encode()) <= 64 for d in datas))
        self.assertIn("صوت", send.call_args.args[1])

    async def test_video_choice_sends_video(self):
        spawned, _a, _s = await self.run_cb(f"mu:sv:{self.sid}:0:55")
        self.assertEqual(spawned, ["deliver_video"])

    async def test_audio_choice_sends_audio(self):
        spawned, _a, _s = await self.run_cb(f"mu:sa:{self.sid}:1:55")
        self.assertEqual(spawned, ["deliver_audio"])

    async def test_choice_only_for_who_picked(self):
        spawned, answers, _s = await self.run_cb(f"mu:sv:{self.sid}:0:55", user_id=77)
        self.assertEqual(spawned, [])
        self.assertTrue(answers[0][1])

    async def test_long_video_refused(self):
        spawned, answers, _s = await self.run_cb(f"mu:sv:{self.sid}:1:55")
        self.assertEqual(spawned, [])
        self.assertIn("10 دقايق", answers[0][0])


if __name__ == "__main__":
    unittest.main()
