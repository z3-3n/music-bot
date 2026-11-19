import asyncio
import logging

from dotenv import load_dotenv

# Load local .env values before importing modules that read environment settings.
# Production hosts may inject environment variables directly; this remains optional.
load_dotenv()

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand
from zina.config import BOT_TOKEN
from zina.db import init_db
from zina.handlers import router as core_router
from zina.extra import router as extra_router
from zina.community import router as community_router, giveaway_worker
from zina.polls import router as polls_router
from zina.command_locks import CommandTextMiddleware, CommandLockMiddleware
from zina.rank_commands import router as rank_router
from zina.media_commands import router as media_router
from zina.owner_commands import router as owner_router
from zina.bank import router as bank_router
from zina.games import router as games_router
from zina.developers import router as developers_router
from zina.contests import router as contests_router, init_contests_db, restore_contest_timers

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("ضع BOT_TOKEN في متغيرات البيئة داخل لوحة الاستضافة")
    await init_db()
    await init_contests_db()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await restore_contest_timers(bot)
    dp = Dispatcher()
    dp.message.outer_middleware(CommandTextMiddleware())
    dp.message.middleware(CommandLockMiddleware())
    dp.include_router(contests_router)
    dp.include_router(developers_router)
    dp.include_router(rank_router)
    dp.include_router(media_router)
    dp.include_router(owner_router)
    dp.include_router(bank_router)
    dp.include_router(games_router)
    dp.include_router(polls_router)
    dp.include_router(community_router)
    dp.include_router(extra_router)
    dp.include_router(core_router)
    asyncio.create_task(giveaway_worker(bot))
    await bot.set_my_commands([
        BotCommand(command="start", description="تشغيل زينا"),
        BotCommand(command="help", description="قائمة أوامر زينا"),
        BotCommand(command="settings", description="إعدادات المجموعة"),
        BotCommand(command="panel", description="لوحة التحكم"),
        BotCommand(command="stats", description="إحصائيات المجموعة"),
        BotCommand(command="id", description="معرفة الآيدي"),
        BotCommand(command="shortcuts", description="الاختصارات"),
        BotCommand(command="dev", description="لوحة المطورين (للفريق فقط)"),
        BotCommand(command="contests", description="المسابقات"),
    ])
    logging.info("ZEENA is starting")
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
