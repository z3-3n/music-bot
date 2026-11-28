"""Shared per-group protection state and punishments."""
import logging
import sqlite3
import time

from aiogram.exceptions import TelegramAPIError

from zina.db import one

logger = logging.getLogger(__name__)


async def protection_is_enabled(chat_id: int) -> bool:
    try:
        row = await one(
            "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='protection_master'",
            (chat_id,),
        )
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error).lower():
            raise
        # During old test fixtures or before init_db, preserve the historical
        # default rather than disabling protection because a table is absent.
        return True
    return bool(row[0]) if row else True


async def apply_protection_punishment(bot, chat_id: int, user_id: int) -> None:
    try:
        row = await one("SELECT punishment FROM protection_prefs WHERE chat_id=?", (chat_id,))
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error).lower():
            raise
        return
    punishment = row[0] if row else "restrict"
    try:
        if punishment == "kick":
            await bot.ban_chat_member(chat_id, user_id)
            await bot.unban_chat_member(chat_id, user_id, only_if_banned=True)
        else:
            await bot.restrict_chat_member(
                chat_id,
                user_id,
                permissions={"can_send_messages": False},
                until_date=int(time.time() + 60 * 60),
            )
    except TelegramAPIError as error:
        if "user is an administrator of the chat" in str(error).lower():
            logger.debug(
                "Skipped %s protection punishment for chat administrator %s in %s",
                punishment,
                user_id,
                chat_id,
            )
            return
        logger.info(
            "Could not apply %s protection punishment to %s in %s",
            punishment, user_id, chat_id, exc_info=True,
        )
