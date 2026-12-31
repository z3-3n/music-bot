"""ورشة الحصار — صنع آلات الحصار (المنجنيق، الكبش، مدفع الحصار). السيرفر هو الحكم.

القواعد:
• الورشة تصنع آلة ورا آلة. كل عنصر بالطابور له بداية ونهاية محسوبة وقت الطلب (من نهاية اللي قبله) ←
  يكمل وأنت طالع وبعد ريستارت البوت، وينحسب مع أي طلب (نفس تسوية المباني والجيش).
• التخزين: الآلات الجاهزة + اللي بالطابور ≤ holds (حسب مستوى الورشة). ما تاخذ من سعة المعسكرات.
• مستوى الآلة = مستوى الورشة (لين آخر مستوى للآلة). مستوى الورشة يفتح الآلات بالترتيب (unlocks).
• التكلفة ذهب تنخصم وقت الطلب وتنحفظ مع العنصر ← الإلغاء يرجع نفس المبلغ بالضبط (لين حد المخزن).
• VIP: الصنع أسرع (VIP_TRAIN_SPEED) — ينحسب وقت الطلب ويثبت بالعنصر.
• الآلات تنحفظ بـ zk2_troops (نوعها مختلف عن الجنود)، وكل عملية عبر _write (rid + سجل العمليات + zk2_ledger).
"""
from __future__ import annotations

from zina.kingdom import config as C
from zina.kingdom.errors import KingdomError

EPS = 1e-6


def workshop_level(buildings: list[dict]) -> int:
    return max((b["level"] for b in buildings if b["kind"] == "siege_workshop"), default=0)


def holds(buildings: list[dict]) -> int:
    level = workshop_level(buildings)
    return C.level_info("siege_workshop", level)["holds"] if level >= 1 else 0


def machine_level(buildings: list[dict]) -> int:
    return max(1, workshop_level(buildings))


def reflow(queue: list[dict], now: float) -> list[dict]:
    """بعد ما ينشال عنصر: اللي شغال يكمل من بدايته، والباقي يمشي ورا بعض بنفس مدته (ما فيه وقت ضايع)."""
    out, t = [], None
    for q in queue:
        dur = q["end"] - q["start"]
        if t is None:
            start = q["start"] if q["start"] <= now + EPS else now
        else:
            start = t
        out.append({**q, "start": start, "end": start + dur})
        t = start + dur
    return out


class SiegeMixin:
    """يفترض من Service: store, _write, _change, _pay, _event, _vip_active."""

    async def _siege(self, kid: int) -> dict:
        machines = {kind: 0 for kind in C.SIEGE}
        for kind, count in await self.store.all("SELECT kind, count FROM zk2_troops WHERE kingdom=?", (kid,)):
            if kind in machines:
                machines[kind] = count
        queue = [{"id": i, "kind": kind, "start": start, "end": end, "cost": cost}
                 for i, kind, start, end, cost in await self.store.all(
                     "SELECT id, kind, start, end, cost FROM zk2_siege_queue WHERE kingdom=? ORDER BY id", (kid,))]
        return {"machines": machines, "queue": queue}

    async def _save_machines(self, kid: int, kind: str, count: int) -> None:
        await self.store.run(
            "INSERT INTO zk2_troops(kingdom, kind, level, count) VALUES(?,?,1,?) "
            "ON CONFLICT(kingdom, kind) DO UPDATE SET count=excluded.count", (kid, kind, count))

    async def _settle_siege(self, k: dict, buildings: list[dict], now: float, force: bool = False) -> list[dict]:
        siege = await self._siege(k["id"])
        built: dict[str, int] = {}
        last = 0.0
        for q in siege["queue"]:
            if not force and q["end"] > now + EPS:
                break
            built[q["kind"]] = built.get(q["kind"], 0) + 1
            last = max(last, min(q["end"], now))
            await self.store.run("DELETE FROM zk2_siege_queue WHERE id=?", (q["id"],))
        if not built:
            return []
        for kind, n in built.items():
            await self._save_machines(k["id"], kind, siege["machines"][kind] + n)
        await self._event(k["id"], "siege_built", {"machines": built}, now if force else last)
        return [{"job": "siege", "machines": built}]

    @staticmethod
    def _siege_view(buildings: list[dict], siege: dict, vip: bool, now: float) -> dict:
        queue = siege["queue"]
        return {
            "workshop": workshop_level(buildings), "holds": holds(buildings), "level": machine_level(buildings),
            "machines": siege["machines"],
            "queue": [{"id": q["id"], "kind": q["kind"], "start": q["start"], "end": q["end"]} for q in queue],
            "remaining": max(0.0, queue[-1]["end"] - now) if queue else 0.0,
            "per_attack": C.SIEGE_PER_ATTACK + (C.VIP_SIEGE_EXTRA if vip else 0),
        }

    # ─────────── العمليات ───────────
    @staticmethod
    def _siege_kind(body: dict) -> str:
        kind = body.get("kind")
        if not isinstance(kind, str) or kind not in C.SIEGE:
            raise KingdomError("unknown_siege")
        return kind

    async def build_siege(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            kind = self._siege_kind(body)
            level = workshop_level(buildings)
            if level < 1:
                raise KingdomError("no_workshop")
            need = C.siege_unlock(kind)
            if level < need:
                raise KingdomError("siege_locked", workshop=need)
            siege = await self._siege(k["id"])
            if len(siege["queue"]) >= C.SIEGE_QUEUE_MAX:
                raise KingdomError("queue_full")
            room = holds(buildings)
            if sum(siege["machines"].values()) + len(siege["queue"]) >= room:
                raise KingdomError("siege_full", holds=room)
            cost = C.siege_level(kind, level)["cost"]
            await self._pay(k, {"gold": cost}, "siege", f"siege:{kind}:{now:.3f}", now)
            vip = await self._vip_active(k["owner"], now)
            dur = C.SIEGE[kind]["time"] * (C.VIP_TRAIN_SPEED if vip else 1.0)
            start = max(now, siege["queue"][-1]["end"]) if siege["queue"] else now
            qid = await self.store.run("INSERT INTO zk2_siege_queue(kingdom, kind, start, end, cost) VALUES(?,?,?,?,?)",
                                       (k["id"], kind, start, start + dur, cost))
            return {"kind": kind, "id": qid, "cost": cost, "end": start + dur, "vip": vip}
        return await self._write(user, body, "build_siege", run)

    async def cancel_siege(self, user: dict, body: dict) -> dict:
        from zina.kingdom.service import caps

        async def run(k, buildings, now, body):
            qid = body.get("id")
            if type(qid) is not int:
                raise KingdomError("bad_request")
            siege = await self._siege(k["id"])
            item = next((q for q in siege["queue"] if q["id"] == qid), None)
            if item is None:
                raise KingdomError("not_found")
            await self.store.run("DELETE FROM zk2_siege_queue WHERE id=?", (qid,))
            rest = reflow([q for q in siege["queue"] if q["id"] != qid], now)
            for q in rest:
                await self.store.run("UPDATE zk2_siege_queue SET start=?, end=? WHERE id=?", (q["start"], q["end"], q["id"]))
            back = await self._change(k, "gold", item["cost"], "siege_cancel", f"sq{qid}", now, caps(buildings))
            return {"id": qid, "kind": item["kind"], "refund": {"gold": back}}
        return await self._write(user, body, "cancel_siege", run)

    async def speedup_siege(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            siege = await self._siege(k["id"])
            if not siege["queue"]:
                raise KingdomError("not_busy")
            left = siege["queue"][-1]["end"] - now
            gems = C.speedup_gems(left)
            limit = body.get("max_gems")
            if limit is not None and (type(limit) is not int or gems > limit):
                raise KingdomError("price_changed", gems=gems)
            await self._pay(k, {"gems": gems}, "speedup_siege", f"sq{siege['queue'][0]['id']}:{now:.3f}", now)
            done = await self._settle_siege(k, buildings, now, force=True)
            return {"gems": gems, "done": done}
        return await self._write(user, body, "speedup_siege", run)
