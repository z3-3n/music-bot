"""R88: يوتيوب من عنوان السيرفر الثاني لما الأول محظور («Sign in to confirm you're not a bot»).

- انحظرنا ← نفس الطلب عبر IPv6 بالقوة (source_address="::")، ولو حتى هو محظور عبر IPv4 بالقوة ("0.0.0.0").
  واحد اشتغل ← كل طلبات يوتيوب منه وينحفظ. انحظر بعدين ← نطفيه. ساوندكلاود ما يتغير.
- «فحص التحميل» يجربهم بنفسه ويقول إذا السيرفر ما عنده IPv6 (ويش يطلب من الاستضافة).
"""
from __future__ import annotations

import functools
import http.server
import json
import socket
import threading
import time
import unittest
from unittest.mock import patch

from test_round87_soundcloud_speed import Base, SC_PAGE

from zina.music import doctor
from zina.music import engine as E

YT = "https://www.youtube.com/watch?v=abc"
BLOCK = "ERROR: [youtube] abc: Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies"
NO_V6 = "Unable to download webpage: <urlopen error [Errno 101] Network is unreachable>"


class V6Base(Base):
    def setUp(self):
        super().setUp()
        self.p88 = [patch.dict(E.YT_NET, {"via": "", "v6_at": float("-inf"), "v6_result": ""}),
                    patch.dict(E.SOURCES, {"yt_via": "", "yt_via_at": 0.0})]
        for p in self.p88:
            p.start()

    def tearDown(self):
        for p in reversed(self.p88):
            p.stop()
        super().tearDown()


class FakeYDL:
    """يسجّل خيارات yt-dlp ويرد حسب source_address (None = الطريقة العادية)."""
    seen: list = []
    normal = BLOCK      # None = ينجح
    v6 = None
    v4 = BLOCK

    def __init__(self, opts):
        self.opts = opts
        FakeYDL.seen.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        err = {"::": FakeYDL.v6, "0.0.0.0": FakeYDL.v4}.get(self.opts.get("source_address"), FakeYDL.normal)
        if err:
            raise Exception(err)
        return {"id": "abc", "title": "t", "duration": 19, "url": "https://rr1---sn-x.googlevideo.com/v?expire=1"}


class NetworkOptionTests(V6Base):
    def test_off_by_default(self):
        self.assertEqual(E._yt_net(YT), {})

    def test_on_applies_to_youtube_only(self):
        E.YT_NET["via"] = "IPv6"
        self.assertEqual(E._yt_net(YT), {"source_address": "::"})
        self.assertEqual(E._yt_net("ytsearch1:فيروز"), {"source_address": "::"})
        self.assertEqual(E._yt_net(SC_PAGE), {})                        # ساوندكلاود ممكن ما عنده IPv6
        E.YT_NET["via"] = "IPv4"
        self.assertEqual(E._yt_net(YT), {"source_address": "0.0.0.0"})
        self.assertEqual(E._yt_net(SC_PAGE), {})

    def test_requests_carry_the_option(self):
        E.YT_NET["via"] = "IPv6"
        FakeYDL.seen, FakeYDL.normal, FakeYDL.v6, FakeYDL.v4 = [], BLOCK, None, BLOCK
        with patch.object(E, "YoutubeDL", FakeYDL):
            E._extract_once(YT)
        self.assertEqual(FakeYDL.seen[-1]["source_address"], "::")


class TryIPv6Tests(V6Base):
    def setUp(self):
        super().setUp()
        FakeYDL.seen, FakeYDL.normal, FakeYDL.v6, FakeYDL.v4 = [], BLOCK, None, BLOCK

    def test_ipv6_works_turns_it_on_and_clears_the_block(self):
        E.mark_hard_block(BLOCK)
        with patch.object(E, "YoutubeDL", FakeYDL):
            ok, why = E.try_ipv6()
        self.assertTrue(ok, why)
        self.assertTrue(E.ipv6_on())
        self.assertFalse(E.youtube_avoid())                             # الأغاني ترجع ليوتيوب
        self.assertEqual(self.saved()["yt_via"], "IPv6")                       # ينحفظ (بعد الريستارت)

    def test_no_ipv6_on_the_server(self):
        FakeYDL.v6 = NO_V6
        with patch.object(E, "YoutubeDL", FakeYDL):
            ok, why = E.try_ipv6()
        self.assertFalse(ok)
        self.assertEqual(why, "IPv6: السيرفر ما عنده IPv6 شغال")
        self.assertEqual([o.get("source_address") for o in FakeYDL.seen], ["::"])   # العادي أصلاً IPv4 ← ما نعيده
        self.assertFalse(E.ipv6_on())

    def test_blocked_address_was_ipv6_so_ipv4_is_forced(self):
        # yt-dlp يمشي على IPv6 أول لو موجود ← ممكن هو المحظور، وIPv4 السيرفر سليم
        FakeYDL.v6, FakeYDL.v4 = BLOCK, None
        with patch.object(E, "YoutubeDL", FakeYDL):
            ok, why = E.try_ipv6()
        self.assertTrue(ok, why)
        self.assertEqual(E.YT_NET["via"], "IPv4")
        self.assertEqual(E._yt_net(YT), {"source_address": "0.0.0.0"})
        self.assertEqual(self.saved()["yt_via"], "IPv4")

    def test_both_blocked(self):
        FakeYDL.v6 = BLOCK
        with patch.object(E, "YoutubeDL", FakeYDL):
            self.assertEqual(E.try_ipv6(), (False, "IPv6: يوتيوب حاظر IPv6 بعد • IPv4: يوتيوب حاظر IPv4 بعد"))
        self.assertFalse(E.ipv6_on())

    def test_block_while_on_ipv6_turns_it_off(self):
        E.set_ipv6(True)
        E.mark_hard_block(BLOCK)
        self.assertFalse(E.ipv6_on())
        self.assertEqual(self.saved()["yt_via"], "")
        self.assertFalse(E._v6_due())                                   # ما نعيد التجربة على طول (ساعة)


class ProbeTests(V6Base):
    def setUp(self):
        super().setUp()
        FakeYDL.seen, FakeYDL.normal, FakeYDL.v6, FakeYDL.v4 = [], BLOCK, None, BLOCK

    def run_probe(self):
        self.assertTrue(E.maybe_probe_youtube())
        deadline = time.monotonic() + 10
        while E._PROBE["running"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(E._PROBE["running"])

    def test_during_the_block_ipv6_is_tried_right_away_not_after_6_hours(self):
        E.mark_hard_block(BLOCK)
        self.assertTrue(E.youtube_blocked())
        with patch.object(E, "YoutubeDL", FakeYDL):
            self.run_probe()
        self.assertEqual([o.get("source_address") for o in FakeYDL.seen], ["::"])   # IPv4 ما يتعب (محظور أكيد)
        self.assertTrue(E.ipv6_on())
        self.assertFalse(E.youtube_avoid())

    def test_failed_ipv6_is_retried_at_most_hourly(self):
        FakeYDL.v6 = NO_V6                                              # ما فيه IPv6 ← طلب واحد بكل تجربة
        E.mark_hard_block(BLOCK)
        with patch.object(E, "YoutubeDL", FakeYDL):
            self.run_probe()
            self.assertFalse(E.maybe_probe_youtube())                   # نفس الساعة ← لا
            E.YT_NET["v6_at"] = time.monotonic() - E.YT_V6_EVERY - 1
            self.run_probe()
        self.assertEqual(len(FakeYDL.seen), 2)
        self.assertTrue(E.youtube_avoid())                              # لسا ساوندكلاود

    def test_after_the_block_ipv4_first_then_ipv6(self):
        E.mark_hard_block(BLOCK)
        E.YT_STATE["blocked_until"] = time.monotonic() - 1               # الـ6 ساعات خلصت
        with patch.object(E, "YoutubeDL", FakeYDL):
            self.run_probe()
        self.assertEqual([o.get("source_address") for o in FakeYDL.seen], [None, "::"])
        self.assertEqual(E.YT_NET["via"], "IPv6")
        self.assertFalse(E.youtube_avoid())

    def test_everything_blocked_marks_a_new_block(self):
        FakeYDL.v6 = BLOCK
        E.mark_hard_block(BLOCK)
        E.YT_STATE["blocked_until"] = time.monotonic() - 1
        with patch.object(E, "YoutubeDL", FakeYDL):
            self.run_probe()
        self.assertEqual([o.get("source_address") for o in FakeYDL.seen], [None, "::", "0.0.0.0"])
        self.assertTrue(E.youtube_blocked())
        self.assertFalse(E.ipv6_on())

    def test_after_the_block_ipv4_back_means_no_ipv6(self):
        FakeYDL.normal = None
        E.mark_hard_block(BLOCK)
        E.YT_STATE["blocked_until"] = time.monotonic() - 1
        with patch.object(E, "YoutubeDL", FakeYDL):
            self.run_probe()
        self.assertEqual(len(FakeYDL.seen), 1)
        self.assertFalse(E.ipv6_on())
        self.assertFalse(E.youtube_avoid())


class PersistenceTests(V6Base):
    def write(self, **data):
        self.file.write_text(json.dumps({"songs": {}, **data}), encoding="utf-8")
        E.load_sources()

    def test_restart_keeps_it(self):
        self.write(yt_via="IPv4", yt_via_at=time.time() - 3600)
        self.assertEqual(E.YT_NET["via"], "IPv4")
        self.assertEqual(E._yt_net(YT), {"source_address": "0.0.0.0"})

    def test_old_one_must_prove_itself_again(self):
        self.write(yt_via="IPv6", yt_via_at=time.time() - E.YT_V6_KEEP - 60)
        self.assertFalse(E.ipv6_on())

    def test_garbage_is_ignored(self):
        self.write(yt_via="1.2.3.4", yt_via_at=time.time())
        self.assertFalse(E.ipv6_on())
        self.assertEqual(E._yt_net(YT), {})

    def test_success_renews_it(self):
        E.set_ipv6("IPv6")
        E.SOURCES["yt_via_at"] = time.time() - 5 * 86400
        E._youtube_ok(None)
        self.assertGreater(E.SOURCES["yt_via_at"], time.time() - 60)


class DoctorTests(V6Base):
    def run_doctor(self, v6_detail, v4_detail=(False, "Sign in to confirm you're not a bot")):
        self.tried = []

        def fake_try(url, fmt, clients=None, **net):
            self.tried.append(net.get("source_address"))
            if net.get("source_address") == "::":
                return v6_detail
            if net.get("source_address") == "0.0.0.0":
                return v4_detail
            return False, "Sign in to confirm you're not a bot"
        with patch.object(doctor, "_try_download", side_effect=fake_try), \
                patch.object(doctor, "_probe_direct", return_value="✅ رابط التشغيل: فيه صوت"), \
                patch.object(E, "ytdl_search", return_value=[{"id": "x"}]), \
                patch.object(E, "soundcloud_search", return_value=[]):
            return "\n".join(doctor.diagnose_sync())

    def test_doctor_turns_ipv6_on_when_it_works(self):
        text = self.run_doctor((True, "8 KB بـ1.2 ثانية"))
        self.assertIn("✅ تحميل يوتيوب عبر IPv6", text)
        self.assertIn("شغّلت IPv6 ليوتيوب", text)
        self.assertIn("🟢 الخلاصة", text)
        self.assertEqual(E.YT_NET["via"], "IPv6")
        self.assertNotIn("0.0.0.0", self.tried)
        self.assertIn("🌐 طلبات يوتيوب تمشي عبر IPv6", "\n".join(doctor._state_lines()))

    def test_doctor_forces_ipv4_when_ipv6_is_the_blocked_one(self):
        text = self.run_doctor((False, BLOCK), (True, "8 KB بـ0.9 ثانية"))
        self.assertIn("❌ تحميل يوتيوب عبر IPv6: يوتيوب حاظر IPv6 بعد", text)
        self.assertIn("✅ تحميل يوتيوب عبر IPv4", text)
        self.assertIn("🟢 الخلاصة", text)
        self.assertEqual(E.YT_NET["via"], "IPv4")

    def test_doctor_says_what_to_do_without_ipv6(self):
        text = self.run_doctor((False, NO_V6))
        self.assertIn("❌ تحميل يوتيوب عبر IPv6: السيرفر ما عنده IPv6 شغال", text)
        self.assertNotIn("0.0.0.0", self.tried)
        self.assertIn("اطلب من الاستضافة تفعّل IPv6", text)
        self.assertNotIn("كوكيز", text.split("الخلاصة")[-1])
        self.assertFalse(E.ipv6_on())
        self.assertIn("🌐 آخر تجربة للعنوان البديل ليوتيوب: IPv6: السيرفر ما عنده IPv6 شغال",
                      "\n".join(doctor._state_lines()))

    def test_doctor_both_blocked(self):
        text = self.run_doctor((False, BLOCK))
        self.assertIn("❌ تحميل يوتيوب عبر IPv4: يوتيوب حاظر IPv4 بعد", text)
        self.assertIn("عنواني السيرفر", text.split("الخلاصة")[-1])
        self.assertNotIn("كوكيز", text.split("الخلاصة")[-1])


class RealNetworkTests(unittest.TestCase):
    """yt-dlp الحقيقي (بدون mock): source_address="::" فعلاً يطلع من IPv6، وأخطاء «ما فيه IPv6» تنفهم صح."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(f"peer={self.client_address[0]}".encode())

    def fetch(self, url, **opts):
        with E.YoutubeDL({"quiet": True, "no_warnings": True, **opts}) as ydl:
            return ydl.urlopen(url).read().decode()

    def test_source_address_really_uses_ipv6(self):
        class Server6(http.server.ThreadingHTTPServer):
            address_family = socket.AF_INET6
        try:
            server = Server6(("::1", 0), self.Handler)
        except OSError:
            self.skipTest("ما فيه ::1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.assertEqual(self.fetch(f"http://[::1]:{server.server_address[1]}/", source_address="::"), "peer=::1")
        finally:
            server.shutdown()
            server.server_close()

    def test_ipv4_only_target_is_understood(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(self.Handler))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(Exception) as caught:
                self.fetch(f"http://127.0.0.1:{server.server_address[1]}/", source_address="::")
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(E.v6_reason(caught.exception), "السيرفر ما عنده IPv6 شغال")

    def test_reasons(self):
        self.assertEqual(E.v6_reason(Exception(NO_V6)), "السيرفر ما عنده IPv6 شغال")
        self.assertEqual(E.v6_reason(Exception("[Errno 99] Cannot assign requested address")), "السيرفر ما عنده IPv6 شغال")
        self.assertEqual(E.v6_reason(Exception(BLOCK)), "يوتيوب حاظر IPv6 بعد")


if __name__ == "__main__":
    unittest.main()
