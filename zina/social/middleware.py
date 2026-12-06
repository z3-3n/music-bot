"""أول فحص لكل رسالة توصل زينا (مسجّل قبل بقية الفحوصات).

1. رسائل حساب نايا نفسها: زينا يتجاهلها تماماً — ما يرد عليها ولا يطبق عليها الحماية
   ولا يحسبها بالإحصائيات و«توب» (عشان ما تصير دوامة ردود بين زينا ونايا).
2. باقي الرسائل: نعد النشاط (أرقام بس)، ونعرف إذا أحد تفاعل مع سالفة فتحتها نايا،
   ونكمل لزينا عادي بدون أي تغيير.
أي خطأ هنا يتجاهل وتكمل الرسالة طبيعي.
"""
from __future__ import annotations

import logging

from aiogram import BaseMiddleware
from aiogram.types import Message

from zina.social import activity, context, initiative, names, service, settings

log = logging.getLogger("zina.social")


class SocialObserverMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        try:
            if isinstance(event, Message):
                user = event.from_user
                if user is not None and service.ME_ID and user.id == service.ME_ID:
                    return None
                activity.observe(event, naya_id=service.ME_ID)
                initiative.note_human(event)                     # كتبوا بعد سالفتها؟
                if (event.chat.type in {"group", "supergroup"} and settings.is_enabled_cached(event.chat.id)
                        and not (event.text or "").lstrip().startswith(("/", "."))):
                    await names.learn_from_message(event)        # «اسمي ...» ← تحفظه (قبل السياق)
                    context.add_message(event, naya_id=service.ME_ID)
        except Exception:  # noqa: BLE001
            log.debug("social observer", exc_info=True)
        return await handler(event, data)
