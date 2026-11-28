import html
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import aiosqlite
from aiogram import F, Router
from aiogram.types import Message

from zina.db import _connect, all_rows, one
from zina.member_names import linked_member_names
from zina.roles import can_manage_group

router = Router()
MAX_POINTS = 1_000_000
DAILY_REWARD = 10


async def apply_points_in_transaction(db, chat_id: int, user_id: int, delta: int,
                                       reason: str, tx_key: str) -> bool:
    """Apply one idempotent balance movement inside the caller's transaction."""
    if not delta:
        return False
    cur = await db.execute(
        "INSERT OR IGNORE INTO points_ledger(chat_id,user_id,delta,reason,tx_key) "
        "VALUES(?,?,?,?,?)",
        (chat_id, user_id, delta, reason, tx_key),
    )
    if cur.rowcount != 1:
        return False
    if delta < 0:
        cur = await db.execute(
            "SELECT points FROM points WHERE chat_id=0 AND user_id=?",
            (user_id,),
        )
        row = await cur.fetchone()
        if not row or int(row[0]) < abs(delta):
            raise ValueError("الرصيد غير كافٍ.")
    await db.execute(
        "INSERT INTO points(chat_id,user_id,points) VALUES(0,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET points=points+excluded.points",
        (user_id, delta),
    )
    return True


async def transfer_points_in_transaction(db, chat_id: int, sender_id: int,
                                         receiver_id: int, amount: int,
                                         tx_key: str) -> bool:
    if amount <= 0 or amount > MAX_POINTS:
        raise ValueError(f"المبلغ يجب أن يكون بين 1 و{MAX_POINTS:,} نقطة.")
    if sender_id == receiver_id:
        raise ValueError("لا يمكنك تحويل النقاط إلى نفسك.")
    cur = await db.execute("SELECT 1 FROM points_ledger WHERE tx_key=?", (tx_key + ":debit",))
    if await cur.fetchone():
        return False
    await apply_points_in_transaction(
        db, chat_id, sender_id, -amount, f"تحويل إلى {receiver_id}", tx_key + ":debit"
    )
    await apply_points_in_transaction(
        db, chat_id, receiver_id, amount, f"تحويل من {sender_id}", tx_key + ":credit"
    )
    return True


async def apply_points(chat_id: int, user_id: int, delta: int, reason: str, tx_key: str) -> bool:
    async with _connect() as db:
        await db.execute("BEGIN IMMEDIATE")
        changed = await apply_points_in_transaction(db, chat_id, user_id, delta, reason, tx_key)
        await db.commit()
        return changed


async def record_message_activity(chat_id: int, user_id: int, message_id: int):
    """Record one message, its activity count, and its point in a single transaction."""
    tx_key = f"message:{chat_id}:{message_id}"
    async with _connect() as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "INSERT INTO stats(chat_id,user_id,messages) VALUES(?,?,1) "
            "ON CONFLICT(chat_id,user_id) DO UPDATE SET messages=messages+1",
            (chat_id, user_id),
        )
        ledger = await db.execute(
            "INSERT OR IGNORE INTO points_ledger(chat_id,user_id,delta,reason,tx_key) "
            "VALUES(?,?,1,?,?)",
            (chat_id, user_id, "مشاركة برسالة", tx_key),
        )
        if ledger.rowcount == 1:
            await db.execute(
                "INSERT INTO points(chat_id,user_id,points) VALUES(0,?,1) "
                "ON CONFLICT(chat_id,user_id) DO UPDATE SET points=points+1",
                (user_id,),
            )
        await db.commit()


def format_balance(value: int) -> str:
    return f"{int(value):,}"


def replied_user(m: Message):
    reply = m.reply_to_message
    return reply.from_user if reply and reply.from_user and not reply.from_user.is_bot else None


@router.message(F.text.in_({".رصيدي", ".البنك", ".حسابي"}))
async def balance_command(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("افتح البنك من داخل المجموعة.")
        return
    row = await one(
        "SELECT points FROM points WHERE chat_id=0 AND user_id=?",
        (m.from_user.id,),
    )
    balance = row[0] if row else 0
    await m.answer(f"🏦 <b>بنك زينا العالمي</b>\nرصيدك المشترك بين المجموعات: <b>{format_balance(balance)}</b> نقطة")


@router.message(F.text == ".مكافأتي")
async def daily_reward(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("المكافأة اليومية متاحة داخل المجموعة.")
        return
    day = datetime.now(ZoneInfo("Asia/Aden")).date().isoformat()
    tx_key = f"daily:{m.from_user.id}:{day}"
    try:
        changed = await apply_points(m.chat.id, m.from_user.id, DAILY_REWARD, "المكافأة اليومية", tx_key)
    except aiosqlite.Error:
        await m.answer("تعذر إضافة المكافأة الآن. حاول لاحقاً.")
        raise
    if not changed:
        await m.answer("استلمت مكافأتك اليومية بالفعل. عد غداً للحصول على 10 نقاط جديدة.")
        return
    await m.answer(f"🎁 حصلت على مكافأتك اليومية: <b>{DAILY_REWARD}</b> نقاط.")


@router.message(F.text.regexp(r"^\.تحويل\s+\d+$"))
async def transfer_command(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("تحويل النقاط متاح داخل المجموعة.")
        return
    target = replied_user(m)
    if not target:
        await m.reply("للتحويل: رد على رسالة العضو واكتب .تحويل 50")
        return
    amount = int(m.text.split(maxsplit=1)[1])
    if amount > MAX_POINTS:
        await m.reply(f"الحد الأعلى للتحويل هو {MAX_POINTS:,} نقطة.")
        return
    tx_key = f"transfer:{m.chat.id}:{m.from_user.id}:{target.id}:{time.time_ns()}"
    try:
        async with _connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            await transfer_points_in_transaction(db, m.chat.id, m.from_user.id, target.id, amount, tx_key)
            await db.commit()
    except ValueError as error:
        await m.reply(html.escape(str(error)))
        return
    await m.reply(f"✅ تم تحويل <b>{amount:,}</b> نقطة إلى <a href=\"tg://user?id={target.id}\">{html.escape(target.full_name)}</a>.")


@router.message(F.text.regexp(r"^\.(اضف نقاط|خصم نقاط)\s+\d+$"))
async def adjust_points_command(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("إدارة أرصدة البنك متاحة داخل المجموعة.")
        return
    if not await can_manage_group(m.bot, m.chat.id, m.from_user.id):
        await m.reply("إضافة النقاط وخصمها من صلاحيات مدير المجموعة والرتب الأعلى.")
        return
    target = replied_user(m)
    if not target:
        await m.reply("رد على العضو واكتب: .اضف نقاط 50 أو .خصم نقاط 50")
        return
    amount = int(m.text.split()[-1])
    if amount < 1 or amount > MAX_POINTS:
        await m.reply(f"المبلغ يجب أن يكون بين 1 و{MAX_POINTS:,} نقطة.")
        return
    adding = m.text.startswith(".اضف نقاط")
    delta = amount if adding else -amount
    tx_key = f"admin:{m.chat.id}:{m.from_user.id}:{target.id}:{time.time_ns()}"
    try:
        await apply_points(m.chat.id, target.id, delta,
                           "إضافة إدارية" if adding else "خصم إداري", tx_key)
    except ValueError as error:
        await m.reply(html.escape(str(error)))
        return
    action = "إضافة" if adding else "خصم"
    await m.reply(f"✅ تم {action} <b>{amount:,}</b> نقطة من حساب العضو.")


@router.message(F.text.in_({".كشف حساب", ".سجل البنك"}))
async def bank_history(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("كشف الحساب متاح داخل المجموعة.")
        return
    rows = await all_rows(
        "SELECT delta,reason,created_at FROM points_ledger "
        "WHERE user_id=? ORDER BY id DESC LIMIT 10",
        (m.from_user.id,),
    )
    if not rows:
        await m.answer("لا توجد حركات مسجلة في حسابك حتى الآن.")
        return
    lines = []
    for delta, reason, created_at in rows:
        sign = "+" if delta > 0 else ""
        lines.append(f"{sign}{delta} نقطة — {html.escape(reason)} — {html.escape(str(created_at))}")
    await m.answer("📒 <b>آخر 10 حركات في حسابك العالمي</b>\n" + "\n".join(lines))


@router.message(F.text == ".متصدرين البنك")
async def bank_leaders(m: Message):
    if m.chat.type == "private":
        await m.answer("لوحة البنك تعمل داخل المجموعات.")
        return
    rows = await all_rows(
        "SELECT user_id,points FROM points WHERE chat_id=0 AND points>0 "
        "ORDER BY points DESC,user_id ASC LIMIT 10"
    )
    if not rows:
        await m.answer("لا توجد أرصدة موجبة مسجلة بعد.")
        return
    names = await linked_member_names([user_id for user_id, _points in rows])
    lines = [f"{i}. {names[user_id]} — {format_balance(points)} نقطة"
             for i, (user_id, points) in enumerate(rows, 1)]
    await m.answer("🏆 <b>المتصدرون عالمياً في بنك زينا</b>\n" + "\n".join(lines))
