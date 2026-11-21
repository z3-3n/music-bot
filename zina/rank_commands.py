import html
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Router, F
from aiogram.types import Message
from aiogram.filters import Command
from aiogram.dispatcher.event.bases import SkipHandler

from zina.db import all_rows, one, execute
from zina.roles import ROLE_NAMES, ROLE_POWER, power, get_role

router = Router()
YEMEN_TZ = ZoneInfo("Asia/Aden")

ROLE_ALIASES = {
    "الأساسيين": ("اساسي", "أساسي"),
    "الأساسي": ("اساسي", "أساسي"),
    "المالك الأساسيين": ("مالك اساسي",),
    "المالكين الأساسيين": ("مالك اساسي",),
    "المالكين": ("مالك",),
    "المدراء": ("مدير",),
    "الأدمنية": ("ادمن",),
    "الادمنية": ("ادمن",),
    "المميزين": ("مميز",),
    "المستثنين": ("استثناء",),
    "المنشئين": ("منشئ",),
    "المنشئ": ("منشئ",),
    "المطورين": ("مطور",),
    "المطورين الثانويين": ("مطور ثانوي",),
}

@router.message(F.text.in_(set(ROLE_ALIASES) | {f".{name}" for name in ROLE_ALIASES}))
async def role_list(m: Message):
    if m.chat.type == "private":
        await m.reply("قوائم الرتب تظهر داخل المجموعة.")
        return
    command_name = (m.text or "").strip().lstrip(".")
    names = ROLE_ALIASES[command_name]
    placeholders = ",".join("?" for _ in names)
    rows = await all_rows(
        f"SELECT user_id, role FROM roles WHERE chat_id=? AND role IN ({placeholders})",
        (m.chat.id, *names),
    )
    rows.sort(key=lambda row: row[0])
    title = html.escape(m.text.strip())
    lines = [f"👑 <b>{title} في المجموعة</b>"]
    for index, (user_id, role) in enumerate(rows, 1):
        lines.append(f"{index}. <a href=\"tg://user?id={user_id}\">{user_id}</a> — {html.escape(role)}")
    if not rows:
        lines.append("لا يوجد أعضاء بهذه الرتبة حالياً.")
    await m.reply("\n".join(lines))

@router.message(F.text.in_({".رتبتي", "رتبتي", ".صلاحياتي", "صلاحياتي"}))
async def my_rank(m: Message):
    if not m.from_user:
        return
    role = await get_role(m.chat.id, m.from_user.id) if m.chat.type != "private" else None
    current = await power(m.bot, m.chat.id, m.from_user.id) if m.chat.type != "private" else 0
    if m.chat.type != "private":
        try:
            member = await m.bot.get_chat_member(m.chat.id, m.from_user.id)
            if member.status == "creator":
                role_label = "مالك المجموعة (من تيليجرام)"
            elif role:
                role_label = role
            elif member.status == "administrator":
                role_label = "مدير (مشرف تيليجرام)"
            else:
                role_label = "عضو"
        except Exception:
            role_label = role or "عضو"
    else:
        role_label = "لا توجد رتبة مجموعة في الخاص"
    await m.reply(f"👤 {html.escape(m.from_user.full_name)}\n🆔 <code>{m.from_user.id}</code>\n👑 الرتبة: <b>{html.escape(role_label)}</b>\n⚖️ مستوى الصلاحية: <code>{current}</code>")

@router.message(F.text.in_({".تعديلاتي", "تعديلاتي"}))
async def my_changes(m: Message):
    if not m.from_user or m.chat.type == "private":
        await m.reply("هذا الأمر متاح داخل المجموعة.")
        return
    rows = await all_rows(
        "SELECT action,target,created_at FROM audit WHERE chat_id=? AND actor=? ORDER BY id DESC LIMIT 10",
        (m.chat.id, m.from_user.id),
    )
    if not rows:
        await m.reply("لا توجد تعديلات إدارية مسجلة باسمك في هذه المجموعة.")
        return
    lines = ["🧾 <b>آخر تعديلاتك الإدارية</b>"]
    for action, target, created_at in rows:
        lines.append(f"• {html.escape(action)} — <code>{target}</code> — {html.escape(str(created_at))}")
    await m.reply("\n".join(lines))

@router.message(F.text.in_({".الساعة", "الساعة", ".الوقت", "الوقت", ".التاريخ", "التاريخ"}))
async def yemen_time(m: Message):
    now = datetime.now(YEMEN_TZ)
    if "التاريخ" in (m.text or ""):
        value = now.strftime("%Y-%m-%d")
        label = "تاريخ اليوم"
    else:
        value = now.strftime("%H:%M:%S")
        label = "الوقت بتوقيت اليمن"
    await m.reply(f"🕒 {label}: <b>{value}</b>")

@router.message(F.text.in_({".اسمي", "اسمي", ".لقبي", "لقبي"}))
async def my_name(m: Message):
    if not m.from_user:
        return
    user = m.from_user
    if "لقبي" in (m.text or ""):
        value = user.last_name or "لا يوجد لقب مسجل"
        label = "اللقب"
    else:
        value = user.first_name or "غير معروف"
        label = "الاسم"
    await m.reply(f"👤 {label}: <b>{html.escape(value)}</b>")

@router.message(F.text.startswith((".كشف", "كشف")))
async def inspect_member(m: Message):
    if m.chat.type == "private":
        await m.reply("استخدم كشف داخل المجموعة بالرد على العضو أو بكتابة آيديه.")
        return
    target_id = None
    target_user = None
    if m.reply_to_message and m.reply_to_message.from_user:
        target_user = m.reply_to_message.from_user
        target_id = target_user.id
    else:
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) == 2:
            raw = parts[1].strip().lstrip("@")
            if raw.isdigit():
                target_id = int(raw)
            else:
                try:
                    target = await m.bot.get_chat("@" + raw)
                    target_id = target.id
                    target_user = target
                except Exception:
                    pass
    if not target_id:
        await m.reply("الصيغة: كشف بالرد على العضو، أو كشف آيدي/يوزر.")
        return
    try:
        member = await m.bot.get_chat_member(m.chat.id, target_id)
    except Exception:
        await m.reply("لم أتمكن من العثور على هذا العضو داخل المجموعة.")
        return
    role = await get_role(m.chat.id, target_id)
    status = getattr(member, "status", "unknown")
    if status == "creator":
        role_label = "مالك المجموعة"
    elif role:
        role_label = role
    elif status == "administrator":
        role_label = "مشرف تيليجرام"
    else:
        role_label = "عضو"
    name = target_user.full_name if target_user and hasattr(target_user, "full_name") else str(target_id)
    username = ("@" + target_user.username) if target_user and getattr(target_user, "username", None) else "غير متوفر"
    await m.reply(
        "🔎 <b>كشف العضو</b>\n"
        f"الاسم: {html.escape(name)}\n"
        f"المعرف: {html.escape(username)}\n"
        f"الآيدي: <code>{target_id}</code>\n"
        f"الرتبة: <b>{html.escape(role_label)}</b>\n"
        f"الحالة: <code>{html.escape(status)}</code>"
    )


@router.message(F.text.startswith((".افتار", "افتار")))
async def member_avatar(m: Message):
    target_id = None
    target_user = None
    if m.reply_to_message and m.reply_to_message.from_user:
        target_user = m.reply_to_message.from_user
        target_id = target_user.id
    else:
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) == 2:
            raw = parts[1].strip().lstrip("@")
            if raw.isdigit():
                target_id = int(raw)
            else:
                try:
                    target_user = await m.bot.get_chat("@" + raw)
                    target_id = target_user.id
                except Exception:
                    pass
    if not target_id:
        if m.from_user:
            target_id = m.from_user.id
            target_user = m.from_user
        else:
            await m.reply("استخدم افتار بالرد على العضو أو بكتابة آيديه/يوزره.")
            return
    try:
        photos = await m.bot.get_user_profile_photos(target_id, limit=1)
        if not photos.photos:
            await m.reply("لا توجد صورة ملف شخصي متاحة لهذا الحساب.")
            return
        file_id = photos.photos[0][-1].file_id
        caption = f"🖼 صورة الملف الشخصي\n🆔 <code>{target_id}</code>"
        await m.answer_photo(file_id, caption=caption)
    except Exception:
        await m.reply("تعذر جلب صورة الملف الشخصي لهذا الحساب.")


@router.message(F.text.in_({".جهاتي", "جهاتي"}))
async def my_contacts(m: Message):
    if m.chat.type == "private" or not m.from_user:
        await m.reply("هذا الأمر متاح داخل المجموعة.")
        return
    row = await one(
        "SELECT COUNT(*) FROM contact_additions WHERE chat_id=? AND added_by=?",
        (m.chat.id, m.from_user.id),
    )
    count = row[0] if row else 0
    await m.reply(
        f"👥 <b>جهاتي</b>\n"
        f"عدد الأعضاء الذين أضفتهم إلى هذه المجموعة: <b>{count}</b>"
    )


@router.message(F.new_chat_members)
async def record_added_members(m: Message):
    # Attribute additions only when another member performed the add action.
    # Joining via one's own invite link/self-join is not counted as an addition.
    actor = m.from_user
    if actor and not actor.is_bot and m.chat.type != "private":
        for member in (m.new_chat_members or []):
            if member.is_bot or member.id == actor.id:
                continue
            await execute(
                "INSERT OR IGNORE INTO contact_additions(chat_id,added_user_id,added_by) VALUES(?,?,?)",
                (m.chat.id, member.id, actor.id),
            )
    # This router is registered before the core welcome router. Let the update
    # continue so the existing welcome feature can handle the same join event.
    raise SkipHandler


@router.message(F.text.in_({".ايدي", "ايدي"}))
async def text_id_command(m: Message):
    user = m.reply_to_message.from_user if m.reply_to_message and m.reply_to_message.from_user else m.from_user
    if not user:
        return
    await m.reply(f"🆔 آيدي الحساب: <code>{user.id}</code>\n🆔 آيدي المجموعة: <code>{m.chat.id}</code>")


@router.message(F.text.in_({".المتفاعلين", "المتفاعلين"}))
async def active_members_list(m: Message):
    if m.chat.type == "private":
        await m.reply("قائمة المتفاعلين متاحة داخل المجموعة.")
        return
    setting = await one(
        "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='active_members_limit'",
        (m.chat.id,),
    )
    limit = max(1, min(100, int(setting[0]))) if setting else 100
    rows = await all_rows(
        "SELECT user_id,messages FROM stats WHERE chat_id=? ORDER BY messages DESC LIMIT ?",
        (m.chat.id, limit),
    )
    if not rows:
        await m.reply("لا توجد تفاعلات مسجلة بعد.")
        return
    lines = ["👥 <b>الأعضاء المتفاعلون</b>"]
    lines.extend(f'<a href="tg://user?id={uid}">{i}. {uid}</a> — {count} رسالة' for i,(uid,count) in enumerate(rows,1))
    await m.reply("\n".join(lines))


@router.message(F.text.in_({".الاختصارات", "الاختصارات"}))
async def shortcuts_list(m: Message):
    custom = await all_rows(
        "SELECT alias,command FROM command_aliases WHERE chat_id=? ORDER BY alias COLLATE NOCASE",
        (m.chat.id,),
    ) if m.chat.type != "private" else []
    lines = [
        "⚡ <b>اختصارات زينا</b>",
        "مت — المتفاعلين",
        "ا — ايدي",
        "اا / افتاري / صورتي — افتار",
        "ت / ث — تثبيت (بالرد على الرسالة)",
        "ما — رفع مالك (بالرد على العضو)",
        "اس — رفع مالك اساسي (بالرد على العضو)",
        "",
        "كت — كت تويت (سيُفعّل مع مرحلة التسلية والترفيه).",
    ]
    if custom:
        lines.extend(["", "🧩 <b>اختصارات المجموعة المخصصة</b>"])
        lines.extend(f"• {html.escape(alias)} ← {html.escape(command)}" for alias,command in custom[:50])
    await m.reply("\n".join(lines))


@router.message(Command("shortcuts"))
async def shortcuts_slash_command(m: Message):
    await shortcuts_list(m)
