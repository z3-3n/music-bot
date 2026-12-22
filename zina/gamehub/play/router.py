"""ربط ZEENA PLAY بتلجرام (بالخاص بس — أزرار Mini App ما تشتغل بالقروبات، شرط من تلجرام):

• زر «🎮 ألعاب أونلاين» برسالة /start بالخاص (play_button) — يطلع بس لما سيرفر الألعاب والنفق شغالين.
• رابط الدعوة t.me/البوت?start=zp_الكود ← زينا ترد بزر «▶️ ادخل الغرفة» يفتح الغرفة مباشرة.
• الخصم دخل وصاحب الغرفة مو فاتح اللعبة ← رسالة له بالخاص مع زر يرجعه للمباراة.
"""
from __future__ import annotations

import html
import logging
import re

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from zina.gamehub.play import links
from zina.gamehub.play.games import GAMES
from zina.gamehub.play.rooms import ACTIVE, CODE_ALPHABET, CODE_LEN, HUB

log = logging.getLogger("zina.gamehub.play.router")
router = Router(name="gamehub_play")

BUTTON_TEXT = "🎮 ألعاب أونلاين"
START_RE = re.compile(rf"{links.START_PREFIX}([{CODE_ALPHABET}]{{{CODE_LEN}}})")
DOWN_TEXT = "⚠️ ألعاب ZEENA PLAY متوقفة الحين — جرّب بعد شوي."


def play_button() -> InlineKeyboardButton | None:
    url = links.play_url()
    return InlineKeyboardButton(text=BUTTON_TEXT, web_app=WebAppInfo(url=url)) if url and HUB.running else None


def _markup(text: str, url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, web_app=WebAppInfo(url=url))]])


@router.startup()
async def _remember_bot(bot: Bot, **_kwargs) -> None:
    links.BOT["bot"] = bot
    await links.bot_username()


async def handle_join_start(message: Message, payload: str) -> None:
    """رابط الدعوة t.me/البوت?start=zp_الكود — ينادى من /start بالخاص (competition_hub يوزّع الروابط
    بعد ما يسجّل اللاعب كمشترك بالبوت، نفس روابط «ارسم وخمن» و«الحكم»)."""
    match = START_RE.fullmatch(payload.strip())
    if match is None:
        await message.answer("⚠️ رابط الدعوة غير صحيح.")
        return
    code = match.group(1)
    url = links.play_url(code)
    if not url or not HUB.running:
        await message.answer(DOWN_TEXT)
        return
    room = HUB.rooms.get(code)
    if room is None or room["status"] not in ACTIVE:
        await message.answer("⌛ هالغرفة خلصت أو انلغت.\nسوّ غرفة جديدة من «🎮 ألعاب أونلاين».",
                             reply_markup=_markup(BUTTON_TEXT, links.play_url()))
        return
    game = GAMES[room["game"]]
    host = html.escape(room["players"][0]["name"])
    mine = message.from_user and HUB.seat_of(room, message.from_user.id) is not None
    if room["status"] == "playing" and not mine:
        await message.answer(f"{game.emoji} هالغرفة بدأت مباراتها وما فيها مكان.")
        return
    await message.answer(
        f"{game.emoji} <b>دعوة {game.title}</b>\nمن: {host}\nكود الغرفة: <code>{code}</code>",
        reply_markup=_markup("▶️ ادخل الغرفة", url))


async def notify_started(room: dict, offline: list[int]) -> None:
    """المباراة بدأت وواحد من اللاعبين مو فاتح اللعبة (عادةً صاحب الغرفة بعد ما أرسل الدعوة)."""
    bot = links.BOT.get("bot")
    url = links.play_url(room["code"])
    if bot is None or not url:
        return
    game = GAMES[room["game"]]
    for uid in offline:
        others = [p["name"] for p in room["players"] if p["id"] != uid]
        other = "، ".join(others[:3]) + ("…" if len(others) > 3 else "") if others else "خصمك"
        try:
            await bot.send_message(
                uid, f"{game.emoji} <b>{html.escape(other)}</b> دخل غرفتك — مباراة {game.title} بدأت!\n"
                     "ارجع خلال دقيقتين وإلا تنحسب انسحاب.", reply_markup=_markup("▶️ ارجع للمباراة", url))
        except TelegramAPIError:
            log.info("ZEENA PLAY: ما قدرنا ننبه اللاعب %s", uid)
