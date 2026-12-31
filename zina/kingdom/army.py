"""جيش مملكة زينا (المرحلة 2): التدريب، سعة المعسكرات، أبحاث المختبر، التشكيلات — السيرفر هو الحكم.

القواعد:
• الثكنة تدرّب وحدة ورا وحدة بالترتيب. الوقت محسوب من train_since (بداية الوحدة اللي بأول الطابور) ←
  يكمل وأنت طالع وبعد ريستارت البوت، وينحسب مع أي طلب (نفس تسوية المباني).
• السعة: مجموع سكن المعسكرات الجاهزة. الجاهز + اللي بالطابور ≤ السعة (يتأكد وقت الطلب) ← ما يتدرب جيش أكبر
  من المعسكرات. لو صار ما فيه مكان لأي سبب، الطابور يوقف (والوقت ما يتجمّع).
• التكلفة إكسير تنخصم وقت الطلب وتنحفظ مع كل عنصر بالطابور ← الإلغاء يرجع نفس المبلغ بالضبط (لين حد المخزن).
• مستوى الجندي لكل نوع (مو لكل وحدة): البحث يرفع مستوى النوع كله. بحث واحد بالمختبر بنفس الوقت،
  وما يتطور المختبر وهو يبحث (والعكس). مستوى المختبر يحدد أعلى مستوى للجنود.
• الثكنة: مستواها يفتح أنواع الجنود (barracks.unlocks). وهي قيد البناء (مستوى 0) ما تدرّب.
• كل تغيير بمورد يمر من _change (zk2_ledger)، وكل عملية عبر _write (rid + سجل العمليات) — مثل المرحلة 1.
"""
from __future__ import annotations

import json
import re

from zina.kingdom import config as C
from zina.kingdom.errors import KingdomError

EPS = 1e-6
PRESET_NAME_MAX = 16
PRESET_COUNT_MAX = 300


# ═══════════════════════ حسابات نقية ═══════════════════════
def building_level(buildings: list[dict], kind: str) -> int:
    return max((b["level"] for b in buildings if b["kind"] == kind), default=0)


def capacity(buildings: list[dict]) -> int:
    return sum(C.level_info("army_camp", b["level"])["housing"]
               for b in buildings if b["kind"] == "army_camp" and b["level"] >= 1)


def housing(kind: str) -> int:
    return C.TROOPS[kind]["housing"]


def unlocked(buildings: list[dict], kind: str) -> bool:
    return building_level(buildings, "barracks") >= C.troop_unlock_barracks(kind)


def used_housing(counts: dict[str, int]) -> int:
    return sum(housing(kind) * n for kind, n in counts.items() if kind in C.TROOPS)


def queued_counts(queue: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in queue:
        out[item["kind"]] = out.get(item["kind"], 0) + item["count"]
    return out


def queue_remaining(queue: list[dict], since: float, now: float) -> float:
    """الوقت الباقي لين يخلص الطابور كله (الوحدة الأولى بدأت من since)."""
    total = sum(item["count"] * item["each"] for item in queue if item["count"] > 0)
    head = next((item for item in queue if item["count"] > 0), None)
    if head is None:
        return 0.0
    return max(0.0, total - min(max(0.0, now - since), head["each"]))


def progress(queue: list[dict], since: float, now: float, free: int, force: bool = False):
    """يحسب اللي خلص تدريبه لين now (أو كله لو force) بدون ما يعدّل الأصل.

    يرجع (trained {kind: n}, counts الجديدة {item_id: count}, since الجديد).
    """
    trained: dict[str, int] = {}
    left = {item["id"]: item["count"] for item in queue}
    t = since
    for item in queue:
        n_left = left[item["id"]]
        if n_left <= 0:
            continue
        h = housing(item["kind"])
        space = max(0, free) // h
        by_time = n_left if force else max(0, int((now - t + EPS) // item["each"]))
        n = min(n_left, by_time, space)
        if n > 0:
            left[item["id"]] -= n
            free -= n * h
            trained[item["kind"]] = trained.get(item["kind"], 0) + n
            if not force:
                t += n * item["each"]
        if left[item["id"]] > 0:
            if space < min(n_left, by_time):          # ما فيه مكان ← الطابور واقف (الوقت ما يتجمّع)
                t = now
            break
    if force or not any(v > 0 for v in left.values()):
        t = now
    return trained, left, t


def clean_name(value, slot: int) -> str:
    text = value if isinstance(value, str) else ""
    text = re.sub(r"[\x00-\x1f\x7f<>]", "", text).strip()[:PRESET_NAME_MAX]
    return text or f"تشكيلة {slot + 1}"


# ═══════════════════════ عمليات الجيش (جزء من Service) ═══════════════════════
class ArmyMixin:
    """يفترض من Service: store, _write, _change, _pay, _event, caps (عبر service)."""

    # ─────────── القراءة والحفظ ───────────
    async def _army(self, kid: int) -> dict:
        troops = {kind: {"level": 1, "count": 0} for kind in C.TROOPS}
        for kind, level, count in await self.store.all(
                "SELECT kind, level, count FROM zk2_troops WHERE kingdom=?", (kid,)):
            if kind in troops:
                troops[kind] = {"level": level, "count": count}
        queue = [{"id": i, "kind": kind, "count": n, "each": each, "cost": cost}
                 for i, kind, n, each, cost in await self.store.all(
                     "SELECT id, kind, count, each, cost FROM zk2_queue WHERE kingdom=? ORDER BY id", (kid,))]
        row = await self.store.one("SELECT kind, level, start, end, paid FROM zk2_research WHERE kingdom=?", (kid,))
        research = dict(zip(("kind", "level", "start", "end", "paid"), row)) if row else None
        presets = [{"slot": slot, "name": name, "army": json.loads(army)}
                   for slot, name, army in await self.store.all(
                       "SELECT slot, name, army FROM zk2_presets WHERE kingdom=? ORDER BY slot", (kid,))]
        return {"troops": troops, "queue": queue, "research": research, "presets": presets}

    async def _save_troop(self, kid: int, kind: str, level: int, count: int) -> None:
        await self.store.run(
            "INSERT INTO zk2_troops(kingdom, kind, level, count) VALUES(?,?,?,?) "
            "ON CONFLICT(kingdom, kind) DO UPDATE SET level=excluded.level, count=excluded.count",
            (kid, kind, level, count))

    async def _set_since(self, k: dict, since: float) -> None:
        k["train_since"] = since
        await self.store.run("UPDATE zk2_kingdoms SET train_since=? WHERE id=?", (since, k["id"]))

    # ─────────── التسوية (تنادى من _settle) ───────────
    async def _settle_army(self, k: dict, buildings: list[dict], now: float, force_train: bool = False) -> list[dict]:
        kid = k["id"]
        army = await self._army(kid)
        done = []
        r = army["research"]
        if r and r["end"] <= now:
            troop = army["troops"][r["kind"]]
            troop["level"] = r["level"]
            await self._save_troop(kid, r["kind"], r["level"], troop["count"])
            await self.store.run("DELETE FROM zk2_research WHERE kingdom=?", (kid,))
            await self._event(kid, "researched", {"troop": r["kind"], "level": r["level"]}, r["end"])
            done.append({"job": "research", "troop": r["kind"], "level": r["level"]})
        if army["queue"]:
            counts = {kind: t["count"] for kind, t in army["troops"].items()}
            free = capacity(buildings) - used_housing(counts)
            trained, left, since = progress(army["queue"], k["train_since"], now, free, force_train)
            for kind, n in trained.items():
                t = army["troops"][kind]
                t["count"] += n
                await self._save_troop(kid, kind, t["level"], t["count"])
            for item in army["queue"]:
                if left[item["id"]] != item["count"]:
                    if left[item["id"]] <= 0:
                        await self.store.run("DELETE FROM zk2_queue WHERE id=?", (item["id"],))
                    else:
                        await self.store.run("UPDATE zk2_queue SET count=? WHERE id=?", (left[item["id"]], item["id"]))
            if since != k["train_since"]:
                await self._set_since(k, since)
            if trained:
                await self._event(kid, "trained", {"troops": trained}, now)
                done.append({"job": "trained", "troops": trained})
        return done

    # ─────────── العرض ───────────
    @staticmethod
    def _army_view(k: dict, buildings: list[dict], army: dict, now: float) -> dict:
        counts = {kind: t["count"] for kind, t in army["troops"].items()}
        queued = queued_counts(army["queue"])
        return {
            "capacity": capacity(buildings), "used": used_housing(counts), "queued": used_housing(queued),
            "troops": army["troops"],
            "queue": [{"id": q["id"], "kind": q["kind"], "count": q["count"], "each": q["each"]} for q in army["queue"]],
            "since": k["train_since"], "remaining": queue_remaining(army["queue"], k["train_since"], now),
            "research": ({key: army["research"][key] for key in ("kind", "level", "start", "end")}
                         if army["research"] else None),
            "presets": army["presets"],
            "barracks": building_level(buildings, "barracks"), "lab": building_level(buildings, "laboratory"),
        }

    # ─────────── أدوات التحقق ───────────
    @staticmethod
    def _troop_kind(body: dict) -> str:
        kind = body.get("kind")
        if not isinstance(kind, str) or kind not in C.TROOPS:
            raise KingdomError("unknown_troop")
        return kind

    @staticmethod
    def _count(body: dict, low: int = 1, high: int = C.MAX_TRAIN_PER_REQUEST, default: int | None = None) -> int:
        value = body.get("count", default)
        if type(value) is not int or not (low <= value <= high):
            raise KingdomError("bad_request")
        return value

    @staticmethod
    def _need_barracks(buildings: list[dict], kind: str) -> None:
        level = building_level(buildings, "barracks")
        if level < 1:
            raise KingdomError("no_barracks")
        need = C.troop_unlock_barracks(kind)
        if level < need:
            raise KingdomError("troop_locked", barracks=need)

    async def _queue_troops(self, k: dict, buildings: list[dict], army: dict, wanted: list[tuple[str, int]],
                            now: float, ref: str) -> dict:
        """يضيف للطابور (كلها أو ولا شي): يتأكد من الفتح والسعة والطابور والإكسير ثم يخصم ويحفظ."""
        for kind, _n in wanted:
            self._need_barracks(buildings, kind)
        counts = {kind: t["count"] for kind, t in army["troops"].items()}
        free = capacity(buildings) - used_housing(counts) - used_housing(queued_counts(army["queue"]))
        need = sum(housing(kind) * n for kind, n in wanted)
        if need > free:
            raise KingdomError("housing", free=max(0, free), need=need)
        queue = army["queue"]
        new_items = 0
        last_kind = queue[-1]["kind"] if queue else None
        for kind, _n in wanted:
            if kind != last_kind:
                new_items += 1
                last_kind = kind
        if len(queue) + new_items > C.MAX_QUEUE_ITEMS:
            raise KingdomError("queue_full")
        priced = []
        total = 0
        for kind, n in wanted:
            each_cost = C.troop_level(kind, army["troops"][kind]["level"])["train"]
            priced.append((kind, n, each_cost))
            total += each_cost * n
        await self._pay(k, {"elixir": total}, "train", ref, now)
        if not any(q["count"] > 0 for q in queue):
            await self._set_since(k, now)                 # الطابور كان فاضي ← يبدأ الحين
        speed = C.VIP_TRAIN_SPEED if await self._vip_active(k["owner"], now) else 1.0     # VIP: تدريب أسرع
        for kind, n, each_cost in priced:
            each = float(C.TROOPS[kind]["time"]) * speed
            last = queue[-1] if queue else None
            if last and last["kind"] == kind and last["each"] == each and last["cost"] == each_cost:
                last["count"] += n
                await self.store.run("UPDATE zk2_queue SET count=? WHERE id=?", (last["count"], last["id"]))
            else:
                qid = await self.store.run("INSERT INTO zk2_queue(kingdom, kind, count, each, cost) VALUES(?,?,?,?,?)",
                                           (k["id"], kind, n, each, each_cost))
                queue.append({"id": qid, "kind": kind, "count": n, "each": each, "cost": each_cost})
        return {"cost": total}

    # ─────────── التدريب ───────────
    async def train(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            kind = self._troop_kind(body)
            count = self._count(body)
            army = await self._army(k["id"])
            out = await self._queue_troops(k, buildings, army, [(kind, count)], now, f"train:{kind}:{now:.3f}")
            return {"kind": kind, "count": count, **out}
        return await self._write(user, body, "train", run)

    async def untrain(self, user: dict, body: dict) -> dict:
        """يشيل من الطابور (العنصر كامل أو عدد منه) ويرجع تكلفته بالضبط — لين حد المخزن."""
        from zina.kingdom.service import caps

        async def run(k, buildings, now, body):
            qid = body.get("id")
            if type(qid) is not int:
                raise KingdomError("bad_request")
            army = await self._army(k["id"])
            queue = army["queue"]
            item = next((q for q in queue if q["id"] == qid), None)
            if item is None:
                raise KingdomError("not_found")
            n = self._count(body, 1, item["count"], default=item["count"])
            head = next((q for q in queue if q["count"] > 0), None)
            item["count"] -= n
            if item["count"] <= 0:
                await self.store.run("DELETE FROM zk2_queue WHERE id=?", (qid,))
                if head is item:
                    await self._set_since(k, now)         # اللي بعده يبدأ من الحين
            else:
                await self.store.run("UPDATE zk2_queue SET count=? WHERE id=?", (item["count"], qid))
            back = await self._change(k, "elixir", item["cost"] * n, "untrain", f"q{qid}:{n}:{now:.3f}", now,
                                      caps(buildings))
            return {"id": qid, "count": n, "refund": {"elixir": back}}
        return await self._write(user, body, "untrain", run)

    async def speedup_train(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            army = await self._army(k["id"])
            left = queue_remaining(army["queue"], k["train_since"], now)
            if left <= 0:
                raise KingdomError("not_busy")
            gems = C.speedup_gems(left)
            limit = body.get("max_gems")
            if limit is not None and (type(limit) is not int or gems > limit):
                raise KingdomError("price_changed", gems=gems)
            await self._pay(k, {"gems": gems}, "speedup_train", f"t{k['id']}:{k['train_since']:.3f}:{now:.3f}", now)
            done = await self._settle_army(k, buildings, now, force_train=True)
            return {"gems": gems, "done": done}
        return await self._write(user, body, "speedup_train", run)

    async def dismiss(self, user: dict, body: dict) -> dict:
        """تسريح جنود جاهزين (بدون استرجاع) — عشان تغيّر تشكيلة جيشك."""
        async def run(k, buildings, now, body):
            kind = self._troop_kind(body)
            army = await self._army(k["id"])
            t = army["troops"][kind]
            if t["count"] < 1:
                raise KingdomError("nothing")
            n = self._count(body, 1, t["count"])
            await self._save_troop(k["id"], kind, t["level"], t["count"] - n)
            await self._event(k["id"], "dismissed", {"troop": kind, "count": n}, now)
            return {"kind": kind, "count": n}
        return await self._write(user, body, "dismiss", run)

    # ─────────── المختبر ───────────
    async def research(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            kind = self._troop_kind(body)
            lab = next((b for b in buildings if b["kind"] == "laboratory" and b["level"] >= 1), None)
            if lab is None:
                raise KingdomError("no_lab")
            if lab["job"]:
                raise KingdomError("lab_busy")
            army = await self._army(k["id"])
            if army["research"]:
                raise KingdomError("research_busy")
            if not unlocked(buildings, kind):
                raise KingdomError("troop_locked", barracks=C.troop_unlock_barracks(kind))
            level = army["troops"][kind]["level"]
            nxt = C.troop_level(kind, level + 1)
            if nxt is None:
                raise KingdomError("max_level")
            if lab["level"] < nxt["lab"]:
                raise KingdomError("lab_required", lab=nxt["lab"])
            cost = nxt["research"]
            await self._pay(k, {"elixir": cost}, "research", f"r:{kind}>{level + 1}", now)
            await self.store.run("INSERT INTO zk2_research(kingdom, kind, level, start, end, paid) VALUES(?,?,?,?,?,?)",
                                 (k["id"], kind, level + 1, now, now + nxt["rtime"], cost))
            await self._event(k["id"], "research_start", {"troop": kind, "level": level + 1}, now)
            return {"kind": kind, "level": level + 1, "end": now + nxt["rtime"]}
        return await self._write(user, body, "research", run)

    async def cancel_research(self, user: dict, body: dict) -> dict:
        from zina.kingdom.service import caps

        async def run(k, buildings, now, body):
            army = await self._army(k["id"])
            r = army["research"]
            if not r:
                raise KingdomError("not_busy")
            await self.store.run("DELETE FROM zk2_research WHERE kingdom=?", (k["id"],))
            back = await self._change(k, "elixir", int(r["paid"] * C.CANCEL_REFUND), "research_cancel",
                                      f"r:{r['kind']}>{r['level']}:{r['start']:.3f}", now, caps(buildings))
            await self._event(k["id"], "research_cancelled", {"troop": r["kind"], "level": r["level"]}, now)
            return {"kind": r["kind"], "refund": {"elixir": back}}
        return await self._write(user, body, "cancel_research", run)

    async def speedup_research(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            army = await self._army(k["id"])
            r = army["research"]
            if not r:
                raise KingdomError("not_busy")
            gems = C.speedup_gems(r["end"] - now)
            limit = body.get("max_gems")
            if limit is not None and (type(limit) is not int or gems > limit):
                raise KingdomError("price_changed", gems=gems)
            await self._pay(k, {"gems": gems}, "speedup_research", f"r:{r['kind']}>{r['level']}:{r['start']:.3f}", now)
            await self.store.run("UPDATE zk2_research SET end=? WHERE kingdom=?", (now, k["id"]))
            done = await self._settle_army(k, buildings, now)
            return {"gems": gems, "done": done}
        return await self._write(user, body, "speedup_research", run)

    # ─────────── التشكيلات (اختيار الجيش) ───────────
    @staticmethod
    def _slot(body: dict) -> int:
        slot = body.get("slot")
        if type(slot) is not int or not (0 <= slot < C.PRESETS):
            raise KingdomError("bad_request")
        return slot

    async def save_preset(self, user: dict, body: dict) -> dict:
        async def run(k, buildings, now, body):
            slot = self._slot(body)
            raw = body.get("army")
            if not isinstance(raw, dict) or len(raw) > len(C.TROOPS):
                raise KingdomError("bad_request")
            army = {}
            for kind, n in raw.items():
                if kind not in C.TROOPS:
                    raise KingdomError("unknown_troop")
                if type(n) is not int or not (0 <= n <= PRESET_COUNT_MAX):
                    raise KingdomError("bad_request")
                if n:
                    army[kind] = n
            if not army:                                  # تشكيلة فاضية = حذف
                await self.store.run("DELETE FROM zk2_presets WHERE kingdom=? AND slot=?", (k["id"], slot))
                return {"slot": slot, "deleted": True}
            need, cap = used_housing(army), capacity(buildings)
            if need > cap:
                raise KingdomError("housing", free=cap, need=need)
            name = clean_name(body.get("name"), slot)
            await self.store.run(
                "INSERT INTO zk2_presets(kingdom, slot, name, army) VALUES(?,?,?,?) "
                "ON CONFLICT(kingdom, slot) DO UPDATE SET name=excluded.name, army=excluded.army",
                (k["id"], slot, name, self.store.dumps({kind: army[kind] for kind in C.TROOP_ORDER if kind in army})))
            return {"slot": slot, "name": name}
        return await self._write(user, body, "save_preset", run)

    async def train_preset(self, user: dict, body: dict) -> dict:
        """يدرّب الناقص بس من التشكيلة (التشكيلة − الجاهز − اللي بالطابور)."""
        async def run(k, buildings, now, body):
            slot = self._slot(body)
            army = await self._army(k["id"])
            preset = next((p for p in army["presets"] if p["slot"] == slot), None)
            if preset is None:
                raise KingdomError("not_found")
            queued = queued_counts(army["queue"])
            wanted = []
            for kind in C.TROOP_ORDER:
                n = preset["army"].get(kind, 0) - army["troops"][kind]["count"] - queued.get(kind, 0)
                if n > 0:
                    wanted.append((kind, n))
            if not wanted:
                raise KingdomError("army_ready")
            out = await self._queue_troops(k, buildings, army, wanted, now, f"preset{slot}:{now:.3f}")
            return {"slot": slot, "queued": dict(wanted), **out}
        return await self._write(user, body, "train_preset", run)
