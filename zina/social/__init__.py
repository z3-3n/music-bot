"""ZEENA SOCIAL — الشخصية الاجتماعية «نايا».

ميزة تابعة لبوت زينا: التحكم كله من زينا (أوامر + لوحة)، ونايا حساب تلجرام مستقل
يتكلم داخل القروبات. مستقلة تماماً عن حساب مساعد الموسيقى.
"""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram import Router

from zina.social import activity, db, group_memory, initiative, memory, names, service, settings, stars
from zina.social.commands import SOCIAL_COMMANDS
from zina.social.commands import router as commands_router
from zina.social.events import core as events_core
from zina.social.events.router import EVENT_COMMANDS
from zina.social.events.router import router as events_router
from zina.social.middleware import SocialObserverMiddleware
from zina.social.stars_commands import STARS_COMMANDS
from zina.social.stars_commands import router as stars_router

# راوتر نايا: الفعاليات أول (أوامرها بالضبط + أزرار nev:)، بعدها أوامر نايا والكلام الموجّه لها
router = Router(name="zeena_social_root")
router.include_router(events_router)
router.include_router(stars_router)
router.include_router(commands_router)

log = logging.getLogger("zina.social")
_TASKS: list[asyncio.Task] = []
EVENTS_KEEP_DAYS = 100               # نتايج الفعاليات ونقاطها (تكفي للنجوم الشهرية + مقارنة بالشهر اللي قبله)


async def start_social(bot) -> bool:
    """تشتغل بالخلفية؛ لو فشلت، زينا يكمل عادي بدون نايا."""
    try:
        await db.init()
        await settings.load()
        await names.load()
        activity.STARTED["at"] = time.time()       # ما تفتح سالفة أول ما تشتغل (ما نعرف آخر رسالة قبل التشغيل)
        _TASKS.append(asyncio.create_task(activity.worker(), name="social-activity"))
        _TASKS.append(asyncio.create_task(_prune_worker(), name="social-prune"))
        _TASKS.append(asyncio.create_task(initiative.worker(), name="social-initiative"))
        _TASKS.append(asyncio.create_task(group_memory.worker(), name="social-group-memory"))
        _TASKS.append(asyncio.create_task(stars.worker(), name="social-stars"))
    except Exception:  # noqa: BLE001
        log.exception("🌸 قاعدة بيانات نايا ما اشتغلت")
        return False
    ok = await service.start(bot)
    if ok and settings.ENABLED:
        for chat_id in list(settings.ENABLED):
            try:
                await service.ensure_member(chat_id)
            except Exception as exc:  # noqa: BLE001
                log.info("🌸 نايا ما قدرت تتأكد من قروب %s: %s", chat_id, exc)
    if ok:
        try:
            from zina.social import voice_call

            voice_call.start()                           # مراقبة سب المكالمات (صارت على حسابها)
        except Exception:  # noqa: BLE001
            log.exception("🎙 مراقبة مكالمات نايا ما اشتغلت")
        try:
            from zina.social.events import song

            song.schedule_warmup()                       # R79: مقاطع «اكتشف الأغنية» تتجهز بالخلفية
        except Exception:  # noqa: BLE001
            log.exception("🎵 تجهيز مقاطع الأغاني ما اشتغل")
    return ok


async def _prune_worker() -> None:
    """كل 6 ساعات: نمسح الذاكرة اللي عدّى عليها أسبوع، وسجل السوالف اللي عدّى عليه أسبوعين."""
    while True:
        try:
            await memory.prune()
            await db.execute("DELETE FROM social_initiatives WHERE at < strftime('%s','now') - ?",
                             (initiative.KEEP_DAYS * 86400,))
            await db.execute("DELETE FROM social_events WHERE started_at < strftime('%s','now') - ?",
                             (EVENTS_KEEP_DAYS * 86400,))
            await db.execute("DELETE FROM social_event_points WHERE at < strftime('%s','now') - ?",
                             (EVENTS_KEEP_DAYS * 86400,))
            await db.execute("DELETE FROM social_member_days WHERE day < ?",
                             (stars.local_day() - stars.KEEP_DAYS,))
        except Exception:  # noqa: BLE001
            log.exception("🌸 تنظيف ذاكرة نايا فشل")
        await asyncio.sleep(6 * 3600)


async def stop_social() -> None:
    events_core.cancel_all()
    for task in _TASKS:
        task.cancel()
    await asyncio.gather(*_TASKS, return_exceptions=True)
    _TASKS.clear()
    try:
        await activity.flush()
        await stars.flush()
    except Exception:  # noqa: BLE001
        log.debug("final flush", exc_info=True)
    try:
        from zina.social import voice_call

        await voice_call.stop_all()                      # تطلع من أي مكالمة قبل ما يطفى حسابها
    except Exception:  # noqa: BLE001
        log.debug("naya calls stop", exc_info=True)
    await service.stop()


__all__ = ["router", "start_social", "stop_social", "SocialObserverMiddleware", "SOCIAL_COMMANDS", "EVENT_COMMANDS",
           "STARS_COMMANDS"]
