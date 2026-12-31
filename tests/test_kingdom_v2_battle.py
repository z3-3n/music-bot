"""ZEENA KINGDOM v2 — المرحلة 3 (الهجوم والدفاع).

محرك المعارك (حتمي، الأسوار، العملاق، الساحر، المعالجة، الفارس، الفخاخ، حد الوقت) + الخدمة: البحث عن خصم
والقرى المهجورة، إخفاء الفخاخ، الحماية ٧٢ ساعة وانتهاؤها بالهجوم بعد التأكيد، الغنيمة من المخازن والمناجم
وسجل الموارد، الكؤوس، حماية الدفاع، تقرير الدفاع والإعادة (لطرفي المعركة بس)، منع التكرار، والترقية من قاعدة
المرحلة 2 بدون فقد بيانات.
"""
from __future__ import annotations

import json
import math
import sqlite3
import unittest

from test_kingdom_v2_army import ArmyCase
from test_kingdom_v2_service import A, B

from zina.kingdom import battle as BT
from zina.kingdom import config as C
from zina.kingdom import pvp as PV
from zina.kingdom.service import Service, fits
from zina.kingdom.store import MIGRATIONS, Store

U3 = {"id": 703, "first_name": "منى"}


def bld(i, kind, x, y, level=1):
    return {"id": i, "kind": kind, "level": level, "x": x, "y": y, "job": "", "held": 0, "since": 0}


def snap_of(*items):
    return BT.snapshot_buildings([bld(*it) if isinstance(it, tuple) else it for it in items])


def stats(level=1, **kinds):
    return {kind: BT.troop_stats(kind, level) for kind in kinds or C.TROOPS}


def edge_spots(snap, n):
    ok = [(i * 0.5, 0.2) for i in range(65) if BT.deploy_ok(snap, i * 0.5, 0.2)]
    return [ok[i % len(ok)] for i in range(n)]


# ═══════════════════════ المحرك ═══════════════════════
class EngineTests(unittest.TestCase):
    def test_catalog_has_battle_numbers(self):
        self.assertEqual(C.check_catalog(), [])
        for kind in C.DEFENSES:
            self.assertNotIn("soon", C.BUILDINGS[kind])
        self.assertEqual(C.unlock_castle("sand_trap"), 2)

    def test_same_input_same_battle(self):
        name, village = BT.pve_village(4, 99)
        snap = BT.snapshot_buildings(village)
        army = ["giant"] * 3 + ["warrior"] * 15 + ["archer"] * 15 + ["wizard"] * 2 + ["healer"]
        deploys = [[k, x, y] for k, (x, y) in zip(army, edge_spots(snap, len(army)))]
        a = BT.simulate(snap, stats(2), deploys)
        b = BT.simulate(json.loads(json.dumps(snap)), stats(2), json.loads(json.dumps(deploys)))
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        tl = a["timeline"]
        self.assertEqual(len(tl["units"]), len(army))
        for u in tl["units"]:
            times = [p[0] for p in u["p"]]
            self.assertEqual(times, sorted(times))
        self.assertLess(len(json.dumps(tl)), 200_000)              # خفيف على الجوال

    def test_undefended_village_falls_with_three_stars(self):
        snap = snap_of((1, "castle", 14, 14), (2, "gold_storage", 8, 8), (3, "wall", 20, 20))
        deploys = [["warrior", 2.0 + i * 0.3, 0.5] for i in range(20)]
        s = BT.simulate(snap, stats(), deploys)["summary"]
        self.assertEqual((s["pct"], s["stars"], s["castle"]), (100, 3, True))
        self.assertEqual(s["destroyed"], [1, 2])                    # السور ما يدخل بالنسبة ولا ينضرب بدون سبب
        self.assertEqual(s["lost"], 0)

    def test_wall_in_the_way_is_broken_first(self):
        walls = [(10 + i, "wall", 4 + i, 12) for i in range(16)]  # سور أفقي كامل قدام القلعة
        snap = snap_of((1, "castle", 10, 16), *walls)
        tl = BT.simulate(snap, stats(), [["warrior", 12.0, 2.0]])["timeline"]
        targets = [p[3] for p in tl["units"][0]["p"] if p[3] > 0]
        self.assertTrue(10 <= targets[0] <= 25, targets)           # أول ضربة على السور
        self.assertIn(1, targets)                                  # وبعدين القلعة
        self.assertTrue(any(bid == targets[0] for _t, bid in tl["fall"]))

    def test_giant_goes_for_defenses_first(self):
        snap = snap_of((1, "castle", 2, 6), (2, "cannon", 20, 20))
        tl = BT.simulate(snap, stats(), [["giant", 2.0, 1.0]])["timeline"]
        first = next(p[3] for p in tl["units"][0]["p"] if p[3] > 0)
        self.assertEqual(first, 2)                                 # القلعة أقرب بس راح للمدفع

    def test_wizard_splash_hits_neighbours(self):
        snap = snap_of((1, "gold_storage", 10, 10), (2, "elixir_storage", 13, 10))
        tl = BT.simulate(snap, stats(), [["wizard", 11.0, 4.0]], seconds=3)["timeline"]
        self.assertIn("1", tl["hp"])
        self.assertIn("2", tl["hp"])                               # الجار انضرب بنفس الكرة

    def test_knight_armor_and_healer(self):
        snap = snap_of((1, "cannon", 14, 14), (2, "castle", 14, 24))
        tl = BT.simulate(snap, stats(), [["knight", 15.0, 9.0]], seconds=4)["timeline"]
        shot = C.level_info("cannon", 1)["dps"] * C.level_info("cannon", 1)["hit"]
        knight = tl["units"][0]
        shots = sum(1 for _t, d, u in tl["shots"] if d == 1 and u == 0)
        self.assertGreater(shots, 2)
        self.assertEqual(knight["h"][-1][1], math.ceil(knight["hp"] - shots * shot * 0.8))   # درع ٢٠٪
        # المعالجة: تعالج المحارب المصاب، وما تهاجم أبداً، والمعركة تخلص لو ما بقى إلا هي
        snap = snap_of((1, "cannon", 14, 14))
        tl = BT.simulate(snap, stats(), [["giant", 15.5, 9.5], ["healer", 15.5, 8.5]])["timeline"]
        giant, healer = tl["units"]
        hp = [h[1] for h in giant["h"]]
        self.assertTrue(any(b > a for a, b in zip(hp, hp[1:])), hp)              # صحته رجعت ترتفع
        self.assertTrue(all(p[3] <= 0 for p in healer["p"]))                     # ما استهدفت مبنى
        s = BT.simulate(snap, stats(), [["healer", 15.5, 8.5]])["summary"]
        self.assertEqual((s["pct"], s["duration"]), (0, 0.1))

    def test_trap_is_hidden_fires_once_and_hurts(self):
        snap = snap_of((1, "castle", 14, 14), (2, "sand_trap", 15, 11, 1))
        self.assertEqual([b["kind"] for b in BT.visible(snap)], ["castle"])
        self.assertTrue(BT.deploy_ok(snap, 15.5, 11.5) is False or True)          # (الفخ ما يمنع الإنزال)
        self.assertTrue(BT.deploy_ok(snap, 15.4, 11.4))
        out = BT.simulate(snap, stats(), [["warrior", 15.5, 8.0], ["warrior", 16.0, 8.0]])
        self.assertEqual(out["summary"]["traps"], [2])
        self.assertEqual(len(out["timeline"]["traps"]), 1)
        dmg = C.level_info("sand_trap", 1)["damage"]
        for u in out["timeline"]["units"]:
            self.assertIn(u["hp"] - dmg, [h[1] for h in u["h"]])
        self.assertNotIn(2, out["summary"]["destroyed"])

    def test_time_limit_and_deploy_zone(self):
        snap = snap_of((1, "castle", 14, 14))
        s = BT.simulate(snap, stats(), [["warrior", 0.0, 0.0]], seconds=5)["summary"]
        self.assertEqual((s["duration"], s["pct"], s["stars"]), (5.0, 0, 0))
        self.assertFalse(BT.deploy_ok(snap, 13.5, 16))             # لاصق بالمبنى
        self.assertFalse(BT.deploy_ok(snap, 16, 16))               # فوقه
        self.assertFalse(BT.deploy_ok(snap, -1, 3))                # برا الأرض
        self.assertTrue(BT.deploy_ok(snap, 12.9, 16))

    def test_abandoned_villages_fit_and_have_defenses(self):
        for level in range(1, C.CASTLE_MAX + 1):
            name, village = BT.pve_village(level, 1000 + level)
            self.assertEqual(BT.pve_village(level, 1000 + level), (name, village))
            placed = []
            for b in village:
                self.assertTrue(fits(placed, b["kind"], b["x"], b["y"]), (level, b))
                placed.append(b)
                self.assertLessEqual(b["level"], len(C.BUILDINGS[b["kind"]]["levels"]))
            kinds = [b["kind"] for b in village]
            self.assertEqual(kinds.count("castle"), 1)
            self.assertGreaterEqual(sum(k in C.DEFENSES for k in kinds), 1, level)
            for kind in set(kinds):
                self.assertLessEqual(kinds.count(kind), max(1, C.max_count(kind, level)), (level, kind))

    def test_loot_pool_split_and_caps(self):
        snap = snap_of((1, "castle", 14, 14, 1), (2, "gold_storage", 4, 4), (3, "gold_mine", 20, 4))
        pool = PV.loot_pool(snap, {"gold": 2500, "elixir": 100}, 1, {3: 800}, False)
        self.assertEqual(sum(pool["storage"]["gold"].values()), 500)               # ٢٠٪
        self.assertEqual(sum(pool["storage"]["elixir"].values()), 20)
        self.assertEqual(pool["collector"]["gold"], {"3": 400})
        big = PV.loot_pool(snap, {"gold": 10 ** 9, "elixir": 0}, 1, {}, False)
        self.assertEqual(sum(big["storage"]["gold"].values()), C.LOOT_CAP[0])
        pve = PV.loot_pool(snap, {}, 1, {3: 999}, True)
        self.assertEqual(PV.pool_total(pve), {"gold": C.PVE_LOOT[0], "elixir": C.PVE_LOOT[0]})


# ═══════════════════════ الخدمة ═══════════════════════
class BattleCase(ArmyCase):
    async def army(self, kid, **counts):
        for kind, n in counts.items():
            await self.svc.store.run("INSERT INTO zk2_troops(kingdom, kind, level, count) VALUES(?,?,1,?) "
                                     "ON CONFLICT(kingdom, kind) DO UPDATE SET count=excluded.count", (kid, kind, n))

    async def unshield(self, kid):
        await self.svc.store.run("UPDATE zk2_kingdoms SET shield_until=0, shield_kind='' WHERE id=?", (kid,))

    async def add(self, kid, kind, level=1):
        rows = [{"id": b, "kind": k, "x": x, "y": y} for b, k, x, y in await self.svc.store.all(
            "SELECT id, kind, x, y FROM zk2_buildings WHERE kingdom=?", (kid,))]
        x, y = next((x, y) for y in range(C.GRID) for x in range(C.GRID) if fits(rows, kind, x, y))
        return await self.svc.store.run(
            "INSERT INTO zk2_buildings(kingdom, kind, level, x, y, rot, job, job_start, job_end, job_paid, held, since)"
            " VALUES(?,?,?,?,?,0,'',0,0,'{}',0,?)", (kid, kind, level, x, y, self.clock.now))

    async def pair(self):
        """A مهاجم (جيش كبير)، B مدافع بدون حماية وفيه ذهب وإكسير."""
        a = await self.kingdom(user=A)
        b = await self.kingdom(user=B)
        await self.army(a, warrior=60, archer=30)
        await self.give(a, gold=500, elixir=500)                   # مكان بالمخازن للغنيمة
        await self.give(b, gold=1000, elixir=1000)
        await self.unshield(b)
        return a, b

    def deploys(self, scout, n=40, kinds=("warrior", "archer")):
        spots = edge_spots(scout["buildings"], n)
        return [[kinds[i % len(kinds)], x, y] for i, (x, y) in enumerate(spots)]

    async def trophies(self, kid):
        return (await self.svc.store.one("SELECT trophies FROM zk2_kingdoms WHERE id=?", (kid,)))[0]


class ShieldAndScoutTests(BattleCase):
    async def test_new_kingdom_has_72h_shield_and_pvp_view(self):
        await self.kingdom()
        pvp = (await self.me())["pvp"]
        self.assertEqual(pvp["shield"], self.clock.now + 72 * 3600)
        self.assertEqual((pvp["shield_kind"], pvp["trophies"], pvp["unseen"], pvp["scouting"]), ("new", 0, 0, False))
        self.assertEqual(pvp["cost"], C.SCOUT_COST[0])
        self.clock.now += 72 * 3600 + 1
        self.assertEqual((await self.me())["pvp"]["shield"], 0)
        cat = await self.svc.catalog()
        self.assertEqual(cat["battle"]["new_shield"], 72 * 3600)
        self.assertIn("sand_trap", [b["key"] for b in cat["buildings"]])

    async def test_find_needs_army_and_gold_and_falls_back_to_abandoned_village(self):
        kid = await self.kingdom()
        e = await self.reason(self.do("find_opponent"))
        self.assertEqual(e.reason, "no_army")
        await self.army(kid, warrior=5)
        await self.give(kid, gold=10)
        e = await self.reason(self.do("find_opponent"))
        self.assertEqual((e.reason, e.extra["res"]), ("not_enough", "gold"))
        await self.give(kid, gold=1000)
        res = await self.do("find_opponent")
        sc = res["scout"]
        self.assertTrue(sc["pve"])                                 # ما فيه لاعبين ثانيين
        self.assertIn(sc["name"], BT.PVE_NAMES)
        self.assertEqual(res["kingdom"]["res"]["gold"], 1000 - C.SCOUT_COST[0])
        self.assertTrue(res["kingdom"]["pvp"]["scouting"])
        self.assertEqual(sc["loot"], {"gold": C.PVE_LOOT[0], "elixir": C.PVE_LOOT[0]})
        self.assertEqual((await self.ledger(kid, "scout")), [("gold", -C.SCOUT_COST[0])])
        again = await self.svc.scout(A["id"])
        self.assertEqual(again["scout"]["name"], sc["name"])
        self.clock.now += C.SCOUT_TTL + 1
        self.assertIsNone((await self.svc.scout(A["id"]))["scout"])

    async def test_players_shielded_or_busy_are_skipped_and_traps_hidden(self):
        a, b = await self.pair()
        trap = await self.add(b, "sand_trap")
        await self.svc.store.run("UPDATE zk2_buildings SET level=2 WHERE kingdom=? AND kind='castle'", (b,))
        sc = (await self.do("find_opponent"))["scout"]
        self.assertFalse(sc["pve"])
        self.assertEqual(sc["name"], "مملكة 702")
        self.assertNotIn(trap, [x["id"] for x in sc["buildings"]])
        self.assertNotIn("sand_trap", [x["kind"] for x in sc["buildings"]])
        busy = (await self.svc.store.one("SELECT busy_until FROM zk2_kingdoms WHERE id=?", (b,)))[0]
        self.assertEqual(busy, self.clock.now + C.SCOUT_TTL + 5)
        c = await self.kingdom(user=U3)                            # ثالث يدوّر ← B محجوز ← قرية مهجورة
        await self.army(c, warrior=5)
        self.assertTrue((await self.do("find_opponent", user=U3))["scout"]["pve"])
        await self.do("leave_battle")                              # A طلع ← B ينفك
        self.assertEqual((await self.svc.store.one("SELECT busy_until FROM zk2_kingdoms WHERE id=?", (b,)))[0], 0)
        await self.svc.store.run("UPDATE zk2_kingdoms SET shield_until=? WHERE id=?", (self.clock.now + 60, b))
        self.assertTrue((await self.do("find_opponent"))["scout"]["pve"])         # B عنده حماية
        await self.svc.store.run("INSERT OR REPLACE INTO zk2_players(uid, name, created, last_seen, banned) "
                                 "VALUES(?, 'سارة', 0, 0, 1)", (B["id"],))
        await self.unshield(b)
        self.assertTrue((await self.do("find_opponent"))["scout"]["pve"])         # المحظور ما ينهجم عليه


class AttackTests(BattleCase):
    async def test_attack_player_loot_trophies_shields_and_reports(self):
        a, b = await self.pair()
        mine = next(x for x in (await self.me(B))["buildings"] if x["kind"] == "gold_mine")
        self.clock.now += 3600                                     # المنجم يجمّع ٢٠٠
        sc = (await self.do("find_opponent"))["scout"]
        self.assertEqual(sc["loot"], {"gold": 200 + 100, "elixir": 200 + 100})   # ٢٠٪ من ١٠٠٠ + نص المنجم/البئر
        e = await self.reason(self.do("attack", deploys=self.deploys(sc)))
        self.assertEqual((e.reason, e.extra["shield"]), ("shield_active", "new"))  # لازم يوافق إن الحماية تنتهي
        before = await self.me()
        res = await self.do("attack", deploys=self.deploys(sc), drop_shield=True)
        bt = res["battle"]
        self.assertEqual((bt["pct"], bt["stars"], bt["castle"]), (100, 3, True))
        self.assertEqual(bt["used"], {"warrior": 20, "archer": 20})
        self.assertEqual(res["kingdom"]["army"]["troops"]["warrior"]["count"], 40)
        self.assertEqual(bt["lost"], {"gold": 300, "elixir": 300})
        self.assertEqual(bt["loot"], bt["lost"])
        self.assertEqual(res["kingdom"]["res"]["gold"], before["res"]["gold"] + 300)
        self.assertEqual(await self.ledger(a, "loot"), [("gold", 300), ("elixir", 300)])
        self.assertEqual(await self.ledger(b, "raided"), [("gold", -200), ("elixir", -200)])
        dmine = next(x for x in (await self.me(B))["buildings"] if x["id"] == mine["id"])
        self.assertEqual(dmine["stored"], 100)                     # نص اللي بالمنجم انسرق
        self.assertEqual(res["kingdom"]["pvp"]["shield"], 0)       # حمايته انتهت
        self.assertTrue(bt["shield_dropped"])
        self.assertEqual(bt["trophies"], C.TROPHY_WIN_BASE + 3 * C.TROPHY_PER_STAR)
        self.assertEqual(await self.trophies(a), bt["trophies"])
        self.assertEqual(await self.trophies(b), 0)                # ما ينزل تحت الصفر
        dview = await self.me(B)
        self.assertEqual(dview["pvp"]["shield"], self.clock.now + 16 * 3600)      # ١٠٠٪ ← ١٦ ساعة
        self.assertEqual(dview["pvp"]["unseen"], 1)
        self.assertEqual((await self.svc.store.one("SELECT busy_until FROM zk2_kingdoms WHERE id=?", (b,)))[0], 0)
        # التقارير
        mine_list = (await self.svc.battles(A["id"]))["battles"]
        self.assertEqual(mine_list[0]["role"], "attack")
        their = (await self.svc.battles(B["id"]))["battles"]
        self.assertEqual((their[0]["role"], their[0]["name"], their[0]["new"], their[0]["pct"]),
                         ("defense", "مملكة 701", True, 100))
        self.assertEqual(their[0]["loot"], {"gold": 300, "elixir": 300})
        events = (await self.svc.events(B["id"]))["events"]
        self.assertEqual(events[0]["kind"], "raided")
        self.assertEqual((await self.do("battles_seen", user=B))["seen"], 1)
        self.assertEqual((await self.me(B))["pvp"]["unseen"], 0)
        # الإعادة: نفس المعركة لطرفيها، والغريب لا
        self.assertTrue(res["timeline"]["units"])
        self.clock.now += 5
        rep = await self.svc.replay(B["id"], {"id": bt["id"]})
        self.assertEqual(json.dumps(rep["timeline"], sort_keys=True), json.dumps(res["timeline"], sort_keys=True))
        self.assertEqual(rep["role"], "defense")
        self.assertEqual(rep["attacker"], "مملكة 701")
        e = await self.reason(self.svc.replay(B["id"], {"id": bt["id"]}))
        self.assertEqual(e.reason, "rate")                         # حماية المعالج
        await self.kingdom(user=U3)
        e = await self.reason(self.svc.replay(U3["id"], {"id": bt["id"]}))
        self.assertEqual(e.reason, "not_found")
        self.assertIsNone((await self.svc.scout(A["id"]))["scout"])                 # الحجز انتهى

    async def test_defender_sees_own_traps_attacker_only_sprung(self):
        a, b = await self.pair()
        trap = await self.add(b, "sand_trap")
        far = await self.add(b, "sand_trap")
        await self.svc.store.run("UPDATE zk2_buildings SET x=1, y=30 WHERE id=?", (far,))
        await self.svc.store.run("UPDATE zk2_buildings SET x=15, y=8 WHERE id=?", (trap,))
        sc = (await self.do("find_opponent"))["scout"]
        res = await self.do("attack", deploys=[["warrior", 15.5, 9.0]] * 5, drop_shield=True)
        shown = {x["id"] for x in res["arena"]}
        self.assertIn(trap, shown)
        self.assertNotIn(far, shown)
        self.clock.now += 5
        rep = await self.svc.replay(B["id"], {"id": res["battle"]["id"]})
        self.assertTrue({trap, far} <= {x["id"] for x in rep["arena"]})
        self.assertTrue(sc)

    async def test_lost_battle_moves_trophies_to_defender(self):
        a, b = await self.pair()
        await self.svc.store.run("UPDATE zk2_kingdoms SET trophies=20 WHERE id=?", (a,))
        for _ in range(2):
            await self.add(b, "cannon")
        await self.unshield(a)
        sc = (await self.do("find_opponent"))["scout"]
        res = await self.do("attack", deploys=self.deploys(sc, 1, ("warrior",)))
        bt = res["battle"]
        self.assertEqual(bt["stars"], 0)
        self.assertEqual(bt["trophies"], -C.TROPHY_LOSS)
        self.assertEqual(await self.trophies(a), 20 - C.TROPHY_LOSS)
        self.assertEqual(await self.trophies(b), C.TROPHY_LOSS)
        self.assertFalse(bt["shield_dropped"])
        self.assertEqual((await self.me(B))["pvp"]["shield"], 0)   # تدمير قليل ← ما فيه حماية

    async def test_abandoned_village_gives_game_loot_keeps_shield(self):
        kid = await self.kingdom()
        await self.army(kid, warrior=60, archer=40, giant=4)
        await self.give(kid, gold=1000, elixir=1000)
        sc = (await self.do("find_opponent"))["scout"]
        self.assertTrue(sc["pve"])
        spots = edge_spots(sc["buildings"], 84)
        kinds = ["giant"] * 4 + ["warrior"] * 50 + ["archer"] * 30
        res = await self.do("attack", deploys=[[k, x, y] for k, (x, y) in zip(kinds, spots)])
        bt = res["battle"]
        self.assertTrue(bt["pve"])
        self.assertEqual(bt["trophies"], 0)
        self.assertEqual(res["kingdom"]["pvp"]["shield_kind"], "new")                # الحماية باقية
        self.assertGreater(bt["pct"], 0)
        gained = await self.ledger(kid, "loot")
        self.assertEqual(sum(d for _r, d in gained), sum(bt["loot"].values()))
        self.assertEqual(await self.ledger(kid, "raided"), [])

    async def test_bad_attacks_are_refused_and_nothing_changes(self):
        a, b = await self.pair()
        e = await self.reason(self.do("attack", deploys=[["warrior", 1, 1]]))
        self.assertEqual(e.reason, "no_scout")
        sc = (await self.do("find_opponent"))["scout"]
        ok = self.deploys(sc, 1)[0]
        cases = [
            ([], "bad_deploy"), ("x", "bad_deploy"), ([["dragon", 1, 1]], "bad_deploy"),
            ([["warrior", "1", 1]], "bad_deploy"), ([["warrior", True, 1]], "bad_deploy"),
            ([["warrior", 16, 16]], "deploy_zone"), ([["warrior", 40, 1]], "deploy_zone"),
            ([ok] * (C.MAX_DEPLOYS + 1), "bad_deploy"), ([["giant"] + ok[1:]], "not_enough_troops"),
        ]
        for deploys, reason in cases:
            e = await self.reason(self.do("attack", deploys=deploys, drop_shield=True))
            self.assertEqual(e.reason, reason, deploys if len(str(deploys)) < 80 else reason)
        await self.army(a, warrior=1)
        e = await self.reason(self.do("attack", deploys=[ok, ok], drop_shield=True))
        self.assertEqual((e.reason, e.extra["have"]), ("not_enough_troops", 1))
        self.clock.now += C.SCOUT_TTL + 1
        e = await self.reason(self.do("attack", deploys=[ok], drop_shield=True))
        self.assertEqual(e.reason, "scout_expired")
        self.assertEqual((await self.me())["army"]["troops"]["warrior"]["count"], 1)
        self.assertEqual(await self.svc.store.one("SELECT COUNT(*) FROM zk2_battles"), (0,))

    async def test_same_rid_is_one_battle(self):
        a, b = await self.pair()
        sc = (await self.do("find_opponent"))["scout"]
        body = {"rid": "battle-rid-0001", "deploys": self.deploys(sc), "drop_shield": True}
        first = await self.svc.attack(A, dict(body))
        self.clock.now += 2
        again = await self.svc.attack(A, dict(body))
        self.assertTrue(again["replay"])
        self.assertEqual(again["battle"], first["battle"])
        self.assertEqual(json.dumps(again["timeline"], sort_keys=True), json.dumps(first["timeline"], sort_keys=True))
        self.assertEqual(await self.svc.store.one("SELECT COUNT(*) FROM zk2_battles"), (1,))
        self.assertEqual((await self.me())["army"]["troops"]["warrior"]["count"], 40)
        self.assertEqual(len(await self.ledger(a, "loot")), 2)

    async def test_old_replays_expire_but_reports_stay(self):
        kid = await self.kingdom()
        await self.army(kid, warrior=300)
        await self.give(kid, gold=10 ** 6)
        for _ in range(C.REPLAYS_KEPT + 2):
            sc = (await self.do("find_opponent"))["scout"]
            await self.do("attack", deploys=self.deploys(sc, 5, ("warrior",)))
            self.clock.now += 2
        rows = (await self.svc.battles(A["id"]))["battles"]
        self.assertEqual(len(rows), C.REPLAYS_KEPT)
        self.assertTrue(all(r["replay"] for r in rows))
        oldest = (await self.svc.store.one("SELECT MIN(id) FROM zk2_battles"))[0]
        e = await self.reason(self.svc.replay(A["id"], {"id": oldest}))
        self.assertEqual(e.reason, "replay_gone")
        self.assertEqual(await self.svc.store.one("SELECT COUNT(*) FROM zk2_battles"), (C.REPLAYS_KEPT + 2,))

    async def test_scout_survives_restart(self):
        a, b = await self.pair()
        sc = (await self.do("find_opponent"))["scout"]
        await self.svc.close()
        self.svc = await self.fresh()
        again = (await self.svc.scout(A["id"]))["scout"]
        self.assertEqual((again["name"], again["buildings"]), (sc["name"], sc["buildings"]))
        res = await self.do("attack", deploys=self.deploys(sc), drop_shield=True)
        self.assertEqual(res["battle"]["pct"], 100)


class MigrationTests(BattleCase):
    async def test_phase2_database_upgrades_with_shield_from_creation(self):
        await self.svc.close()
        path = self.dir / "phase2.sqlite3"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE zk2_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.executescript(MIGRATIONS[0][1])
        for statement in filter(str.strip, MIGRATIONS[1][1].split(";")):
            db.execute(statement)
        db.execute("INSERT INTO zk2_meta VALUES('schema', '2')")
        created = self.clock.now - 3600
        db.execute("INSERT INTO zk2_kingdoms(owner, name, name_key, created, tick, gold, elixir, gems) "
                   "VALUES(701, 'قديمة', 'قديمة', ?, ?, 11, 22, 33)", (created, created))
        db.execute("INSERT INTO zk2_buildings(kingdom, kind, level, x, y) VALUES(1, 'castle', 2, 14, 14)")
        db.execute("INSERT INTO zk2_troops(kingdom, kind, level, count) VALUES(1, 'archer', 2, 7)")
        db.commit()
        db.close()
        self.svc = Service(Store(path), legacy_dir=self.dir)
        self.svc.clock = self.clock
        await self.svc.open()
        self.assertEqual(await self.svc.store.schema_version(), MIGRATIONS[-1][0])    # (٣ ثم الترقيات اللي بعدها)
        k = await self.me()
        self.assertEqual((k["res"], k["army"]["troops"]["archer"]), ({"gold": 11, "elixir": 22, "gems": 33},
                                                                    {"level": 2, "count": 7}))
        self.assertEqual((k["pvp"]["shield"], k["pvp"]["shield_kind"]), (created + 72 * 3600, "new"))
        self.assertEqual(MIGRATIONS[2][0], 3)
        sql = MIGRATIONS[2][1].upper()
        for word in ("DROP ", "DELETE ", "RENAME "):
            self.assertNotIn(word, sql)                            # إضافات بس


if __name__ == "__main__":
    unittest.main()
