"""🌐 «العاب اونلاين» — قائمة الألعاب الأونلاين الحقيقية (تنفتح داخل تلجرام كـMini App):

• 🏰 مملكة زينا (zina/kingdom)        • 🎮 ZEENA PLAY (zina/gamehub/play): كونكت فور، سكوير، XO ضد لاعب ثاني.

«ارسم وخمن» مو هنا: تنلعب بالقروب مع الكل ← صارت ضمن قائمة «الالعاب» (games.py) وأمرها نفسه («ارسم وخمن»).
أزرار Mini App تشتغل بالخاص بس (شرط تلجرام) ← بالقروب زر يفتح خاص زينا (start=zgames) وهناك أزرار الألعاب.
"""
from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

router = Router(name="online_hub")

MENU_COMMANDS = ("العاب اونلاين", "العاب أونلاين", "الالعاب الاونلاين", "الألعاب الأونلاين")
START_PAYLOAD = "zgames"
_CMD = re.compile(r"^\.?(" + "|".join(re.escape(c) for c in sorted(MENU_COMMANDS, key=len, reverse=True)) + r")$")
DOWN = "⚠️ الألعاب الأونلاين متوقفة الحين (سيرفر الألعاب مو شغال) — جرّب بعد شوي."


def _play_games() -> list:
    from zina.gamehub.play.games import GAMES

    return list(GAMES.values())


def menu_text(private: bool) -> str:
    lines = ["🌐 <b>الألعاب الأونلاين</b>",
             "تنفتح داخل تلجرام (بخاص زينا) وتلعبها من جوالك:",
             "",
             "🏰 <b>مملكة زينا</b> — ابنِ قريتك، درّب جيشك، وهاجم ممالك اللاعبين الثانيين.",
             "",
             "🎮 <b>ZEENA PLAY</b> — تحدّى لاعب ثاني:"]
    lines += [f"• {g.emoji} {g.title} — {g.blurb}" for g in _play_games()]
    lines += ["", "👇 اضغط الزر تحت" if private else "👇 الألعاب تنفتح بالخاص — اضغط الزر تحت",
              "", "🎨 تبون لعبة للقروب كله؟ اكتبوا <code>ارسم وخمن</code> (موجودة بقائمة <code>الالعاب</code>)."]
    return "\n".join(lines)


def private_markup() -> InlineKeyboardMarkup | None:
    from zina.gamehub.play.router import play_button
    from zina.kingdom.router import kingdom_button

    rows = [[b] for b in (kingdom_button(), play_button()) if b is not None]   # كل زر بسطر
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def send_private(message: Message) -> None:
    """بالخاص: أزرار Mini App مباشرة (أو تنبيه لو السيرفر طافي)."""
    markup = private_markup()
    if markup is None:
        await message.answer(DOWN)
        return
    await message.answer(menu_text(True), reply_markup=markup)


async def _games_on(chat) -> bool:
    if chat.type == "private":
        return True
    from zina.group_controls import is_feature_enabled

    return await is_feature_enabled(chat.id, "games_enabled")


@router.message(F.text.regexp(_CMD))
async def online_menu_command(message: Message) -> None:
    if not message.from_user:
        return
    if message.chat.type == "private":
        await send_private(message)
        return
    if not await _games_on(message.chat):
        await message.reply("الألعاب متوقفة بهذا القروب.")
        return
    from zina.gamehub.play.links import bot_username

    username = await bot_username()
    if not username and getattr(message, "bot", None) is not None:
        try:
            username = (await message.bot.me()).username or ""
        except Exception:  # noqa: BLE001 — النت/تلجرام ← بدون زر
            username = ""
    if not username:
        await message.reply(menu_text(False) + "\n\nاكتب «العاب اونلاين» بخاص زينا 🔒")
        return
    markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="🌐 افتح الألعاب الأونلاين", url=f"https://t.me/{username}?start={START_PAYLOAD}")]])
    await message.reply(menu_text(False), reply_markup=markup)
