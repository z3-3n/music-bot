"""أوامر «نجوم القروب 🏆» و«تقرير نايا 📊» (مطابقة كاملة، بالقروبات اللي نايا مفعّلة فيها بس)."""
from __future__ import annotations

import time

from aiogram import Router
from aiogram.types import Message

from zina.social import config, control, report, stars
from zina.social.events.router import EventCommand

router = Router(name="zeena_social_stars")

WEEK_COMMANDS = ("نجوم القروب", "نجوم الاسبوع", "نجوم الأسبوع")
MONTH_COMMANDS = ("نجوم الشهر",)
MINE_COMMANDS = ("نجومي", "اوسمتي", "أوسمتي")
REPORT_ON_COMMANDS = ("تفعيل تقرير نايا",)
REPORT_OFF_COMMANDS = ("تعطيل تقرير نايا",)
REPORT_NOW_COMMANDS = ("تقرير نايا",)
STARS_COMMANDS = (*WEEK_COMMANDS, *MONTH_COMMANDS, *MINE_COMMANDS, *REPORT_ON_COMMANDS, *REPORT_OFF_COMMANDS,
                  *REPORT_NOW_COMMANDS)
BOARD_COOLDOWN = 30
MINE_COOLDOWN = 10
_LAST: dict[tuple, float] = {}


def _cool(key: tuple, seconds: float) -> bool:
    now = time.monotonic()
    if now - _LAST.get(key, float("-inf")) < seconds:
        return False
    _LAST[key] = now
    return True


async def _controller(message: Message) -> bool:
    if message.from_user and await control.can_control(message.bot, message.chat.id, message.from_user.id):
        return True
    await message.reply(f"📊 تقرير {config.name()} لصاحب القروب والأساسي وما فوق.")
    return False


async def _open_private_hint(message: Message) -> str:
    try:
        me = await message.bot.me()
        link = f"\nhttps://t.me/{me.username}" if me.username else ""
    except Exception:  # noqa: BLE001
        link = ""
    return ("ما قدرت أرسل لك بالخاص 🙈 افتح خاص البوت واضغط «Start» (يعني: ابدأ)، "
            f"وبعدين اكتب الأمر هنا مرة ثانية.{link}")


@router.message(EventCommand(WEEK_COMMANDS))
async def week_board(message: Message):
    if _cool((message.chat.id, "week"), BOARD_COOLDOWN):
        await message.reply(await stars.board_text(message.chat.id, "week"))


@router.message(EventCommand(MONTH_COMMANDS))
async def month_board(message: Message):
    if _cool((message.chat.id, "month"), BOARD_COOLDOWN):
        await message.reply(await stars.board_text(message.chat.id, "month"))


@router.message(EventCommand(MINE_COMMANDS))
async def mine(message: Message):
    if message.from_user and _cool((message.chat.id, message.from_user.id, "mine"), MINE_COOLDOWN):
        await message.reply(await stars.mine_text(message.chat.id, message.from_user))


@router.message(EventCommand(REPORT_ON_COMMANDS))
async def report_on(message: Message):
    if not await _controller(message):
        return
    title = message.chat.title or "القروب"
    ok = await report.send_private(
        message.from_user.id,
        f"✅ اشتركت بتقرير {config.name()} لقروب «{title}».\n"
        "بيوصلك هنا كل سبت الصبح: أرقام التفاعل مقارنة بالأسبوع اللي قبله (بدون نص رسائل ولا أرقام أحد).\n"
        "تبيه دحين؟ اكتب «تقرير نايا» بالقروب.",
    )
    if not ok:
        await message.reply(await _open_private_hint(message))
        return
    await report.subscribe(message.chat.id, message.from_user.id)
    await message.reply("✅ تم — التقرير الأسبوعي بيوصلك بالخاص كل سبت الصبح 📊")


@router.message(EventCommand(REPORT_OFF_COMMANDS))
async def report_off(message: Message):
    if not await _controller(message):
        return
    if await report.unsubscribe(message.chat.id, message.from_user.id):
        await message.reply("❌ تم إيقاف التقرير الأسبوعي لك.")
    else:
        await message.reply("أنت أصلاً مو مشترك بالتقرير 🥱")


@router.message(EventCommand(REPORT_NOW_COMMANDS))
async def report_now(message: Message):
    if not await _controller(message):
        return
    if not report.allowed(message.chat.id, message.from_user.id):
        await message.reply("أرسلته لك قبل شوي — جرب بعد 10 دقايق 🙏")
        return
    text = await report.build_recent(message.chat.id)
    if await report.send_private(message.from_user.id, text):
        await message.reply("📊 أرسلت لك التقرير بالخاص.")
    else:
        report._LAST.pop((message.chat.id, message.from_user.id), None)
        await message.reply(await _open_private_hint(message))
