"""نايا تذكر المتفاعلين بـ @اليوزر عشان يوصلهم منشن وينتبهون إنها تقصدهم.

- «المتفاعلين» = اللي كتبوا بالقروب مؤخراً (سياق القروب القصير، آخر 6 ساعات).
- لو اسم واحد منهم جا بكلامها كلمة كاملة ← أول مرة يتبدل بـ @يوزره (الباقي يبقى اسم عشان ما تزحم).
- اللي ما عنده يوزر يبقى اسمه مثل ما هو.
- ما نلمس اسمها ولا الأسماء القصيرة مرة (حرفين وأقل).
"""
from __future__ import annotations

import re

from zina.social import context

MIN_NAME = 3
_SKIP = {"نايا", context.NO_NAME}


def _pattern(name: str) -> re.Pattern:
    return re.compile(rf"(?<![\w@\[]){re.escape(name)}(?!\w)")


def apply(chat_id: int, text: str) -> str:
    if not text or not text.strip():
        return text
    people: dict[str, str] = {}
    for line in context.recent(chat_id, context.MAX_MESSAGES):
        if line.is_naya or not line.user_id:
            continue
        username = context.username_of(line.user_id)
        name = (line.name or "").strip()
        if username and name not in _SKIP and len(name.replace(" ", "")) >= MIN_NAME:
            people.setdefault(name, username)
    if not people:
        return text
    used: set[str] = set()
    tokens: dict[str, str] = {}
    for index, name in enumerate(sorted(people, key=len, reverse=True)):   # «محمد علي» قبل «محمد»
        username = people[name]
        if username in used:
            continue
        token = f"\x00{index}\x00"
        new_text, count = _pattern(name).subn(token, text, count=1)
        if count:
            text = new_text
            tokens[token] = f"@{username}"
            used.add(username)
    for token, mention in tokens.items():
        text = text.replace(token, mention)
    return text
