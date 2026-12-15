"""Resolve group members by reply, text mention, or previously observed ID/username.

لو اليوزر ما مر على البوت: ندوره بكل القروبات والمشتركين، وإلا نسأل حساب المساعد/نايا
(يقدرون يفتحون أي يوزر عام) — عشان «حظر @user» يشتغل حتى لو العضو ما دخل القروب أبد.
"""
import asyncio
import logging
import re
import time

from aiogram.types import Message, User

from zina.db import one

_USERNAME_PATTERN = re.compile(r"(?<![\w@])@([A-Za-z0-9_]{5,32})")
_USER_ID_PATTERN = re.compile(r"(?<!\w)([1-9][0-9]{4,19})(?!\w)")
log = logging.getLogger(__name__)
REMOTE_TIMEOUT = 8.0
_REMOTE_CACHE: dict[str, tuple[float, User | None]] = {}
_FOUND_TTL, _MISSING_TTL = 6 * 3600.0, 600.0


def _user_accounts() -> list:
    """حسابات المستخدم المتاحة (المساعد ثم نايا) — تقدر تحل أي @يوزر عام."""
    clients = []
    try:
        from zina.music import engine

        if engine.ASSISTANT is not None and engine.ENABLED:
            clients.append(engine.ASSISTANT)
    except Exception:  # noqa: BLE001
        pass
    try:
        from zina.social import service

        if service.CLIENT is not None and service.READY:
            clients.append(service.CLIENT)
    except Exception:  # noqa: BLE001
        pass
    return clients


async def resolve_username_anywhere(username: str) -> User | None:
    """@يوزر ← حساب، حتى لو البوت ما شافه بهالقروب (أي قروب/مشترك/حساب المساعد أو نايا)."""
    key = (username or "").lower().lstrip("@")
    if not key:
        return None
    row = await one(
        "SELECT user_id,username,display_name FROM user_group_directory "
        "WHERE username=? COLLATE NOCASE ORDER BY updated_at DESC LIMIT 1", (key,))
    if not row:
        try:
            row = await one("SELECT user_id,username,display_name FROM bot_subscribers "
                            "WHERE username=? COLLATE NOCASE LIMIT 1", (key,))
        except Exception:  # noqa: BLE001
            row = None
    if row:
        return User(id=int(row[0]), is_bot=False, first_name=row[2] or row[1] or key, username=row[1] or key)
    cached = _REMOTE_CACHE.get(key)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    found_user = None
    for client in _user_accounts():
        try:
            found = await asyncio.wait_for(client.get_users(key), REMOTE_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 — مو موجود/قناة/حد تلجرام: نجرب الحساب الثاني
            log.info("ما قدرت أفتح @%s: %s", key, exc.__class__.__name__)
            continue
        if isinstance(found, list):
            found = found[0] if found else None
        if found and getattr(found, "id", None):
            name = " ".join(part for part in (getattr(found, "first_name", None),
                                              getattr(found, "last_name", None)) if part)
            found_user = User(id=int(found.id), is_bot=bool(getattr(found, "is_bot", False)),
                              first_name=name or key, username=getattr(found, "username", None) or key)
            break
    _REMOTE_CACHE[key] = (time.monotonic() + (_FOUND_TTL if found_user else _MISSING_TTL), found_user)
    return found_user


def strip_target_reference(value: str, target: User | None) -> str:
    """Remove an explicit target token from the remaining command arguments."""
    result = value or ""
    if not target:
        return result.strip()
    if target.username:
        result = re.sub(
            rf"(?<![\w@])@{re.escape(target.username)}\b",
            "",
            result,
            count=1,
            flags=re.IGNORECASE,
        )
    result = re.sub(rf"(?<!\w){target.id}(?!\w)", "", result, count=1)
    return result.strip()


async def resolve_member_target(message: Message) -> User | None:
    """Resolve a replied-to member, text mention, or known @username in this group.

    Telegram's Bot API cannot search arbitrary group members by username. A plain
    @username can only be resolved when the bot has seen that member in this group;
    Telegram text mentions that carry a user object work immediately.
    """
    replied = getattr(message, "reply_to_message", None)
    if replied and getattr(replied, "from_user", None):
        return replied.from_user

    for entity in (getattr(message, "entities", None) or []) + (
        getattr(message, "caption_entities", None) or []
    ):
        entity_type = getattr(getattr(entity, "type", None), "value", getattr(entity, "type", None))
        mentioned_user = getattr(entity, "user", None)
        if entity_type == "text_mention" and mentioned_user:
            return mentioned_user

    if getattr(message.chat, "type", "private") == "private":
        return None
    text = (getattr(message, "text", None) or getattr(message, "caption", None) or "")
    # Accept an explicit numeric Telegram user ID after the command as a target.
    # الاسم من دليل الأعضاء — عشان الردود تذكره باسمه مش بالآيدي.
    id_match = _USER_ID_PATTERN.search(text)
    if id_match:
        user_id = int(id_match.group(1))
        row = await one(
            "SELECT username,display_name FROM user_group_directory WHERE user_id=? "
            "ORDER BY chat_id=? DESC, updated_at DESC LIMIT 1",
            (user_id, message.chat.id),
        )
        return User(
            id=user_id,
            is_bot=False,
            first_name=(row[1] if row and row[1] else "عضو"),
            username=(row[0] if row and row[0] else None),
        )

    usernames = _USERNAME_PATTERN.findall(text)
    for username in usernames:
        row = await one(
            "SELECT user_id,username,display_name FROM user_group_directory "
            "WHERE chat_id=? AND username=? COLLATE NOCASE LIMIT 1",
            (message.chat.id, username),
        )
        if row:
            return User(
                id=row[0],
                is_bot=False,
                first_name=row[2] or username,
                username=row[1] or username,
            )
    for username in usernames:                 # ما شافه بهالقروب: ندوره بأي مكان (حتى لو ما دخل القروب)
        found = await resolve_username_anywhere(username)
        if found:
            return found

    return None
