"""ZEENA KINGDOM — المباني (المرحلة 2): نافذة كل مبنى، التطوير بالتكلفة والشروط، الرفض الواضح، الحفظ بعد إعادة الفتح،
الإنتاج بحد المخزن، الأمان (إعادة نفس الطلب/التزامن)، الـAPI، وضغط المباني فعلياً بالواجهة الحقيقية (jsdom)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import web as aioweb
from aiohttp.test_utils import TestClient, TestServer

from test_kingdom_phase1 import SEED, TOKEN, A, B, ServiceCase, init_data
from zina.kingdom import config as C
from zina.kingdom import economy as E
from zina.kingdom import web as kingdom_web
from zina.kingdom.service import Service
from zina.kingdom.store import MIGRATIONS, Store

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "zina" / "kingdom" / "static" / "app.js"
DRIVER = Path(__file__).resolve().parent / "kingdom_ui_driver.js"


def jsdom_dir() -> str | None:
    for base in filter(None, (os.environ.get("ZK_JSDOM_DIR"), "/tmp/jsd/node_modules", str(ROOT / "node_modules"))):
        if (Path(base) / "jsdom" / "package.json").exists():
            return base
    return None


# ═══════════════════════════ الحسابات ═══════════════════════════
class EconomyTests(unittest.TestCase):
    def test_every_building_has_rules(self):
        self.assertEqual(set(C.BUILDING_RULES), set(C.BUILDING_KEYS))
        self.assertEqual(len(C.BUILDING_KEYS), 11)
        for kind, rule in C.BUILDING_RULES.items():
            self.assertTrue(rule["role"], kind)
            self.assertGreater(rule["time"], 0, kind)
            self.assertTrue(set(rule["cost"]) <= set(C.RESOURCE_KEYS), kind)
            self.assertTrue(set(rule.get("output") or {}) <= set(C.RESOURCE_KEYS), kind)

    def test_cost_and_time_growth(self):
        self.assertEqual(E.cost("farm", 1), C.BUILDING_RULES["farm"]["cost"])
        self.assertEqual(E.cost("farm", 2), {"gold": 80, "wood": 160, "stone": 64})        # ×1.6
        self.assertEqual(E.build_seconds("farm", 1), 30)
        self.assertEqual(E.build_seconds("farm", 3), 68)                                   # 30 × 1.5² = 67.5 ← 68
        self.assertEqual(E.build_seconds("castle", C.MAX_LEVEL), 199516)                    # 90 × 1.5^19 ≈ 2.3 يوم
        with patch.dict(C.BUILDING_RULES["farm"], time=10 ** 6):
            self.assertEqual(E.build_seconds("farm", 5), C.MAX_BUILD_SECONDS)               # حد أقصى 3 أيام للحماية
        for kind in C.BUILDING_KEYS:
            for lvl in range(1, C.MAX_LEVEL):
                self.assertTrue(all(E.cost(kind, lvl + 1)[r] > E.cost(kind, lvl)[r] for r in E.cost(kind, lvl)))
                self.assertGreaterEqual(E.build_seconds(kind, lvl + 1), E.build_seconds(kind, lvl))

    def test_no_dead_end_economy(self):
        """كل مورد بالتكاليف ينتجه مبنى، ومنجم الحجر/الحديد ينبني بموارد تنتجها مباني البداية — ما فيه طريق مسدود."""
        produced_at_start = set()
        for kind in C.START_BUILDINGS:
            produced_at_start |= {r for r, v in E.building_output(kind, 1).items() if v > 0}
        produced_any = set()
        for kind in C.BUILDING_KEYS:
            produced_any |= {r for r, v in E.building_output(kind, 1).items() if v > 0}
        for kind, rule in C.BUILDING_RULES.items():
            self.assertTrue(set(rule["cost"]) <= produced_any, kind)
            self.assertNotIn("gems", rule["cost"], kind)
        self.assertTrue(set(C.BUILDING_RULES["mine"]["cost"]) <= produced_at_start)
        self.assertIn("stone", produced_at_start)
        # بعد أول تطوير للقلعة (أول خطوة طبيعية) يبقى حجر للمنجم، واللي ناقص (خشب) تنتجه مباني البداية
        left = {r: C.START_RESOURCES[r] - E.cost("castle", 2).get(r, 0) for r in C.START_RESOURCES}
        self.assertTrue(all(v >= 0 for v in left.values()))
        lack = E.missing(left, E.cost("mine", 1))
        self.assertNotIn("stone", lack)
        self.assertTrue(set(lack) <= produced_at_start)

    def test_requirements(self):
        start = dict(C.START_BUILDINGS)
        self.assertIsNone(E.blocker("castle", 2, start))
        self.assertEqual(E.blocker("house", 2, start), {"reason": "need_castle", "level": 2})
        self.assertIsNone(E.blocker("mine", 1, start))
        self.assertEqual(E.blocker("market", 1, start), {"reason": "need_castle", "level": 2})
        self.assertEqual(E.blocker("workshop", 1, {**start, "castle": 4}), {"reason": "need_castle", "level": 5})
        self.assertEqual(E.blocker("castle", C.MAX_LEVEL + 1, {"castle": C.MAX_LEVEL}),
                         {"reason": "max_level", "max": C.MAX_LEVEL})
        self.assertEqual(E.slots({"castle": 9}), 1)
        self.assertEqual(E.slots({"castle": 10}), 2)

    def test_production_is_capped_by_storage(self):
        b = {"castle": 1, "house": 1, "farm": 1, "sawmill": 1}
        self.assertEqual(E.rates(b)["wood"], 100)
        self.assertEqual(E.rates(b)["gold"], 20 + 50 * C.TAX_PER_PERSON)
        self.assertEqual(E.storage(b), C.STORAGE_BASE)
        res = {k: 0.0 for k in C.RESOURCE_KEYS}
        self.assertAlmostEqual(E.produce(res, b, 3600)["wood"], 100)
        self.assertEqual(E.produce(res, b, 3600 * 1000)["wood"], C.STORAGE_BASE)          # ما يتعدى المخزن
        over = dict(res, wood=C.STORAGE_BASE + 500.0)
        self.assertEqual(E.produce(over, b, 3600)["wood"], C.STORAGE_BASE + 500)          # اللي فوق المخزن ما ينقص
        self.assertEqual(E.produce(res, b, -50), res)
        self.assertGreater(E.storage({"treasury": 3}), E.storage({"treasury": 2}))


# ═══════════════════════════ الخدمة ═══════════════════════════
class BuildingServiceTests(ServiceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.k = (await self.make())["kingdom"]
        self.n = 0

    def rid(self):
        self.n += 1
        return f"bld-rid-{self.n:06d}"

    async def res(self, svc=None):
        svc = svc or self.svc
        row = await svc.store.one(f"SELECT {', '.join(C.RESOURCE_KEYS)} FROM zk_kingdoms WHERE id=?", (self.k["id"],))
        return dict(zip(C.RESOURCE_KEYS, row))

    async def set_res(self, **values):
        await self.svc.store.run(f"UPDATE zk_kingdoms SET {', '.join(f'{k}=?' for k in values)} WHERE id=?",
                                 (*values.values(), self.k["id"]))

    async def set_level(self, kind, level):
        await self.svc.store.run("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?,?,?) ON CONFLICT(kingdom, kind) "
                                 "DO UPDATE SET level=excluded.level", (self.k["id"], kind, level))

    async def up(self, kind, user=A, rid=None, svc=None):
        return await (svc or self.svc).upgrade(user, {"rid": rid or self.rid(), "kind": kind})

    async def test_details_for_all_eleven_buildings(self):
        for kind in C.BUILDING_KEYS:
            got = await self.svc.building_detail(A["id"], kind)
            b = got["building"]
            self.assertEqual(b["kind"], kind)
            self.assertEqual(b["level"], C.START_BUILDINGS.get(kind, 0))
            self.assertEqual(b["role"], C.BUILDING_RULES[kind]["role"])
            self.assertEqual(b["max"], C.MAX_LEVEL)
            self.assertEqual(b["next"]["level"], b["level"] + 1)
            self.assertEqual(b["next"]["cost"], E.cost(kind, b["level"] + 1))
            self.assertEqual(b["next"]["seconds"], E.build_seconds(kind, b["level"] + 1))
            self.assertEqual(b["can_upgrade"], b["problem"] is None)
            self.assertIn("resources", got["kingdom"])
        farm = (await self.svc.building_detail(A["id"], "farm"))["building"]
        self.assertEqual(farm["output"], {"food": 120.0})
        self.assertEqual(farm["problem"], {"reason": "need_castle", "level": 2})
        castle = (await self.svc.building_detail(A["id"], "castle"))["building"]
        self.assertTrue(castle["can_upgrade"])
        self.assertEqual((castle["cap"], castle["next"]["cap"]), (1, 2))
        self.assertEqual(set(castle["next"]["unlocks"]), {"market", "barracks"})
        self.assertEqual((await self.svc.building_detail(A["id"], "house"))["building"]["population"], 50)
        self.assertEqual((await self.svc.building_detail(A["id"], "treasury"))["building"]["storage"], C.STORAGE_BASE)
        barracks = (await self.svc.building_detail(A["id"], "barracks"))["building"]
        self.assertEqual(barracks["level"], 0)
        self.assertEqual(barracks["next"]["effect"]["later"], "الجيش")

    async def test_bad_kind_and_no_kingdom(self):
        for bad in (None, "", "palace", "castle'--", 5, ["castle"]):
            self.assertEqual(await self.reason(self.svc.building_detail(A["id"], bad)), "bad_request")
            self.assertEqual(await self.reason(self.up(bad)), "bad_request")
        self.assertEqual(await self.reason(self.svc.building_detail(B["id"], "castle")), "no_kingdom")
        self.assertEqual(await self.reason(self.up("castle", user=B)), "no_kingdom")
        self.assertEqual(await self.reason(self.svc.upgrade(A, {"kind": "castle"})), "bad_request")    # بدون rid

    async def test_upgrade_deducts_queues_finishes_and_survives_reopen(self):
        before = await self.res()
        price = E.cost("castle", 2)
        got = await self.up("castle")
        finish = self.clock.now + E.build_seconds("castle", 2)
        self.assertEqual(got["started"], {"kind": "castle", "target": 2, "finish": finish})
        self.assertEqual(got["kingdom"]["queue"], [{"kind": "castle", "target": 2, "started": self.clock.now, "finish": finish}])
        self.assertEqual(got["building"]["building"]["target"], 2)
        self.assertEqual(got["building"]["problem"], {"reason": "in_progress"})
        after = await self.res()
        for r in C.RESOURCE_KEYS:
            self.assertAlmostEqual(after[r], before[r] - price.get(r, 0), msg=r)
        ops = await self.svc.store.all("SELECT action, data FROM zk_ops WHERE action='upgrade'")
        self.assertEqual(len(ops), 1)
        self.assertEqual(json.loads(ops[0][1])["cost"], price)
        # إعادة تشغيل قبل ما يخلص: الطابور محفوظ والمستوى ما تغيّر
        await self.svc.close()
        self.svc = await self.fresh()
        self.clock.now = finish - 1
        state = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(state["queue"][0]["kind"], "castle")
        self.assertEqual({b["kind"]: b["level"] for b in state["buildings"]}["castle"], 1)
        # خلص الوقت والبوت طافي ← أول ما يرجع ينطبق، والمملكة صار مستواها 2
        await self.svc.close()
        self.clock.now = finish + 3600
        self.svc = await self.fresh()
        state = (await self.svc.login(A))["kingdom"]
        self.assertEqual(state["queue"], [])
        self.assertEqual({b["kind"]: b["level"] for b in state["buildings"]}["castle"], 2)
        self.assertEqual(state["level"], 2)
        events = [r[0] for r in await self.svc.store.all("SELECT kind FROM zk_events WHERE kingdom=?", (self.k["id"],))]
        self.assertIn("upgrade", events)
        self.assertIn("built", events)
        # إعادة فتح ثانية: نفس المستوى (محفوظ بالقاعدة، مو بالذاكرة)
        await self.svc.close()
        self.svc = await self.fresh()
        row = await self.svc.store.one("SELECT level FROM zk_buildings WHERE kingdom=? AND kind='castle'", (self.k["id"],))
        self.assertEqual(row[0], 2)
        self.assertEqual((await self.svc.building_detail(A["id"], "castle"))["building"]["level"], 2)
        self.assertEqual(await self.svc.store.schema_version(), MIGRATIONS[-1][0])        # (آخر ترقية — صارت 3 بالمرحلة 3)

    async def test_old_v1_database_upgrades_without_losing_anything(self):
        """قاعدة السيرفر الحالية (v1 من المرحلة 1) ← تنفتح بالكود الجديد: تنضاف zk_builds بس، وكل شي باقي."""
        k = self.k
        # نرجّع الملف لحالة v1 بالضبط (مثل قاعدة السيرفر الحين): بدون zk_builds ورقم النسخة 1
        await self.svc.store.db.execute("DROP TABLE zk_builds")
        await self.svc.store.db.execute("UPDATE zk_meta SET value='1' WHERE key='schema'")
        self.assertEqual(await self.svc.store.schema_version(), 1)
        await self.svc.close()
        self.svc = await self.fresh()
        self.assertEqual(await self.svc.store.schema_version(), MIGRATIONS[-1][0])
        state = (await self.svc.login(A))["kingdom"]
        self.assertEqual((state["id"], state["name"]), (k["id"], k["name"]))
        self.assertEqual(state["buildings"], k["buildings"])
        self.assertEqual(state["resources"], k["resources"])
        self.assertTrue((await self.svc.upgrade(A, {"rid": "after-migrate-1", "kind": "castle"}))["started"])

    async def test_building_from_zero(self):
        got = await self.up("mine")
        self.assertEqual(got["started"]["target"], 1)
        self.clock.now += E.build_seconds("mine", 1)
        b = (await self.svc.building_detail(A["id"], "mine"))["building"]
        self.assertEqual(b["level"], 1)
        self.assertEqual(b["output"], {"stone": 60.0, "iron": 25.0})

    async def test_not_enough_resources_is_clear_and_changes_nothing(self):
        await self.set_res(wood=100.7, stone=50)
        before = await self.res()
        detail = (await self.svc.building_detail(A["id"], "castle"))["building"]
        self.assertFalse(detail["can_upgrade"])
        self.assertEqual(detail["problem"], {"reason": "no_resources", "missing": {"wood": 252, "stone": 142}})
        with self.assertRaises(Exception) as ctx:
            await self.up("castle")
        self.assertEqual((ctx.exception.reason, ctx.exception.extra), ("no_resources", {"missing": {"wood": 252, "stone": 142}}))
        self.assertEqual(await self.res(), before)
        self.assertIsNone(await self.svc.store.one("SELECT 1 FROM zk_builds"))
        self.assertIsNone(await self.svc.store.one("SELECT 1 FROM zk_ops WHERE action='upgrade'"))

    async def test_castle_requirement(self):
        self.assertEqual(await self.reason(self.up("farm")), "need_castle")
        self.assertEqual(await self.reason(self.up("market")), "need_castle")
        await self.set_level("castle", 2)
        self.assertEqual((await self.up("farm"))["started"]["target"], 2)
        self.assertEqual(await self.reason(self.up("defense")), "need_castle")              # يحتاج قلعة 3

    async def test_max_level(self):
        await self.set_level("castle", C.MAX_LEVEL)
        await self.set_res(**{r: 1e9 for r in C.RESOURCE_KEYS})
        b = (await self.svc.building_detail(A["id"], "castle"))["building"]
        self.assertIsNone(b["next"])
        self.assertEqual(b["problem"], {"reason": "max_level", "max": C.MAX_LEVEL})
        self.assertEqual(await self.reason(self.up("castle")), "max_level")

    async def test_busy_and_queue_slots(self):
        await self.set_res(**{r: 1e6 for r in C.RESOURCE_KEYS})
        await self.up("castle")
        self.assertEqual(await self.reason(self.up("castle")), "in_progress")
        self.assertEqual(await self.reason(self.up("mine")), "queue_full")
        await self.svc.store.run("DELETE FROM zk_builds")
        await self.set_level("castle", 10)
        await self.up("castle")
        await self.up("mine")                                                                # القلعة 10 ← خانتين
        self.assertEqual(await self.reason(self.up("farm")), "queue_full")

    async def test_same_request_twice_charges_once(self):
        first = await self.up("castle", rid="same-request-01")
        after = await self.res()
        self.assertEqual(await self.up("castle", rid="same-request-01"), first)
        self.assertEqual(await self.res(), after)
        self.assertEqual(len(await self.svc.store.all("SELECT 1 FROM zk_ops WHERE action='upgrade'")), 1)

    async def test_concurrent_taps_spend_once(self):
        before = await self.res()
        results = await asyncio.gather(*(self.up("castle") for _ in range(12)), return_exceptions=True)
        ok = [r for r in results if isinstance(r, dict)]
        self.assertEqual(len(ok), 1)
        self.assertTrue(all(r.reason == "in_progress" for r in results if not isinstance(r, dict)))
        self.assertAlmostEqual((await self.res())["wood"], before["wood"] - E.cost("castle", 2)["wood"])

    async def test_two_processes_on_one_file(self):
        """نسختين من البوت على نفس الملف (BEGIN IMMEDIATE) — طلبين بنفس اللحظة ← واحد بس يمشي."""
        other = await self.fresh()
        try:
            results = await asyncio.gather(self.up("castle"), self.up("mine", svc=other), return_exceptions=True)
            self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
            self.assertEqual([r.reason for r in results if not isinstance(r, dict)], ["queue_full"])
            self.assertEqual(len(await self.svc.store.all("SELECT 1 FROM zk_builds")), 1)
        finally:
            await other.close()

    async def test_offline_production_with_storage_cap_and_upgrade_mid_way(self):
        await self.set_res(**{r: 0 for r in C.RESOURCE_KEYS if r != "gems"}, gems=5)
        self.clock.now += 3600
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(k["resources"]["wood"], 100)
        # المرحلة 2.2: المزرعة 120 ناقص أكل الجيش (20 مشاة + 10 حراس = 30) والسكان (50 × 0.2 = 10)
        self.assertEqual(k["resources"]["food"], 120 - 30 - 10)
        self.assertEqual(k["resources"]["stone"], 10)
        self.assertEqual(k["resources"]["gems"], 5)
        self.assertEqual(k["rates"]["wood"], 100)
        self.clock.now += 3600 * 24 * 30                                                    # شهر غايب
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(k["resources"]["wood"], C.STORAGE_BASE)
        self.assertEqual(k["storage"], C.STORAGE_BASE)
        # تطوير المنشرة يخلص بالنص: الساعة الأولى بإنتاج المستوى 1 وبعدها بالمستوى 2
        await self.set_level("castle", 2)
        await self.set_res(wood=500, gold=500, stone=500)
        await self.up("sawmill")
        wood0 = (await self.res())["wood"]
        secs = E.build_seconds("sawmill", 2)
        self.clock.now += secs + 3600
        k = (await self.svc.state(A["id"]))["kingdom"]
        expect = wood0 + 100 * secs / 3600 + E.building_output("sawmill", 2)["wood"]
        self.assertEqual(k["resources"]["wood"], int(expect))

    async def test_clock_going_back_never_finishes_or_produces(self):
        await self.up("castle")
        res = await self.res()
        self.clock.now -= 86400
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(len(k["queue"]), 1)
        self.assertEqual(await self.res(), res)


# ═══════════════════════════ الـAPI ═══════════════════════════
class BuildingApiTests(ServiceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch.object(kingdom_web, "KINGDOM", self.svc))
        self.enterContext(patch.object(kingdom_web, "LIMITS", kingdom_web._limits()))
        self.enterContext(patch("zina.config.BOT_TOKEN", TOKEN))
        app = aioweb.Application()
        kingdom_web.setup(app)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        await self.make()

    async def asyncTearDown(self):
        await self.client.close()
        await super().asyncTearDown()

    async def call(self, action, body=None, user=A, init=None):
        resp = await self.client.post(f"/zk/api/{action}", data=json.dumps(body or {}), headers={
            "X-Init-Data": init if init is not None else init_data(user), "Content-Type": "application/json"})
        return resp.status, await resp.json()

    async def test_building_and_upgrade_endpoints(self):
        status, got = await self.call("building", {"kind": "castle"})
        self.assertEqual(status, 200)
        self.assertTrue(got["building"]["can_upgrade"])
        status, got = await self.call("building", {"kind": "farm"})
        self.assertEqual(got["building"]["problem"], {"reason": "need_castle", "level": 2})
        self.assertEqual(await self.call("upgrade", {"rid": "api-up-000001", "kind": "farm"}),
                         (400, {"ok": False, "reason": "need_castle", "level": 2}))
        status, up = await self.call("upgrade", {"rid": "api-up-000002", "kind": "castle"})
        self.assertEqual((status, up["started"]["target"]), (200, 2))
        self.assertEqual(await self.call("upgrade", {"rid": "api-up-000002", "kind": "castle"}), (200, up))
        self.assertEqual((await self.call("upgrade", {"rid": "api-up-000003", "kind": "mine"}))[1],
                         {"ok": False, "reason": "queue_full", "slots": 1})
        _, me = await self.call("me")
        self.assertEqual(me["kingdom"]["queue"][0]["kind"], "castle")
        self.assertEqual((await self.call("building", {"kind": "nope"}))[1]["reason"], "bad_request")
        self.assertEqual((await self.call("building", {"kind": "castle"}, user=B))[1]["reason"], "no_kingdom")

    async def test_not_enough_reports_missing(self):
        await self.svc.store.run("UPDATE zk_kingdoms SET wood=10")
        status, got = await self.call("upgrade", {"rid": "api-poor-0001", "kind": "castle"})
        self.assertEqual(status, 400)
        self.assertEqual(got["reason"], "no_resources")
        self.assertEqual(got["missing"]["wood"], E.cost("castle", 2)["wood"] - 10)

    async def test_auth_and_write_limit(self):
        self.assertEqual((await self.call("upgrade", {"rid": "x" * 12, "kind": "castle"}, init=""))[0], 401)
        self.assertEqual((await self.call("building", {"kind": "castle"}, init=init_data(A, token="1:BAD")))[0], 401)
        codes = [(await self.call("upgrade", {"rid": f"spam-{i:08d}", "kind": "castle"}))[0]
                 for i in range(C.API_WRITES_PER_MIN_USER + 3)]
        self.assertIn(429, codes)


# ═══════════════════════════ الواجهة ═══════════════════════════
class BuildingUiStaticTests(unittest.TestCase):
    js = APP_JS.read_text(encoding="utf-8")

    def test_tap_handler_is_wired(self):
        self.assertIn('$("buildings").onclick', self.js)
        self.assertIn('closest(".bld[data-kind]")', self.js)
        self.assertIn('data-kind="${m.key}"', self.js)
        self.assertIn('api("building", { kind })', self.js)
        self.assertIn('api("upgrade", { rid: id, kind: b.kind })', self.js)
        self.assertIn("تأكيد الترقية", self.js)
        self.assertIn("S.cat.buildings.map", self.js)                   # كل المباني الـ11، مو اللي عنده بس

    def test_every_server_reason_has_a_message(self):
        reasons = set(re.findall(r'KingdomError\("([a-z_]+)"', (ROOT / "zina/kingdom/service.py").read_text(encoding="utf-8")))
        reasons |= {"need_castle", "in_progress", "queue_full", "no_resources", "max_level"}
        block = self.js[self.js.index("const REASONS"):self.js.index("const TIPS")]
        for r in reasons:
            self.assertRegex(block, rf"\b{r}:", r)

    @unittest.skipUnless(shutil.which("node"), "node غير موجود")
    def test_js_syntax(self):
        import subprocess
        for f in (APP_JS, DRIVER):
            done = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)


class BuildingUiClickTests(ServiceCase):
    """يفتح index.html + app.js الحقيقية (jsdom) ويضغط المباني فعلياً ضد سيرفر اختبار بقاعدة مؤقتة."""

    async def asyncSetUp(self):
        self.jsdom = jsdom_dir()
        if not (shutil.which("node") and self.jsdom):
            if os.environ.get("ZK_REQUIRE_UI") == "1":
                self.fail("ZK_REQUIRE_UI=1 بس node/jsdom مو موجودين")
            self.skipTest("node/jsdom غير موجودين")
        await super().asyncSetUp()
        self.enterContext(patch.object(kingdom_web, "KINGDOM", self.svc))
        self.enterContext(patch.object(kingdom_web, "LIMITS", kingdom_web._limits()))
        self.enterContext(patch("zina.config.BOT_TOKEN", TOKEN))
        await self.start()
        self.k = (await self.make())["kingdom"]

    async def start(self):
        app = aioweb.Application()
        kingdom_web.setup(app)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()

    async def asyncTearDown(self):
        await self.server.close()
        await super().asyncTearDown()

    async def drive(self, scenario):
        env = {**os.environ, "ZK_URL": str(self.server.make_url("/zk/")), "ZK_INIT": init_data(A),
               "JSDOM_DIR": self.jsdom, "ZK_SCENARIO": scenario}
        proc = await asyncio.create_subprocess_exec("node", str(DRIVER), env=env, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 90)
        data = json.loads(out.decode() or "{}")
        self.assertTrue(data.get("ok"), (data.get("fatal"), data.get("errors"), err.decode()[-2000:]))
        return data

    async def test_tap_every_building_upgrade_and_reopen(self):
        names = {key: name for key, _e, name, _d in C.BUILDINGS}
        ui = await self.drive("main")
        # كل المباني الـ11 ظاهرة وتنضغط (حتى اللي ما انبنت)
        self.assertEqual([c["kind"] for c in ui["cards"]], list(C.BUILDING_KEYS))
        self.assertTrue(all(c["tappable"] for c in ui["cards"]))
        tags = {c["kind"]: c["tag"] for c in ui["cards"]}
        self.assertEqual(tags["castle"], "المستوى 1")
        self.assertEqual(tags["mine"], "غير مبني")
        self.assertEqual(tags["workshop"], "🔒 قلعة 5")
        # كل ضغطة تفتح نافذة المبنى نفسه: الاسم، المستوى/الحالة، الوظيفة، الإنتاج، التكلفة، والزر أو سبب المنع
        for kind, sheet in ui["sheets"].items():
            self.assertEqual(sheet["name"], names[kind], kind)
            self.assertIn(C.BUILDING_RULES[kind]["role"], sheet["text"], kind)
            self.assertIn("الإنتاج الحين", sheet["text"], kind)
            self.assertIn("التكلفة", sheet["text"], kind)
            self.assertEqual(sheet["costRows"], len(C.BUILDING_RULES[kind]["cost"]) + 1, kind)   # + الوقت
            self.assertTrue(sheet["up"] or (sheet["why"] and sheet["disabled"]), kind)
        self.assertIn("المستوى 1 من 20", ui["sheets"]["castle"]["text"])
        self.assertIn("+120/ساعة", ui["sheets"]["farm"]["text"])
        self.assertEqual(ui["sheets"]["castle"]["up"], "⬆️ تطوير للمستوى 2")
        self.assertEqual(ui["sheets"]["mine"]["up"], "🔨 بناء")
        self.assertEqual(ui["sheets"]["farm"]["why"], "🏰 تحتاج القلعة مستوى 2 أول")
        self.assertEqual(ui["sheets"]["workshop"]["why"], "🏰 تحتاج القلعة مستوى 5 أول")
        # التأكيد يعرض التكلفة قبل الخصم، و«رجوع» ما يخصم
        price = E.cost("castle", 2)
        self.assertIn("متأكد", ui["confirmText"])
        for amount in price.values():
            self.assertIn(f"{amount:,}", ui["confirmText"])
        self.assertEqual(ui["afterCancel"], ui["resources"])
        # بعد التأكيد: انخصمت بالواجهة وبالقاعدة، والبطاقة فيها العد التنازلي
        self.assertIn("بدأ التطوير", ui["toast"])
        self.assertIn("يتطوّر للمستوى 2", ui["sheetAfter"])
        wood_before = int(ui["resources"][C.RESOURCE_KEYS.index("wood")].replace(",", ""))
        wood_after = int(ui["resourcesAfter"][C.RESOURCE_KEYS.index("wood")].replace(",", ""))
        self.assertEqual(wood_before - wood_after, price["wood"])
        self.assertIn("⏳ تطوير → 2", ui["castleCard"])
        row = await self.svc.store.one("SELECT kind, target FROM zk_builds WHERE kingdom=?", (self.k["id"],))
        self.assertEqual(tuple(row), ("castle", 2))

        # «إعادة فتح اللعبة» بعد ما خلص الوقت والبوت انعاد تشغيله: الواجهة تعرض المستوى الجديد من القاعدة
        await self.server.close()
        await self.svc.close()
        self.clock.now += E.build_seconds("castle", 2) + 7200
        self.svc = Service(Store(self.path))
        self.svc.clock = self.clock
        with patch("zina.kingdom.service.secrets.randbelow", return_value=SEED):
            await self.svc.open()
        self.enterContext(patch.object(kingdom_web, "KINGDOM", self.svc))
        await self.start()
        ui = await self.drive("after")
        tags = {c["kind"]: c["tag"] for c in ui["cards"]}
        self.assertEqual(tags["castle"], "المستوى 2")
        self.assertIn("المستوى 2 من 20", ui["sheets"]["castle"]["text"])
        self.assertIsNotNone(ui["sheets"]["farm"]["up"])                       # القلعة 2 ← المزرعة صار ينفع تتطور
        self.assertEqual(tags["market"], "غير مبني")                           # انفتح السوق
        # رفض السيرفر وقت التأكيد (جهاز ثاني شغّل العمّال): رسالة واضحة والنافذة تتحدث، وما انخصم شي زيادة
        self.assertTrue(ui["otherDevice"])
        self.assertEqual(ui["refusal"], "❌ كل عمّال البناء مشغولين 👷 انتظر يخلص التطوير الحالي")
        self.assertIn("مشغولين", ui["refusalSheet"]["why"])
        self.assertFalse(ui["refusalSheet"]["confirm"])
        builds = await self.svc.store.all("SELECT kind FROM zk_builds WHERE kingdom=?", (self.k["id"],))
        self.assertEqual([r[0] for r in builds], ["sawmill"])


if __name__ == "__main__":
    unittest.main()
