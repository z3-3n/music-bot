"""R79: الأسماء كاملة (حتى الرموز) + مقطع «اكتشف الأغنية» من بداية الموسيقى وأسرع
+ بطاقة «أكمل المثل» بدون شرح + اختصارات «اكمل» و«كمل»."""
import array
import asyncio
import itertools
import math
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.dispatcher.event.bases import SkipHandler

import zina.db as zina_db
from zina.social import names, service, settings
from zina.social.events import core, song, textquiz
from zina.social.events import router as ev_router

CHAT = -100879
ADMIN, A = 1, 11
PROVERB = {"prompt": "الجار قبل", "reveal": "الدار", "answers": ["الدار"]}


async def forever(_seconds):
    await asyncio.Event().wait()


def person(uid=A, first="", last=None):
    full = " ".join(p for p in (first, last) if p)
    return SimpleNamespace(id=uid, is_bot=False, first_name=first, last_name=last, full_name=full, username=None)


def msg(text, uid=A, first="علي"):
    return SimpleNamespace(text=text, from_user=person(uid, first), message_id=uid * 10, entities=None,
                           reply_to_message=None, chat=SimpleNamespace(id=CHAT, type="supergroup"),
                           reply=AsyncMock(), bot=None)


class FakeBot:
    def __init__(self):
        self.ids = itertools.count(100)
        self.sent = []

    async def send_message(self, chat_id, text, reply_markup=None, reply_parameters=None, **_):
        self.sent.append(text)
        return SimpleNamespace(message_id=next(self.ids))

    async def edit_message_text(self, *a, **k):
        return None


class NameTests(unittest.TestCase):
    def test_full_name_keeps_symbols_and_foreign_scripts(self):
        with patch.object(names, "known", return_value=""):
            for raw in ("ސމ︎", "★彡 ꧁ ꧂", "ʚسارةɞ 🌸", "𝓐𝓵𝓲", "<b>x</b> & co"):
                self.assertEqual(names.full(person(first=raw)), raw)
                self.assertEqual(core.name_of(person(first=raw)), raw)
            self.assertEqual(names.full(person(first="محمد", last="ꪜ")), "محمد ꪜ")
            self.assertEqual(names.full(person(first="علي\n\tالحربي")), "علي الحربي")
            long = names.full(person(first="ا" * 100))
            self.assertEqual(len(long), 65)
            self.assertTrue(long.endswith("…"))
            self.assertEqual(core.name_of(person(first="")), "عضو")
            self.assertEqual(core.name_of(None), "عضو")

    def test_plain_name_still_for_naya(self):
        self.assertEqual(names.plain_name("ސމ︎"), "")             # نايا تكلم بحروف عادية (ما تغيّر)


class DetectTests(unittest.TestCase):
    def test_skips_quiet_intro(self):
        levels = [120.0] * 32 + [5000.0] * 80                     # 8 ثواني عصافير/ريح بعدين الموسيقى
        start = song.detect_music_start(levels)
        self.assertTrue(7.0 <= start <= 8.0, start)

    def test_no_intro_and_unclear(self):
        self.assertEqual(song.detect_music_start([4000.0] * 100), 0.0)
        self.assertEqual(song.detect_music_start([100.0] * 100), 0.0)      # كلها هادية
        self.assertEqual(song.detect_music_start([200.0] * 240 + [6000.0] * 40), 0.0)   # 60 ثانية؟ ← من البداية
        self.assertEqual(song.detect_music_start([]), 0.0)

    def test_window_levels_from_pcm(self):
        rate, quiet, loud = song.SCAN_RATE, 2, 2
        samples = array.array("h", [0] * (rate * quiet)
                              + [int(8000 * math.sin(i / 5)) for i in range(rate * loud)])
        levels = song.window_levels(samples.tobytes())
        self.assertEqual(len(levels), int((quiet + loud) / song.WINDOW))
        self.assertEqual(levels[0], 0)
        self.assertGreater(levels[-1], 4000)
        self.assertAlmostEqual(song.detect_music_start(levels + [levels[-1]] * 8), 1.7, places=1)


class ClipTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.p = patch.object(song, "clips_dir", lambda: Path(self.tmp) / "clips")
        self.p.start()

    async def asyncTearDown(self):
        self.p.stop()

    def full_song(self):
        path = os.path.join(self.tmp, "full.m4a")
        Path(path).write_bytes(b"song")
        return path

    async def test_auto_start_light_format(self):
        item = {"name": "س", "artist": "ف", "query": "q1"}
        full = self.full_song()
        with patch("zina.music.engine.ytdl_download", return_value=({}, full)) as dl, \
                patch.object(song, "find_music_start", AsyncMock(return_value=9.5)) as find, \
                patch.object(song, "cut", AsyncMock(return_value=b"OggS")) as cut:
            self.assertEqual(await song.fetch_clip(item), b"OggS")
        self.assertEqual(dl.call_args.kwargs, {"audio_format": song.CLIP_FORMAT})
        find.assert_awaited_once_with(full)
        self.assertEqual(cut.await_args.args, (full, 9.5))
        self.assertTrue(song.is_cached(item))
        self.assertFalse(os.path.exists(full))

    async def test_manual_start_and_failed_detection(self):
        manual = {"name": "س", "artist": "ف", "query": "q2", "start": 30}
        with patch("zina.music.engine.ytdl_download", return_value=({}, self.full_song())), \
                patch.object(song, "find_music_start", AsyncMock()) as find, \
                patch.object(song, "cut", AsyncMock(return_value=b"OggS")) as cut:
            await song.fetch_clip(manual)
        find.assert_not_awaited()
        self.assertEqual(cut.await_args.args[1], 30)
        auto = {"name": "ص", "artist": "ف", "query": "q3"}
        with patch("zina.music.engine.ytdl_download", return_value=({}, self.full_song())), \
                patch.object(song, "find_music_start", AsyncMock(side_effect=OSError("no ffmpeg"))), \
                patch.object(song, "cut", AsyncMock(return_value=b"OggS")) as cut:
            self.assertEqual(await song.fetch_clip(auto), b"OggS")
        self.assertEqual(cut.await_args.args[1], 0)

    async def test_pick_prefers_ready_clips(self):
        ready = song.songs()[3]
        song._cache_path(ready).parent.mkdir(parents=True, exist_ok=True)
        song._cache_path(ready).write_bytes(b"OggS")
        song._USED.pop(CHAT, None)
        self.assertEqual(song.pick(CHAT)["name"], ready["name"])

    async def test_warmup_fetches_missing_only(self):
        first, second = song.songs()[:2]
        song._cache_path(first).parent.mkdir(parents=True, exist_ok=True)
        song._cache_path(first).write_bytes(b"OggS")
        fetched = []

        async def fetch(item, background=False):
            fetched.append(item["name"])
            self.assertTrue(background)                        # R82: التجهيز بالخلفية بخيطه الخاص
            return b"OggS"

        with patch.object(song, "songs", return_value=[first, second]), patch.object(song, "fetch_clip", fetch), \
                patch("shutil.which", return_value="/usr/bin/ffmpeg"), patch.object(song, "WARM_GAP", 0):
            await song._warm(0)
        self.assertEqual(fetched, [second["name"]])

    async def test_warmup_can_be_disabled(self):
        song._WARM["task"] = None
        with patch.dict(os.environ, {"SOCIAL_SONG_WARMUP": "0"}):
            song.schedule_warmup(0)
        self.assertIsNone(song._WARM["task"])


class CardAndShortcutTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bot = FakeBot()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"), "SOCIAL_HUMAN_DELAY": "0"}),
            patch.object(service, "BOT", self.bot),
            patch.object(service, "READY", False),
            patch.object(core, "sleep", forever),
            patch.object(core, "comment"),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        core.cancel_all()
        core.ACTIVE.clear()
        await settings.set_enabled(CHAT, True, ADMIN)

    async def asyncTearDown(self):
        core.cancel_all()
        await asyncio.gather(*list(core._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()

    async def test_proverb_card_exact(self):
        await textquiz.proverb.start(CHAT, ADMIN, item=PROVERB)
        self.assertEqual(self.bot.sent[0], "📜 <b>أكمل المثل</b>\n\n<b>الجار قبل</b>")
        core.cancel(CHAT)
        await textquiz.quote.start(CHAT, ADMIN, item={"prompt": "x", "reveal": "y", "answers": ["y"]})
        self.assertIn("اكتبوا اسم اللي قالها", self.bot.sent[-1])          # الباقي ما تغيّر

    async def test_winner_full_name_escaped(self):
        ev = await textquiz.proverb.start(CHAT, ADMIN, item=PROVERB)
        await textquiz.proverb.answer(ev, msg("الدار", A, first="ސމ︎ <3"))
        self.assertIn("<b>ސމ︎ &lt;3</b>", self.bot.sent[-1])

    async def test_shortcut_filter(self):
        flt = ev_router.Shortcut()
        for text in ("اكمل", "أكمل", "كمل", " كمل ", "كمل؟"):
            self.assertTrue(await flt(msg(text)), text)
        for text in ("/كمل", ".كمل", "كمل الكلام", "اكمل يا نايا", "تكمل"):
            self.assertFalse(await flt(msg(text)), text)
        self.assertEqual(ev_router.SHORTCUTS["اكمل"], textquiz.proverb.KIND)
        self.assertEqual(ev_router.SHORTCUTS["كمل"], textquiz.lyric.KIND)
        from zina.music import commands as music

        self.assertEqual(music.CONTROL_WORDS[music.parse_command("/كمل")[0]], "resume")   # الموسيقى ما تأثرت
        self.assertNotIn("كمل", music.BARE_WORDS)

    async def test_shortcut_starts_for_admin_only(self):
        async def can_start(_bot, _chat, uid):
            return uid == ADMIN

        with patch.object(core, "can_start", can_start):
            member = msg("كمل", A)
            with self.assertRaises(SkipHandler):                       # عضو عادي ← سكوت ويكمل لزينا/نايا
                await ev_router.shortcut_command(member)
            member.reply.assert_not_awaited()
            self.assertIsNone(core.running(CHAT))

            await ev_router.shortcut_command(msg("كمل", ADMIN))
            self.assertEqual(core.running(CHAT).kind, textquiz.lyric.KIND)
            self.assertIn("أكمل الأغنية", self.bot.sent[-1])
            with self.assertRaises(SkipHandler):                       # فيه فعالية ← سكوت
                await ev_router.shortcut_command(msg("اكمل", ADMIN))
            core.cancel(CHAT)

            await ev_router.shortcut_command(msg("اكمل", ADMIN))
            self.assertEqual(core.running(CHAT).kind, textquiz.proverb.KIND)
            self.assertTrue(self.bot.sent[-1].startswith("📜 <b>أكمل المثل</b>\n\n<b>"))
        self.assertIn("«اكمل»", ev_router.MENU_TEXT)


if __name__ == "__main__":
    unittest.main()
