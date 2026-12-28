"""ZEENA KINGDOM — المرحلة 2.2: استهلاك الغذاء (الجيش + السكان) والجوع، وإلغاء التطوير بمرتجع 50%.

- الأكل ينحسب بالسيرفر حتى والمملكة أوفلاين، الغذاء ما ينزل تحت الصفر، ومن لحظة ما يخلص ← ضرايب السكان للنص.
- ما فيه شي ينهدم ولا جنود تموت بالجوع (المملكة ما تنمحي).
- الإلغاء: يرجع 50% مما انصرف فعلاً (من القاعدة)، بمعاملة وحدة، ونفس الطلب مرتين = مرتجع واحد.
- الواجهة الحقيقية (jsdom): بطاقة الغذاء، زر الإلغاء وتأكيده، والجوع.
"""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import patch

from aiohttp import web as aioweb
from aiohttp.test_utils import TestClient, TestServer

from test_kingdom_buildings import BuildingUiClickTests
from test_kingdom_phase1 import TOKEN, A, B, ServiceCase, init_data
from zina.kingdom import config as C
from zina.kingdom import economy as E
from zina.kingdom import web as kingdom_web

START_B = dict(C.START_BUILDINGS)
START_U = dict(C.START_UNITS)


# ═══════════════════════════ الحسابات ═══════════════════════════
class FoodEconomyTests(unittest.TestCase):
    def test_upkeep_at_start(self):
        self.assertEqual(E.army_food(START_U), 20 * 1.0 + 10 * 1.0)
        self.assertEqual(E.people_food(START_B), 50 * C.FOOD_PER_PERSON)
        self.assertEqual(E.upkeep(START_B, START_U), 40)
        self.assertEqual(E.net_rates(START_B, START_U)["food"], 120 - 40)         # البداية: المزرعة تكفي
        self.assertEqual(set(C.UNIT_FOOD), set(C.UNIT_KEYS))                     # كل وحدة لها أكل
        self.assertTrue(all(v > 0 for v in C.UNIT_FOOD.values()))

    def test_production_without_units_is_unchanged(self):
        res = {r: 0.0 for r in C.RESOURCE_KEYS}
        self.assertEqual(E.produce(res, START_B, 3600)["food"], 120)            # (الحساب القديم بدون أكل)

    def test_eating_never_goes_below_zero_and_hunger_cuts_tax(self):
        b = {"castle": 6, "house": 6, "farm": 1}
        u = dict(START_U)
        fed = E.net_rates(b, u)
        self.assertLess(fed["food"], 0)
        res = {r: 0.0 for r in C.RESOURCE_KEYS}
        res["food"] = -fed["food"] * 1                                          # يكفي ساعة بالضبط
        out = E.produce(res, b, 3 * 3600, u)
        self.assertEqual(out["food"], 0.0)
        hungry = E.net_rates(b, u, starving=True)
        tax = E.population(6) * C.TAX_PER_PERSON
        self.assertAlmostEqual(fed["gold"] - hungry["gold"], tax * (1 - C.STARVE_TAX))
        self.assertLess(out["gold"], E.storage(b))                               # (بعيد عن حد المخزن)
        self.assertAlmostEqual(out["gold"], fed["gold"] * 1 + hungry["gold"] * 2, places=6)   # ساعة شبعانين + ساعتين جوع
        self.assertAlmostEqual(out["wood"], fed["wood"] * 3)                     # باقي الموارد ما تتأثر
        self.assertTrue(E.is_starving(out, b, u))
        self.assertIsNone(E.food_left_seconds(res, START_B, START_U))
        self.assertEqual(E.food_left_seconds(res, b, u), 3600)

    def test_food_above_storage_is_eaten_down(self):
        b = {"castle": 6, "house": 6, "farm": 1}
        res = {r: 0.0 for r in C.RESOURCE_KEYS}
        res["food"] = E.storage(b) + 1000.0
        out = E.produce(res, b, 3600, START_U)
        self.assertAlmostEqual(out["food"], res["food"] + E.net_rates(b, START_U)["food"])

    def test_enough_farms_means_no_hunger(self):
        b = {"castle": 6, "house": 6, "farm": 6}
        self.assertGreater(E.net_rates(b, START_U)["food"], 0)
        res = {r: 0.0 for r in C.RESOURCE_KEYS}
        self.assertFalse(E.is_starving(res, b, START_U))
        self.assertGreater(E.produce(res, b, 3600, START_U)["food"], 0)


# ═══════════════════════════ الخدمة ═══════════════════════════
class Base(ServiceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.k = (await self.make())["kingdom"]
        self.n = 0

    def rid(self):
        self.n += 1
        return f"food-rid-{self.n:06d}"

    async def res(self):
        row = await self.svc.store.one(f"SELECT {', '.join(C.RESOURCE_KEYS)} FROM zk_kingdoms WHERE id=?", (self.k["id"],))
        return dict(zip(C.RESOURCE_KEYS, row))

    async def set_res(self, **values):
        await self.svc.store.run(f"UPDATE zk_kingdoms SET {', '.join(f'{k}=?' for k in values)} WHERE id=?",
                                 (*values.values(), self.k["id"]))

    async def set_level(self, kind, level):
        await self.svc.store.run("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?,?,?) ON CONFLICT(kingdom, kind) "
                                 "DO UPDATE SET level=excluded.level", (self.k["id"], kind, level))

    async def up(self, kind, rid=None):
        return await self.svc.upgrade(A, {"rid": rid or self.rid(), "kind": kind})

    async def cancel(self, kind, rid=None, user=A):
        return await self.svc.cancel(user, {"rid": rid or self.rid(), "kind": kind})

    async def state(self):
        return (await self.svc.state(A["id"]))["kingdom"]


class FoodServiceTests(Base):
    async def test_view_shows_food_from_the_server(self):
        f = self.k["food"]
        self.assertEqual((f["made"], f["army"], f["people"], f["net"]), (120, 30, 10, 80))
        self.assertFalse(f["starving"])
        self.assertIsNone(f["left"])
        self.assertEqual(self.k["rates"]["food"], 80)                           # المعروض = الصافي بعد الأكل

    async def test_offline_hunger_is_exact_and_destroys_nothing(self):
        await self.set_level("castle", 6)
        await self.set_level("house", 6)
        b = {"castle": 6, "house": 6, "farm": 1, "sawmill": 1}
        fed = E.net_rates(b, START_U)
        await self.set_res(food=-fed["food"] * 1, gold=0)                        # غذاء ساعة
        k = await self.state()
        self.assertEqual(k["food"]["left"], 3600)
        self.assertFalse(k["food"]["starving"])
        self.clock.now += 3 * 3600                                               # غاب 3 ساعات
        k = await self.state()
        self.assertEqual(k["resources"]["food"], 0)
        self.assertTrue(k["food"]["starving"])
        hungry = E.net_rates(b, START_U, starving=True)
        self.assertEqual(k["resources"]["gold"], int(fed["gold"] * 1 + hungry["gold"] * 2))
        self.assertEqual(k["rates"]["gold"], round(hungry["gold"], 1))
        # ما مات أحد ولا انهدم شي
        self.assertEqual({u["kind"]: u["count"] for u in k["units"]}, START_U)
        self.assertEqual({x["kind"]: x["level"] for x in k["buildings"]}, b)
        # المزرعة تتطور ← يرجع الشبع
        await self.set_level("farm", 6)
        self.clock.now += 60
        k = await self.state()
        self.assertFalse(k["food"]["starving"])
        self.assertGreater(k["resources"]["food"], 0)

    async def test_house_detail_shows_what_people_eat(self):
        b = (await self.svc.building_detail(A["id"], "house"))["building"]
        self.assertEqual(b["eats"], 10)
        self.assertEqual(b["next"]["eats"], round(E.population(2) * C.FOOD_PER_PERSON, 1))

    async def test_catalog_has_unit_food_and_refund(self):
        cat = await self.svc.catalog()
        self.assertEqual({u["key"]: u["food"] for u in cat["units"]}, C.UNIT_FOOD)
        self.assertEqual(cat["rules"]["refund_pct"], 50)


class CancelTests(Base):
    async def test_cancel_refunds_half_of_what_was_paid(self):
        before = await self.res()
        started = await self.up("castle")
        price = E.cost("castle", 2)
        self.assertEqual(started["building"]["building"]["refund"], {r: v // 2 for r, v in price.items()})
        got = await self.cancel("castle")
        half = {r: v // 2 for r, v in price.items()}
        self.assertEqual(got["cancelled"], {"kind": "castle", "target": 2, "refund": half})
        after = await self.res()
        for r in price:
            self.assertAlmostEqual(after[r], before[r] - price[r] + half[r])
        self.assertEqual(got["kingdom"]["queue"], [])
        self.assertEqual(got["building"]["level"], 1)                           # المبنى بمستواه
        self.assertIsNone(got["building"]["building"])
        # العمّال فضوا (ما عاد «يتطوّر» ولا «مشغولين») — بس الـ50% اللي راحت تخلي الخشب ما يكفي يعيده على طول
        self.assertEqual(got["building"]["problem"]["reason"], "no_resources")
        self.assertEqual(await self.svc.store.all("SELECT 1 FROM zk_builds"), [])
        events = [r[0] for r in await self.svc.store.all("SELECT kind FROM zk_events WHERE kingdom=?", (self.k["id"],))]
        self.assertIn("cancelled", events)
        ops = await self.svc.store.all("SELECT action, data FROM zk_ops WHERE action='cancel'")
        self.assertEqual(len(ops), 1)
        self.assertEqual(json.loads(ops[0][1])["refund"], half)
        # بعد ما خلص الوقت ما يصير شي (التطوير انلغى فعلاً)
        self.clock.now += E.build_seconds("castle", 2) + 10
        k = await self.state()
        self.assertEqual({x["kind"]: x["level"] for x in k["buildings"]}["castle"], 1)

    async def test_same_cancel_twice_refunds_once(self):
        await self.up("castle")
        first = await self.cancel("castle", rid="cancel-same-01")
        wood = (await self.res())["wood"]
        again = await self.cancel("castle", rid="cancel-same-01")
        self.assertEqual(again, first)
        self.assertEqual((await self.res())["wood"], wood)
        self.assertEqual(await self.reason(self.cancel("castle")), "not_building")   # rid جديد ← ما فيه شي

    async def test_concurrent_cancels_refund_once(self):
        await self.up("castle")
        wood0 = (await self.res())["wood"]
        results = await asyncio.gather(*(self.cancel("castle") for _ in range(8)), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assertTrue(all(r.reason == "not_building" for r in results if not isinstance(r, dict)))
        self.assertEqual((await self.res())["wood"], wood0 + E.cost("castle", 2)["wood"] // 2)

    async def test_finished_upgrade_cannot_be_cancelled(self):
        await self.up("castle")
        self.clock.now += E.build_seconds("castle", 2) + 1
        wood = (await self.svc.state(A["id"]))["kingdom"]["resources"]["wood"]
        self.assertEqual(await self.reason(self.cancel("castle")), "not_building")
        k = await self.state()
        self.assertEqual({x["kind"]: x["level"] for x in k["buildings"]}["castle"], 2)
        self.assertLessEqual(k["resources"]["wood"] - wood, 1)                   # ما رجع شي (بس إنتاج ثواني)

    async def test_refund_uses_what_was_really_paid(self):
        await self.up("castle")
        paid = E.cost("castle", 2)
        with patch.dict(C.BUILDING_RULES["castle"], cost={"gold": 999999, "wood": 1}):   # تغيّرت الأسعار بعدين
            got = await self.cancel("castle")
        self.assertEqual(got["cancelled"]["refund"], {r: v // 2 for r, v in paid.items()})

    async def test_refund_can_go_above_storage_without_loss(self):
        await self.up("castle")
        cap = E.storage(START_B)
        await self.set_res(wood=cap)
        await self.cancel("castle")
        self.assertEqual((await self.res())["wood"], cap + E.cost("castle", 2)["wood"] // 2)

    async def test_bad_requests(self):
        self.assertEqual(await self.reason(self.svc.cancel(A, {"rid": "bad-kind-0001", "kind": "nope"})), "bad_request")
        self.assertEqual(await self.reason(self.svc.cancel(A, {"rid": "x", "kind": "castle"})), "bad_request")
        self.assertEqual(await self.reason(self.cancel("farm")), "not_building")
        self.assertEqual(await self.reason(self.cancel("castle", user=B)), "no_kingdom")

    async def test_other_player_cannot_cancel_my_build(self):
        await self.make(user=B, name="مملكة القمر", rid="rid-b-moon-0001")
        await self.up("castle")
        self.assertEqual(await self.reason(self.cancel("castle", user=B)), "not_building")
        self.assertEqual(len(await self.svc.store.all("SELECT 1 FROM zk_builds")), 1)

    async def test_cancel_survives_reopen(self):
        await self.up("castle")
        await self.cancel("castle")
        wood = (await self.res())["wood"]
        await self.svc.close()
        self.svc = await self.fresh()
        k = await self.state()
        self.assertEqual(k["queue"], [])
        self.assertEqual(k["resources"]["wood"], int(wood))


# ═══════════════════════════ الـAPI ═══════════════════════════
class CancelApiTests(ServiceCase):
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

    async def test_cancel_endpoint(self):
        self.assertTrue(kingdom_web.ACTIONS["cancel"][0])                       # عملية كتابة (حد الكتابة يشملها)
        self.assertEqual(await self.call("cancel", {"rid": "api-c-000001", "kind": "castle"}),
                         (400, {"ok": False, "reason": "not_building"}))
        await self.call("upgrade", {"rid": "api-c-000002", "kind": "castle"})
        status, got = await self.call("cancel", {"rid": "api-c-000003", "kind": "castle"})
        self.assertEqual(status, 200)
        self.assertEqual(got["cancelled"]["refund"]["wood"], E.cost("castle", 2)["wood"] // 2)
        self.assertEqual(await self.call("cancel", {"rid": "api-c-000003", "kind": "castle"}), (200, got))
        self.assertEqual((await self.call("cancel", {"rid": "api-c-000004", "kind": "castle"}, init=""))[0], 401)
        _, me = await self.call("me")
        self.assertEqual(me["kingdom"]["food"]["net"], 80)


# ═══════════════════════════ الواجهة الحقيقية ═══════════════════════════
class FoodCancelUiTests(BuildingUiClickTests):
    """نفس سيرفر الاختبار والمتصفح (jsdom) حق اختبارات المباني — سيناريوهات المرحلة 2.2."""

    test_tap_every_building_upgrade_and_reopen = None                         # (ينفحص بملفه)

    async def test_cancel_from_the_building_sheet(self):
        ui = await self.drive("cancel")
        self.assertIn("الغذاء بالساعة", ui["foodCard"])
        self.assertIn("+80", ui["foodCard"])
        self.assertIn("الجيش ياكل 30", ui["foodCard"])
        self.assertIn("السكان ياكلون 10", ui["foodCard"])
        self.assertIn("المزارع تكفي", ui["foodCard"])
        self.assertFalse(ui["foodHungry"])
        self.assertEqual(ui["rates"]["food"], "+80/س")
        self.assertIn("ياكلون 20/س", ui["unitsText"])
        price = E.cost("castle", 2)
        half = {r: v // 2 for r, v in price.items()}
        self.assertEqual(ui["stopText"], "✖ إلغاء التطوير (يرجع 50%)")
        self.assertIn("متأكد تلغي", ui["refundText"])
        for amount in half.values():
            self.assertIn(f"{amount:,}", ui["refundText"])
        self.assertEqual(ui["afterBack"], ui["resourcesBuilding"])               # «رجوع» ما يلغي شي
        self.assertIn("انلغى", ui["cancelToast"])
        wood = C.RESOURCE_KEYS.index("wood")
        num = lambda xs: int(xs[wood].replace(",", ""))                          # noqa: E731
        self.assertIn(num(ui["resourcesCancelled"]) - num(ui["resourcesBuilding"]), (half["wood"], half["wood"] + 1))
        self.assertNotIn("⏳", ui["castleCardAfter"])
        self.assertEqual(ui["sheetAfterCancel"]["stop"], False)
        self.assertIn("ناقصك", ui["sheetAfterCancel"]["why"])                    # الـ50% الضايعة ← الخشب ما يكفي
        self.assertEqual(await self.svc.store.all("SELECT 1 FROM zk_builds"), [])

    async def test_hunger_is_shown(self):
        for kind, level in (("castle", 6), ("house", 6)):
            await self.svc.store.run("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?,?,?) ON CONFLICT(kingdom, kind) "
                                     "DO UPDATE SET level=excluded.level", (self.k["id"], kind, level))
        await self.svc.store.run("UPDATE zk_kingdoms SET food=0 WHERE id=?", (self.k["id"],))
        ui = await self.drive("hungry")
        self.assertTrue(ui["foodHungry"])
        self.assertIn("الغذاء خلص", ui["foodCard"])
        self.assertIn("الضرايب نازلة 50%", ui["foodCard"])
        self.assertTrue(ui["rates"]["food"].startswith("-"))


if __name__ == "__main__":
    unittest.main()
