"""متى يكون الكلام موجّه لنايا؟ فحص سريع جداً (بدون قاعدة بيانات تقريباً).

موجّه لها إذا:
- الرسالة تبدأ باسمها («نايا ...» أو «يا نايا ...»)، أو
- اسمها بأي مكان بالرسالة («هلا نايا»، «وش رايك يا نايا؟») — إلا لو الرسالة أمر لزينا (مثل «شغل ...»)، أو
- فيها منشن لحسابها، أو
- رد على رسالة من رسائلها — بشرط ما يكون أمر (عشان أوامر الرد مثل «ايدي» و«كتم» تبقى لزينا).
- R70: وبعد ما ترد عليه، سالفته معها شغالة (conversation.py) — decide() يفهم رسايله اللي بعدها.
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



def _basic_ok(message) -> bool:
    chat = getattr(message, "chat", None)
    user = getattr(message, "from_user", None)
    text = (getattr(message, "text", None) or "").strip()
    return bool(chat is not None and chat.type in {"group", "supergroup"} and user is not None and not user.is_bot
                and text and settings.is_enabled_cached(chat.id) and service.READY and user.id != service.ME_ID)


async def direct_action(message) -> str | None:
    """R70 (راوتر نايا): كلام لها مباشرة (اسمها/رد عليها/منشن).
    "reply" ترد · "yes"/"no" لو هو جواب على «تكلمني؟» · None مو لها."""
    from zina.social import conversation

    if not await is_addressed(message):
        return None
    chat_id, user_id = message.chat.id, message.from_user.id
    if conversation.pending(chat_id, user_id) is not None:
        return conversation.answer_kind(message.text or "") or "reply"
    return "reply"


async def continuation_action(message) -> str | None:
    """R70 (بعد معالجات زينا): رسالة بدون اسمها ولا رد عليها، من عضو سالفته معها شغالة.
    "reply" · "ask" («تكلمني؟/من قصدك؟») · "yes"/"no" جوابه على سؤالها · None مو لها."""
    from zina.social import context, conversation

    if not _basic_ok(message):
        return None
    chat_id, user_id = message.chat.id, message.from_user.id
    if conversation.pending(chat_id, user_id) is None and not conversation.active(chat_id, user_id):
        return None
    text = message.text.strip()
    if await is_addressed(message) or _looks_like_command(text) or await _is_group_alias(chat_id, text):
        return None                                              # لها مباشرة (راوترها) أو أمر لزينا
    if conversation.pending(chat_id, user_id) is not None:
        kind = conversation.answer_kind(text)
        if kind:
            return kind
        conversation.end(chat_id, user_id)                       # كلام ثاني ← السالفة خلصت
        return None
    return conversation.classify(message, context.recent(chat_id, context.MAX_MESSAGES),
                                 naya_id=service.ME_ID, naya_username=service.USERNAME)
