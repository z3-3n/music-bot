"""الردود العامة الثابتة لبوت زينا (بدون ذكاء اصطناعي).

زينا يرد بها لما تكون **بداية** الرسالة وحدة من العبارات (سلام، صباح الخير ...).
السوالف والدردشة الجانبية صارت للشخصية «نايا» (زينا الاجتماعية)، وزينا يبقى للأوامر والألعاب.

- الردود اللي يضيفها صاحب القروب بنفسه لها الأولوية (تنفحص قبل هذي).
- كل عضو ياخذ نفس الرد مرة وحدة كل دقيقة كحد أقصى (عشان ما يصير إزعاج).
"""
from __future__ import annotations

import random
import re
import time
import unicodedata

# (العبارات اللي تبدأ فيها الرسالة, الردود — يختار واحد عشوائي)
FIXED_REPLIES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("السلام عليكم ورحمة الله", "السلام عليكم", "سلام عليكم", "السلام", "سلام", "سلامو عليكم", "السلامو عليكم",
      "سلامن عليكم"),
     ("وعليكم السلام ورحمة الله وبركاته 🌸", "وعليكم السلام، يا هلا ومرحبا 🤍")),
    (("صباح الخير", "صباحو", "صباح الورد", "صباح النور", "صباح", "صباحكم", "صباحك", "صبحكم", "صبحكم الله",
      "صباحيات", "صبحتو", "صبحتوا", "صباح الفل"),
     ("صباح النور والسرور ☀️", "صباح الورد والياسمين 🌼")),
    (("مساء الخير", "مساءو", "مساء الورد", "مساء النور", "مساء", "مسا", "مسا الخير", "مساكم", "مساك", "مساكم الله",
      "مسيتو", "مسيتوا", "مسيتم", "مسيت", "مساءكم", "مسائكم", "مساء الفل", "مسائيات"),
     ("مساء النور 🌙", "مساء الورد والفل 🌸")),
    (("هلا والله", "هلا", "مرحبا", "مرحبتين", "اهلين", "اهلا", "هاي"),
     ("هلا والله 🌸", "يا هلا ومسهلا 🤍")),
    (("كيف حالكم", "كيفكم", "كيف الحال", "شلونكم"),
     ("بخير الحمد لله، وانتم كيفكم؟ 🌸",)),
    (("تصبحون على خير", "تصبحو على خير", "تصبح على خير", "تصبحين على خير"),
     ("وانتم من أهل الخير 🌙", "تلاقون الخير 🌙")),
    (("شكرا", "مشكور", "مشكوره", "يعطيك العافيه", "يعطيكم العافيه", "تسلم", "تسلمي"),
     ("العفو 🌸", "الله يعافيك 🤍")),
    (("جمعه مباركه", "جمعه طيبه"),
     ("علينا وعليكم 🤍",)),
    (("رمضان كريم", "رمضان مبارك"),
     ("الله أكرم 🌙",)),
    (("عيدكم مبارك", "عيد مبارك", "كل عام وانتم بخير"),
     ("وانتم بخير، ينعاد عليكم بالخير 🎉",)),
    (("الحمد لله على السلامه", "الحمدلله على السلامه", "حمدلله على السلامه"),
     ("الله يسلمك 🤍",)),
    (("مع السلامه", "في امان الله", "باي"),
     ("في حفظ الله 👋",)),
    (("اللهم صل على محمد", "صلوا على النبي", "صلو على النبي"),
     ("اللهم صل وسلم على نبينا محمد ﷺ",)),
)

# لما أحد ينادي زينا باسمها بس
NAME_ONLY_REPLY = "لبيه؟ 🌸 اكتب «الاوامر» وتشوف كل اللي أقدر أسويه."

COOLDOWN_SECONDS = 60.0
_LAST_SENT: dict[tuple[int, int, int], float] = {}
_ZEENA_PREFIX = re.compile(r"^(?:يا\s*)?(?:زينا|zeena)(?=$|[\s,:،؛.!؟])[\s,:،؛.!؟]*", re.IGNORECASE)
_LETTER = re.compile(r"\w")
# الحروف المزخرفة/الفارسية ← العربي العادي (زخرفة الأسماء والرسائل)
_LETTERS = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ٲ": "ا", "ٳ": "ا", "ى": "ي", "ی": "ي", "ې": "ي", "ئ": "ي", "ة": "ه",
    "ۃ": "ه", "ھ": "ه", "ہ": "ه", "ە": "ه", "گ": "ك", "ک": "ك", "ڪ": "ك", "ۈ": "و", "ۇ": "و", "ۆ": "و", "ۉ": "و",
    "ۋ": "و", "ؤ": "و", "ڵ": "ل", "ڷ": "ل", "ڛ": "س", "ڜ": "ش", "ڕ": "ر", "ڒ": "ز", "ڨ": "ق", "ڤ": "ف",
    "\u200c": None, "\u200d": None, "\u200f": None, "\u200e": None,
})


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", (text or "").casefold())
    text = "".join(c for c in text if c != "ـ" and not unicodedata.category(c).startswith("M"))
    text = text.translate(_LETTERS)                    # «السَلٱمٌ عـَلـْيگمّ ۈرحـْمّـٌة» = «السلام عليكم ورحمه»
    text = re.sub(r"(.)\1{2,}", r"\1", text)          # «سلااام» = «سلام»
    return " ".join(text.split())


_TABLE = sorted(
    ((normalize(trigger), index) for index, (triggers, _) in enumerate(FIXED_REPLIES) for trigger in triggers),
    key=lambda item: len(item[0]),
    reverse=True,
)


def _starts_with(text: str, trigger: str) -> bool:
    if not text.startswith(trigger):
        return False
    rest = text[len(trigger):]
    return not rest or not _LETTER.match(rest[0])


def match_index(text: str, *, allow_name_prefix: bool = True) -> int | None:
    """رقم مجموعة الرد إذا الرسالة تبدأ بعبارة من القائمة (أو بعد «زينا»)."""
    value = normalize(text)
    if not value or value.startswith((".", "/", "!")):
        return None
    candidates = [value]
    if allow_name_prefix:
        stripped = _ZEENA_PREFIX.sub("", value, count=1)
        if stripped != value and stripped:
            candidates.append(stripped)
    for candidate in candidates:
        for trigger, index in _TABLE:
            if _starts_with(candidate, trigger):
                return index
    return None


def is_name_only(text: str) -> bool:
    value = normalize(text)
    return bool(value) and _ZEENA_PREFIX.sub("", value, count=1) == "" and _ZEENA_PREFIX.match(value) is not None


def pick_reply(chat_id: int, user_id: int, text: str, *, now: float | None = None) -> str | None:
    """الرد الثابت المناسب، أو None (ما فيه رد أو نفس العضو أخذه قبل أقل من دقيقة)."""
    index = match_index(text)
    if index is None:
        if not is_name_only(text):
            return None
        index = -1
    now = time.monotonic() if now is None else now
    key = (chat_id, user_id, index)
    if now - _LAST_SENT.get(key, float("-inf")) < COOLDOWN_SECONDS:
        return None
    _LAST_SENT[key] = now
    if len(_LAST_SENT) > 5000:
        for old_key, sent_at in list(_LAST_SENT.items()):
            if now - sent_at >= COOLDOWN_SECONDS:
                _LAST_SENT.pop(old_key, None)
    if index == -1:
        return NAME_ONLY_REPLY
    return random.choice(FIXED_REPLIES[index][1])
