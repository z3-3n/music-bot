"""ZEENA KINGDOM 3.4 — متجر زينا: بموارد المملكة بس، وكل غرض له أثر حقيقي بالسيرفر.

- السعر يكبر 25% لكل مستوى قلعة، والخصم ذرّي (ما ينخصم مرتين ولا تحت الصفر).
- حد يومي (نافذة 24 ساعة متحركة) + انتظار لراية السلام + خانة وحدة للهجوم ووحدة للدفاع.
- الأسلحة/الدروع تدخل بالمعركة فعلاً، راية السلام درع حقيقي ينشال لو هاجمت، التسريع ينقّص وقت البناء/التدريب،
  المرتزقة ينضمون للجيش، والصناديق تحترم المخزن.
- ما يلمس بنك زينا ولا النقاط (المتجر ما يستورد إلا ملفات المملكة).
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

import test_kingdom_buildings as TB
from test_kingdom_army import Base, FixedLuck
from test_kingdom_phase1 import A, B
from unittest.mock import patch

from zina.kingdom import army as AR
from zina.kingdom import config as C
from zina.kingdom import store as store_mod
from zina.kingdom.service import KingdomError, Service
from zina.kingdom.store import Store

D = {"id": 404, "first_name": "دانة"}


class ShopRulesTests(unittest.TestCase):
    def test_every_item_is_complete_and_has_a_real_effect(self):
        groups = {key for key, _n in C.SHOP_GROUPS}
        for key, rule in C.SHOP.items():
            self.assertIn(rule["group"], groups, key)
            self.assertTrue(rule["cost"] and all(r in C.RESOURCE_KEYS and r != "gems" for r in rule["cost"]), key)
            self.assertGreaterEqual(rule["per_day"], 1)
            effect = [bool(rule.get("boost")), key == "peace", key in ("builders", "drill"), bool(rule.get("units")),
                      bool(rule.get("give"))]
            self.assertEqual(sum(effect), 1, key)                              # أثر واحد واضح لكل غرض

    def test_price_grows_with_the_castle_but_crates_stay_fixed(self):
        self.assertEqual(Service.shop_price("blades", 1), {"gold": 300, "iron": 80})
        self.assertEqual(Service.shop_price("blades", 5), {"gold": 600, "iron": 160})
        self.assertEqual(Service.shop_price("wood", 9), {"gold": 250})

    def test_boosts_change_the_battle_numbers(self):
        plain = AR.battle({"infantry": 50}, {}, False, {"guard": 30}, {}, False, 1.0)
        boosted = AR.battle({"infantry": 50}, {}, False, {"guard": 30}, {}, False, 1.0, 0.2, 0.15)
        self.assertAlmostEqual(boosted["attack"], round(plain["attack"] * 1.2, 1), places=0)
        self.assertAlmostEqual(boosted["defense"], round(plain["defense"] * 1.15, 1), places=0)

    def test_shop_never_touches_the_zeena_bank(self):
        tree = ast.parse(Path("zina/kingdom/service.py").read_text(encoding="utf-8"))
        mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertFalse({m for m in mods if "bank" in m or "tops" in m or m.startswith("zina.db")})


class ShopServiceTests(Base):
    async def buy(self, item, rid=None, user=A):
        return await self.svc.buy(user, {"rid": rid or self.rid(), "item": item})

    async def why(self, item, user=A):
        with self.assertRaises(KingdomError) as ctx:
            await self.buy(item, user=user)
        return ctx.exception.reason, ctx.exception.extra

    def item(self, view, key):
        return next(x for x in view["shop"] if x["key"] == key)

    async def test_buy_deducts_scaled_price_once_and_logs_it(self):
        await self.rich()
        await self.set_level("castle", 3)
        await self.set_level("barracks", 1)
        before = await self.res()
        got = await self.buy("blades", rid="shop-rid-000001")
        again = await self.buy("blades", rid="shop-rid-000001")                # نفس الطلب (النت علّق) ← ما ينخصم مرتين
        self.assertEqual(got, again)
        after = await self.res()
        self.assertEqual(before["gold"] - after["gold"], 450)                   # 300 × 1.5 (قلعة 3)
        self.assertEqual(before["iron"] - after["iron"], 120)
        self.assertEqual(got["bought"]["slot"], "attack")
        self.assertEqual(got["kingdom"]["boosts"], [{"slot": "attack", "item": "blades", "pct": 0.10,
                                                     "until": self.clock.now + 8 * 3600}])
        rows = await self.svc.store.all("SELECT item FROM zk_purchases WHERE kingdom=?", (self.k["id"],))
        self.assertEqual(rows, [("blades",)])
        ops = await self.svc.store.all("SELECT action FROM zk_ops WHERE action='buy'")
        self.assertEqual(len(ops), 1)

    async def test_refusals_explain_why_and_charge_nothing(self):
        self.assertEqual((await self.why("mercs"))[0], "need_barracks")
        self.assertEqual(await self.why("builders"), ("nothing_to_speed", {}))
        self.assertEqual(await self.why("drill"), ("nothing_to_speed", {}))
        self.assertEqual(await self.why("peace"), ("already_protected", {}))     # حماية المبتدئ شغالة
        await self.set_res(gold=10, iron=0)
        reason, extra = await self.why("shields")
        self.assertEqual(reason, "no_resources")
        self.assertEqual(extra["missing"]["gold"], 290)
        self.assertEqual((await self.res())["gold"], 10)
        for bad in (None, "x", 5, "__class__"):
            with self.assertRaises(KingdomError) as ctx:
                await self.svc.buy(A, {"rid": self.rid(), "item": bad})
            self.assertEqual(ctx.exception.reason, "bad_request")
        self.assertEqual(await self.svc.store.all("SELECT * FROM zk_purchases"), [])

    async def test_daily_limit_is_a_rolling_24h_window(self):
        await self.rich()
        t0 = self.clock.now
        for _ in range(C.SHOP["food"]["per_day"]):
            await self.set_res(food=0)
            await self.buy("food")
            self.clock.now += 60
        reason, extra = await self.why("food")
        self.assertEqual((reason, extra["until"]), ("shop_limit", t0 + 86400))
        view = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual((self.item(view, "food")["left"], self.item(view, "food")["problem"]["reason"]), (0, "shop_limit"))
        self.clock.now = t0 + 86400 + 1                                       # أول شراء طلع من النافذة ← واحد يرجع
        await self.svc.state(A["id"])
        await self.set_res(food=0)
        await self.buy("food")

    async def test_one_boost_per_slot_and_it_expires(self):
        await self.rich()
        await self.set_level("barracks", 1)
        await self.buy("banner")
        reason, extra = await self.why("blades")                               # نفس الخانة (هجوم)
        self.assertEqual((reason, extra["until"]), ("boost_active", self.clock.now + 2 * 3600))
        await self.buy("shields")                                              # خانة الدفاع عادي
        self.clock.now += 2 * 3600
        await self.buy("blades")                                               # خلص ← تقدر
        slots = {b["slot"]: b["item"] for b in (await self.svc.state(A["id"]))["kingdom"]["boosts"]}
        self.assertEqual(slots, {"attack": "blades", "defense": "shields"})

    async def test_peace_flag_is_a_real_shield_lost_on_attack_and_has_a_cooldown(self):
        b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0301"))["kingdom"]
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")
        await self.rich()
        await self.buy("peace")
        self.assertEqual((await self.svc.public_info(self.k["id"], B["id"]))["info"]["attack"]["reason"], "target_shielded")
        m = await self.svc.map_data()
        self.assertTrue(next(k for k in m["kingdoms"] if k["id"] == self.k["id"])["s"])
        got = await self.svc.attack(A, {"rid": self.rid(), "target": b["id"], "units": {"infantry": 1}})
        self.assertTrue(got["report"]["ended_shield"])                         # هاجمت ← انشالت
        self.clock.now += C.PEACE_HOURS * 3600 + 10
        reason, extra = await self.why("peace")
        self.assertEqual(reason, "shop_cooldown")
        self.clock.now = extra["until"]
        await self.buy("peace")

    async def test_builders_and_drill_cut_real_time(self):
        await self.rich()
        await self.set_level("barracks", 1)
        await self.svc.upgrade(A, {"rid": self.rid(), "kind": "castle"})
        q = (await self.svc.state(A["id"]))["kingdom"]["queue"][0]
        got = await self.buy("builders")
        self.assertEqual(got["bought"]["saved"], min(C.SHOP_SPEEDUP, q["finish"] - self.clock.now))
        self.assertEqual(got["kingdom"]["queue"][0]["finish"] if got["kingdom"]["queue"] else self.clock.now,
                         max(self.clock.now, q["finish"] - C.SHOP_SPEEDUP))
        await self.train("infantry", 20)
        await self.train("infantry", 20)
        t = (await self.svc.state(A["id"]))["kingdom"]["training"]
        got = await self.buy("drill")
        saved = got["bought"]["saved"]
        self.assertGreater(saved, 0)
        t2 = got["kingdom"]["training"]
        self.assertEqual([x["finish"] for x in t2], [x["finish"] - saved for x in t])   # اللي وراها تتقدّم معها
        self.clock.now = t2[-1]["finish"] + 1
        await self.svc.state(A["id"])                                         # (الحساب يصير وقت الطلب)
        self.assertEqual((await self.units())["infantry"], C.START_UNITS["infantry"] + 40)

    async def test_mercenaries_join_and_crates_respect_storage(self):
        await self.rich()
        await self.set_level("barracks", 1)
        got = await self.buy("mercs")
        self.assertEqual(got["bought"]["units"], {"infantry": 20})
        self.assertEqual((await self.units())["infantry"], C.START_UNITS["infantry"] + 20)
        cap = got["kingdom"]["storage"]
        await self.set_res(wood=cap - 100)
        self.assertEqual(await self.why("wood"), ("storage_full", {"resource": "wood"}))
        await self.set_res(wood=0)
        got = await self.buy("wood")
        self.assertEqual(got["bought"]["give"], {"wood": 500})

    async def test_boosts_are_used_in_real_battles(self):
        b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0302"))["kingdom"]
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")
        await self.rich()
        await self.rich(b["id"])
        await self.set_level("barracks", 1)
        await self.set_units(infantry=60)
        self.svc.rng = FixedLuck()
        plain = (await self.svc.attack(A, {"rid": self.rid(), "target": b["id"], "units": {"infantry": 10}}))["report"]
        await self.buy("banner")
        await self.svc.buy(B, {"rid": "b-shop-0000001", "item": "shields"})
        self.clock.now += C.ATTACK_COOLDOWN
        await self.set_units(infantry=60)
        await self.set_units(b["id"], **C.START_UNITS)
        boosted = (await self.svc.attack(A, {"rid": self.rid(), "target": b["id"], "units": {"infantry": 10}}))["report"]
        self.assertEqual(boosted["boosts"], {"attack": "banner", "defense": "shields"})
        self.assertAlmostEqual(boosted["attacker"]["power"], plain["attacker"]["power"] * 1.2, delta=0.2)
        self.assertGreater(boosted["defender"]["power"], plain["defender"]["power"])
        self.assertNotIn("boosts", (await self.svc.public_info(b["id"], A["id"]))["info"])   # تعزيزات غيرك سر

    async def test_v3_database_upgrades_to_v4_keeping_the_kingdom(self):
        await self.set_units(infantry=33)
        await self.set_level("barracks", 2)
        made = (await self.svc.state(A["id"]))["kingdom"]
        await self.svc.store.run("DROP TABLE zk_boosts")                       # نرجّعها لشكل v3 بالضبط
        await self.svc.store.run("DROP TABLE zk_purchases")
        await self.svc.store.run("UPDATE zk_meta SET value='3' WHERE key='schema'")
        await self.svc.close()
        with patch.object(store_mod, "MIGRATIONS", store_mod.MIGRATIONS[:3]):
            old = Store(self.path)
            await old.open()
            self.assertEqual(await old.schema_version(), 3)
            await old.close()
        self.svc = Service(Store(self.path))
        self.svc.clock = self.clock
        await self.svc.open()
        self.assertEqual(await self.svc.store.schema_version(), 4)
        k = (await self.svc.state(A["id"]))["kingdom"]
        for key in ("id", "name", "resources", "buildings", "units", "power"):
            self.assertEqual(k[key], made[key], key)
        self.assertEqual(k["boosts"], [])
        await self.rich()
        await self.buy("blades")                                               # المتجر يشتغل على القاعدة المحدّثة

    async def test_view_lists_every_item_with_price_and_problem(self):
        view = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual([x["key"] for x in view["shop"]], list(C.SHOP))
        self.assertEqual(self.item(view, "mercs")["problem"], {"reason": "need_barracks", "level": 1})
        cat = await self.svc.catalog()
        self.assertEqual([x["key"] for x in cat["shop"]], list(C.SHOP))
        self.assertEqual([g["key"] for g in cat["shop_groups"]], [g for g, _n in C.SHOP_GROUPS])


class ShopUiTests(TB.BuildingUiClickTests):
    test_tap_every_building_upgrade_and_reopen = None                         # (ينفحص بملفه)

    async def test_shop_tab_buy_and_refusal(self):
        await self.svc.store.run("UPDATE zk_kingdoms SET gold=5000, iron=2000, stone=2000, wood=100")
        ui = await self.drive("shop")
        self.assertEqual(ui["groups"], [name for _k, name in C.SHOP_GROUPS])
        self.assertEqual(len(ui["items"]), len(C.SHOP))
        self.assertIn("تحتاج الثكنات مستوى 1", ui["items"]["mercs"])            # سبب المنع ظاهر قبل الضغط
        self.assertIn("محمية أصلاً", ui["items"]["peace"])
        self.assertIn("تأكيد الشراء", ui["sheet"])
        self.assertIn("دروع حديد", ui["toast"])
        self.assertIn("+15%", ui["toast"])
        self.assertIn("دروع حديد", ui["boosts"])
        self.assertIn("باقي لك اليوم 1 من 2", ui["items_after"]["shields"])
        self.assertIn("تعزيز شغال", ui["items_after"]["shields"])
        self.assertEqual(int(ui["wallet_after"]["gold"]), 5000 - 300)
        row = await self.svc.store.one("SELECT COUNT(*) FROM zk_purchases WHERE item='shields'")
        self.assertEqual(row[0], 1)


if __name__ == "__main__":
    unittest.main()
