"""ZEENA KINGDOM — المرحلة 3: الجيش (التدريب بالثكنات) والمعارك (لحظية من السيرفر).

- 6 وحدات لكل وحدة تكلفة/وقت/هجوم/دفاع/أكل/حمل/تفوّق. الثكنات تحدد المسموح وأكبر دفعة وسرعتها.
- طابور تدريب (3 دفعات ورا بعض)، الجنود ينضافون وقت ما يخلص تدريبهم (حتى أوفلاين) وياكلون من لحظتها.
- المعركة: تفوّق، معدات (الورش)، مركز الدفاع، سور القلعة، الحصار يكسر الدفاع، الجوع يضعّف، حظ ±10%.
- الحماية: المبتدئ، درع بعد خسارة كبيرة، لا تهاجم الأضعف بكثير، 3 هجمات/24 ساعة لنفس المملكة.
- الخسائر محدودة (5–35%) والنهب ≤ 20% من غير المحمي، ولا تنمحي مملكة. كل شي بمعاملة وحدة + rid.
"""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import patch

from aiohttp import web as aioweb
from aiohttp.test_utils import TestClient, TestServer

import test_kingdom_buildings as TB
from test_kingdom_phase1 import TOKEN, A, B, ServiceCase, init_data
from zina.kingdom import army as AR
from zina.kingdom import config as C
from zina.kingdom import economy as E
from zina.kingdom import store as store_mod
from zina.kingdom import web as kingdom_web
from zina.kingdom.service import Service
from zina.kingdom.store import Store


class FixedLuck:
    def __init__(self, value=1.0):
        self.value = value

    def uniform(self, _a, _b):
        return self.value


# ═══════════════════════════ الحسابات ═══════════════════════════
class ArmyMathTests(unittest.TestCase):
    def test_every_unit_has_rules(self):
        self.assertEqual(set(C.UNIT_RULES), set(C.UNIT_KEYS))
        produced = set()
        for kind in C.BUILDING_KEYS:
            produced |= {r for r, v in E.building_output(kind, 1).items() if v > 0}
        for kind, rule in C.UNIT_RULES.items():
            self.assertTrue(set(rule["cost"]) <= produced, kind)                # كل تكلفة ينتجها مبنى
            self.assertNotIn("gems", rule["cost"], kind)
            self.assertGreater(rule["time"], 0, kind)
            self.assertTrue(rule["strong"] is None or rule["strong"] in C.UNIT_RULES, kind)
        self.assertFalse(C.UNIT_RULES["defender"]["attack"])
        self.assertEqual(sum(1 for r in C.UNIT_RULES.values() if r["attack"]), 5)

    def test_barracks_speed_batch_and_time(self):
        self.assertEqual((AR.speed({}), AR.batch_max({})), (0.0, 0))
        self.assertEqual((AR.speed({"barracks": 4}), AR.batch_max({"barracks": 4})), (0.2, 50))
        self.assertEqual(AR.speed({"barracks": 20}), C.TRAIN_SPEED_CAP)
        self.assertEqual(AR.train_seconds("infantry", 10, {"barracks": 1}), 190)     # 20 × 10 × 0.95
        self.assertEqual(AR.train_cost("cavalry", 3), {"gold": 240, "food": 120, "iron": 75})
        self.assertEqual(AR.train_blocker("siege", {"barracks": 4}), {"reason": "need_barracks", "level": 5})
        self.assertIsNone(AR.train_blocker("siege", {"barracks": 5}))

    def test_advantage_gear_wall_siege_and_hunger(self):
        self.assertEqual(AR.attack_power({"infantry": 10}, {"guard": 5}, {}), 100)
        self.assertEqual(AR.attack_power({"infantry": 10}, {"cavalry": 5}, {}), 150)          # يتفوّق على الفرسان
        self.assertAlmostEqual(AR.attack_power({"infantry": 10}, {"guard": 5}, {"workshop": 5}), 115)
        self.assertEqual(AR.attack_power({"infantry": 10}, {}, {}, hungry=True), 75)
        self.assertEqual(AR.defense_power({}, {"infantry": 1}, {"castle": 3}), 3 * C.CASTLE_WALL)   # بدون جيش ≠ صفر
        base = AR.defense_power({"guard": 10}, {"infantry": 10}, {"castle": 1, "defense": 4})
        self.assertAlmostEqual(base, (10 * 14 * 1.5 + 40) * 1.2)
        broken = AR.defense_power({"guard": 10}, {"siege": 10}, {"castle": 1, "defense": 4})
        self.assertAlmostEqual(broken, (10 * 14 + 40) * 1.1)                    # الحصار كسر نص مكافأة الدفاع

    def test_battle_losses_are_bounded(self):
        for sent, home in (({"infantry": 100}, {"guard": 5}), ({"infantry": 5}, {"guard": 100}),
                           ({"cavalry": 40}, {"infantry": 40}), ({"siege": 3}, {})):
            fight = AR.battle(sent, {}, False, home, {"castle": 1}, False, 1.0)
            self.assertLessEqual(sum(fight["att_lost"].values()), sum(sent.values()) * 0.35 + 1)
            self.assertLessEqual(sum(fight["def_lost"].values()), sum(home.values()) * 0.35 + 1)
            for kind, n in fight["att_lost"].items():
                self.assertLessEqual(n, sent[kind])
            share = fight["def_share"]
            self.assertTrue(0.05 <= share <= 0.35)
        big = AR.battle({"infantry": 100}, {}, False, {"guard": 5}, {"castle": 1}, False, 1.0)
        self.assertTrue(big["win"])
        self.assertEqual(sum(big["survivors"].values()) + sum(big["att_lost"].values()), 100)
        lost = AR.battle({"infantry": 5}, {}, False, {"guard": 100}, {"castle": 1}, False, 1.0)
        self.assertFalse(lost["win"])

    def test_luck_is_bounded_by_the_server(self):
        weak = AR.battle({"infantry": 10}, {}, False, {"guard": 5}, {"castle": 1}, False, 1 - C.LUCK)
        strong = AR.battle({"infantry": 10}, {}, False, {"guard": 5}, {"castle": 1}, False, 1 + C.LUCK)
        self.assertAlmostEqual(strong["attack"] / weak["attack"], (1 + C.LUCK) / (1 - C.LUCK), places=2)

    def test_loot_respects_protection_share_and_capacity(self):
        b = {"castle": 1}
        cap = E.storage(b)
        res = {"gold": cap, "wood": cap * 0.2, "stone": 0, "food": cap, "iron": cap, "gems": 50}
        got = AR.loot(res, b, {"cavalry": 1000})
        self.assertEqual(got["gold"], int(0.2 * (cap - cap * C.PROTECTED_SHARE)))
        self.assertNotIn("wood", got)                                           # تحت الجزء المحمي
        self.assertNotIn("gems", got)
        small = AR.loot(res, b, {"scout": 2})                                   # يشيلون 10 بس
        self.assertLessEqual(sum(small.values()), 10)
        self.assertEqual(AR.loot(res, b, {}), {})


# ═══════════════════════════ الخدمة: التدريب ═══════════════════════════
class Base(ServiceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.k = (await self.make())["kingdom"]
        self.n = 0
        self.svc.rng = FixedLuck()

    def rid(self):
        self.n += 1
        return f"army-rid-{self.n:06d}"

    async def res(self, kid=None):
        row = await self.svc.store.one(f"SELECT {', '.join(C.RESOURCE_KEYS)} FROM zk_kingdoms WHERE id=?", (kid or self.k["id"],))
        return dict(zip(C.RESOURCE_KEYS, row))

    async def units(self, kid=None):
        return {k: n for k, n in await self.svc.store.all("SELECT kind, count FROM zk_units WHERE kingdom=?",
                                                          (kid or self.k["id"],)) if n}

    async def set_res(self, kid=None, **values):
        await self.svc.store.run(f"UPDATE zk_kingdoms SET {', '.join(f'{k}=?' for k in values)} WHERE id=?",
                                 (*values.values(), kid or self.k["id"]))

    async def set_level(self, kind, level, kid=None):
        await self.svc.store.run("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?,?,?) ON CONFLICT(kingdom, kind) "
                                 "DO UPDATE SET level=excluded.level", (kid or self.k["id"], kind, level))

    async def set_units(self, kid=None, **units):
        for kind, n in units.items():
            await self.svc.store.run("INSERT INTO zk_units(kingdom, kind, count) VALUES(?,?,?) ON CONFLICT(kingdom, kind) "
                                     "DO UPDATE SET count=excluded.count", (kid or self.k["id"], kind, n))

    async def train(self, kind, count, rid=None, user=A):
        return await self.svc.train(user, {"rid": rid or self.rid(), "kind": kind, "count": count})

    async def rich(self, kid=None):
        await self.set_res(kid, gold=20000, wood=20000, stone=20000, food=20000, iron=20000)


class TrainTests(Base):
    async def test_needs_barracks(self):
        self.assertEqual(await self.reason(self.train("infantry", 1)), "need_barracks")
        await self.set_level("barracks", 1)
        self.assertEqual(await self.reason(self.train("cavalry", 1)), "need_barracks")

    async def test_train_deducts_queues_and_adds_soldiers_when_done(self):
        await self.set_level("castle", 3)
        await self.set_level("barracks", 3)
        await self.rich()
        before = await self.res()
        got = await self.train("cavalry", 4)
        price = AR.train_cost("cavalry", 4)
        secs = AR.train_seconds("cavalry", 4, {"barracks": 3})
        self.assertEqual(got["started"]["finish"], self.clock.now + secs)
        after = await self.res()
        for r, v in price.items():
            self.assertAlmostEqual(after[r], before[r] - v)
        self.assertEqual(got["kingdom"]["training"][0]["kind"], "cavalry")
        self.assertEqual(got["kingdom"]["training"][0]["refund"], {r: v // 2 for r, v in price.items()})
        self.assertNotIn("cavalry", await self.units())
        self.clock.now += secs + 1
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual({u["kind"]: u["count"] for u in k["units"]}["cavalry"], 4)
        self.assertEqual(k["training"], [])
        self.assertEqual(k["food"]["army"], 30 + 4 * C.UNIT_FOOD["cavalry"])      # الجدد ياكلون
        self.assertEqual(k["power"], Service.power({**{b["kind"]: b["level"] for b in k["buildings"]}},
                                                   {u["kind"]: u["count"] for u in k["units"]}))

    async def test_new_soldiers_eat_from_the_moment_they_finish(self):
        await self.set_level("castle", 3)
        await self.set_level("barracks", 3)
        await self.rich()
        secs = AR.train_seconds("infantry", 40, {"barracks": 3})
        await self.train("infantry", 40)
        await self.set_res(food=500)                                            # تحت سعة المخزن
        food0 = (await self.res())["food"]
        self.clock.now += secs + 3600                                           # غايب: خلص التدريب وبعده ساعة
        food = (await self.svc.state(A["id"]))["kingdom"]["resources"]["food"]
        b = {"castle": 3, "barracks": 3, "house": 1, "farm": 1, "sawmill": 1}
        expect = food0 + E.net_rates(b, C.START_UNITS)["food"] * secs / 3600 + \
            E.net_rates(b, {**C.START_UNITS, "infantry": 60})["food"]
        self.assertEqual(food, int(expect))

    async def test_batches_run_one_after_another_and_queue_limit(self):
        await self.set_level("barracks", 1)
        await self.rich()
        first = await self.train("infantry", 5)
        second = await self.train("guard", 5)
        self.assertEqual(second["started"]["start"], first["started"]["finish"])
        await self.train("infantry", 1)
        self.assertEqual(await self.reason(self.train("infantry", 1)), "train_queue_full")

    async def test_bad_batches(self):
        await self.set_level("barracks", 1)
        await self.rich()
        with self.assertRaises(Exception) as ctx:
            await self.train("infantry", AR.batch_max({"barracks": 1}) + 1)
        self.assertEqual((ctx.exception.reason, ctx.exception.extra), ("batch_too_big", {"max": 20}))
        for bad in (0, -3, 2.5, True, "5", None):
            self.assertEqual(await self.reason(self.svc.train(A, {"rid": self.rid(), "kind": "infantry", "count": bad})),
                             "bad_request")
        self.assertEqual(await self.reason(self.train("dragon", 1)), "bad_request")
        await self.set_res(gold=10)
        with self.assertRaises(Exception) as ctx:
            await self.train("infantry", 2)
        self.assertEqual(ctx.exception.reason, "no_resources")
        self.assertEqual(ctx.exception.extra["missing"]["gold"], 60 - 10)

    async def test_hungry_army_cannot_train(self):
        await self.set_level("castle", 6)
        await self.set_level("house", 6)
        await self.set_level("barracks", 1)
        await self.rich()
        await self.set_res(food=0)
        self.assertEqual(await self.reason(self.train("guard", 1)), "hungry")

    async def test_same_request_and_concurrent_taps_spend_once(self):
        await self.set_level("barracks", 1)
        await self.set_res(gold=100, wood=1000, stone=1000, food=1000, iron=1000)
        first = await self.train("infantry", 3, rid="train-same-001")
        self.assertEqual(await self.train("infantry", 3, rid="train-same-001"), first)
        results = await asyncio.gather(*(self.train("infantry", 1) for _ in range(6)), return_exceptions=True)
        ok = [r for r in results if isinstance(r, dict)]
        self.assertEqual(len(ok), 0)                                            # الذهب الباقي 10 ما يكفي ولا وحدة
        self.assertGreaterEqual((await self.res())["gold"], 0)
        self.assertEqual(len(await self.svc.store.all("SELECT 1 FROM zk_training")), 1)

    async def test_cancel_training_refunds_half_and_moves_the_queue_up(self):
        await self.set_level("barracks", 1)
        await self.rich()
        a = await self.train("infantry", 10)
        b = await self.train("guard", 10)
        wood = (await self.res())["gold"]
        got = await self.svc.cancel_train(A, {"rid": self.rid(), "id": a["started"]["id"]})
        self.assertEqual(got["cancelled"]["refund"], {r: v // 2 for r, v in AR.train_cost("infantry", 10).items()})
        self.assertAlmostEqual((await self.res())["gold"], wood + 150)
        left = got["kingdom"]["training"]
        self.assertEqual([t["kind"] for t in left], ["guard"])
        length = b["started"]["finish"] - b["started"]["start"]
        self.assertEqual((left[0]["started"], left[0]["finish"]), (self.clock.now, self.clock.now + length))
        self.assertEqual(await self.reason(self.svc.cancel_train(A, {"rid": self.rid(), "id": a["started"]["id"]})),
                         "not_training")
        self.clock.now += length + 1                                            # خلصت ← ما تنلغى
        self.assertEqual(await self.reason(self.svc.cancel_train(A, {"rid": self.rid(), "id": left[0]["id"]})),
                         "not_training")
        await self.svc.state(A["id"])                                           # (الرفض يرجّع المعاملة؛ الحالة تسوّي)
        self.assertEqual((await self.units())["guard"], 20)

    async def test_other_player_cannot_cancel_my_training(self):
        await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0002")
        await self.set_level("barracks", 1)
        await self.rich()
        got = await self.train("infantry", 2)
        self.assertEqual(await self.reason(self.svc.cancel_train(B, {"rid": self.rid(), "id": got["started"]["id"]})),
                         "not_training")

    async def test_training_survives_reopen(self):
        await self.set_level("barracks", 1)
        await self.rich()
        got = await self.train("guard", 4)
        await self.svc.close()
        self.svc = await self.fresh()
        self.clock.now = got["started"]["finish"] + 1
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual({u["kind"]: u["count"] for u in k["units"]}["guard"], 14)


# ═══════════════════════════ الخدمة: المعارك ═══════════════════════════
class BattleTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0003"))["kingdom"]
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")

    async def attack(self, units, target=None, rid=None, user=A):
        return await self.svc.attack(user, {"rid": rid or self.rid(), "target": target or self.b["id"], "units": units})

    async def test_win_moves_loot_kills_bounded_and_shields(self):
        await self.set_units(infantry=80)                                     # قوتهم 75 ≥ 40% من 120
        await self.set_res(self.b["id"], gold=2400, wood=2400, stone=2400, food=2400, iron=2400, gems=40)
        mine0, theirs0 = await self.res(), await self.res(self.b["id"])
        got = await self.attack({"infantry": 80})
        r = got["report"]
        self.assertTrue(r["win"] and r["won"])
        self.assertEqual(r["mine"], "attack")
        self.assertGreater(sum(r["loot"].values()), 0)
        self.assertNotIn("gems", r["loot"])
        mine, theirs = await self.res(), await self.res(self.b["id"])
        for res_key, amount in r["loot"].items():
            self.assertAlmostEqual(mine[res_key], mine0[res_key] + amount)
            self.assertAlmostEqual(theirs[res_key], theirs0[res_key] - amount)
            protected = E.storage({"castle": 1}) * C.PROTECTED_SHARE
            self.assertLessEqual(amount, C.LOOT_SHARE * (theirs0[res_key] - protected) + 1)
        self.assertEqual((await self.units())["infantry"], 80 - r["attacker"]["lost"].get("infantry", 0))
        self.assertTrue(4 <= r["attacker"]["lost"].get("infantry", 0) <= 12)    # الفايز 5–15%
        b_units = await self.units(self.b["id"])
        self.assertEqual(b_units.get("infantry", 0), 20 - r["defender"]["lost"].get("infantry", 0))
        self.assertTrue(r["shield"])                                           # خسارة كبيرة ← درع
        row = await self.svc.store.one("SELECT shield_until FROM zk_kingdoms WHERE id=?", (self.b["id"],))
        self.assertEqual(row[0], self.clock.now + C.SHIELD_HOURS * 3600)
        self.assertEqual(await self.reason(self.attack({"infantry": 10})), "target_shielded")
        # المملكة ما تنمحي: باقية بمبانيها
        self.assertIsNotNone((await self.svc.state(B["id"]))["kingdom"])
        # التقارير للطرفين
        mine_reports = (await self.svc.reports(A["id"]))["reports"]
        theirs_reports = (await self.svc.reports(B["id"]))["reports"]
        self.assertEqual((mine_reports[0]["mine"], mine_reports[0]["won"]), ("attack", True))
        self.assertEqual((theirs_reports[0]["mine"], theirs_reports[0]["won"]), ("defense", False))
        self.assertEqual(mine_reports[0]["id"], theirs_reports[0]["id"])
        ops = await self.svc.store.all("SELECT data FROM zk_ops WHERE action='attack'")
        self.assertEqual(json.loads(ops[0][0])["loot"], r["loot"])

    async def test_loss_costs_more_and_gives_nothing(self):
        await self.set_units(self.b["id"], guard=300)
        theirs0 = await self.res(self.b["id"])
        r = (await self.attack({"infantry": 20}))["report"]
        self.assertFalse(r["win"])
        self.assertEqual(r["loot"], {})
        self.assertFalse(r["shield"])
        self.assertGreaterEqual(r["attacker"]["lost"]["infantry"], 4)          # ≥ 20%
        self.assertEqual(await self.res(self.b["id"]), theirs0)

    async def test_rules_refuse_clearly(self):
        self.assertEqual(await self.reason(self.attack({"infantry": 1}, target=self.k["id"])), "self_attack")
        self.assertEqual(await self.reason(self.attack({"infantry": 1}, target=9999)), "not_found")
        self.assertEqual(await self.reason(self.attack({})), "no_units")
        self.assertEqual(await self.reason(self.attack({"infantry": 0})), "no_units")
        self.assertEqual(await self.reason(self.attack({"infantry": 21})), "not_enough_units")
        await self.set_units(defender=5)
        self.assertEqual(await self.reason(self.attack({"defender": 5})), "cant_attack_with")
        for bad in ({"dragon": 1}, {"infantry": -1}, {"infantry": 1.5}, {"infantry": True}, ["infantry"]):
            self.assertEqual(await self.reason(self.svc.attack(A, {"rid": self.rid(), "target": self.b["id"], "units": bad})),
                             "bad_request")
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=? WHERE id=?", (self.clock.now + 60, self.b["id"]))
        self.assertEqual(await self.reason(self.attack({"infantry": 1})), "target_protected")
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")
        await self.set_units(self.b["id"], infantry=0, guard=0)
        await self.set_units(infantry=500)
        self.assertEqual(await self.reason(self.attack({"infantry": 1})), "too_weak")    # أقل من 40% من قوتي
        self.assertEqual(await self.svc.store.all("SELECT 1 FROM zk_battles"), [])

    async def test_three_attacks_per_target_per_day(self):
        await self.set_units(infantry=20, guard=10)
        await self.set_units(self.b["id"], guard=60)                          # يخسر المهاجم ← بدون درع
        for _ in range(3):
            await self.attack({"infantry": 1})
            self.clock.now += C.ATTACK_COOLDOWN                                # (انتظار الهجوم بين كل وحدة)
        self.assertEqual(await self.reason(self.attack({"infantry": 1})), "attack_limit")
        self.clock.now += 86400 + 1
        self.assertTrue(await self.attack({"infantry": 1}))

    async def test_attacking_ends_my_newbie_protection(self):
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=? WHERE id=?", (self.clock.now + 3600, self.k["id"]))
        info = (await self.svc.public_info(self.b["id"], A["id"]))["info"]
        self.assertEqual(info["attack"], {"ok": True, "reason": None, "until": None, "ends_protection": True,
                                          "ends_shield": False})
        r = (await self.attack({"infantry": 5}))["report"]
        self.assertTrue(r["ended_protection"])
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertFalse(k["protected"])

    async def test_same_rid_fights_once_and_units_cannot_be_used_twice(self):
        await self.set_units(self.b["id"], guard=60)
        first = await self.attack({"infantry": 20}, rid="atk-same-0001")
        self.assertEqual(await self.attack({"infantry": 20}, rid="atk-same-0001"), first)
        self.assertEqual(len(await self.svc.store.all("SELECT 1 FROM zk_battles")), 1)
        self.clock.now += C.ATTACK_COOLDOWN
        results = await asyncio.gather(*(self.attack({"guard": 10}) for _ in range(5)), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assertGreaterEqual((await self.units()).get("guard", 0), 0)

    async def test_hunger_weakens_the_army(self):
        await self.set_units(infantry=150)                                    # أكلهم أكثر من المزرعة
        await self.set_units(self.b["id"], guard=300)
        fed = (await self.attack({"infantry": 50}))["report"]["attacker"]["power"]
        self.clock.now += 3600
        await self.set_res(food=0)
        await self.set_units(infantry=150)
        await self.set_units(self.b["id"], guard=300)
        self.assertTrue((await self.svc.state(A["id"]))["kingdom"]["food"]["starving"])
        hungry = (await self.attack({"infantry": 50}))["report"]["attacker"]["power"]
        self.assertAlmostEqual(hungry / fed, C.HUNGRY_POWER, places=2)

    async def test_public_info_tells_the_viewer_if_attack_is_possible(self):
        info = (await self.svc.public_info(self.b["id"], A["id"]))["info"]
        self.assertTrue(info["attack"]["ok"])
        self.assertIsNone((await self.svc.public_info(self.k["id"], A["id"]))["info"]["attack"])   # مملكتي
        self.assertIsNone((await self.svc.public_info(self.b["id"]))["info"]["attack"])           # بدون شايف
        await self.svc.store.run("UPDATE zk_kingdoms SET shield_until=? WHERE id=?", (self.clock.now + 60, self.b["id"]))
        info = (await self.svc.public_info(self.b["id"], A["id"]))["info"]
        self.assertEqual((info["attack"]["ok"], info["attack"]["reason"], info["shielded"]), (False, "target_shielded", True))
        self.assertNotIn("units", info)

    async def test_old_v2_database_upgrades_to_v3_without_losing_anything(self):
        # قاعدة بنسخة 2 (قبل الجيش) فيها مملكة: نرجّعها لشكل v2 بالضبط ونفتحها بالكود الجديد
        made = (await self.svc.state(A["id"]))
        await self.svc.store.run("ALTER TABLE zk_kingdoms DROP COLUMN shield_until")
        await self.svc.store.run("DROP TABLE zk_training")
        await self.svc.store.run("DROP TABLE zk_battles")
        await self.svc.store.run("UPDATE zk_meta SET value='2' WHERE key='schema'")
        await self.svc.close()
        with patch.object(store_mod, "MIGRATIONS", store_mod.MIGRATIONS[:2]):
            old = Store(self.path)
            await old.open()
            self.assertEqual(await old.schema_version(), 2)
            await old.close()
        self.svc = Service(Store(self.path))
        self.svc.clock = self.clock
        await self.svc.open()
        self.assertEqual(await self.svc.store.schema_version(), store_mod.MIGRATIONS[-1][0])   # لين آخر نسخة
        k = (await self.svc.state(A["id"]))["kingdom"]
        self.assertEqual((k["id"], k["name"], k["resources"]), (made["kingdom"]["id"], "مملكة النور", made["kingdom"]["resources"]))
        self.assertFalse(k["shielded"])
        self.assertEqual(k["training"], [])


# ═══════════════════════════ الـAPI ═══════════════════════════
class ArmyApiTests(ServiceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch.object(kingdom_web, "KINGDOM", self.svc))
        self.enterContext(patch.object(kingdom_web, "LIMITS", kingdom_web._limits()))
        self.enterContext(patch("zina.config.BOT_TOKEN", TOKEN))
        self.svc.rng = FixedLuck()
        app = aioweb.Application()
        kingdom_web.setup(app)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.a = (await self.make())["kingdom"]
        self.b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0004"))["kingdom"]
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")

    async def asyncTearDown(self):
        await self.client.close()
        await super().asyncTearDown()

    async def call(self, action, body=None, user=A, init=None):
        resp = await self.client.post(f"/zk/api/{action}", data=json.dumps(body or {}), headers={
            "X-Init-Data": init if init is not None else init_data(user), "Content-Type": "application/json"})
        return resp.status, await resp.json()

    async def test_endpoints(self):
        for action in ("train", "cancel_train", "attack"):
            self.assertTrue(kingdom_web.ACTIONS[action][0], action)              # عمليات كتابة
        self.assertFalse(kingdom_web.ACTIONS["reports"][0])
        self.assertEqual(await self.call("train", {"rid": "api-t-000001", "kind": "infantry", "count": 1}),
                         (400, {"ok": False, "reason": "need_barracks", "level": 1}))
        await self.svc.store.run("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?, 'barracks', 1)", (self.a["id"],))
        status, got = await self.call("train", {"rid": "api-t-000002", "kind": "infantry", "count": 2})
        self.assertEqual((status, got["started"]["count"]), (200, 2))
        status, got = await self.call("cancel_train", {"rid": "api-t-000003", "id": got["started"]["id"]})
        self.assertEqual(status, 200)
        status, info = await self.call("info", {"id": self.b["id"]})
        self.assertTrue(info["info"]["attack"]["ok"])
        status, got = await self.call("attack", {"rid": "api-a-000001", "target": self.b["id"], "units": {"infantry": 20}})
        self.assertEqual(status, 200)
        self.assertEqual(got["report"]["mine"], "attack")
        _, reps = await self.call("reports", user=B)
        self.assertEqual(reps["reports"][0]["mine"], "defense")
        self.assertEqual((await self.call("attack", {"rid": "api-a-000002", "target": self.b["id"], "units": {"infantry": 1}},
                                          init=""))[0], 401)
        self.assertEqual((await self.call("reports", user={"id": 999, "first_name": "x"}))[1]["reason"], "no_kingdom")


# ═══════════════════════════ الواجهة الحقيقية ═══════════════════════════
class ArmyUiTests(TB.BuildingUiClickTests):
    test_tap_every_building_upgrade_and_reopen = None                         # (ينفحص بملفه)

    async def test_train_and_cancel_from_the_army_section(self):
        await self.svc.store.run("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?, 'castle', 2) "
                                 "ON CONFLICT(kingdom, kind) DO UPDATE SET level=2", (self.k["id"],))
        await self.svc.store.run("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?, 'barracks', 1)", (self.k["id"],))
        await self.svc.store.run("UPDATE zk_kingdoms SET gold=5000, food=5000, iron=5000 WHERE id=?", (self.k["id"],))
        ui = await self.drive("army")
        self.assertEqual(ui["unitCards"], list(C.UNIT_KEYS))                    # الست كلها تنضغط
        self.assertIn("الثكنات مستوى 1", ui["armySub"])
        self.assertEqual(ui["siegeWhy"], "⚔️ تحتاج الثكنات مستوى 5 أول")
        self.assertIn("الهجوم", ui["siegeText"])
        self.assertIn("يتفوّق على", ui["infantryText"])
        self.assertIn("الفرسان", ui["infantryText"])
        self.assertEqual(ui["trainButton"], "🏋️ درّب 5")
        self.assertIn("150", ui["costFor5"])                                    # 30 ذهب × 5
        self.assertIn("متأكد", ui["trainConfirm"])
        self.assertEqual(ui["afterTrainBack"], ui["resources"])                 # «رجوع» ما يخصم
        self.assertIn("بدأ تدريب 5", ui["trainToast"])
        gold = C.RESOURCE_KEYS.index("gold")
        num = lambda xs: int(xs[gold].replace(",", ""))                          # noqa: E731
        self.assertEqual(num(ui["resources"]) - num(ui["resourcesTrained"]), 150)
        self.assertIn("المشاة × 5", ui["trainingRow"])
        self.assertIn("يرجع لك 50%", ui["cancelTrainText"])
        self.assertIn("انلغى التدريب", ui["cancelTrainToast"])
        self.assertEqual(num(ui["resourcesAfterCancelTrain"]) - num(ui["resourcesTrained"]), 75)
        self.assertEqual(ui["trainingAfter"], "")
        self.assertEqual(await self.svc.store.all("SELECT 1 FROM zk_training"), [])

    async def test_hit_back_from_the_battle_report(self):
        self.svc.rng = FixedLuck()
        b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0005"))["kingdom"]
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")
        await self.svc.attack(B, {"rid": "b-attacks-a-0001", "target": self.k["id"], "units": {"infantry": 5}})
        ui = await self.drive("battle")
        self.assertIn("هاجمك", ui["reportsText"])
        self.assertIn("مملكة القمر", ui["reportsText"])
        self.assertIn("رد الهجوم", ui["defenseReport"])
        self.assertIn("مملكة القمر", ui["enemyInfo"])
        self.assertIn("هجوم على", ui["attackSheet"])
        self.assertTrue(ui["goDisabledAtZero"])
        self.assertFalse(ui["defenderPickable"])                                # المدافعين ما يطلعون
        self.assertIn("قوة الهجوم", ui["attackReport"])
        self.assertIn("خسائر المدافع", ui["attackReport"])
        self.assertIn("المعركة", ui["battleToast"])
        self.assertEqual(len(ui["reportsAfter"]), 2)
        self.assertIn("الهجوم الجاي بعد", ui["atkStatus"])                     # الانتظار للهجوم…
        self.assertIn("دفاعك شغال دايم", ui["atkStatus"])                       # …والدفاع شغال
        self.assertEqual(len(ui["bars"]), 2)
        self.assertIn("قوة الهجوم", ui["bars"][0])
        now_reason = (await self.svc.public_info(b["id"], A["id"]))["info"]["attack"]["reason"]
        self.assertIn(now_reason, ("attack_cooldown", "target_shielded"))     # (الدرع يجي قبل لو المدافع خسر كثير)
        self.assertIn("تقدر تهاجم بعد" if now_reason == "attack_cooldown" else "ينتهي بعد", ui["cooldownWhy"])
        battles = await self.svc.store.all("SELECT attacker, defender FROM zk_battles ORDER BY id")
        self.assertEqual([tuple(r) for r in battles], [(b["id"], self.k["id"]), (self.k["id"], b["id"])])


if __name__ == "__main__":
    unittest.main()
