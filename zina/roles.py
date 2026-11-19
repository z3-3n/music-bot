from aiogram import Bot

from zina.config import OWNER_IDS
from zina.db import one

# Higher number = higher authority. The group creator and the two Basic deputies
# have owner-level moderation powers; only the actual group owner appoints Basic.
ROLE_POWER = {
    "استثناء": 50,
    "مميز": 100,
    "ادمن": 200,
    "مدير": 300,
    "منشئ": 400,
    "مالك": 500,
    "مالك اساسي": 600,
    "أساسي": 800,
    "اساسي": 800,
    "مالك المجموعة": 800,
    "مطور": 900,
    "مطور ثانوي": 1000,
}
ROLE_NAMES = ("مطور ثانوي", "مطور", "مالك المجموعة", "اساسي", "مالك اساسي", "مالك", "منشئ", "مدير", "ادمن", "مميز", "استثناء")
GLOBAL_DEVELOPER_POWER = ROLE_POWER["مطور"]
GROUP_OWNER_POWER = ROLE_POWER["مالك المجموعة"]
BASIC_POWER = ROLE_POWER["اساسي"]


async def is_group_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in ("creator", "administrator")
    except Exception:
        return False


async def get_role(chat_id: int, user_id: int):
    row = await one("SELECT role FROM roles WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return row[0] if row else None


async def is_group_creator(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status == "creator"
    except Exception:
        return False


async def power(bot: Bot, chat_id: int, user_id: int) -> int:
    if user_id in OWNER_IDS:
        return 1100
    telegram_power = 0
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        if member.status == "creator":
            telegram_power = GROUP_OWNER_POWER
        elif member.status == "administrator":
            telegram_power = ROLE_POWER["مدير"]
    except Exception:
        pass
    role = await get_role(chat_id, user_id)
    custom_power = ROLE_POWER.get(role, 0) if role else 0
    return max(telegram_power, custom_power)


async def can_manage_group(bot: Bot, chat_id: int, user_id: int) -> bool:
    return await power(bot, chat_id, user_id) >= ROLE_POWER["مدير"]


def can_unlock_command(actor_power: int, min_role: str) -> bool:
    """Return whether the actor meets the role required to remove a command lock.

    Unknown stored role names fail closed instead of accidentally granting access.
    """
    required_power = ROLE_POWER.get(min_role, 10**9)
    return actor_power >= required_power


def can_change_group_role(actor_power: int, target_power: int, role_name: str,
                          actor_is_group_creator: bool = False,
                          target_is_basic: bool = False) -> bool:
    """Check rank changes, preserving the creator's special Basic-rank authority."""
    if actor_power <= target_power and not (actor_is_group_creator and target_is_basic):
        return False
    if role_name in ("اساسي", "أساسي"):
        return actor_is_group_creator and actor_power > target_power
    return actor_power > ROLE_POWER.get(role_name, 10**9)
