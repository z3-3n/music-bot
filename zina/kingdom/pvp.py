"""الهجوم والدفاع (المرحلة 3) — البحث عن خصم، الإنزال، المحاكاة على السيرفر، الغنيمة، الحماية، التقارير والإعادة.

القواعد:
• «ابحث عن خصم» بذهب (SCOUT_COST حسب قلعتك): خصم لاعب بنفس مستوى القلعة تقريباً (±١ ثم ±٢)، بدون حماية،
  مو محجوز لغيرك، ومو محظور. لو ما فيه ← قرية مهجورة (غنيمتها من اللعبة — ما تنقص من أحد وبدون كؤوس).
  الخصم ينحجز لك SCOUT_TTL ثانية (ما يقدر غيرك يهاجمه بنفس الوقت) وتنحفظ «لقطة» من قريته وقتها.
• الفخاخ مخفية عنك قبل المعركة (السيرفر ما يرسلها أصلاً).
• «هجوم»: ترسل ترتيب الإنزال (النوع + المكان) — السيرفر يتأكد إن الجنود عندك وإن المكان مسموح، ويشغّل المحاكاة
  (battle.simulate) ويحكم. كل جندي نزل ينصرف (حتى لو عاش) — نفس قاعدة الألعاب المعروفة.
• الغنيمة: من المخازن والقلعة المدمّرة (LOOT_PCT من المخزون، بحد LOOT_CAP) + نص اللي بالمناجم/الآبار المدمّرة.
  تنخصم من الخصم فعلاً (بحد اللي عنده وقتها) وتنضاف لك لين حد مخازنك. كل شي بسجل الموارد (zk2_ledger).
• الحماية: اللاعب الجديد عنده ٧٢ ساعة حماية. تنتهي لو هاجم لاعب (مو قرية مهجورة) — والواجهة توضح القاعدة
  ويلزم تأكيد (drop_shield) قبل. اللي ينهجم عليه بقوة ياخذ حماية (٤٠٪ ← ١٢ ساعة، ٨٠٪ ← ١٦ ساعة).
• آلات الحصار (من الورشة) تنزل مع الجيش بنفس الطلب: بالكثير SIEGE_PER_ATTACK بكل هجوم (VIP: +VIP_SIEGE_EXTRA).
• VIP: قوة +VIP_POWER بأرقام الجنود والآلات (تنحفظ باللقطة)، «عين الصقر» (الفخاخ تبان بالاستكشاف)، و«درع الرمال»
  (sand_ward: الفخ ينفجر بس ما يضر). غير الـVIP لو طلب الدرع ← vip_only. كله يتأكد منه السيرفر.
• تقرير الدفاع يوصل للمدافع (zk2_battles + حدث)، والإعادة لأي طرف من المعركة تنحسب من جديد من المدخلات.
• كل شي عبر _write (rid، معاملة وحدة، سجل العمليات) ← نفس الطلب مرتين = معركة وحدة.
"""
from __future__ import annotations

import asyncio
import json
import random

from zina.kingdom import battle as BT
from zina.kingdom import config as C
from zina.kingdom.errors import KingdomError

REPLAY_GAP = 1.0                     # ثانية بين طلبين إعادة لنفس اللاعب (حماية المعالج)
SCOUT_COLS = ("kingdom", "target", "seed", "name", "castle", "trophies", "snap", "pool", "expires", "created")


def _castle(buildings: list[dict]) -> int:
    return max((b["level"] for b in buildings if b["kind"] == "castle"), default=1)


def loot_pool(snap: list[dict], amounts: dict, castle: int, stored_by_id: dict, pve: bool) -> dict:
    """كم ينسرق من كل مبنى لو انهدم: {"storage": {res: {id: n}}, "collector": {res: {id: n}}}."""
    pool = {"storage": {res: {} for res in C.STORED}, "collector": {res: {} for res in C.STORED}}
    for res in C.STORED:
        avail = C.PVE_LOOT[castle - 1] if pve else min(int(amounts.get(res, 0) * C.LOOT_PCT), C.LOOT_CAP[castle - 1])
        holders = []
        for b in snap:
            if b["kind"] == "castle":
                holders.append((b["id"], C.CASTLE_STORAGE[b["level"] - 1]))
            elif C.STORAGES.get(b["kind"]) == res:
                holders.append((b["id"], C.level_info(b["kind"], b["level"])["storage"]))
        total = sum(cap for _i, cap in holders)
        if avail <= 0 or not total:
            continue
        given = 0
        for bid, cap in holders:
            share = avail * cap // total
            pool["storage"][res][str(bid)] = share
            given += share
        if holders and avail - given > 0:
            first = str(holders[0][0])
            pool["storage"][res][first] += avail - given
    if not pve:
        for b in snap:
            res = C.PRODUCERS.get(b["kind"])
            amount = int(stored_by_id.get(b["id"], 0) * C.COLLECTOR_LOOT_PCT)
            if res and amount > 0:
                pool["collector"][res][str(b["id"])] = amount
    return pool


def pool_total(pool: dict) -> dict:
    return {res: sum(pool["storage"][res].values()) + sum(pool["collector"][res].values()) for res in C.STORED}


def parse_deploys(raw, snap: list[dict]) -> list[list]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= C.MAX_DEPLOYS:
        raise KingdomError("bad_deploy")
    out = []
    for i, item in enumerate(raw):
        if not (isinstance(item, list) and len(item) == 3 and isinstance(item[0], str)
                and (item[0] in C.TROOPS or item[0] in C.SIEGE)
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in item[1:])):
            raise KingdomError("bad_deploy", index=i)
        x, y = round(float(item[1]), 1), round(float(item[2]), 1)
        if not BT.deploy_ok(snap, x, y):
            raise KingdomError("deploy_zone", index=i)
        out.append([item[0], x, y])
    return out


def defense_shield(pct: int) -> int:
    for threshold, seconds in C.DEFENSE_SHIELDS:
        if pct >= threshold * 100:
            return seconds
    return 0


class PvpMixin:
    """يفترض من Service: store, lock, clock, _write, _kingdom, _buildings, _settle, _change, _pay, _event, _army."""

    _fresh: dict
    _replay_at: dict

    # ─────────── أدوات ───────────
    async def _kingdom_by_id(self, kid: int) -> dict | None:
        from zina.kingdom.service import K_COLS

        row = await self.store.one(f"SELECT {', '.join(K_COLS)} FROM zk2_kingdoms WHERE id=?", (kid,))
        return dict(zip(K_COLS, row)) if row else None

    async def _scout(self, kid: int) -> dict | None:
        row = await self.store.one(f"SELECT {', '.join(SCOUT_COLS)} FROM zk2_scouts WHERE kingdom=?", (kid,))
        return dict(zip(SCOUT_COLS, row)) if row else None

    async def _drop_scout(self, kid: int) -> None:
        sc = await self._scout(kid)
        if sc is None:
            return
        if sc["target"]:
            await self.store.run("UPDATE zk2_kingdoms SET busy_until=0 WHERE id=?", (sc["target"],))
        await self.store.run("DELETE FROM zk2_scouts WHERE kingdom=?", (kid,))

    @staticmethod
    def _scout_view(sc: dict, now: float, vip: bool = False) -> dict:
        snap = json.loads(sc["snap"])
        out = {"name": sc["name"], "castle": sc["castle"], "trophies": sc["trophies"], "pve": not sc["target"],
               "buildings": BT.visible(snap), "loot": pool_total(json.loads(sc["pool"])),
               "expires": sc["expires"], "left": max(0.0, sc["expires"] - now), "hawk": vip}
        if vip:                                     # VIP «عين الصقر»: الفخاخ المخفية تبان (لغير الـVIP ما تنرسل أصلاً)
            out["traps"] = [{"id": b["id"], "kind": b["kind"], "x": b["x"], "y": b["y"], "s": b["s"],
                             "trigger": b.get("trigger", 0), "splash": b.get("splash", 0)}
                            for b in snap if b["kind"] in C.TRAPS]
        return out

    async def _pvp_view(self, k: dict, castle: int, now: float) -> dict:
        unseen = await self.store.one("SELECT COUNT(*) FROM zk2_battles WHERE defender=? AND seen=0", (k["id"],))
        sc = await self.store.one("SELECT expires FROM zk2_scouts WHERE kingdom=?", (k["id"],))
        shield = k["shield_until"] if k["shield_until"] > now else 0
        return {"trophies": k["trophies"], "shield": shield, "shield_kind": k["shield_kind"] if shield else "",
                "unseen": unseen[0] if unseen else 0, "scouting": bool(sc and sc[0] > now),
                "cost": C.SCOUT_COST[castle - 1]}

    async def _pick_target(self, k: dict, castle: int, last: int, now: float) -> dict | None:
        for spread in (1, 2):
            row = await self.store.one(
                "SELECT k.id FROM zk2_kingdoms k JOIN zk2_buildings b ON b.kingdom=k.id AND b.kind='castle' "
                "LEFT JOIN zk2_players p ON p.uid=k.owner "
                "WHERE k.id<>? AND k.id<>? AND k.shield_until<=? AND k.busy_until<=? AND COALESCE(p.banned,0)=0 "
                "AND b.level BETWEEN ? AND ? ORDER BY random() LIMIT 1",
                (k["id"], last, now, now, castle - spread, castle + spread))
            if row:
                return await self._kingdom_by_id(row[0])
        return None

    # ─────────── البحث عن خصم ───────────
    async def find_opponent(self, user: dict, body: dict) -> dict:
        from zina.kingdom.service import stored

        async def run(k, buildings, now, body):
            army = await self._army(k["id"])
            siege = await self._siege(k["id"])
            if not any(t["count"] for t in army["troops"].values()) and not any(siege["machines"].values()):
                raise KingdomError("no_army")
            castle = _castle(buildings)
            prev = await self._scout(k["id"])
            last = prev["target"] if prev else 0
            await self._drop_scout(k["id"])
            cost = C.SCOUT_COST[castle - 1]
            await self._pay(k, {"gold": cost}, "scout", f"scout:{now:.3f}", now)
            target = await self._pick_target(k, castle, last, now)
            seed = random.randrange(1, 2 ** 31)
            if target is not None:
                tb = await self._buildings(target["id"])
                await self._settle(target, tb, now)
                snap = BT.snapshot_buildings(tb)
                tcastle = _castle(tb)
                pool = loot_pool(snap, target, tcastle, {b["id"]: stored(b, now) for b in tb}, False)
                name, trophies = target["name"], target["trophies"]
                await self.store.run("UPDATE zk2_kingdoms SET busy_until=? WHERE id=?",
                                     (now + C.SCOUT_TTL + 5, target["id"]))
            else:
                tcastle = castle
                name, village = BT.pve_village(castle, seed)
                snap = BT.snapshot_buildings(village)
                pool = loot_pool(snap, {}, tcastle, {}, True)
                trophies = 0
            sc = {"kingdom": k["id"], "target": target["id"] if target else 0, "seed": seed, "name": name,
                  "castle": tcastle, "trophies": trophies, "snap": self.store.dumps(snap),
                  "pool": self.store.dumps(pool), "expires": now + C.SCOUT_TTL, "created": now}
            await self.store.run(f"INSERT INTO zk2_scouts({', '.join(SCOUT_COLS)}) VALUES({', '.join('?' * len(SCOUT_COLS))})",
                                 tuple(sc[c] for c in SCOUT_COLS))
            return {"scout": self._scout_view(sc, now, await self._vip_active(k["owner"], now)), "cost": cost}
        return await self._write(user, body, "find_opponent", run)

    async def scout(self, uid: int) -> dict:
        async with self.lock:
            k = await self._kingdom(uid)
            if k is None:
                raise KingdomError("no_kingdom")
            sc = await self._scout(k["id"])
            now = self.clock()
            vip = await self._vip_active(uid, now)
            return {"scout": self._scout_view(sc, now, vip) if sc and sc["expires"] > now else None, "now": now}

    async def leave_battle(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            await self._drop_scout(k["id"])
            return {"left": True}
        return await self._write(user, body, "leave_battle", run)

    # ─────────── الهجوم ───────────
    async def attack(self, user: dict, body: dict) -> dict:
        from zina.kingdom.service import caps, stored

        async def run(k, buildings, now, body):
            sc = await self._scout(k["id"])
            if sc is None:
                raise KingdomError("no_scout")
            if sc["expires"] < now:
                raise KingdomError("scout_expired")
            snap = json.loads(sc["snap"])
            deploys = parse_deploys(body.get("deploys"), snap)
            army = await self._army(k["id"])
            siege = await self._siege(k["id"])
            vip = await self._vip_active(k["owner"], now)
            used: dict[str, int] = {}
            for kind, _x, _y in deploys:
                used[kind] = used.get(kind, 0) + 1
            for kind, n in used.items():
                have = siege["machines"][kind] if kind in C.SIEGE else army["troops"][kind]["count"]
                if have < n:
                    raise KingdomError("not_enough_troops", kind=kind, have=have)
            machines = sum(n for kind, n in used.items() if kind in C.SIEGE)
            limit = C.SIEGE_PER_ATTACK + (C.VIP_SIEGE_EXTRA if vip else 0)
            if machines > limit:
                raise KingdomError("siege_limit", limit=limit, vip=vip)
            ward = body.get("sand_ward") is True
            if ward and not vip:
                raise KingdomError("vip_only")
            pve = not sc["target"]
            target = None
            if not pve:
                if k["shield_until"] > now and body.get("drop_shield") is not True:
                    raise KingdomError("shield_active", until=k["shield_until"], shield=k["shield_kind"])
                target = await self._kingdom_by_id(sc["target"])
                if target is None:
                    raise KingdomError("target_gone")
            boost = C.VIP_POWER if vip else 0.0
            mlevel = max(1, max((b["level"] for b in buildings if b["kind"] == "siege_workshop"), default=1))
            troops = {kind: (BT.siege_stats(kind, mlevel, boost) if kind in C.SIEGE
                             else BT.troop_stats(kind, army["troops"][kind]["level"], boost)) for kind in used}
            sim = await asyncio.to_thread(BT.simulate, snap, troops, deploys, None, ward)
            summary = sim["summary"]
            for kind, n in used.items():
                await self.store.run("UPDATE zk2_troops SET count=count-? WHERE kingdom=? AND kind=?", (n, k["id"], kind))
            bid = await self.store.run(
                "INSERT INTO zk2_battles(at, attacker, defender, a_name, d_name, pve, sim, input, result, seen) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (now, k["id"], target["id"] if target else 0, k["name"], sc["name"], int(pve), BT.SIM_VERSION,
                 self.store.dumps({"snap": snap, "troops": troops, "deploys": deploys, "ward": ward}), "{}", int(pve)))
            ref = f"battle:{bid}"
            destroyed = {str(i) for i in summary["destroyed"]}
            pool = json.loads(sc["pool"])
            taken = {res: 0 for res in C.STORED}
            if pve:
                for res in C.STORED:
                    taken[res] = sum(n for i, n in pool["storage"][res].items() if i in destroyed)
            else:
                tb = await self._buildings(target["id"])
                await self._settle(target, tb, now)
                tb_by_id = {str(b["id"]): b for b in tb}
                for res in C.STORED:
                    want = sum(n for i, n in pool["storage"][res].items() if i in destroyed)
                    take = min(want, target[res])
                    if take > 0:
                        await self._change(target, res, -take, "raided", ref, now)
                    got = take
                    for i, n in pool["collector"][res].items():
                        b = tb_by_id.get(i)
                        if i not in destroyed or b is None or C.PRODUCERS.get(b["kind"]) != res:
                            continue
                        have = stored(b, now)
                        part = int(min(n, have))
                        if part <= 0:
                            continue
                        b["held"] = have - part
                        if not b["job"]:
                            b["since"] = now
                        await self._save_building(b)
                        got += part
                    taken[res] = got
            room = caps(buildings)
            loot = {res: await self._change(k, res, taken[res], "loot", ref, now, cap=room) for res in C.STORED}
            trophies, d_delta, dropped = 0, 0, False
            if not pve:
                if summary["stars"]:                    # فوز: لك الكؤوس كاملة، والخصم ينقص بحد اللي عنده
                    trophies = C.TROPHY_WIN_BASE + C.TROPHY_PER_STAR * summary["stars"]
                    d_delta = -min(trophies, target["trophies"])
                else:                                   # خسارة: تنقص (بحد اللي عندك) والمدافع يكسب
                    trophies = -min(C.TROPHY_LOSS, k["trophies"])
                    d_delta = C.TROPHY_LOSS
                k["trophies"] += trophies
                target["trophies"] += d_delta
                shield = defense_shield(summary["pct"])
                if shield and now + shield > target["shield_until"]:
                    target["shield_until"], target["shield_kind"] = now + shield, "defense"
                await self.store.run("UPDATE zk2_kingdoms SET trophies=?, shield_until=?, shield_kind=?, busy_until=0 "
                                     "WHERE id=?", (target["trophies"], target["shield_until"], target["shield_kind"],
                                                    target["id"]))
                dropped = k["shield_until"] > now
                if dropped:                             # هاجم لاعب ← حمايته انتهت (وافق عليها قبل)
                    k["shield_until"], k["shield_kind"] = now, ""
                await self.store.run("UPDATE zk2_kingdoms SET trophies=?, shield_until=?, shield_kind=? WHERE id=?",
                                     (k["trophies"], k["shield_until"], k["shield_kind"], k["id"]))
                await self._event(target["id"], "raided", {
                    "name": k["name"], "pct": summary["pct"], "stars": summary["stars"], "lost": taken,
                    "trophies": d_delta, "battle": bid, "shield": shield}, now)
            result = {"id": bid, "pve": pve, "name": sc["name"], "pct": summary["pct"], "stars": summary["stars"],
                      "castle": summary["castle"], "loot": loot, "lost": taken, "trophies": trophies,
                      "d_trophies": d_delta, "duration": summary["duration"], "deployed": summary["deployed"],
                      "used": used, "shield_dropped": dropped, "vip": vip, "ward": ward,
                      "ward_saved": len(summary["traps"]) if ward else 0}
            await self.store.run("UPDATE zk2_battles SET result=? WHERE id=?", (self.store.dumps(result), bid))
            await self._event(k["id"], "battle", {"name": sc["name"], "pct": summary["pct"], "stars": summary["stars"],
                                                  "loot": loot, "trophies": trophies, "pve": pve, "battle": bid}, now)
            await self.store.run("DELETE FROM zk2_scouts WHERE kingdom=?", (k["id"],))
            await self._prune_battles(k["id"])
            if target:
                await self._prune_battles(target["id"])
            self._fresh[bid] = {"timeline": sim["timeline"], "arena": self._arena(snap, summary["traps"], False)}
            while len(self._fresh) > 8:
                self._fresh.pop(next(iter(self._fresh)))
            return {"battle": result}

        res = await self._write(user, body, "attack", run)
        bid = res["battle"]["id"]
        fresh = self._fresh.pop(bid, None)
        if fresh is None:                               # نفس الطلب مرة ثانية ← نعيد الحساب من المدخلات
            fresh = await self._replay_data(user["id"], bid)
        res.update(timeline=fresh["timeline"], arena=fresh["arena"])
        return res

    @staticmethod
    def _arena(snap: list[dict], sprung: list[int], defender: bool) -> list[dict]:
        """المباني اللي تنرسم بالإعادة: الظاهرة + الفخاخ اللي انفجرت (والمدافع يشوف فخاخه كلها)."""
        shown = set(sprung)
        return [b for b in snap if b["kind"] not in C.TRAPS or defender or b["id"] in shown]

    async def _prune_battles(self, kid: int) -> None:
        """نخلي المدخلات (للإعادة) لآخر REPLAYS_KEPT معركة بس — الملخص يبقى."""
        await self.store.run(
            "UPDATE zk2_battles SET input='' WHERE input<>'' AND id IN (SELECT id FROM zk2_battles "
            "WHERE attacker=? OR defender=? ORDER BY id DESC LIMIT -1 OFFSET ?)", (kid, kid, C.REPLAYS_KEPT))

    # ─────────── التقارير والإعادة ───────────
    async def battles(self, uid: int) -> dict:
        async with self.lock:
            k = await self._kingdom(uid)
            if k is None:
                raise KingdomError("no_kingdom")
            rows = await self.store.all(
                "SELECT id, at, attacker, defender, a_name, d_name, pve, sim, input<>'', result, seen FROM zk2_battles "
                "WHERE attacker=? OR defender=? ORDER BY id DESC LIMIT ?", (k["id"], k["id"], C.REPLAYS_KEPT))
        out = []
        for bid, at, attacker, defender, a_name, d_name, pve, sim, has_input, result, seen in rows:
            r = json.loads(result or "{}")
            mine = attacker == k["id"]
            out.append({"id": bid, "at": at, "role": "attack" if mine else "defense", "pve": bool(pve),
                        "name": d_name if mine else a_name, "pct": r.get("pct", 0), "stars": r.get("stars", 0),
                        "loot": r.get("loot", {}) if mine else r.get("lost", {}),
                        "trophies": r.get("trophies", 0) if mine else r.get("d_trophies", 0),
                        "replay": bool(has_input) and sim == BT.SIM_VERSION, "new": not mine and not seen})
        return {"battles": out}

    async def _replay_data(self, uid: int, bid: int) -> dict:
        async with self.lock:
            k = await self._kingdom(uid)
            if k is None:
                raise KingdomError("no_kingdom")
            row = await self.store.one("SELECT attacker, defender, sim, input, result, a_name FROM zk2_battles WHERE id=?",
                                       (bid,))
        if row is None or k["id"] not in (row[0], row[1]):
            raise KingdomError("not_found")
        attacker, _defender, sim, raw, result, a_name = row
        if not raw or sim != BT.SIM_VERSION:
            raise KingdomError("replay_gone")
        data = json.loads(raw)
        out = await asyncio.to_thread(BT.simulate, data["snap"], data["troops"], data["deploys"], None,
                                      bool(data.get("ward")))
        return {"timeline": out["timeline"], "battle": json.loads(result or "{}"),
                "arena": self._arena(data["snap"], out["summary"]["traps"], k["id"] != attacker),
                "role": "attack" if k["id"] == attacker else "defense", "attacker": a_name}

    async def replay(self, uid: int, body: dict) -> dict:
        bid = body.get("id")
        if not isinstance(bid, int) or isinstance(bid, bool):
            raise KingdomError("bad_request")
        now = self.clock()
        if now - self._replay_at.get(uid, 0.0) < REPLAY_GAP:
            raise KingdomError("rate")
        self._replay_at[uid] = now
        if len(self._replay_at) > 2000:
            self._replay_at.clear()
        return await self._replay_data(uid, bid)

    async def battles_seen(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            n = await self.store.one("SELECT COUNT(*) FROM zk2_battles WHERE defender=? AND seen=0", (k["id"],))
            await self.store.run("UPDATE zk2_battles SET seen=1 WHERE defender=? AND seen=0", (k["id"],))
            return {"seen": n[0] if n else 0}
        return await self._write(user, body, "battles_seen", run)
