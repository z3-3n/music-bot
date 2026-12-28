"""ZEENA KINGDOM — المرحلة 1: الأسماء، العالم، الإنشاء بدون تكرار، الحفظ بعد إعادة التشغيل، الأمان، الواجهة، أوامر البوت."""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from aiohttp import web as aioweb
from aiohttp.test_utils import TestClient, TestServer

from zina.gamehub import auth
from zina.gamehub.play import links
from zina.kingdom import config as C
from zina.kingdom import names, router as kingdom_router, web as kingdom_web, world
from zina.kingdom.service import KingdomError, Service
from zina.kingdom.store import MIGRATIONS, Store

TOKEN = "123456:TEST"
A = {"id": 501, "first_name": "علي"}
B = {"id": 502, "first_name": "سارة", "last_name": "🔥"}
SEED = 424242


def init_data(user, token=TOKEN, age=0):
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps(user, ensure_ascii=False)}
    fields["hash"] = auth.sign(fields, token)
    return urlencode(fields)


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


# ═══════════════════════════ الأسماء ═══════════════════════════
class NameTests(unittest.TestCase):
    def test_lookalike_names_share_one_key(self):
        base = names.key("مملكة النور")
        for variant in ("مملكه النور", "مَمْلَكَةُ النُّور", "مملكة  النوووور", "مـمـلـكـة النور", "مملكةالنور"):
            self.assertEqual(names.key(variant), base, variant)
        self.assertEqual(names.key("Kingdom_1"), names.key("kingdoml"))
        self.assertEqual(names.key("أسد"), names.key("اسد"))
        self.assertNotEqual(names.key("مملكة النور"), names.key("مملكة القمر"))

    def test_validation_reasons(self):
        cases = {"اب": "name_short", "ا" * 19 + "ب": "name_long", "مملكة<script>": "name_chars",
                 "12345": "name_letters", "  زينا  ": "name_reserved", "ZEENA": "name_reserved"}
        for name, reason in cases.items():
            with self.assertRaises(names.NameError_) as ctx:
                names.validate(name)
            self.assertEqual(ctx.exception.reason, reason, name)
        for bad in (None, 5, ["x"]):
            with self.assertRaises(names.NameError_):
                names.validate(bad)
        self.assertEqual(names.validate("  مملكة   الصقر ")[0], "مملكة الصقر")


# ═══════════════════════════ العالم ═══════════════════════════
class WorldTests(unittest.TestCase):
    def test_generation_is_deterministic_and_complete(self):
        a, b = world.generate(SEED), world.generate(SEED)
        self.assertEqual(a, b)                                   # نفس البذرة ← نفس العالم بعد أي إعادة تشغيل
        self.assertNotEqual(a, world.generate(SEED + 1))
        self.assertEqual(len(a), C.WORLD_W * C.WORLD_H)
        self.assertTrue(set(a) <= set(world.TERRAIN))
        for code in "gfFmwnGISE":
            self.assertIn(code, a)
        mid = C.WORLD_W // 2
        self.assertEqual(world.tile_at(a, mid, mid), "n")       # أرض الحياد بالوسط

    def test_spawn_rules(self):
        ter = world.generate(SEED)
        spot = world.suggest(ter, [])
        self.assertIsNotNone(spot)
        x, y = spot
        self.assertIsNone(world.spawn_problem(ter, x, y, []))
        self.assertEqual(world.spawn_problem(ter, x, y, [(x + 2, y)]), "spot_taken")
        self.assertIsNone(world.spawn_problem(ter, x, y, [(x + C.MIN_SPACING, y)]))
        self.assertEqual(world.spawn_problem(ter, 0, 50, []), "spot_edge")
        mid = C.WORLD_W // 2
        self.assertEqual(world.spawn_problem(ter, mid, mid, []), "spot_neutral")
        for bad in ((1.5, 3), ("5", 5), (True, 5), (None, None), (500, 5), (-1, 5)):
            self.assertIn(world.spawn_problem(ter, *bad, []), ("bad_spot", "spot_edge"), bad)
        idx = next(i for i, t in enumerate(ter) if t in "wm" and C.EDGE_MARGIN <= i % C.WORLD_W < C.WORLD_W - C.EDGE_MARGIN
                   and C.EDGE_MARGIN <= i // C.WORLD_W < C.WORLD_H - C.EDGE_MARGIN)
        self.assertEqual(world.spawn_problem(ter, idx % C.WORLD_W, idx // C.WORLD_W, []), "spot_terrain")

    def test_suggestions_respect_spacing_until_full(self):
        ter, capitals = world.generate(SEED), []
        for _ in range(40):
            spot = world.suggest(ter, capitals)
            self.assertIsNone(world.spawn_problem(ter, *spot, capitals))
            capitals.append(spot)


# ═══════════════════════════ الخدمة ═══════════════════════════
class ServiceCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "kingdom.sqlite3"
        self.clock = Clock()
        self.svc = await self.fresh()

    async def fresh(self):
        svc = Service(Store(self.path))
        svc.clock = self.clock
        with patch("zina.kingdom.service.secrets.randbelow", return_value=SEED):
            await svc.open()
        return svc

    async def asyncTearDown(self):
        await self.svc.close()
        self.tmp.cleanup()

    async def spot(self, svc=None):
        svc = svc or self.svc
        return await svc.suggest_spot()

    async def make(self, user=A, name="مملكة النور", rid=None, svc=None, **over):
        svc = svc or self.svc
        spot = await self.spot(svc)
        body = {"rid": rid or f"rid-{user['id']}-{name.encode().hex()[:20]}", "name": name, "emblem": C.EMBLEMS[0],
                "color": C.COLORS[0], "faction": "falcon", **spot, **over}
        return await svc.create(user, body)

    async def reason(self, coro):
        with self.assertRaises(KingdomError) as ctx:
            await coro
        return ctx.exception.reason


class CreateTests(ServiceCase):
    async def test_new_player_has_no_kingdom_then_creates_one(self):
        state = await self.svc.login(A)
        self.assertIsNone(state["kingdom"])
        self.assertEqual(state["seen"], [])
        k = (await self.make())["kingdom"]
        self.assertEqual(k["name"], "مملكة النور")
        self.assertEqual(k["resources"], C.START_RESOURCES)
        self.assertEqual({b["kind"]: b["level"] for b in k["buildings"]}, C.START_BUILDINGS)
        self.assertEqual({u["kind"]: u["count"] for u in k["units"]}, C.START_UNITS)
        self.assertEqual(k["power"], int(20 * 1 + 10 * 1.5 + 4 * C.BUILDING_POWER))
        self.assertTrue(k["protected"])
        self.assertEqual(k["protect_until"], self.clock.now + C.PROTECTION_HOURS * 3600)
        again = await self.svc.login(A)
        self.assertEqual(again["kingdom"]["id"], k["id"])
        ops = await self.svc.store.all("SELECT uid, action FROM zk_ops")
        events = await self.svc.store.all("SELECT kind FROM zk_events WHERE kingdom=?", (k["id"],))
        self.assertEqual(ops, [(A["id"], "create")])
        self.assertEqual(events, [("founded",)])

    async def test_one_kingdom_per_player(self):
        await self.make()
        self.assertEqual(await self.reason(self.make(name="مملكة ثانية", rid="another-rid")), "already_have")
        count = await self.svc.store.one("SELECT COUNT(*) FROM zk_kingdoms")
        self.assertEqual(count[0], 1)

    async def test_same_rid_replays_without_second_insert(self):
        first = await self.make(rid="same-rid-123")
        second = await self.make(rid="same-rid-123")
        self.assertEqual(first, second)
        self.assertEqual((await self.svc.store.one("SELECT COUNT(*) FROM zk_kingdoms"))[0], 1)

    async def test_lookalike_name_is_taken(self):
        await self.make(name="مملكة النور")
        self.assertEqual(await self.reason(self.make(B, name="مملكه النُّور")), "name_taken")
        self.assertEqual((await self.svc.check_name("مَمْلَكَة النوور"))["reason"], "name_taken")
        self.assertTrue((await self.svc.check_name("مملكة القمر"))["available"])
        self.assertEqual((await self.svc.check_name("اب"))["reason"], "name_short")

    async def test_spot_rules_enforced_by_server(self):
        k = (await self.make())["kingdom"]
        x, y = next((k["x"] + dx, k["y"] + dy) for dx in range(-3, 4) for dy in range(-3, 4) if (dx or dy)
                    and world.tile_at(self.svc.terrain, k["x"] + dx, k["y"] + dy) in world.SPAWNABLE)
        near = {"x": x, "y": y}                          # أرض صالحة لكن قريبة من مملكة ثانية
        self.assertEqual(await self.reason(self.make(B, name="مملكة القمر", **near)), "spot_taken")
        mid = C.WORLD_W // 2
        self.assertEqual(await self.reason(self.make(B, name="مملكة القمر", x=mid, y=mid)), "spot_neutral")
        self.assertEqual(await self.reason(self.make(B, name="مملكة القمر", x="7", y=7)), "bad_spot")
        self.assertIsNone((await self.svc.login(B))["kingdom"])           # الرفض ما يخلّي أي أثر

    async def test_client_cannot_inject_values(self):
        cases = [({"emblem": "💩"}, "bad_request"), ({"color": "#000000"}, "bad_request"),
                 ({"faction": "admins"}, "bad_request"), ({"rid": "x"}, "bad_request"), ({"rid": 12345678}, "bad_request"),
                 ({"name": "مملكة<b>"}, "name_chars")]
        for over, reason in cases:
            self.assertEqual(await self.reason(self.make(**over)), reason, over)
        # موارد/مستوى من الواجهة تنتجاهل كلياً
        k = (await self.make(gold=10 ** 9, level=99, protect_until=0))["kingdom"]
        self.assertEqual((k["resources"]["gold"], k["level"]), (C.START_RESOURCES["gold"], 1))
        self.assertTrue(k["protected"])

    async def test_concurrent_creates_same_player(self):
        spot = await self.spot()
        bodies = [{"rid": f"conc-rid-{i}", "name": f"مملكة رقم{'ابجده'[i]}", "emblem": C.EMBLEMS[0],
                   "color": C.COLORS[0], "faction": "wolf", **spot} for i in range(5)]
        results = await asyncio.gather(*(self.svc.create(A, b) for b in bodies), return_exceptions=True)
        ok = [r for r in results if isinstance(r, dict)]
        self.assertEqual(len(ok), 1)
        self.assertTrue(all(isinstance(r, KingdomError) and r.reason == "already_have" for r in results if r not in ok))
        self.assertEqual((await self.svc.store.one("SELECT COUNT(*) FROM zk_kingdoms"))[0], 1)

    async def test_concurrent_players_same_name_and_spot(self):
        spot = await self.spot()
        users = [{"id": 900 + i, "first_name": f"p{i}"} for i in range(6)]
        body = {"name": "مملكة الصقر", "emblem": C.EMBLEMS[1], "color": C.COLORS[1], "faction": "lion", **spot}
        results = await asyncio.gather(*(self.svc.create(u, {**body, "rid": f"rid-user-{u['id']}"}) for u in users),
                                       return_exceptions=True)
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assertEqual({r.reason for r in results if isinstance(r, KingdomError)}, {"name_taken"})

    async def test_many_players_get_distinct_spots(self):
        ids = set()
        for i in range(25):
            user = {"id": 1000 + i, "first_name": "x"}
            k = (await self.make(user, name="مملكة " + "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"[i] * 3))["kingdom"]
            ids.add((k["x"], k["y"]))
        self.assertEqual(len(ids), 25)
        caps = [(k["x"], k["y"]) for k in (await self.svc.map_data())["kingdoms"]]
        for i, (ax, ay) in enumerate(caps):
            for bx, by in caps[i + 1:]:
                self.assertGreaterEqual(world.distance(ax, ay, bx, by), C.MIN_SPACING)


class PersistenceTests(ServiceCase):
    async def test_survives_restart_with_same_world(self):
        k = (await self.make())["kingdom"]
        await self.svc.mark_seen(A["id"], "kingdom")
        terrain = self.svc.terrain
        await self.svc.close()
        self.svc = Service(Store(self.path))             # «إعادة تشغيل» البوت: كائن جديد على نفس الملف
        self.svc.clock = self.clock
        with patch("zina.kingdom.service.secrets.randbelow", return_value=1) as rnd:
            await self.svc.open()                        # العالم موجود ← ما ينولّد عالم جديد
        rnd.assert_not_called()
        self.assertEqual((self.svc.world["seed"], self.svc.terrain), (SEED, terrain))
        state = await self.svc.login(A)
        self.assertEqual(state["kingdom"]["id"], k["id"])
        self.assertEqual(state["kingdom"]["resources"], k["resources"])
        self.assertEqual(state["seen"], ["kingdom"])
        self.assertEqual(await self.reason(self.make(name="مملكة ثالثة", rid="after-restart")), "already_have")
        self.assertEqual(await self.make(rid=f"rid-{A['id']}-{'مملكة النور'.encode().hex()[:20]}"), {"kingdom": k})

    async def test_returning_after_a_day_and_clock_going_back(self):
        k = (await self.make())["kingdom"]
        self.clock.now += 86400
        later = (await self.svc.login(A))["kingdom"]
        self.assertTrue(later["protected"])
        tick = (await self.svc.store.one("SELECT tick FROM zk_kingdoms WHERE id=?", (k["id"],)))[0]
        self.assertEqual(tick, self.clock.now)
        self.clock.now -= 7200                           # ساعة السيرفر رجعت لورا ← tick ما يرجع
        await self.svc.login(A)
        self.assertEqual((await self.svc.store.one("SELECT tick FROM zk_kingdoms WHERE id=?", (k["id"],)))[0], tick)
        self.clock.now += 7200 + C.PROTECTION_HOURS * 3600
        self.assertFalse((await self.svc.login(A))["kingdom"]["protected"])

    async def test_schema_is_versioned_and_reopen_is_idempotent(self):
        latest = MIGRATIONS[-1][0]                                       # المرحلة 2 زادت ترحيل (طابور البناء)
        self.assertEqual(await self.svc.store.schema_version(), latest)
        await self.svc.close()
        self.svc = await self.fresh()
        self.assertEqual(await self.svc.store.schema_version(), latest)
        tables = {r[0] for r in await self.svc.store.all("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"zk_worlds", "zk_players", "zk_kingdoms", "zk_requests", "zk_ops"} <= tables)
        self.assertFalse([t for t in tables if not t.startswith(("zk_", "sqlite_"))])   # قاعدة مستقلة: zk_* بس

    async def test_old_request_ids_are_purged_on_open(self):
        await self.make(rid="old-rid-0001")
        await self.svc.close()
        self.clock.now += C.REQUEST_KEEP_SECONDS + 10
        self.svc = await self.fresh()
        self.assertIsNone(await self.svc.store.one("SELECT 1 FROM zk_requests"))


class PublicAndBanTests(ServiceCase):
    async def test_public_info_hides_private_data(self):
        k = (await self.make())["kingdom"]
        info = (await self.svc.public_info(k["id"]))["info"]
        self.assertEqual(info["owner"], "علي")
        self.assertEqual(info["power"], k["power"])
        for secret in ("resources", "units", "buildings", "protect_until", "owner_id"):
            self.assertNotIn(secret, info)
        self.assertEqual(await self.reason(self.svc.public_info(9999)), "not_found")
        for bad in ("1", None, True, 1.0):
            self.assertEqual(await self.reason(self.svc.public_info(bad)), "bad_request")

    async def test_map_lists_kingdoms_and_cache_refreshes(self):
        m = await self.svc.map_data()
        self.assertEqual((m["w"], m["h"], len(m["terrain"]), m["kingdoms"]), (C.WORLD_W, C.WORLD_H, C.WORLD_W ** 2, []))
        await self.make()
        m = await self.svc.map_data()
        self.assertEqual([(k["n"], k["f"]) for k in m["kingdoms"]], [("مملكة النور", "falcon")])
        self.assertNotIn("gold", json.dumps(m))

    async def test_banned_player_is_blocked(self):
        await self.svc.login(A)
        await self.svc.store.run("UPDATE zk_players SET banned=1, ban_reason='غش' WHERE uid=?", (A["id"],))
        with self.assertRaises(KingdomError) as ctx:
            await self.svc.login(A)
        self.assertEqual((ctx.exception.reason, ctx.exception.extra), ("banned", {"note": "غش"}))
        self.assertEqual(await self.reason(self.svc.ensure_allowed(A["id"])), "banned")
        await self.svc.ensure_allowed(B["id"])           # غيره عادي

    async def test_seen_sections_are_whitelisted(self):
        await self.svc.login(A)
        self.assertEqual((await self.svc.mark_seen(A["id"], "map"))["seen"], ["map"])
        self.assertEqual((await self.svc.mark_seen(A["id"], "kingdom"))["seen"], ["kingdom", "map"])
        self.assertEqual(await self.reason(self.svc.mark_seen(A["id"], "<x>")), "bad_request")

    async def test_failed_transaction_rolls_back(self):
        await self.svc.login(A)
        with self.assertRaises(RuntimeError):
            async with self.svc.tx() as db:
                await db.run("UPDATE zk_players SET name='hacked' WHERE uid=?", (A["id"],))
                raise RuntimeError("boom")
        self.assertEqual((await self.svc.store.one("SELECT name FROM zk_players WHERE uid=?", (A["id"],)))[0], "علي")

    async def test_catalog_shape(self):
        cat = await self.svc.catalog()
        self.assertEqual([f["key"] for f in cat["factions"]], list(C.FACTIONS))
        self.assertEqual(len(cat["buildings"]), 11)
        self.assertEqual({r["key"] for r in cat["resources"]}, {"gold", "wood", "stone", "food", "iron", "gems"})
        self.assertEqual(len(cat["units"]), 6)


# ═══════════════════════════ واجهة HTTP ═══════════════════════════
class ApiTests(ServiceCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch.object(kingdom_web, "KINGDOM", self.svc))
        self.enterContext(patch.object(kingdom_web, "LIMITS", kingdom_web._limits()))
        self.enterContext(patch("zina.config.BOT_TOKEN", TOKEN))
        app = aioweb.Application()
        kingdom_web.setup(app)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()                        # on_cleanup يسكّر الخدمة
        await super().asyncTearDown()

    async def call(self, action, body=None, user=A, raw=None, init=None):
        headers = {"X-Init-Data": init if init is not None else init_data(user), "Content-Type": "application/json"}
        resp = await self.client.post(f"/zk/api/{action}", data=raw if raw is not None else json.dumps(body or {}),
                                      headers=headers)
        return resp.status, await resp.json()

    async def test_pages_and_static_whitelist(self):
        resp = await self.client.get("/zk/")
        self.assertEqual(resp.status, 200)
        self.assertIn("script-src 'self' https://telegram.org", resp.headers["Content-Security-Policy"])
        html = await resp.text()
        self.assertIn('src="s/app.js"', html)
        self.assertLess(html.index('src="s/city.js"'), html.index('src="s/app.js"'))   # رسم المدينة قبل الواجهة
        for name in ("app.js", "city.js", "app.css"):
            self.assertEqual((await self.client.get(f"/zk/s/{name}")).status, 200)
        for bad in ("index.html", "..%2Fservice.py", "x.js"):
            self.assertEqual((await self.client.get(f"/zk/s/{bad}")).status, 404)

    async def test_auth_required(self):
        self.assertEqual(await self.call("me", init=""), (401, {"ok": False, "reason": "auth"}))
        self.assertEqual((await self.call("me", init=init_data(A, token="999:WRONG")))[0], 401)
        self.assertEqual(await self.call("me", init=init_data(A, age=90000)), (401, {"ok": False, "reason": "auth_expired"}))
        self.assertEqual((await self.call("me", user={"id": 7, "first_name": "b", "is_bot": True}))[0], 401)

    async def test_full_flow(self):
        status, me = await self.call("me")
        self.assertEqual((status, me["kingdom"]), (200, None))
        _, cat = await self.call("catalog")
        self.assertEqual(cat["world"]["w"], C.WORLD_W)
        _, check = await self.call("check_name", {"name": "مملكة السحاب"})
        self.assertTrue(check["available"])
        _, spot = await self.call("suggest")
        body = {"rid": "flow-rid-0001", "name": "مملكة السحاب", "emblem": cat["emblems"][2], "color": cat["colors"][3],
                "faction": "dragon", "x": spot["x"], "y": spot["y"]}
        status, made = await self.call("create", body)
        self.assertEqual(status, 200)
        self.assertEqual(made["kingdom"]["faction"], "dragon")
        self.assertEqual(await self.call("create", body), (200, made))               # إعادة نفس الطلب
        self.assertEqual((await self.call("create", {**body, "rid": "flow-rid-0002"}))[1]["reason"], "already_have")
        _, m = await self.call("map", user=B)
        self.assertEqual(len(m["kingdoms"]), 1)
        _, info = await self.call("info", {"id": made["kingdom"]["id"]}, user=B)
        self.assertEqual(info["info"]["name"], "مملكة السحاب")
        self.assertNotIn("resources", info["info"])
        _, seen = await self.call("seen", {"section": "map"})
        self.assertEqual(seen["seen"], ["map"])
        _, me = await self.call("me")
        self.assertEqual((me["kingdom"]["id"], me["seen"]), (made["kingdom"]["id"], ["map"]))

    async def test_bad_bodies(self):
        self.assertEqual(await self.call("create", raw="not json"), (400, {"ok": False, "reason": "bad_request"}))
        self.assertEqual((await self.call("create", raw="[1,2]"))[1]["reason"], "bad_request")
        self.assertEqual((await self.call("create", raw=json.dumps({"x": "y" * 5000})))[0], 413)
        self.assertEqual((await self.call("nope"))[0], 404)
        self.assertEqual((await self.call("info", {"id": "1"}))[1]["reason"], "bad_request")

    async def test_banned_gets_403_everywhere(self):
        await self.call("me")
        await self.svc.store.run("UPDATE zk_players SET banned=1 WHERE uid=?", (A["id"],))
        for action in ("me", "map", "create", "check_name"):
            status, data = await self.call(action, {"name": "مملكة"})
            self.assertEqual((status, data["reason"]), (403, "banned"), action)

    async def test_write_rate_limit(self):
        await self.call("me")
        statuses = [(await self.call("seen", {"section": "map"}))[0] for _ in range(C.API_WRITES_PER_MIN_USER + 1)]
        self.assertEqual(statuses[:-1], [200] * C.API_WRITES_PER_MIN_USER)
        self.assertEqual(statuses[-1], 429)
        self.assertEqual((await self.call("map"))[0], 200)                         # القراءة لها حد ثاني
        self.assertEqual((await self.call("seen", {"section": "map"}, user=B))[0], 200)   # لاعب ثاني ما يتأثر

    async def test_unexpected_error_is_hidden(self):
        with patch.object(self.svc, "map_data", side_effect=RuntimeError("secret path /x")):
            with self.assertLogs("zina.kingdom.web", "ERROR"):
                status, data = await self.call("map")
        self.assertEqual((status, data), (500, {"ok": False, "reason": "server"}))


# ═══════════════════════════ البوت ═══════════════════════════
class LinkTests(unittest.TestCase):
    def test_button_only_when_server_is_up(self):
        with patch.object(links, "public_url", return_value=""):
            self.assertIsNone(kingdom_router.kingdom_button())
        with patch.object(links, "public_url", return_value="https://zeena-play.tailc4a3dc.ts.net"):
            button = kingdom_router.kingdom_button()
        self.assertEqual(button.web_app.url, "https://zeena-play.tailc4a3dc.ts.net/zk/")

    def test_commands_are_registered_in_menu_and_locks(self):
        from zina.command_locks import KNOWN_COMMANDS

        for cmd in kingdom_router.COMMANDS:
            self.assertIn(cmd, KNOWN_COMMANDS)
            self.assertTrue(kingdom_router._is_command(cmd))
            self.assertTrue(kingdom_router._is_command(f" .{cmd} "))
        for other in ("المملكة العربية", "مملكة", "ملك"):
            self.assertFalse(kingdom_router._is_command(other))


from dispatcher_harness import DispatcherHarness  # noqa: E402
from aiogram.methods import SendMessage  # noqa: E402
from aiogram.types import User  # noqa: E402


class BotIntegrationTests(DispatcherHarness):
    def kingdom_messages(self):
        return [c for c in self.calls if isinstance(c, SendMessage) and "ZEENA KINGDOM" in (c.text or "")]

    async def test_group_command_links_to_private(self):
        with patch.dict(links.BOT, {"username": "z3_3nbot"}):
            for cmd in kingdom_router.COMMANDS:
                self.calls.clear()
                await self.say(self.member(), cmd)
                sent = self.kingdom_messages()
                self.assertEqual(len(sent), 1, cmd)
                self.assertEqual(sent[0].reply_markup.inline_keyboard[0][0].url, "https://t.me/z3_3nbot?start=zk")

    async def test_private_command_and_start_payload_open_the_app(self):
        url = "https://zeena-play.tailc4a3dc.ts.net"
        user = User(id=88, is_bot=False, first_name="Tester")
        with patch.object(links, "public_url", return_value=url):
            for text in ("مملكتي", "/start zk"):
                self.calls.clear()
                await self.say_private(user, text)
                sent = self.kingdom_messages()
                self.assertEqual(len(sent), 1, text)
                self.assertEqual(sent[0].reply_markup.inline_keyboard[0][0].web_app.url, url + "/zk/")

    async def test_server_down_says_so(self):
        with patch.object(links, "public_url", return_value=""):
            await self.say_private(User(id=89, is_bot=False, first_name="T"), "المملكة")
        self.assertTrue(any("متوقفة" in (c.text or "") for c in self.calls if isinstance(c, SendMessage)))

    async def test_start_menu_gains_kingdom_button(self):
        with patch.object(links, "public_url", return_value="https://h.ts.net"):
            await self.say_private(User(id=90, is_bot=False, first_name="T"), "/start")
        rows = [c for c in self.calls if isinstance(c, SendMessage)][-1].reply_markup.inline_keyboard
        self.assertEqual(rows[-1][0].web_app.url, "https://h.ts.net/zk/")


if __name__ == "__main__":
    unittest.main()
