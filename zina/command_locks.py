from aiogram import BaseMiddleware
from aiogram.types import Message

from zina.db import all_rows
from zina.roles import power, ROLE_POWER


def normalize_command(value: str) -> str:
    """Return only the command token, removing Telegram's @botname suffix."""
    token = (value or "").strip().split(maxsplit=1)
    if not token:
        return ""
    return token[0].split("@", 1)[0].casefold()


class CommandLockMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if not isinstance(event, Message) or not event.text or event.chat.type == "private":
            return await handler(event, data)

        text = event.text.strip()
        incoming_command = normalize_command(text)
        if not incoming_command.startswith((".", "/")):
            return await handler(event, data)
        if incoming_command in (".قفل", ".فتح"):
            return await handler(event, data)

        rows = await all_rows(
            "SELECT command,min_role FROM command_locks WHERE chat_id=?",
            (event.chat.id,),
        )
        matches = [
            (command, role) for command, role in rows
            if normalize_command(command) == incoming_command
        ]
        if matches:
            _, role = max(matches, key=lambda item: len(normalize_command(item[0])))
            current_power = (
                await power(event.bot, event.chat.id, event.from_user.id)
                if event.from_user else 0
            )
            if current_power < ROLE_POWER.get(role, 10**9):
                await event.reply(
                    f"🔒 هذا الأمر مخصص لرتبة <b>{role}</b> وما فوق."
                )
                return
        return await handler(event, data)
