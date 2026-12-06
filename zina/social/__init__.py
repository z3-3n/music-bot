"""ZEENA SOCIAL — الشخصية الاجتماعية «نايا».

ميزة تابعة لبوت زينا: التحكم كله من زينا (أوامر + لوحة)، ونايا حساب تلجرام مستقل
يتكلم داخل القروبات. مستقلة تماماً عن حساب مساعد الموسيقى.
"""
from __future__ import annotations

import asyncio
import logging

from zina.social import activity, db, memory, names, service, settings
from zina.social.commands import SOCIAL_COMMANDS, router
from zina.social.middleware import SocialObserverMiddleware

log = logging.getLogger("zina.social")
_TASKS: list[asyncio.Task] = []


async def start_social(bot) -> bool:
    """تشتغل بالخلفية؛ لو فشلت، زينا يكمل عادي بدون نايا."""
    try:
        await db.init()
        await settings.load()
        await names.load()
        _TASKS.append(asyncio.create_task(activity.worker(), name="social-activity"))
        _TASKS.append(asyncio.create_task(_prune_worker(), name="social-prune"))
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
    return ok


async def _prune_worker() -> None:
    """كل 6 ساعات: نمسح الذاكرة اللي عدّى عليها أسبوع."""
    while True:
        try:
            await memory.prune()
        except Exception:  # noqa: BLE001
            log.exception("🌸 تنظيف ذاكرة نايا فشل")
        await asyncio.sleep(6 * 3600)


async def stop_social() -> None:
    for task in _TASKS:
        task.cancel()
    await asyncio.gather(*_TASKS, return_exceptions=True)
    _TASKS.clear()
    try:
        await activity.flush()
    except Exception:  # noqa: BLE001
        log.debug("final flush", exc_info=True)
    await service.stop()


__all__ = ["router", "start_social", "stop_social", "SocialObserverMiddleware", "SOCIAL_COMMANDS"]
