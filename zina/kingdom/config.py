"""إعدادات مملكة زينا — كل أرقام اللعبة بمكان واحد (المرحلة 1: القرية والموارد والبناء).

كل مبنى: الحجم بالمربعات، المورد اللي يندفع فيه، ولكل مستوى: التكلفة والوقت (ثواني) وأقل مستوى قلعة،
وعدد المسموح منه حسب مستوى القلعة. السيرفر يقرأ من هنا بس — الواجهة تاخذ نسخة من «catalog».
"""
from __future__ import annotations

# ─────────── عام ───────────
GAME_NAME = "مملكة زينا"
GAME_NAME_EN = "ZEENA KINGDOM"
GRID = 32                          # أرض القرية 32×32 مربع
NAME_MIN, NAME_MAX = 3, 24
RESERVED_NAMES = ("زينا", "زينه", "zeena", "zina", "admin", "ادمن", "مشرف", "الاداره", "اداره", "رسمي",
                  "official", "system", "النظام", "المطور", "support", "الدعم")

# ─────────── الحماية من الضغط ───────────
MAX_BODY = 4096
MAX_BODY_ATTACK = 16384           # طلب الهجوم (ترتيب الإنزال)
API_PER_MIN_IP = 240
API_PER_MIN_USER = 150
API_WRITES_PER_MIN_USER = 60
REQUEST_KEEP_SECONDS = 7 * 86400   # ذاكرة rid (منع تكرار نفس العملية) — أسبوع
EVENTS_SHOWN = 40

# ─────────── الموارد ───────────
RESOURCES = (("gold", "🪙", "ذهب"), ("elixir", "🧪", "إكسير"), ("gems", "💎", "جواهر"))
RESOURCE_KEYS = tuple(k for k, _e, _n in RESOURCES)
STORED = ("gold", "elixir")         # لها مخازن وحد أقصى (الجواهر بدون حد)
START = {"gold": 500, "elixir": 500, "gems": 250}       # تحت سعة القلعة (1000) ← يقدر يجمع من أول دقيقة
CANCEL_REFUND = 0.5                 # إلغاء بناء/تطوير شغال ← يرجع 50% (لين حد المخزن)
COLLECT_MIN = 1                     # أقل كمية تنجمع

# سعة القلعة نفسها من الذهب والإكسير (لكل مستوى قلعة)
CASTLE_STORAGE = (1000, 2500, 10000, 50000, 100000, 300000, 500000, 750000)
CASTLE_MAX = len(CASTLE_STORAGE)

# ─────────── العمّال ───────────
START_HUTS = 2                      # كوخان مجاناً
MAX_HUTS = 5
HUT_GEMS = (500, 1000, 2000)        # الكوخ 3 و4 و5 (بالجواهر، فوري)

# ─────────── التسريع بالجواهر ───────────
# (ثواني متبقية، جواهر) — بين النقاط خط مستقيم، وأقل شي جوهرة وحدة
SPEEDUP_POINTS = ((0, 0), (60, 1), (3600, 20), (86400, 260), (604800, 1000))


def speedup_gems(seconds: float) -> int:
    if seconds <= 0:
        return 0
    pts = SPEEDUP_POINTS
    for (s0, g0), (s1, g1) in zip(pts, pts[1:]):
        if seconds <= s1:
            return max(1, int(-(-(g0 + (g1 - g0) * (seconds - s0) / (s1 - s0)) // 1)))   # تقريب لفوق
    s0, g0 = pts[-2]
    s1, g1 = pts[-1]
    return int(-(-(g1 + (g1 - g0) * (seconds - s1) / (s1 - s0)) // 1))


def _grow(base: int, pct: float, n: int) -> tuple[int, ...]:
    return tuple(int(round(base * (1 + pct) ** i / 10) * 10) for i in range(n))


# ─────────── المباني ───────────
# levels: كل عنصر = مستوى (1، 2، …): cost / time / castle (+ قيم خاصة بالمبنى)
# counts: العدد المسموح لكل مستوى قلعة (1..8)
def _levels(cost, time, castle, **stats) -> tuple[dict, ...]:
    n = len(cost)
    assert len(time) == n and len(castle) == n and all(len(v) == n for v in stats.values())
    return tuple({"cost": cost[i], "time": time[i], "castle": castle[i], **{k: v[i] for k, v in stats.items()}}
                 for i in range(n))


BUILDINGS: dict[str, dict] = {
    "castle": {
        "name": "القلعة الملكية", "emoji": "🏰", "size": 4, "res": "gold", "cat": "other",
        "desc": "قلب المملكة. مستواها يفتح مباني ومستويات جديدة، وتخزّن شوية ذهب وإكسير.",
        "counts": (1,) * 8,
        "levels": _levels(
            cost=(0, 1000, 4000, 20000, 80000, 250000, 600000, 1000000),
            time=(0, 60, 900, 3600, 10800, 28800, 57600, 86400),
            castle=(0, 1, 2, 3, 4, 5, 6, 7),
            hp=_grow(2000, 0.22, 8), storage=CASTLE_STORAGE),
    },
    "builder_hut": {
        "name": "كوخ العامل", "emoji": "🛖", "size": 2, "res": "gems", "cat": "other",
        "desc": "كل كوخ فيه عامل واحد. كل عامل يبني أو يطوّر شي واحد بنفس الوقت.",
        "counts": (MAX_HUTS,) * 8,
        "levels": _levels(cost=(0,), time=(0,), castle=(1,), hp=(320,)),
    },
    "gold_mine": {
        "name": "منجم الذهب", "emoji": "⛏️", "size": 3, "res": "elixir", "cat": "resources",
        "desc": "يطلّع ذهب كل ساعة حتى وأنت طالع. اضغط على الكيس فوقه عشان تجمعه.",
        "produces": "gold",
        "counts": (1, 2, 3, 4, 5, 6, 6, 7),
        "levels": _levels(
            cost=(150, 300, 700, 1400, 3000, 7000, 14000, 28000, 56000, 84000),
            time=(10, 60, 240, 600, 1800, 3600, 7200, 14400, 28800, 43200),
            castle=(1, 1, 2, 2, 3, 3, 4, 4, 5, 6),
            hp=_grow(520, 0.1, 10),
            rate=(200, 400, 600, 800, 1000, 1300, 1600, 1900, 2200, 2500),
            capacity=(1000, 2000, 3000, 5000, 10000, 20000, 30000, 50000, 75000, 100000)),
    },
    "elixir_collector": {
        "name": "بئر الإكسير", "emoji": "🧪", "size": 3, "res": "gold", "cat": "resources",
        "desc": "يسحب إكسير سحري كل ساعة حتى وأنت طالع. اضغط على القطرة فوقه عشان تجمعه.",
        "produces": "elixir",
        "counts": (1, 2, 3, 4, 5, 6, 6, 7),
        "levels": _levels(
            cost=(150, 300, 700, 1400, 3000, 7000, 14000, 28000, 56000, 84000),
            time=(10, 60, 240, 600, 1800, 3600, 7200, 14400, 28800, 43200),
            castle=(1, 1, 2, 2, 3, 3, 4, 4, 5, 6),
            hp=_grow(520, 0.1, 10),
            rate=(200, 400, 600, 800, 1000, 1300, 1600, 1900, 2200, 2500),
            capacity=(1000, 2000, 3000, 5000, 10000, 20000, 30000, 50000, 75000, 100000)),
    },
    "gold_storage": {
        "name": "خزينة الذهب", "emoji": "💰", "size": 3, "res": "elixir", "cat": "resources",
        "desc": "ترفع الحد الأقصى للذهب اللي تقدر تحتفظ فيه.",
        "stores": "gold",
        "counts": (1, 1, 2, 2, 2, 2, 2, 3),
        "levels": _levels(
            cost=(300, 750, 1500, 3000, 6000, 12000, 25000, 50000, 100000),
            time=(10, 300, 900, 1800, 3600, 7200, 14400, 28800, 43200),
            castle=(1, 2, 2, 3, 3, 4, 5, 6, 7),
            hp=_grow(520, 0.14, 9),
            storage=(1500, 3000, 6000, 12000, 25000, 50000, 100000, 250000, 450000)),
    },
    "elixir_storage": {
        "name": "خزان الإكسير", "emoji": "🔮", "size": 3, "res": "gold", "cat": "resources",
        "desc": "يرفع الحد الأقصى للإكسير اللي تقدر تحتفظ فيه.",
        "stores": "elixir",
        "counts": (1, 1, 2, 2, 2, 2, 2, 3),
        "levels": _levels(
            cost=(300, 750, 1500, 3000, 6000, 12000, 25000, 50000, 100000),
            time=(10, 300, 900, 1800, 3600, 7200, 14400, 28800, 43200),
            castle=(1, 2, 2, 3, 3, 4, 5, 6, 7),
            hp=_grow(520, 0.14, 9),
            storage=(1500, 3000, 6000, 12000, 25000, 50000, 100000, 250000, 450000)),
    },
    "barracks": {
        "name": "الثكنة", "emoji": "⚔️", "size": 3, "res": "elixir", "cat": "army",
        "desc": "هنا تتدرب جنودك واحد ورا الثاني. كل مستوى يفتح نوع جندي جديد.",
        "counts": (1,) * 8,
        "levels": _levels(
            cost=(100, 500, 2500, 10000, 30000, 80000, 150000, 300000),
            time=(10, 120, 900, 3600, 10800, 21600, 43200, 86400),
            castle=(1, 2, 3, 4, 5, 6, 7, 8),
            hp=_grow(320, 0.12, 8),
            unlocks=(1, 2, 3, 4, 5, 6, 6, 6)),
    },
    "army_camp": {
        "name": "معسكر الجيش", "emoji": "⛺", "size": 4, "res": "elixir", "cat": "army",
        "desc": "يسكن فيه جيشك الجاهز. مجموع سعة المعسكرات = أكبر جيش تقدر تدربه.",
        "counts": (1, 1, 2, 2, 3, 3, 4, 4),
        "levels": _levels(
            cost=(200, 2000, 10000, 50000, 150000, 400000),
            time=(20, 900, 7200, 21600, 43200, 86400),
            castle=(1, 2, 3, 5, 6, 7),
            hp=_grow(320, 0.1, 6),
            housing=(20, 30, 35, 40, 45, 50)),
    },
    "laboratory": {
        "name": "المختبر", "emoji": "⚗️", "size": 3, "res": "elixir", "cat": "army",
        "desc": "يطوّر جنودك: كل مستوى بحث يزيد قوة الجندي وصحته. مستوى المختبر يحدد لأي مستوى توصل.",
        "counts": (0, 0, 1, 1, 1, 1, 1, 1),
        "levels": _levels(
            cost=(25000, 50000, 90000, 270000, 500000),
            time=(1800, 7200, 21600, 43200, 86400),
            castle=(3, 4, 5, 6, 7),
            hp=_grow(650, 0.1, 5)),
    },
    "cannon": {
        "name": "المدفع", "emoji": "💣", "size": 3, "res": "gold", "cat": "defense",
        "desc": "دفاع أرضي قوي يضرب أقرب مهاجم بقذائف ثقيلة.",
        "counts": (2, 2, 2, 2, 3, 3, 5, 5),
        "levels": _levels(
            cost=(250, 1000, 4000, 16000, 50000, 100000, 200000, 400000),
            time=(10, 900, 2700, 7200, 10800, 21600, 43200, 64800),
            castle=(1, 1, 2, 3, 4, 5, 6, 7),
            hp=(550, 610, 680, 740, 810, 870, 950, 1040),
            dps=(22, 28, 38, 50, 66, 88, 115, 145), range=(9,) * 8, hit=(0.8,) * 8),
    },
    "archer_tower": {
        "name": "برج الرماة", "emoji": "🏹", "size": 3, "res": "gold", "cat": "defense",
        "desc": "رماة فوق البرج يضربون من بعيد — الأرض والجو.",
        "counts": (0, 1, 1, 2, 3, 3, 4, 5),
        "levels": _levels(
            cost=(1000, 2000, 5000, 20000, 70000, 150000, 250000, 500000),
            time=(60, 900, 2700, 7200, 14400, 28800, 43200, 72000),
            castle=(2, 2, 3, 4, 5, 5, 6, 7),
            hp=(490, 550, 600, 650, 700, 750, 820, 900),
            dps=(28, 38, 48, 64, 82, 104, 130, 160), range=(10,) * 8, hit=(0.5,) * 8),
    },
    "wall": {
        "name": "سور", "emoji": "🧱", "size": 1, "res": "gold", "cat": "defense",
        "desc": "يأخّر المهاجمين عن مبانيك. الأسوار المتجاورة تتصل ببعض تلقائياً.",
        "counts": (0, 25, 50, 75, 100, 125, 175, 225),
        "levels": _levels(
            cost=(50, 1000, 5000, 10000, 20000, 40000),
            time=(0,) * 6,
            castle=(2, 2, 3, 4, 5, 6),
            hp=(300, 500, 700, 900, 1400, 2000)),
    },
    "sand_trap": {
        "name": "فخ الرمال", "emoji": "🌀", "size": 1, "res": "gold", "cat": "defense",
        "desc": "فخ مخفي عن المهاجم: أول ما يقرب منه جندي ينفجر رمل سحري ويضرب كل اللي حوله — مرة وحدة بكل هجوم.",
        "counts": (0, 2, 2, 4, 4, 6, 6, 6),
        "levels": _levels(
            cost=(400, 1000, 3000, 8000, 20000),
            time=(0, 600, 1800, 3600, 7200),
            castle=(2, 3, 4, 5, 6),
            hp=(1,) * 5,
            damage=(20, 25, 32, 40, 50), trigger=(1.2,) * 5, splash=(1.6,) * 5),
    },
}

# ─────────── الجيش (المرحلة 2) ───────────
# كل جندي: السكن (كم ياخذ من سعة المعسكر)، وقت التدريب، والسرعة/المدى/الهدف/القدرة (للمحاكاة بالمرحلة 3)،
# ولكل مستوى: تكلفة التدريب (إكسير) والصحة والضرر بالثانية، وتكلفة/وقت بحث المستوى بالمختبر ومستوى المختبر المطلوب.
# الترتيب = ترتيب الفتح بالثكنة (مستوى الثكنة N يفتح أول N جنود — barracks.unlocks).
def _troop_levels(train, hp, dps, research=(), rtime=(), heal=None) -> tuple[dict, ...]:
    n = len(train)
    assert len(hp) == n and len(dps) == n and len(research) == n - 1 and len(rtime) == n - 1
    out = []
    for i in range(n):
        lv = {"train": train[i], "hp": hp[i], "dps": dps[i],
              "research": research[i - 1] if i else 0, "rtime": rtime[i - 1] if i else 0, "lab": i}
        if heal:
            lv["heal"] = heal[i]
        out.append(lv)
    return tuple(out)


TROOPS: dict[str, dict] = {
    "warrior": {
        "hit": 1.0,
        "name": "المحارب", "emoji": "⚔️", "housing": 1, "time": 20, "speed": 1.6, "range": 0.6, "target": "any",
        "desc": "سريع ورخيص ويهجم على أقرب مبنى. أساس أي جيش.",
        "ability": "هجوم مباشر على أقرب هدف",
        "levels": _troop_levels(train=(25, 40, 60, 100, 150), hp=(45, 54, 65, 78, 95), dps=(8, 11, 14, 18, 23),
                                research=(5000, 25000, 75000, 200000), rtime=(3600, 14400, 43200, 86400)),
    },
    "archer": {
        "hit": 1.0,
        "name": "الرامية", "emoji": "🏹", "housing": 1, "time": 25, "speed": 1.8, "range": 3.5, "target": "any",
        "desc": "تضرب من بعيد — تقدر تضرب من ورا الأسوار. صحتها خفيفة.",
        "ability": "ضرب من مسافة (تتجاوز الأسوار بالرمي)",
        "levels": _troop_levels(train=(50, 80, 120, 200, 300), hp=(20, 23, 28, 33, 40), dps=(7, 9, 12, 16, 20),
                                research=(8000, 30000, 90000, 250000), rtime=(5400, 18000, 50400, 100800)),
    },
    "giant": {
        "hit": 2.0,
        "name": "العملاق", "emoji": "🗿", "housing": 5, "time": 90, "speed": 1.2, "range": 1.0, "target": "defense",
        "desc": "صحته عالية ويروح للدفاعات أول — يحمي باقي الجيش.",
        "ability": "يستهدف الدفاعات أول",
        "levels": _troop_levels(train=(250, 750, 1250, 1750, 2250), hp=(300, 360, 430, 520, 670),
                                dps=(11, 14, 19, 24, 31),
                                research=(40000, 100000, 250000, 600000), rtime=(14400, 43200, 86400, 172800)),
    },
    "wizard": {
        "hit": 1.5,
        "name": "الساحر", "emoji": "🔥", "housing": 4, "time": 120, "speed": 1.6, "range": 3.0, "target": "any",
        "splash": 1.6,
        "desc": "كرات نار تضرب منطقة كاملة — قوي ضد المباني المتجمعة وضد الجنود.",
        "ability": "ضرر منطقة (كرة نار)",
        "levels": _troop_levels(train=(1500, 2000, 2500, 3000, 3500), hp=(75, 90, 108, 130, 156),
                                dps=(50, 70, 90, 125, 170),
                                research=(120000, 300000, 600000, 1200000), rtime=(43200, 86400, 172800, 259200)),
    },
    "healer": {
        "hit": 1.0,
        "name": "المعالجة", "emoji": "💚", "housing": 10, "time": 300, "speed": 1.6, "range": 5.0, "target": "troops",
        "splash": 2.0,
        "desc": "ما تهاجم — تعالج جنودك اللي حولها. تبقى ورا الجيش.",
        "ability": "علاج منطقة للجنود (ما تضرب)",
        "levels": _troop_levels(train=(5000, 6000, 8000, 10000, 14000), hp=(500, 600, 700, 800, 950),
                                dps=(0, 0, 0, 0, 0), heal=(35, 42, 55, 71, 90),
                                research=(300000, 600000, 1000000, 1500000), rtime=(86400, 172800, 259200, 345600)),
    },
    "knight": {
        "hit": 1.2,
        "name": "الفارس", "emoji": "🛡️", "housing": 6, "time": 180, "speed": 1.8, "range": 0.8, "target": "any",
        "armor": 0.2,
        "desc": "درع ثقيل وضربة قوية — ياخذ ضرر أقل من الدفاعات.",
        "ability": "درع: ضرر الدفاعات عليه أقل 20%",
        "levels": _troop_levels(train=(3000, 3500, 4000, 4500, 5000), hp=(650, 780, 940, 1120, 1350),
                                dps=(60, 72, 86, 103, 124),
                                research=(200000, 450000, 800000, 1400000), rtime=(64800, 129600, 216000, 302400)),
    },
}
TROOP_ORDER = tuple(TROOPS)
MAX_QUEUE_ITEMS = 12               # عناصر مختلفة بطابور التدريب
MAX_TRAIN_PER_REQUEST = 50
PRESETS = 3                        # تشكيلات جيش محفوظة


# ─────────── الهجوم والدفاع (المرحلة 3) ───────────
DEFENSES = ("cannon", "archer_tower")
TRAPS = ("sand_trap",)
BATTLE_SECONDS = 180               # مدة المعركة
BATTLE_TICK = 0.1                  # خطوة المحاكاة (ثانية)
DEPLOY_GAP = 0.2                   # بين نزول كل جندي والثاني (بالترتيب اللي حطه اللاعب)
DEPLOY_MARGIN = 1                  # ممنوع إنزال الجنود لاصق بالمباني (مربع حول كل مبنى)
MAX_DEPLOYS = 300
SCOUT_TTL = 180                    # الخصم محجوز لك 3 دقايق بعد البحث
SCOUT_COST = (50, 100, 200, 350, 500, 750, 1000, 1500)      # ذهب لكل بحث (حسب قلعتك)
LOOT_PCT = 0.2                     # من مخازن الخصم
LOOT_CAP = (2000, 5000, 15000, 40000, 80000, 150000, 250000, 400000)   # أقصى غنيمة من المخازن لكل مورد (حسب قلعة الخصم)
COLLECTOR_LOOT_PCT = 0.5           # من اللي جمّعته المناجم/الآبار وما انجمع
NEW_PLAYER_SHIELD = 72 * 3600      # حماية اللاعب الجديد — تنتهي لو هاجم (بعد ما نوضح له)
DEFENSE_SHIELDS = ((0.8, 16 * 3600), (0.4, 12 * 3600))   # بعد ما ينهجم عليك: ٤٠٪ ← ١٢ ساعة، ٨٠٪ ← ١٦ ساعة
TROPHY_WIN_BASE, TROPHY_PER_STAR, TROPHY_LOSS = 10, 5, 8
REPLAYS_KEPT = 30                  # آخر 30 معركة لكل مملكة (إعادة)
# قرى مهجورة (لما ما فيه خصم لاعب مناسب): الغنيمة من اللعبة نفسها — ما تنقص من أحد، وبدون كؤوس
PVE_LOOT = (700, 1500, 3000, 6000, 12000, 22000, 35000, 50000)


def troop_level(kind: str, level: int) -> dict | None:
    levels = TROOPS[kind]["levels"]
    return levels[level - 1] if 1 <= level <= len(levels) else None


def troop_unlock_barracks(kind: str) -> int:
    """أقل مستوى ثكنة يفتح الجندي."""
    index = TROOP_ORDER.index(kind) + 1
    for i, lv in enumerate(BUILDINGS["barracks"]["levels"]):
        if lv["unlocks"] >= index:
            return i + 1
    return len(BUILDINGS["barracks"]["levels"]) + 1


CATEGORIES = (("resources", "الموارد"), ("army", "الجيش"), ("defense", "الدفاع"), ("other", "أخرى"))

# ─────────── العوائق (نخيل/صخور/شجيرات) — تنشال بعامل وتعطي جواهر ثابتة (مو حظ) ───────────
OBSTACLES: dict[str, dict] = {
    "palms": {"name": "نخيل", "emoji": "🌴", "size": 2, "res": "elixir", "cost": 100, "time": 10, "gems": 4},
    "rock": {"name": "صخرة", "emoji": "🪨", "size": 2, "res": "gold", "cost": 150, "time": 15, "gems": 5},
    "bush": {"name": "شجيرة", "emoji": "🌺", "size": 1, "res": "elixir", "cost": 50, "time": 5, "gems": 2},
}
START_OBSTACLES = (("palms", 6), ("rock", 4), ("bush", 6))
OBSTACLE_CLEAR_RADIUS = 7          # ما فيه عوائق قريب من القلعة بالبداية

# القرية الأولى: (النوع، x، y) — القلعة بالنص
START_LAYOUT = (
    ("castle", 14, 14),
    ("builder_hut", 12, 19),           # (مو ورا القلعة — تنشاف)
    ("builder_hut", 19, 11),
    ("gold_mine", 10, 15),
    ("elixir_collector", 19, 15),
)

# المباني اللي تطلع موارد / تخزنها
PRODUCERS = {k: b["produces"] for k, b in BUILDINGS.items() if "produces" in b}
STORAGES = {k: b["stores"] for k, b in BUILDINGS.items() if "stores" in b}


def level_info(kind: str, level: int) -> dict | None:
    levels = BUILDINGS[kind]["levels"]
    return levels[level - 1] if 1 <= level <= len(levels) else None


def max_count(kind: str, castle: int) -> int:
    counts = BUILDINGS[kind]["counts"]
    return counts[max(0, min(castle, len(counts)) - 1)]


def unlock_castle(kind: str) -> int:
    """أقل مستوى قلعة يفتح المبنى."""
    for i, n in enumerate(BUILDINGS[kind]["counts"]):
        if n > 0:
            return i + 1
    return CASTLE_MAX + 1


def size_of(kind: str) -> int:
    return (BUILDINGS.get(kind) or OBSTACLES[kind])["size"]


def check_catalog() -> list[str]:
    """أخطاء منطقية بالأرقام (الاختبارات تتأكد إنها فاضية)."""
    problems = []
    for kind, b in BUILDINGS.items():
        levels = b["levels"]
        if len(b["counts"]) != CASTLE_MAX:
            problems.append(f"{kind}: counts")
        for prev, cur in zip(levels, levels[1:]):
            if cur["cost"] < prev["cost"] or cur["time"] < prev["time"] or cur["castle"] < prev["castle"]:
                problems.append(f"{kind}: not rising")
            for key in ("rate", "capacity", "storage", "hp"):
                if key in cur and cur[key] < prev[key]:
                    problems.append(f"{kind}: {key} not rising")
        if any(lv["castle"] > CASTLE_MAX for lv in levels):
            problems.append(f"{kind}: castle gate")
        if b["res"] not in RESOURCE_KEYS:
            problems.append(f"{kind}: res")
    lab_max = len(BUILDINGS["laboratory"]["levels"])
    camp_min = BUILDINGS["army_camp"]["levels"][0]["housing"]
    for kind, t in TROOPS.items():
        levels = t["levels"]
        for prev, cur in zip(levels, levels[1:]):
            for key in ("train", "hp", "dps", "research", "rtime"):
                if cur[key] < prev[key]:
                    problems.append(f"{kind}: {key} not rising")
        if levels[-1]["lab"] > lab_max:
            problems.append(f"{kind}: lab gate")
        if t["housing"] > camp_min:
            problems.append(f"{kind}: housing > first camp")
        if troop_unlock_barracks(kind) > len(BUILDINGS["barracks"]["levels"]):
            problems.append(f"{kind}: never unlocked")
    for kind in DEFENSES:
        if any(not lv.get("dps") or not lv.get("range") or not lv.get("hit") for lv in BUILDINGS[kind]["levels"]):
            problems.append(f"{kind}: defense stats")
    for kind, t in TROOPS.items():
        if not t.get("hit"):
            problems.append(f"{kind}: hit")
    if len(SCOUT_COST) != CASTLE_MAX or len(LOOT_CAP) != CASTLE_MAX or len(PVE_LOOT) != CASTLE_MAX:
        problems.append("battle tables")
    if len(TROOPS) != max(lv["unlocks"] for lv in BUILDINGS["barracks"]["levels"]):
        problems.append("barracks unlocks != troops")
    return problems
