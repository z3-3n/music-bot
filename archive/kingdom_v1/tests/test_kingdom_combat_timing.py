"""ZEENA KINGDOM — ضبط توقيت المعارك (طلب المالك):

1. المعركة لحظية (ثواني) — ولا شي «معلّق» بعدها.
2. انتظار بين هجمات المملكة (ATTACK_COOLDOWN = 30 دقيقة، أقل من 3 ساعات) — للهجوم بس.
3/4. الدفاع شغال دايم: المملكة اللي بالانتظار تنهاجم وتدافع بكل جيشها.
5. الفوز ما يعطي حماية: الفايز (مهاجم أو مدافع) ينهاجم عادي.
6. الخسارة ما توقف المعارك طويل: الدرع ساعة وحدة، وينشال لو صاحبه هاجم.
7. حماية المبتدئ 72 ساعة شي ثاني: يقدر يهاجم من أول دقيقة، والمعركة ما تاخذ 72 ساعة.
8. عدالة: الغنايم تقل لو المملكة انتهبت كثير اليوم، والجزء المحمي ما ينلمس أبداً.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from test_kingdom_army import Base, FixedLuck
from test_kingdom_phase1 import A, B
from zina.kingdom import army as AR
from zina.kingdom import config as C
from zina.kingdom import economy as E

D = {"id": 3003, "first_name": "دانة"}


class TimingRulesTests(unittest.TestCase):
    def test_numbers_match_the_owner_rules(self):
        self.assertLessEqual(C.ATTACK_COOLDOWN, 3 * 3600)                     # «لا يتجاوز 3 ساعات»
        self.assertGreaterEqual(C.ATTACK_COOLDOWN, 10 * 60)
        self.assertLessEqual(C.SHIELD_HOURS, 2)                               # الخسارة ما توقف المعارك طويل
        self.assertEqual(C.PROTECTION_HOURS, 72)                              # حماية المبتدئ ما تغيّرت…
        self.assertNotEqual(C.ATTACK_COOLDOWN, C.PROTECTION_HOURS * 3600)     # …ومو هي الانتظار

    def test_loot_factor_drops_but_never_reaches_zero(self):
        self.assertEqual([AR.loot_factor(n) for n in range(6)], [1.0, 0.75, 0.5, 0.25, 0.25, 0.25])
        res = {r: 2000 for r in C.RESOURCE_KEYS}
        full = AR.loot(res, {"castle": 1}, {"cavalry": 1000})
        tired = AR.loot(res, {"castle": 1}, {"cavalry": 1000}, AR.loot_factor(2))
        self.assertEqual(tired["gold"], full["gold"] // 2)


class CombatTimingTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.b = (await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0101"))["kingdom"]
        self.d = (await self.make(user=D, name="مملكة الندى", rid="rid-d-nada-0101"))["kingdom"]
        await self.svc.store.run("UPDATE zk_kingdoms SET protect_until=0")
        self.svc.rng = FixedLuck()

    async def attack(self, target, units, user=A):
        return await self.svc.attack(user, {"rid": self.rid(), "target": target, "units": units})

    async def test_battle_is_instant_then_attacker_waits_30_minutes(self):
        t0 = self.clock.now
        got = await self.attack(self.b["id"], {"infantry": 5})
        self.assertEqual(got["report"]["at"], t0)                              # النتيجة بنفس اللحظة
        self.assertEqual(got["report"]["next_attack"], t0 + C.ATTACK_COOLDOWN)
        self.assertEqual(got["kingdom"]["next_attack"], t0 + C.ATTACK_COOLDOWN)
        self.assertFalse(got["kingdom"]["attack_ready"])
        with self.assertRaises(Exception) as ctx:                             # ولا حتى مملكة ثانية
            await self.attack(self.d["id"], {"infantry": 1})
        self.assertEqual((ctx.exception.reason, ctx.exception.extra), ("attack_cooldown", {"until": t0 + C.ATTACK_COOLDOWN}))
        info = (await self.svc.public_info(self.d["id"], A["id"]))["info"]["attack"]
        self.assertEqual((info["ok"], info["reason"], info["until"]), (False, "attack_cooldown", t0 + C.ATTACK_COOLDOWN))
        self.clock.now = t0 + C.ATTACK_COOLDOWN - 1
        self.assertEqual(await self.reason(self.attack(self.d["id"], {"infantry": 1})), "attack_cooldown")
        self.clock.now = t0 + C.ATTACK_COOLDOWN
        self.assertTrue((await self.attack(self.d["id"], {"infantry": 1}))["report"])
        self.assertTrue((await self.svc.state(A["id"]))["kingdom"]["attack_ready"] is False)

    async def test_kingdom_waiting_to_attack_still_defends_with_its_whole_army(self):
        await self.set_units(infantry=40, guard=30)
        await self.attack(self.d["id"], {"infantry": 10})                    # أنا الحين بالانتظار
        self.assertFalse((await self.svc.state(A["id"]))["kingdom"]["attack_ready"])
        home = await self.units()
        buildings, _units = await self.svc._parts(self.k["id"])
        got = await self.attack(self.k["id"], {"infantry": 10}, user=B)       # ينهاجم عادي وهو بالانتظار
        expected = AR.defense_power(home, {"infantry": 10}, buildings, False)
        self.assertAlmostEqual(got["report"]["defender"]["power"], round(expected, 1), places=1)
        self.assertEqual(got["report"]["won"], False)                         # (من جهة المهاجم: دفاعي صدّه)
        mine = (await self.svc.reports(A["id"]))["reports"][0]
        self.assertEqual((mine["mine"], mine["won"]), ("defense", True))

    async def test_winning_never_gives_protection(self):
        await self.set_units(infantry=60)
        won = (await self.attack(self.b["id"], {"infantry": 60}))["report"]   # فزت كمهاجم
        self.assertTrue(won["win"])
        me = (await self.svc.state(A["id"]))["kingdom"]
        self.assertFalse(me["shielded"] or me["protected"])
        self.assertTrue((await self.svc.public_info(self.k["id"], D["id"]))["info"]["attack"]["ok"])
        got = await self.attack(self.k["id"], {"infantry": 5}, user=D)        # D يهاجمني على طول — وأنا أصدّه
        self.assertFalse(got["report"]["win"])
        self.assertFalse((await self.svc.state(A["id"]))["kingdom"]["shielded"])
        self.clock.now += C.ATTACK_COOLDOWN
        self.assertTrue(await self.attack(self.k["id"], {"infantry": 5}, user=D))   # الفايز بالدفاع ينهاجم عادي

    async def test_loss_shield_is_short_and_ends_if_the_loser_attacks(self):
        await self.set_units(infantry=60)
        r = (await self.attack(self.b["id"], {"infantry": 60}))["report"]
        self.assertTrue(r["shield"])
        self.assertEqual(r["shield_until"], self.clock.now + C.SHIELD_HOURS * 3600)
        self.assertEqual(await self.reason(self.attack(self.b["id"], {"infantry": 1}, user=D)), "target_shielded")
        got = await self.attack(self.d["id"], {"infantry": 1}, user=B)        # الخسران هاجم ← ينشال درعه
        self.assertTrue(got["report"]["ended_shield"])
        self.assertFalse(got["kingdom"]["shielded"])
        self.assertTrue((await self.attack(self.b["id"], {"infantry": 1}, user=D))["report"])   # تنهاجم عادي

    async def test_shield_expires_by_itself_after_one_hour(self):
        await self.set_units(infantry=60)
        await self.attack(self.b["id"], {"infantry": 60})
        self.clock.now += C.SHIELD_HOURS * 3600
        self.assertTrue((await self.svc.public_info(self.b["id"], D["id"]))["info"]["attack"]["ok"])

    async def test_newbie_protection_is_separate_from_battles(self):
        e = {"id": 4004, "first_name": "عمر"}
        fresh = (await self.make(user=e, name="مملكة جديدة", rid="rid-e-new-00001"))["kingdom"]
        self.assertEqual(fresh["protect_until"], self.clock.now + 72 * 3600)
        self.assertTrue(fresh["attack_ready"])                                 # يقاتل من أول دقيقة
        self.assertEqual(fresh["next_attack"], 0)
        self.assertEqual(await self.reason(self.attack(fresh["id"], {"infantry": 1})), "target_protected")
        got = await self.attack(self.b["id"], {"infantry": 5}, user=e)        # هاجم ← النتيجة الحين، وحمايته انتهت
        self.assertEqual(got["report"]["at"], self.clock.now)
        self.assertTrue(got["report"]["ended_protection"])
        self.assertEqual(got["kingdom"]["next_attack"], self.clock.now + C.ATTACK_COOLDOWN)   # 30 دقيقة، مو 72 ساعة

    async def test_repeated_raids_take_less_and_never_the_protected_part(self):
        attackers = [A, D]
        await self.set_units(infantry=400)
        await self.set_units(self.d["id"], infantry=400)
        await self.set_units(self.b["id"], infantry=0, guard=0)              # بدون جيش ← بدون درع
        cap = E.storage({"castle": 1})
        await self.set_res(self.b["id"], gold=cap, wood=cap, stone=cap, food=cap, iron=cap)
        pcts = []
        with patch.object(C, "MIN_TARGET_POWER", 0.0), patch.object(C, "ATTACKS_PER_TARGET", 99):
            for i in range(8):
                r = (await self.attack(self.b["id"], {"infantry": 200}, user=attackers[i % 2]))["report"]
                self.assertTrue(r["win"])
                pcts.append(r["loot_pct"])
                if i % 2:
                    self.clock.now += C.ATTACK_COOLDOWN
        self.assertEqual(pcts, [20, 15, 10, 5, 5, 5, 5, 5])
        left = await self.res(self.b["id"])
        for res_key in ("gold", "wood", "stone", "iron"):
            self.assertGreaterEqual(left[res_key], cap * C.PROTECTED_SHARE - 1)
        self.clock.now += 86400                                               # بعد يوم ترجع النسبة كاملة
        with patch.object(C, "MIN_TARGET_POWER", 0.0):
            await self.set_res(self.b["id"], gold=cap)
            r = (await self.attack(self.b["id"], {"infantry": 200}))["report"]
        self.assertEqual(r["loot_pct"], 20)

    async def test_old_data_keeps_working(self):
        # قاعدة قديمة فيها درع 4 ساعات من قبل التعديل: يبقى لين ينتهي، وما يعطّل شي ثاني
        await self.svc.store.run("UPDATE zk_kingdoms SET shield_until=? WHERE id=?", (self.clock.now + 4 * 3600, self.b["id"]))
        self.assertEqual(await self.reason(self.attack(self.b["id"], {"infantry": 1})), "target_shielded")
        self.assertTrue(await self.attack(self.d["id"], {"infantry": 1}))


if __name__ == "__main__":
    unittest.main()
