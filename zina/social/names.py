"""أسماء الأعضاء عند نايا: بحروف عادية، مو نسخ ولصق للزخرفة.

- «𝓐𝓱𝓶𝓮𝓭» ← Ahmed، «꧁ع ـلـي꧂» ← علي، «ᴀʟɪ» ← ali، والاسم اللي كله رموز/إيموجي ← بدون اسم.
- لو العضو قال «اسمي محمد» / «نادوني أبو علي» / «نايا انا اسمي سارة»، نايا تحفظه بذاكرة دائمة
  (ما تنحذف) وتستخدمه بدل اسم حسابه. ينحفظ لكل حساباته بكل القروبات (مثل «انا ولد/انا بنت»).
"""
from __future__ import annotations

import logging
import re
import time
import unicodedata

from zina.social import db

log = logging.getLogger("zina.social.names")

_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ǫ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})
_ARABIC_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")   # تشكيل + تطويل
_TATWEEL_JOIN = re.compile(r"\s*\u0640+\s*")
_LATIN = re.compile(r"[A-Za-z]")
_ARABIC = re.compile(r"[\u0621-\u064A]")

_LEARN_HINT = re.compile(r"اسمي|نادوني|ناديني|نادني|سموني|سمّوني|ادعوني")
_LEARN = re.compile(
    r"(?:^|[\s,،.!])(?:(?:ا|أ)نا\s+)?(?:اسمي(?:\s+هو)?|نادوني|ناديني|نادني|سموني|سمّوني|ادعوني)\s+"
    r"(?:بـ\s*|ب\s+)?([^\s,،.!؟?\n]+(?:\s+[^\s,،.!؟?\n]+)?)"
)
_NOT_NAMES = {"مو", "مش", "ما", "ليش", "ايش", "إيش", "وش", "كذا", "هو", "هي", "اللي", "الي", "في", "مب",
              "طويل", "غريب", "حلو", "صعب", "عادي", "معروف", "مكتوب", "بالحساب", "فوق", "تحت"}

_CACHE: dict[int, str] = {}
_LOADED = {"done": False}


def plain_name(raw: str | None, max_len: int = 20) -> str:
    """يحوّل الاسم المزخرف لحروف عادية. يرجّع "" لو ما فيه اسم مفهوم."""
    text = unicodedata.normalize("NFKC", raw or "").translate(_SMALL_CAPS)
    text = _TATWEEL_JOIN.sub("", text)                  # «ع ـلـي» ← «علي»
    text = _ARABIC_MARKS.sub("", text)
    text = "".join(ch if unicodedata.category(ch)[0] in {"L", "N"} else " " for ch in text)
    words = []
    for word in text.split():
        if _ARABIC.search(word):
            word = "".join(_ARABIC.findall(word))       # «ʚسارةɞ» ← «سارة»
        elif _LATIN.search(word):
            word = "".join(ch for ch in word if ch.isascii() and ch.isalnum())
            if word.isupper() or word.islower():
                word = word.capitalize()
        else:
            continue
        if word and not word.isdigit():
            words.append(word)
    if len(words) > 1 and all(len(w) == 1 for w in words):   # «ع ل ي» ← «علي»
        words = ["".join(words)]
    name = " ".join(words)[:max_len].strip()
    return name if len(name.replace(" ", "")) >= 2 else ""


async def load() -> None:
    if _LOADED["done"]:
        return
    try:
        rows = await db.all_rows("SELECT user_id, name FROM social_people")
        _CACHE.update({int(user_id): name for user_id, name in rows})
    except Exception:  # noqa: BLE001
        log.exception("🌸 تحميل أسماء نايا فشل")
        return
    _LOADED["done"] = True


def known(user_id: int) -> str:
    return _CACHE.get(user_id, "")


def full(user, max_len: int = 64) -> str:
    """R79: اسم الحساب كامل مثل ما هو (رموز، زخرفة، أي لغة مثل «ސމ︎») — للبطاقات والنتائج.

    نشيل بس أحرف التحكم والأسطر الجديدة. لو الاسم فاضي ← اسم حسابه بحروف عادية/اللي قاله، وإلا "".
    """
    if user is None:
        return ""
    raw = getattr(user, "full_name", "") or " ".join(
        part for part in (getattr(user, "first_name", ""), getattr(user, "last_name", "")) if part)
    text = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in str(raw or ""))
    text = " ".join(text.split())
    if len(text) > max_len:
        text = text[:max_len].rstrip() + "…"
    return text or display(user)


def display(user) -> str:
    """الاسم اللي تستخدمه نايا: اللي قاله العضو بنفسه، وإلا اسم حسابه بحروف عادية، وإلا ""."""
    if user is None:
        return ""
    name = known(getattr(user, "id", 0))
    if name:
        return name
    return plain_name(getattr(user, "first_name", "") or getattr(user, "full_name", ""))


def extract_name(text: str | None) -> str:
    """«اسمي محمد» ← محمد. يرجّع "" لو ما فيه تعريف بالاسم واضح."""
    if not text or not _LEARN_HINT.search(text):
        return ""
    match = _LEARN.search(text)
    if not match:
        return ""
    words = match.group(1).split()
    if not words or words[0] in _NOT_NAMES:
        return ""
    if len(words) > 1 and (words[1] in _NOT_NAMES or words[0] not in {"ابو", "أبو", "ام", "أم", "بنت", "عبد"}):
        words = words[:1]
    name = plain_name(" ".join(words))
    return name if 2 <= len(name) <= 20 else ""


async def remember(user_id: int, name: str, source: str = "self") -> None:
    if not name or _CACHE.get(user_id) == name:
        return
    _CACHE[user_id] = name
    await db.execute(
        "INSERT INTO social_people(user_id, name, source, updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET name=excluded.name, source=excluded.source, updated_at=excluded.updated_at",
        (user_id, name, source, int(time.time())),
    )
    log.info("🌸 نايا حفظت اسم عضو (%s)", user_id)


async def learn_from_message(message) -> str:
    """لو العضو عرّف باسمه بالرسالة، نحفظه. سريع: ما يلمس القاعدة إلا لو فيه «اسمي» ونحوها."""
    user = getattr(message, "from_user", None)
    name = extract_name(getattr(message, "text", None))
    if user is None or user.is_bot or not name:
        return ""
    try:
        await remember(user.id, name)
    except Exception:  # noqa: BLE001
        log.exception("🌸 حفظ الاسم فشل")
        return ""
    return name
