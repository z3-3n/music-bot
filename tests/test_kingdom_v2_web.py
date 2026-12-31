"""ZEENA KINGDOM v2 — واجهة الويب: التحقق من initData بكل طلب، حدود الطلبات، الملفات المسموحة فقط، CSP،
أوامر البوت، وضغطات حقيقية على الواجهة (index.html + village.js + app.js) داخل jsdom ضد سيرفر اختبار."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

from aiohttp import web as aioweb
from aiohttp.test_utils import TestClient, TestServer

from zina.gamehub import auth
from zina.gamehub.play import links
from zina.kingdom import battle as BT
from zina.kingdom import config as C
from zina.kingdom import router as kingdom_router, web as kingdom_web
from zina.kingdom.service import Service
from zina.kingdom.store import Store

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "zina" / "kingdom" / "static"
DRIVER = Path(__file__).resolve().parent / "kingdom_ui_driver.js"
TOKEN = "123456:TEST"
A = {"id": 801, "first_name": "علي"}
B = {"id": 802, "first_name": "سارة"}


def init_data(user, token=TOKEN, age=0):
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps(user, ensure_ascii=False)}
    fields["hash"] = auth.sign(fields, token)
    return urlencode(fields)


def jsdom_dir() -> str | None:
    for base in filter(None, (os.environ.get("ZK_JSDOM_DIR"), "/tmp/jsd/node_modules", str(ROOT / "node_modules"))):
        if (Path(base) / "jsdom" / "package.json").exists():
            return base
    return None


class Clock:
    def __init__(self, now=None):
        self.now = now or time.time()

    def __call__(self):
        return self.now


class WebCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.svc = Service(Store(Path(self.tmp.name) / "kingdom_v2.sqlite3"), legacy_dir=Path(self.tmp.name))
        self.svc.clock = self.clock
        self.enterContext(patch.object(kingdom_web, "KINGDOM", self.svc))
        self.enterContext(patch.object(kingdom_web, "LIMITS", kingdom_web._limits()))
        self.enterContext(patch("zina.config.BOT_TOKEN", TOKEN))
        app = aioweb.Application()
        kingdom_web.setup(app)

        async def advance(request):                      # (اختبارات الواجهة) تقديم ساعة السيرفر
            self.clock.now += float(request.query.get("s", "0"))
            return aioweb.json_response({"ok": True})
        app.router.add_post("/test/advance", advance)
        self.server = TestServer(app, host="127.0.0.1")
        self.client = TestClient(self.server)
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()                       # on_cleanup يسكّر الخدمة
        self.tmp.cleanup()

    async def call(self, action, body=None, user=A, raw=None, init=None):
        headers = {"X-Init-Data": init if init is not None else init_data(user), "Content-Type": "application/json"}
        resp = await self.client.post(f"/zk/api/{action}", data=raw if raw is not None else json.dumps(body or {}),
                                      headers=headers)
        return resp.status, await resp.json()


class ApiTests(WebCase):
    async def test_page_static_whitelist_and_headers(self):
        resp = await self.client.get("/zk/")
        self.assertEqual(resp.status, 200)
        csp = resp.headers["Content-Security-Policy"]
        self.assertIn("script-src 'self' https://telegram.org", csp)
        self.assertIn("connect-src 'self'", csp)
        html = await resp.text()
        for ref in re.findall(r'(?:src|href)="(s/[^"]+)"', html):
            self.assertEqual((await self.client.get("/zk/" + ref)).status, 200, ref)
        self.assertNotRegex(html, r"<script>(?!</script>)")             # ما فيه سكربت داخلي (CSP)
        for bad in ("../web.py", "%2e%2e/web.py", "%2e%2e%2fweb.py", "index.html", "x.js", "..%2f..%2fconfig.py"):
            self.assertIn((await self.client.get("/zk/s/" + bad)).status, (403, 404), bad)
        for bad in ("../../web.py", "nope.webp", "castle1.png"):
            self.assertIn((await self.client.get("/zk/s/img/" + bad)).status, (403, 404), bad)
        img = await self.client.get("/zk/s/img/castle1.webp")
        self.assertEqual((img.status, img.headers["Content-Type"]), (200, "image/webp"))
        # كل صورة تطلبها الواجهة أو الـCSS موجودة ومسموحة
        css = (STATIC / "app.css").read_text(encoding="utf-8")
        for name in re.findall(r'url\("?img/([a-z0-9_]+\.webp)', css):
            self.assertIn(name, kingdom_web.IMAGES, name)

    async def test_auth_on_every_request(self):
        self.assertEqual(await self.call("me", init=""), (401, {"ok": False, "reason": "auth"}))
        self.assertEqual((await self.call("me", init=init_data(A, token="999:OTHER")))[0], 401)
        self.assertEqual((await self.call("me", init=init_data(A, age=3 * 86400)))[1]["reason"], "auth_expired")
        self.assertEqual((await self.call("me", init=init_data({**A, "is_bot": True})))[0], 401)
        forged = init_data(A).replace("801", "802")                    # تغيير الهوية يكسر التوقيع
        self.assertEqual((await self.call("me", init=forged))[0], 401)

    async def test_full_flow_through_http(self):
        status, me = await self.call("me")
        self.assertEqual((status, me["kingdom"]), (200, None))
        _s, cat = await self.call("catalog")
        self.assertEqual(cat["game"], {"name": "مملكة زينا", "en": "ZEENA KINGDOM"})
        self.assertEqual({b["key"] for b in cat["buildings"]}, set(C.BUILDINGS))
        self.assertIn("castle1", cat["images"])
        self.assertNotIn("hero", cat["images"])
        self.assertEqual((await self.call("check_name", {"name": "زينا"}))[1]["available"], False)
        status, made = await self.call("create", {"rid": "web-create-1", "name": "مملكة الويب"})
        self.assertEqual(status, 200)
        k = made["kingdom"]
        # الواجهة ما تقدر تحط أرقامها: موارد/مستوى بالطلب تنتجاهل
        mine = next(b for b in k["buildings"] if b["kind"] == "gold_mine")
        status, res = await self.call("upgrade", {"rid": "web-up-0001", "id": mine["id"], "level": 99, "gold": 10**9})
        self.assertEqual(status, 200)
        self.assertEqual(res["kingdom"]["res"]["gold"], C.START["gold"])
        self.assertEqual(res["kingdom"]["res"]["elixir"], C.START["elixir"] - 300)
        self.assertEqual(next(b for b in res["kingdom"]["buildings"] if b["id"] == mine["id"])["level"], 1)
        status, err = await self.call("upgrade", {"rid": "web-up-0002", "id": mine["id"]})
        self.assertEqual((status, err), (400, {"ok": False, "reason": "busy"}))
        status, err = await self.call("build", {"rid": "web-bld-001", "kind": "wall", "x": 0, "y": 0})
        self.assertEqual((status, err), (400, {"ok": False, "reason": "locked", "castle": 2}))
        _s, ev = await self.call("events")
        self.assertEqual([e["kind"] for e in ev["events"]], ["upgrade_start", "created"])
        # لاعب ثاني ما يشوف ولا يلمس مملكة الأول
        _s, other = await self.call("me", user=B)
        self.assertIsNone(other["kingdom"])
        self.assertEqual((await self.call("move", {"rid": "web-mv-0001", "id": mine["id"], "x": 0, "y": 0}, user=B))[1]
                         ["reason"], "no_kingdom")

    async def test_bad_bodies_and_unknown_actions(self):
        self.assertEqual((await self.call("hack"))[0], 404)
        self.assertEqual((await self.call("me", raw="not json"))[1]["reason"], "bad_request")
        self.assertEqual((await self.call("me", raw="[1,2]"))[1]["reason"], "bad_request")
        self.assertEqual((await self.call("me", raw="x" * (C.MAX_BODY + 10)))[0], 413)
        self.assertEqual((await self.call("create", {"name": "بدون rid"}))[1]["reason"], "bad_request")

    async def test_banned_gets_403(self):
        await self.call("create", {"rid": "web-create-2", "name": "مملكة محظورة"})
        await self.svc.store.run("UPDATE zk2_players SET banned=1 WHERE uid=?", (A["id"],))
        await self.svc.store.run("INSERT OR IGNORE INTO zk2_players(uid, name, created, last_seen, banned) "
                                 "VALUES(?,?,?,?,1)", (A["id"], "x", 0, 0))
        for action in ("me", "collect", "events"):
            status, body = await self.call(action, {"rid": "web-ban-0001", "id": 1})
            self.assertEqual((status, body["reason"]), (403, "banned"), action)

    async def test_write_rate_limit(self):
        await self.call("create", {"rid": "web-create-3", "name": "مملكة سريعة"})
        codes = [(await self.call("collect", {"rid": f"web-rate-{i:04d}", "id": 4}))[0]
                 for i in range(C.API_WRITES_PER_MIN_USER + 3)]
        self.assertIn(429, codes)
        self.assertEqual(codes.index(429), C.API_WRITES_PER_MIN_USER - 1)   # (create نفسها انحسبت)
        self.assertEqual((await self.call("me"))[0], 200)                    # القراءة شغالة

    async def test_unexpected_error_is_hidden(self):
        with patch.object(self.svc, "catalog", side_effect=RuntimeError("secret path /root/x")):
            status, body = await self.call("catalog")
        self.assertEqual((status, body), (500, {"ok": False, "reason": "server"}))


class FrontendContractTests(unittest.TestCase):
    """أشياء تكسر الواجهة بصمت لو نسيناها."""

    def setUp(self):
        self.js = (STATIC / "app.js").read_text(encoding="utf-8")
        self.army_js = (STATIC / "army.js").read_text(encoding="utf-8")
        self.battle_js = (STATIC / "battle.js").read_text(encoding="utf-8")

    def test_every_server_reason_has_an_arabic_message(self):
        reasons = set()
        for name in ("service.py", "army.py", "pvp.py", "battle.py", "names.py", "web.py", "siege.py", "vip.py"):
            text = (ROOT / "zina" / "kingdom" / name).read_text(encoding="utf-8")
            reasons |= set(re.findall(r'KingdomError\("([a-z_]+)"', text))
            reasons |= set(re.findall(r'NameError_\("([a-z_]+)"', text))
            reasons |= set(re.findall(r'"reason": "([a-z_]+)"', text))
        reasons |= {"auth_expired", "network"}
        self.assertGreater(len(reasons), 25)
        block = self.js[self.js.index("const REASONS"):self.js.index("};", self.js.index("const REASONS"))]
        for reason in sorted(reasons):
            self.assertRegex(block, rf"\b{reason}:", reason)

    def test_every_api_call_in_the_ui_exists_on_the_server(self):
        used = (set(re.findall(r'api\("([a-z_]+)"', self.js)) | set(re.findall(r'send\("([a-z_]+)"', self.army_js))
                | set(re.findall(r'api\("([a-z_]+)"', self.battle_js))
                | set(re.findall(r'send\("([a-z_]+)"', (STATIC / "siege.js").read_text(encoding="utf-8")))
                | set(re.findall(r'api\("([a-z_]+)"', (STATIC / "vip.js").read_text(encoding="utf-8"))))
        self.assertTrue(used)
        self.assertLessEqual({"train", "untrain", "speedup_train", "dismiss", "research", "cancel_research",
                              "speedup_research", "save_preset", "train_preset",
                              "find_opponent", "attack", "leave_battle", "battles", "battles_seen", "replay",
                              "build_siege", "cancel_siege", "speedup_siege", "vip_invoice"}, used)
        self.assertLessEqual(used, set(kingdom_web.ACTIONS))

    def test_static_files_listed_and_present(self):
        for name in kingdom_web.FILES:
            self.assertTrue((STATIC / name).is_file(), name)
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('dir="rtl"', html)
        self.assertIn('lang="ar"', html)
        for name in kingdom_web.FILES:
            if name.endswith(".js"):
                self.assertIn(f'src="s/{name}"', html, name)

    def test_every_troop_walks_with_legs(self):
        """هيكل المشي: كل جندي له خط ورك (الرجلين تتحرك لحالها)، والمعركة تستخدم نفس الرسم مو صورة ثابتة."""
        village_js = (STATIC / "village.js").read_text(encoding="utf-8")
        hip = re.search(r"const HIP = \{([^}]*)\}", village_js).group(1)
        for kind in C.TROOP_ORDER:
            self.assertRegex(hip, rf"\b{kind}: 0\.\d+", kind)
        self.assertIn("view.figure(", self.battle_js)
        self.assertNotIn("drawImage", self.battle_js.split("function drawTroop")[1].split("function units")[0])
        rigid = re.search(r"const RIGID = \{([^}]*)\}", village_js).group(1)     # آلات الحصار قطعة وحدة على عجلات
        for kind in C.SIEGE_ORDER:
            self.assertRegex(rigid, rf"\b{kind}: 1", kind)
            self.assertRegex(hip, rf"\b{kind}: ", kind)
            self.assertTrue((STATIC / "img" / f"troop_{kind}.webp").is_file(), kind)
        self.assertTrue((STATIC / "img" / "siege_workshop.webp").is_file())

    def test_siege_and_vip_wiring(self):
        """الآلات تنزل بالمعركة بحدها، الدرع يروح للسيرفر، والشراء يفتح فاتورة تلجرام (مو عملة اللعبة)."""
        vip_js = (STATIC / "vip.js").read_text(encoding="utf-8")
        self.assertIn("openInvoice(", vip_js)
        self.assertIn('api("vip_invoice"', vip_js)
        self.assertNotRegex(vip_js, r"gems|elixir")                  # VIP ما ينشرى بالجواهر أو الإكسير
        self.assertIn("sand_ward = true", self.battle_js)
        self.assertIn("per_attack", self.battle_js)
        self.assertIn('"rock"', self.battle_js)
        for hook in ("ZKSiege.onState", "ZKVip.onState", "ZKSiege.celebrate", "ZKSiege.panelAction", "siege_open"):
            self.assertIn(hook, self.js)
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        for el in ('id="btn-vip"', 'id="b-ward"'):
            self.assertIn(el, html)

    @unittest.skipUnless(shutil.which("node"), "node غير موجود")
    def test_js_syntax(self):
        for f in (STATIC / "app.js", STATIC / "village.js", STATIC / "army.js", STATIC / "battle.js", STATIC / "siege.js",
                  STATIC / "vip.js", DRIVER):
            done = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)


class BotCommandTests(unittest.TestCase):
    def test_commands_are_registered(self):
        from zina.command_locks import KNOWN_COMMANDS

        for cmd in kingdom_router.COMMANDS + kingdom_router.BACKUP_COMMANDS:
            self.assertIn(cmd, KNOWN_COMMANDS)
        for cmd in kingdom_router.COMMANDS:
            self.assertTrue(kingdom_router._is_command(cmd))
            self.assertTrue(kingdom_router._is_command(f" .{cmd} "))
        for other in ("المملكة العربية", "مملكة", "ملك", "زينا"):
            self.assertFalse(kingdom_router._is_command(other))

    def test_button_only_when_server_is_up(self):
        with patch.object(links, "public_url", return_value=""):
            self.assertIsNone(kingdom_router.kingdom_button())
        with patch.object(links, "public_url", return_value="https://zeena-play.tailc4a3dc.ts.net"):
            button = kingdom_router.kingdom_button()
        self.assertEqual(button.web_app.url, "https://zeena-play.tailc4a3dc.ts.net/zk/")
        self.assertEqual(button.text, "🏰 مملكة زينا")


from dispatcher_harness import DispatcherHarness  # noqa: E402
from aiogram.methods import SendMessage  # noqa: E402
from aiogram.types import User  # noqa: E402


class BotIntegrationTests(DispatcherHarness):
    def kingdom_messages(self):
        return [c for c in self.calls if isinstance(c, SendMessage) and "ZEENA KINGDOM" in (c.text or "")]

    async def test_group_command_links_to_private(self):
        with patch.dict(links.BOT, {"username": "z3_3nbot"}):
            for cmd in kingdom_router.COMMANDS:
                self.calls.clear()
                await self.say(self.member(), cmd)
                sent = self.kingdom_messages()
                self.assertEqual(len(sent), 1, cmd)
                self.assertEqual(sent[0].reply_markup.inline_keyboard[0][0].url, "https://t.me/z3_3nbot?start=zk")

    async def test_private_command_and_start_payload_open_the_app(self):
        url = "https://zeena-play.tailc4a3dc.ts.net"
        user = User(id=88, is_bot=False, first_name="Tester")
        with patch.object(links, "public_url", return_value=url):
            for text in ("مملكتي", "مملكة زينا", "/start zk"):
                self.calls.clear()
                await self.say_private(user, text)
                sent = self.kingdom_messages()
                self.assertEqual(len(sent), 1, text)
                self.assertEqual(sent[0].reply_markup.inline_keyboard[0][0].web_app.url, url + "/zk/")

    async def test_server_down_says_so(self):
        with patch.object(links, "public_url", return_value=""):
            await self.say_private(User(id=89, is_bot=False, first_name="T"), "المملكة")
        self.assertTrue(any("متوقفة" in (c.text or "") for c in self.calls if isinstance(c, SendMessage)))

    async def test_start_menu_gains_kingdom_button(self):
        with patch.object(links, "public_url", return_value="https://h.ts.net"):
            await self.say_private(User(id=90, is_bot=False, first_name="T"), "/start")
        rows = [c for c in self.calls if isinstance(c, SendMessage)][-1].reply_markup.inline_keyboard
        self.assertEqual(rows[-1][0].web_app.url, "https://h.ts.net/zk/")


class UiTapTests(WebCase):
    """يفتح الواجهة الحقيقية بـjsdom ويضغط فعلياً (أحداث pointer على الـcanvas والأزرار) ضد سيرفر اختبار."""

    async def asyncSetUp(self):
        self.jsdom = jsdom_dir()
        if not (shutil.which("node") and self.jsdom):
            if os.environ.get("ZK_REQUIRE_UI") == "1":
                self.fail("ZK_REQUIRE_UI=1 بس node/jsdom مو موجودين")
            self.skipTest("node/jsdom غير موجودين")
        await super().asyncSetUp()

    async def drive(self, scenario, user=A):
        env = {**os.environ, "ZK_URL": str(self.server.make_url("/zk/")), "ZK_INIT": init_data(user),
               "JSDOM_DIR": self.jsdom, "ZK_SCENARIO": scenario,
               "ZK_ADVANCE": str(self.server.make_url("/test/advance"))}
        env.pop("ZK_SNAPSHOT", None)
        proc = await asyncio.create_subprocess_exec("node", str(DRIVER), env=env, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 120)
        data = json.loads(out.decode() or "{}")
        self.assertNotIn("fatal", data, (data.get("fatal"), data.get("errors"), err.decode()[-2000:]))
        self.assertEqual(data["errors"], [])
        return data

    async def test_create_kingdom_by_tapping(self):
        ui = await self.drive("create")
        self.assertTrue(ui["createVisible"])
        self.assertEqual(ui["reservedHint"], "❌ هذا الاسم محجوز")
        self.assertTrue(ui["goDisabledBad"])
        self.assertEqual(ui["okHint"], "✅ الاسم متاح")
        self.assertEqual(ui["hudName"], "مملكة الصقور")
        self.assertEqual((ui["castle"], ui["builders"]), ("1", "👷 2/2 فاضي"))
        self.assertEqual(ui["res"], {"gold": "500", "elixir": "500", "gems": "250"})
        self.assertIn("منجم الذهب", ui["tip"])
        self.assertEqual((ui["panelName"], ui["panelLevel"]), ("القلعة الملكية", "مستوى 1"))
        self.assertEqual(ui["panelActions"][:2], ["upgrade", "info"])
        self.assertEqual((ui["upgradeWhy"], ui["upgradeDisabled"]), ("ينقصك 500 ذهب", True))
        # والسيرفر هو اللي سجّل
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(k["name"], "مملكة الصقور")

    async def test_collect_build_speedup_move_rotate_clear_by_tapping(self):
        await self.svc.open()
        await self.svc.create(A, {"rid": "ui-create-001", "name": "مملكة الضغط"})
        self.clock.now += 2 * 3600                                       # المنجم جمّع ساعتين
        ui = await self.drive("village")
        rate = C.level_info("gold_mine", 1)["rate"]
        self.assertTrue(ui["gameDirect"])
        self.assertTrue(ui["bubble"])
        self.assertEqual(ui["goldAfterCollect"] - ui["goldBefore"], 2 * rate)
        self.assertEqual(ui["hudGold"], str(C.START["gold"] + 2 * rate))
        self.assertGreater(ui["particles"], 0)                           # عملات طايرة
        self.assertEqual(ui["tabs"], ["الموارد", "الجيش", "الدفاع", "أخرى"])
        self.assertTrue(ui["wallLocked"])
        self.assertEqual(ui["wallLock"], "🔒 يفتح بقلعة مستوى 2")
        self.assertTrue(ui["ghostOk"] and ui["dockHidden"])
        self.assertIn("بدأ بناء خزينة الذهب", ui["buildToast"])
        self.assertEqual((ui["storageJob"], ui["storageLevel"]), ("build", 0))
        self.assertIn("يتبنى", ui["panelStatus"])
        self.assertIn("اكتمل", ui["doneToast"])
        self.assertEqual(ui["gemsSpent"], 1)
        self.assertEqual(ui["capGold"], 1000 + C.level_info("gold_storage", 1)["storage"])
        self.assertEqual(ui["movedTo"], ui["ghostMoved"]["to"])
        self.assertNotEqual(ui["ghostMoved"]["from"], ui["ghostMoved"]["to"])
        self.assertEqual(ui["rotated"], 1)
        self.assertGreater(ui["obstacleGems"], 0)
        self.assertIn("انشالت", ui["clearToast"])
        self.assertIn("بدأ بناء خزينة الذهب", ui["log"])
        self.assertTrue(any(line.startswith("انشالت") for line in ui["log"]))
        self.assertTrue(ui["panelClosed"])
        # كل اللي صار بالواجهة محفوظ بالسيرفر
        k = (await self.svc.state(A["id"]))["kingdom"]
        storage = next(b for b in k["buildings"] if b["kind"] == "gold_storage")
        self.assertEqual((storage["level"], storage["x"], storage["y"], storage["rot"]),
                         (1, ui["movedTo"]["x"], ui["movedTo"]["y"], 1))
        self.assertEqual(k["res"]["gold"], ui["goldAfterCollect"])

    async def test_refusals_are_explained(self):
        await self.svc.open()
        await self.svc.create(A, {"rid": "ui-create-002", "name": "مملكة الرفض"})
        ui = await self.drive("errors")
        self.assertFalse(ui["ghostOnCastle"])
        self.assertIn("المكان مو فاضي", ui["blockedText"])
        self.assertTrue(ui["freeFound"] and ui["otherDevice"])
        self.assertTrue(ui["refusal"].startswith("❌"))
        self.assertTrue(ui["backToView"])
        cannons = [b for b in (await self.svc.state(A["id"]))["kingdom"]["buildings"] if b["kind"] == "cannon"]
        self.assertEqual(len(cannons), 2)                                # الثالث انرفض بالسيرفر

    async def test_army_train_untrain_dismiss_research_presets_by_tapping(self):
        """المرحلة 2: تدريب، إلغاء، تسريح، بحث، تشكيلة، تسريع — كله بضغطات فعلية، والنتيجة محفوظة بالسيرفر."""
        await self.svc.open()
        res = await self.svc.create(A, {"rid": "ui-create-003", "name": "مملكة الجيش"})
        kid = res["kingdom"]["id"]
        await self.svc.store.run("UPDATE zk2_buildings SET level=3 WHERE kingdom=? AND kind='castle'", (kid,))
        for kind, level, x, y in (("barracks", 2, 2, 2), ("army_camp", 1, 24, 2), ("laboratory", 1, 2, 25)):
            await self.svc.store.run("DELETE FROM zk2_buildings WHERE kingdom=? AND x BETWEEN ? AND ? AND y BETWEEN ? AND ?",
                                     (kid, x - 3, x + 4, y - 3, y + 4))
            await self.svc.store.run(
                "INSERT INTO zk2_buildings(kingdom, kind, level, x, y, rot, job, job_start, job_end, job_paid, held, "
                "since) VALUES(?,?,?,?,?,0,'',0,0,'{}',0,0)", (kid, kind, level, x, y))
        await self.svc.store.run("UPDATE zk2_kingdoms SET elixir=9000, gems=900 WHERE id=?", (kid,))
        ui = await self.drive("army")
        self.assertEqual(ui["armyTabs"], ["⚔️ تدريب", "⚗️ المختبر", "📋 التشكيلات"])
        self.assertIn("0", ui["capText"])
        self.assertIn("20", ui["capText"])
        self.assertEqual(ui["cards"], list(C.TROOP_ORDER))
        self.assertEqual(ui["lockedCards"], [k for k in C.TROOP_ORDER if C.troop_unlock_barracks(k) > 2])
        self.assertEqual(ui["giantLock"], "🔒 ثكنة مستوى 3")
        self.assertGreaterEqual(ui["cardArt"], 5)                        # صور الجنود (مو رموز)
        self.assertEqual(ui["elixirSpent"], C.troop_level("warrior", 1)["train"])
        self.assertEqual(ui["queueRows"], ["المحارب ×1", "الرامية ×5"])
        self.assertIn("انلغى", ui["untrainToast"])
        self.assertIn(str(5 * C.troop_level("archer", 1)["train"]), ui["untrainToast"])
        self.assertIn("جاهز", ui["readyToast"])
        self.assertEqual(ui["villageTroops"], 1)                         # الجندي يتمشى بالمعسكر
        self.assertEqual(ui["armed"], "تأكيد؟")
        self.assertEqual(ui["labButtons"]["warrior"], "ok")
        self.assertIn("ثكنة مستوى 3", ui["labButtons"]["giant"])
        self.assertIn("بدأ تطوير المحارب", ui["researchToast"])
        self.assertIn("المحارب صار مستوى 2", ui["researchDoneToast"])
        self.assertEqual(ui["preset"], {"slot": 0, "name": "هجوم سريع", "army": {"warrior": 3}})
        self.assertIn("3 المحارب", ui["presetToast"])
        self.assertEqual(ui["trainGems"], C.speedup_gems(3 * C.TROOPS["warrior"]["time"]))
        self.assertIn("يدرّب: المحارب، الرامية", ui["barracksInfo"])
        self.assertTrue(any("جاهز" in line for line in ui["log"]))
        self.assertTrue(any("صار مستوى 2" in line for line in ui["log"]))
        # السيرفر هو المرجع
        army = (await self.svc.state(A["id"]))["kingdom"]["army"]
        self.assertEqual(army["troops"]["warrior"], {"level": 2, "count": 3})
        self.assertEqual((army["queue"], army["research"]), ([], None))
        self.assertEqual(army["presets"][0]["army"], {"warrior": 3})

    async def test_siege_workshop_machine_attack_and_vip_by_tapping(self):
        """آلات الحصار + VIP: لوحة الورشة ← صنع/رفض/إلغاء/تسريع ← هجوم بالمنجنيق (حد وحدة) ← درع الرمال يفتح VIP ← فاتورة نجوم."""
        await self.svc.open()
        res = await self.svc.create(A, {"rid": "ui-create-005", "name": "مملكة الحصار"})
        kid = res["kingdom"]["id"]
        await self.svc.store.run("UPDATE zk2_buildings SET level=3 WHERE kingdom=? AND kind='castle'", (kid,))
        await self.svc.store.run("DELETE FROM zk2_buildings WHERE kingdom=? AND x BETWEEN 0 AND 6 AND y BETWEEN 0 AND 6", (kid,))
        await self.svc.store.run(
            "INSERT INTO zk2_buildings(kingdom, kind, level, x, y, rot, job, job_start, job_end, job_paid, held, since) "
            "VALUES(?, 'siege_workshop', 1, 2, 2, 0, '', 0, 0, '{}', 0, 0)", (kid,))
        await self.svc.store.run("UPDATE zk2_kingdoms SET gold=9000, gems=900 WHERE id=?", (kid,))
        self.svc.invoice_link = AsyncMock(return_value="https://t.me/$zk-test")
        cost = C.SIEGE["catapult"]["levels"][0]["cost"]
        ui = await self.drive("siege")
        self.assertIn("بكل هجوم 1", ui["wsInfo"])
        self.assertEqual(ui["cards"], list(C.SIEGE_ORDER))
        self.assertEqual(ui["locked"], ["ram", "siege_cannon"])
        self.assertEqual(ui["cardArt"], 3)                               # صور الآلات (مو رموز)
        self.assertEqual(ui["goldSpent"], cost)
        self.assertIn("الورشة", ui["fullToast"])
        self.assertIn(f"{cost:,}", ui["cancelToast"])
        self.assertIn("المنجنيق", ui["readyToast"])
        self.assertIn("المنجنيق", ui["attackSheet"])
        self.assertTrue(ui["machineChip"])
        self.assertIn("catapult", ui["chips"])
        self.assertEqual(ui["wardText"], "🔒 درع الرمال 👑")
        self.assertFalse(ui["hawk"])
        self.assertIn("⭐", ui["vipSheet"])
        self.assertIn("عين الصقر", ui["vipSheet"])
        self.assertEqual(ui["vipPlans"], list(C.VIP_PLANS))
        self.assertEqual(ui["invoice"], "https://t.me/$zk-test")       # الشراء = فاتورة تلجرام
        self.svc.invoice_link.assert_awaited_once_with("vip30", A["id"])
        self.assertEqual(ui["placed"], ["catapult"])                     # الضغطة الثانية انرفضت (حد الآلات)
        self.assertGreater(ui["rocks"], 0)                               # صخور المنجنيق طايرة
        self.assertEqual(ui["machinesAfter"]["catapult"], 0)
        self.assertEqual(ui["vipChip"], "👑 VIP")
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(k["siege"]["machines"]["catapult"], 0)
        battle = await self.svc.store.one("SELECT input FROM zk2_battles WHERE attacker=?", (kid,))
        self.assertEqual(json.loads(battle[0])["deploys"][0][0], "catapult")

    async def test_battle_find_deploy_attack_result_reports_replay_by_tapping(self):
        """المرحلة 3: بحث ← إنزال بالضغط على قرية الخصم ← هجوم ← تشغيل ← النتيجة ← التقارير ← الإعادة."""
        await self.svc.open()
        res = await self.svc.create(A, {"rid": "ui-create-004", "name": "مملكة الهجوم"})
        kid = res["kingdom"]["id"]
        for kind, n in (("warrior", 12), ("archer", 8)):
            await self.svc.store.run(
                "INSERT INTO zk2_troops(kingdom, kind, level, count) VALUES(?,?,1,?) "
                "ON CONFLICT(kingdom, kind) DO UPDATE SET count=excluded.count", (kid, kind, n))
        await self.svc.store.run("UPDATE zk2_kingdoms SET gold=1000 WHERE id=?", (kid,))
        ui = await self.drive("battle")
        self.assertEqual(ui["pvp0"]["shield_kind"], "new")
        self.assertIn("🛡️", ui["hudPvp"])
        self.assertIn("حماية اللاعب الجديد", ui["attackSheet"])          # القاعدة تنعرض قبل الهجوم
        self.assertIn("تنتهي حمايتك", ui["attackSheet"])
        self.assertEqual(ui["scoutCost"], C.SCOUT_COST[0])
        self.assertTrue(ui["gameHidden"])
        self.assertIn("قرية مهجورة", ui["enemySub"])                     # ما فيه لاعبين ثانيين ← قرية مهجورة
        self.assertTrue(ui["enemy"])
        self.assertIn("الغنيمة", ui["loot"])
        self.assertEqual(ui["chips"], ["warrior", "archer"])
        self.assertTrue(ui["goDisabled0"])
        self.assertIn("المنطقة الحمراء", ui["zoneToast"])
        self.assertEqual(ui["placed"], 3)
        self.assertEqual(ui["placedMulti"], ["warrior"] * 3 + ["archer"] * 5)   # ضغطة ×5
        self.assertEqual(ui["afterUndo"], 7)                             # تراجع = آخر جندي
        self.assertIn("7", ui["goText"])
        self.assertTrue(ui["playing"])
        self.assertEqual(ui["speed"], "×2")
        self.assertEqual(ui["replayResult"], ui["result"])               # الإعادة نفس النتيجة بالضبط
        self.assertEqual(ui["replayPct"], ui["finalPct"])
        self.assertEqual(ui["armyAfter"]["warrior"], 9)
        self.assertEqual(ui["armyAfter"]["archer"], 4)
        self.assertEqual(len(ui["reports"]), 1)
        self.assertIn("هجومك", ui["reports"][0])
        self.assertTrue(any("هاجمت" in line for line in ui["log"]))
        # السيرفر هو المرجع: المعركة محفوظة والجنود انخصموا والحماية باقية (قرية مهجورة)
        st = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(st["army"]["troops"]["warrior"]["count"], 9)
        self.assertEqual(st["pvp"]["shield_kind"], "new")
        rows = await self.svc.store.all("SELECT attacker, result FROM zk2_battles")
        self.assertEqual(len(rows), 1)
        stored = json.loads(rows[0][1])
        self.assertEqual(stored["pct"], int(ui["finalPct"].rstrip("%")))            # العرض = نتيجة السيرفر
        self.assertEqual(ui["starsOn"], stored["stars"])
        self.assertEqual(ui["result"], "🏆 انتصار!" if stored["stars"] else "💔 خسارة")

    async def test_defender_sees_alert_reports_and_replay(self):
        """المدافع: تنبيه + شارة لما يفتح، تقرير الدفاع، وإعادة الهجوم عليه بنفس النتيجة اللي بالسيرفر."""
        await self.svc.open()
        b_id = (await self.svc.create(B, {"rid": "ui-create-005", "name": "مملكة المدافع"}))["kingdom"]["id"]
        a_id = (await self.svc.create(A, {"rid": "ui-create-006", "name": "مملكة المهاجم"}))["kingdom"]["id"]
        await self.svc.store.run("UPDATE zk2_kingdoms SET shield_until=0, shield_kind='', gold=1000, elixir=1000 "
                                 "WHERE id=?", (b_id,))
        await self.svc.store.run("UPDATE zk2_kingdoms SET gold=1000 WHERE id=?", (a_id,))
        await self.svc.store.run("INSERT INTO zk2_troops(kingdom, kind, level, count) VALUES(?, 'warrior', 1, 20)",
                                 (a_id,))
        sc = (await self.svc.find_opponent(A, {"rid": "ui-find-1"}))["scout"]
        self.assertEqual(sc["name"], "مملكة المدافع")
        ok = [(i * 0.5, 0.2) for i in range(65) if BT.deploy_ok(sc["buildings"], i * 0.5, 0.2)]
        res = await self.svc.attack(A, {"rid": "ui-attack-1", "deploys": [["warrior", x, y] for x, y in ok[:20]],
                                        "drop_shield": True})
        bt = res["battle"]
        ui = await self.drive("defense", user=B)
        self.assertIn("انهجم عليك", ui["raidToast"])
        self.assertEqual(ui["badge"], "1")
        if bt["pct"] >= 40:                                               # حماية دفاعية تبان بالشريط
            self.assertIn("🛡️", ui["hudPvp"])
        self.assertEqual(ui["defenseRows"], 1)
        self.assertIn("مملكة المهاجم", ui["reports"][0])
        self.assertIn(f"{bt['pct']}%", ui["reports"][0])
        self.assertFalse(ui["badgeAfter"])                                # شافها ← الشارة راحت (بالسيرفر)
        self.assertIn("مملكة المهاجم", ui["replayName"] + ui["replaySub"])
        self.assertEqual(ui["replayPct"], f"{bt['pct']}%")               # الإعادة = نفس نتيجة السيرفر
        self.assertTrue(any("هاجمك" in line for line in ui["log"]))
        self.assertEqual((await self.svc.state(B["id"]))["kingdom"]["pvp"]["unseen"], 0)


if __name__ == "__main__":
    unittest.main()
