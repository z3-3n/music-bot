"""اقتصاد ZEENA KINGDOM (المرحلة 2): تكلفة/وقت التطوير، الشروط، الإنتاج، المخزن — حسابات بحتة بدون قاعدة.

كل الأرقام من config.BUILDING_RULES. السيرفر بس يستخدم هذي الدوال (الواجهة تعرض اللي يرجعه السيرفر).
"""
from __future__ import annotations

import math

from zina.kingdom import config as C


def cost(kind: str, level: int) -> dict[str, int]:
    """تكلفة الوصول للمستوى level (المستوى 1 = البناء)."""
    base = C.BUILDING_RULES[kind]["cost"]
    factor = C.COST_GROWTH ** (level - 1)
    return {res: int(math.ceil(amount * factor)) for res, amount in base.items()}


def build_seconds(kind: str, level: int) -> int:
    return min(C.MAX_BUILD_SECONDS, int(math.ceil(C.BUILDING_RULES[kind]["time"] * C.TIME_GROWTH ** (level - 1))))


def _curve(base: float, level: int) -> float:
    return base * level * C.OUTPUT_GROWTH ** (level - 1) if level > 0 else 0.0


def population(level: int) -> int:
    return int(round(_curve(C.POP_PER_HOUSE, level)))


def building_output(kind: str, level: int) -> dict[str, float]:
    """إنتاج مبنى واحد بالساعة عند مستوى معيّن."""
    out = {res: _curve(base, level) for res, base in (C.BUILDING_RULES[kind].get("output") or {}).items()}
    if kind == "house" and level > 0:
        out["gold"] = out.get("gold", 0.0) + population(level) * C.TAX_PER_PERSON
    return out


def rates(buildings: dict) -> dict[str, float]:
    """إنتاج المملكة كلها بالساعة لكل مورد (قبل الأكل)."""
    total = {key: 0.0 for key in C.RESOURCE_KEYS}
    for kind, level in buildings.items():
        if kind in C.BUILDING_RULES:
            for res, amount in building_output(kind, level).items():
                total[res] += amount
    return total


# ─────────── المرحلة 2.2: الأكل والجوع ───────────
def army_food(units: dict) -> float:
    return sum(C.UNIT_FOOD.get(kind, 0.0) * max(0, int(count)) for kind, count in units.items())


def people_food(buildings: dict) -> float:
    return population(buildings.get("house", 0)) * C.FOOD_PER_PERSON


def upkeep(buildings: dict, units: dict) -> float:
    """كم غذاء تاكله المملكة بالساعة (الجيش + السكان)."""
    return army_food(units) + people_food(buildings)


def net_rates(buildings: dict, units: dict, starving: bool = False) -> dict[str, float]:
    """الصافي بالساعة: الإنتاج ناقص أكل الغذاء؛ وقت الجوع ضرايب المنازل تنزل (STARVE_TAX)."""
    out = rates(buildings)
    out["food"] -= upkeep(buildings, units)
    if starving and buildings.get("house", 0) > 0:
        out["gold"] -= population(buildings["house"]) * C.TAX_PER_PERSON * (1 - C.STARVE_TAX)
    return out


def is_starving(resources: dict, buildings: dict, units: dict) -> bool:
    return resources.get("food", 0.0) <= 0 and net_rates(buildings, units)["food"] < 0


def food_left_seconds(resources: dict, buildings: dict, units: dict) -> int | None:
    """بعد كم ثانية يخلص الغذاء (None = ما يخلص، الإنتاج يكفي)."""
    net = net_rates(buildings, units)["food"]
    food = resources.get("food", 0.0)
    if net >= 0:
        return None
    return int(max(0.0, food) / -net * 3600)


def storage(buildings: dict) -> int:
    return int(round(C.STORAGE_BASE * C.STORAGE_GROWTH ** buildings.get("treasury", 0)))


def slots(buildings: dict) -> int:
    need, more = C.QUEUE_SLOTS_CASTLE
    return more if buildings.get("castle", 0) >= need else C.QUEUE_SLOTS


def effect(kind: str, level: int) -> dict | None:
    data = C.BUILDING_RULES[kind].get("effect")
    if not data:
        return None
    key, label, per_level = data
    return {"key": key, "label": label, "value": per_level * level, "later": C.BUILDING_RULES[kind]["later"],
            "active": bool(C.BUILDING_RULES[kind].get("active"))}


def blocker(kind: str, target: int, buildings: dict) -> dict | None:
    """ليش ما ينفع التطوير للمستوى target (بدون الموارد والطابور)؟ None = الشروط متوفرة."""
    if target > C.MAX_LEVEL:
        return {"reason": "max_level", "max": C.MAX_LEVEL}
    castle = buildings.get("castle", 0)
    need = C.BUILDING_RULES[kind]["castle"]
    if target == 1 and castle < need:
        return {"reason": "need_castle", "level": need}
    if kind != "castle" and target > castle:              # مستوى القلعة يحدد أعلى مستوى لباقي المباني
        return {"reason": "need_castle", "level": target}
    return None


def missing(have: dict, price: dict) -> dict[str, int]:
    """اللي ناقص من كل مورد (بالأعداد الصحيحة اللي يشوفها اللاعب)."""
    return {res: amount - int(math.floor(have.get(res, 0))) for res, amount in price.items()
            if math.floor(have.get(res, 0)) < amount}


def _grow(resources: dict, per_hour: dict, cap: int, seconds: float) -> dict[str, float]:
    out = dict(resources)
    for res, rate in per_hour.items():
        current = out.get(res, 0.0)
        if rate > 0 and current < cap:
            out[res] = min(cap, current + rate * seconds / 3600.0)
        elif rate < 0 and current > 0:
            out[res] = max(0.0, current + rate * seconds / 3600.0)
    return out


def produce(resources: dict, buildings: dict, seconds: float, units: dict | None = None) -> dict[str, float]:
    """الموارد بعد مدة بنفس المباني — الزيادة ما تتعدى المخزن (واللي فوقه من قبل ما ينقص).
    مع units: الجيش والسكان ياكلون الغذاء (ما ينزل تحت الصفر)، ومن لحظة ما يخلص ← ضرايب الجوع لباقي المدة."""
    if seconds <= 0:
        return dict(resources)
    cap = storage(buildings)
    if units is None:
        return _grow(resources, rates(buildings), cap, seconds)
    fed = net_rates(buildings, units)
    if fed["food"] >= 0:
        return _grow(resources, fed, cap, seconds)
    until_empty = max(0.0, resources.get("food", 0.0)) / -fed["food"] * 3600.0
    first = min(seconds, until_empty)
    out = _grow(resources, fed, cap, first) if first > 0 else dict(resources)
    if seconds > first:
        out["food"] = 0.0                                  # (لو كان فيه كسور)
        out = _grow(out, net_rates(buildings, units, starving=True), cap, seconds - first)
    return out
