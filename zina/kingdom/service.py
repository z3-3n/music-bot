"""منطق مملكة زينا — السيرفر هو الحكم بكل شي (المرحلة 1: القرية، الموارد، البناء والتطوير، المؤقتات؛
المرحلة 2: الجيش — army.py؛ المرحلة 3: الهجوم والدفاع — pvp.py + محرك المعارك battle.py).

• قفل واحد + معاملة BEGIN IMMEDIATE لكل تعديل ← يا ينكتب كامل يا ولا شي (اتصال SQLite واحد مشترك).
• كل عملية تعدّل لازم معها rid: نفس الطلب مرتين = نفس النتيجة بدون تنفيذ ثاني (zk2_requests).
• الوقت من ساعة السيرفر بس، ولو رجعت الساعة لورا ما نحسب إنتاج بالسالب (نستخدم max(الحين، آخر حساب)).
• المؤقتات = أوقات انتهاء محفوظة بالقاعدة ← تكمل بعد ريستارت البوت، وتنحسب أول ما يفتح اللاعب (أو أي طلب).
• كل تغيير بمورد ينكتب بـ zk2_ledger (السبب والمرجع والرصيد بعده) — مراجعة كاملة وما فيه مكافأة مرتين.
• الإنتاج: كل منجم/بئر يجمّع لين سعته بحسب الوقت؛ وقت تطويره يوقف (اللي فيه يبقى محفوظ).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from zina.kingdom import config as C
from zina.kingdom import army as A
from zina.kingdom import pvp as P
from zina.kingdom import siege as SG
from zina.kingdom import vip as V
from zina.kingdom import legacy_backup, names
from zina.kingdom.errors import KingdomError
from zina.kingdom.store import Store

log = logging.getLogger("zina.kingdom")

RID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
K_COLS = ("id", "owner", "name", "name_key", "created", "tick", "gold", "elixir", "gems", "train_since",
          "shield_until", "shield_kind", "trophies", "busy_until")
B_COLS = ("id", "kind", "level", "x", "y", "rot", "job", "job_start", "job_end", "job_paid", "held", "since")


def player_name(user: dict) -> str:
    name = " ".join(part for part in (str(user.get("first_name") or ""), str(user.get("last_name") or "")) if part)
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:64] or "لاعب"


def _int(value) -> int:
    if type(value) is not int:                      # (bool/float/نص ← مرفوض)
        raise KingdomError("bad_request")
    return value


# ═══════════════════════ حسابات نقية (بدون قاعدة) ═══════════════════════
def is_obstacle(b: dict) -> bool:
    return b["kind"] in C.OBSTACLES


def castle_level(buildings: list[dict]) -> int:
    return max((b["level"] for b in buildings if b["kind"] == "castle"), default=1) or 1


def caps(buildings: list[dict]) -> dict[str, int]:
    out = {res: C.CASTLE_STORAGE[castle_level(buildings) - 1] for res in C.STORED}
    for b in buildings:
        res = C.STORAGES.get(b["kind"])
        if res and b["level"] >= 1:
            out[res] += C.level_info(b["kind"], b["level"])["storage"]
    return out


def builders(buildings: list[dict]) -> dict[str, int]:
    total = sum(1 for b in buildings if b["kind"] == "builder_hut" and b["level"] >= 1)
    busy = sum(1 for b in buildings if b["job"])
    return {"total": total, "busy": busy, "free": max(0, total - busy)}


def stored(b: dict, now: float) -> float:
    """اللي جمّعه المنجم/البئر لين الحين (بدون ما نعدّل شي)."""
    if b["kind"] not in C.PRODUCERS or b["level"] < 1:
        return 0.0
    info = C.level_info(b["kind"], b["level"])
    if b["job"]:                                    # وقت التطوير الإنتاج واقف
        return min(info["capacity"], b["held"])
    made = info["rate"] * max(0.0, now - b["since"]) / 3600.0
    return min(float(info["capacity"]), b["held"] + made)


def fits(buildings: list[dict], kind: str, x: int, y: int, skip: int | None = None) -> bool:
    size = C.size_of(kind)
    if not (0 <= x <= C.GRID - size and 0 <= y <= C.GRID - size):
        return False
    for b in buildings:
        if b["id"] == skip:
            continue
        bs = C.size_of(b["kind"])
        if x < b["x"] + bs and b["x"] < x + size and y < b["y"] + bs and b["y"] < y + size:
            return False
    return True


def sprite_names() -> list[str]:
    """صور المباني الموجودة فعلاً (الناقصة تنرسم بالكود بالواجهة — بدون طلبات 404)."""
    folder = Path(__file__).resolve().parent / "static" / "img"
    if not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob("*.webp") if p.stem != "hero" and not p.stem.startswith("troop_"))


def troop_sprites() -> list[str]:
    """صور الجنود الموجودة (troop_<نوع>.webp) — الناقص يطلع برمزه بالواجهة."""
    folder = Path(__file__).resolve().parent / "static" / "img"
    if not folder.is_dir():
        return []
    return sorted(p.stem[len("troop_"):] for p in folder.glob("troop_*.webp"))


def refund(paid: dict) -> dict[str, int]:
    return {res: int(amount * C.CANCEL_REFUND) for res, amount in paid.items() if int(amount * C.CANCEL_REFUND) > 0}


class Service(A.ArmyMixin, P.PvpMixin, SG.SiegeMixin, V.VipMixin):
    def __init__(self, store: Store | None = None, legacy_dir: Path | None = None):
        self.store = store or Store()
        self.legacy_dir = legacy_dir if legacy_dir is not None else (
            Path(self.store.path).parent if self.store.path else None)
        self._lock: asyncio.Lock | None = None
        self._lock_loop = None
        self._backup_checked = False
        self.clock = time.time                      # الاختبارات تقدر تقدّم الوقت
        self._fresh: dict = {}                      # آخر خطوط زمنية للمعارك (ترجع مع رد الهجوم بدون ما تنحفظ)
        self._replay_at: dict = {}
        self._invoices: dict = {}                   # روابط فواتير VIP (مؤقتة)

    # ─────────── التشغيل ───────────
    @property
    def lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    @property
    def ready(self) -> bool:
        return self.store.db is not None

    async def ensure_backup(self) -> dict:
        """نسخة المملكة القديمة (مرة بكل تشغيل؛ ما توقف اللعبة لو فشلت — الملف القديم ما ينلمس أصلاً)."""
        try:
            info = await asyncio.to_thread(legacy_backup.run, self.legacy_dir)
        except Exception:  # noqa: BLE001
            log.exception("legacy backup")
            info = {"status": "failed", "error": "exception"}
        self._backup_checked = True
        return info

    async def open(self) -> None:
        if not self._backup_checked:
            await self.ensure_backup()
        async with self.lock:
            if self.ready:
                return
            await self.store.open()
            await self.store.run("DELETE FROM zk2_requests WHERE at < ?", (self.clock() - C.REQUEST_KEEP_SECONDS,))

    async def close(self) -> None:
        async with self.lock:
            await self.store.close()

    @asynccontextmanager
    async def tx(self):
        async with self.lock:
            await self.store.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.store
            except BaseException:
                await self.store.db.execute("ROLLBACK")
                raise
            await self.store.db.execute("COMMIT")

    # ─────────── أدوات القاعدة ───────────
    @staticmethod
    def _rid(body: dict) -> str:
        rid = body.get("rid")
        if not isinstance(rid, str) or not RID_RE.fullmatch(rid):
            raise KingdomError("bad_request")
        return rid

    async def _kingdom(self, uid: int) -> dict | None:
        row = await self.store.one(f"SELECT {', '.join(K_COLS)} FROM zk2_kingdoms WHERE owner=?", (uid,))
        return dict(zip(K_COLS, row)) if row else None

    async def _buildings(self, kid: int) -> list[dict]:
        rows = await self.store.all(f"SELECT {', '.join(B_COLS)} FROM zk2_buildings WHERE kingdom=? ORDER BY id",
                                    (kid,))
        out = []
        for row in rows:
            b = dict(zip(B_COLS, row))
            b["job_paid"] = json.loads(b["job_paid"] or "{}")
            out.append(b)
        return out

    async def _save_building(self, b: dict) -> None:
        await self.store.run(
            "UPDATE zk2_buildings SET level=?, x=?, y=?, rot=?, job=?, job_start=?, job_end=?, job_paid=?, held=?, "
            "since=? WHERE id=?",
            (b["level"], b["x"], b["y"], b["rot"], b["job"], b["job_start"], b["job_end"],
             self.store.dumps(b["job_paid"]), b["held"], b["since"], b["id"]))

    async def _insert_building(self, kid: int, kind: str, x: int, y: int, rot: int, level: int, now: float,
                               job: str = "", end: float = 0.0, paid: dict | None = None) -> int:
        return await self.store.run(
            "INSERT INTO zk2_buildings(kingdom, kind, level, x, y, rot, job, job_start, job_end, job_paid, held, since)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (kid, kind, level, x, y, rot, job, now if job else 0.0, end, self.store.dumps(paid or {}), 0.0, now))

    async def _change(self, k: dict, res: str, delta: int, reason: str, ref: str, now: float,
                      cap: dict | None = None) -> int:
        """يغيّر مورد ويكتبه بالسجل. الإضافة تتوقف عند حد المخزن (لو انعطى cap). يرجع اللي انضاف فعلاً."""
        delta = int(delta)
        if delta > 0 and cap is not None and res in cap:
            delta = min(delta, max(0, cap[res] - k[res]))
        if delta == 0:
            return 0
        if k[res] + delta < 0:
            raise KingdomError("not_enough", res=res, need=-delta - k[res])
        k[res] += delta
        await self.store.run(f"UPDATE zk2_kingdoms SET {res}=? WHERE id=?", (k[res], k["id"]))
        await self.store.run("INSERT INTO zk2_ledger(kingdom, at, res, delta, balance, reason, ref) "
                             "VALUES(?,?,?,?,?,?,?)", (k["id"], now, res, delta, k[res], reason, ref))
        return delta

    async def _pay(self, k: dict, cost: dict, reason: str, ref: str, now: float) -> None:
        for res, amount in cost.items():                 # نتأكد من الكل قبل ما نخصم أي شي
            if k[res] < amount:
                raise KingdomError("not_enough", res=res, need=amount - k[res])
        for res, amount in cost.items():
            await self._change(k, res, -amount, reason, ref, now)

    async def _event(self, kid: int, kind: str, data: dict, now: float) -> None:
        await self.store.run("INSERT INTO zk2_events(kingdom, at, kind, data) VALUES(?,?,?,?)",
                             (kid, now, kind, self.store.dumps(data)))

    # ─────────── تسوية المؤقتات ───────────
    async def _settle(self, k: dict, buildings: list[dict], now: float) -> list[dict]:
        """يكمّل كل شغل خلص وقته (بترتيب الانتهاء). يرجع اللي خلص."""
        done = []
        for b in sorted((b for b in buildings if b["job"] and b["job_end"] <= now), key=lambda b: b["job_end"]):
            job, end = b["job"], b["job_end"]
            if job == "clear":
                spec = C.OBSTACLES[b["kind"]]
                await self.store.run("DELETE FROM zk2_buildings WHERE id=?", (b["id"],))
                buildings.remove(b)
                await self._change(k, "gems", spec["gems"], "obstacle", f"o{b['id']}", end)
                await self._event(k["id"], "cleared", {"kind": b["kind"], "gems": spec["gems"]}, end)
                done.append({"id": b["id"], "kind": b["kind"], "job": job, "gems": spec["gems"]})
                continue
            b["level"] += 1
            if b["kind"] in C.PRODUCERS:
                b["since"] = end                          # الإنتاج يرجع من لحظة نهاية التطوير
            b.update(job="", job_start=0.0, job_end=0.0, job_paid={})
            await self._save_building(b)
            await self._event(k["id"], "built" if job == "build" else "upgraded",
                              {"kind": b["kind"], "level": b["level"]}, end)
            done.append({"id": b["id"], "kind": b["kind"], "job": job, "level": b["level"]})
        done += await self._settle_army(k, buildings, now)
        done += await self._settle_siege(k, buildings, now)
        if now > k["tick"]:
            k["tick"] = now
            await self.store.run("UPDATE zk2_kingdoms SET tick=? WHERE id=?", (now, k["id"]))
        return done

    # ─────────── العرض ───────────
    async def _full_view(self, k: dict, buildings: list[dict], now: float) -> dict:
        view = self._view(k, buildings, now)
        view["army"] = self._army_view(k, buildings, await self._army(k["id"]), now)
        view["pvp"] = await self._pvp_view(k, castle_level(buildings), now)
        view["vip"] = await self._vip_view(k["owner"], now)
        view["siege"] = self._siege_view(buildings, await self._siege(k["id"]), view["vip"]["active"], now)
        return view

    @staticmethod
    def _view(k: dict, buildings: list[dict], now: float) -> dict:
        items = []
        for b in buildings:
            d = {"id": b["id"], "kind": b["kind"], "level": b["level"], "x": b["x"], "y": b["y"], "rot": b["rot"]}
            if b["job"]:
                d.update(job=b["job"], start=b["job_start"], end=b["job_end"])
            if b["kind"] in C.PRODUCERS and b["level"] >= 1:
                info = C.level_info(b["kind"], b["level"])
                d.update(stored=int(stored(b, now)), rate=0 if b["job"] else info["rate"], cap=info["capacity"])
            items.append(d)
        return {
            "id": k["id"], "name": k["name"], "castle": castle_level(buildings),
            "res": {res: k[res] for res in C.RESOURCE_KEYS}, "cap": caps(buildings),
            "builders": builders(buildings), "buildings": items,
        }

    # ─────────── الدخول والحالة ───────────
    async def login(self, user: dict) -> dict:
        uid = int(user["id"])
        now = self.clock()
        async with self.tx() as db:
            row = await db.one("SELECT banned, ban_reason FROM zk2_players WHERE uid=?", (uid,))
            if row and row[0]:
                raise KingdomError("banned", note=row[1])
            await db.run("INSERT INTO zk2_players(uid, name, created, last_seen) VALUES(?,?,?,?) "
                         "ON CONFLICT(uid) DO UPDATE SET name=excluded.name, last_seen=excluded.last_seen",
                         (uid, player_name(user), now, now))
        return await self.state(uid)

    async def ensure_allowed(self, uid: int) -> None:
        async with self.lock:
            row = await self.store.one("SELECT banned, ban_reason FROM zk2_players WHERE uid=?", (int(uid),))
        if row and row[0]:
            raise KingdomError("banned", note=row[1])

    async def state(self, uid: int) -> dict:
        async with self.tx():
            k = await self._kingdom(int(uid))
            if k is None:
                return {"kingdom": None, "now": self.clock()}
            now = max(self.clock(), k["tick"])
            buildings = await self._buildings(k["id"])
            done = await self._settle(k, buildings, now)
            return {"kingdom": await self._full_view(k, buildings, now), "done": done, "now": now}

    async def events(self, uid: int) -> dict:
        async with self.lock:
            k = await self._kingdom(int(uid))
            if k is None:
                return {"events": []}
            rows = await self.store.all("SELECT at, kind, data FROM zk2_events WHERE kingdom=? ORDER BY id DESC "
                                        "LIMIT ?", (k["id"], C.EVENTS_SHOWN))
        out = []
        for at, kind, data in rows:
            info = json.loads(data)
            info["building"] = info.pop("kind", None)        # نوع المبنى (عشان ما يطغى على نوع الحدث)
            out.append({**info, "at": at, "kind": kind})
        return {"events": out}

    async def catalog(self) -> dict:
        buildings = []
        for key, b in C.BUILDINGS.items():
            buildings.append({
                "key": key, "name": b["name"], "emoji": b["emoji"], "desc": b["desc"], "size": b["size"],
                "res": b["res"], "cat": b["cat"], "soon": b.get("soon", ""), "produces": b.get("produces", ""),
                "stores": b.get("stores", ""), "counts": list(b["counts"]), "levels": [dict(lv) for lv in b["levels"]],
                "unlock": C.unlock_castle(key),
            })
        return {
            "game": {"name": C.GAME_NAME, "en": C.GAME_NAME_EN}, "grid": C.GRID,
            "resources": [{"key": k, "emoji": e, "name": n} for k, e, n in C.RESOURCES],
            "categories": [{"key": k, "name": n} for k, n in C.CATEGORIES],
            "buildings": buildings,
            "obstacles": [{"key": k, **v} for k, v in C.OBSTACLES.items()],
            "castle_storage": list(C.CASTLE_STORAGE), "castle_max": C.CASTLE_MAX,
            "huts": {"start": C.START_HUTS, "max": C.MAX_HUTS, "gems": list(C.HUT_GEMS)},
            "speedup": [list(p) for p in C.SPEEDUP_POINTS], "refund": C.CANCEL_REFUND,
            "name": {"min": C.NAME_MIN, "max": C.NAME_MAX},
            "images": sprite_names(),
            "troops": [{"key": key, **{f: t[f] for f in ("name", "emoji", "housing", "time", "speed", "range", "target",
                                                         "desc", "ability")},
                        "splash": t.get("splash", 0), "armor": t.get("armor", 0),
                        "levels": [dict(lv) for lv in t["levels"]], "unlock": C.troop_unlock_barracks(key)}
                       for key, t in C.TROOPS.items()],
            "troop_images": troop_sprites(),
            "army": {"queue_items": C.MAX_QUEUE_ITEMS, "per_request": C.MAX_TRAIN_PER_REQUEST, "presets": C.PRESETS},
            "battle": {"seconds": C.BATTLE_SECONDS, "deploy_gap": C.DEPLOY_GAP, "margin": C.DEPLOY_MARGIN,
                       "max_deploys": C.MAX_DEPLOYS, "scout_ttl": C.SCOUT_TTL, "scout_cost": list(C.SCOUT_COST),
                       "new_shield": C.NEW_PLAYER_SHIELD, "defense_shields": [list(x) for x in C.DEFENSE_SHIELDS],
                       "loot_pct": C.LOOT_PCT, "collector_pct": C.COLLECTOR_LOOT_PCT,
                       "trophies": {"win": C.TROPHY_WIN_BASE, "star": C.TROPHY_PER_STAR, "loss": C.TROPHY_LOSS},
                       "defenses": list(C.DEFENSES), "traps": list(C.TRAPS)},
            "troop_hit": {**{key: t["hit"] for key, t in C.TROOPS.items()},
                          **{key: m["hit"] for key, m in C.SIEGE.items()}},
            "siege": [{"key": key, **{f: m[f] for f in ("name", "emoji", "time", "speed", "range", "target", "hit",
                                                         "splash", "armor", "wall", "desc", "ability")},
                       "levels": [dict(lv) for lv in m["levels"]], "unlock": C.siege_unlock(key)}
                      for key, m in C.SIEGE.items()],
            "siege_rules": {"per_attack": C.SIEGE_PER_ATTACK, "queue": C.SIEGE_QUEUE_MAX},
            "vip": {"plans": [{"key": key, "stars": p["stars"], "days": p["days"], "sub": p["sub"], "title": p["title"],
                               "desc": p["desc"]} for key, p in C.VIP_PLANS.items()],
                    "perks": [list(x) for x in C.VIP_PERKS], "power": C.VIP_POWER, "speed": C.VIP_TRAIN_SPEED,
                    "siege_extra": C.VIP_SIEGE_EXTRA},
        }

    # ─────────── الاسم والإنشاء ───────────
    async def check_name(self, name) -> dict:
        try:
            text, key = names.validate(name)
        except names.NameError_ as exc:
            return {"available": False, "reason": exc.reason}
        async with self.lock:
            row = await self.store.one("SELECT 1 FROM zk2_kingdoms WHERE name_key=?", (key,))
        return {"available": row is None, "name": text, **({"reason": "name_taken"} if row else {})}

    @staticmethod
    def _obstacles(kid: int, placed: list[dict]) -> list[tuple[str, int, int]]:
        rng = random.Random(kid * 7919 + 17)              # ثابتة لكل مملكة (نفس القرية لو انعادت)
        center = C.GRID / 2
        out = []
        for kind, count in C.START_OBSTACLES:
            size = C.size_of(kind)
            for _ in range(count):
                for _try in range(200):
                    x, y = rng.randrange(0, C.GRID - size + 1), rng.randrange(0, C.GRID - size + 1)
                    if math.hypot(x + size / 2 - center, y + size / 2 - center) < C.OBSTACLE_CLEAR_RADIUS:
                        continue
                    if fits(placed, kind, x, y):
                        placed.append({"id": -1, "kind": kind, "x": x, "y": y})
                        out.append((kind, x, y))
                        break
        return out

    async def _create(self, uid: int, body: dict, now: float) -> dict:
        try:
            text, key = names.validate(body.get("name"))
        except names.NameError_ as exc:
            raise KingdomError(exc.reason) from None
        if await self.store.one("SELECT 1 FROM zk2_kingdoms WHERE name_key=?", (key,)):
            raise KingdomError("name_taken")
        kid = await self.store.run(
            "INSERT INTO zk2_kingdoms(owner, name, name_key, created, tick, gold, elixir, gems) VALUES(?,?,?,?,?,0,0,0)",
            (uid, text, key, now, now))
        k = await self._kingdom(uid)
        for res, amount in C.START.items():
            await self._change(k, res, amount, "start", f"k{kid}", now)
        await self.store.run("UPDATE zk2_kingdoms SET shield_until=?, shield_kind='new' WHERE id=?",
                             (now + C.NEW_PLAYER_SHIELD, kid))
        placed = []
        for kind, x, y in C.START_LAYOUT:
            bid = await self._insert_building(kid, kind, x, y, 0, 1, now)
            placed.append({"id": bid, "kind": kind, "x": x, "y": y})
        for kind, x, y in self._obstacles(kid, placed):
            await self._insert_building(kid, kind, x, y, 0, 1, now)
        await self._event(kid, "created", {"name": text}, now)
        return {"created": True}

    # ─────────── قالب العمليات اللي تعدّل ───────────
    async def _write(self, user: dict, body: dict, action: str, fn) -> dict:
        uid = int(user["id"])
        rid = self._rid(body)
        async with self.tx() as db:
            row = await db.one("SELECT result FROM zk2_requests WHERE uid=? AND rid=?", (uid, rid))
            k = await self._kingdom(uid)
            now = max(self.clock(), k["tick"]) if k else self.clock()
            if row is not None:                           # نفس الطلب مرة ثانية ← نفس النتيجة بدون تنفيذ
                extra = json.loads(row[0])
                if k is None:
                    return {**extra, "kingdom": None, "replay": True, "now": now}
                buildings = await self._buildings(k["id"])
                await self._settle(k, buildings, now)
                return {**extra, "kingdom": await self._full_view(k, buildings, now), "replay": True, "now": now}
            if action == "create":
                if k is not None:
                    raise KingdomError("has_kingdom")
                extra = await self._create(uid, body, now)
                k = await self._kingdom(uid)
                done = []
            else:
                if k is None:
                    raise KingdomError("no_kingdom")
                buildings = await self._buildings(k["id"])
                done = await self._settle(k, buildings, now)
                extra = await fn(k, buildings, now, body)
            extra_done = extra.pop("done", [])
            await db.run("INSERT INTO zk2_requests(uid, rid, at, result) VALUES(?,?,?,?)",
                         (uid, rid, now, db.dumps(extra)))
            await db.run("INSERT INTO zk2_ops(at, uid, action, data) VALUES(?,?,?,?)",
                         (now, uid, action, db.dumps({key: body[key] for key in ("kind", "id", "x", "y", "rot", "name", "count", "slot")
                                                     if key in body and isinstance(body[key], (int, str))})))
            buildings = await self._buildings(k["id"])
            return {**extra, "done": done + extra_done, "kingdom": await self._full_view(k, buildings, now), "now": now}

    @staticmethod
    def _find(buildings: list[dict], body: dict) -> dict:
        bid = _int(body.get("id"))
        for b in buildings:
            if b["id"] == bid:
                return b
        raise KingdomError("not_found")

    # ─────────── العمليات ───────────
    async def create(self, user: dict, body: dict) -> dict:
        return await self._write(user, body, "create", None)

    async def build(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            kind = body.get("kind")
            if kind not in C.BUILDINGS or kind == "castle":
                raise KingdomError("unknown_kind")
            x, y, rot = _int(body.get("x")), _int(body.get("y")), _int(body.get("rot", 0))
            if rot not in (0, 1):
                raise KingdomError("bad_request")
            castle = castle_level(buildings)
            have = sum(1 for b in buildings if b["kind"] == kind)
            if have >= C.max_count(kind, castle):
                unlock = C.unlock_castle(kind)
                if unlock > castle:
                    raise KingdomError("locked", castle=unlock)
                later = next((i + 1 for i, n in enumerate(C.BUILDINGS[kind]["counts"]) if n > have), None)
                raise KingdomError("max_count", castle=later or 0)
            if not fits(buildings, kind, x, y):
                raise KingdomError("blocked")
            info = C.level_info(kind, 1)
            if kind == "builder_hut":
                price = C.HUT_GEMS[have - C.START_HUTS]
                await self._pay(k, {"gems": price}, "hut", f"hut{have + 1}", now)
                bid = await self._insert_building(k["id"], kind, x, y, rot, 1, now)
                await self._event(k["id"], "built", {"kind": kind, "level": 1}, now)
                return {"id": bid}
            if builders(buildings)["free"] < 1:
                raise KingdomError("no_builder")
            cost = {C.BUILDINGS[kind]["res"]: info["cost"]}
            ref = f"{kind}:{now:.3f}"
            await self._pay(k, cost, "build", ref, now)
            if info["time"] <= 0:                               # (الأسوار فورية)
                bid = await self._insert_building(k["id"], kind, x, y, rot, 1, now)
                await self._event(k["id"], "built", {"kind": kind, "level": 1}, now)
            else:
                bid = await self._insert_building(k["id"], kind, x, y, rot, 0, now, "build", now + info["time"], cost)
                await self._event(k["id"], "build_start", {"kind": kind, "level": 1}, now)
            return {"id": bid}
        return await self._write(user, body, "build", run)

    async def move(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            b = self._find(buildings, body)
            if is_obstacle(b):
                raise KingdomError("not_movable")
            x, y = _int(body.get("x")), _int(body.get("y"))
            rot = _int(body.get("rot", b["rot"]))
            if rot not in (0, 1):
                raise KingdomError("bad_request")
            if not fits(buildings, b["kind"], x, y, skip=b["id"]):
                raise KingdomError("blocked")
            b.update(x=x, y=y, rot=rot)
            await self._save_building(b)
            return {"id": b["id"]}
        return await self._write(user, body, "move", run)

    async def upgrade(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            b = self._find(buildings, body)
            if is_obstacle(b):
                raise KingdomError("not_found")
            if b["job"]:
                raise KingdomError("busy")
            nxt = C.level_info(b["kind"], b["level"] + 1)
            if nxt is None:
                raise KingdomError("max_level")
            castle = castle_level(buildings)
            if nxt["castle"] > castle:
                raise KingdomError("castle_required", castle=nxt["castle"])
            if builders(buildings)["free"] < 1:
                raise KingdomError("no_builder")
            if b["kind"] == "laboratory" and await self.store.one("SELECT 1 FROM zk2_research WHERE kingdom=?",
                                                                  (k["id"],)):
                raise KingdomError("lab_researching")
            cost = {C.BUILDINGS[b["kind"]]["res"]: nxt["cost"]}
            await self._pay(k, cost, "upgrade", f"b{b['id']}>{b['level'] + 1}", now)
            if nxt["time"] <= 0:
                b["level"] += 1
                await self._save_building(b)
                await self._event(k["id"], "upgraded", {"kind": b["kind"], "level": b["level"]}, now)
                return {"id": b["id"]}
            if b["kind"] in C.PRODUCERS:
                b["held"], b["since"] = stored(b, now), now      # نوقف الإنتاج ونحفظ اللي فيه
            b.update(job="upgrade", job_start=now, job_end=now + nxt["time"], job_paid=cost)
            await self._save_building(b)
            await self._event(k["id"], "upgrade_start", {"kind": b["kind"], "level": b["level"] + 1}, now)
            return {"id": b["id"]}
        return await self._write(user, body, "upgrade", run)

    async def cancel(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            b = self._find(buildings, body)
            if not b["job"]:
                raise KingdomError("not_busy")
            back = refund(b["job_paid"])
            job = b["job"]
            if job == "build":
                await self.store.run("DELETE FROM zk2_buildings WHERE id=?", (b["id"],))
                buildings.remove(b)
            else:
                if b["kind"] in C.PRODUCERS:
                    b["since"] = now                              # الإنتاج يرجع يشتغل
                b.update(job="", job_start=0.0, job_end=0.0, job_paid={})
                await self._save_building(b)
            limit = caps(buildings)
            given = {}
            for res, amount in back.items():
                given[res] = await self._change(k, res, amount, "cancel", f"b{b['id']}:{job}", now, limit)
            await self._event(k["id"], "cancelled", {"kind": b["kind"], "job": job, "refund": given}, now)
            return {"id": b["id"], "refund": given}
        return await self._write(user, body, "cancel", run)

    async def speedup(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            b = self._find(buildings, body)
            if not b["job"]:
                raise KingdomError("not_busy")
            gems = C.speedup_gems(b["job_end"] - now)
            limit = body.get("max_gems")
            if limit is not None and (type(limit) is not int or gems > limit):
                raise KingdomError("price_changed", gems=gems)
            await self._pay(k, {"gems": gems}, "speedup", f"b{b['id']}:{b['job']}:{b['job_end']:.3f}", now)
            b["job_end"] = now
            await self._save_building(b)
            done = await self._settle(k, buildings, now)
            return {"id": b["id"], "gems": gems, "done": done}
        return await self._write(user, body, "speedup", run)

    async def collect(self, user: dict, body: dict) -> dict:
        """ضغطة على منجم/بئر ← يجمع من كل اللي من نفس النوع (لين حد المخزن)."""
        async def run(k, buildings, now, body):
            b = self._find(buildings, body)
            res = C.PRODUCERS.get(b["kind"])
            if res is None or b["level"] < 1:
                raise KingdomError("not_found")
            space = caps(buildings)[res] - k[res]
            same = [x for x in buildings if C.PRODUCERS.get(x["kind"]) == res and x["level"] >= 1]
            available = sum(int(stored(x, now)) for x in same)
            if available < C.COLLECT_MIN:
                raise KingdomError("nothing")
            if space <= 0:
                raise KingdomError("storage_full", res=res)
            left, taken = space, {}
            for x in sorted(same, key=lambda x: (x["id"] != b["id"], x["id"])):    # المضغوط أول
                have = stored(x, now)
                take = int(min(have, left))
                if take <= 0:
                    continue
                left -= take
                taken[x["id"]] = take
                if x["job"]:
                    x["held"] = have - take
                else:
                    x["held"], x["since"] = have - take, now
                await self._save_building(x)
            total = sum(taken.values())
            await self._change(k, res, total, "collect", f"{res}:{now:.3f}", now)
            return {"res": res, "amount": total, "from": {str(i): v for i, v in taken.items()},
                    "full": left <= 0 and available > total}
        return await self._write(user, body, "collect", run)

    async def clear(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            b = self._find(buildings, body)
            if not is_obstacle(b):
                raise KingdomError("not_found")
            if b["job"]:
                raise KingdomError("busy")
            if builders(buildings)["free"] < 1:
                raise KingdomError("no_builder")
            spec = C.OBSTACLES[b["kind"]]
            cost = {spec["res"]: spec["cost"]}
            await self._pay(k, cost, "clear", f"o{b['id']}", now)
            b.update(job="clear", job_start=now, job_end=now + spec["time"], job_paid=cost)
            await self._save_building(b)
            return {"id": b["id"]}
        return await self._write(user, body, "clear", run)


KINGDOM = Service()
