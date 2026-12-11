"""نايا تمنشن الأعضاء بأسمائهم: الاسم نفسه يصير رابط لحسابه (مثل #اليوزر_نيم بزينا).

طلب المالك: لا يوزر ولا آيدي — الاسم يكون رابط ويوصل صاحبه تنبيه.
- «المتفاعلين» = اللي كتبوا بالقروب مؤخراً (سياق القروب القصير، آخر 6 ساعات).
- لو اسم واحد منهم جا بكلامها كلمة كاملة ← أول مرة يصير رابط لحسابه (الباقي يبقى اسم عشان ما تزحم).
- بالكثير 5 روابط بالرسالة (تلجرام ينبّه أول 5 بس).
- ما نلمس اسمها ولا الأسماء القصيرة مرة (حرفين وأقل)، ولا اللي داخل رابط موجود.
"""
from __future__ import annotations

import re

from zina.social import context

MIN_NAME = 3
MAX_LINKS = 5
_SKIP = {"نايا", context.NO_NAME}
_UNSAFE = re.compile(r"[\[\]()*_`~|\\<>]")
LINK_RE = re.compile(r"\[([^\]\n]+)\]\(tg://user\?id=(\d+)\)")


def link(user_id: int, name: str) -> str:
    """الاسم كرابط لحساب صاحبه (ماركداون — مكتبة نايا تحوله منشن)."""
    safe = " ".join(_UNSAFE.sub("", name or "").split()) or "عضو"
    return f"[{safe}](tg://user?id={int(user_id)})"


def linked_ids(text: str) -> list[tuple[int, str]]:
    """[(آيدي، اسم)] للروابط اللي بالنص."""
    return [(int(uid), name) for name, uid in LINK_RE.findall(text or "")]


def _pattern(name: str) -> re.Pattern:
    return re.compile(rf"(?<![\w@\[]){re.escape(name)}(?!\w)")


def replace_outside_links(text: str, name: str, replacement: str) -> tuple[str, int]:
    """يبدّل أول ظهور للاسم برا الروابط الموجودة."""
    pattern = _pattern(name)
    pos = 0
    for match in LINK_RE.finditer(text):
        segment = text[pos:match.start()]
        new_segment, count = pattern.subn(lambda _m: replacement, segment, count=1)
        if count:
            return text[:pos] + new_segment + text[match.start():], 1
        pos = match.end()
    new_tail, count = pattern.subn(lambda _m: replacement, text[pos:], count=1)
    return (text[:pos] + new_tail, count) if count else (text, 0)


def apply(chat_id: int, text: str) -> str:
    if not text or not text.strip():
        return text
    people: dict[str, int] = {}
    for line in context.recent(chat_id, context.MAX_MESSAGES):
        if line.is_naya or not line.user_id:
            continue
        name = (line.name or "").strip()
        if name not in _SKIP and len(name.replace(" ", "")) >= MIN_NAME:
            people.setdefault(name, line.user_id)
    if not people:
        return text
    already = {uid for uid, _name in linked_ids(text)}
    budget = MAX_LINKS - len(already)
    used: set[int] = set(already)
    tokens: dict[str, str] = {}
    for index, name in enumerate(sorted(people, key=len, reverse=True)):   # «محمد علي» قبل «محمد»
        user_id = people[name]
        if user_id in used or budget <= 0:
            continue
        token = f"\x00{index}\x00"
        text, count = replace_outside_links(text, name, token)
        if count:
            tokens[token] = link(user_id, name)
            used.add(user_id)
            budget -= 1
    for token, mention in tokens.items():
        text = text.replace(token, mention)
    return text
