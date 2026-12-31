"""محرك معارك مملكة زينا (المرحلة 3) — محاكاة نقية وحتمية على السيرفر.

• نفس المدخلات = نفس النتيجة بالضبط (ما فيه عشوائية بالمعركة، والوقت خطوات ثابتة BATTLE_TICK) ← الإعادة
  (replay) تنحسب من جديد من المدخلات المحفوظة وتطلع نفس المعركة، بدون ما نخزّن آلاف الإطارات بالقاعدة.
• «اللقطة» (snapshot) فيها كل الأرقام اللازمة (صحة المباني وضرر الدفاعات وأرقام الجنود بمستوياتهم) ← تعديل
  التوازن بعدين ما يخرّب الإعادات القديمة. SIM_VERSION يتغير بس لو تغيّر منطق المحاكاة نفسه.
• الجنود يمشون خط مستقيم للهدف؛ السور الحي يوقفهم ويضربونه. العملاق يروح للدفاعات أول. الساحر ضرره منطقة.
  المعالجة ما تضرب — تعالج اللي حولها وتلحق الجيش. الفارس درعه يقلل ضرر الدفاعات. فخ الرمال مخفي وينفجر مرة.
• آلات الحصار وحدات بنفس المحاكاة: المنجنيق مداه أبعد من الدفاعات ويستهدفها، الكبش يروح للقلعة وضربه على الأسوار
  مضاعف (wall)، ومدفع الحصار يضرب أي مبنى بضرر منطقة. قوة VIP تنضرب بالأرقام وقت الهجوم وتنحفظ باللقطة،
  و«درع الرمال» (ward) يخلي الفخ ينفجر بدون ضرر — كلها إضافات: المدخلات القديمة تطلع نفس النتيجة بالضبط.
• النتيجة: نسبة التدمير (المباني بدون الأسوار والفخاخ)، النجوم (٥٠٪، القلعة، ١٠٠٪)، والمدمّر — والغنيمة تنحسب
  بالخدمة (pvp.py) من المدمّر.
• «الخط الزمني» للواجهة: نقاط مفتاحية لكل جندي (يتحرك/يضرب) + صحة بالتقريب + طلقات الدفاعات + الانهيارات ←
  الواجهة تحرّكها بسلاسة، والحكم كله هنا.
"""
from __future__ import annotations

import math
import random

from zina.kingdom import config as C

SIM_VERSION = 1
NOT_COUNTED = ("wall",) + C.TRAPS                 # ما تدخل بنسبة التدمير
LOG_GAP = 0.3                                      # أقل فرق بين تسجيلين للصحة (حجم الخط الزمني)
HEALER_KEY_GAP = 0.5                               # المعالجة تلحق هدف يتحرك ← نقطة كل نص ثانية
EPS = 1e-9


# ═══════════════════════ اللقطة ═══════════════════════
def building_stats(kind: str, level: int) -> dict:
    info = C.level_info(kind, level) or {}
    out = {"hp": int(info.get("hp") or 300)}
    if kind in C.DEFENSES:
        out.update(dps=info["dps"], range=info["range"], hit=info["hit"])
    if kind in C.TRAPS:
        out.update(damage=info["damage"], trigger=info["trigger"], splash=info["splash"])
    return out


def snapshot_buildings(buildings: list[dict]) -> list[dict]:
    """مباني القرية اللي تدخل المعركة (بدون العوائق وبدون اللي لسا تنبني من الصفر)."""
    out = []
    for b in buildings:
        if b["kind"] not in C.BUILDINGS or b["level"] < 1:
            continue
        out.append({"id": b["id"], "kind": b["kind"], "level": b["level"], "x": b["x"], "y": b["y"],
                    "s": C.size_of(b["kind"]), **building_stats(b["kind"], b["level"])})
    return out


def _boost(value, boost: float):
    return int(round(value * (1 + boost))) if boost else value


def troop_stats(kind: str, level: int, boost: float = 0.0) -> dict:
    """boost: زيادة القوة (VIP) على الصحة والضرر والعلاج — تنحفظ باللقطة ← الإعادة نفسها."""
    t, lv = C.TROOPS[kind], C.troop_level(kind, level)
    return {"level": level, "hp": _boost(lv["hp"], boost), "dps": _boost(lv["dps"], boost),
            "heal": _boost(lv.get("heal", 0), boost), "speed": t["speed"],
            "range": t["range"], "target": t["target"], "splash": t.get("splash", 0), "armor": t.get("armor", 0),
            "hit": t["hit"]}


def siege_stats(kind: str, level: int, boost: float = 0.0) -> dict:
    """أرقام آلة حصار بمستوى الورشة (نفس شكل troop_stats + wall + siege)."""
    m = C.SIEGE[kind]
    level = max(1, min(level, len(m["levels"])))
    lv = C.siege_level(kind, level)
    return {"level": level, "hp": _boost(lv["hp"], boost), "dps": _boost(lv["dps"], boost), "heal": 0,
            "speed": m["speed"], "range": m["range"], "target": m["target"], "splash": m["splash"],
            "armor": m["armor"], "hit": m["hit"], "wall": m["wall"], "siege": True}


def visible(snap: list[dict]) -> list[dict]:
    """اللي يشوفه المهاجم قبل المعركة (الفخاخ مخفية)."""
    return [b for b in snap if b["kind"] not in C.TRAPS]


def deploy_ok(snap: list[dict], x: float, y: float) -> bool:
    """ينزل الجندي على الأرض بس، وبعيد عن المباني الظاهرة بمربع (DEPLOY_MARGIN)."""
    if not (0 <= x <= C.GRID and 0 <= y <= C.GRID):
        return False
    m = C.DEPLOY_MARGIN
    for b in visible(snap):
        if b["x"] - m < x < b["x"] + b["s"] + m and b["y"] - m < y < b["y"] + b["s"] + m:
            return False
    return True


def counted(snap: list[dict]) -> list[dict]:
    return [b for b in snap if b["kind"] not in NOT_COUNTED]


# ═══════════════════════ المحاكاة ═══════════════════════
class _Building:
    __slots__ = ("id", "kind", "x", "y", "s", "cx", "cy", "hp", "max", "alive", "counted", "defense", "trap",
                 "dps", "range", "hit", "cd", "target", "log", "log_t")

    def __init__(self, d: dict):
        self.id, self.kind, self.x, self.y, self.s = d["id"], d["kind"], d["x"], d["y"], d["s"]
        self.cx, self.cy = self.x + self.s / 2, self.y + self.s / 2
        self.hp = self.max = float(d["hp"])
        self.alive = True
        self.counted = d["kind"] not in NOT_COUNTED
        self.defense = d["kind"] in C.DEFENSES
        self.trap = d if d["kind"] in C.TRAPS else None
        self.dps, self.range, self.hit = d.get("dps", 0), d.get("range", 0), d.get("hit", 1)
        self.cd = 0.0
        self.target = None
        self.log: list = []
        self.log_t = -1.0

    def dist(self, px: float, py: float) -> float:
        dx = max(self.x - px, 0.0, px - (self.x + self.s))
        dy = max(self.y - py, 0.0, py - (self.y + self.s))
        return math.hypot(dx, dy)

    def closest(self, px: float, py: float) -> tuple[float, float]:
        return min(max(px, self.x), self.x + self.s), min(max(py, self.y), self.y + self.s)


class _Unit:
    __slots__ = ("i", "kind", "st", "x", "y", "hp", "max", "alive", "target", "state", "cd", "keys", "log", "log_t",
                 "died", "key_t", "ally")

    def __init__(self, i: int, kind: str, st: dict, x: float, y: float):
        self.i, self.kind, self.st, self.x, self.y = i, kind, st, x, y
        self.hp = self.max = float(st["hp"])
        self.alive = True
        self.target = None
        self.ally = None
        self.state = ""
        self.cd = 0.0
        self.keys: list = []
        self.log: list = []
        self.log_t = -1.0
        self.died = None
        self.key_t = -1.0


def _r(v: float, n: int = 2) -> float:
    return round(v + 0.0, n)


def simulate(snap: list[dict], troops: dict[str, dict], deploys: list[list], seconds: float | None = None,
             ward: bool = False) -> dict:
    """snap: مباني اللقطة. troops: {النوع: troop_stats/siege_stats}. deploys: [[النوع، x، y], …] بالترتيب.
    ward: «درع الرمال» (VIP) — الفخ ينفجر بس ما يضر.
    يرجع {"summary": …, "timeline": …}."""
    dt = C.BATTLE_TICK
    limit = int(round((seconds or C.BATTLE_SECONDS) / dt))
    blds = [_Building(d) for d in sorted(snap, key=lambda d: d["id"])]
    walls = {(b.x, b.y): b for b in blds if b.kind == "wall"}
    defenses = [b for b in blds if b.defense]
    traps = [b for b in blds if b.trap]
    total = sum(1 for b in blds if b.counted)
    plan = [(int(round(i * C.DEPLOY_GAP / dt)), kind, float(x), float(y)) for i, (kind, x, y) in enumerate(deploys)]
    units: list[_Unit] = []
    shots: list = []
    fallen: list = []
    sprung: list = []
    destroyed_counted = 0
    castle_down = False
    tick = 0
    next_plan = 0

    def log_b(b: _Building, t: float, force=False):
        if force or t - b.log_t >= LOG_GAP - EPS:
            b.log.append([_r(t, 1), int(math.ceil(max(0.0, b.hp)))])
            b.log_t = t

    def log_u(u: _Unit, t: float, force=False):
        if force or t - u.log_t >= LOG_GAP - EPS:
            u.log.append([_r(t, 1), int(math.ceil(max(0.0, u.hp)))])
            u.log_t = t

    def key(u: _Unit, t: float, state: str, target: int):
        u.state = state
        u.key_t = t
        u.keys.append([_r(t, 1), _r(u.x), _r(u.y), target])

    def damage_building(b: _Building, amount: float, t: float):
        nonlocal destroyed_counted, castle_down
        if not b.alive:
            return
        b.hp -= amount
        if b.hp <= EPS:
            b.hp, b.alive = 0.0, False
            log_b(b, t, True)
            fallen.append([_r(t, 1), b.id])
            if b.kind == "wall":
                walls.pop((b.x, b.y), None)
            if b.counted:
                destroyed_counted += 1
                if b.kind == "castle":
                    castle_down = True
        else:
            log_b(b, t)

    def damage_unit(u: _Unit, amount: float, t: float):
        if not u.alive:
            return
        u.hp -= amount * (1 - u.st["armor"])
        if u.hp <= EPS:
            u.hp, u.alive, u.died = 0.0, False, _r(t, 1)
            log_u(u, t, True)
            key(u, t, "dead", 0)
        else:
            log_u(u, t)

    def pick_target(u: _Unit):
        best, best_d = None, 0.0
        pool = [b for b in blds if b.alive and b.counted]
        if u.st["target"] == "defense":
            pool = [b for b in pool if b.defense] or pool
        elif u.st["target"] == "defense_only":       # (المنجنيق) الدفاعات بس — لو خلصت يوقف
            pool = [b for b in pool if b.defense]
        elif u.st["target"] == "castle":
            pool = [b for b in pool if b.kind == "castle"] or pool
        for b in pool:
            d = b.dist(u.x, u.y)
            if best is None or d < best_d - EPS:
                best, best_d = b, d
        return best

    def step_fighter(u: _Unit, t: float):
        if u.target is None or not u.target.alive:
            u.target = pick_target(u)
            if u.target is None:
                if u.state != "idle":
                    key(u, t, "idle", 0)
                return
        tgt = u.target
        if tgt.dist(u.x, u.y) <= u.st["range"] + EPS:
            if u.state != "attack" or u.keys[-1][3] != tgt.id:
                key(u, t, "attack", tgt.id)
            u.cd -= dt
            if u.cd <= EPS:
                u.cd += u.st["hit"]
                amount = u.st["dps"] * u.st["hit"]
                wall_x = u.st.get("wall", 1.0)              # (آلات الحصار) ضرر مضاعف على الأسوار
                if u.st["splash"]:
                    for b in blds:
                        if b.alive and not b.trap and (b is tgt or b.dist(tgt.cx, tgt.cy) <= u.st["splash"] + EPS):
                            damage_building(b, amount * (wall_x if b.kind == "wall" else 1.0), t)
                else:
                    damage_building(tgt, amount * (wall_x if tgt.kind == "wall" else 1.0), t)
            return
        if u.state != "move":
            key(u, t, "move", 0)
        u.cd = max(0.0, u.cd - dt)
        px, py = tgt.closest(u.x, u.y)
        dx, dy = px - u.x, py - u.y
        dist = math.hypot(dx, dy)
        travel = u.st["speed"] * dt
        reach = max(0.0, dist - u.st["range"] + 0.05)
        travel = min(travel, reach)
        nx, ny = u.x + dx / dist * travel, u.y + dy / dist * travel
        cell, here = (int(math.floor(nx)), int(math.floor(ny))), (int(math.floor(u.x)), int(math.floor(u.y)))
        wall = walls.get(cell)
        if wall is not None and wall is not tgt and cell != here:
            u.target = wall                         # سور بالطريق ← يكسره أول
            key(u, t, "attack", wall.id)
            return
        u.x, u.y = nx, ny

    def step_healer(u: _Unit, t: float, alive: list[_Unit]):
        allies = [a for a in alive if a.st["heal"] == 0]
        if not allies:
            if u.state != "idle":
                key(u, t, "idle", 0)
            return
        hurt = None
        for a in allies:
            if a.hp < a.max - EPS and math.hypot(a.x - u.x, a.y - u.y) <= u.st["range"] + EPS:
                if hurt is None or a.hp / a.max < hurt.hp / hurt.max - EPS:
                    hurt = a
        if hurt is not None:
            if u.state != "attack" or u.keys[-1][3] != -(hurt.i + 1):
                key(u, t, "attack", -(hurt.i + 1))
            u.cd -= dt
            if u.cd <= EPS:
                u.cd += u.st["hit"]
                amount = u.st["heal"] * u.st["hit"]
                for a in allies:
                    if a.hp < a.max and math.hypot(a.x - hurt.x, a.y - hurt.y) <= u.st["splash"] + EPS:
                        a.hp = min(a.max, a.hp + amount)
                        log_u(a, t)
            return
        near, near_d = None, 0.0
        for a in allies:
            d = math.hypot(a.x - u.x, a.y - u.y)
            if near is None or d < near_d - EPS:
                near, near_d = a, d
        u.cd = max(0.0, u.cd - dt)
        if near_d <= 2.0:
            if u.state != "idle":
                key(u, t, "idle", 0)
            return
        if u.state != "move" or t - u.key_t >= HEALER_KEY_GAP - EPS:
            key(u, t, "move", 0)
        travel = min(u.st["speed"] * dt, near_d - 2.0)
        u.x += (near.x - u.x) / near_d * travel
        u.y += (near.y - u.y) / near_d * travel

    while tick < limit:
        t = tick * dt
        while next_plan < len(plan) and plan[next_plan][0] <= tick:
            _p, kind, x, y = plan[next_plan]
            u = _Unit(len(units), kind, troops[kind], x, y)
            units.append(u)
            key(u, t, "spawn", 0)
            log_u(u, t, True)
            next_plan += 1
        alive = [u for u in units if u.alive]
        for u in alive:
            if not u.alive:
                continue
            if u.st["heal"]:
                step_healer(u, t, alive)
            else:
                step_fighter(u, t)
        for trap in traps:
            if not trap.alive:
                continue
            spec = trap.trap
            if any(u.alive and math.hypot(u.x - trap.cx, u.y - trap.cy) <= spec["trigger"] + EPS for u in alive):
                trap.alive = False
                sprung.append([_r(t, 1), trap.id])
                for u in ([] if ward else alive):
                    if u.alive and math.hypot(u.x - trap.cx, u.y - trap.cy) <= spec["splash"] + EPS:
                        damage_unit(u, spec["damage"], t)
        alive = [u for u in alive if u.alive]
        for d in defenses:
            if not d.alive:
                continue
            d.cd = max(0.0, d.cd - dt)
            tgt = d.target
            if tgt is None or not tgt.alive or math.hypot(tgt.x - d.cx, tgt.y - d.cy) > d.range + EPS:
                tgt, best = None, 0.0
                for u in alive:
                    dist = math.hypot(u.x - d.cx, u.y - d.cy)
                    if dist <= d.range + EPS and (tgt is None or dist < best - EPS):
                        tgt, best = u, dist
                d.target = tgt
            if tgt is not None and d.cd <= EPS:
                d.cd = d.hit
                shots.append([_r(t, 1), d.id, tgt.i])
                damage_unit(tgt, d.dps * d.hit, t)
        tick += 1
        if destroyed_counted >= total and total:
            break
        if next_plan >= len(plan) and not any(u.alive and not u.st["heal"] and u.state != "idle" for u in units):
            break                                   # ما بقى أحد يضرب (ماتوا أو واقفين بلا هدف — مثل المنجنيق بعد الدفاعات)
    end = tick * dt
    for b in blds:
        if b.log and b.alive and b.log[-1][1] != int(math.ceil(b.hp)):
            log_b(b, end, True)
    for u in units:
        if u.alive:
            if u.log[-1][1] != int(math.ceil(u.hp)):
                log_u(u, end, True)
            key(u, end, "end", 0)
    pct = int(destroyed_counted * 100 // total) if total else 0
    stars = (pct >= 50) + castle_down + (pct >= 100)
    destroyed = sorted(b.id for b in blds if not b.alive and not b.trap)
    summary = {
        "pct": pct, "stars": int(stars), "castle": castle_down, "destroyed": destroyed,
        "duration": _r(end, 1), "deployed": len(units), "lost": sum(1 for u in units if not u.alive),
        "traps": [tid for _t, tid in sprung], "sim": SIM_VERSION,
    }
    if ward:
        summary["ward"] = True
    timeline = {
        "v": SIM_VERSION, "dur": _r(end, 1), "tick": dt,
        "units": [{"i": u.i, "k": u.kind, "l": u.st["level"], "hp": int(u.max), "p": u.keys, "h": u.log,
                   "d": u.died} for u in units],
        "hp": {str(b.id): b.log for b in blds if b.log},
        "shots": shots, "fall": fallen, "traps": sprung,
    }
    if ward:
        timeline["ward"] = True
    return {"summary": summary, "timeline": timeline}


# ═══════════════════════ القرى المهجورة (لما ما فيه خصم لاعب) ═══════════════════════
PVE_NAMES = ("واحة السراب", "قصر الرمال", "حصن النخيل", "قرية الكثبان", "برج الغروب", "سوق القوافل",
             "واحة الفيروز", "قلعة الريح", "مخيم البدو", "أطلال الذهب")
PVE_KINDS = (("cannon", 1.0), ("archer_tower", 1.0), ("gold_storage", 1.0), ("elixir_storage", 1.0),
             ("gold_mine", 0.6), ("elixir_collector", 0.6), ("barracks", 1.0), ("army_camp", 1.0),
             ("sand_trap", 1.0), ("builder_hut", 0.4))


def _top_level(kind: str, castle: int) -> int:
    return max((i + 1 for i, lv in enumerate(C.BUILDINGS[kind]["levels"]) if lv["castle"] <= castle), default=0)


def pve_village(castle: int, seed: int) -> tuple[str, list[dict]]:
    """قرية مهجورة ثابتة لكل seed: قلعة بالنص ودفاعات ومخازن حسب المستوى، وسور حول القلب من المستوى ٢."""
    rng = random.Random(seed)
    castle = max(1, min(C.CASTLE_MAX, castle))
    name = PVE_NAMES[seed % len(PVE_NAMES)]
    grid = [[False] * C.GRID for _ in range(C.GRID)]
    out: list[dict] = []

    def free(x, y, s, gap):
        if x - gap < 0 or y - gap < 0 or x + s + gap > C.GRID or y + s + gap > C.GRID:
            return False
        return all(not grid[i][j] for i in range(x - gap, x + s + gap) for j in range(y - gap, y + s + gap))

    def put(kind, x, y, level):
        s = C.size_of(kind)
        for i in range(x, x + s):
            for j in range(y, y + s):
                grid[i][j] = True
        out.append({"id": len(out) + 1, "kind": kind, "level": level, "x": x, "y": y, "job": "", "held": 0,
                    "since": 0})

    put("castle", 14, 14, castle)
    ring = castle >= 2
    lo, hi = 12, 20                                   # السور حول القلعة (المربعات ١٢..١٩) — والباقي بفتحة لو ما كفى
    if ring:
        for i in range(lo, hi):
            for j in (lo, hi - 1):
                grid[i][j] = grid[j][i] = True          # نحجز مكانه أول
    center = C.GRID / 2
    for kind, share in PVE_KINDS:
        top = _top_level(kind, castle)
        n = int(round(C.max_count(kind, castle) * share))
        if kind in C.DEFENSES:
            n = max(n, 1)
        s = C.size_of(kind)
        near = kind in C.DEFENSES or kind in C.TRAPS or kind in C.STORAGES     # قريب من القلب (يحمونه)
        for _ in range(n if top else 0):
            level = max(1, top - rng.randrange(0, 2))
            for _try in range(400):
                x, y = rng.randrange(1, C.GRID - s), rng.randrange(1, C.GRID - s)
                d = math.hypot(x + s / 2 - center, y + s / 2 - center)
                if near and d > 9.5 + _try / 60:
                    continue
                if free(x, y, s, 0 if kind in C.TRAPS else 1):
                    put(kind, x, y, level)
                    break
    if ring:
        top = _top_level("wall", castle)
        budget = C.max_count("wall", castle)
        cells = [(i, lo) for i in range(lo, hi)] + [(hi - 1, j) for j in range(lo + 1, hi)] + \
                [(i, hi - 1) for i in range(hi - 2, lo - 1, -1)] + [(lo, j) for j in range(hi - 2, lo, -1)]
        for x, y in cells[:budget]:
            out.append({"id": len(out) + 1, "kind": "wall", "level": max(1, top - rng.randrange(0, 2)), "x": x,
                        "y": y, "job": "", "held": 0, "since": 0})
    return name, out
