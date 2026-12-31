import asyncio
import logging
import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv


def load_runtime_environment(env_file: Path) -> None:
    """Load project environment settings without allowing a blank host token to mask .env."""
    load_dotenv(dotenv_path=env_file, override=False)
    if not os.getenv("BOT_TOKEN", "").strip():
        file_token = dotenv_values(dotenv_path=env_file).get("BOT_TOKEN")
        if file_token and file_token.strip():
            os.environ["BOT_TOKEN"] = file_token.strip()


load_runtime_environment(Path(__file__).resolve().parent / ".env")
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import BotCommand

from zina.admin_gate import AdminOnlyMiddleware
from zina.bot_stats import StatsMiddleware
from zina.chat_watch import WatchMiddleware
from zina.chat_watch import router as chat_watch_router
from zina.ai_memory import cleanup_expired_messages
from zina.ai_quiz import router as ai_quiz_router
from zina.bank import router as bank_router
from zina.auto_clean import AutoCleanMiddleware, auto_clean_worker, init_auto_clean_db
from zina.auto_clean import router as auto_clean_router
from zina.banned_words import BannedWordsMiddleware
from zina.banned_words import router as banned_words_router
from zina.blur_commands import OutgoingPhotoBlurMiddleware
from zina.button_colors import ButtonColorMiddleware
from zina.blur_commands import router as blur_router
from zina.command_locks import CommandLockMiddleware, CommandTextMiddleware
from zina.community import giveaway_worker
from zina.community import router as community_router
from zina.competition_hub import competition_worker, init_competition_db
from zina.competition_hub import router as competition_hub_router
from zina.contest_join import router as contest_join_router
from zina.roulette_refs import router as roulette_refs_router
from zina.config import BOT_TOKEN
from zina.contests import init_contests_db, restore_contest_timers
from zina.contests import router as contests_router
from zina.db import init_db
from zina.developer_alerts import router as developer_alerts_router
from zina.developers import router as developers_router
from zina.extra import router as extra_router
from zina.football import football_worker, init_football_db
from zina.football import router as football_router
from zina.gender import router as gender_router
from zina.games import router as games_router
from zina.group_controls import router as group_controls_router
from zina.handlers import WordReactionMiddleware, router as core_router
from zina.handlers import welcome_router
from zina.media_commands import router as media_router
from zina.member_replies import router as member_replies_router
from zina.group_owner import router as group_owner_router
from zina.judgment_game import router as judgment_game_router
from zina.lookalike import router as lookalike_router
from zina import channel_bridge, group_reports
from zina.channel_bridge import router as channel_bridge_router
from zina.member_lookup import router as member_lookup_router
from zina.music import router as music_router
from zina.tops import router as tops_router
from zina.music import fav_name_router as music_fav_name_router
from zina.music import start_music, stop_music
from zina.owner_commands import router as owner_router
from zina.polls import router as polls_router
from zina.profile_commands import router as profile_router
from zina.rank_commands import router as rank_router
from zina.call_all import router as call_all_router
from zina.online_games import router as online_games_router
from zina.web_games.router import router as web_games_router
from zina.online_hub import router as online_hub_router
from zina.whispers import router as whispers_router
from zina.social import SocialObserverMiddleware, start_social, stop_social
from zina.social.conversation import ConversationMiddleware as NayaConversationMiddleware, ZeenaReactionTracker
from zina.social import router as social_router
from zina.owner_notify import router as owner_notify_router
from zina import runtime_state, updater
from zina.broadcast import init_broadcast_db, resume_jobs
from zina.broadcast import router as broadcast_router
from zina.global_bans import GlobalSanctionsMiddleware
from zina.global_bans import router as global_bans_router
from zina.developer_blocks import DeveloperBlocksMiddleware
from zina.developer_blocks import router as developer_blocks_router
from zina.like_gifts import router as like_gifts_router
from zina.like_gifts import seed_owner_likes
from zina.updater import router as updater_router
from zina.gamehub.router import router as gamehub_router
from zina.gamehub.play.router import router as gamehub_play_router
from zina.kingdom.router import router as kingdom_router
from zina.kingdom.payments import router as kingdom_pay_router
from zina.developer_profile import router as developer_profile_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger(__name__)


async def ai_memory_cleanup_worker():
    while True:
        try:
            await cleanup_expired_messages()
        except Exception:
            logger.exception("AI memory cleanup failed")
        await asyncio.sleep(6 * 60 * 60)


POLLING_RETRY_DELAY_SECONDS = 2
POLLING_RETRY_MAX_DELAY_SECONDS = 30


async def _run_polling_with_retry(dp, bot):
    """Keep the process alive when DNS/network errors prevent polling from starting."""
    delay = POLLING_RETRY_DELAY_SECONDS
    while True:
        try:
            await dp.start_polling(
                bot,
                allowed_updates=dp.resolve_used_update_types(),
                close_bot_session=False,
            )
            return
        except TelegramNetworkError as error:
            logger.warning(
                "Telegram polling could not connect; retrying in %s seconds: %s",
                delay,
                error,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, POLLING_RETRY_MAX_DELAY_SECONDS)


async def _set_bot_commands(bot):
    """Best-effort command-menu sync; temporary Telegram DNS outages must not stop polling."""
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="تشغيل زينا"),
            BotCommand(command="help", description="قائمة أوامر زينا"),
            BotCommand(command="commands", description="دليل أوامر زينا"),
            BotCommand(command="panel", description="لوحة التحكم"),
            BotCommand(command="stats", description="إحصائيات المجموعة"),
            BotCommand(command="id", description="معرفة الآيدي"),
            BotCommand(command="shortcuts", description="الاختصارات"),
            BotCommand(command="dev", description="لوحة المطورين (للفريق فقط)"),
            BotCommand(command="contests", description="المسابقات"),
        ])
    except TelegramNetworkError as error:
        logger.warning(
            "Could not sync Telegram's command menu because the network is unavailable; "
            "continuing startup and letting polling retry: %s",
            error,
        )


def build_dispatcher() -> Dispatcher:
    """نفس ترتيب الراوترات والوسطاء في التشغيل الفعلي (تستخدمه الاختبارات أيضاً)."""
    dp = Dispatcher()
    # R56: «مراقبة قروب» (لمطور البوت): يرسل لخاصه طلبات القروب المراقب — قبل كل شي وما يوقف شي
    dp.message.outer_middleware(WatchMiddleware())
    dp.callback_query.outer_middleware(WatchMiddleware())
    # R55: زينا ما تشتغل بالقروب إلا إذا كانت مشرفة — أول فحص قبل كل شي (حتى نايا والأغاني)
    dp.message.outer_middleware(AdminOnlyMiddleware())
    dp.edited_message.outer_middleware(AdminOnlyMiddleware())
    dp.callback_query.outer_middleware(AdminOnlyMiddleware())
    dp.message.outer_middleware(StatsMiddleware())               # R62: عدادات «إحصائيات زينا» (ما يوقف شي)
    # نايا (زينا الاجتماعية): أول فحص — يعد النشاط، ورسائل حساب نايا نفسها زينا يتجاهلها.
    dp.message.outer_middleware(SocialObserverMiddleware())
    # 🌐 الحظر/الكتم العام: المحظور عام ينحظر أول ما يكتب أو يدخل أي قروب
    dp.message.outer_middleware(GlobalSanctionsMiddleware())
    dp.chat_member.outer_middleware(GlobalSanctionsMiddleware())
    dp.message.outer_middleware(CommandTextMiddleware())
    # Apply command and content locks before handler filters, including to media.
    dp.message.outer_middleware(CommandLockMiddleware())
    # «منع كلمة + الكلمة»: banned words are deleted (also when edited in) unless exempt.
    dp.message.outer_middleware(BannedWordsMiddleware())
    dp.edited_message.outer_middleware(BannedWordsMiddleware())
    # التنظيف التلقائي/الذكي: يجدول الحذف فقط ولا يوقف بقية المعالجات.
    dp.message.outer_middleware(AutoCleanMiddleware())
    # آخر شي: الحماية اشتغلت، بعدها الممنوع من البوت ما ينفذ له شي، والقروب الممنوع تغادره
    dp.message.outer_middleware(DeveloperBlocksMiddleware())
    # Word reactions run after access/content guards but before feature routers can consume standalone words.
    dp.message.outer_middleware(WordReactionMiddleware())
    dp.callback_query.outer_middleware(DeveloperBlocksMiddleware())
    dp.my_chat_member.outer_middleware(DeveloperBlocksMiddleware())
    # R70: سالفة نايا — آخر ميدلوير؛ يكمل معها بس لو زينا سكتت عن الرسالة (ما يوقف شي)
    dp.message.outer_middleware(NayaConversationMiddleware())
    dp.my_chat_member.outer_middleware(AdminOnlyMiddleware())       # رفعوها/نزلوها ← تحدّث الحالة وتنبّه
    dp.edited_message.outer_middleware(AutoCleanMiddleware())
    # نايا أول راوتر عشان ترد بسرعة؛ ما يمسك إلا أوامرها والكلام الموجّه لها (يبدأ باسمها/رد عليها).
    # تسجيل المشتركين الجدد (/start بالخاص) ثم يكمل لباقي المعالجات
    # ⭐ مدفوعات مملكة زينا (VIP بنجوم تلجرام): أول راوتر — رسائل الدفع ما يمسكها غيره (يمسك بس فواتير zk1:)
    dp.include_router(kingdom_pay_router)
    dp.include_router(owner_notify_router)
    # 📣 الإذاعة و🔄 التحديث: لمالك البوت بس (غيره ما ينمسك)
    dp.include_router(broadcast_router)
    # 🌐 «حظر عام / كتم عام» (للمطور الثانوي ومالك البوت) — قبل «حظر» العادي عشان ما يفهم «عام» كيوزر
    dp.include_router(global_bans_router)
    dp.include_router(developer_blocks_router)       # قبل «منع كلمة <الكلمة>» (banned_words)
    dp.include_router(chat_watch_router)             # «مراقبة قروب» لمطور البوت
    dp.include_router(like_gifts_router)
    dp.include_router(updater_router)
    dp.include_router(gamehub_router)              # 🎮 ZEENA PLAY المرحلة 0: فحص الاستضافة والنفق (مطور البوت بالخاص)
    dp.include_router(gamehub_play_router)         # 🎮 ZEENA PLAY المرحلة 1: يحفظ البوت لروابط الدعوة وتنبيه بداية المباراة
    # «تغير يوزر المطور» (لمالك البوت بس) — مين يطلع بأمر «المطور»
    dp.include_router(developer_profile_router)
    dp.include_router(social_router)
    dp.include_router(welcome_router)
    # اسم قائمة المفضلة الجديدة لازم يوصل قبل ردود القروب والذكاء
    dp.include_router(music_fav_name_router)
    dp.include_router(competition_hub_router)
    dp.include_router(contest_join_router)
    dp.include_router(roulette_refs_router)
    # Private whisper input must be evaluated before the contest text wizard.
    dp.include_router(whispers_router)
    dp.include_router(banned_words_router)
    dp.include_router(auto_clean_router)
    # ⚽ نتائج الكرة: أوامرها محددة (تفعيل/تعطيل نتائج الكرة، دوريات الكرة، مباريات اليوم...)
    dp.include_router(football_router)
    # 📣 «نادهم/ناديهم»: نص مطابق بالضبط، فما يمسك غيره
    dp.include_router(call_all_router)
    # 🎮 R66 الألعاب الأونلاين: أوامرها مطابقة بالضبط، والنص بس من صاحب الدور بلعبة شغالة
    dp.include_router(online_games_router)
    dp.include_router(kingdom_router)              # 🏰 ZEENA KINGDOM: «المملكة» ← زر اللعبة (مشروع مستقل)
    # 🌐 «العاب اونلاين» = الألعاب الأونلاين الحقيقية (مملكة زينا + ZEENA PLAY) — نص مطابق بالضبط
    dp.include_router(online_hub_router)
    # 🎨 R80 «ارسم وخمن» (لعبة القروب بالمتصفح، ضمن قائمة «الالعاب») — أمر مطابق بالضبط
    dp.include_router(web_games_router)
    dp.include_router(group_controls_router)
    dp.include_router(contests_router)
    dp.include_router(member_replies_router)
    # «المالك» و«تغير يوزر المالك» — منفصلة عن «المطور»
    dp.include_router(group_owner_router)
    # 🎮 لعبة «احكام» (بالقروب) — قبل الألعاب عشان «أحكام» بالقروب تبدأ اللعبة؛ «نعم» بس من اللي بدأها
    dp.include_router(judgment_game_router)
    # 🪞 «شبيهي/شبيهتي» — صورة جاهزة فوراً (نص مطابق بالضبط)
    dp.include_router(lookalike_router)
    # «رده/رتبته/تفاعله/نقاطه…» بالرد أو اليوزر — الكلمة لحالها أو معها يوزر/آيدي بس
    dp.include_router(member_lookup_router)
    dp.include_router(developers_router)
    dp.include_router(developer_alerts_router)
    dp.include_router(rank_router)
    dp.include_router(media_router)
    dp.include_router(owner_router)
    dp.include_router(bank_router)
    dp.include_router(tops_router)
    dp.include_router(games_router)
    dp.include_router(ai_quiz_router)
    dp.include_router(polls_router)
    dp.include_router(community_router)
    # «انا ولد/انا بنت» قبل الذكاء العام عشان «زينا انا بنت» ما تروح للذكاء.
    dp.include_router(gender_router)
    dp.include_router(extra_router)
    dp.include_router(profile_router)
    dp.include_router(blur_router)
    # الموسيقى قبل الراوتر العام (core) لأن فيه معالج نصوص عام.
    dp.include_router(music_router)
    dp.include_router(core_router)
    # 📢 أوامر بالقناة: منشور القناة اللي هو أمر معروف يمشي كأنه رسالة من مالك القناة (غيره ما ينلمس)
    channel_bridge.DISPATCHER = dp
    dp.callback_query.outer_middleware(channel_bridge.ChannelCallbackMiddleware())
    dp.include_router(channel_bridge_router)
    return dp


async def _music_then_resume(bot):
    """يشغّل المساعد، وبعدها الأغاني اللي كانت شغالة قبل التحديث/الريستارت ترجع تكمل من حيث وقفت."""
    ok = await start_music(bot)
    if ok:
        try:
            await runtime_state.restore_music()
        except Exception:  # noqa: BLE001
            logger.exception("music resume failed")
    return ok


async def _social_then_resume(bot):
    ok = await start_social(bot)
    if ok:
        from zina.social.control import spawn_sweep

        spawn_sweep(bot)                               # نايا تطلع من القروبات اللي مافيها زينا
        try:
            await runtime_state.restore_naya_calls()
        except Exception:  # noqa: BLE001
            logger.exception("naya call resume failed")
    return ok


async def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN فارغ أو غير متاح. اضبطه في متغيرات التشغيل أو في ملف .env بجانب main.py."
        )
    await init_db()
    await init_contests_db()
    await init_competition_db()
    await init_auto_clean_db()
    await init_football_db()
    await init_broadcast_db()
    await seed_owner_likes()                         # إعجابات مطور البوت 10,000,000,000 (مرة وحدة)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(OutgoingPhotoBlurMiddleware())
    bot.session.middleware(ButtonColorMiddleware())   # كل الأزرار ملوّنة (اللوحات الملوّنة تبقى مثل ما هي)
    bot.session.middleware(ZeenaReactionTracker())    # R70: نايا تعرف إذا زينا ردت على الرسالة
    await restore_contest_timers(bot)
    dp = build_dispatcher()
    updater.DISPATCHER = dp
    dp.update.outer_middleware(updater.UpdateTracker())
    asyncio.create_task(giveaway_worker(bot))
    asyncio.create_task(competition_worker(bot))
    asyncio.create_task(auto_clean_worker(bot))
    asyncio.create_task(football_worker(bot), name="football-scores")
    asyncio.create_task(ai_memory_cleanup_worker())
    asyncio.create_task(group_reports.worker(bot), name="group-daily-report")
    command_sync_task = asyncio.create_task(
        _set_bot_commands(bot), name="telegram-command-sync"
    )
    # حساب مساعد الموسيقى يشتغل بالخلفية: لو فشل أو ناقص، زينا يكمل عادي بدون موسيقى.
    music_task = asyncio.create_task(_music_then_resume(bot), name="music-assistant")
    # حساب نايا مستقل عن المساعد؛ لو ناقص أو فشل، زينا والموسيقى يكملون عادي.
    social_task = asyncio.create_task(_social_then_resume(bot), name="zeena-social")
    # 💾 حالة التشغيل تنحفظ أول بأول — والإذاعات اللي ما خلصت ورسالة التحديث تكمل بعد الرجوع
    autosave_task = asyncio.create_task(runtime_state.autosave_worker(), name="runtime-state")
    asyncio.create_task(resume_jobs(bot), name="broadcast-resume")
    asyncio.create_task(updater.after_restart(bot), name="update-notice")
    from zina import web_server

    await web_server.start()                       # R76: صفحة زينا على منفذ الاستضافة (لو فشل تكمل عادي)
    logger.info("ZEENA is starting")
    from zina import ai_pool

    logger.info("🤖 الذكاء: %s", ai_pool.POOL.describe() if ai_pool.POOL.configured else "متوقف (ما فيه GROQ_API_KEY)")
    try:
        await _run_polling_with_retry(dp, bot)
    finally:
        runtime_state.freeze()          # نحفظ الأغاني ومكالمات نايا قبل ما يطلعون (عشان يرجعون يكملون)
        autosave_task.cancel()
        command_sync_task.cancel()
        await asyncio.gather(command_sync_task, return_exceptions=True)
        music_task.cancel()
        await asyncio.gather(music_task, return_exceptions=True)
        try:
            await stop_music()
        except Exception:  # noqa: BLE001
            logger.exception("music shutdown failed")
        social_task.cancel()
        await asyncio.gather(social_task, return_exceptions=True)
        try:
            await stop_social()
        except Exception:  # noqa: BLE001
            logger.exception("social shutdown failed")
        try:
            await web_server.stop()
        except Exception:  # noqa: BLE001
            logger.exception("web shutdown failed")
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        if updater.RESTART["requested"]:   # «تحديث البوت»: نفس العملية تبدأ من جديد بالكود الجديد
            updater.exec_self()
