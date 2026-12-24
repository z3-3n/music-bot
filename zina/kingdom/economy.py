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
    """إنتاج المملكة كلها بالساعة لكل مورد."""
    total = {key: 0.0 for key in C.RESOURCE_KEYS}
    for kind, level in buildings.items():
        if kind in C.BUILDING_RULES:
            for res, amount in building_output(kind, level).items():
                total[res] += amount
    return total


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
    return {"key": key, "label": label, "value": per_level * level, "later": C.BUILDING_RULES[kind]["later"]}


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


def produce(resources: dict, buildings: dict, seconds: float) -> dict[str, float]:
    """الموارد بعد مدة بنفس المباني — الزيادة ما تتعدى المخزن (واللي فوقه من قبل ما ينقص)."""
    if seconds <= 0:
        return dict(resources)
    cap = storage(buildings)
    per_hour = rates(buildings)
    out = dict(resources)
    for res, rate in per_hour.items():
        if rate <= 0:
            continue
        current = out.get(res, 0.0)
        if current < cap:
            out[res] = min(cap, current + rate * seconds / 3600.0)
    return out
