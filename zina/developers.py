import html
import re

import aiosqlite
from aiogram import F, Router
from aiogram.types import Message

from zina.config import DB_PATH, OWNER_IDS
from zina.db import all_rows, one
from zina.member_names import linked_member_names

router = Router(name="developers")

# Global ZEENA team roles are separate from group moderation ranks.
DEV_ROLE_POWER = {
    "منشئ أساسي": 1000,
    "منشئ": 900,
    "مدير عام": 800,
    "مدير": 700,
    "مشرف عام": 600,
    "مشرف": 500,
    "مطور أساسي": 450,
    "مطور": 400,
    "مطور ثانوي": 300,
    "مسؤول صيانة": 250,
    "دعم": 200,
    "إعلانات": 150,
    "مساعد إداري": 100,
    "VIP": 50,
    "عضو الفريق": 10,
}
DEV_ROLE_NAMES = tuple(DEV_ROLE_POWER)
ROLE_ALIASES = {
    "منشئ اساسي": "منشئ أساسي",
    "مشرف عام": "مشرف عام",
    "اعلانات": "إعلانات",
    "vip": "VIP",
}


def normalize_dev_role(value: str):
    key = " ".join((value or "").strip().split())
    return ROLE_ALIASES.get(key.casefold(), key if key in DEV_ROLE_POWER else None)


def developer_power(user_id: int, role: str | None = None) -> int:
    if user_id in OWNER_IDS:
        return 1100
    return DEV_ROLE_POWER.get(role or "", 0)


def can_manage_dev_role(actor_power: int, target_power: int, new_role: str | None = None) -> bool:
    return actor_power > target_power and (
        new_role is None or actor_power > DEV_ROLE_POWER.get(new_role, 10**9)
    )


async def get_developer_role(user_id: int):
    if user_id in OWNER_IDS:
        return "منشئ أساسي"
    row = await one("SELECT role FROM developer_team WHERE user_id=?", (user_id,))
    return row[0] if row else None


async def get_developer_power(user_id: int) -> int:
    return developer_power(user_id, await get_developer_role(user_id))


async def is_developer(user_id: int) -> bool:
    return await get_developer_power(user_id) > 0


async def _private_only(message: Message) -> bool:
    if message.chat.type != "private":
        await message.reply("🔐 أوامر المطورين تعمل في الخاص مع زينا فقط.")
        return False
    return bool(message.from_user)


async def _require_developer(message: Message) -> bool:
    if not await _private_only(message):
        return False
    if not await is_developer(message.from_user.id):
        await message.reply("⛔ هذا القسم مخصص لفريق تطوير زينا.")
        return False
    return True


def _command_text(message: Message) -> str:
    return (message.text or "").strip().lstrip(".").strip()


async def _target_id(message: Message, raw_id: str | None):
    if raw_id:
        if not raw_id.isdigit():
            return None
        return int(raw_id)
    if message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user.id
    return None


@router.message(F.text.in_({"/dev", "dev", ".dev", "لوحة المطورين", ".لوحة المطورين"}))
async def developer_panel(message: Message):
    if not await _require_developer(message):
        return
    role = await get_developer_role(message.from_user.id)
    power = await get_developer_power(message.from_user.id)
    await message.answer(
        "🛠️ <b>لوحة مطوري ZEENA</b>\n"
        f"رتبتك: <b>{html.escape(role or 'غير محددة')}</b>\n"
        f"مستوى الصلاحية: <code>{power}</code>\n\n"
        "<b>الأوامر:</b>\n"
        "• فريق زينا — عرض فريق المطورين\n"
        "• رتبتي المطور — عرض رتبتك\n"
        "• تعيين مطور الرتبة الآيدي — تعيين رتبة (أو بالرد دون آيدي)\n"
        "• سحب رتبة مطور الآيدي — إزالة رتبة (أو بالرد)\n"
        "• سجل المطورين — آخر تغييرات الفريق\n"
        "• إحصائيات زينا — إحصائيات عامة غير حساسة\n"
        "• فحص زينا — فحص اتصال قاعدة البيانات"
    )


@router.message(F.text.in_({"فريق زينا", ".فريق زينا", "فريق المطورين", ".فريق المطورين"}))
async def developer_list(message: Message):
    if not await _require_developer(message):
        return
    lines = ["👥 <b>فريق تطوير ZEENA</b>"]
    root_ids = sorted(OWNER_IDS)
    rows = await all_rows(
        "SELECT user_id,role,assigned_at FROM developer_team"
    )
    rows.sort(key=lambda row: (DEV_ROLE_POWER.get(row[1], 0), row[0]), reverse=True)
    names = await linked_member_names(
        root_ids + [user_id for user_id, _role, _assigned_at in rows]
    )
    for user_id in root_ids:
        lines.append(f"• {names[user_id]} — منشئ أساسي (من إعدادات التشغيل)")
    for user_id, role, _assigned_at in rows:
        if user_id in OWNER_IDS:
            continue
        lines.append(f"• {names[user_id]} — {html.escape(role)}")
    if not root_ids and not rows:
        lines.append("لا يوجد أعضاء مسجلون في فريق المطورين.")
    await message.answer("\n".join(lines[:100]))


@router.message(F.text.in_({"رتبتي المطور", ".رتبتي المطور", "صلاحياتي كمطور", ".صلاحياتي كمطور"}))
async def developer_my_role(message: Message):
    if not await _require_developer(message):
        return
    role = await get_developer_role(message.from_user.id)
    await message.answer(
        f"👤 آيديك: <code>{message.from_user.id}</code>\n"
        f"🛡️ رتبتك في فريق زينا: <b>{html.escape(role or 'غير مسجل')}</b>\n"
        f"⚖️ مستوى الصلاحية: <code>{await get_developer_power(message.from_user.id)}</code>"
    )


@router.message(F.text.regexp(r"^(?:\.)?تعيين مطور(?:\s|$)"))
async def assign_developer_role(message: Message):
    if not await _require_developer(message):
        return
    text = _command_text(message)
    payload = re.sub(r"^تعيين مطور\s*", "", text, count=1).strip()
    raw_id = None
    role_text = payload
    if not (message.reply_to_message and message.reply_to_message.from_user):
        if " " not in payload:
            await message.reply("الصيغة: تعيين مطور اسم الرتبة آيدي العضو، أو بالرد على العضو: تعيين مطور اسم الرتبة.")
            return
        role_text, raw_id = payload.rsplit(maxsplit=1)
    role = normalize_dev_role(role_text)
    target_id = await _target_id(message, raw_id)
    if not role:
        await message.reply("الرتبة غير معروفة. الرتب: " + "، ".join(DEV_ROLE_NAMES))
        return
    if not target_id:
        await message.reply("لم أتعرف على آيدي العضو. استخدم آيدياً صحيحاً أو نفذ الأمر بالرد على رسالته.")
        return
    actor_id = message.from_user.id
    if target_id == actor_id:
        await message.reply("لا يمكنك تغيير رتبتك بنفسك.")
        return
    if target_id in OWNER_IDS:
        await message.reply("لا يمكن تعديل حسابات المنشئين الأساسيين المسجلة في إعدادات التشغيل.")
        return
    old_role = await get_developer_role(target_id)
    target_power = developer_power(target_id, old_role)
    actor_power = await get_developer_power(actor_id)
    if not can_manage_dev_role(actor_power, target_power, role):
        await message.reply("⛔ لا يمكنك تعيين رتبة مساوية لصلاحيتك أو أعلى، أو تعديل عضو رتبته مساوية لك أو أعلى.")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO developer_team(user_id,role,assigned_by) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET role=excluded.role,assigned_by=excluded.assigned_by,assigned_at=CURRENT_TIMESTAMP",
            (target_id, role, actor_id),
        )
        await db.execute(
            "INSERT INTO developer_audit(actor,target,action,old_role,new_role) VALUES(?,?,?,?,?)",
            (actor_id, target_id, "assign", old_role, role),
        )
        await db.commit()
    from zina.roles import clear_developer_cache

    clear_developer_cache(target_id)
    await message.answer(
        f"✅ تم تعيين رتبة <b>{html.escape(role)}</b> للعضو <code>{target_id}</code>."
        + (f"\nالرتبة السابقة: {html.escape(old_role)}" if old_role else "")
    )


@router.message(F.text.regexp(r"^(?:\.)?سحب رتبة مطور(?:\s|$)"))
async def remove_developer_role(message: Message):
    if not await _require_developer(message):
        return
    text = _command_text(message)
    payload = re.sub(r"^سحب رتبة مطور\s*", "", text, count=1).strip()
    target_id = await _target_id(message, payload or None)
    if not target_id:
        await message.reply("الصيغة: سحب رتبة مطور آيدي العضو، أو بالرد على العضو.")
        return
    if target_id == message.from_user.id:
        await message.reply("لا يمكنك سحب رتبتك بنفسك.")
        return
    if target_id in OWNER_IDS:
        await message.reply("لا يمكن سحب رتبة المنشئ الأساسي المسجل في إعدادات التشغيل.")
        return
    old_role = await get_developer_role(target_id)
    if not old_role:
        await message.reply("هذا الحساب ليس مسجلاً ضمن فريق المطورين.")
        return
    actor_power = await get_developer_power(message.from_user.id)
    target_power = developer_power(target_id, old_role)
    if not can_manage_dev_role(actor_power, target_power):
        await message.reply("⛔ لا يمكنك تعديل عضو رتبته مساوية لك أو أعلى.")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM developer_team WHERE user_id=?", (target_id,))
        await db.execute(
            "INSERT INTO developer_audit(actor,target,action,old_role,new_role) VALUES(?,?,?,?,NULL)",
            (message.from_user.id, target_id, "remove", old_role),
        )
        await db.commit()
    from zina.roles import clear_developer_cache

    clear_developer_cache(target_id)
    await message.answer(f"🗑️ تم سحب رتبة <b>{html.escape(old_role)}</b> من <code>{target_id}</code>.")


@router.message(F.text.in_({"سجل المطورين", ".سجل المطورين"}))
async def developer_audit_log(message: Message):
    if not await _require_developer(message):
        return
    rows = await all_rows(
        "SELECT actor,target,action,old_role,new_role,created_at FROM developer_audit ORDER BY id DESC LIMIT 20"
    )
    if not rows:
        await message.answer("لا توجد تغييرات مسجلة على فريق المطورين.")
        return
    labels = {"assign": "تعيين/تعديل", "remove": "سحب رتبة"}
    lines = ["🧾 <b>سجل فريق المطورين — آخر 20 عملية</b>"]
    for actor, target, action, old_role, new_role, created_at in rows:
        before = old_role or "بدون رتبة"
        after = new_role or "إزالة"
        lines.append(
            f"• <code>{actor}</code> {labels.get(action, action)} <code>{target}</code>: "
            f"{html.escape(before)} ← {html.escape(after)} ({html.escape(str(created_at))})"
        )
    await message.answer("\n".join(lines))


@router.message(F.text.in_({"إحصائيات زينا", "احصائيات زينا", ".إحصائيات زينا", ".احصائيات زينا"}))
async def developer_stats(message: Message):
    if not await _require_developer(message):
        return
    groups = await one("SELECT COUNT(*) FROM groups_cfg")
    active_users = await one("SELECT COUNT(DISTINCT user_id) FROM stats")
    messages = await one("SELECT COALESCE(SUM(messages),0) FROM stats")
    developers = await one("SELECT COUNT(*) FROM developer_team")
    await message.answer(
        "📊 <b>إحصائيات ZEENA العامة</b>\n"
        f"المجموعات المسجلة: <b>{groups[0] if groups else 0}</b>\n"
        f"الأعضاء النشطون المسجلون: <b>{active_users[0] if active_users else 0}</b>\n"
        f"الرسائل المسجلة: <b>{messages[0] if messages else 0}</b>\n"
        f"أعضاء الفريق المسجلون: <b>{developers[0] if developers else 0}</b>"
    )


@router.message(F.text.in_({"فحص زينا", ".فحص زينا"}))
async def developer_health(message: Message):
    if not await _require_developer(message):
        return
    try:
        await one("SELECT 1")
        await message.answer("✅ قاعدة البيانات متصلة.\nℹ️ هذا فحص قاعدة البيانات فقط، ولا يعني أن البوت منشور أو يعمل على الاستضافة.")
    except aiosqlite.Error as error:
        await message.answer(f"❌ تعذر الوصول إلى قاعدة البيانات: <code>{html.escape(type(error).__name__)}</code>")
