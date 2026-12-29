"""ZEENA KINGDOM v2 — المرحلة 2 (الجيش): التدريب والطابور، سعة المعسكرات، المختبر، التسريح، التشكيلات،
منع التكرار، الحفظ بعد الريستارت، الترقية من قاعدة المرحلة 1 بدون فقد بيانات، ورفض المدخلات الغلط."""
from __future__ import annotations

import sqlite3
import unittest

from test_kingdom_v2_service import A, B, Case

from zina.kingdom import army as AR
from zina.kingdom import config as C
from zina.kingdom.service import Service, fits
from zina.kingdom.store import MIGRATIONS, Store


class ArmyCase(Case):
    async def kingdom(self, barracks=1, camps=(1,), lab=0, castle=None, elixir=100000, gems=5000, user=A):
        res = await self.make(user, name="مملكة " + str(user["id"]))
        kid = res["kingdom"]["id"]
        await self.give(kid, elixir=elixir, gems=gems)
        layout = []
        if barracks is not None:
            layout.append(("barracks", barracks))
        layout += [("army_camp", lv) for lv in camps]
        if lab:
            layout.append(("laboratory", lab))
        rows = [{"id": b["id"], "kind": b["kind"], "x": b["x"], "y": b["y"]} for b in res["kingdom"]["buildings"]]
        for kind, level in layout:
            x, y = next((x, y) for y in range(C.GRID) for x in range(C.GRID) if fits(rows, kind, x, y))
            bid = await self.svc.store.run(
                "INSERT INTO zk2_buildings(kingdom, kind, level, x, y, rot, job, job_start, job_end, job_paid, held, "
                "since) VALUES(?,?,?,?,?,0,'',0,0,'{}',0,?)", (kid, kind, level, x, y, self.clock.now))
            rows.append({"id": bid, "kind": kind, "x": x, "y": y})
        if castle:
            await self.svc.store.run("UPDATE zk2_buildings SET level=? WHERE kingdom=? AND kind='castle'", (castle, kid))
        return kid

    async def me(self, user=A):
        return (await self.svc.login(user))["kingdom"]

    async def ledger(self, kid, reason):
        return await self.svc.store.all("SELECT res, delta FROM zk2_ledger WHERE kingdom=? AND reason=? ORDER BY id",
                                        (kid, reason))


class CatalogArmyTests(unittest.TestCase):
    def test_six_troops_with_rising_levels_and_unlock_order(self):
        self.assertEqual(C.check_catalog(), [])
        self.assertEqual(set(C.TROOPS), {"warrior", "archer", "giant", "wizard", "knight", "healer"})
        unlocks = [C.troop_unlock_barracks(k) for k in C.TROOP_ORDER]
        self.assertEqual(unlocks, sorted(unlocks))
        self.assertEqual(unlocks[0], 1)
        for kind, t in C.TROOPS.items():
            for key in ("name", "emoji", "housing", "time", "speed", "range", "target", "desc", "ability", "levels"):
                self.assertIn(key, t, kind)
            self.assertEqual(t["levels"][0]["lab"], 0, kind)          # المستوى 1 ما يحتاج مختبر
        self.assertGreater(C.TROOPS["healer"]["levels"][0]["heal"], 0)
        self.assertEqual(C.TROOPS["healer"]["levels"][0]["dps"], 0)

    def test_progress_is_pure_and_stalls_when_no_space(self):
        q = [{"id": 1, "kind": "warrior", "count": 5, "each": 20.0}]
        trained, left, since = AR.progress(q, 100.0, 165.0, free=10)
        self.assertEqual((trained, left[1], since), ({"warrior": 3}, 2, 160.0))
        self.assertEqual(q[0]["count"], 5)                             # ما يعدّل الأصل
        trained, left, since = AR.progress(q, 100.0, 1000.0, free=2)   # مكان لاثنين بس ← يوقف
        self.assertEqual((trained, left[1], since), ({"warrior": 2}, 3, 1000.0))
        self.assertAlmostEqual(AR.queue_remaining(q, 100.0, 105.0), 95.0)


class TrainTests(ArmyCase):
    async def test_train_pays_queues_and_finishes_over_time(self):
        kid = await self.kingdom()
        res = await self.do("train", kind="warrior", count=3)
        self.assertEqual(res["cost"], 75)
        self.assertEqual(res["kingdom"]["res"]["elixir"], 100000 - 75)
        army = res["kingdom"]["army"]
        self.assertEqual((army["capacity"], army["used"], army["queued"]), (20, 0, 3))
        self.assertEqual(army["queue"][0]["count"], 3)
        self.assertAlmostEqual(army["remaining"], 60)
        self.assertEqual(await self.ledger(kid, "train"), [("elixir", -75)])
        self.clock.now += 45
        k = await self.me()
        self.assertEqual(k["army"]["troops"]["warrior"]["count"], 2)
        self.assertEqual(k["army"]["queue"][0]["count"], 1)
        self.clock.now += 15
        me = await self.svc.login(A)
        self.assertEqual(me["kingdom"]["army"]["troops"]["warrior"]["count"], 3)
        self.assertEqual(me["kingdom"]["army"]["queue"], [])
        self.assertIn({"job": "trained", "troops": {"warrior": 1}}, me["done"])
        events = [e["kind"] for e in (await self.svc.events(A["id"]))["events"]]
        self.assertIn("trained", events)

    async def test_camp_capacity_limits_army_plus_queue(self):
        await self.kingdom(camps=(1,))
        e = await self.reason(self.do("train", kind="warrior", count=21))
        self.assertEqual((e.reason, e.extra["free"], e.extra["need"]), ("housing", 20, 21))
        await self.do("train", kind="warrior", count=20)
        e = await self.reason(self.do("train", kind="warrior", count=1))
        self.assertEqual((e.reason, e.extra["free"]), ("housing", 0))
        self.clock.now += 400
        k = await self.me()
        self.assertEqual((k["army"]["used"], k["army"]["queued"]), (20, 0))
        e = await self.reason(self.do("train", kind="warrior", count=1))
        self.assertEqual(e.reason, "housing")

    async def test_two_camps_add_up_and_unfinished_camp_does_not_count(self):
        kid = await self.kingdom(camps=(2, 1))
        self.assertEqual((await self.me())["army"]["capacity"], 30 + 20)
        await self.svc.store.run("UPDATE zk2_buildings SET level=0, job='build', job_end=? WHERE kingdom=? AND "
                                 "kind='army_camp' AND level=1", (self.clock.now + 999, kid))
        self.assertEqual((await self.me())["army"]["capacity"], 30)

    async def test_barracks_level_unlocks_troops(self):
        await self.kingdom(barracks=1)
        e = await self.reason(self.do("train", kind="archer", count=1))
        self.assertEqual((e.reason, e.extra["barracks"]), ("troop_locked", 2))
        await self.svc.store.run("UPDATE zk2_buildings SET level=6 WHERE kind='barracks'")
        await self.do("train", kind="knight", count=1)

    async def test_no_barracks_or_unfinished_barracks_cannot_train(self):
        kid = await self.kingdom(barracks=None)
        self.assertEqual((await self.reason(self.do("train", kind="warrior", count=1))).reason, "no_barracks")
        await self.svc.store.run(
            "INSERT INTO zk2_buildings(kingdom, kind, level, x, y, job, job_end) VALUES(?, 'barracks', 0, 0, 0, "
            "'build', ?)", (kid, self.clock.now + 500))
        self.assertEqual((await self.reason(self.do("train", kind="warrior", count=1))).reason, "no_barracks")

    async def test_not_enough_elixir_changes_nothing(self):
        kid = await self.kingdom(elixir=60)
        e = await self.reason(self.do("train", kind="warrior", count=3))
        self.assertEqual((e.reason, e.extra["res"], e.extra["need"]), ("not_enough", "elixir", 15))
        k = await self.me()
        self.assertEqual((k["res"]["elixir"], k["army"]["queue"]), (60, []))
        self.assertEqual(await self.ledger(kid, "train"), [])

    async def test_queue_merges_same_kind_and_has_a_limit(self):
        await self.kingdom(barracks=2, camps=(2,))
        await self.do("train", kind="warrior", count=1)
        res = await self.do("train", kind="warrior", count=2)
        self.assertEqual([(q["kind"], q["count"]) for q in res["kingdom"]["army"]["queue"]], [("warrior", 3)])
        for i in range(C.MAX_QUEUE_ITEMS - 1):
            await self.do("train", kind="archer" if i % 2 == 0 else "warrior", count=1)
        e = await self.reason(self.do("train", kind="warrior", count=1))     # (الأخير رامية ← عنصر جديد)
        self.assertEqual(e.reason, "queue_full")
        await self.do("train", kind="archer", count=1)                          # نفس الأخير ← ينضم له عادي

    async def test_units_run_one_after_another_across_kinds(self):
        await self.kingdom(barracks=3, camps=(2,))
        await self.do("train", kind="giant", count=1)                 # 90ث
        await self.do("train", kind="warrior", count=2)               # 20ث لكل واحد
        self.clock.now += 100
        k = await self.me()
        self.assertEqual((k["army"]["troops"]["giant"]["count"], k["army"]["troops"]["warrior"]["count"]), (1, 0))
        self.clock.now += 30
        self.assertEqual((await self.me())["army"]["troops"]["warrior"]["count"], 2)

    async def test_untrain_refunds_exact_cost_and_restarts_next_item(self):
        kid = await self.kingdom(barracks=3, camps=(2,))
        await self.do("train", kind="giant", count=1)
        res = await self.do("train", kind="warrior", count=4)
        giant, warriors = res["kingdom"]["army"]["queue"]
        await self.give(kid, elixir=0)                                # (تحت حد المخزن عشان نشوف المبلغ كامل)
        self.clock.now += 50                                          # الجاير نص طريقه
        res = await self.do("untrain", id=warriors["id"], count=1)
        self.assertEqual(res["refund"], {"elixir": 25})
        self.assertEqual(res["kingdom"]["army"]["queue"][1]["count"], 3)
        res = await self.do("untrain", id=giant["id"])
        self.assertEqual(res["refund"], {"elixir": 250})
        self.assertEqual(res["kingdom"]["army"]["since"], self.clock.now)   # المحارب يبدأ الحين
        self.assertEqual(await self.ledger(kid, "untrain"), [("elixir", 25), ("elixir", 250)])
        self.assertEqual((await self.reason(self.do("untrain", id=giant["id"]))).reason, "not_found")

    async def test_untrain_refund_is_capped_by_storage(self):
        kid = await self.kingdom(elixir=1000)
        await self.do("train", kind="warrior", count=4)              # 100
        k = await self.me()
        await self.give(kid, elixir=k["cap"]["elixir"] - 10)
        res = await self.do("untrain", id=k["army"]["queue"][0]["id"])
        self.assertEqual(res["refund"], {"elixir": 10})

    async def test_speedup_finishes_queue_for_gems(self):
        kid = await self.kingdom(barracks=3, camps=(2,))
        await self.do("train", kind="giant", count=2)                # 180ث
        self.clock.now += 30
        gems = C.speedup_gems(150)
        e = await self.reason(self.do("speedup_train", max_gems=gems - 1))
        self.assertEqual((e.reason, e.extra["gems"]), ("price_changed", gems))
        res = await self.do("speedup_train", max_gems=gems)
        self.assertEqual(res["gems"], gems)
        self.assertEqual(res["kingdom"]["army"]["troops"]["giant"]["count"], 2)
        self.assertEqual(res["kingdom"]["army"]["queue"], [])
        self.assertEqual(await self.ledger(kid, "speedup_train"), [("gems", -gems)])
        self.assertEqual((await self.reason(self.do("speedup_train"))).reason, "not_busy")

    async def test_training_continues_after_restart(self):
        await self.kingdom()
        await self.do("train", kind="warrior", count=5)
        await self.svc.close()
        self.clock.now += 3600
        self.svc = await self.fresh()
        k = await self.me()
        self.assertEqual((k["army"]["troops"]["warrior"]["count"], k["army"]["queue"]), (5, []))

    async def test_same_rid_trains_and_charges_once(self):
        kid = await self.kingdom()
        body = {"rid": "same-train-rid-1", "kind": "warrior", "count": 2}
        first = await self.svc.train(A, dict(body))
        again = await self.svc.train(A, dict(body))
        self.assertTrue(again["replay"])
        self.assertEqual(again["kingdom"]["army"]["queue"][0]["count"], 2)
        self.assertEqual(first["kingdom"]["res"]["elixir"], again["kingdom"]["res"]["elixir"])
        self.assertEqual(await self.ledger(kid, "train"), [("elixir", -50)])

    async def test_bad_inputs_are_rejected(self):
        await self.kingdom()
        for count in (0, 51, "5", True, 2.0, None, -1):
            self.assertEqual((await self.reason(self.do("train", kind="warrior", count=count))).reason, "bad_request",
                             count)
        for kind in ("dragon", "", None, 5, "__proto__"):
            self.assertEqual((await self.reason(self.do("train", kind=kind, count=1))).reason, "unknown_troop", kind)
        self.assertEqual((await self.reason(self.do("untrain", id="1"))).reason, "bad_request")
        self.assertEqual((await self.reason(self.do("save_preset", slot=3, army={"warrior": 1}))).reason,
                         "bad_request")
        self.assertEqual((await self.reason(self.do("save_preset", slot=0, army={"warrior": -1}))).reason,
                         "bad_request")
        self.assertEqual((await self.reason(self.do("save_preset", slot=0, army={"dragon": 1}))).reason,
                         "unknown_troop")
        self.assertEqual((await self.reason(self.do("save_preset", slot=0, army=["warrior"]))).reason, "bad_request")

    async def test_players_do_not_see_each_others_army(self):
        await self.kingdom(user=A)
        await self.kingdom(user=B)
        await self.do("train", user=A, kind="warrior", count=2)
        k = await self.me(B)
        self.assertEqual((k["army"]["queue"], k["res"]["elixir"]), ([], 100000))
        qid = (await self.me(A))["army"]["queue"][0]["id"]
        self.assertEqual((await self.reason(self.do("untrain", user=B, id=qid))).reason, "not_found")

    async def test_dismiss_removes_ready_troops_without_refund(self):
        kid = await self.kingdom()
        await self.do("train", kind="warrior", count=3)
        self.clock.now += 60
        res = await self.do("dismiss", kind="warrior", count=2)
        self.assertEqual(res["kingdom"]["army"]["troops"]["warrior"]["count"], 1)
        self.assertEqual(await self.ledger(kid, "dismiss"), [])
        self.assertEqual((await self.reason(self.do("dismiss", kind="warrior", count=2))).reason, "bad_request")
        self.assertEqual((await self.reason(self.do("dismiss", kind="archer", count=1))).reason, "nothing")


class LabTests(ArmyCase):
    async def test_research_raises_level_and_future_training_price(self):
        kid = await self.kingdom(lab=1, castle=4)
        res = await self.do("research", kind="warrior")
        nxt = C.troop_level("warrior", 2)
        self.assertEqual(res["level"], 2)
        self.assertEqual(res["kingdom"]["army"]["research"]["kind"], "warrior")
        self.assertEqual(await self.ledger(kid, "research"), [("elixir", -nxt["research"])])
        self.assertEqual((await self.reason(self.do("research", kind="warrior"))).reason, "research_busy")
        lab = self.first(res["kingdom"], "laboratory")
        self.assertEqual((await self.reason(self.do("upgrade", id=lab["id"]))).reason, "lab_researching")
        self.clock.now += nxt["rtime"]
        me = await self.svc.login(A)
        self.assertIn({"job": "research", "troop": "warrior", "level": 2}, me["done"])
        self.assertEqual(me["kingdom"]["army"]["troops"]["warrior"]["level"], 2)
        self.assertIsNone(me["kingdom"]["army"]["research"])
        res = await self.do("train", kind="warrior", count=1)
        self.assertEqual(res["cost"], nxt["train"])
        e = await self.reason(self.do("research", kind="warrior"))              # المستوى 3 يحتاج مختبر 2
        self.assertEqual((e.reason, e.extra["lab"]), ("lab_required", 2))

    async def test_research_needs_a_ready_idle_lab_and_an_unlocked_troop(self):
        kid = await self.kingdom()
        self.assertEqual((await self.reason(self.do("research", kind="warrior"))).reason, "no_lab")
        await self.svc.store.run("DELETE FROM zk2_buildings WHERE kingdom=? AND kind='army_camp'", (kid,))
        kid2 = await self.kingdom(user=B, lab=1, castle=3)
        e = await self.reason(self.do("research", user=B, kind="giant"))
        self.assertEqual((e.reason, e.extra["barracks"]), ("troop_locked", 3))
        await self.svc.store.run("UPDATE zk2_buildings SET job='upgrade', job_end=? WHERE kingdom=? AND "
                                 "kind='laboratory'", (self.clock.now + 999, kid2))
        self.assertEqual((await self.reason(self.do("research", user=B, kind="warrior"))).reason, "lab_busy")

    async def test_cancel_research_refunds_half_and_speedup_finishes(self):
        kid = await self.kingdom(lab=1, castle=3)
        cost = C.troop_level("warrior", 2)["research"]
        await self.do("research", kind="warrior")
        await self.give(kid, elixir=0)
        res = await self.do("cancel_research")
        self.assertEqual(res["refund"], {"elixir": int(cost * C.CANCEL_REFUND)})
        self.assertEqual(res["kingdom"]["army"]["troops"]["warrior"]["level"], 1)
        await self.give(kid, elixir=100000)
        await self.do("research", kind="warrior")
        self.clock.now += 100
        gems = C.speedup_gems(C.troop_level("warrior", 2)["rtime"] - 100)
        res = await self.do("speedup_research", max_gems=gems)
        self.assertEqual(res["kingdom"]["army"]["troops"]["warrior"]["level"], 2)
        self.assertEqual(await self.ledger(kid, "speedup_research"), [("gems", -gems)])
        self.assertEqual((await self.reason(self.do("cancel_research"))).reason, "not_busy")


class PresetTests(ArmyCase):
    async def test_save_and_train_only_what_is_missing(self):
        await self.kingdom(barracks=2, camps=(2,))
        res = await self.do("save_preset", slot=0, name="  هجوم <b>سريع</b> ", army={"warrior": 10, "archer": 5,
                                                                                     "giant": 0})
        self.assertEqual(res["name"], "هجوم bسريع/b")
        presets = res["kingdom"]["army"]["presets"]
        self.assertEqual(presets, [{"slot": 0, "name": "هجوم bسريع/b", "army": {"warrior": 10, "archer": 5}}])
        await self.do("train", kind="warrior", count=4)
        res = await self.do("train_preset", slot=0)
        self.assertEqual(res["queued"], {"warrior": 6, "archer": 5})
        self.assertEqual(res["cost"], 6 * 25 + 5 * 50)
        self.assertEqual((await self.reason(self.do("train_preset", slot=0))).reason, "army_ready")
        self.assertEqual((await self.reason(self.do("train_preset", slot=1))).reason, "not_found")
        res = await self.do("save_preset", slot=0, army={})
        self.assertEqual(res["kingdom"]["army"]["presets"], [])

    async def test_preset_bigger_than_camps_or_locked_troop_is_refused(self):
        await self.kingdom(barracks=1, camps=(1,))
        e = await self.reason(self.do("save_preset", slot=1, army={"warrior": 21}))
        self.assertEqual((e.reason, e.extra["free"]), ("housing", 20))
        await self.do("save_preset", slot=1, army={"archer": 2})
        e = await self.reason(self.do("train_preset", slot=1))
        self.assertEqual(e.reason, "troop_locked")
        self.assertEqual((await self.me())["army"]["queue"], [])


class MigrationTests(ArmyCase):
    async def test_phase1_database_upgrades_without_losing_anything(self):
        await self.svc.close()
        path = self.dir / "phase1.sqlite3"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE zk2_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.executescript(MIGRATIONS[0][1])
        db.execute("INSERT INTO zk2_meta VALUES('schema', '1')")
        db.execute("INSERT INTO zk2_kingdoms(owner, name, name_key, created, tick, gold, elixir, gems) "
                   "VALUES(701, 'قديمة', 'قديمة', 1, 1, 11, 22, 33)")
        db.execute("INSERT INTO zk2_buildings(kingdom, kind, level, x, y) VALUES(1, 'castle', 2, 14, 14)")
        db.commit()
        db.close()
        self.svc = Service(Store(path), legacy_dir=self.dir)
        self.svc.clock = self.clock
        await self.svc.open()
        self.assertEqual(await self.svc.store.schema_version(), MIGRATIONS[-1][0])
        k = await self.me()
        self.assertEqual((k["name"], k["res"], k["castle"]), ("قديمة", {"gold": 11, "elixir": 22, "gems": 33}, 2))
        self.assertEqual(k["army"]["capacity"], 0)
        self.assertEqual(k["army"]["troops"]["warrior"], {"level": 1, "count": 0})
        await self.svc.close()
        self.svc = Service(Store(path), legacy_dir=self.dir)          # فتح ثاني ← ما يعيد الترقية
        self.svc.clock = self.clock
        await self.svc.open()
        self.assertEqual((await self.me())["res"]["gold"], 11)


if __name__ == "__main__":
    unittest.main()
