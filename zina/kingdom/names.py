"""أسماء الممالك: تنظيف + «مفتاح» مطبّع يمنع التكرار المربك.

مثال: «مملكة النور» و«مملكه  النُّور» و«مملكة النووور» كلها نفس المفتاح ← الثانية ما تنقبل.
"""
from __future__ import annotations

import re
import unicodedata

from zina.kingdom import config as C

_TASHKEEL = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")   # التشكيل + التطويل
_ALLOWED = re.compile(r"[\u0621-\u063a\u0641-\u064a0-9A-Za-z _\-]+")
_FOLD = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي", "ی": "ي", "ک": "ك",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4", "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    "0": "o", "1": "l", "3": "e", "5": "s", "_": "", "-": "", " ": "",
})


class NameError_(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def clean(name: str) -> str:
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = _TASHKEEL.sub("", text)
    text = text.replace("ی", "ي").replace("ک", "ك")
    for digit, latin in zip("٠١٢٣٤٥٦٧٨٩", "0123456789"):
        text = text.replace(digit, latin)
    return " ".join(text.split())


def key(name: str) -> str:
    """المفتاح المطبّع: بدون مسافات/رموز، حروف موحّدة، والحرف المكرر ورا بعض يصير واحد."""
    text = clean(name).casefold().translate(_FOLD)
    return re.sub(r"(.)\1+", r"\1", text)


def validate(name: str) -> tuple[str, str]:
    """يرجع (الاسم النظيف، المفتاح) أو يرمي NameError_ بسبب واضح."""
    text = clean(name)
    if len(text) < C.NAME_MIN:
        raise NameError_("name_short")
    if len(text) > C.NAME_MAX:
        raise NameError_("name_long")
    if not _ALLOWED.fullmatch(text):
        raise NameError_("name_chars")
    if sum(ch.isalpha() for ch in text) < 2:
        raise NameError_("name_letters")
    k = key(text)
    if any(key(word) in k for word in C.RESERVED_NAMES):
        raise NameError_("name_reserved")
    return text, k
