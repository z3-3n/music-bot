import asyncio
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
        self.assertEqual(self.replies, ["🎵 جاري التشغيل ..."])     # R83: بدون خطوة بحث لحالها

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
                # الرد يوضح للقروب مين تخطى
                self.assertIn("بواسطة", self.replies[-1])
                self.assertIn("tg://user?id=55", self.replies[-1])
                self.assertIn("Ctl", self.replies[-1])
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

    async def test_skip_button_announces_who_skipped_to_the_group(self):
        st = E.get_state(GROUP.id)
        st.current = track("Skipped Song", requester_id=777)
        try:
            with patch.object(R, "power", new=AsyncMock(return_value=300)), \
                 patch.object(E, "control", new=AsyncMock(return_value=("⏭ تم التخطي.", False))), \
                 patch.object(E, "send", new=AsyncMock()) as send:
                await R.music_callback(self.cq("mu:c:skip", user_id=55), bot=None)
            R.answer.assert_awaited()
            self.assertEqual(R.answer.await_args.args[1], "⏭ تم التخطي")
            send.assert_awaited_once()
            self.assertEqual(send.await_args.args[0], GROUP.id)
            announcement = send.await_args.args[1]
            self.assertIn("Skipped Song", announcement)
            self.assertIn("tg://user?id=55", announcement)
            self.assertIn("بواسطة", announcement)
        finally:
            E.STATES.pop(GROUP.id, None)

    async def test_seek_buttons_announce_who_moved_the_song(self):
        st = E.get_state(GROUP.id)
        st.current = track("Seek Song", requester_id=777)
        try:
            for action, verb, toast in (("fwd", "تم تقديم 10 ثواني", "⏩ تم التقديم"),
                                        ("back", "تم تأخير 10 ثواني", "⏪ تم التأخير")):
                with patch.object(R, "power", new=AsyncMock(return_value=300)), \
                     patch.object(E, "control", new=AsyncMock(return_value=("⏩ الموضع الحالي: 0:20", False))), \
                     patch.object(E, "send", new=AsyncMock()) as send:
                    await R.music_callback(self.cq(f"mu:c:{action}", user_id=55), bot=None)
                self.assertEqual(R.answer.await_args.args[1], toast)
                send.assert_awaited_once()
                announcement = send.await_args.args[1]
                self.assertIn(verb, announcement)
                self.assertIn("Seek Song", announcement)
                self.assertIn("tg://user?id=55", announcement)
            # فشل التقديم (قربنا من النهاية): تنبيه للضاغط بس، بدون إعلان
            with patch.object(R, "power", new=AsyncMock(return_value=300)), \
                 patch.object(E, "control", new=AsyncMock(return_value=("⏩ قربنا من النهاية", True))), \
                 patch.object(E, "send", new=AsyncMock()) as send:
                await R.music_callback(self.cq("mu:c:fwd", user_id=55), bot=None)
            send.assert_not_awaited()
        finally:
            E.STATES.pop(GROUP.id, None)

    async def test_failed_skip_does_not_announce(self):
        st = E.get_state(GROUP.id)
        st.current = track("Mine", requester_id=777)
        try:
            with patch.object(R, "power", new=AsyncMock(return_value=100)), \
                 patch.object(E, "control", new=AsyncMock()) as control, \
                 patch.object(E, "send", new=AsyncMock()) as send:
                await R.music_callback(self.cq("mu:c:skip", user_id=55), bot=None)
            control.assert_not_awaited()
            send.assert_not_awaited()
            self.assertIn("🚫", R.answer.await_args.args[1])
        finally:
            E.STATES.pop(GROUP.id, None)

    async def test_favorite_button_saves_per_user(self):
        t = track("FavSong")
        _status, fav = E.fav_create_list(55, "خليجي")
        with patch.object(E, "send", new=AsyncMock()), patch.object(R, "spawn", new=lambda c: c.close()):
            await R.music_callback(self.cq(f"mu:fs:55:{t.uid}:{fav['id']}"), bot=None)
            await R.music_callback(self.cq(f"mu:fs:55:{t.uid}:{fav['id']}"), bot=None)
        self.assertEqual([i["title"] for i in E.fav_list(55)], ["FavSong"])
        self.assertIn("موجودة", E.edit.await_args.args[2])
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
            await R.music_callback(self.cq(f"mu:sp:{sid}:0"), bot=None)   # R45: يسأل صوت ولا فيديو
            self.assertEqual(spawned, [])
            with patch.object(E, "delete", new=AsyncMock()):
                await R.music_callback(self.cq(f"mu:sa:{sid}:0:55"), bot=None)
        self.assertEqual(spawned, ["deliver_audio"])

    async def test_search_pick_with_assistant_still_sends_file_not_call(self):
        """بند 2: زر نتيجة «بحث» يرسل الملف للقروب حتى لو المساعد شغال، وما يشغله بالمكالمة."""
        sid = E.save_search("q", [{"id": "a", "title": "A", "duration": 60, "channel": "c",
                                   "url": "https://youtu.be/a"}], 55)
        spawned = []
        with patch.object(E, "ENABLED", True), patch.object(E, "send", new=AsyncMock()), \
             patch.object(R, "spawn", new=lambda c: (spawned.append(c.cr_code.co_name), c.close())):
            await R.music_callback(self.cq(f"mu:sp:{sid}:0"), bot=None)   # R45: يسأل صوت ولا فيديو
            self.assertEqual(spawned, [])
            with patch.object(E, "delete", new=AsyncMock()):
                await R.music_callback(self.cq(f"mu:sa:{sid}:0:55"), bot=None)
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
            self.assertIn("mu:fq:55:1:0", datas)     # تشغيل أغنية (قائمة 1)
            self.assertIn("mu:fo:55:1:1:0", datas)   # التالي
            self.assertIn("mu:fz:55:1", datas)       # تشغيل الكل
            self.assertTrue(all(len(d.encode()) <= 64 for d in datas))
            _, markup = E.fav_page(55, "U", 1, delete_mode=True)
            datas = [b.callback_data for row in markup.inline_keyboard for b in row]
            self.assertIn("mu:fx:55:1:8:1", datas)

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
        for action in ("resume", "pause", "prev", "skip", "stop", "back", "replay", "fwd", "loop", "shuffle", "queue"):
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
            # R83: الرابط المباشر يتجرب أول؛ هنا نختبر طريق الملف ← بدون إنترنت
            patch.object(E, "resolve_stream", new=AsyncMock(side_effect=RuntimeError("offline"))),
        ]
        for p in self.patches:
            p.start()
        self.st = E.get_state(-5)

    async def asyncTearDown(self):
        await E.cancel_background()          # R83: تجهيز الجاية بالخلفية يوقف قبل ما نشيل الـpatch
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
        with patch.object(E, "CALL_GRACE", 0.05):
            await E.play_next(-5)
            self.assertIsNone(self.st.current)      # انتهت القائمة
            # R87: يوقف الصوت ويبقى بالمكالمة شوي (الأغنية الجاية بدون دخول جديد)، وبعدها يطلع مثل قبل
            self.assertIsNone(self.calls.play.await_args.args[1])
            self.calls.leave_call.assert_not_awaited()
            await asyncio.sleep(0.15)
        self.calls.leave_call.assert_awaited()

    async def test_previous_plays_last_song_now_and_keeps_queue_like_a_phone(self):
        a, b, c, d = track("A"), track("B"), track("C"), track("D")
        self.st.current, self.st.queue = a, [b, c, d]
        await E.play_next(-5)                      # A خلصت طبيعي
        self.assertIs(self.st.current, b)
        self.assertEqual(self.st.history, [a])
        text, alert = await E.control(-5, "prev")
        self.assertFalse(alert)
        self.assertIn("A", text)
        self.assertIs(self.st.current, a)          # السابقة تشتغل الحين
        self.assertEqual(self.st.queue, [b, c, d])  # الحالية أول القائمة والباقي بمكانه
        self.assertIs(E.prepare.await_args.args[0], a)   # فعلاً انبثّت A بالمكالمة
        self.calls.play.assert_awaited()
        await E.play_next(-5)                      # بعد السابقة ترجع B ثم C
        self.assertIs(self.st.current, b)
        self.assertEqual(self.st.queue, [c, d])

    async def test_previous_twice_goes_further_back_and_after_skip(self):
        a, b, c = track("A"), track("B"), track("C")
        self.st.current, self.st.queue = a, [b, c]
        await E.control(-5, "skip")
        await E.control(-5, "skip")
        self.assertIs(self.st.current, c)
        self.assertEqual(self.st.history, [a, b])
        await E.control(-5, "prev")
        await E.control(-5, "prev")
        self.assertIs(self.st.current, a)
        self.assertEqual(self.st.queue, [b, c])
        self.assertTrue((await E.control(-5, "prev"))[1])   # ما فيه أقدم

    async def test_previous_without_history(self):
        self.st.current = track("Only")
        text, alert = await E.control(-5, "prev")
        self.assertTrue(alert)
        self.assertIn("ما فيه أغنية سابقة", text)

    async def test_previous_with_loop_all_does_not_duplicate(self):
        a, b = track("A"), track("B")
        self.st.current, self.st.queue, self.st.loop_mode = a, [b], 2
        await E.play_next(-5)
        self.assertEqual((self.st.current, self.st.queue), (b, [a]))
        await E.control(-5, "prev")
        self.assertEqual((self.st.current, self.st.queue), (a, [b]))

    async def test_previous_failure_returns_to_current_song(self):
        a, b, c = track("A"), track("B"), track("C")
        self.st.current, self.st.queue = a, [b, c]
        await E.play_next(-5)

        async def flaky(t):
            if t is a:
                raise E.MusicError("انحذف")
            return "/tmp/x.m4a"
        with patch.object(E, "prepare", new=AsyncMock(side_effect=flaky)):
            text, alert = await E.control(-5, "prev")
        self.assertTrue(alert)
        self.assertIs(self.st.current, b)
        self.assertEqual(self.st.queue, [c])

    async def test_history_keeps_files_then_cleans_oldest(self):
        tracks = []
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(E.HISTORY_LIMIT + 3):
                path = Path(tmp) / f"{i}.m4a"
                path.write_bytes(b"x")
                t = track(f"T{i}")
                t.path = str(path)
                tracks.append(t)
            self.st.current, self.st.queue = tracks[0], tracks[1:]
            for _ in range(E.HISTORY_LIMIT + 1):
                await E.play_next(-5)
            self.assertEqual(len(self.st.history), E.HISTORY_LIMIT)
            self.assertFalse(Path(tmp, "0.m4a").exists())        # أقدم وحدة انحذفت
            for t in self.st.history:
                self.assertTrue(Path(t.path).exists())           # السابقات جاهزة للتشغيل فوراً
            await E.control(-5, "stop")
            self.assertEqual(self.st.history, [])
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_previous_text_command(self):
        self.assertEqual(R.CONTROL_WORDS["السابق"], "prev")
        self.assertIn("السابق", KNOWN_COMMANDS)
        self.assertIn("السابق", R.MUSIC_BARE_COMMANDS)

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


class YouTubeApiSearchTests(unittest.IsolatedAsyncioTestCase):
    """بحث يوتيوب الرسمي: أسرع، وإذا خلصت الحصة يرجع لـ yt-dlp تلقائياً."""

    def setUp(self):
        from zina.music import engine as E

        self.E = E
        E._SEARCH_CACHE.clear()
        E._YT_API["cool_until"] = 0.0
        self.requests = []

    def fake_client(self, handler):
        import httpx

        def record(request):
            self.requests.append(request)
            return handler(request)
        client = httpx.AsyncClient(transport=httpx.MockTransport(record))
        return patch.object(self.E, "_http", lambda: client)

    @staticmethod
    def good(request):
        import httpx

        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"items": [
                {"id": {"videoId": "AAA"}, "snippet": {"title": "فيروز &amp; نسم علينا الهوى",
                                                      "channelTitle": "Fairuz", "liveBroadcastContent": "none"}},
                {"id": {"videoId": "LIVE"}, "snippet": {"title": "بث", "channelTitle": "x",
                                                       "liveBroadcastContent": "live"}},
                {"id": {"videoId": "BBB"}, "snippet": {"title": "ثانية", "channelTitle": "y",
                                                      "liveBroadcastContent": "none"}},
            ]})
        return httpx.Response(200, json={"items": [
            {"id": "AAA", "contentDetails": {"duration": "PT4M5S"}},
            {"id": "BBB", "contentDetails": {"duration": "PT1H2M"}},
        ]})

    async def test_api_used_first_with_durations_and_no_live(self):
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": "yt-key"}), self.fake_client(self.good), \
             patch.object(self.E, "ytdl_search", side_effect=AssertionError("ما لازم يوصل لـ yt-dlp")):
            results = await self.E.search_youtube("فيروز", 5)
        self.assertEqual([r["id"] for r in results], ["AAA", "BBB"])
        self.assertEqual(results[0]["title"], "فيروز & نسم علينا الهوى")
        self.assertEqual((results[0]["duration"], results[1]["duration"]), (245, 3720))
        self.assertEqual(results[0]["url"], "https://www.youtube.com/watch?v=AAA")
        self.assertEqual(self.requests[0].headers["x-goog-api-key"], "yt-key")
        self.assertNotIn("yt-key", str(self.requests[0].url))   # المفتاح ما يطلع بالرابط

    async def test_repeated_search_comes_from_cache(self):
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": "yt-key"}), self.fake_client(self.good):
            await self.E.search_youtube("فيروز", 5)
            await self.E.search_youtube("  فيروز ", 5)
        self.assertEqual(len(self.requests), 2)  # بحث + مدد مرة وحدة بس

    async def test_quota_exceeded_falls_back_to_ytdlp_and_stops_trying(self):
        import httpx

        quota = lambda request: httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})  # noqa: E731
        fallback = [{"id": "ZZZ", "title": "t", "duration": 1, "channel": "c", "url": "u"}]
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": "yt-key"}), self.fake_client(quota), \
             patch.object(self.E, "ytdl_search", return_value=fallback) as ytdl:
            self.assertEqual(await self.E.search_youtube("a", 1), fallback)
            self.assertEqual(await self.E.search_youtube("b", 1), fallback)
        self.assertEqual(len(self.requests), 1)       # بعد ما خلصت الحصة ما يضيع وقت عليها
        self.assertEqual(ytdl.call_count, 2)
        self.assertGreater(self.E._YT_API["cool_until"] - self.E.time.monotonic(), 50)

    async def test_without_key_uses_ytdlp_like_before(self):
        fallback = [{"id": "Q", "title": "t", "duration": 1, "channel": "c", "url": "u"}]
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": ""}), \
             patch.object(self.E, "ytdl_search", return_value=fallback) as ytdl:
            self.assertEqual(await self.E.search_youtube("x", 3), fallback)
        ytdl.assert_called_once_with("x", 3)

    async def test_network_error_falls_back(self):
        import httpx

        def boom(request):
            raise httpx.ConnectError("down")
        with patch.dict(os.environ, {"YOUTUBE_API_KEY": "k"}), self.fake_client(boom), \
             patch.object(self.E, "ytdl_search", return_value=[]) as ytdl, \
             patch.object(self.E, "soundcloud_search", return_value=[]):    # R74: بعد yt-dlp يجرب ساوندكلاود
            self.assertEqual(await self.E.search_youtube("x", 3), [])
        ytdl.assert_called_once()

    def test_iso_duration(self):
        self.assertEqual(self.E._iso_duration("PT3M"), 180)
        self.assertEqual(self.E._iso_duration("P1DT1S"), 86401)
        self.assertEqual(self.E._iso_duration(""), 0)
