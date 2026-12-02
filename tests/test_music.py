import json
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.types import Audio, CallbackQuery, Chat, Message, Update, User

from zina.command_locks import KNOWN_COMMANDS, CommandTextMiddleware
from zina.music import engine as E
from zina.music import commands as R

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
GROUP = Chat(id=-100123, type="supergroup", title="G")
PRIVATE = Chat(id=55, type="private")


def make_message(text=None, *, chat=GROUP, user_id=55, message_id=1, reply_to=None, audio=None, caption=None):
    return Message(
        message_id=message_id,
        date=datetime.now(UTC),
        chat=chat,
        from_user=User(id=user_id, is_bot=False, first_name="Tester"),
        text=text,
        caption=caption,
        audio=audio,
        reply_to_message=reply_to,
    )


def track(title="Song", requester_id=55, **kw):
    return E.register(E.Track(title=title, url=f"https://youtu.be/{title}", requester="T",
                              requester_id=requester_id, **kw))


class CommandParsingTests(unittest.TestCase):
    def test_bare_music_words_are_known_zeena_commands(self):
        missing = [word for word in R.MUSIC_BARE_COMMANDS if word not in KNOWN_COMMANDS]
        self.assertEqual(missing, [])

    def test_parse_command_handles_prefixes_and_bot_username(self):
        self.assertEqual(R.parse_command("/play@ZeenaBot فيروز"), ("play", "فيروز", True, "zeenabot"))
        self.assertEqual(R.parse_command(".شغل  عبدالمجيد عبدالله"), ("شغل", "عبدالمجيد عبدالله", True, ""))
        self.assertEqual(R.parse_command("يوت"), ("يوت", "", False, ""))
        self.assertIsNone(R.parse_command("   "))

    def test_zeena_toggle_phrases_are_not_treated_as_play(self):
        self.assertTrue(R.is_reserved("تشغيل", "الذكاء"))
        self.assertTrue(R.is_reserved("تشغيل", "الموسيقى"))
        self.assertTrue(R.is_reserved("ايقاف", "الذكاء للجميع"))
        self.assertFalse(R.is_reserved("تشغيل", "فيروز"))
        self.assertFalse(R.is_reserved("شغل", "الذكاء"))


class MusicFilterTests(unittest.IsolatedAsyncioTestCase):
    async def check(self, flt, text, *, chat=GROUP, source=None, caption=None, audio=None):
        bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="ZeenaBot")))
        data = {} if source is None else {"zeena_command_source_text": source}
        return await flt(make_message(text, chat=chat, caption=caption, audio=audio), bot, **data)

    async def test_play_filter(self):
        flt = R.MusicCommand(R.PLAY_WORDS)
        self.assertEqual(await self.check(flt, ".شغل فيروز", source="شغل فيروز"),
                         {"music_args": "فيروز", "music_bare": True, "music_cmd": "شغل"})
        self.assertEqual((await self.check(flt, "/play x", source="/play x"))["music_bare"], False)
        self.assertFalse(await self.check(flt, ".تشغيل الذكاء", source="تشغيل الذكاء"))
        self.assertFalse(await self.check(flt, ".تشغيل الموسيقى"))
        self.assertFalse(await self.check(flt, "/play@OtherBot x"))
        self.assertTrue(await self.check(flt, "/play@ZeenaBot x"))
        # كلمة بدون بادئة غير مسموحة (play) ما تشتغل
        self.assertFalse(await self.check(flt, "play x", chat=PRIVATE))
        self.assertTrue(await self.check(flt, "شغل x", chat=PRIVATE))
        # الكابشن يحتاج بادئة
        self.assertFalse(await self.check(flt, None, caption="شغل"))
        self.assertTrue(await self.check(flt, None, caption="/شغل"))

    async def test_controls_never_take_arguments(self):
        flt = R.MusicCommand(R.CONTROL_WORDS, allow_args=False)
        self.assertTrue(await self.check(flt, ".ايقاف"))
        self.assertFalse(await self.check(flt, ".ايقاف الذكاء"))
        self.assertFalse(await self.check(flt, ".ايقاف الالعاب"))
        self.assertTrue(await self.check(flt, "/skip"))

    async def test_two_word_help(self):
        flt = R.MusicCommand(R.HELP_WORDS | {"موسيقى"}, allow_args=False)
        self.assertTrue(await self.check(flt, ".اوامر الموسيقى"))
        self.assertTrue(await self.check(flt, ".موسيقى"))
        self.assertFalse(await self.check(flt, ".موسيقى فيروز"))
        self.assertFalse(await self.check(flt, ".اوامر"))


class DispatcherRoutingTests(unittest.IsolatedAsyncioTestCase):
    """تمرير رسائل حقيقية عبر Middleware زينا + راوتر الموسيقى."""

    async def asyncSetUp(self):
        self.bot = Bot(TOKEN)
        self.dp = Dispatcher()
        self.dp.message.outer_middleware(CommandTextMiddleware())
        self.dp.include_router(R.router)
        self.replies = []

        async def fake_reply(message, text, **kwargs):
            self.replies.append(text)
            return SimpleNamespace(message_id=99, chat=message.chat)

        self.spawned = []

        def fake_spawn(coro):
            self.spawned.append(coro.cr_code.co_name)
            coro.close()

        self.patches = [
            patch("zina.command_locks.record_group_message", new=AsyncMock()),
            patch("zina.command_locks._cached_rows", new=AsyncMock(return_value=[])),
            patch.object(Message, "reply", new=fake_reply),
            patch.object(R, "spawn", new=fake_spawn),
            patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True)),
            patch.object(E, "ENABLED", True),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        R.router._parent_router = None
        await self.bot.session.close()

    async def feed(self, text, **kw):
        message = make_message(text, **kw)
        await self.dp.feed_update(self.bot, Update(update_id=1, message=message))

    async def test_bare_play_word_reaches_music(self):
        await self.feed("شغل فيروز")
        self.assertEqual(self.spawned, ["_play_flow"])
        self.assertEqual(self.replies, ["🔎 جاري البحث ..."])

    async def test_play_only_at_start_or_after_bot_name(self):
        for text in ("شغل فيروز", "تشغيل فيروز", "زينا شغل فيروز", "زينا تشغيل فيروز",
                     "يا زينا شغل فيروز", "زينا، تشغيل فيروز", "/play فيروز"):
            self.spawned.clear()
            await self.feed(text)
            self.assertEqual(self.spawned, ["_play_flow"], text)
        self.spawned.clear()
        for text in ("ابي احد شغل فيروز", "ممكن تشغيل فيروز", "زينا ابي شغل فيروز",
                     "شغلني الموضوع", "تشغيلها صعب", "الحين شغل"):
            await self.feed(text)
        self.assertEqual(self.spawned, [])

    async def test_bare_play_without_args_is_silent(self):
        await self.feed("شغل")
        self.assertEqual((self.spawned, self.replies), ([], []))

    async def test_toggle_commands_pass_through(self):
        for text in ("تشغيل الموسيقى", "تشغيل الذكاء", "ايقاف الذكاء", "ايقاف الالعاب"):
            await self.feed(text)
        self.assertEqual((self.spawned, self.replies), ([], []))

    async def test_normal_chat_is_ignored(self):
        for text in ("هلا والله", "شغلني الموضوع", "التالي", "وقف"):
            await self.feed(text)
        self.assertEqual((self.spawned, self.replies), ([], []))

    async def test_reply_to_audio_plays_it(self):
        audio = Audio(file_id="AUD1", file_unique_id="u1", duration=200, title="Hello", performer="Adele")
        original = make_message(None, audio=audio, message_id=5)
        await self.feed("/شغل", reply_to=original)
        self.assertEqual(self.spawned, ["_play_flow"])

    async def test_music_disabled_for_group(self):
        with patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=False)):
            await self.feed("شغل فيروز")
        self.assertEqual(self.spawned, [])
        self.assertIn("متوقفة", self.replies[0])

    async def test_without_assistant_explains_and_suggests_yt(self):
        with patch.object(E, "ENABLED", False), patch.object(E, "DISABLED_REASON", "ناقص SESSION_STRING"):
            await self.feed("شغل فيروز")
            await self.feed("يوت فيروز")
        self.assertIn("SESSION_STRING", self.replies[0])
        self.assertEqual(self.spawned, ["_yt_flow"])  # يوت يشتغل بدون حساب المساعد

    async def test_control_requires_manager_or_requester(self):
        st = E.get_state(GROUP.id)
        st.current = track("Ctl", requester_id=777)
        try:
            with patch.object(R, "power", new=AsyncMock(return_value=100)), \
                 patch.object(E, "control", new=AsyncMock(return_value=("⏭ تم التخطي.", False))) as control:
                await self.feed("تخطي")
                self.assertIn("🚫", self.replies[-1])
                control.assert_not_awaited()
                await self.feed("تخطي", user_id=777)          # صاحب الطلب
                with patch.object(R, "power", new=AsyncMock(return_value=300)):
                    await self.feed("تخطي")                    # مدير
                self.assertEqual(control.await_count, 2)
        finally:
            E.STATES.pop(GROUP.id, None)


class CallbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = E.JsonStore(Path(self.tmp.name) / "fav.json")
        self.patches = [
            patch.object(E, "FAVORITES", self.store),
            patch.object(R, "is_feature_enabled", new=AsyncMock(return_value=True)),
            patch.object(R, "answer", new=AsyncMock()),
            patch.object(E, "edit", new=AsyncMock(return_value=True)),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def cq(self, data, user_id=55, chat=GROUP):
        return CallbackQuery(id="1", from_user=User(id=user_id, is_bot=False, first_name="U"),
                             chat_instance="c", data=data, message=make_message("x", chat=chat))

    async def test_favorite_button_saves_per_user(self):
        t = track("FavSong")
        await R.music_callback(self.cq(f"mu:fv:{t.uid}"), bot=None)
        await R.music_callback(self.cq(f"mu:fv:{t.uid}"), bot=None)
        self.assertEqual([i["title"] for i in E.fav_list(55)], ["FavSong"])
        self.assertIn("موجودة", R.answer.await_args.args[1])
        saved = json.loads((Path(self.tmp.name) / "fav.json").read_text(encoding="utf-8"))
        self.assertIn("55", saved)

    async def test_favorite_button_is_group_only(self):
        t = track("Priv")
        await R.music_callback(self.cq(f"mu:fv:{t.uid}", chat=PRIVATE), bot=None)
        self.assertEqual(E.fav_list(55), [])

    async def test_other_users_cannot_touch_my_favorites(self):
        E.fav_add(55, track("Mine"))
        await R.music_callback(self.cq("mu:fd:55:0:0", user_id=66), bot=None)
        self.assertEqual(len(E.fav_list(55)), 1)
        self.assertIn("🔒", R.answer.await_args.args[1])
        await R.music_callback(self.cq("mu:fd:55:0:0", user_id=55), bot=None)
        self.assertEqual(E.fav_list(55), [])

    async def test_play_favorite_enqueues(self):
        E.fav_add(55, track("PlayMe"))
        spawned = []
        with patch.object(E, "ENABLED", True), patch.object(E, "send", new=AsyncMock()), \
             patch.object(R, "spawn", new=lambda c: (spawned.append(c.cr_code.co_name), c.close())):
            await R.music_callback(self.cq("mu:fp:55:0"), bot=None)
            await R.music_callback(self.cq("mu:fa:55"), bot=None)
        self.assertEqual(spawned, ["enqueue", "enqueue_many"])

    async def test_search_pick_without_assistant_sends_file(self):
        sid = E.save_search("q", [{"id": "a", "title": "A", "duration": 60, "channel": "c",
                                   "url": "https://youtu.be/a"}], 55)
        spawned = []
        with patch.object(E, "ENABLED", False), patch.object(E, "send", new=AsyncMock()), \
             patch.object(R, "spawn", new=lambda c: (spawned.append(c.cr_code.co_name), c.close())):
            await R.music_callback(self.cq(f"mu:sp:{sid}:0"), bot=None)
        self.assertEqual(spawned, ["deliver_audio"])


class EnginePureTests(unittest.TestCase):
    def test_fav_page_paging_and_buttons(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(E, "FAVORITES", E.JsonStore(Path(tmp) / "f.json")):
            text, markup = E.fav_page(55, "U", 0)
            self.assertIsNone(markup)
            for i in range(10):
                E.fav_add(55, track(f"S{i}"))
            text, markup = E.fav_page(55, "U", 0)
            datas = [b.callback_data for row in markup.inline_keyboard for b in row]
            self.assertIn("mu:fp:55:0", datas)
            self.assertIn("mu:fl:55:1:0", datas)   # التالي
            self.assertIn("mu:fa:55", datas)       # تشغيل الكل
            self.assertTrue(all(len(d.encode()) <= 64 for d in datas))
            _, markup = E.fav_page(55, "U", 1, delete_mode=True)
            datas = [b.callback_data for row in markup.inline_keyboard for b in row]
            self.assertIn("mu:fd:55:8:1", datas)

    def test_search_page(self):
        results = [{"id": str(i), "title": f"T{i}", "duration": 61, "channel": "c", "url": "u"} for i in range(12)]
        sid = E.save_search("q", results, 1)
        text, markup = E.search_page(sid, 2)
        self.assertIn("صفحة 3 من 3", text)
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn(f"mu:sp:{sid}:10", datas)
        self.assertIn(f"mu:sn:{sid}:1", datas)
        self.assertIsNone(E.search_page("missing", 0)[1])

    def test_chat_state_position_pause_resume(self):
        st = E.ChatState(1)
        st.current = track("Pos")
        st.mark_started(30)
        st.started_at -= 5
        self.assertEqual(st.position(), 35)
        st.mark_paused()
        paused_at = st.position()
        st.paused_at -= 0  # ثابت أثناء الإيقاف
        self.assertEqual(st.position(), paused_at)
        st.paused_at = time.monotonic() - 10
        st.mark_resumed()
        self.assertLessEqual(abs(st.position() - (paused_at - 10)), 1)

    def test_panel_markup_buttons(self):
        st = E.ChatState(1)
        st.current = track("Panel")
        datas = [b.callback_data for row in E.panel_markup(st).inline_keyboard for b in row]
        for action in ("resume", "pause", "skip", "stop", "back", "replay", "fwd", "loop", "shuffle", "queue"):
            self.assertIn(f"mu:c:{action}", datas)
        self.assertIn(f"mu:fv:{st.current.uid}", datas)

    def test_soundcloud_query_is_cleaned(self):
        with patch.object(E, "YoutubeDL") as ydl:
            ydl.return_value.__enter__.return_value.extract_info.return_value = {"entries": []}
            E.soundcloud_download("Adele - Hello (Official Video) [4K]")
            query = ydl.return_value.__enter__.return_value.extract_info.call_args.args[0]
        self.assertEqual(query, "scsearch6:Adele - Hello")


class EngineAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = SimpleNamespace(pause=AsyncMock(), resume=AsyncMock(), play=AsyncMock(),
                                     leave_call=AsyncMock())
        self.patches = [
            patch.object(E, "CALLS", self.calls),
            patch.object(E, "send", new=AsyncMock()),
            patch.object(E, "edit", new=AsyncMock(return_value=True)),
            patch.object(E, "delete", new=AsyncMock()),
            patch.object(E, "prepare", new=AsyncMock(return_value="/tmp/x.m4a")),
        ]
        for p in self.patches:
            p.start()
        self.st = E.get_state(-5)

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        E.STATES.pop(-5, None)

    async def test_controls(self):
        self.assertTrue((await E.control(-5, "pause"))[1])  # ما فيه شي يشتغل
        self.st.current = track("A", duration=200)
        self.st.mark_started(0)
        await E.control(-5, "pause")
        self.calls.pause.assert_awaited_once_with(-5)
        self.assertTrue(self.st.paused)
        await E.control(-5, "resume")
        self.calls.resume.assert_awaited_once_with(-5)
        self.assertEqual([(await E.control(-5, "loop"))[0] for _ in range(3)],
                         ["🔁 التكرار: اغنية واحدة", "🔁 التكرار: الكل", "🔁 التكرار: بدون"])
        self.assertTrue((await E.control(-5, "shuffle"))[1])  # يحتاج أغنيتين
        text, _ = await E.control(-5, "fwd")
        self.assertIn("0:10", text)
        self.assertIn("-ss 10", self.calls.play.await_args.args[1]._ffmpeg_parameters)

    async def test_play_next_queue_and_loop(self):
        a, b = track("A"), track("B")
        self.st.current = a
        self.st.queue = [b]
        await E.play_next(-5, skip=True)
        self.assertIs(self.st.current, b)
        self.st.loop_mode = 1
        await E.play_next(-5)
        self.assertIs(self.st.current, b)       # تكرار أغنية
        self.st.loop_mode = 0
        await E.play_next(-5)
        self.assertIsNone(self.st.current)      # انتهت القائمة
        self.calls.leave_call.assert_awaited()

    async def test_call_drop_rejoins_then_gives_up(self):
        self.st.current = track("Drop", duration=300)
        self.st.mark_started(50)
        self.st.ignore_end_until = 0
        await E.handle_call_drop(-5)
        self.assertIsNotNone(self.st.current)
        self.assertIn("-ss 50", self.calls.play.await_args.args[1]._ffmpeg_parameters)
        for _ in range(2):
            self.st.ignore_end_until = 0
            await E.handle_call_drop(-5)
        self.assertIsNone(self.st.current)      # تكرر الطلوع => وقف وشرح السبب

    async def test_kick_stops(self):
        self.st.current = track("Kick")
        self.st.ignore_end_until = 0
        await E.handle_call_drop(-5, kicked=True)
        self.assertIsNone(self.st.current)


class StartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_assistant_env_never_breaks_zeena(self):
        env = {k: v for k, v in os.environ.items() if k not in ("API_ID", "API_HASH", "SESSION_STRING")}
        with patch.dict(os.environ, env, clear=True):
            ok = await E.start_music(SimpleNamespace())
        self.assertFalse(ok)
        self.assertFalse(E.ENABLED)
        self.assertIn("SESSION_STRING", E.DISABLED_REASON)

    async def test_bad_session_is_reported_not_raised(self):
        env = {"API_ID": "1", "API_HASH": "x", "SESSION_STRING": "bad"}
        with patch.dict(os.environ, env), patch.object(E, "Client", side_effect=ValueError("bad session")):
            ok = await E.start_music(SimpleNamespace())
        self.assertFalse(ok)
        self.assertIn("bad session", E.DISABLED_REASON)


if __name__ == "__main__":
    unittest.main()
