"""R71 (المرحلة 5): ألعاب نايا — «اكتشف الأغنية 🎵» (بداية الأغنية بس) + «اكتشف الشخصية المشهورة 🎭»."""
import asyncio
import itertools
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import zina.db as zina_db
from zina.social import initiative, service, settings
from zina.social import db as sdb
from zina.social import events
from zina.social.events import core, guess, song
from zina.social.events import router as ev_router

CHAT = -100888
ADMIN, A, B = 1, 11, 12
SONG = {"name": "الأماكن", "artist": "محمد عبده", "aliases": ["الاماكن"], "artist_aliases": ["محمد عبده", "فنان العرب"],
        "query": "محمد عبده الأماكن"}


def user(uid):
    return SimpleNamespace(id=uid, is_bot=False, first_name={ADMIN: "مشرف", A: "علي", B: "سارة"}[uid],
                           last_name=None, username=None)


def msg(text, uid, message_id=None):
    return SimpleNamespace(text=text, from_user=user(uid), message_id=message_id or uid * 10, entities=None,
                           reply_to_message=None, chat=SimpleNamespace(id=CHAT, type="supergroup"))


class FakeBot:
    def __init__(self):
        self.ids = itertools.count(100)
        self.sent, self.voices, self.edits, self.deleted = [], [], [], []

    async def send_message(self, chat_id, text, reply_markup=None, reply_parameters=None, **_):
        message_id = next(self.ids)
        self.sent.append(SimpleNamespace(id=message_id, text=text, reply_to=getattr(reply_parameters, "message_id", None)))
        return SimpleNamespace(message_id=message_id)

    async def send_voice(self, chat_id, voice, caption=None, duration=None, **_):
        message_id = next(self.ids)
        self.voices.append(SimpleNamespace(id=message_id, data=voice.data, caption=caption, duration=duration))
        return SimpleNamespace(message_id=message_id)

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **_):
        self.edits.append(text)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)

    def texts(self):
        return [m.text for m in self.sent]


class Clock:
    def __init__(self):
        self.waiting = asyncio.Queue()

    async def __call__(self, seconds):
        future = asyncio.get_running_loop().create_future()
        await self.waiting.put((seconds, future))
        await future

    async def step(self):
        seconds, future = await asyncio.wait_for(self.waiting.get(), 2)
        future.set_result(None)
        for _ in range(5):
            await asyncio.sleep(0)
        return seconds


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bot = FakeBot()
        self.clock = Clock()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"), "SOCIAL_HUMAN_DELAY": "0",
                                    "SOCIAL_INITIATIVES": ""}),
            patch.object(service, "BOT", self.bot),
            patch.object(service, "READY", False),
            patch.object(core, "sleep", self.clock),
            patch.object(core, "comment"),
            patch.object(song, "clips_dir", lambda: Path(self.tmp) / "clips"),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        core.cancel_all()
        core.ACTIVE.clear()
        song._USED.clear()
        song._BUSY.clear()
        await settings.set_enabled(CHAT, True, ADMIN)

    async def asyncTearDown(self):
        core.cancel_all()
        await asyncio.gather(*list(core._BACKGROUND), *list(initiative._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()

    async def points(self):
        return await sdb.all_rows("SELECT user_id, points, reason FROM social_event_points WHERE chat_id=?", (CHAT,))


class SongDataTests(unittest.TestCase):
    def test_song_list_is_valid(self):
        items = song.songs()
        self.assertGreaterEqual(len(items), 40)
        self.assertEqual(len({s["name"] for s in items}), len(items))
        for item in items:
            self.assertTrue(item["artist"] and item["aliases"] and item["artist_aliases"] and item["query"], item)

    def test_matching(self):
        self.assertTrue(song.matches("الاماكن", SONG))
        self.assertTrue(song.matches("أظنها الأماكن!", SONG))
        self.assertFalse(song.matches("محمد عبده", SONG))
        self.assertTrue(song.artist_only("محمد عبده", SONG))
        self.assertTrue(song.artist_only("هذا فنان العرب", SONG))
        self.assertFalse(song.artist_only("الاماكن محمد عبده", SONG))           # الاسم صح ← فوز مو تلميح
        self.assertFalse(song.matches("وين الاماكن اللي كنا نروحها زمان يا جماعة الخير", SONG))   # طويلة

    def test_first_word_hint(self):
        self.assertEqual(song.first_word_hint({"name": "قارئة الفنجان"}), "أول كلمة «قارئة» + 1 كلمة (7 حرف)")
        self.assertIn("7 حروف", song.first_word_hint(SONG))
        self.assertIn("«ا»", song.first_word_hint(SONG))


class SongFlowTests(Base):
    async def test_clip_hints_and_reveal(self):
        with patch.object(song, "fetch_clip", AsyncMock(return_value=b"OggS-clip")):
            ev = await events.start(song.KIND, CHAT, ADMIN)
        self.assertEqual(ev.kind, "song")
        self.assertEqual(self.bot.voices[0].data, b"OggS-clip")             # البداية بس: بصمة 20 ثانية
        self.assertEqual(self.bot.voices[0].duration, song.CLIP_SECONDS)
        self.assertIn("اكتشف الأغنية", self.bot.voices[0].caption)
        self.assertTrue(self.bot.deleted)                                    # «لحظة أجهّز…» تنحذف
        song_name, artist = ev.data["song"]["name"], ev.data["song"]["artist"]
        await self.clock.step()
        self.assertIn(artist, self.bot.texts()[-1])
        await self.clock.step()
        self.assertIn("التلميح 2/2", self.bot.texts()[-1])
        await self.clock.step()
        await asyncio.wait_for(asyncio.gather(ev.task, return_exceptions=True), 2)
        self.assertIn(song_name, self.bot.texts()[-1])
        self.assertIn("محد عرفها", self.bot.texts()[-1])
        self.assertIsNone(core.running(CHAT))

    async def test_win_points_and_artist_hint_once(self):
        with patch.object(song, "fetch_clip", AsyncMock(return_value=b"x")):
            ev = await song.start(CHAT, ADMIN, song=SONG)
        await song.artist_hint(ev, msg("محمد عبده", A))
        await song.artist_hint(ev, msg("محمد عبده", B))
        self.assertEqual(sum("المغني صح" in t for t in self.bot.texts()), 1)
        self.assertTrue(await song.answer(ev, msg("الاماكن", B)))
        self.assertIn("سارة", self.bot.texts()[-1])
        self.assertIn("+3", self.bot.texts()[-1])
        self.assertEqual(await self.points(), [(B, 3, "song")])
        self.assertFalse(await song.answer(ev, msg("الاماكن", A)))           # بس الأول

    async def test_points_drop_after_hints(self):
        with patch.object(song, "fetch_clip", AsyncMock(return_value=b"x")):
            ev = await song.start(CHAT, ADMIN, song=SONG)
        await self.clock.step()
        self.assertTrue(await song.answer(ev, msg("الاماكن", A)))
        self.assertIn("+2", self.bot.texts()[-1])

    async def test_no_clip_tells_them_and_no_event(self):
        fetch = AsyncMock(return_value=None)
        with patch.object(song, "fetch_clip", fetch):
            self.assertIsNone(await song.start(CHAT, ADMIN))
        self.assertEqual(fetch.await_count, song.TRIES)
        self.assertEqual(len({c.args[0]["name"] for c in fetch.await_args_list}), song.TRIES)   # أغاني مختلفة
        self.assertIn("ما قدرت أجيب مقطع", self.bot.edits[-1])
        self.assertIsNone(core.running(CHAT))
        self.assertFalse(self.bot.voices)

    async def test_fetch_clip_cuts_caches_and_removes_full_song(self):
        full = os.path.join(self.tmp, "full.m4a")
        Path(full).write_bytes(b"song")
        download = patch("zina.music.engine.ytdl_download", return_value=({}, full))
        with download as dl, patch.object(song, "cut", AsyncMock(return_value=b"OggS")) as cut, \
                patch.object(song, "find_music_start", AsyncMock(return_value=0)):
            self.assertEqual(await song.fetch_clip(SONG), b"OggS")
            self.assertEqual(await song.fetch_clip(SONG), b"OggS")         # من الكاش
        self.assertEqual(dl.call_count, 1)
        dl.assert_called_with(SONG["query"], SONG["query"], audio_format=song.CLIP_FORMAT)   # يوتيوب ← ساوندكلاود
        self.assertEqual(cut.await_args.args, (full, 0))
        self.assertFalse(os.path.exists(full))

    async def test_fetch_clip_failure_is_none(self):
        with patch("zina.music.engine.ytdl_download", side_effect=RuntimeError("blocked")):
            self.assertIsNone(await song.fetch_clip(SONG))


class CommandTests(Base):
    def test_command_names(self):
        for text in ("اكتشف الاغنية", "اكتشف الأغنية", "اكتشف الاغنيه"):
            self.assertNotIn("خمن الاغنية", ev_router.START_COMMANDS)          # R72: لزينا
            self.assertEqual(ev_router.START_COMMANDS[ev_router.clean(text)], song.KIND, text)
        for text in ("اكتشف الشخصية المشهورة", "اكتشف الشخصيه المشهوره", "اكتشف الشخصية", "خمن المشهور"):
            self.assertEqual(ev_router.START_COMMANDS[ev_router.clean(text)], guess.KIND, text)
        self.assertIn("اكتشف الأغنية", ev_router.MENU_TEXT)
        buttons = [b.callback_data for row in ev_router.menu_markup().inline_keyboard for b in row]
        self.assertIn("nev:go:song", buttons)

    async def test_song_start_runs_in_background_and_admin_only(self):
        async def can_start(_bot, _chat, uid):
            return uid == ADMIN

        gate, entered = asyncio.Event(), asyncio.Event()

        async def slow_start(chat_id, started_by=0):
            entered.set()
            await gate.wait()

        with patch.object(core, "can_start", new=can_start), patch.object(song, "start", slow_start):
            self.assertEqual(await ev_router._start(None, CHAT, A, song.KIND), ev_router.DENIED)
            self.assertEqual(await asyncio.wait_for(ev_router._start(None, CHAT, ADMIN, song.KIND), 1), "")
            # R87: ننتظر المهمة بالخلفية تدخل البديل قبل ما ينفك الـpatch — قبل كانت تبدأ بعده فتشغّل التحميل
            # الحقيقي من يوتيوب (بـGitHub يرد «not a bot» ← يتسجل حظر ويخرّب اختبارات الموسيقى اللي بعده)
            await asyncio.wait_for(entered.wait(), 2)
            gate.set()
            await asyncio.sleep(0)

    async def test_song_answer_filter(self):
        with patch.object(song, "fetch_clip", AsyncMock(return_value=b"x")):
            await song.start(CHAT, ADMIN, song=SONG)
        flt = ev_router.SongAnswer()
        self.assertEqual(await flt(msg("الاماكن", A)), {"song_result": "win"})
        self.assertEqual(await flt(msg("محمد عبده", A)), {"song_result": "artist"})
        self.assertFalse(await flt(msg("ما ادري", A)))

    async def test_guess_card_has_new_name(self):
        ev = await guess.start(CHAT, ADMIN, person={"name": "س", "aliases": ["س"], "hints": ["1", "2", "3", "4"]})
        self.assertIn("اكتشف الشخصية المشهورة", self.bot.texts()[0])
        core.cancel(ev.chat_id)


if __name__ == "__main__":
    unittest.main()
