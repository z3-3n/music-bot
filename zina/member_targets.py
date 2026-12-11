"""Resolve group members by reply, text mention, or previously observed ID/username."""
import re

from aiogram.types import Message, User

from zina.db import one

_USERNAME_PATTERN = re.compile(r"(?<![\w@])@([A-Za-z0-9_]{5,32})")
_USER_ID_PATTERN = re.compile(r"(?<!\w)([1-9][0-9]{4,19})(?!\w)")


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

    return None
