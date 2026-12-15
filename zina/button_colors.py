"""تلوين أزرار البوت كلها (طلب المالك، الجولة 34) — Bot API 9.4 «style».

الأقسام اللي لها ألوان مقصودة (الحماية، الميوزك، المفضلة، لوحة نايا، قائمة الأوامر) تحط ألوانها بنفسها،
وهالملف ما يلمسها: أي لوحة فيها زر واحد ملوّن تنرسل مثل ما هي.

اللوحات اللي ما فيها ولا لون (ألعاب، همس، مسابقات، توب …) تتلون هنا قبل الإرسال حسب معنى الزر:
  🔴 أحمر  = واقف/معطّل/مقفول، أو إغلاق/إلغاء/حذف/ايقاف
  🟢 أخضر  = شغال/مفعّل/مفتوح، أو ادخل/ابدأ/تشغيل/تأكيد
  🔵 أزرق  = الباقي (تنقّل، اختيارات)
"""
from __future__ import annotations

import logging

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger(__name__)

GREEN, RED, BLUE = "success", "danger", "primary"

_STATE_OFF = ("معطّل", "معطل", "مقفول", "موقف", "واقف", "🔴")
_STATE_ON = ("مفعّل", "مفعل", "مفتوح", "شغال", "شغّال", "🟢")
_DANGER = ("❌", "🗑", "⛔", "🚫", "✖", "إغلاق", "اغلاق", "إلغاء", "الغاء", "حذف", "مسح", "ايقاف", "إيقاف",
           "رفض", "انسحاب", "خروج", "طرد", "حظر")
_SUCCESS = ("✅", "▶", "➕", "🎮", "ادخل", "دخول", "انضم", "اشترك", "موافق", "ايوه", "أيوه", "ابدأ", "ابدا",
            "تشغيل", "تأكيد", "تاكيد", "قبول", "صوّت", "صوت")


def guess_style(text: str) -> str:
    text = text or ""
    for words, style in ((_STATE_OFF, RED), (_STATE_ON, GREEN), (_DANGER, RED), (_SUCCESS, GREEN)):
        if any(word in text for word in words):
            return style
    return BLUE


def _has_style(button: InlineKeyboardButton) -> bool:
    return bool(getattr(button, "style", None))


def colorize_markup(markup: InlineKeyboardMarkup) -> InlineKeyboardMarkup:
    """يرجّع نفس اللوحة لو فيها ألوان؛ وإلا نسخة ملوّنة."""
    rows = markup.inline_keyboard or []
    if not rows or any(_has_style(button) for row in rows for button in row):
        return markup
    return InlineKeyboardMarkup(inline_keyboard=[
        [button.model_copy(update={"style": guess_style(button.text)}) for button in row] for row in rows
    ])


class ButtonColorMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        markup = getattr(method, "reply_markup", None)
        if isinstance(markup, InlineKeyboardMarkup):
            try:
                colored = colorize_markup(markup)
                if colored is not markup:
                    method = method.model_copy(update={"reply_markup": colored})
            except Exception:  # noqa: BLE001 — التلوين تجميلي، ما يوقف أي رسالة
                log.debug("button colors skipped", exc_info=True)
        return await make_request(bot, method)
