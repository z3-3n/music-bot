"""دخول مملكة زينا من البوت.

• بالخاص: «المملكة» / «مملكتي» / «مملكة زينا» … ← زر Mini App يفتح اللعبة.
• بالقروب: نفس الأوامر ← زر رابط للخاص (أزرار Mini App ما تشتغل بالقروبات — شرط تلجرام).
• رابط ‎t.me/البوت?start=zk‎ ← نفس زر الخاص (ينادى من competition_hub).
• للمطوّر الأساسي بالخاص: «نسخة المملكة القديمة» ← حالة نسخة بيانات المملكة القديمة (ويسويها لو ما انسوت).
• أول ما يشتغل البوت: نسخة المملكة القديمة بالخلفية (مرة وحدة؛ لو فيه نسخة متحقق منها ما يعيد).
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import F, Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from zina.gamehub.play import links
from zina.kingdom import legacy_backup

log = logging.getLogger("zina.kingdom.router")
router = Router(name="kingdom")

COMMANDS = ("المملكة", "المملكه", "مملكتي", "زينا كينجدم", "مملكة زينا", "مملكه زينا")
BACKUP_COMMANDS = ("نسخة المملكة القديمة", "نسخه المملكه القديمه", "نسخة المملكه القديمه")
START_PAYLOAD = "zk"
BUTTON_TEXT = "🏰 مملكة زينا"
INTRO = ("🏰 <b>مملكة زينا</b> • ZEENA KINGDOM\n"
         "ابنِ قريتك، اجمع الذهب والإكسير، طوّر قلعتك ومبانيك — والمملكة تشتغل حتى وأنت طالع.")
DOWN_TEXT = "⚠️ مملكة زينا متوقفة الحين (سيرفر الألعاب واقف) — جرّب بعد شوي."
RUN: dict = {}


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


def _norm(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip(".").split())


def _is_command(text: str | None) -> bool:
    return bool(text) and _norm(text) in COMMANDS


def _is_backup_command(text: str | None) -> bool:
    return bool(text) and _norm(text) in BACKUP_COMMANDS


@router.message(F.text.func(_is_backup_command))
async def backup_status(message: Message) -> None:
    from zina.config import OWNER_IDS

    if message.from_user is None or message.from_user.id not in OWNER_IDS:
        await message.reply("هذا الأمر لمطور البوت الأساسي بس.")
        return
    if message.chat.type != "private":
        await message.reply("أوامر المملكة الإدارية بخاص زينا بس 🔒")
        return
    from zina.kingdom.service import KINGDOM

    info = await asyncio.to_thread(legacy_backup.run, KINGDOM.legacy_dir)      # (نفس مجلد اللعبة)
    await message.answer("\n".join(legacy_backup.summary_lines(info)))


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


@router.startup()
async def _backup_on_startup(**_kwargs) -> None:
    if RUN.get("started"):
        return
    RUN["started"] = True

    async def runner():
        try:
            from zina.kingdom.service import KINGDOM

            await KINGDOM.ensure_backup()
        except Exception:  # noqa: BLE001
            log.exception("نسخة المملكة القديمة عند التشغيل")

    RUN["task"] = asyncio.create_task(runner(), name="kingdom-legacy-backup")
