"""سياق قصير لكل قروب: آخر الرسائل بالذاكرة بس (مو بالقاعدة)، عشان نايا تفهم وش السالفة.

- بس للقروبات المفعّل فيها نايا، وبس آخر MAX_MESSAGES رسالة وآخر MAX_AGE_SECONDS.
- نشيل الروابط والأرقام الطويلة (جوالات وغيرها) والمنشنات قبل ما نحفظ أي شي.
- ينمسح كله مع إعادة التشغيل أو تعطيل نايا. (الذاكرة الطويلة: ملخص القروب في group_memory.py.)
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass

MAX_MESSAGES = 40
MAX_AGE_SECONDS = 6 * 3600
MAX_TEXT = 220

_LINK = re.compile(r"(?:https?://|www\.|t\.me/|telegram\.me/)\S+", re.I)
_LONG_NUMBER = re.compile(r"(?<!\d)(?:\+?\d[\d\s\-]{6,}\d)(?!\d)")
_MENTION = re.compile(r"@\w{4,}")
_EMAIL = re.compile(r"\S+@\S+\.\w+")


@dataclass
class Line:
    at: float
    user_id: int
    name: str
    text: str
    reply_to_name: str = ""
    is_naya: bool = False
    message_id: int = 0


_BUFFERS: dict[int, deque[Line]] = {}
_USERNAMES: dict[int, str] = {}          # آيدي العضو ← يوزره (رام بس) — لمنشن نايا بـ @اليوزر
MAX_USERNAMES = 5000


def remember_username(user) -> None:
    user_id = getattr(user, "id", 0)
    username = getattr(user, "username", None)
    if not user_id:
        return
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_]{4,32}", username):
        _USERNAMES.pop(user_id, None)
        return
    if len(_USERNAMES) >= MAX_USERNAMES and user_id not in _USERNAMES:
        _USERNAMES.pop(next(iter(_USERNAMES)))
    _USERNAMES[user_id] = username


def username_of(user_id: int) -> str:
    return _USERNAMES.get(user_id, "")


def clean_text(text: str) -> str:
    text = _EMAIL.sub("[إيميل]", text or "")
    text = _LINK.sub("[رابط]", text)
    text = _LONG_NUMBER.sub("[رقم]", text)
    text = _MENTION.sub("[منشن]", text)
    text = " ".join(text.split())
    return text[:MAX_TEXT] + ("…" if len(text) > MAX_TEXT else "")


NO_NAME = "عضو بدون اسم"


def clean_name(user) -> str:
    """اسم العضو بحروف عادية (أو اللي قاله هو «اسمي ...»)، مو نسخ للزخرفة."""
    from zina.social import names

    return names.display(user) or NO_NAME


def add(chat_id: int, user_id: int, name: str, text: str, *, reply_to_name: str = "",
        is_naya: bool = False, message_id: int = 0, now: float | None = None) -> None:
    text = clean_text(text)
    if not text:
        return
    buffer = _BUFFERS.setdefault(chat_id, deque(maxlen=MAX_MESSAGES))
    at = time.time() if now is None else now
    buffer.append(Line(at, user_id, name, text, reply_to_name, is_naya, message_id))
    from zina.social import group_memory

    group_memory.observe(chat_id, "نايا" if is_naya else name, text, now=at)   # لملخص القروب (رام بس)


def add_message(message, *, naya_id: int = 0) -> None:
    user = getattr(message, "from_user", None)
    text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    if user is None or user.is_bot or not text.strip():
        return
    reply = getattr(message, "reply_to_message", None)
    target = getattr(reply, "from_user", None) if reply else None
    remember_username(user)
    reply_name = ""
    if target is not None:
        reply_name = "نايا" if naya_id and target.id == naya_id else clean_name(target)
    add(message.chat.id, user.id, clean_name(user), text, reply_to_name=reply_name,
        message_id=getattr(message, "message_id", 0) or 0)


def add_naya(chat_id: int, text: str, message_id: int = 0) -> None:
    add(chat_id, 0, "نايا", text, is_naya=True, message_id=message_id)


def recent(chat_id: int, limit: int = 15, now: float | None = None) -> list[Line]:
    buffer = _BUFFERS.get(chat_id)
    if not buffer:
        return []
    cutoff = (time.time() if now is None else now) - MAX_AGE_SECONDS
    while buffer and buffer[0].at < cutoff:
        buffer.popleft()
    return list(buffer)[-limit:]


def naya_recent_texts(chat_id: int, limit: int = 6) -> list[str]:
    return [line.text for line in recent(chat_id, MAX_MESSAGES) if line.is_naya][-limit:]


def forget(chat_id: int) -> None:
    _BUFFERS.pop(chat_id, None)


def speakers(lines: list[Line], exclude_user: int = 0, limit: int = 6) -> list[str]:
    """أسماء الحاضرين بالسالفة (الأحدث أول) — عشان نايا تربط بينهم."""
    out: list[str] = []
    for line in reversed(lines):
        if line.is_naya or line.user_id == exclude_user or line.name == NO_NAME or line.name in out:
            continue
        out.append(line.name)
        if len(out) >= limit:
            break
    return out


def transcript(lines: list[Line]) -> str:
    out = []
    for line in lines:
        who = "نايا (أنتِ)" if line.is_naya else line.name
        to = f" ← رد على {line.reply_to_name}" if line.reply_to_name else ""
        out.append(f"{who}{to}: {line.text}")
    return "\n".join(out)
