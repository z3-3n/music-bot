"""Resolve group members mentioned by reply or a previously observed username."""
import re

from aiogram.types import Message, User

from zina.db import one

_USERNAME_PATTERN = re.compile(r"(?<![\w@])@([A-Za-z0-9_]{5,32})")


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
    id_match = re.search(r"(?<!\w)([1-9][0-9]{4,14})(?!\w)", text)
    if id_match:
        return User(
            id=int(id_match.group(1)),
            is_bot=False,
            first_name=f"ID {id_match.group(1)}",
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
