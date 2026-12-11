"""متى يكون الكلام موجّه لنايا؟ فحص سريع جداً (بدون قاعدة بيانات تقريباً).

موجّه لها إذا:
- الرسالة تبدأ باسمها («نايا ...» أو «يا نايا ...»)، أو
- اسمها بأي مكان بالرسالة («هلا نايا»، «وش رايك يا نايا؟») — إلا لو الرسالة أمر لزينا (مثل «شغل ...»)، أو
- فيها منشن لحسابها، أو
- رد على رسالة من رسائلها — بشرط ما يكون أمر (عشان أوامر الرد مثل «ايدي» و«كتم» تبقى لزينا).
"""
from __future__ import annotations

import re

from zina.social import config, service, settings


def _name_pattern():
    name = re.escape(config.name())
    return re.compile(rf"^(?:يا\s*)?{name}(?=$|[\s,:،؛.!؟])", re.IGNORECASE)


def starts_with_name(text: str) -> bool:
    return bool(_name_pattern().match((text or "").strip()))


def has_name(text: str) -> bool:
    """اسمها كلمة كاملة بأي مكان (نايا / يانايا / ونايا) — مش جزء من كلمة ثانية."""
    name = re.escape(config.name())
    return bool(re.search(rf"(?<!\w)(?:يا|و)?\s*{name}(?!\w)", text or "", re.IGNORECASE))


def _mentions_naya(message, text: str) -> bool:
    if service.USERNAME and f"@{service.USERNAME.casefold()}" in text.casefold():
        return True
    for entity in (getattr(message, "entities", None) or ()):
        user = getattr(entity, "user", None)
        if user is not None and service.ME_ID and user.id == service.ME_ID:
            return True
    return False


def _looks_like_command(text: str) -> bool:
    from zina.command_locks import BUILTIN_ALIASES, KNOWN_COMMANDS, normalize_command

    stripped = text.strip()
    if stripped.startswith((".", "/", "!")):
        return True
    from zina.member_lookup import is_lookup_command

    if is_lookup_command(stripped):                       # «رتبته @x» / «رده» بالرد ← أمر لزينا
        return True
    candidate = normalize_command(stripped)
    for command in (*KNOWN_COMMANDS, *BUILTIN_ALIASES):
        normalized = normalize_command(command)
        if candidate == normalized or candidate.startswith(normalized + " "):
            return True
    return False


async def _is_group_alias(chat_id: int, text: str) -> bool:
    from zina.db import all_rows

    try:
        rows = await all_rows("SELECT alias FROM command_aliases WHERE chat_id=?", (chat_id,))
    except Exception:  # noqa: BLE001
        return False
    value = " ".join(text.strip().casefold().split())
    return any(value == alias.casefold() or value.startswith(alias.casefold() + " ") for (alias,) in rows if alias)


async def is_addressed(message) -> bool:
    chat = getattr(message, "chat", None)
    user = getattr(message, "from_user", None)
    text = (getattr(message, "text", None) or "").strip()
    if (chat is None or chat.type not in {"group", "supergroup"} or user is None or user.is_bot
            or not text or not settings.is_enabled_cached(chat.id) or not service.READY
            or user.id == service.ME_ID):
        return False
    if starts_with_name(text) or _mentions_naya(message, text):
        return True
    if has_name(text) and not _looks_like_command(text) and not await _is_group_alias(chat.id, text):
        return True
    reply = getattr(message, "reply_to_message", None)
    target = getattr(reply, "from_user", None) if reply else None
    if target is None or not service.ME_ID or target.id != service.ME_ID:
        return False
    if _looks_like_command(text):
        return False
    return not await _is_group_alias(chat.id, text)
