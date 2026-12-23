"""منطق ZEENA KINGDOM — السيرفر هو الحكم بكل شي.

• كل قراءة/كتابة تمر من قفل واحد (اتصال SQLite واحد مشترك: أي جملة من مكان ثاني وقت معاملة مفتوحة كانت
  بتدخل فيها — القفل يمنع هذا)، وكل تعديل داخل معاملة BEGIN IMMEDIATE ← يا ينكتب كامل يا ولا شي.
• العمليات اللي تعدّل لازم معها rid: نفس الطلب مرتين = نفس النتيجة بدون تنفيذ ثاني (zk_requests).
• الوقت من ساعة السيرفر بس (time.time) — أي وقت من الواجهة ما ينقرأ.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager

from zina.kingdom import config as C
from zina.kingdom import names, world
from zina.kingdom.store import Store

log = logging.getLogger("zina.kingdom")

RID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
KINGDOM_COLS = ("id", "world", "owner", "name", "name_key", "emblem", "color", "faction", "x", "y", "level",
                "created", "tick", "protect_until", *C.RESOURCE_KEYS)


class KingdomError(Exception):
    def __init__(self, reason: str, **extra):
        super().__init__(reason)
        self.reason = reason
        self.extra = extra


def player_name(user: dict) -> str:
    name = " ".join(part for part in (str(user.get("first_name") or ""), str(user.get("last_name") or "")) if part)
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:64] or "لاعب"


class Service:
    def __init__(self, store: Store | None = None, world_id: int = C.WORLD_ID):
        self.store = store or Store()
        self.world_id = world_id
        self.world: dict | None = None
        self.terrain = ""
        self._lock: asyncio.Lock | None = None
        self._lock_loop = None
        self._map_cache: dict | None = None
        self.clock = time.time                      # الاختبارات تقدر تقدّم الوقت

    # ─────────── التشغيل ───────────
    @property
    def lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:       # القفل لازم ينسوى على الحلقة الشغالة
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    @property
    def ready(self) -> bool:
        return self.store.db is not None and self.world is not None

    async def open(self) -> None:
        async with self.lock:
            if self.ready:
                return
            await self.store.open()
            row = await self.store.one("SELECT id, name, seed, width, height FROM zk_worlds WHERE id=?",
                                       (self.world_id,))
            if row is None:
                seed = secrets.randbelow(2 ** 31)
                await self.store.run("INSERT INTO zk_worlds(id, name, seed, width, height, created) VALUES(?,?,?,?,?,?)",
                                     (self.world_id, C.WORLD_NAME, seed, C.WORLD_W, C.WORLD_H, self.clock()))
                row = (self.world_id, C.WORLD_NAME, seed, C.WORLD_W, C.WORLD_H)
            self.world = dict(zip(("id", "name", "seed", "width", "height"), row))
            self.terrain = await asyncio.get_running_loop().run_in_executor(
                None, world.generate, self.world["seed"], self.world["width"], self.world["height"])
            await self.store.run("DELETE FROM zk_requests WHERE at < ?", (self.clock() - C.REQUEST_KEEP_SECONDS,))
            self._map_cache = None

    async def close(self) -> None:
        async with self.lock:
            await self.store.close()
            self.world = None
            self._map_cache = None

    @asynccontextmanager
    async def tx(self):
        """معاملة كاملة تحت القفل: خطأ بالنص ← ROLLBACK (ولا شي ينكتب)."""
        async with self.lock:
            await self.store.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.store
            except BaseException:
                await self.store.db.execute("ROLLBACK")
                raise
            await self.store.db.execute("COMMIT")

    # ─────────── أدوات ───────────
    @staticmethod
    def _rid(body: dict) -> str:
        rid = body.get("rid")
        if not isinstance(rid, str) or not RID_RE.fullmatch(rid):
            raise KingdomError("bad_request")
        return rid

    async def _replay(self, uid: int, rid: str) -> dict | None:
        row = await self.store.one("SELECT result FROM zk_requests WHERE uid=? AND rid=?", (uid, rid))
        return json.loads(row[0]) if row else None

    async def _remember(self, uid: int, rid: str, result: dict, now: float) -> None:
        await self.store.run("INSERT INTO zk_requests(uid, rid, at, result) VALUES(?,?,?,?)",
                             (uid, rid, now, self.store.dumps(result)))

    async def _op(self, uid: int, action: str, data: dict, now: float) -> None:
        await self.store.run("INSERT INTO zk_ops(at, uid, action, data) VALUES(?,?,?,?)",
                             (now, uid, action, self.store.dumps(data)))

    async def _event(self, kingdom_id: int, kind: str, data: dict, now: float) -> None:
        await self.store.run("INSERT INTO zk_events(kingdom, at, kind, data) VALUES(?,?,?,?)",
                             (kingdom_id, now, kind, self.store.dumps(data)))

    async def _kingdom_row(self, where: str, args) -> dict | None:
        row = await self.store.one(f"SELECT {', '.join(KINGDOM_COLS)} FROM zk_kingdoms WHERE {where}", args)
        return dict(zip(KINGDOM_COLS, row)) if row else None

    async def _parts(self, kingdom_id: int) -> tuple[dict, dict]:
        buildings = dict(await self.store.all("SELECT kind, level FROM zk_buildings WHERE kingdom=?", (kingdom_id,)))
        units = dict(await self.store.all("SELECT kind, count FROM zk_units WHERE kingdom=?", (kingdom_id,)))
        return buildings, units

    @staticmethod
    def power(buildings: dict, units: dict) -> int:
        army = sum(C.UNIT_POWER.get(kind, 0) * count for kind, count in units.items())
        return int(round(army + C.BUILDING_POWER * sum(buildings.values())))

    async def _settle(self, k: dict, now: float) -> None:
        """يحسب اللي صار من آخر مرة لين الحين (الإنتاج والبناء والتدريب من المرحلة 2 وطالع).
        الساعة لو رجعت لورا ← ولا شي (tick ما يرجع أبداً)."""
        if now > k["tick"]:
            await self.store.run("UPDATE zk_kingdoms SET tick=? WHERE id=?", (now, k["id"]))
            k["tick"] = now

    def _private_view(self, k: dict, buildings: dict, units: dict, now: float) -> dict:
        return {
            "id": k["id"], "name": k["name"], "emblem": k["emblem"], "color": k["color"], "faction": k["faction"],
            "x": k["x"], "y": k["y"], "level": k["level"], "created": k["created"],
            "protect_until": k["protect_until"], "protected": k["protect_until"] > now,
            "resources": {key: int(math.floor(k[key])) for key in C.RESOURCE_KEYS},
            "buildings": [{"kind": kind, "level": buildings[kind]} for kind in C.BUILDING_KEYS if kind in buildings],
            "units": [{"kind": kind, "count": units[kind]} for kind in C.UNIT_KEYS if units.get(kind)],
            "power": self.power(buildings, units), "cities": 1, "radius": C.TERRITORY_RADIUS,
        }

    # ─────────── الحساب ───────────
    async def login(self, user: dict) -> dict:
        """يسجّل/يحدّث اللاعب (الاسم من initData الموثّقة) ويرجع حالته."""
        uid = int(user["id"])
        now = self.clock()
        async with self.tx() as db:
            row = await db.one("SELECT banned, ban_reason FROM zk_players WHERE uid=?", (uid,))
            if row and row[0]:
                raise KingdomError("banned", note=row[1])
            await db.run("INSERT INTO zk_players(uid, name, created, last_seen) VALUES(?,?,?,?) "
                         "ON CONFLICT(uid) DO UPDATE SET name=excluded.name, last_seen=excluded.last_seen",
                         (uid, player_name(user), now, now))
        return await self.state(uid)

    async def ensure_allowed(self, uid: int) -> None:
        async with self.lock:
            row = await self.store.one("SELECT banned, ban_reason FROM zk_players WHERE uid=?", (int(uid),))
        if row and row[0]:
            raise KingdomError("banned", note=row[1])

    async def state(self, uid: int) -> dict:
        now = self.clock()
        async with self.tx() as db:
            seen_row = await db.one("SELECT seen FROM zk_players WHERE uid=?", (uid,))
            k = await self._kingdom_row("world=? AND owner=?", (self.world_id, uid))
            view = None
            if k is not None:
                await self._settle(k, now)
                buildings, units = await self._parts(k["id"])
                view = self._private_view(k, buildings, units, now)
        try:
            seen = [s for s in json.loads(seen_row[0]) if s in C.SECTIONS] if seen_row else []
        except ValueError:
            seen = []
        return {"kingdom": view, "seen": seen, "now": now}

    async def catalog(self) -> dict:
        async with self.lock:
            counts = dict(await self.store.all("SELECT faction, COUNT(*) FROM zk_kingdoms WHERE world=? GROUP BY faction",
                                               (self.world_id,)))
        return {
            "world": {"id": self.world_id, "name": self.world["name"], "w": self.world["width"], "h": self.world["height"]},
            "factions": [{"key": key, **data, "members": counts.get(key, 0)} for key, data in C.FACTIONS.items()],
            "emblems": list(C.EMBLEMS), "colors": list(C.COLORS),
            "resources": [{"key": k, "emoji": e, "name": n} for k, e, n in C.RESOURCES],
            "buildings": [{"key": k, "emoji": e, "name": n, "desc": d} for k, e, n, d in C.BUILDINGS],
            "units": [{"key": k, "emoji": e, "name": n} for k, e, n, _p in C.UNITS],
            "terrain": world.TERRAIN,
            "rules": {"name_min": C.NAME_MIN, "name_max": C.NAME_MAX, "protection_hours": C.PROTECTION_HOURS,
                      "spacing": C.MIN_SPACING, "edge": C.EDGE_MARGIN, "neutral_radius": C.NEUTRAL_RADIUS},
        }

    async def mark_seen(self, uid: int, section: str) -> dict:
        if section not in C.SECTIONS:
            raise KingdomError("bad_request")
        async with self.tx() as db:
            row = await db.one("SELECT seen FROM zk_players WHERE uid=?", (uid,))
            try:
                seen = set(json.loads(row[0])) if row else set()
            except ValueError:
                seen = set()
            seen = sorted((seen & set(C.SECTIONS)) | {section})
            await db.run("UPDATE zk_players SET seen=? WHERE uid=?", (db.dumps(seen), uid))
        return {"seen": seen}

    # ─────────── إنشاء المملكة ───────────
    async def check_name(self, name) -> dict:
        try:
            clean, key = names.validate(name)
        except names.NameError_ as exc:
            return {"available": False, "reason": exc.reason}
        async with self.lock:
            taken = await self.store.one("SELECT 1 FROM zk_kingdoms WHERE world=? AND name_key=?", (self.world_id, key))
        return {"available": taken is None, "name": clean, **({"reason": "name_taken"} if taken else {})}

    async def _capitals(self) -> list[tuple[int, int]]:
        return [tuple(r) for r in await self.store.all("SELECT x, y FROM zk_kingdoms WHERE world=?", (self.world_id,))]

    async def suggest_spot(self) -> dict:
        async with self.lock:
            capitals = await self._capitals()
        spot = world.suggest(self.terrain, capitals, random.Random(), self.world["width"], self.world["height"])
        if spot is None:
            raise KingdomError("world_full")
        return {"x": spot[0], "y": spot[1]}

    async def create(self, user: dict, body: dict) -> dict:
        uid = int(user["id"])
        rid = self._rid(body)
        try:
            name, key = names.validate(body.get("name"))
        except names.NameError_ as exc:
            raise KingdomError(exc.reason) from None
        emblem, color, faction = body.get("emblem"), body.get("color"), body.get("faction")
        if emblem not in C.EMBLEMS or color not in C.COLORS or faction not in C.FACTIONS:
            raise KingdomError("bad_request")
        x, y = body.get("x"), body.get("y")
        now = self.clock()
        try:
            async with self.tx() as db:
                replay = await self._replay(uid, rid)
                if replay is not None:
                    return replay
                if await db.one("SELECT 1 FROM zk_kingdoms WHERE world=? AND owner=?", (self.world_id, uid)):
                    raise KingdomError("already_have")
                await db.run("INSERT INTO zk_players(uid, name, created, last_seen) VALUES(?,?,?,?) "
                             "ON CONFLICT(uid) DO UPDATE SET name=excluded.name, last_seen=excluded.last_seen",
                             (uid, player_name(user), now, now))
                if await db.one("SELECT 1 FROM zk_kingdoms WHERE world=? AND name_key=?", (self.world_id, key)):
                    raise KingdomError("name_taken")
                problem = world.spawn_problem(self.terrain, x, y, await self._capitals(),
                                              self.world["width"], self.world["height"])
                if problem:
                    raise KingdomError(problem)
                res = C.START_RESOURCES
                kid = await db.run(
                    f"INSERT INTO zk_kingdoms(world, owner, name, name_key, emblem, color, faction, x, y, level, created,"
                    f" tick, protect_until, {', '.join(C.RESOURCE_KEYS)}) VALUES({', '.join('?' * (13 + len(C.RESOURCE_KEYS)))})",
                    (self.world_id, uid, name, key, emblem, color, faction, x, y, 1, now, now,
                     now + C.PROTECTION_HOURS * 3600, *(res[k] for k in C.RESOURCE_KEYS)))
                await db.db.executemany("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?,?,?)",
                                        [(kid, kind, lvl) for kind, lvl in C.START_BUILDINGS.items()])
                await db.db.executemany("INSERT INTO zk_units(kingdom, kind, count) VALUES(?,?,?)",
                                        [(kid, kind, n) for kind, n in C.START_UNITS.items()])
                await self._event(kid, "founded", {"name": name, "x": x, "y": y}, now)
                await self._op(uid, "create", {"kingdom": kid, "name": name, "faction": faction, "x": x, "y": y}, now)
                k = await self._kingdom_row("id=?", (kid,))
                buildings, units = await self._parts(kid)
                result = {"kingdom": self._private_view(k, buildings, units, now)}
                await self._remember(uid, rid, result, now)
        except sqlite3.IntegrityError:                  # خط الدفاع الأخير (القيود الفريدة بالقاعدة)
            raise KingdomError("conflict") from None
        self._map_cache = None
        log.info("🏰 مملكة جديدة #%s", result["kingdom"]["id"])
        return result

    # ─────────── الخريطة والمعلومات العامة ───────────
    async def map_data(self) -> dict:
        if self._map_cache is None:
            async with self.lock:
                rows = await self.store.all(
                    "SELECT id, x, y, color, emblem, name, faction, level FROM zk_kingdoms WHERE world=? ORDER BY id",
                    (self.world_id,))
            self._map_cache = {
                "w": self.world["width"], "h": self.world["height"], "terrain": self.terrain,
                "neutral": C.NEUTRAL_RADIUS,
                "kingdoms": [{"id": r[0], "x": r[1], "y": r[2], "c": r[3], "e": r[4], "n": r[5], "f": r[6],
                              "r": C.TERRITORY_RADIUS} for r in rows],
            }
        return self._map_cache

    async def public_info(self, kingdom_id) -> dict:
        """اللي يشوفه أي أحد: بدون موارد ولا تفاصيل جيش ولا دفاعات."""
        if not isinstance(kingdom_id, int) or isinstance(kingdom_id, bool):
            raise KingdomError("bad_request")
        now = self.clock()
        async with self.lock:
            k = await self._kingdom_row("id=? AND world=?", (kingdom_id, self.world_id))
            if k is None:
                raise KingdomError("not_found")
            owner = await self.store.one("SELECT name FROM zk_players WHERE uid=?", (k["owner"],))
            buildings, units = await self._parts(k["id"])
        return {"info": {
            "id": k["id"], "name": k["name"], "owner": owner[0] if owner else "—", "emblem": k["emblem"],
            "color": k["color"], "faction": k["faction"], "level": k["level"], "cities": 1,
            "power": self.power(buildings, units), "alliance": None, "x": k["x"], "y": k["y"],
            "protected": k["protect_until"] > now,
        }}


KINGDOM = Service()
