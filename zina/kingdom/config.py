"""كل أرقام ZEENA KINGDOM بمكان واحد (التوازن يتعدل من هنا بس)."""
from __future__ import annotations

# ─────────── العالم ───────────
WORLD_ID = 1                       # العالم الأساسي (الجداول جاهزة لعوالم إضافية)
WORLD_NAME = "العالم الأول"
WORLD_W = WORLD_H = 96             # 9216 مربع ← تكفي ~250 مملكة
EDGE_MARGIN = 3                    # ما فيه ممالك على طرف الخريطة
MIN_SPACING = 6                    # أقل مسافة بين عاصمتين (مربعات) ← مساحة توسع لكل مملكة
TERRITORY_RADIUS = 1               # أرض المملكة حول العاصمة (3×3)…
TERRITORY_GROWTH = ((5, 2),)       # …وتصير 5×5 من القلعة 5 (حد 2: المسافة بين العواصم 6 ← الأراضي ما تتداخل أبداً)
NEUTRAL_RADIUS = 7                 # «أرض الحياد» بوسط العالم: ما ينبنى فيها ولا تنهاجم

# ─────────── المبتدئ ───────────
PROTECTION_HOURS = 72              # حماية المملكة الجديدة من الهجوم

# ─────────── الأسماء ───────────
NAME_MIN, NAME_MAX = 3, 18
RESERVED_NAMES = ("زينا", "زينه", "zeena", "zina", "admin", "ادمن", "مشرف", "الاداره", "اداره", "رسمي",
                  "official", "system", "النظام", "المطور", "support", "الدعم")

# ─────────── الفصائل (الفرق) ───────────
FACTIONS = {
    "falcon": {"name": "الصقور", "emblem": "🦅", "color": "#d94841", "motto": "السرعة والمباغتة"},
    "wolf": {"name": "الذئاب", "emblem": "🐺", "color": "#5b7db8", "motto": "القطيع قوة"},
    "lion": {"name": "الأسود", "emblem": "🦁", "color": "#e0a526", "motto": "الهيبة والصمود"},
    "dragon": {"name": "التنانين", "emblem": "🐉", "color": "#3fa66b", "motto": "الحكمة والنار"},
}

# الشعارات والألوان: الاختيار من القائمة بس (السيرفر يتأكد)
EMBLEMS = ("🦅", "🐺", "🦁", "🐉", "🦄", "🐻", "🦂", "🐍", "🌙", "⭐", "🔥", "🌊", "👑", "🏹", "🐎", "🦉",
           "🌳", "💎", "🐘", "🦈")
COLORS = ("#d94841", "#e8743b", "#e0a526", "#b5b82e", "#3fa66b", "#2a9d8f", "#3a8fd9", "#5b6ee1",
          "#8957e5", "#c04fb0", "#8d6e63", "#5f6b73")

# ─────────── الموارد ───────────
RESOURCES = (
    ("gold", "🪙", "الذهب"),
    ("wood", "🪵", "الخشب"),
    ("stone", "🪨", "الحجر"),
    ("food", "🌾", "الغذاء"),
    ("iron", "⛓️", "الحديد"),
    ("gems", "💎", "الأحجار النادرة"),
)
RESOURCE_KEYS = tuple(key for key, _e, _n in RESOURCES)
START_RESOURCES = {"gold": 500, "wood": 400, "stone": 300, "food": 600, "iron": 100, "gems": 5}

# ─────────── المباني ───────────
BUILDINGS = (
    ("castle", "🏰", "القلعة الرئيسية", "مركز المملكة ومستوى تقدمها"),
    ("house", "🏠", "المنازل", "تزيد عدد السكان"),
    ("farm", "🌾", "المزارع", "تنتج الغذاء"),
    ("sawmill", "🪵", "مناشر الخشب", "تنتج الخشب"),
    ("mine", "⛏️", "المناجم", "تنتج الحجر والحديد"),
    ("treasury", "🏦", "الخزينة", "تدير الذهب وتكبّر المخزن"),
    ("market", "🏛️", "السوق", "التجارة وتبادل الموارد"),
    ("barracks", "⚔️", "ثكنات التدريب", "تدريب الجيش"),
    ("defense", "🛡️", "مركز الدفاع", "يقوّي دفاعات المملكة"),
    ("academy", "🔬", "مركز الأبحاث", "يفتح الترقيات والتقنيات"),
    ("workshop", "🏗️", "ورش الصناعة", "تصنع معدات الجيش"),
)
BUILDING_KEYS = tuple(key for key, *_rest in BUILDINGS)
START_BUILDINGS = {"castle": 1, "house": 1, "farm": 1, "sawmill": 1}

# ─────────── المرحلة 2: قواعد المباني (التطوير والإنتاج) ───────────
MAX_LEVEL = 20
COST_GROWTH = 1.6                  # تكلفة المستوى L = الأساس × 1.6^(L-1)
TIME_GROWTH = 1.5                  # وقت المستوى L = الأساس × 1.5^(L-1)…
MAX_BUILD_SECONDS = 3 * 86400      # …بحد أقصى 3 أيام للتطوير الواحد
OUTPUT_GROWTH = 1.2                # إنتاج المستوى L = الأساس × L × 1.2^(L-1) بالساعة
QUEUE_SLOTS = 1                    # تطوير واحد بنفس الوقت…
QUEUE_SLOTS_CASTLE = (10, 2)       # …واثنين من القلعة مستوى 10
STORAGE_BASE = 2500                # المخزن لكل مورد (بدون خزينة)…
STORAGE_GROWTH = 1.55              # …× 1.55^مستوى الخزينة
POP_PER_HOUSE = 50                 # السكان = 50 × L × 1.2^(L-1) لكل مستوى منازل
TAX_PER_PERSON = 0.4               # كل ساكن يدفع 0.4 ذهب بالساعة (ضرايب)

# cost: تكلفة المستوى 1 (الأساس) • time: ثواني المستوى 1 • castle: أقل مستوى قلعة لبنائه
# output: إنتاج الأساس بالساعة • effect: أثر بالمراحل الجاية (رقم لكل مستوى، يتطبق مع نظامه)
# قاعدة: كل مورد بالتكاليف لازم ينتجه مبنى من البداية (القلعة تنتج حجر شوي) ← ما فيه طريق مسدود أبداً؛ الجواهر مو بالتكاليف
BUILDING_RULES = {
    "castle": {"cost": {"gold": 200, "wood": 220, "stone": 120, "iron": 30}, "time": 90, "castle": 0,
               "output": {"gold": 20, "stone": 10}, "role": "يحدد أعلى مستوى لباقي المباني، ويفتح مباني جديدة"},
    "house": {"cost": {"gold": 60, "wood": 120, "stone": 60}, "time": 30, "castle": 0,
              "role": "تزيد السكان، وكل ساكن يدفع ضريبة ذهب"},
    "farm": {"cost": {"gold": 50, "wood": 100, "stone": 40}, "time": 30, "castle": 0, "output": {"food": 120},
             "role": "تنتج الغذاء"},
    "sawmill": {"cost": {"gold": 50, "wood": 60, "stone": 80}, "time": 30, "castle": 0, "output": {"wood": 100},
                "role": "تنتج الخشب"},
    "mine": {"cost": {"gold": 80, "wood": 140, "stone": 60}, "time": 40, "castle": 0,
             "output": {"stone": 60, "iron": 25}, "role": "تنتج الحجر والحديد"},
    "treasury": {"cost": {"gold": 120, "wood": 160, "stone": 160}, "time": 45, "castle": 0, "output": {"gold": 40},
                 "role": "تكبّر المخزن وتنتج ذهب"},
    "market": {"cost": {"gold": 150, "wood": 200, "stone": 150}, "time": 60, "castle": 2,
               "role": "التجارة وتبادل الموارد", "effect": ("trade", "عروض تجارة", 1), "later": "التجارة"},
    "barracks": {"cost": {"gold": 120, "wood": 220, "stone": 160, "iron": 40}, "time": 60, "castle": 2,
                 "role": "تدريب الجيش (كل مستوى أسرع 5% ودفعة أكبر)", "effect": ("train", "سرعة التدريب %", 5),
                 "later": "الجيش", "active": True},
    "defense": {"cost": {"gold": 160, "wood": 180, "stone": 260, "iron": 60}, "time": 75, "castle": 3,
                "role": "يقوّي دفاعات المملكة", "effect": ("defense", "دفاع %", 5), "later": "المعارك", "active": True},
    "academy": {"cost": {"gold": 200, "wood": 240, "stone": 200, "iron": 40}, "time": 90, "castle": 4,
                "role": "يفتح الترقيات والتقنيات", "effect": ("research", "أبحاث متاحة", 1), "later": "الأبحاث"},
    "workshop": {"cost": {"gold": 180, "wood": 260, "stone": 200, "iron": 80}, "time": 90, "castle": 5,
                 "role": "تصنع معدات الجيش (هجوم الجيش أقوى)", "effect": ("gear", "قوة المعدات %", 3), "later": "الجيش",
                 "active": True},
}

# ─────────── الوحدات (التكلفة والتدريب والمعارك بالمرحلة 3) ───────────
# power = وزن الوحدة بالقوة العامة المعروضة للناس (بدون كشف تفاصيل الجيش)
UNITS = (
    ("infantry", "🗡️", "المشاة", 1.0),
    ("guard", "🛡️", "حراس المملكة", 1.5),
    ("cavalry", "🐎", "الفرسان", 3.0),
    ("scout", "🦅", "الاستطلاع", 0.5),
    ("siege", "🪵", "الحصار", 4.0),
    ("defender", "🏯", "المدافعين", 2.0),
)
UNIT_KEYS = tuple(key for key, *_rest in UNITS)
UNIT_POWER = {key: power for key, _e, _n, power in UNITS}
START_UNITS = {"infantry": 20, "guard": 10}
BUILDING_POWER = 10                # كل مستوى مبنى = 10 قوة

# ─────────── المرحلة 2.2: استهلاك الغذاء وإلغاء التطوير ───────────
# الجيش والسكان ياكلون كل ساعة من الغذاء. الغذاء خلص (والأكل أكثر من الإنتاج) ← «جوع»: ضرايب السكان تنزل للنص لين
# يرجع فيه غذاء. ما فيه شي ينهدم ولا جنود يموتون (المملكة ما تنمحي أبداً)، والغذاء ما ينزل تحت الصفر.
UNIT_FOOD = {"infantry": 1.0, "guard": 1.0, "cavalry": 2.0, "scout": 0.5, "siege": 3.0, "defender": 1.5}
FOOD_PER_PERSON = 0.2              # كل ساكن ياكل 0.2 غذاء بالساعة
STARVE_TAX = 0.5                   # وقت الجوع: الضرايب × 0.5
CANCEL_REFUND = 0.5                # إلغاء تطوير شغال ← يرجع 50% من اللي انصرف عليه (لو فوق المخزن ما يضيع)

# ─────────── المرحلة 3: الجيش والمعارك ───────────
# cost: تكلفة الجندي الواحد • time: ثواني الجندي الواحد (قبل سرعة الثكنات) • barracks: أقل مستوى ثكنات
# atk/def: الهجوم والدفاع • carry: كم يشيل من الغنايم • strong: يتفوّق على مين (+ADVANTAGE حسب نسبتهم بجيش الخصم)
# attack=False: للدفاع بس (ما يطلع بهجوم)
UNIT_RULES = {
    "infantry": {"cost": {"gold": 30, "food": 20, "iron": 5}, "time": 20, "barracks": 1, "atk": 10, "def": 8,
                 "carry": 20, "strong": "cavalry", "attack": True},
    "guard": {"cost": {"gold": 40, "wood": 10, "iron": 15}, "time": 30, "barracks": 1, "atk": 6, "def": 14,
              "carry": 10, "strong": "infantry", "attack": True},
    "scout": {"cost": {"gold": 25, "food": 10}, "time": 15, "barracks": 2, "atk": 3, "def": 2,
              "carry": 5, "strong": None, "attack": True},
    "defender": {"cost": {"gold": 60, "stone": 40, "iron": 20}, "time": 45, "barracks": 2, "atk": 4, "def": 20,
                 "carry": 0, "strong": "cavalry", "attack": False},
    "cavalry": {"cost": {"gold": 80, "food": 40, "iron": 25}, "time": 60, "barracks": 3, "atk": 22, "def": 10,
                "carry": 40, "strong": "siege", "attack": True},
    "siege": {"cost": {"gold": 120, "wood": 120, "iron": 40}, "time": 120, "barracks": 5, "atk": 30, "def": 3,
              "carry": 15, "strong": "defender", "attack": True},
}
TRAIN_BATCH_BASE = 10              # أكبر دفعة تدريب = 10 + 10 × مستوى الثكنات
TRAIN_BATCH_PER_LEVEL = 10
TRAIN_QUEUE = 3                    # دفعات تدريب بالطابور (ورا بعض)
TRAIN_SPEED_CAP = 0.75             # سرعة الثكنات (5% لكل مستوى) بحد أقصى 75%
ADVANTAGE = 0.5                    # التفوّق: +50% × نسبة الوحدة اللي يتفوّق عليها بجيش الخصم
CASTLE_WALL = 40                   # دفاع ثابت من القلعة لكل مستوى (المملكة بدون جيش مو صفر)
HUNGRY_POWER = 0.75                # الجيش الجوعان يقاتل بـ75% من قوته
LUCK = 0.10                        # حظ المعركة ±10% (من السيرفر)
SIEGE_BREAK = 0.5                  # الحصار يكسر لين 50% من مكافأة مركز الدفاع (حسب نسبته بالهجوم)
LOSS_WIN = (0.05, 0.10)            # خسارة الفايز = 5% + 10% × تقارب القوتين  (5–15%)
LOSS_LOSE = (0.20, 0.15)           # خسارة الخسران = 20% + 15% × تقارب القوتين (20–35%)
LOOT_SHARE = 0.20                  # النهب ≤ 20% من الموارد غير المحمية
PROTECTED_SHARE = 0.30             # 30% من المخزن محمي ما ينهب (الخزينة تكبّر المخزن ← تحمي أكثر)
MIN_TARGET_POWER = 0.40            # ما تهاجم مملكة قوتها أقل من 40% من قوتك
ATTACKS_PER_TARGET = 3             # حد 3 هجمات على نفس المملكة كل 24 ساعة
SHIELD_HOURS = 1                   # درع ساعة وحدة بعد خسارة كبيرة (قصير: الخسارة ما توقف المعارك طويل)
SHIELD_LOSS = 0.25                 # «خسارة كبيرة» = راح 25% أو أكثر من جيش المدافع
# ─── توقيت المعارك (مختلف تماماً عن حماية المبتدئ 72 ساعة) ───
# المعركة نفسها لحظية (ثواني). بعد كل هجوم تنتظر مملكتك ATTACK_COOLDOWN قبل ما تطلق هجوم جديد —
# هذا للهجوم بس: دفاعك شغال دايم (حتى وأنت بالانتظار)، والفوز ما يعطي أي حماية.
ATTACK_COOLDOWN = 30 * 60          # 30 دقيقة بين هجماتك
# الغنايم تقل لو المملكة انتهبت كثير بآخر 24 ساعة (من أي أحد): كل نهب سابق ينقص 25% من النسبة، وأقل شي ربعها
LOOT_FATIGUE = 0.25
LOOT_MIN_FACTOR = 0.25
REPORTS_KEEP = 30                  # آخر 30 تقرير معركة بالواجهة

# ─────────── الحدود ───────────
API_PER_MIN_USER = 120
API_WRITES_PER_MIN_USER = 30
API_PER_MIN_IP = 240
MAX_BODY = 4096
REQUEST_KEEP_SECONDS = 2 * 24 * 3600   # سجل منع التكرار (rid) يبقى يومين

# أقسام لها شرح أول دخول
SECTIONS = ("kingdom", "map", "army", "shop")

# ─────────── المرحلة 3.4: متجر زينا (بموارد المملكة بس — ما له علاقة ببنك زينا ولا النقاط) ───────────
# كل غرض له أثر حقيقي بالسيرفر. cost: سعر القلعة 1، ويزيد 25% لكل مستوى قلعة (scale=True) عشان يبقى له قيمة للكبار.
# per_day: كم مرة تشتريه خلال 24 ساعة (نافذة متحركة) • cooldown: لازم يمر هالوقت بين شرائين
# boost: (الخانة، النسبة، الثواني) — خانة وحدة للهجوم ووحدة للدفاع؛ ما تشتري لخانة فيها تعزيز شغال
# group: weapons / protect / speed / crates
SHOP_SCALE = 0.25
SHOP_SPEEDUP = 15 * 60               # التسريع ينقّص 15 دقيقة
PEACE_HOURS = 3                      # راية السلام: 3 ساعات ما أحد يهاجمك (تنشال لو هاجمت — مثل الدرع)
SHOP = {
    "blades": {"emoji": "🗡️", "name": "سيوف مصقولة", "group": "weapons", "desc": "هجوم جيشك +10% لمدة 8 ساعات",
               "cost": {"gold": 300, "iron": 80}, "scale": True, "per_day": 2, "boost": ("attack", 0.10, 8 * 3600),
               "barracks": 1},
    "banner": {"emoji": "🚩", "name": "راية الحرب", "group": "weapons", "desc": "هجوم جيشك +20% لمدة ساعتين",
               "cost": {"gold": 600, "iron": 150}, "scale": True, "per_day": 2, "boost": ("attack", 0.20, 2 * 3600),
               "barracks": 1},
    "shields": {"emoji": "🛡️", "name": "دروع حديد", "group": "weapons", "desc": "دفاع مملكتك +15% لمدة 8 ساعات",
                "cost": {"gold": 300, "iron": 100, "stone": 100}, "scale": True, "per_day": 2,
                "boost": ("defense", 0.15, 8 * 3600)},
    "peace": {"emoji": "🏳️", "name": "راية السلام", "group": "protect",
              "desc": f"ما أحد يقدر يهاجمك {PEACE_HOURS} ساعات (تنشال لو هاجمت) — مرة كل 24 ساعة",
              "cost": {"gold": 800}, "scale": True, "per_day": 1, "cooldown": 24 * 3600},
    "builders": {"emoji": "👷", "name": "عمّال إضافيين", "group": "speed", "desc": "ينقّص 15 دقيقة من أقرب تطوير شغال",
                 "cost": {"gold": 150}, "scale": True, "per_day": 6},
    "drill": {"emoji": "📯", "name": "مدرّب حربي", "group": "speed", "desc": "ينقّص 15 دقيقة من دفعة التدريب الحالية",
              "cost": {"gold": 150}, "scale": True, "per_day": 6},
    "mercs": {"emoji": "⚔️", "name": "مرتزقة", "group": "speed", "desc": "20 مشاة ينضمون لجيشك فوراً",
              "cost": {"gold": 500, "food": 300}, "scale": True, "per_day": 2, "units": {"infantry": 20}, "barracks": 1},
    "wood": {"emoji": "🪵", "name": "صندوق خشب", "group": "crates", "desc": "500 خشب مقابل ذهب",
             "cost": {"gold": 250}, "per_day": 5, "give": {"wood": 500}},
    "stone": {"emoji": "🪨", "name": "صندوق حجر", "group": "crates", "desc": "500 حجر مقابل ذهب",
              "cost": {"gold": 250}, "per_day": 5, "give": {"stone": 500}},
    "food": {"emoji": "🌾", "name": "صندوق غذاء", "group": "crates", "desc": "600 غذاء مقابل ذهب",
             "cost": {"gold": 200}, "per_day": 5, "give": {"food": 600}},
    "iron": {"emoji": "⛓️", "name": "صندوق حديد", "group": "crates", "desc": "200 حديد مقابل ذهب",
             "cost": {"gold": 300}, "per_day": 5, "give": {"iron": 200}},
}
SHOP_GROUPS = (("weapons", "⚔️ أسلحة ومعدات"), ("protect", "🏳️ حماية"), ("speed", "⏩ تسريع وجنود"),
               ("crates", "📦 صناديق موارد"))
