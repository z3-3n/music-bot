"""ZEENA KINGDOM v2 — المرحلة 1 (منطق السيرفر): الإنشاء، القرية، الجمع، البناء، التطوير، الإلغاء، التسريع،
العوائق، منع التكرار (rid)، الساعة، والحفظ بعد إعادة التشغيل. كل شي ضد قاعدة SQLite حقيقية بمجلد مؤقت."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from zina.kingdom import config as C
from zina.kingdom.service import KingdomError, Service, fits
from zina.kingdom.store import MIGRATIONS, Store

A = {"id": 701, "first_name": "علي"}
B = {"id": 702, "first_name": "سارة"}


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.clock = Clock()
        self.svc = await self.fresh()
        self.n = 0

    async def fresh(self):
        svc = Service(Store(self.dir / "kingdom_v2.sqlite3"), legacy_dir=self.dir)
        svc.clock = self.clock
        await svc.open()
        return svc

    async def asyncTearDown(self):
        await self.svc.close()
        self.tmp.cleanup()

    def rid(self):
        self.n += 1
        return f"test-rid-{self.n:04d}"

    async def make(self, user=A, name="مملكة النور"):
        return await self.svc.create(user, {"rid": self.rid(), "name": name})

    async def do(self, action, user=A, **body):
        return await getattr(self.svc, action)(user, {"rid": self.rid(), **body})

    async def reason(self, coro):
        with self.assertRaises(KingdomError) as ctx:
            await coro
        return ctx.exception

    async def give(self, kid, **res):
        """(للاختبار) يحط موارد مباشرة بالقاعدة."""
        for key, value in res.items():
            await self.svc.store.run(f"UPDATE zk2_kingdoms SET {key}=? WHERE id=?", (value, kid))

    def first(self, k, kind):
        return next(b for b in k["buildings"] if b["kind"] == kind)

    def spot(self, k, kind):
        rows = [{"id": b["id"], "kind": b["kind"], "x": b["x"], "y": b["y"]} for b in k["buildings"]]
        for y in range(C.GRID):
            for x in range(C.GRID):
                if fits(rows, kind, x, y):
                    return x, y
        self.fail("ما فيه مكان")


class CatalogTests(unittest.TestCase):
    def test_numbers_are_consistent(self):
        self.assertEqual(C.check_catalog(), [])
        self.assertEqual(C.GAME_NAME, "مملكة زينا")
        self.assertEqual(C.GAME_NAME_EN, "ZEENA KINGDOM")

    def test_start_layout_fits_and_starts_under_cap(self):
        placed = []
        for i, (kind, x, y) in enumerate(C.START_LAYOUT):
            self.assertTrue(fits(placed, kind, x, y), kind)
            placed.append({"id": i, "kind": kind, "x": x, "y": y})
        for res in C.STORED:
            self.assertLess(C.START[res], C.CASTLE_STORAGE[0])

    def test_speedup_price_curve(self):
        self.assertEqual(C.speedup_gems(0), 0)
        self.assertEqual(C.speedup_gems(1), 1)
        self.assertEqual(C.speedup_gems(60), 1)
        self.assertEqual(C.speedup_gems(3600), 20)
        self.assertEqual(C.speedup_gems(86400), 260)
        prices = [C.speedup_gems(s) for s in range(1, 700000, 997)]
        self.assertEqual(prices, sorted(prices))

    def test_no_half_done_combat_or_shop(self):
        """الشرط 6: الجيش (المرحلة 2) والهجوم والدفاع (المرحلة 3) شغالين كاملين — وما فيه متجر/VIP/دفع/سوق
        (المرحلة 6) لين تنبني كاملة."""
        for kind in ("barracks", "army_camp", "laboratory", "cannon", "archer_tower", "sand_trap"):
            self.assertNotIn("soon", C.BUILDINGS[kind], kind)
        for action in ("attack", "find_opponent", "replay", "battles"):
            self.assertTrue(hasattr(Service, action), action)
        for action in ("buy", "shop", "vip", "pay", "trade", "market", "stars"):
            self.assertFalse(hasattr(Service, action), action)


class CreateTests(Case):
    async def test_new_player_creates_a_kingdom_with_a_starting_village(self):
        me = await self.svc.login(A)
        self.assertIsNone(me["kingdom"])
        res = await self.make()
        k = res["kingdom"]
        self.assertEqual(k["name"], "مملكة النور")
        self.assertEqual(k["castle"], 1)
        self.assertEqual(k["res"], C.START)
        self.assertEqual(k["cap"], {"gold": 1000, "elixir": 1000})
        self.assertEqual(k["builders"], {"total": 2, "busy": 0, "free": 2})
        kinds = [b["kind"] for b in k["buildings"]]
        self.assertEqual(kinds[:5], [kind for kind, _x, _y in C.START_LAYOUT])
        self.assertEqual(sum(1 for x in kinds if x in C.OBSTACLES), sum(n for _k, n in C.START_OBSTACLES))
        # ما فيه شي متداخل، وكل شي داخل الأرض
        rows = []
        for b in k["buildings"]:
            self.assertTrue(fits(rows, b["kind"], b["x"], b["y"]), b)
            rows.append(b)
        again = await self.svc.login(A)
        self.assertEqual(again["kingdom"]["id"], k["id"])

    async def test_one_kingdom_per_player_and_unique_names(self):
        await self.make()
        self.assertEqual((await self.reason(self.make(name="ثانية"))).reason, "has_kingdom")
        self.assertEqual((await self.reason(self.make(B, "مملكه النور"))).reason, "name_taken")   # (ة/ه نفس الاسم)
        self.assertEqual((await self.reason(self.make(B, "زينا"))).reason, "name_reserved")
        self.assertEqual((await self.svc.check_name("مملكة النور"))["reason"], "name_taken")
        self.assertTrue((await self.svc.check_name("مملكة جديدة"))["available"])

    async def test_obstacles_avoid_the_center(self):
        k = (await self.make())["kingdom"]
        for b in k["buildings"]:
            if b["kind"] in C.OBSTACLES:
                cx, cy = b["x"] + C.size_of(b["kind"]) / 2, b["y"] + C.size_of(b["kind"]) / 2
                self.assertGreaterEqual(((cx - 16) ** 2 + (cy - 16) ** 2) ** 0.5, C.OBSTACLE_CLEAR_RADIUS)

    async def test_concurrent_creates_make_one_kingdom(self):
        results = await asyncio.gather(*(self.svc.create(A, {"rid": f"same-time-{i:03d}", "name": f"مملكة {i}أ"})
                                         for i in range(5)), return_exceptions=True)
        ok = [r for r in results if isinstance(r, dict)]
        self.assertEqual(len(ok), 1)
        self.assertTrue(all(isinstance(r, KingdomError) and r.reason == "has_kingdom" for r in results if r not in ok))
        self.assertEqual((await self.svc.store.one("SELECT COUNT(*) FROM zk2_kingdoms"))[0], 1)


class ResourceTests(Case):
    async def test_production_collect_and_caps(self):
        k = (await self.make())["kingdom"]
        mine = self.first(k, "gold_mine")
        rate = C.level_info("gold_mine", 1)["rate"]
        self.assertEqual((await self.reason(self.do("collect", id=mine["id"]))).reason, "nothing")
        self.clock.now += 3600
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(self.first(k, "gold_mine")["stored"], rate)
        res = await self.do("collect", id=mine["id"])
        self.assertEqual(res["amount"], rate)
        self.assertEqual(res["from"], {str(mine["id"]): rate})
        self.assertEqual(res["kingdom"]["res"]["gold"], C.START["gold"] + rate)
        self.assertEqual(self.first(res["kingdom"], "gold_mine")["stored"], 0)
        # المنجم يوقف عند سعته
        self.clock.now += 100 * 3600
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(self.first(k, "gold_mine")["stored"], C.level_info("gold_mine", 1)["capacity"])
        # المخزن يمتلي ← الباقي يبقى بالمنجم (ما يضيع)
        res = await self.do("collect", id=mine["id"])
        self.assertEqual(res["kingdom"]["res"]["gold"], 1000)
        self.assertTrue(res["full"])
        left = self.first(res["kingdom"], "gold_mine")["stored"]
        self.assertEqual(left, C.level_info("gold_mine", 1)["capacity"] - (1000 - C.START["gold"] - rate))
        self.assertEqual((await self.reason(self.do("collect", id=mine["id"]))).reason, "storage_full")

    async def test_ledger_matches_balances(self):
        k = (await self.make())["kingdom"]
        self.clock.now += 7200
        await self.do("collect", id=self.first(k, "gold_mine")["id"])
        x, y = self.spot(k, "gold_storage")
        await self.do("build", kind="gold_storage", x=x, y=y)
        k = (await self.svc.state(A["id"]))["kingdom"]
        for res in C.RESOURCE_KEYS:
            total = (await self.svc.store.one("SELECT COALESCE(SUM(delta),0) FROM zk2_ledger WHERE kingdom=? AND res=?",
                                              (k["id"], res)))[0]
            self.assertEqual(total, k["res"][res], res)

    async def test_clock_going_back_does_not_reverse_production(self):
        await self.make()
        self.clock.now += 3600
        before = self.first((await self.svc.state(A["id"]))["kingdom"], "gold_mine")["stored"]
        self.clock.now -= 1800                              # ساعة السيرفر رجعت لورا
        after = self.first((await self.svc.state(A["id"]))["kingdom"], "gold_mine")["stored"]
        self.assertEqual(after, before)


class BuildTests(Case):
    async def test_build_timer_completes_and_raises_cap(self):
        k = (await self.make())["kingdom"]
        x, y = self.spot(k, "gold_storage")
        res = await self.do("build", kind="gold_storage", x=x, y=y)
        b = next(b for b in res["kingdom"]["buildings"] if b["id"] == res["id"])
        self.assertEqual((b["level"], b["job"]), (0, "build"))
        self.assertEqual(b["end"] - b["start"], C.level_info("gold_storage", 1)["time"])
        self.assertEqual(res["kingdom"]["res"]["elixir"], C.START["elixir"] - 300)
        self.assertEqual(res["kingdom"]["builders"]["busy"], 1)
        self.assertEqual(res["kingdom"]["cap"]["gold"], 1000)          # (ما يحسب قبل ما يكمل)
        self.clock.now += C.level_info("gold_storage", 1)["time"]
        st = await self.svc.state(A["id"])
        self.assertEqual(st["done"], [{"id": res["id"], "kind": "gold_storage", "job": "build", "level": 1}])
        self.assertEqual(st["kingdom"]["cap"]["gold"], 1000 + C.level_info("gold_storage", 1)["storage"])
        self.assertEqual(st["kingdom"]["builders"]["busy"], 0)

    async def test_server_enforces_rules(self):
        k = (await self.make())["kingdom"]
        x, y = self.spot(k, "gold_storage")
        castle = self.first(k, "castle")
        r = lambda coro: self.reason(coro)  # noqa: E731
        self.assertEqual((await r(self.do("build", kind="castle", x=x, y=y))).reason, "unknown_kind")
        self.assertEqual((await r(self.do("build", kind="dragon", x=x, y=y))).reason, "unknown_kind")
        self.assertEqual((await r(self.do("build", kind="gold_storage", x=castle["x"], y=castle["y"]))).reason, "blocked")
        self.assertEqual((await r(self.do("build", kind="gold_storage", x=31, y=31))).reason, "blocked")
        self.assertEqual((await r(self.do("build", kind="gold_storage", x=-1, y=0))).reason, "blocked")
        for bad in ("3", 3.0, True, None):
            self.assertEqual((await r(self.do("build", kind="gold_storage", x=bad, y=y))).reason, "bad_request")
        err = await r(self.do("build", kind="wall", x=x, y=y))
        self.assertEqual((err.reason, err.extra), ("locked", {"castle": 2}))
        err = await r(self.do("build", kind="laboratory", x=x, y=y))
        self.assertEqual((err.reason, err.extra), ("locked", {"castle": 3}))
        await self.do("build", kind="gold_storage", x=x, y=y)
        err = await r(self.do("build", kind="gold_storage", x=0, y=0))
        self.assertEqual((err.reason, err.extra), ("max_count", {"castle": 3}))
        self.assertEqual((await r(self.svc.build(A, {"kind": "barracks", "x": 0, "y": 0}))).reason, "bad_request")
        self.assertEqual((await r(self.svc.build(A, {"rid": "x", "kind": "barracks", "x": 0, "y": 0}))).reason,
                         "bad_request")

    async def test_not_enough_and_builders(self):
        k = (await self.make())["kingdom"]
        await self.give(k["id"], gold=100, elixir=5000)
        err = await self.reason(self.do("build", kind="cannon", x=0, y=0))
        self.assertEqual((err.reason, err.extra), ("not_enough", {"res": "gold", "need": 150}))
        x, y = self.spot(k, "barracks")
        await self.do("build", kind="barracks", x=x, y=y)
        k = (await self.svc.state(A["id"]))["kingdom"]
        x, y = self.spot(k, "gold_storage")
        await self.do("build", kind="gold_storage", x=x, y=y)
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(k["builders"], {"total": 2, "busy": 2, "free": 0})
        x, y = self.spot(k, "army_camp")
        self.assertEqual((await self.reason(self.do("build", kind="army_camp", x=x, y=y))).reason, "no_builder")
        # كوخ ثالث بالجواهر (فوري)
        await self.give(k["id"], gems=600)
        x, y = self.spot(k, "builder_hut")
        res = await self.do("build", kind="builder_hut", x=x, y=y)
        self.assertEqual(res["kingdom"]["res"]["gems"], 100)
        self.assertEqual(res["kingdom"]["builders"], {"total": 3, "busy": 2, "free": 1})
        x, y = self.spot(res["kingdom"], "builder_hut")
        err = await self.reason(self.do("build", kind="builder_hut", x=x, y=y))
        self.assertEqual((err.reason, err.extra["res"]), ("not_enough", "gems"))

    async def test_move_and_rotate(self):
        k = (await self.make())["kingdom"]
        mine = self.first(k, "gold_mine")
        x, y = self.spot(k, "gold_mine")
        res = await self.do("move", id=mine["id"], x=x, y=y, rot=1)
        moved = self.first(res["kingdom"], "gold_mine")
        self.assertEqual((moved["x"], moved["y"], moved["rot"]), (x, y, 1))
        castle = self.first(k, "castle")
        self.assertEqual((await self.reason(self.do("move", id=mine["id"], x=castle["x"], y=castle["y"]))).reason,
                         "blocked")
        rock = self.first(k, "rock")
        self.assertEqual((await self.reason(self.do("move", id=rock["id"], x=0, y=0))).reason, "not_movable")
        self.assertEqual((await self.reason(self.do("move", id=mine["id"], x=x, y=y, rot=2))).reason, "bad_request")
        self.assertEqual((await self.reason(self.do("move", id=99999, x=0, y=0))).reason, "not_found")
        self.assertEqual((await self.reason(self.do("move", B, id=mine["id"], x=0, y=0))).reason, "no_kingdom")

    async def test_cannot_touch_another_players_building(self):
        ka = (await self.make())["kingdom"]
        await self.make(B, "مملكة سارة")
        mine = self.first(ka, "gold_mine")
        self.assertEqual((await self.reason(self.do("move", B, id=mine["id"], x=0, y=0))).reason, "not_found")
        self.assertEqual((await self.reason(self.do("upgrade", B, id=mine["id"]))).reason, "not_found")


class UpgradeTests(Case):
    async def test_castle_upgrade_unlocks_walls(self):
        k = (await self.make())["kingdom"]
        castle = self.first(k, "castle")
        err = await self.reason(self.do("upgrade", id=castle["id"]))
        self.assertEqual((err.reason, err.extra), ("not_enough", {"res": "gold", "need": 500}))
        await self.give(k["id"], gold=1000)
        res = await self.do("upgrade", id=castle["id"])
        self.assertEqual(self.first(res["kingdom"], "castle")["job"], "upgrade")
        self.assertEqual(res["kingdom"]["castle"], 1)
        self.assertEqual((await self.reason(self.do("upgrade", id=castle["id"]))).reason, "busy")
        self.clock.now += 60
        st = await self.svc.state(A["id"])
        self.assertEqual(st["kingdom"]["castle"], 2)
        self.assertEqual(st["kingdom"]["cap"], {"gold": 2500, "elixir": 2500})
        # الأسوار فورية وتتصل
        await self.give(k["id"], gold=500)
        x, y = self.spot(st["kingdom"], "wall")
        res = await self.do("build", kind="wall", x=x, y=y)
        wall = next(b for b in res["kingdom"]["buildings"] if b["id"] == res["id"])
        self.assertEqual((wall["level"], wall.get("job")), (1, None))
        self.assertEqual(res["kingdom"]["builders"]["busy"], 0)

    async def test_castle_gate_on_building_levels(self):
        k = (await self.make())["kingdom"]
        await self.give(k["id"], gold=1000, elixir=1000)
        mine = self.first(k, "gold_mine")
        await self.do("upgrade", id=mine["id"])                       # مستوى 2 (قلعة 1)
        self.clock.now += 60
        err = await self.reason(self.do("upgrade", id=mine["id"]))  # مستوى 3 يبي قلعة 2
        self.assertEqual((err.reason, err.extra), ("castle_required", {"castle": 2}))

    async def test_production_pauses_during_upgrade_and_keeps_what_was_made(self):
        k = (await self.make())["kingdom"]
        mine = self.first(k, "gold_mine")
        self.clock.now += 1800
        made = C.level_info("gold_mine", 1)["rate"] // 2
        await self.do("upgrade", id=mine["id"])
        self.clock.now += 30                                           # أثناء التطوير (60 ث)
        b = self.first((await self.svc.state(A["id"]))["kingdom"], "gold_mine")
        self.assertEqual((b["stored"], b["rate"]), (made, 0))
        res = await self.do("collect", id=mine["id"])                  # يقدر يجمع اللي فيه وقت التطوير
        self.assertEqual(res["amount"], made)
        self.clock.now += 30 + 3600
        b = self.first((await self.svc.state(A["id"]))["kingdom"], "gold_mine")
        self.assertEqual(b["level"], 2)
        self.assertEqual(b["stored"], C.level_info("gold_mine", 2)["rate"])

    async def test_cancel_refunds_half_capped_by_storage(self):
        k = (await self.make())["kingdom"]
        x, y = self.spot(k, "gold_storage")
        res = await self.do("build", kind="gold_storage", x=x, y=y)
        back = await self.do("cancel", id=res["id"])
        self.assertEqual(back["refund"], {"elixir": 150})
        self.assertEqual(back["kingdom"]["res"]["elixir"], C.START["elixir"] - 300 + 150)
        self.assertFalse(any(b["id"] == res["id"] for b in back["kingdom"]["buildings"]))
        self.assertEqual((await self.reason(self.do("cancel", id=self.first(k, "castle")["id"]))).reason, "not_busy")
        # استرجاع فوق السعة يتوقف عند الحد
        await self.give(k["id"], gold=1000)
        castle = self.first(k, "castle")
        await self.do("upgrade", id=castle["id"])
        await self.give(k["id"], gold=900)
        back = await self.do("cancel", id=castle["id"])
        self.assertEqual(back["refund"], {"gold": 100})
        self.assertEqual(back["kingdom"]["res"]["gold"], 1000)
        self.assertEqual(self.first(back["kingdom"], "castle")["level"], 1)


class SpeedupAndObstacleTests(Case):
    async def test_speedup_finishes_now_and_price_is_checked(self):
        k = (await self.make())["kingdom"]
        await self.give(k["id"], gold=1000)
        castle = self.first(k, "castle")
        await self.do("upgrade", id=castle["id"])
        err = await self.reason(self.do("speedup", id=castle["id"], max_gems=0))
        self.assertEqual((err.reason, err.extra), ("price_changed", {"gems": 1}))
        res = await self.do("speedup", id=castle["id"], max_gems=1)
        self.assertEqual(res["gems"], 1)
        self.assertEqual(res["done"], [{"id": castle["id"], "kind": "castle", "job": "upgrade", "level": 2}])
        self.assertEqual(res["kingdom"]["castle"], 2)
        self.assertEqual(res["kingdom"]["res"]["gems"], C.START["gems"] - 1)
        self.assertEqual((await self.reason(self.do("speedup", id=castle["id"]))).reason, "not_busy")

    async def test_clear_obstacle_gives_fixed_gems(self):
        k = (await self.make())["kingdom"]
        bush = self.first(k, "bush")
        res = await self.do("clear", id=bush["id"])
        b = next(b for b in res["kingdom"]["buildings"] if b["id"] == bush["id"])
        self.assertEqual(b["job"], "clear")
        self.assertEqual(res["kingdom"]["res"]["elixir"], C.START["elixir"] - 50)
        self.assertEqual((await self.reason(self.do("clear", id=bush["id"]))).reason, "busy")
        self.assertEqual((await self.reason(self.do("clear", id=self.first(k, "castle")["id"]))).reason, "not_found")
        self.clock.now += 5
        st = await self.svc.state(A["id"])
        self.assertEqual(st["done"], [{"id": bush["id"], "kind": "bush", "job": "clear", "gems": 2}])
        self.assertFalse(any(b["id"] == bush["id"] for b in st["kingdom"]["buildings"]))
        self.assertEqual(st["kingdom"]["res"]["gems"], C.START["gems"] + 2)
        events = (await self.svc.events(A["id"]))["events"]
        self.assertEqual([e["kind"] for e in events], ["cleared", "created"])
        self.assertEqual((events[0]["building"], events[0]["gems"]), ("bush", 2))


class IdempotencyAndPersistenceTests(Case):
    async def test_same_rid_twice_runs_once(self):
        k = (await self.make())["kingdom"]
        x, y = self.spot(k, "gold_storage")
        body = {"rid": "double-tap-0001", "kind": "gold_storage", "x": x, "y": y}
        first = await self.svc.build(A, dict(body))
        second = await self.svc.build(A, dict(body))
        self.assertEqual(second["id"], first["id"])
        self.assertTrue(second["replay"])
        self.assertEqual(second["kingdom"]["res"]["elixir"], C.START["elixir"] - 300)
        count = (await self.svc.store.one("SELECT COUNT(*) FROM zk2_buildings WHERE kind='gold_storage'"))[0]
        self.assertEqual(count, 1)
        self.clock.now += 3600
        body = {"rid": "double-tap-0002", "id": self.first(k, "gold_mine")["id"]}
        got = await asyncio.gather(self.svc.collect(A, dict(body)), self.svc.collect(A, dict(body)))
        self.assertEqual(got[0]["amount"], got[1]["amount"])
        self.assertEqual(got[1]["kingdom"]["res"]["gold"], C.START["gold"] + C.level_info("gold_mine", 1)["rate"])

    async def test_failed_action_changes_nothing(self):
        k = (await self.make())["kingdom"]
        before = (await self.svc.state(A["id"]))["kingdom"]
        await self.reason(self.do("build", kind="gold_storage", x=self.first(k, "castle")["x"], y=14))
        after = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual(after, before)
        self.assertEqual((await self.svc.store.one("SELECT COUNT(*) FROM zk2_ops WHERE action='build'"))[0], 0)

    async def test_timers_and_resources_survive_restart(self):
        k = (await self.make())["kingdom"]
        await self.give(k["id"], gold=1000)
        await self.do("upgrade", id=self.first(k, "castle")["id"])
        x, y = self.spot(k, "gold_storage")
        await self.do("build", kind="gold_storage", x=x, y=y)
        await self.svc.close()                                   # البوت طفى
        self.clock.now += 2 * 3600                               # ورجع بعد ساعتين
        self.svc = await self.fresh()
        st = await self.svc.login(A)
        self.assertEqual(st["kingdom"]["castle"], 2)
        self.assertEqual(sorted(d["kind"] for d in st["done"]), ["castle", "gold_storage"])
        self.assertEqual(self.first(st["kingdom"], "gold_mine")["stored"], 2 * C.level_info("gold_mine", 1)["rate"])
        self.assertEqual(st["kingdom"]["res"]["gold"], 0)
        again = await self.svc.state(A["id"])
        self.assertEqual(again["done"], [])                       # ما يكمل مرتين

    async def test_schema_is_versioned_and_reopen_is_idempotent(self):
        await self.make()
        self.assertEqual(await self.svc.store.schema_version(), MIGRATIONS[-1][0])
        await self.svc.close()
        self.svc = await self.fresh()
        self.assertEqual(await self.svc.store.schema_version(), MIGRATIONS[-1][0])
        tables = {r[0] for r in await self.svc.store.all("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in ("zk2_players", "zk2_kingdoms", "zk2_buildings", "zk2_ledger", "zk2_events", "zk2_requests",
                     "zk2_ops", "zk2_inventory", "zk2_payments"):
            self.assertIn(name, tables)

    async def test_banned_player_is_blocked(self):
        await self.svc.login(A)
        await self.make()
        await self.svc.store.run("UPDATE zk2_players SET banned=1, ban_reason='غش' WHERE uid=?", (A["id"],))
        err = await self.reason(self.svc.login(A))
        self.assertEqual((err.reason, err.extra), ("banned", {"note": "غش"}))
        self.assertEqual((await self.reason(self.svc.ensure_allowed(A["id"]))).reason, "banned")


if __name__ == "__main__":
    unittest.main()
