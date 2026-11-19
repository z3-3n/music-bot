import html
import aiosqlite
from aiogram import Router, F
from aiogram.types import Message
from zina.config import DB_PATH
from zina.db import one, all_rows

router = Router()


async def apply_points_in_transaction(db, chat_id: int, user_id: int, delta: int,
                                       reason: str, tx_key: str) -> bool:
    """Apply one idempotent balance movement inside the caller's transaction."""
    if not delta:
        return False
    cur = await db.execute("SELECT 1 FROM points_ledger WHERE tx_key=?", (tx_key,))
    if await cur.fetchone():
        return False
    if delta < 0:
        cur = await db.execute(
            "SELECT points FROM points WHERE chat_id=? AND user_id=?",
            (chat_id, user_id),
        )
        row = await cur.fetchone()
        if not row or int(row[0]) < abs(delta):
            raise ValueError("الرصيد غير كافٍ.")
    await db.execute(
        "INSERT INTO points(chat_id,user_id,points) VALUES(?,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET points=points+excluded.points",
        (chat_id, user_id, delta),
    )
    await db.execute(
        "INSERT INTO points_ledger(chat_id,user_id,delta,reason,tx_key) VALUES(?,?,?,?,?)",
        (chat_id, user_id, delta, reason, tx_key),
    )
    return True


async def apply_points(chat_id: int, user_id: int, delta: int, reason: str, tx_key: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        changed = await apply_points_in_transaction(db, chat_id, user_id, delta, reason, tx_key)
        await db.commit()
        return changed


def format_balance(value: int) -> str:
    return f"{int(value):,}"


@router.message(F.text.in_({".رصيدي", ".البنك", ".حسابي"}))
async def balance_command(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("افتح البنك من داخل المجموعة.")
        return
    row = await one(
        "SELECT points FROM points WHERE chat_id=? AND user_id=?",
        (m.chat.id, m.from_user.id),
    )
    balance = row[0] if row else 0
    await m.answer(f"🏦 <b>بنك زينا</b>\\nرصيدك: <b>{format_balance(balance)}</b> نقطة")


@router.message(F.text.in_({".كشف حساب", ".سجل البنك"}))
async def bank_history(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.answer("كشف الحساب متاح داخل المجموعة.")
        return
    rows = await all_rows(
        "SELECT delta,reason,created_at FROM points_ledger "
        "WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT 10",
        (m.chat.id, m.from_user.id),
    )
    if not rows:
        await m.answer("لا توجد حركات مسجلة في حسابك حتى الآن.")
        return
    lines = []
    for delta, reason, created_at in rows:
        sign = "+" if delta > 0 else ""
        lines.append(f"{sign}{delta} نقطة — {html.escape(reason)} — {html.escape(str(created_at))}")
    await m.answer("📒 <b>آخر 10 حركات في حسابك</b>\\n" + "\\n".join(lines))


@router.message(F.text == ".متصدرين البنك")
async def bank_leaders(m: Message):
    if m.chat.type == "private":
        await m.answer("لوحة البنك تعمل داخل المجموعات.")
        return
    rows = await all_rows(
        "SELECT user_id,points FROM points WHERE chat_id=? AND points>0 "
        "ORDER BY points DESC,user_id ASC LIMIT 10",
        (m.chat.id,),
    )
    if not rows:
        await m.answer("لا توجد أرصدة موجبة مسجلة بعد.")
        return
    lines = [f"{i}. <code>{user_id}</code> — {format_balance(points)} نقطة"
             for i, (user_id, points) in enumerate(rows, 1)]
    await m.answer("🏆 <b>أغنى أعضاء بنك زينا بالنقاط</b>\\n" + "\\n".join(lines))
