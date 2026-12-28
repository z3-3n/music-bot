"""ZEENA KINGDOM — تطوير خريطة العالم (مع الحفاظ على نظامها):

- قلعة حقيقية لكل مملكة بدل الدائرة، شكلها يكبر مع مستوى القلعة (5 أطوار)، وعلم بلون المملكة وشعارها.
- حدود الأراضي تكبر من القلعة 5 (3×3 ← 5×5) بدون ما تتداخل أبداً.
- 🛡️ على المحمية (مبتدئ/درع)، و«👑» على مملكتي.
- الضغط على القلعة ← نافذة: رسم القلعة، القوة (جيش/مباني)، مقارنة بجيشك، وإمكانية الهجوم وسبب المنع مع الوقت.
- 3.3: لما تقرّب على مملكتك تتوسّع لمدينة على الأرض (كل مبنى بمستواه، عمّال وجنود يتحركون)، والضغط على المبنى يفتح نافذته.
"""
from __future__ import annotations

import unittest

import test_kingdom_buildings as TB
from test_kingdom_army import FixedLuck
from test_kingdom_phase1 import A, B, ServiceCase
from zina.kingdom import config as C
from zina.kingdom import world
from zina.kingdom.service import Service


class TerritoryTests(unittest.TestCase):
    def test_territory_grows_with_the_castle_but_never_overlaps(self):
        self.assertEqual([world.territory_radius(lvl) for lvl in (1, 4, 5, 12, 20)], [1, 1, 2, 2, 2])
        biggest = max(world.territory_radius(lvl) for lvl in range(1, C.MAX_LEVEL + 1))
        self.assertLess(2 * biggest, C.MIN_SPACING)                            # عاصمتين بأقل مسافة ← ما تتلامس


class MapDataTests(ServiceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.k = (await self.make())["kingdom"]
        self.b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0201"))["kingdom"]

    async def test_map_carries_level_radius_and_protection(self):
        m = await self.svc.map_data()
        row = next(k for k in m["kingdoms"] if k["id"] == self.b["id"])
        self.assertEqual((row["l"], row["r"], row["s"]), (1, 1, True))           # محمية (مبتدئ)…
        self.assertNotIn("pu", row)
        self.assertNotIn("_until", row)                                         # …بدون كشف متى تنتهي
        self.clock.now = self.b["protect_until"] + 1                           # انتهت ← الكاش ما يقدم
        row = next(k for k in (await self.svc.map_data())["kingdoms"] if k["id"] == self.b["id"])
        self.assertFalse(row["s"])
        await self.svc.store.run("INSERT INTO zk_builds(kingdom, kind, target, started, finish, paid) VALUES(?,?,?,?,?,?)",
                                 (self.b["id"], "castle", 5, self.clock.now, self.clock.now + 10, "{}"))
        self.clock.now += 11
        await self.svc.state(B["id"])                                         # القلعة صارت 5 ← الخريطة تتحدث
        row = next(k for k in (await self.svc.map_data())["kingdoms"] if k["id"] == self.b["id"])
        self.assertEqual((row["l"], row["r"]), (5, 2))
        self.assertEqual((await self.svc.state(B["id"]))["kingdom"]["radius"], 2)

    async def test_map_refreshes_after_a_battle_shield(self):
        self.svc.rng = FixedLuck()
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")
        await self.svc.store.run("UPDATE zk_units SET count=60 WHERE kingdom=? AND kind='infantry'", (self.k["id"],))
        await self.svc.map_data()                                             # (بالكاش)
        r = (await self.svc.attack(A, {"rid": "map-atk-000001", "target": self.b["id"], "units": {"infantry": 60}}))["report"]
        self.assertTrue(r["shield"])
        row = next(k for k in (await self.svc.map_data())["kingdoms"] if k["id"] == self.b["id"])
        self.assertTrue(row["s"])
        self.clock.now = r["shield_until"]
        row = next(k for k in (await self.svc.map_data())["kingdoms"] if k["id"] == self.b["id"])
        self.assertFalse(row["s"])

    async def test_info_splits_power_without_revealing_units(self):
        info = (await self.svc.public_info(self.b["id"], A["id"]))["info"]
        self.assertEqual(info["army_power"] + info["building_power"], info["power"])
        self.assertEqual(info["army_power"], Service.power({}, C.START_UNITS))
        self.assertEqual(info["castle"], 1)
        self.assertNotIn("protect_until", info)                                # (وقت حماية المبتدئ سر)
        self.assertEqual((info["attack"]["reason"], info["attack"]["until"]), ("target_protected", None))
        self.assertNotIn("units", info)
        self.assertEqual({u["key"]: u["power"] for u in (await self.svc.catalog())["units"]}, C.UNIT_POWER)


class MapUiTests(TB.BuildingUiClickTests):
    test_tap_every_building_upgrade_and_reopen = None                         # (ينفحص بملفه)

    async def near_spot(self):
        """موقع صالح قريب من مملكتي (يطلع بنفس الشاشة)."""
        capitals = [(self.k["x"], self.k["y"])]
        for dx, dy in ((6, 0), (-6, 0), (0, 6), (0, -6), (6, 6), (-6, -6), (6, -6), (-6, 6), (7, 0), (-7, 0), (0, 7), (0, -7)):
            x, y = self.k["x"] + dx, self.k["y"] + dy
            if not world.spawn_problem(self.svc.terrain, x, y, capitals):
                return {"x": x, "y": y}
        self.skipTest("ما فيه موقع قريب صالح بهالخريطة")

    async def test_city_on_the_ground_then_world_castles(self):
        b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0202", **await self.near_spot()))["kingdom"]
        await self.svc.store.run("UPDATE zk_buildings SET level=10 WHERE kingdom=? AND kind='castle'", (b["id"],))
        await self.svc.store.run("UPDATE zk_kingdoms SET level=10 WHERE id=?", (b["id"],))
        self.svc._map_cache = None
        ui = await self.drive("map")
        # ── داخل مدينتي: تبدأ الخريطة مقرّبة، كل المباني الـ11 على الأرض (المبني والفاضي) والناس يتحركون
        self.assertGreaterEqual(ui["startZoom"], 100)
        self.assertEqual(sorted(ui["city"]["kinds"]), sorted(C.BUILDING_KEYS))
        self.assertGreater(ui["city"]["people"], 0)
        self.assertTrue(ui["animated"])
        self.assertTrue(ui["animatedAgain"])
        self.assertTrue(ui["stoppedOffMap"])                                  # برا الخريطة ← ما فيه رسم (يوفّر البطارية)
        self.assertIn("＋ ابنِ", ui["cityDrawn"])                              # المنجم ما انبنى ← أرض فاضية تنبني
        self.assertIn("🔒 قلعة 5", ui["cityDrawn"])                           # ورش الصناعة مقفولة
        names = {key: name for key, _e, name, _d in C.BUILDINGS}
        for kind, text in ui["cityTaps"].items():                              # الضغط على المبنى بالأرض ← نافذته الحقيقية
            self.assertIn(names[kind], text, kind)
        self.assertIn("تنتج الغذاء", ui["cityTaps"]["farm"])
        self.assertIn("بناء", ui["cityTaps"]["mine"])
        self.assertIn("القلعة مستوى 5", ui["cityTaps"]["workshop"])
        self.assertIn("هذي مملكتك", ui["myInfo"])                             # الأرض الفاضية ← معلومات مملكتي
        # ── طلعت للعالم: قلاع وأعلام وأسماء، وما فيه مباني تنضغط
        self.assertEqual(ui["outHits"], 0)
        stages = {c["id"]: c["stage"] for c in ui["castles"]}
        self.assertEqual(stages, {self.k["id"]: 1, b["id"]: 4})                 # القلعة تكبر مع المستوى
        self.assertEqual({c["id"]: c["r"] for c in ui["castles"]}, {self.k["id"]: 1, b["id"]: 2})
        self.assertIn(C.EMBLEMS[0], ui["drawn"])                                # العلم عليه الشعار
        self.assertTrue(any("مملكة القمر" in t and "10" in t and "🛡️" in t for t in ui["drawn"]))
        self.assertTrue(any("👑" in t and "مملكة النور" in t for t in ui["drawn"]))
        self.assertIn("قلعة ملكية", ui["legend"])
        self.assertIn("قلعة كبيرة", ui["otherInfo"])
        self.assertIn("قوة الجيش", ui["otherInfo"])
        self.assertIn("مقارنة بجيشك", ui["otherInfo"])
        self.assertTrue(ui["otherCastleSvg"])
        self.assertIn("حماية المبتدئ", ui["otherAttack"])
        self.assertNotIn("تنتهي بعد", ui["otherAttack"])
        self.assertGreaterEqual(ui["flewIn"], 100)                             # قلعتي من بعيد ← أدخل مدينتي
        self.assertFalse(any("مملكة القمر" in t for t in ui["drawnFar"]))
        self.assertNotIn(C.EMBLEMS[0], ui["drawnFar"])

if __name__ == "__main__":
    unittest.main()
