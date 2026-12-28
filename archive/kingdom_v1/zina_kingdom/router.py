"""دخول ZEENA KINGDOM من البوت.

• بالخاص: «المملكة» / «مملكتي» / «زينا كينجدم» ← زر Mini App يفتح اللعبة.
• بالقروب: نفس الأوامر ← زر رابط للخاص (أزرار Mini App ما تشتغل بالقروبات — شرط تلجرام).
• رابط ‎t.me/البوت?start=zk‎ ← نفس زر الخاص (ينادى من competition_hub).
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from zina.gamehub.play import links

router = Router(name="kingdom")

COMMANDS = ("المملكة", "المملكه", "مملكتي", "زينا كينجدم")
START_PAYLOAD = "zk"
BUTTON_TEXT = "🏰 ZEENA KINGDOM"
INTRO = ("🏰 <b>ZEENA KINGDOM</b>\n"
         "ابنِ مملكتك، طوّرها، وكوّن تحالفات وتنافس الممالك في عالم ما يوقف — مملكتك تكمل حتى وأنت طالع.")
DOWN_TEXT = "⚠️ ZEENA KINGDOM متوقفة الحين (سيرفر الألعاب واقف) — جرّب بعد شوي."


def kingdom_url() -> str:
    base = links.public_url()
    return f"{base}/zk/" if base else ""


def kingdom_button() -> InlineKeyboardButton | None:
    url = kingdom_url()
    return InlineKeyboardButton(text=BUTTON_TEXT, web_app=WebAppInfo(url=url)) if url else None


async def send_entry(message: Message) -> None:
    button = kingdom_button()
    if button is None:
        await message.answer(DOWN_TEXT)
        return
    await message.answer(INTRO, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]))


def _is_command(text: str | None) -> bool:
    return bool(text) and text.strip().lstrip(".").strip() in COMMANDS


@router.message(F.text.func(_is_command))
async def open_kingdom(message: Message) -> None:
    if message.chat.type == "private":
        await send_entry(message)
        return
    username = await links.bot_username()
    if not username:
        await message.reply(DOWN_TEXT)
        return
    markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=BUTTON_TEXT, url=f"https://t.me/{username}?start={START_PAYLOAD}")]])
    await message.reply(INTRO + "\n\nاللعبة تنفتح بالخاص 👇", reply_markup=markup)
