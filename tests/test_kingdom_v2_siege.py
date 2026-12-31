"""ZEENA KINGDOM v2 — آلات الحصار وورشتها + VIP بنجوم تلجرام.

المحرك: المنجنيق يضرب الدفاعات من برا مداها (وما يضرب غيرها)، الكبش يروح للقلعة ويكسر الأسوار بضرر مضاعف،
مدفع الحصار ضرر منطقة، قوة VIP بالأرقام، درع الرمال، والمدخلات القديمة نفس النتيجة.
الخدمة: الورشة (فتح/تخزين/طابور/إلغاء/تسريع)، الهجوم بالآلات وحدها، حد الآلات بكل هجوم، عين الصقر ودرع الرمال
لـVIP بس، الدفع (فحص pre_checkout، تفعيل مرة وحدة لكل رقم عملية، تراكم المدة، الاسترجاع يشيل نفس المدة)،
الفاتورة، ملخص الدخل، الترقية من قاعدة المرحلة 3 بدون فقد بيانات، وراوتر الدفع بالبوت.
"""
from __future__ import annotations

import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_kingdom_v2_battle import BattleCase, edge_spots, snap_of, stats
from test_kingdom_v2_service import A, B

from zina.kingdom import battle as BT
from zina.kingdom import config as C
from zina.kingdom import siege as SG
from zina.kingdom import vip as V
from zina.kingdom.service import Service
from zina.kingdom.store import MIGRATIONS, Store


def siege(kind, level=1, boost=0.0):
    return {kind: BT.siege_stats(kind, level, boost)}


# ═══════════════════════ الأرقام والمحرك ═══════════════════════
class SiegeEngineTests(unittest.TestCase):
    def test_catalog_numbers(self):
        self.assertEqual(C.check_catalog(), [])
        self.assertEqual(C.SIEGE_ORDER, ("catapult", "ram", "siege_cannon"))
        self.assertEqual([C.siege_unlock(k) for k in C.SIEGE_ORDER], [1, 2, 3])
        self.assertEqual(C.unlock_castle("siege_workshop"), 2)
        self.assertFalse(set(C.SIEGE) & set(C.TROOPS))
        top = max(lv["range"] for kind in C.DEFENSES for lv in C.BUILDINGS[kind]["levels"])
        self.assertGreater(C.SIEGE["catapult"]["range"], top)       # يضرب من برا مدى أي دفاع
        st = BT.siege_stats("ram", 9)                                # مستوى الورشة فوق آخر مستوى ← آخر مستوى
        self.assertEqual((st["level"], st["hp"], st["wall"], st["siege"]), (3, 3000, 4.0, True))

    def test_catapult_outranges_defenses_and_only_hits_them(self):
        snap = snap_of((1, "castle", 14, 14), (2, "cannon", 20, 20, 3), (3, "archer_tower", 8, 20, 3))
        res = BT.simulate(snap, siege("catapult"), [["catapult", 31.0, 31.0]])
        s, tl = res["summary"], res["timeline"]
        self.assertEqual(sorted(s["destroyed"]), [2, 3])            # الدفاعات انهدت
        self.assertFalse(s["castle"])                                # والقلعة لا (الدفاعات بس)
        self.assertEqual(tl["shots"], [])                            # ولا طلقة وصلته
        self.assertEqual(tl["units"][0]["h"][-1][1], C.SIEGE["catapult"]["levels"][0]["hp"])
        self.assertLess(s["duration"], C.BATTLE_SECONDS)             # وقف ← المعركة تخلص بدري

    def test_ram_breaks_wall_fast_and_goes_for_castle(self):
        walls = [(10 + i, "wall", 4 + i, 12) for i in range(16)]
        snap = snap_of((1, "castle", 10, 16), (2, "gold_storage", 2, 2), *walls)
        tl = BT.simulate(snap, siege("ram"), [["ram", 12.0, 3.0]])["timeline"]
        targets = [p[3] for p in tl["units"][0]["p"] if p[3] > 0]
        self.assertTrue(10 <= targets[0] <= 25)                      # السور اللي بطريقه أول
        self.assertEqual(targets[1], 1)                              # بعدها القلعة (مو المخزن الأقرب)
        wall_hp = C.level_info("wall", 1)["hp"]
        hits = -(-wall_hp // (C.SIEGE["ram"]["levels"][0]["dps"] * C.SIEGE["ram"]["hit"] * C.SIEGE["ram"]["wall"]))
        fall = dict((bid, t) for t, bid in tl["fall"])
        self.assertLessEqual(fall[targets[0]], hits * C.SIEGE["ram"]["hit"] + 12)
        self.assertIn(1, fall)

    def test_siege_cannon_splash(self):
        snap = snap_of((1, "castle", 24, 24), (2, "gold_storage", 10, 10), (3, "elixir_storage", 13, 10))
        st = siege("siege_cannon")
        tl = BT.simulate(snap, st, [["siege_cannon", 11.5, 1.0]], seconds=8)["timeline"]
        self.assertIn("3", tl["hp"])                                 # الجار انضرب مع الهدف
        self.assertIn("2", tl["hp"])

    def test_vip_boost_and_old_stats_unchanged(self):
        base, vip = BT.troop_stats("knight", 2), BT.troop_stats("knight", 2, C.VIP_POWER)
        self.assertEqual(set(base), {"level", "hp", "dps", "heal", "speed", "range", "target", "splash", "armor", "hit"})
        self.assertEqual(vip["hp"], round(base["hp"] * 1.15))
        self.assertEqual(vip["dps"], round(base["dps"] * 1.15))
        self.assertEqual(BT.troop_stats("healer", 1, 0.15)["heal"], round(C.TROOPS["healer"]["levels"][0]["heal"] * 1.15))
        name, village = BT.pve_village(4, 7)                         # المدخلات القديمة (بدون ward/wall) نفسها
        snap = BT.snapshot_buildings(village)
        army = ["giant"] * 2 + ["warrior"] * 10 + ["archer"] * 10
        deploys = [[k, x, y] for k, (x, y) in zip(army, edge_spots(snap, len(army)))]
        a = BT.simulate(snap, stats(2), deploys)
        b = BT.simulate(snap, stats(2), deploys, None, False)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertNotIn("ward", a["summary"])

    def test_sand_ward_springs_trap_without_damage(self):
        snap = snap_of((1, "castle", 14, 14), (2, "sand_trap", 6, 3))
        deploys = [["warrior", 6.0 + i * 0.2, 0.5] for i in range(5)]
        hurt = BT.simulate(snap, stats(), deploys)
        safe = BT.simulate(snap, stats(), deploys, None, True)
        self.assertEqual(hurt["summary"]["traps"], [2])
        self.assertEqual(safe["summary"]["traps"], [2])              # انفجر (يبان بالإعادة)
        self.assertTrue(safe["summary"]["ward"] and safe["timeline"]["ward"])
        dmg = lambda r: sum(u["hp"] - min(h for _t, h in u["h"]) for u in r["timeline"]["units"])  # noqa: E731
        self.assertGreater(dmg(hurt), 0)
        self.assertEqual(dmg(safe), 0)

    def test_reflow_after_cancel(self):
        q = [{"id": 1, "kind": "ram", "start": 0, "end": 100}, {"id": 2, "kind": "ram", "start": 100, "end": 250}]
        self.assertEqual([(x["start"], x["end"]) for x in SG.reflow(q[1:], 40)], [(40, 190)])   # اللي بعده يبدأ الحين
        self.assertEqual([(x["start"], x["end"]) for x in SG.reflow(q, 40)], [(0, 100), (100, 250)])

    def test_payload(self):
        self.assertEqual(V.parse_payload(V.make_payload("vip30", 701)), ("vip30", 701))
        for bad in ("", None, "zk1:nope:1", "zk1:vip30:x", "other:vip30:1", "zk1:vip30:1:2"):
            self.assertIsNone(V.parse_payload(bad))
        self.assertLessEqual(len(V.make_payload("vipsub", 10 ** 19).encode()), 128)


# ═══════════════════════ الورشة ═══════════════════════
class WorkshopTests(BattleCase):
    async def test_build_queue_store_cancel_speedup(self):
        kid = await self.kingdom(gems=5000, castle=4)              # (مخزن القلعة ٥٠ ألف ← الاسترجاع ما ينقص)
        await self.give(kid, gold=20000)
        e = await self.reason(self.do("build_siege", kind="catapult"))
        self.assertEqual(e.reason, "no_workshop")
        await self.add(kid, "siege_workshop", 1)
        e = await self.reason(self.do("build_siege", kind="ram"))
        self.assertEqual((e.reason, e.extra["workshop"]), ("siege_locked", 2))
        e = await self.reason(self.do("build_siege", kind="tank"))
        self.assertEqual(e.reason, "unknown_siege")
        res = await self.do("build_siege", kind="catapult")
        cost = C.SIEGE["catapult"]["levels"][0]["cost"]
        self.assertEqual(res["kingdom"]["res"]["gold"], 20000 - cost)
        self.assertEqual(await self.ledger(kid, "siege"), [("gold", -cost)])
        res = await self.do("build_siege", kind="catapult")
        q = res["kingdom"]["siege"]["queue"]
        self.assertEqual([x["end"] for x in q], [self.clock.now + 600, self.clock.now + 1200])   # ورا بعض
        self.assertEqual(q[1]["start"], q[0]["end"])
        e = await self.reason(self.do("build_siege", kind="catapult"))
        self.assertEqual((e.reason, e.extra["holds"]), ("siege_full", 2))
        self.clock.now += 601
        sg = (await self.me())["siege"]
        self.assertEqual((sg["machines"]["catapult"], len(sg["queue"])), (1, 1))
        cancel = await self.do("cancel_siege", id=q[1]["id"])
        self.assertEqual(cancel["refund"], {"gold": cost})
        self.assertEqual(cancel["kingdom"]["siege"]["queue"], [])
        await self.do("build_siege", kind="catapult")
        sp = await self.do("speedup_siege", max_gems=10000)
        self.assertEqual(sp["kingdom"]["siege"]["machines"]["catapult"], 2)
        self.assertEqual(sp["gems"], C.speedup_gems(600))
        self.assertTrue(any(d.get("job") == "siege" for d in sp["done"]))
        e = await self.reason(self.do("speedup_siege"))
        self.assertEqual(e.reason, "not_busy")
        events = [x["kind"] for x in (await self.svc.events(A["id"]))["events"]]
        self.assertIn("siege_built", events)

    async def test_queue_survives_restart(self):
        kid = await self.kingdom()
        await self.give(kid, gold=50000)
        await self.add(kid, "siege_workshop", 2)
        await self.do("build_siege", kind="ram")
        await self.svc.close()
        self.svc = await self.fresh()
        self.clock.now += 3600
        sg = (await self.me())["siege"]
        self.assertEqual((sg["machines"]["ram"], sg["level"], sg["holds"]), (1, 2, 3))


# ═══════════════════════ الهجوم بالآلات + VIP ═══════════════════════
class SiegeAttackTests(BattleCase):
    async def vip(self, uid, days=30):
        await self.svc.store.run("INSERT INTO zk2_players(uid, name, created, last_seen, vip_until) VALUES(?, 'x', 0, 0, ?) "
                                 "ON CONFLICT(uid) DO UPDATE SET vip_until=excluded.vip_until",
                                 (uid, self.clock.now + days * 86400))

    async def test_machines_alone_can_attack_and_are_used_up(self):
        kid = await self.kingdom()
        await self.give(kid, gold=5000)
        await self.army(kid, catapult=2, ram=1)
        sc = (await self.do("find_opponent"))["scout"]               # آلات بدون جنود تكفي
        spots = edge_spots(sc["buildings"], 2)
        e = await self.reason(self.do("attack", deploys=[["catapult", *spots[0]], ["ram", *spots[1]]]))
        self.assertEqual((e.reason, e.extra["limit"], e.extra["vip"]), ("siege_limit", 1, False))
        res = await self.do("attack", deploys=[["catapult", *spots[0]]])
        self.assertEqual(res["battle"]["used"], {"catapult": 1})
        self.assertFalse(res["battle"]["vip"])
        self.assertEqual(res["kingdom"]["siege"]["machines"]["catapult"], 1)
        self.assertEqual(res["timeline"]["units"][0]["k"], "catapult")
        rep = await self.svc.replay(A["id"], {"id": res["battle"]["id"]})
        self.assertEqual(rep["timeline"], res["timeline"])

    async def test_vip_two_machines_hawk_eye_ward_and_boost(self):
        kid = await self.kingdom(castle=3)                          # (القرى المهجورة فيها فخاخ من قلعة ٢)
        await self.give(kid, gold=5000)
        await self.army(kid, warrior=10, catapult=2)
        e = await self.reason(self._attack_ward())
        self.assertEqual(e.reason, "vip_only")
        sc = (await self.svc.scout(A["id"]))["scout"]
        self.assertNotIn("traps", sc)                                 # غير VIP: الفخاخ ما تنرسل
        self.assertFalse(sc["hawk"])
        await self.vip(A["id"])
        sc = (await self.svc.scout(A["id"]))["scout"]
        self.assertTrue(sc["hawk"])
        self.assertTrue(sc["traps"])                                  # القرية المهجورة فيها فخاخ (قلعة ≥٢)
        self.assertTrue(all(t["kind"] in C.TRAPS for t in sc["traps"]))
        spots = edge_spots(sc["buildings"], 3)
        res = await self.do("attack", deploys=[["catapult", *spots[0]], ["catapult", *spots[1]],
                                               ["warrior", *spots[2]]], sand_ward=True)
        b = res["battle"]
        self.assertTrue(b["vip"] and b["ward"])
        self.assertEqual(b["used"], {"catapult": 2, "warrior": 1})
        row = await self.svc.store.one("SELECT input FROM zk2_battles WHERE id=?", (b["id"],))
        data = json.loads(row[0])
        self.assertTrue(data["ward"])
        self.assertEqual(data["troops"]["warrior"]["hp"], round(C.TROOPS["warrior"]["levels"][0]["hp"] * 1.15))
        self.assertEqual(data["troops"]["catapult"]["hp"], round(C.SIEGE["catapult"]["levels"][0]["hp"] * 1.15))
        rep = await self.svc.replay(A["id"], {"id": b["id"]})
        self.assertEqual(rep["timeline"], res["timeline"])            # الإعادة بنفس الدرع والقوة

    async def _attack_ward(self):
        sc = (await self.do("find_opponent"))["scout"]
        x, y = edge_spots(sc["buildings"], 1)[0]
        return await self.do("attack", deploys=[["warrior", x, y]], sand_ward=True)

    async def test_vip_trains_faster(self):
        kid = await self.kingdom()
        await self.give(kid, gold=50000)
        await self.add(kid, "siege_workshop", 1)
        await self.vip(A["id"])
        res = await self.do("train", kind="warrior", count=1)
        self.assertEqual(res["kingdom"]["army"]["queue"][0]["each"], C.TROOPS["warrior"]["time"] * C.VIP_TRAIN_SPEED)
        res = await self.do("build_siege", kind="catapult")
        self.assertEqual(res["end"], self.clock.now + 600 * C.VIP_TRAIN_SPEED)
        self.assertEqual(res["kingdom"]["siege"]["per_attack"], 2)
        self.assertTrue(res["kingdom"]["vip"]["active"])


# ═══════════════════════ الدفع بالنجوم ═══════════════════════
class VipPaymentTests(BattleCase):
    async def test_pre_checkout_checks(self):
        p = V.make_payload("vip30", A["id"])
        self.assertIn("مملكتك", await self.svc.vip_check(A["id"], p, 150, "XTR"))   # ما عنده مملكة
        await self.kingdom()
        self.assertEqual(await self.svc.vip_check(A["id"], p, 150, "XTR"), "")
        self.assertIn("السعر", await self.svc.vip_check(A["id"], p, 1, "XTR"))
        self.assertIn("السعر", await self.svc.vip_check(A["id"], p, 150, "USD"))
        self.assertIn("حساب ثاني", await self.svc.vip_check(B["id"], p, 150, "XTR"))
        self.assertIn("غير معروف", await self.svc.vip_check(A["id"], "zk1:bad", 150, "XTR"))
        await self.svc.store.run("INSERT INTO zk2_players(uid, name, created, last_seen, banned) VALUES(?, 'x', 0, 0, 1) "
                                 "ON CONFLICT(uid) DO UPDATE SET banned=1", (A["id"],))
        self.assertIn("موقوف", await self.svc.vip_check(A["id"], p, 150, "XTR"))

    async def test_paid_once_stacks_and_refund_removes_exact_time(self):
        kid = await self.kingdom()
        p = V.make_payload("vip30", A["id"])
        r1 = await self.svc.vip_paid(A["id"], "علي", "ch-1", p, 150)
        self.assertEqual((r1["new"], r1["until"], r1["status"]), (True, self.clock.now + 30 * 86400, "paid"))
        again = await self.svc.vip_paid(A["id"], "علي", "ch-1", p, 150)       # نفس الدفعة مرة ثانية
        self.assertFalse(again["new"])
        self.clock.now += 10 * 86400
        r2 = await self.svc.vip_paid(A["id"], "علي", "ch-2", V.make_payload("vipsub", A["id"]), 150, recurring=True)
        self.assertEqual(r2["until"], r1["until"] + 30 * 86400)        # فوق الباقي (٢٠ يوم ما ضاعت)
        k = await self.me()
        self.assertTrue(k["vip"]["active"] and k["vip"]["sub"])
        self.assertEqual(k["siege"]["per_attack"], 2)
        events = [x["kind"] for x in (await self.svc.events(A["id"]))["events"]]
        self.assertIn("vip", events)
        rf = await self.svc.vip_refunded(A["id"], "ch-2")
        self.assertEqual((rf["new"], rf["until"]), (True, r1["until"]))
        self.assertFalse((await self.svc.vip_refunded(A["id"], "ch-2"))["new"])   # مرة وحدة
        self.assertFalse((await self.me())["vip"]["sub"])
        self.assertFalse((await self.svc.vip_refunded(A["id"], "nope"))["found"])
        rows = await self.svc.store.all("SELECT charge_id, status, stars FROM zk2_payments ORDER BY id")
        self.assertEqual(rows, [("ch-1", "paid", 150), ("ch-2", "refunded", 150)])
        rev = await self.svc.vip_revenue()
        self.assertEqual((rev["paid"], rev["stars"], rev["refunded"], rev["active"]), (1, 150, 1, 1))
        ops = [a for (a,) in await self.svc.store.all("SELECT action FROM zk2_ops WHERE action LIKE 'vip%'")]
        self.assertEqual(ops, ["vip_paid", "vip_paid", "vip_refunded", "vip_refund_unknown"])
        self.assertEqual(kid, k["id"])

    async def test_unmatched_payment_is_kept_without_vip(self):
        await self.kingdom()
        res = await self.svc.vip_paid(A["id"], "علي", "ch-x", V.make_payload("vip30", B["id"]), 150)
        self.assertEqual(res["status"], "unmatched")
        self.assertFalse((await self.me())["vip"]["active"])
        self.assertEqual((await self.svc.vip_revenue())["other"], 1)

    async def test_invoice_link_cached_and_down(self):
        await self.kingdom()
        e = await self.reason(self.svc.vip_invoice(A, {"plan": "vip30"}))
        self.assertEqual(e.reason, "pay_down")
        link = AsyncMock(return_value="https://t.me/$abc")
        self.svc.invoice_link = link
        self.assertEqual((await self.svc.vip_invoice(A, {"plan": "vip30"}))["link"], "https://t.me/$abc")
        await self.svc.vip_invoice(A, {"plan": "vip30"})
        link.assert_awaited_once_with("vip30", A["id"])
        e = await self.reason(self.svc.vip_invoice(A, {"plan": "gold"}))
        self.assertEqual(e.reason, "bad_request")
        e = await self.reason(self.svc.vip_invoice(B, {"plan": "vip30"}))
        self.assertEqual(e.reason, "no_kingdom")
        cat = await self.svc.catalog()
        self.assertEqual([p["stars"] for p in cat["vip"]["plans"]], [150, 150])
        self.assertEqual([s["key"] for s in cat["siege"]], list(C.SIEGE_ORDER))

    async def test_phase3_database_upgrades(self):
        await self.svc.close()
        path = self.dir / "old3.sqlite3"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE zk2_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for _n, sql in MIGRATIONS[:3]:
            db.executescript(sql)
        db.execute("INSERT INTO zk2_meta VALUES('schema', '3')")
        db.execute("INSERT INTO zk2_players(uid, name, created, last_seen) VALUES(701, 'علي', 0, 0)")
        db.execute("INSERT INTO zk2_kingdoms(owner, name, name_key, created, tick, gold, elixir, gems, trophies) "
                   "VALUES(701, 'قديمة', 'قديمة', 0, 0, 11, 22, 33, 44)")
        db.execute("INSERT INTO zk2_buildings(kingdom, kind, level, x, y) VALUES(1, 'castle', 3, 14, 14)")
        db.execute("INSERT INTO zk2_troops(kingdom, kind, level, count) VALUES(1, 'giant', 3, 4)")
        db.execute("INSERT INTO zk2_payments(uid, charge_id, payload, stars, status, at) VALUES(701, 'old', 'x', 5, 'paid', 0)")
        db.commit()
        db.close()
        self.svc = Service(Store(path), legacy_dir=self.dir)
        self.svc.clock = self.clock
        await self.svc.open()
        self.assertEqual(await self.svc.store.schema_version(), 4)
        k = await self.me()
        self.assertEqual((k["res"]["gold"], k["pvp"]["trophies"], k["army"]["troops"]["giant"]),
                         (11, 44, {"level": 3, "count": 4}))
        self.assertEqual((k["vip"]["active"], k["siege"]["workshop"], k["siege"]["machines"]["ram"]), (False, 0, 0))
        self.assertEqual(await self.svc.store.one("SELECT charge_id, granted FROM zk2_payments"), ("old", 0))
        sql = MIGRATIONS[3][1].upper()
        for word in ("DROP ", "DELETE ", "RENAME "):
            self.assertNotIn(word, sql)


# ═══════════════════════ راوتر الدفع بالبوت ═══════════════════════
class PaymentRouterTests(BattleCase):
    def msg(self, **extra):
        m = SimpleNamespace(from_user=SimpleNamespace(id=A["id"], full_name="علي"), chat=SimpleNamespace(type="private"),
                            answer=AsyncMock(), reply=AsyncMock(), bot=SimpleNamespace(send_message=AsyncMock()))
        for key, value in extra.items():
            setattr(m, key, value)
        return m

    async def test_pre_checkout_success_and_refund_flow(self):
        from zina.kingdom import payments as PY

        await self.kingdom()
        payload = V.make_payload("vip30", A["id"])
        with patch("zina.kingdom.service.KINGDOM", self.svc), patch("zina.config.OWNER_IDS", {999}):
            q = SimpleNamespace(from_user=SimpleNamespace(id=A["id"]), invoice_payload=payload, total_amount=150,
                                currency="XTR", answer=AsyncMock())
            await PY.pre_checkout(q)
            q.answer.assert_awaited_once_with(ok=True)
            q.total_amount = 99
            q.answer.reset_mock()
            await PY.pre_checkout(q)
            self.assertFalse(q.answer.await_args.kwargs["ok"])
            pay = SimpleNamespace(telegram_payment_charge_id="tg-1", invoice_payload=payload, total_amount=150,
                                  currency="XTR", is_recurring=False)
            m = self.msg(successful_payment=pay)
            with patch("zina.kingdom.router.kingdom_button", return_value=None):
                await PY.successful_payment(m)
                await PY.successful_payment(self.msg(successful_payment=pay))     # نفس التحديث مرتين
            self.assertIn("تفعّل VIP", m.answer.await_args.args[0])
            m.bot.send_message.assert_awaited()                                   # تنبيه المطور
            self.assertEqual((await self.svc.vip_revenue())["paid"], 1)
            self.assertTrue((await self.me())["vip"]["active"])
            ref = SimpleNamespace(telegram_payment_charge_id="tg-1", invoice_payload=payload, total_amount=150)
            rm = self.msg(refunded_payment=ref)
            await PY.refunded_payment(rm)
            self.assertIn("رجعت لك", rm.answer.await_args.args[0])
            self.assertFalse((await self.me())["vip"]["active"])

    async def test_owner_refund_command_and_stars(self):
        from zina.kingdom import payments as PY

        await self.kingdom()
        await self.svc.vip_paid(A["id"], "علي", "tg-9", V.make_payload("vip30", A["id"]), 150)
        with patch("zina.kingdom.service.KINGDOM", self.svc), patch("zina.config.OWNER_IDS", {A["id"]}):
            m = self.msg()
            m.bot.refund_star_payment = AsyncMock(return_value=True)
            m.bot.get_my_star_balance = AsyncMock(return_value=SimpleNamespace(amount=150))
            await PY.stars_command(m)
            self.assertIn("150⭐", m.answer.await_args.args[0])
            await PY.refund_command(m, SimpleNamespace(args="tg-9"))
            m.bot.refund_star_payment.assert_awaited_once_with(A["id"], "tg-9")
            self.assertFalse((await self.me())["vip"]["active"])
            stranger = self.msg(from_user=SimpleNamespace(id=B["id"], full_name="سارة"))
            await PY.stars_command(stranger)
            stranger.answer.assert_not_awaited()                                  # للمطور بس

    async def test_vip_command_private_group_and_paysupport(self):
        from zina.kingdom import payments as PY

        with patch("zina.kingdom.service.KINGDOM", self.svc), patch("zina.config.OWNER_IDS", {999}), \
                patch.object(PY, "invoice_link", AsyncMock(side_effect=lambda plan, uid: f"https://t.me/$i-{plan}")), \
                patch("zina.kingdom.router.kingdom_button", return_value=None):
            m = self.msg()
            await PY.vip_command(m)
            self.assertIn("سوّ مملكتك", m.answer.await_args.args[0])      # بدون مملكة ← ما فيه فاتورة
            await self.kingdom()
            m = self.msg()
            await PY.vip_command(m)
            rows = m.answer.await_args.kwargs["reply_markup"].inline_keyboard
            self.assertEqual([r[0].url for r in rows], ["https://t.me/$i-vip30", "https://t.me/$i-vipsub"])
            self.assertIn("150", rows[0][0].text)
            g = self.msg(chat=SimpleNamespace(type="supergroup"))
            await PY.vip_command(g)
            self.assertIn("بالخاص", g.reply.await_args.args[0])
            g.answer.assert_not_awaited()
            await self.svc.vip_paid(A["id"], "علي", "tg-5", V.make_payload("vip30", A["id"]), 150)
            s1 = self.msg()
            await PY.paysupport_command(s1, SimpleNamespace(args="دفعت وما تفعّل"))
            note = s1.bot.send_message.await_args.args
            self.assertEqual(note[0], 999)
            self.assertIn("tg-5", note[1])                                       # آخر دفعاته توصل للمطور
            self.assertIn("وصلت رسالتك", s1.answer.await_args.args[0])
            s2 = self.msg()
            await PY.paysupport_command(s2, SimpleNamespace(args="مرة ثانية"))   # فاصل دقيقة
            s2.bot.send_message.assert_not_awaited()

    def test_payment_router_is_first(self):
        from pathlib import Path

        main = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
        includes = [line.strip() for line in main.splitlines() if line.strip().startswith("dp.include_router(")]
        self.assertEqual(includes[0], "dp.include_router(kingdom_pay_router)")


if __name__ == "__main__":
    unittest.main()
