import asyncio
import logging
import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv


def load_runtime_environment(env_file: Path) -> None:
    """Load project environment settings without allowing a blank host token to mask .env."""
    load_dotenv(dotenv_path=env_file, override=False)
    if not os.getenv("BOT_TOKEN", "").strip():
        # python-dotenv deliberately does not override an existing (even empty)
        # environment variable. Recover only BOT_TOKEN from the project file,
        # while retaining non-empty host-provided secrets as the source of truth.
        file_token = dotenv_values(dotenv_path=env_file).get("BOT_TOKEN")
        if file_token and file_token.strip():
            os.environ["BOT_TOKEN"] = file_token.strip()


# Resolve .env relative to this entrypoint, not the process working directory.
# Production hosts may inject environment variables directly; those take priority.
load_runtime_environment(Path(__file__).resolve().parent / ".env")

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand
from zina.config import BOT_TOKEN
from zina.db import init_db
from zina.handlers import router as core_router
from zina.extra import router as extra_router
from zina.member_replies import router as member_replies_router
from zina.profile_commands import router as profile_router
from zina.blur_commands import router as blur_router
from zina.ai_memory import cleanup_expired_messages
from zina.community import router as community_router, giveaway_worker
from zina.polls import router as polls_router
from zina.command_locks import CommandTextMiddleware, CommandLockMiddleware
from zina.rank_commands import router as rank_router
from zina.media_commands import router as media_router
from zina.owner_commands import router as owner_router
from zina.bank import router as bank_router
from zina.games import router as games_router
from zina.developers import router as developers_router
from zina.developer_alerts import router as developer_alerts_router
from zina.contests import router as contests_router, init_contests_db, restore_contest_timers

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")


async def ai_memory_cleanup_worker():
    while True:
        try:
            await cleanup_expired_messages()
        except Exception:
            logging.exception("AI memory cleanup failed")
        await asyncio.sleep(6 * 60 * 60)


async def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN فارغ أو غير متاح. اضبطه في متغيرات التشغيل أو في ملف .env بجانب main.py."
        )
    await init_db()
    await init_contests_db()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await restore_contest_timers(bot)
    dp = Dispatcher()
    dp.message.outer_middleware(CommandTextMiddleware())
    # Content and command locks must run before handler filters so unmatched
    # media messages are protected too.
    dp.message.outer_middleware(CommandLockMiddleware())
    dp.include_router(contests_router)
    dp.include_router(member_replies_router)
    dp.include_router(developers_router)
    dp.include_router(developer_alerts_router)
    dp.include_router(rank_router)
    dp.include_router(media_router)
    dp.include_router(owner_router)
    dp.include_router(bank_router)
    dp.include_router(games_router)
    dp.include_router(polls_router)
    dp.include_router(community_router)
    dp.include_router(extra_router)
    dp.include_router(profile_router)
    dp.include_router(blur_router)
    dp.include_router(core_router)
    asyncio.create_task(giveaway_worker(bot))
    asyncio.create_task(ai_memory_cleanup_worker())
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
