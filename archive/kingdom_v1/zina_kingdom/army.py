"""جيش ZEENA KINGDOM (المرحلة 3): التدريب والمعركة — حسابات بحتة بدون قاعدة (السيرفر بس يستخدمها).

المعركة لحظية من السيرفر:
  هجوم = Σ(العدد × الهجوم × التفوّق) × (1 + المعدات%) × الجوع × الحظ(±10%)
  دفاع = (Σ(العدد × الدفاع × التفوّق) + سور القلعة) × (1 + مركز الدفاع% بعد كسر الحصار) × الجوع
  الأقوى يفوز. الخسائر محدودة (الفايز 5–15%، الخسران 20–35%) والنهب ≤ 20% من غير المحمي — ولا تنمحي مملكة أبداً.
"""
from __future__ import annotations

import math

from zina.kingdom import config as C
from zina.kingdom import economy as E


# ─────────── التدريب ───────────
def speed(buildings: dict) -> float:
    """كم تنقص مدة التدريب (0–0.75) من مستوى الثكنات."""
    level = buildings.get("barracks", 0)
    return min(C.TRAIN_SPEED_CAP, E.effect("barracks", level)["value"] / 100.0) if level else 0.0


def batch_max(buildings: dict) -> int:
    level = buildings.get("barracks", 0)
    return C.TRAIN_BATCH_BASE + C.TRAIN_BATCH_PER_LEVEL * level if level else 0


def train_seconds(kind: str, count: int, buildings: dict) -> int:
    return max(1, int(math.ceil(C.UNIT_RULES[kind]["time"] * count * (1 - speed(buildings)))))


def train_cost(kind: str, count: int) -> dict[str, int]:
    return {res: amount * count for res, amount in C.UNIT_RULES[kind]["cost"].items()}


def train_blocker(kind: str, buildings: dict) -> dict | None:
    need = C.UNIT_RULES[kind]["barracks"]
    if buildings.get("barracks", 0) < need:
        return {"reason": "need_barracks", "level": need}
    return None


# ─────────── المعركة ───────────
def _total(units: dict) -> int:
    return sum(max(0, int(n)) for n in units.values())


def _advantage(kind: str, enemy: dict) -> float:
    strong = C.UNIT_RULES[kind]["strong"]
    total = _total(enemy)
    if not strong or not total:
        return 1.0
    return 1.0 + C.ADVANTAGE * max(0, int(enemy.get(strong, 0))) / total


def gear_bonus(buildings: dict) -> float:
    level = buildings.get("workshop", 0)
    return E.effect("workshop", level)["value"] / 100.0 if level else 0.0


def defense_bonus(buildings: dict) -> float:
    level = buildings.get("defense", 0)
    return E.effect("defense", level)["value"] / 100.0 if level else 0.0


def attack_power(units: dict, enemy: dict, buildings: dict, hungry: bool = False) -> float:
    raw = sum(n * C.UNIT_RULES[k]["atk"] * _advantage(k, enemy) for k, n in units.items() if n > 0)
    return raw * (1 + gear_bonus(buildings)) * (C.HUNGRY_POWER if hungry else 1.0)


def defense_power(units: dict, enemy: dict, buildings: dict, hungry: bool = False) -> float:
    """دفاع المملكة كلها (كل الجيش اللي فيها + سور القلعة). الحصار بالهجوم يكسر جزء من مكافأة مركز الدفاع."""
    raw = sum(n * C.UNIT_RULES[k]["def"] * _advantage(k, enemy) for k, n in units.items() if n > 0)
    raw += C.CASTLE_WALL * buildings.get("castle", 1)
    siege_share = max(0, int(enemy.get("siege", 0))) / _total(enemy) if _total(enemy) else 0.0
    bonus = defense_bonus(buildings) * (1 - C.SIEGE_BREAK * min(1.0, siege_share * 2))
    return raw * (1 + bonus) * (C.HUNGRY_POWER if hungry else 1.0)


def _lose(units: dict, share: float) -> dict[str, int]:
    return {k: min(n, int(round(n * share))) for k, n in units.items() if n > 0 and int(round(n * share)) > 0}


def loot_factor(raids_today: int) -> float:
    """كم من نسبة النهب تبقى لو المملكة انتهبت raids_today مرة بآخر 24 ساعة (1 ← 0.75 ← 0.5 ← 0.25 حد أدنى)."""
    return max(C.LOOT_MIN_FACTOR, 1.0 - C.LOOT_FATIGUE * max(0, int(raids_today)))


def loot(defender_res: dict, defender_buildings: dict, survivors: dict, factor: float = 1.0) -> dict[str, int]:
    """النهب: ≤ LOOT_SHARE × factor من اللي فوق الجزء المحمي لكل مورد (بدون الجواهر)، وبحد اللي يقدر الجيش يشيله."""
    protected = E.storage(defender_buildings) * C.PROTECTED_SHARE
    share = C.LOOT_SHARE * max(0.0, min(1.0, factor))
    want = {r: int(math.floor(share * max(0.0, defender_res.get(r, 0.0) - protected)))
            for r in C.RESOURCE_KEYS if r != "gems"}
    want = {r: v for r, v in want.items() if v > 0}
    capacity = sum(n * C.UNIT_RULES[k]["carry"] for k, n in survivors.items() if n > 0)
    total = sum(want.values())
    if total > capacity:
        scale = capacity / total if total else 0.0
        want = {r: int(math.floor(v * scale)) for r, v in want.items()}
    return {r: v for r, v in want.items() if v > 0}


def battle(sent: dict, att_buildings: dict, att_hungry: bool,
           home: dict, def_buildings: dict, def_hungry: bool, luck: float,
           att_boost: float = 0.0, def_boost: float = 0.0) -> dict:
    """نتيجة المعركة (luck بين 1-LUCK و 1+LUCK من السيرفر). ما تلمس القاعدة.
    att_boost/def_boost: تعزيزات متجر زينا الشغالة (0.10 = +10%)."""
    attack = attack_power(sent, home, att_buildings, att_hungry) * (1 + att_boost) * luck
    defense = defense_power(home, sent, def_buildings, def_hungry) * (1 + def_boost)
    win = attack > defense
    close = min(attack, defense) / max(attack, defense) if max(attack, defense) > 0 else 1.0
    win_share = C.LOSS_WIN[0] + C.LOSS_WIN[1] * close
    lose_share = C.LOSS_LOSE[0] + C.LOSS_LOSE[1] * close
    att_lost = _lose(sent, win_share if win else lose_share)
    def_lost = _lose(home, lose_share if win else win_share)
    return {"win": win, "attack": round(attack, 1), "defense": round(defense, 1), "close": round(close, 3),
            "att_lost": att_lost, "def_lost": def_lost, "def_share": lose_share if win else win_share,
            "survivors": {k: n - att_lost.get(k, 0) for k, n in sent.items() if n - att_lost.get(k, 0) > 0}}
