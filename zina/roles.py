from aiogram import Bot
from zina.config import OWNER_IDS
from zina.db import one

ROLE_POWER = {
    "مطور ثانوي": 10,
    "مطور": 20,
    "مشرف": 30,
    "مدير": 40,
    "منشئ": 50,
    "منشئ أساسي": 60,
    "أساسي": 70,
    "مالك": 80,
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
    try:
        member = await bot.get_chat_member(chat_id,user_id)
        if member.status == "creator":
            return 1000
        if member.status == "administrator":
            return 50
    except Exception:
        pass
    role = await get_role(chat_id,user_id)
    return ROLE_POWER.get(role,0) if role else 0

async def can_manage_group(bot, chat_id, user_id):
    return await power(bot,chat_id,user_id) >= ROLE_POWER["مدير"]
