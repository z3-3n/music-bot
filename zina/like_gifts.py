"""🖤 رصيد الإعجابات والإهداء (طلب المالك، الجولة 35).

الإعجابات = عدد اللي ضغطوا «🖤 إعجاب» على بطاقتك + رصيد إضافي (like_balance.bonus).
- مطور البوت (OWNER_IDS) يبدأ بـ 10,000,000,000 إعجاب (مرة وحدة؛ اللي يهديه ينخصم منه).
- «اهداء 100 اعجاب» بالرد (أو مع @يوزر/آيدي) ← تنخصم من إعجاباتك وتنضاف له. للكل، بحدود رصيدك.
- «اعجاباتي» تعرض عدد إعجاباتك.
"""
from __future__ import annotations

import html
import logging
import re

from aiogram import F, Router
from aiogram.types import Message

from zina.config import OWNER_IDS
from zina.db import all_rows, execute, one

router = Router(name="like_gifts")
logger = logging.getLogger(__name__)

OWNER_START = 10_000_000_000
MAX_GIFT = 10**12
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
GIFT_RE = re.compile(
    r"^\.?(?:اهداء|إهداء|اهدي|أهدي)\s+([0-9٠-٩۰-۹,،]+)\s*(?:اعجاب|إعجاب|اعجابات|إعجابات|لايك|لايكات)(?:\s+(.*))?$",
    re.DOTALL,
)
MINE_RE = re.compile(r"^\.?(?:اعجاباتي|إعجاباتي|لايكاتي)$")
TABLE = ("CREATE TABLE IF NOT EXISTS like_balance("
         "user_id INTEGER PRIMARY KEY, bonus INTEGER NOT NULL DEFAULT 0, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)")


def fmt(number: int) -> str:
    return f"{int(number):,}"


async def _likers(user_id: int) -> int:
    row = await one("SELECT COUNT(*) FROM profile_likes WHERE target_user_id=?", (user_id,))
    return int(row[0] if row else 0)


async def _bonus(user_id: int) -> int:
    try:
        row = await one("SELECT bonus FROM like_balance WHERE user_id=?", (user_id,))
    except Exception:  # noqa: BLE001 — الجدول ما انعمل بعد (قاعدة قديمة)
        return 0
    return int(row[0]) if row else 0


async def total_likes(user_id: int) -> int:
    return max(0, await _likers(user_id) + await _bonus(user_id))


async def _add_bonus(user_id: int, amount: int) -> None:
    await execute("INSERT INTO like_balance(user_id,bonus) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET "
                  "bonus=bonus+excluded.bonus, updated_at=CURRENT_TIMESTAMP", (user_id, amount))


async def seed_owner_likes() -> None:
    """مرة وحدة: إعجابات مطور البوت = 10,000,000,000 (ما ينعاد لو أهدى منها)."""
    await execute(TABLE)
    for owner_id in OWNER_IDS:
        if await one("SELECT 1 FROM like_balance WHERE user_id=?", (owner_id,)):
            continue
        await execute("INSERT INTO like_balance(user_id,bonus) VALUES(?,?)",
                      (owner_id, OWNER_START - await _likers(owner_id)))


async def top_rows(limit: int):
    try:
        return await all_rows(
            "SELECT u, SUM(c) s FROM (SELECT target_user_id u, COUNT(*) c FROM profile_likes GROUP BY target_user_id "
            "UNION ALL SELECT user_id u, bonus c FROM like_balance) GROUP BY u HAVING s>0 ORDER BY s DESC, u LIMIT ?",
            (limit,),
        )
    except Exception:  # noqa: BLE001
        return await all_rows("SELECT target_user_id,COUNT(*) c FROM profile_likes GROUP BY target_user_id "
                              "ORDER BY c DESC,target_user_id LIMIT ?", (limit,))


def _link(user) -> str:
    from zina.member_names import member_link

    return member_link(user.id, getattr(user, "full_name", None) or getattr(user, "first_name", None))


async def _gift_target(message: Message, rest: str):
    from aiogram.types import User

    from zina.member_targets import resolve_member_target

    target = await resolve_member_target(message)
    if target:
        return target
    rest = (rest or "").strip()
    match = re.fullmatch(r"@([A-Za-z][A-Za-z0-9_]{3,31})", rest)
    if match:
        row = await one("SELECT user_id, display_name FROM user_group_directory WHERE username=? COLLATE NOCASE "
                        "ORDER BY updated_at DESC LIMIT 1", (match.group(1),))
        if row:
            return User(id=int(row[0]), is_bot=False, first_name=row[1] or match.group(1), username=match.group(1))
    return None


@router.message(F.text.regexp(GIFT_RE))
async def gift_likes(message: Message):
    if not message.from_user:
        return
    match = GIFT_RE.match(message.text.strip())
    raw = re.sub(r"[,،]", "", match.group(1).translate(_DIGITS))
    amount = int(raw) if raw.isdigit() else 0
    if amount <= 0 or amount > MAX_GIFT:
        await message.reply("اكتب عدد صحيح، مثلاً: <code>اهداء 100 اعجاب</code> بالرد على الشخص.")
        return
    target = await _gift_target(message, match.group(2) or "")
    if not target:
        await message.reply("رد على رسالة الشخص اللي تبي تهديه: <code>اهداء 100 اعجاب</code>")
        return
    if target.id == message.from_user.id:
        await message.reply("ما ينفع تهدي نفسك 😹")
        return
    if getattr(target, "is_bot", False):
        await message.reply("البوتات ما تاخذ إعجابات 🙂")
        return
    await execute(TABLE)
    have = await total_likes(message.from_user.id)
    if have < amount:
        await message.reply(f"🖤 إعجاباتك {fmt(have)} بس، ما تكفي تهدي {fmt(amount)}.")
        return
    await _add_bonus(message.from_user.id, -amount)
    await _add_bonus(target.id, amount)
    after = await total_likes(target.id)
    await message.reply(
        f"🎁 {_link(message.from_user)} أهدى {_link(target)} <b>{fmt(amount)}</b> إعجاب 🖤\n"
        f"🖤 صارت إعجابات {html.escape(getattr(target, 'first_name', '') or 'العضو')}: <b>{fmt(after)}</b>"
    )


@router.message(F.text.regexp(MINE_RE))
async def my_likes(message: Message):
    if not message.from_user:
        return
    await message.reply(f"🖤 {_link(message.from_user)} إعجاباتك: <b>{fmt(await total_likes(message.from_user.id))}</b>\n"
                        "تقدر تهدي منها: <code>اهداء 100 اعجاب</code> بالرد على الشخص.")
