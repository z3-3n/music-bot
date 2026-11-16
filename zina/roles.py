from aiogram import Bot
from zina.config import OWNER_IDS
from zina.db import one

ROLE_POWER = {
    "مطور ثانوي": 10, "مطور": 20, "مطور أساسي": 30,
    "مشرف": 40, "مدير": 50, "منشئ": 60,
    "منشئ أساسي": 70, "أساسي": 80, "مالك": 100
}

async def is_group_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in ("creator", "administrator")
    except Exception:
        return False

async def get_role(chat_id, user_id):
    row = await one("SELECT role FROM roles WHERE chat_id=? AND user_id=?", (chat_id,user_id))
    return row[0] if row else None

async def power(bot, chat_id, user_id):
    if user_id in OWNER_IDS:
        return 1000
    role = await get_role(chat_id,user_id)
    if role:
        return ROLE_POWER.get(role, 0)
    if await is_group_admin(bot,chat_id,user_id):
        return 60
    return 0

async def can_manage_group(bot, chat_id, user_id):
    return await power(bot,chat_id,user_id) >= 60
