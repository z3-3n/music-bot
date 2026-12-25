"""R87: التشغيل لما يوتيوب حاظر السيرفر — سريع ومن غير تأخير.

1) روابط ساوندكلاود تنتهي أسرع من يوتيوب. كنا نحسب كل رابط صالح 3 ساعات ← الرابط المجهّز مسبقاً ينتهي قبل دوره ←
   المكالمة ترفضه ← مرتين = الرابط المباشر يتوقف 20 دقيقة ← كل الأغاني تتحمّل ملف (أبطأ بكثير).
   الحين: وقت الانتهاء من الرابط نفسه، والرابط القديم اللي ينرفض يتجدد مرة قبل ما نروح للملف.
2) بعد ما يخلص وقت الحظر الواضح: يوتيوب يتجرب بالخلفية، مو بأغنية العضو (كان يضيّع ~10 ثواني بأول أغنية).
3) «فحص التحميل»: بدون طلب كوكيز، أسباب الرفض، رابط ساوندكلاود بالمكالمة وكم باقي له.
"""
from __future__ import annotations

import asyncio
import base64
import functools
import http.server
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_round86_audio_and_memory import DIRECT, FFMPEG, FFPROBE, HEADERS, PAGE, Isolated, _Handler

from zina.music import doctor
from zina.music import engine as E

SC_PAGE = "https://soundcloud.com/fairuz/song"


def cf_policy(expires: int) -> str:
    policy = json.dumps({"Statement": [{"Resource": "https://cf-hls-media.sndcdn.com/*",
                                        "Condition": {"DateLessThan": {"AWS:EpochTime": expires}}}]})
    return base64.b64encode(policy.encode()).decode().replace("+", "-").replace("=", "_").replace("/", "~")


def sc_link(seconds_left: float) -> str:
    return ("https://cf-hls-media.sndcdn.com/playlist/abc.128.mp3/playlist.m3u8?Policy="
            f"{cf_policy(int(time.time() + seconds_left))}&Signature=x&Key-Pair-Id=K")


def yt_link(seconds_left: float) -> str:
    return f"https://rr1---sn-x.googlevideo.com/videoplayback?id=abc&expire={int(time.time() + seconds_left)}&ip=1"


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.p87 = [patch.object(E, "DIRECT_LOG", E.deque(maxlen=5)),
                    patch.dict(E._PROBE, {"at": float("-inf"), "running": False})]
        for p in self.p87:
            p.start()

    def tearDown(self):
        for p in reversed(self.p87):
            p.stop()
        super().tearDown()


# ═══════════════════════════ 1) وقت انتهاء الرابط ═══════════════════════════
class LinkExpiryTests(Base):
    def test_reads_expiry_from_each_kind_of_link(self):
        now = time.time()
        self.assertAlmostEqual(E.link_expiry(sc_link(300)), now + 300, delta=2)          # ساوندكلاود (CloudFront)
        self.assertAlmostEqual(E.link_expiry(yt_link(6 * 3600)), now + 6 * 3600, delta=2)  # يوتيوب
        self.assertEqual(E.link_expiry("https://cf-media.sndcdn.com/a.mp3?Expires=1700000000&Signature=s"), 1700000000)
        self.assertEqual(E.link_expiry("https://x.cloud/a.m3u8?expires=1700000001"), 1700000001)
        amz = "https://b.s3.amazonaws.com/a.mp3?X-Amz-Date=20261225T120000Z&X-Amz-Expires=600"
        self.assertEqual(E.link_expiry(amz), 1798200000 + 600)
        for bad in ("", "https://x.com/a.mp3", "https://x.com/a?Policy=!!!", "https://x.com/a?expire=soon",
                    "https://x.com/a?X-Amz-Date=bad&X-Amz-Expires=60"):
            self.assertIsNone(E.link_expiry(bad), bad)

    def test_fresh_uses_real_expiry(self):
        t = E.Track(title="x", url=SC_PAGE)
        t.stream_at = time.monotonic()
        t.stream_url = sc_link(60)                         # باقي دقيقة ← ما يكفي (كان يحسبه صالح 3 ساعات)
        self.assertFalse(E.stream_fresh(t))
        t.stream_url = sc_link(600)
        self.assertTrue(E.stream_fresh(t))
        t.stream_url = yt_link(5 * 3600)                    # يوتيوب: 5 ساعات باقية ← صالح حتى لو عمره 4 ساعات
        t.stream_at = time.monotonic() - 4 * 3600
        self.assertTrue(E.stream_fresh(t))
        t.stream_url = "https://x.com/a.mp3"                # بدون وقت بالرابط ← القاعدة القديمة (3 ساعات)
        self.assertFalse(E.stream_fresh(t))
        t.stream_at = time.monotonic()
        self.assertTrue(E.stream_fresh(t))
        t.stream_url = ""
        self.assertFalse(E.stream_fresh(t))


class DirectRefreshTests(Base, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = SimpleNamespace(play=AsyncMock(), time=AsyncMock(return_value=5))
        self.prepare = AsyncMock(return_value="/tmp/song.m4a")
        self.p2 = [patch.object(E, "CALLS", self.calls), patch.object(E, "prepare", new=self.prepare)]
        for p in self.p2:
            p.start()
        self.st = E.get_state(-871)

    async def asyncTearDown(self):
        await E.cancel_background()
        for p in reversed(self.p2):
            p.stop()
        E.STATES.pop(-871, None)

    def track(self, age: float, left: float = 600):
        t = E.Track(title="فيروز", url=SC_PAGE, source="SoundCloud")
        t.stream_url, t.stream_headers, t.stream_at = sc_link(left), dict(HEADERS), time.monotonic() - age
        return t

    @staticmethod
    def resolver(*links):
        """مثل resolve_stream الحقيقي: الرابط صالح ← ما يسوي شي؛ وإلا رابط جديد (بالترتيب)."""
        queue = list(links)
        calls = []

        async def resolve(track):
            if E.stream_fresh(track):
                return
            calls.append(1)
            track.stream_url, track.stream_at = queue.pop(0), time.monotonic()
        resolve.calls = calls
        return resolve

    def media_paths(self):
        return [c.args[1]._media_path for c in self.calls.play.await_args_list]

    async def test_old_rejected_link_is_refreshed_once_and_plays_direct(self):
        t = self.track(age=200)
        old = t.stream_url
        fresh = sc_link(900).replace("abc", "new")
        self.calls.play.side_effect = [RuntimeError("NoAudioSourceFound: 403"), None]
        resolve = self.resolver(fresh)
        with patch.object(E, "resolve_stream", new=resolve):
            await E.stream(self.st, t)
        self.assertEqual(self.media_paths(), [old, fresh])
        self.assertEqual(len(resolve.calls), 1)
        self.prepare.assert_not_awaited()                   # بدون تحميل ملف
        self.assertTrue(t.direct_live)
        self.assertEqual(E.DIRECT_STATE["fails"], 0)        # رابط منتهي مو «رفض» ← ما يوقف الرابط المباشر
        self.assertEqual(len(E.DIRECT_LOG), 0)

    async def test_fresh_link_rejected_goes_to_file_and_is_logged(self):
        t = self.track(age=2)
        self.calls.play.side_effect = [RuntimeError("NoAudioSourceFound: blocked"), None]
        resolve = self.resolver()
        with patch.object(E, "resolve_stream", new=resolve):
            await E.stream(self.st, t)
        self.assertEqual(resolve.calls, [])                 # رابط جديد انرفض ← ما نضيع وقت نجدده
        self.assertEqual(self.media_paths()[-1], "/tmp/song.m4a")
        self.assertEqual(E.DIRECT_STATE["fails"], 1)
        item = E.DIRECT_LOG[-1]
        self.assertEqual((item["source"], item["age"]), ("SoundCloud", 2))
        self.assertIn("NoAudioSourceFound", item["why"])

    async def test_refreshed_link_rejected_too_goes_to_file_once(self):
        t = self.track(age=200)
        self.calls.play.side_effect = [RuntimeError("no audio"), RuntimeError("no audio"), None]
        with patch.object(E, "resolve_stream", new=self.resolver(sc_link(900))):
            await E.stream(self.st, t)
        self.assertEqual(self.calls.play.await_count, 3)    # قديم ← جديد ← الملف
        self.assertEqual(self.media_paths()[-1], "/tmp/song.m4a")
        self.assertEqual(E.DIRECT_STATE["fails"], 1)
        self.assertTrue(t.direct_failed)

    async def test_refresh_failure_goes_to_file(self):
        t = self.track(age=200)
        self.calls.play.side_effect = [RuntimeError("no audio"), None]
        async def broken(track):
            if not E.stream_fresh(track):
                raise RuntimeError("network")
        with patch.object(E, "resolve_stream", new=broken):
            await E.stream(self.st, t)
        self.assertEqual(self.media_paths()[-1], "/tmp/song.m4a")
        self.assertEqual(E.DIRECT_STATE["fails"], 1)

    async def test_call_problem_is_not_retried(self):
        t = self.track(age=200)
        self.calls.play.side_effect = E.NoActiveGroupCall() if hasattr(E, "NoActiveGroupCall") else RuntimeError
        with patch.object(E, "_refresh_link", new=AsyncMock(return_value=True)) as refresh, \
                self.assertRaises(Exception):
            await E.stream(self.st, t)
        refresh.assert_not_awaited()

    async def test_prefetched_link_that_is_about_to_expire_is_resolved_again(self):
        t = self.track(age=100, left=30)                    # جهزناه للأغنية الجاية وقرب ينتهي
        fresh = sc_link(900)

        async def run_music(func, *args):
            return {"url": fresh, "webpage_url": SC_PAGE, "title": "فيروز", "_source": "SoundCloud"}
        with patch.object(E, "run_music", new=run_music):
            await E.stream(self.st, t)
        self.assertEqual(self.media_paths(), [fresh])


# ═══════════════════════════ 2) يوتيوب بالخلفية بعد الحظر ═══════════════════════════
class BackgroundProbeTests(Base):
    def expired_block(self):
        E.mark_hard_block("Sign in to confirm you're not a bot")
        E.YT_STATE["blocked_until"] = time.monotonic() - 1              # الـ6 ساعات خلصت
        E.SOURCES["yt_block_until"] = time.time() - 1

    def test_song_goes_to_soundcloud_while_youtube_is_checked_in_background(self):
        self.expired_block()
        self.assertFalse(E.youtube_blocked())
        self.assertTrue(E.block_unverified())
        sc = {"url": sc_link(600), "_source": "SoundCloud", "webpage_url": SC_PAGE}
        with patch.object(E, "_extract_once", side_effect=AssertionError("no youtube in the member's song")), \
                patch.object(E, "soundcloud_stream_info", return_value=sc), \
                patch.object(E, "maybe_probe_youtube") as probe:
            self.assertIs(E.ytdl_stream_info("ytsearch1:فيروز"), sc)
        probe.assert_called_once()

    def test_probe_runs_once_per_window_and_only_after_the_block(self):
        started = []

        def fake_probe(v6_only=False):                      # مثل الحقيقي: يسجّل إنه خلص
            started.append(v6_only)
            E._PROBE["running"] = False
        with patch.object(E, "_probe_youtube", side_effect=fake_probe):
            self.assertFalse(E.maybe_probe_youtube())                    # ما فيه حظر
            E.mark_hard_block("HTTP Error 429")
            # R88: الحظر شغال ← الطريقة العادية ما تنفحص، بس العنوان الثاني للسيرفر (IPv6/IPv4) مرة بالساعة
            self.assertTrue(E.maybe_probe_youtube())
            self.wait_probe_done()
            self.assertEqual(started, [True])
            self.assertFalse(E.maybe_probe_youtube())                    # نفس الساعة ← لا
            self.expired_block()
            self.assertTrue(E.maybe_probe_youtube())
            self.wait_probe_done()          # ننتظر إنه «خلص» مو بس «بدأ» — على سيرفرات GitHub البطيئة يفرق
            self.assertEqual(started, [True, False])
            self.assertFalse(E.maybe_probe_youtube())                    # ربع ساعة بين كل فحص
            E._PROBE["at"] = time.monotonic() - E.YT_PROBE_EVERY - 1
            self.assertTrue(E.maybe_probe_youtube())
            self.wait_probe_done()
        self.assertEqual(started, [True, False, False])

    def wait_probe_done(self):
        deadline = time.monotonic() + 10
        while E._PROBE["running"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(E._PROBE["running"], "الفحص بالخلفية ما خلص خلال 10 ث")

    def test_probe_success_returns_to_youtube(self):
        self.expired_block()
        with patch.object(E, "_extract_once", return_value={"url": yt_link(3600)}):
            E._probe_youtube()
        self.assertFalse(E.block_unverified())
        self.assertFalse(E.youtube_avoid())
        self.assertFalse(E._PROBE["running"])

    def test_probe_still_blocked_waits_six_more_hours(self):
        self.expired_block()
        with patch.object(E, "_extract_once", side_effect=RuntimeError("Sign in to confirm you're not a bot")):
            E._probe_youtube()
        self.assertTrue(E.youtube_blocked())
        self.assertGreater(E.hard_block_left(), 6 * 3600 - 60)

    def test_probe_network_error_keeps_soundcloud(self):
        self.expired_block()
        with patch.object(E, "_extract_once", side_effect=RuntimeError("timed out")):
            E._probe_youtube()
        self.assertTrue(E.youtube_avoid())
        self.assertFalse(E.youtube_blocked())
        self.assertFalse(E._PROBE["running"])

    def test_search_uses_soundcloud_until_youtube_is_back(self):
        self.expired_block()
        with patch.object(E, "youtube_api_search", new=AsyncMock(return_value=None)), \
                patch.object(E, "ytdl_search", side_effect=AssertionError("no youtube search")), \
                patch.object(E, "soundcloud_search", return_value=[{"title": "s", "url": SC_PAGE}]):
            self.assertEqual(asyncio.run(E.search_youtube("فيروز صباح"))[0]["url"], SC_PAGE)

    def test_no_block_means_youtube_first_as_before(self):
        self.assertFalse(E.youtube_avoid())
        seen = []
        with patch.object(E, "_extract_once", side_effect=lambda url, **kw: seen.append(url) or {"url": yt_link(9000)}), \
                patch.object(E, "fast_available", return_value=False):
            E.ytdl_stream_info("ytsearch1:فيروز")
        self.assertEqual(seen, ["ytsearch1:فيروز"])


# ═══════════════════════════ 3) «فحص التحميل» ═══════════════════════════
class DoctorTests(Base):
    def test_verdict_never_asks_for_cookies(self):
        text = doctor.verdict(False, True, ["Sign in to confirm you're not a bot"], True)
        self.assertNotIn("cookies", text)
        self.assertNotIn("كوكيز", text)
        self.assertIn("ساوندكلاود", text)
        self.assertIn("الكود ما يشيله", text)
        self.assertNotIn("كوكيز", doctor.verdict(False, False, ["Sign in to confirm"], True))

    def test_state_shows_direct_rejections_and_background_check(self):
        E._direct_failed("NoAudioSourceFound: 403", "SoundCloud", 240)
        E.mark_hard_block("HTTP Error 429")
        E.YT_STATE["blocked_until"] = time.monotonic() - 1
        E.SOURCES["yt_block_until"] = time.time() - 1
        text = "\n".join(doctor._state_lines())
        self.assertIn("آخر رفض للرابط المباشر", text)
        self.assertIn("NoAudioSourceFound: 403 (SoundCloud • عمر الرابط 240 ث)", text)
        self.assertIn("يتأكد من يوتيوب بالخلفية", text)

    def test_test_song_has_normal_length(self):
        items = [{"url": "a", "duration": 3600}, {"url": "b", "duration": 20}, {"url": "c", "duration": 215}]
        self.assertEqual(doctor._pick_song(items)["url"], "c")
        self.assertEqual(doctor._pick_song([{"url": "a", "duration": 3600}])["url"], "a")


# ═══════════════════════════ 5) أول تشغيل: الصوت المتأخر مو «ساكت» ═══════════════════════════
class LateAudioTests(Base, unittest.IsolatedAsyncioTestCase):
    """«play» يرجع قبل اتصال المكالمة؛ العداد صفر لين يتصل وffmpeg يبدأ. قبل: صفر بعد 8 ث ← نعيدها من الملف (ينقطع)."""

    async def asyncSetUp(self):
        self.readings = []
        self.calls = SimpleNamespace(play=AsyncMock(), time=AsyncMock(side_effect=self.read))
        self.prepare = AsyncMock(return_value="/tmp/song.m4a")
        self.p5 = [patch.object(E, "CALLS", self.calls), patch.object(E, "prepare", new=self.prepare),
                   patch.object(E, "AUDIO_CHECK_DELAY", 0.01), patch.object(E, "AUDIO_CHECK_STEP", 0.01),
                   patch.object(E, "AUDIO_CHECK_MAX", 0.06), patch.object(E, "notify", new=AsyncMock()),
                   patch.object(E, "play_next", new=AsyncMock())]
        for p in self.p5:
            p.start()
        self.st = E.get_state(-88)
        self.t = E.Track(title="x", url=PAGE)
        self.t.stream_url, self.t.stream_at, self.t.direct_live = DIRECT, time.monotonic(), True
        self.st.current = self.t

    async def asyncTearDown(self):
        for p in reversed(self.p5):
            p.stop()
        E.STATES.pop(-88, None)

    async def read(self, _chat):
        return self.readings.pop(0) if self.readings else 0

    async def test_audio_that_starts_late_is_kept(self):
        self.readings = [0, 0, 0, 2.5]                    # الاتصال اكتمل بعد ثلاث قراءات
        E.DIRECT_STATE["fails"] = 1
        await E._audio_watch(self.st, self.t)
        self.calls.play.assert_not_awaited()             # ما انقطع
        self.assertFalse(self.t.direct_failed)
        self.assertEqual(E.DIRECT_STATE["fails"], 0)
        self.assertEqual(self.calls.time.await_count, 4)

    async def test_really_silent_link_still_goes_to_the_file(self):
        await E._audio_watch(self.st, self.t)
        self.assertTrue(self.t.direct_failed)
        self.assertEqual(self.calls.play.await_args.args[1]._media_path, "/tmp/song.m4a")
        self.assertIn("ما طلع صوت خلال", E.DIRECT_LOG[-1]["why"])
        self.assertGreaterEqual(self.calls.time.await_count, 5)   # 0.01 ثم كل 0.01 لين 0.06

    async def test_skip_while_waiting_stops_the_check(self):
        async def read_then_skip(_chat):
            self.st.current = E.Track(title="next", url=PAGE)
            return 0
        self.calls.time.side_effect = read_then_skip
        await E._audio_watch(self.st, self.t)
        self.assertEqual(self.calls.time.await_count, 1)
        self.calls.play.assert_not_awaited()

    def test_real_timings(self):
        self.assertEqual((E.AUDIO_CHECK_DELAY, E.AUDIO_CHECK_STEP, E.AUDIO_CHECK_MAX), (0.01, 0.01, 0.06))  # patched
        self.p5[2].stop(); self.p5[3].stop(); self.p5[4].stop()
        try:
            self.assertEqual((E.AUDIO_CHECK_DELAY, E.AUDIO_CHECK_STEP, E.AUDIO_CHECK_MAX), (8.0, 2.0, 25.0))
        finally:
            self.p5[2].start(); self.p5[3].start(); self.p5[4].start()


# ═══════════════════════════ 6) بعد آخر أغنية: يبقى بالمكالمة دقيقة ═══════════════════════════
class CallGraceTests(Base, unittest.IsolatedAsyncioTestCase):
    """الأغنية الجاية خلال الدقيقة ← بدون دخول جديد (أبطأ خطوة + اللي يأخر أول صوت). ما انطلب شي ← يطلع مثل قبل."""

    async def asyncSetUp(self):
        self.calls = SimpleNamespace(play=AsyncMock(), leave_call=AsyncMock())
        self.p6 = [patch.object(E, "CALLS", self.calls), patch.object(E, "CALL_GRACE", 0.05)]
        for p in self.p6:
            p.start()
        self.st = E.get_state(-89)

    async def asyncTearDown(self):
        E.cancel_call_grace(-89)
        for p in reversed(self.p6):
            p.stop()
        E.STATES.pop(-89, None)

    async def test_stays_then_leaves_when_nothing_is_requested(self):
        await E.leave_soon(-89)
        self.assertIsNone(self.calls.play.await_args.args[1])           # الصوت وقف
        self.calls.leave_call.assert_not_awaited()                     # بس باقي بالمكالمة
        await asyncio.sleep(0.15)
        self.calls.leave_call.assert_awaited_once()

    async def test_new_song_within_the_grace_keeps_the_call(self):
        await E.leave_soon(-89)
        self.st.current = E.Track(title="الجاية", url=PAGE)               # انطلبت أغنية
        await asyncio.sleep(0.15)
        self.calls.leave_call.assert_not_awaited()

    async def test_request_cancels_the_pending_leave(self):
        await E.leave_soon(-89)
        task = E._CALL_GRACE_TASKS[-89]
        with patch.object(E, "ensure_assistant", new=AsyncMock(side_effect=E.MusicError("x"))), \
                patch.object(E, "make_ready", new=AsyncMock()), patch.object(E, "notify", new=AsyncMock()), \
                patch.object(E, "schedule_auto_leave"):
            await E.enqueue(-89, E.Track(title="الجاية", url=PAGE), None)
        await asyncio.sleep(0)
        self.assertTrue(task.cancelled())
        self.assertNotIn(-89, E._CALL_GRACE_TASKS)

    async def test_stop_leaves_now(self):
        await E.leave_soon(-89)
        await E.reset_state(self.st, "⏹ تم الإيقاف.")                     # «ايقاف»: يطلع على طول مثل قبل
        self.calls.leave_call.assert_awaited_once()
        self.assertNotIn(-89, E._CALL_GRACE_TASKS)
        await asyncio.sleep(0.15)
        self.calls.leave_call.assert_awaited_once()                    # ما يطلع مرتين

    async def test_cannot_stop_audio_leaves_now(self):
        self.calls.play.side_effect = RuntimeError("not in call")
        await E.leave_soon(-89)
        self.calls.leave_call.assert_awaited_once()
        self.assertNotIn(-89, E._CALL_GRACE_TASKS)


# ═══════════════════════════ 4) صيغة ساوندكلاود: ملف واحد قبل مقاطع HLS ═══════════════════════════
def sc_fmt(fid, proto, ext, abr, quality, preference=None):
    """بنفس شكل صيغ مستخرج ساوندكلاود بـyt-dlp (format_id = protocol_preset، quality/preference نفس القيم)."""
    return {"format_id": fid, "url": f"https://cf-media.sndcdn.com/{fid}?Policy=x", "ext": ext, "acodec": "x",
            "vcodec": "none", "abr": abr, "protocol": proto, "quality": quality, "preference": preference}


TYPICAL = [sc_fmt("hls_aac_160k", "m3u8_native", "m4a", 160, 0), sc_fmt("hls_opus_64", "m3u8_native", "opus", 64, -1),
           sc_fmt("http_mp3_128", "http", "mp3", 128, -1), sc_fmt("hls_mp3_128", "m3u8_native", "mp3", 128, -1)]


class SoundCloudFormatTests(unittest.TestCase):
    """مختار الصيغ الحقيقي حق yt-dlp (مو mock)."""

    def pick(self, formats, fmt=None):
        info = {"id": "1", "title": "t", "extractor": "soundcloud", "extractor_key": "Soundcloud",
                "webpage_url": SC_PAGE, "formats": [dict(f) for f in formats]}
        with E.YoutubeDL({"format": fmt or E.SC_FORMAT, "quiet": True, "no_warnings": True, "simulate": True}) as ydl:
            return ydl.process_ie_result(info, download=False)["format_id"]

    def test_single_file_before_hls_segments(self):
        old = "bestaudio[format_id!*=preview]/best[format_id!*=preview]"
        self.assertEqual(self.pick(TYPICAL, old), "hls_aac_160k")        # قبل: مقاطع HLS
        self.assertEqual(self.pick(TYPICAL), "http_mp3_128")              # الحين: ملف واحد

    def test_never_the_original_upload(self):
        self.assertEqual(self.pick(TYPICAL + [sc_fmt("download", "http", "wav", None, 10)]), "http_mp3_128")

    def test_hls_only_tracks_keep_the_old_choice(self):
        self.assertEqual(self.pick([f for f in TYPICAL if f["protocol"] != "http"]), "hls_aac_160k")

    def test_previews_still_excluded(self):
        formats = [sc_fmt("http_mp3_128_preview", "http", "mp3", 128, -1, -10), sc_fmt("hls_aac_160k", "m3u8_native", "m4a", 160, 0)]
        self.assertEqual(self.pick(formats), "hls_aac_160k")
        with self.assertRaises(Exception):                                 # مقطع 30 ثانية بس ← نرفض (الأغنية الجاية)
            self.pick(formats[:1])

    def test_doctor_shows_the_chosen_format(self):
        self.assertEqual(E.format_note({"format_id": "http_mp3_128", "ext": "mp3", "abr": 128, "protocol": "http"}),
                         "http_mp3_128 mp3 128k ملف واحد")
        self.assertIn("مقاطع HLS", E.format_note({"format_id": "hls_aac_160k", "protocol": "m3u8_native"}))
        self.assertEqual(E.format_note({}), "")
        with patch.object(E, "_download_once", return_value=({"format_id": "http_mp3_128", "ext": "mp3", "abr": 128,
                                                              "protocol": "http"}, __file__)), \
                patch.object(doctor, "_remove_probe_files"):
            ok, detail = doctor._try_download(SC_PAGE, E.SC_FORMAT)
        self.assertTrue(ok)
        self.assertIn("• http_mp3_128 mp3 128k ملف واحد", detail)


@unittest.skipUnless(FFPROBE and FFMPEG, "ffmpeg/ffprobe غير موجود")
class DoctorRealProbeTests(unittest.TestCase):
    """ffprobe حقيقي: رابط ساوندكلاود فيه صوت + كم باقي له؛ والمرفوض يطلع واضح."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:a", "aac",
                        os.path.join(cls.dir.name, "song.m4a")], check=True, timeout=60)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Handler, directory=cls.dir.name))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.env = patch.dict(os.environ, {"PATH": os.path.dirname(FFPROBE) + os.pathsep + os.environ.get("PATH", "")})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.dir.cleanup()

    def test_soundcloud_link_line(self):
        good = {"url": f"{self.base}/song.m4a?Policy={cf_policy(int(time.time()) + 610)}", "http_headers": HEADERS}
        line = doctor._ffprobe_line(good, "رابط ساوندكلاود بالمكالمة")
        self.assertTrue(line.startswith("✅ رابط ساوندكلاود بالمكالمة: فيه صوت"), line)
        self.assertIn("الرابط صالح 10 دقيقة", line)
        bad = doctor._ffprobe_line({"url": f"{self.base}/blocked/x.m3u8", "http_headers": HEADERS},
                                   "رابط ساوندكلاود بالمكالمة")
        self.assertTrue(bad.startswith("❌ رابط ساوندكلاود بالمكالمة: ما فيه صوت"), bad)


if __name__ == "__main__":
    unittest.main()
