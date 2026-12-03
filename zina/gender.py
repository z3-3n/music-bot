"""جنس العضو عشان الذكاء يخاطبه بصيغته.

- العضو يحدد بنفسه: «انا ولد» / «انا بنت» (وينحفظ لكل حساباته بكل القروبات).
- «جنسي» يعرض المسجّل، و«مسح جنسي» يرجّعه للتخمين.
- إذا ما حدد: الذكاء يخمّن من اسمه، وإذا الاسم مو واضح يستخدم صيغة محايدة.
الأوامر لازم تكون الرسالة كاملة (مو جزء من كلام)، عشان ما تتسجل بالغلط.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time

from aiogram import F, Router
from aiogram.types import Message

from zina.db import execute, one

logger = logging.getLogger(__name__)
router = Router(name="gender")

MALE_WORDS = ("ولد", "رجل", "رجال", "شاب", "ذكر")
FEMALE_WORDS = ("بنت", "انثى", "أنثى", "بنيه", "بنية")
_LEAD = r"^\s*(?:يا\s+)?(?:زينا[\s,،:]+)?[.!/]?\s*"
SET_PATTERN = re.compile(
    _LEAD + r"(?:انا|أنا)\s+(" + "|".join(MALE_WORDS + FEMALE_WORDS) + r")\s*[.!]*\s*$"
)
SHOW_PATTERN = re.compile(_LEAD + r"جنسي\s*[؟?]*\s*$")
RESET_PATTERN = re.compile(_LEAD + r"(?:مسح|حذف)\s+جنسي\s*$")


def parse_gender_word(word: str) -> str:
    return "f" if word in FEMALE_WORDS else "m"


async def get_gender(user_id: int) -> str | None:
    try:
        row = await one("SELECT gender FROM member_gender WHERE user_id=?", (user_id,))
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error).lower():
            raise
        return None
    return row[0] if row else None


async def set_gender(user_id: int, gender: str | None) -> None:
    if gender is None:
        await execute("DELETE FROM member_gender WHERE user_id=?", (user_id,))
        return
    await execute(
        "INSERT INTO member_gender(user_id,gender,updated_at) VALUES(?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET gender=excluded.gender,updated_at=excluded.updated_at",
        (user_id, gender, time.time()),
    )


def _clean_name(user) -> str:
    name = " ".join(str(getattr(user, "full_name", "") or getattr(user, "first_name", "") or "").split())
    return name.replace("«", "").replace("»", "")[:64]


async def gender_note(user) -> str:
    """تعليمات للذكاء عن صيغة مخاطبة العضو. ما ترمي أخطاء أبداً."""
    if not user:
        return ""
    try:
        gender = await get_gender(user.id)
    except Exception:  # noqa: BLE001
        logger.exception("gender lookup failed")
        gender = None
    if gender == "m":
        return "العضو الذي تتحدث معه ذكر (حدّد ذلك بنفسه)؛ خاطبه بصيغة المذكر."
    if gender == "f":
        return "العضو الذي تتحدث معه أنثى (حدّدت ذلك بنفسها)؛ خاطبها بصيغة المؤنث."
    name = _clean_name(user)
    return (
        f"اسم العضو في تيليجرام: «{name or 'غير معروف'}». إذا كان الاسم يدل بوضوح على ذكر أو أنثى "
        "فخاطبه بالصيغة المناسبة، وإذا لم يكن واضحاً (لقب أو رموز أو اسم مشترك) فاستخدم صيغة محايدة "
        "لا تفترض الجنس. لا تسأل عن جنسه ولا تذكر أنك خمّنت."
    )


GENDER_NAMES = {"m": "ولد", "f": "بنت"}
HOW_TO = "حدده بكتابة: <code>انا ولد</code> أو <code>انا بنت</code>"


@router.message(F.text.regexp(SET_PATTERN))
async def set_gender_command(message: Message):
    if not message.from_user or message.from_user.is_bot:
        return
    word = SET_PATTERN.match(message.text).group(1)
    gender = parse_gender_word(word)
    await set_gender(message.from_user.id, gender)
    if gender == "f":
        await message.reply("تمام ✅ سجّلتك <b>بنت</b>، ومن الحين بكلمك بصيغة المؤنث.")
    else:
        await message.reply("تمام ✅ سجّلتك <b>ولد</b>، ومن الحين بكلمك بصيغة المذكر.")


@router.message(F.text.regexp(SHOW_PATTERN))
async def show_gender_command(message: Message):
    if not message.from_user or message.from_user.is_bot:
        return
    gender = await get_gender(message.from_user.id)
    if gender:
        await message.reply(
            f"مسجّل عندي إنك <b>{GENDER_NAMES[gender]}</b>.\n"
            "تقدر تغيّره بـ <code>انا ولد</code> أو <code>انا بنت</code>، أو تمسحه بـ <code>مسح جنسي</code>."
        )
    else:
        await message.reply(f"ما حددت جنسك، فأنا أخمّن من اسمك.\n{HOW_TO}")


@router.message(F.text.regexp(RESET_PATTERN))
async def reset_gender_command(message: Message):
    if not message.from_user or message.from_user.is_bot:
        return
    await set_gender(message.from_user.id, None)
    await message.reply(f"🗑 مسحت جنسك المسجّل، وبرجع أخمّن من اسمك.\n{HOW_TO}")
