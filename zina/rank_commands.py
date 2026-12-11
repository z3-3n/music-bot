import asyncio
import html
import logging
import random
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.blur_commands import outgoing_photo_upload
from zina.db import all_rows, execute, one
from zina.emoji import custom_emoji
from zina.group_controls import is_feature_enabled
from zina.member_targets import resolve_member_target
from zina.reply_templates import render_reply_template
from zina.roles import ROLE_POWER, get_role, power

router = Router()
logger = logging.getLogger(__name__)
YEMEN_TZ = ZoneInfo("Asia/Aden")
_PROFILE_COMPLIMENTS = (
    "طلّتك تشرح الخاطر وتنوّر المكان 🖤",
    "الصورة فيها حضور جميل، كأنها تقول: وصلت الأناقة 😌",
    "ملامحك فيها راحة وذوق، الله يحفظك من كل عين 🖤",
    "الصورة حلوة، لكن صاحبها أحلى 🌟",
    "ابتسامتك تسوى ألف صورة، حضورك كله لطافة 🤍",
)


def _profile_keyboard(user_id: int, full_name: str, username: str | None, likes: int):
    profile_url = f"https://t.me/{username}" if username else f"tg://user?id={user_id}"
    label = (full_name or str(user_id))[:45]
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"👤 {label}", url=profile_url)],
        [InlineKeyboardButton(text=f"🖤 إعجاب ({likes})", callback_data=f"profile:like:{user_id}")],
    ])


async def _profile_likes_count(user_id: int) -> int:
    row = await one("SELECT COUNT(*) FROM profile_likes WHERE target_user_id=?", (user_id,))
    return int(row[0] if row else 0)


@router.callback_query(F.data.startswith("profile:like:"))
async def profile_like_callback(query):
    if not query.from_user or not query.message:
        await query.answer("تعذر تسجيل الإعجاب.", show_alert=True)
        return
    try:
        target_id = int(query.data.rsplit(":", 1)[1])
    except (ValueError, IndexError):
        await query.answer("زر إعجاب غير صالح.", show_alert=True)
        return
    if query.from_user.id == target_id:
        await query.answer("ما ينفع تعجب بنفسك 😹", show_alert=True)
        return
    cursor = await execute(
        "INSERT OR IGNORE INTO profile_likes(target_user_id,liker_user_id) VALUES(?,?)",
        (target_id, query.from_user.id),
    )
    if not cursor.rowcount:
        await query.answer("إعجابك مسجل من قبل 🖤")
        return
    likes = await _profile_likes_count(target_id)
    current_markup = getattr(query.message, "reply_markup", None)
    profile_button = (
        current_markup.inline_keyboard[0][0]
        if current_markup and current_markup.inline_keyboard
        else InlineKeyboardButton(text=f"👤 عضو {target_id}", url=f"tg://user?id={target_id}")
    )
    await query.message.edit_reply_markup(
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [profile_button],
            [InlineKeyboardButton(text=f"🖤 إعجاب ({likes})", callback_data=f"profile:like:{target_id}")],
        ])
    )
    await query.answer("وصل إعجابك 🖤")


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
    if command_name == "المستثنين":
        await _exempt_list(m)
        return
    names = ROLE_ALIASES[command_name]
    placeholders = ",".join("?" for _ in names)
    rows = await all_rows(
        f"SELECT r.user_id,r.role,d.username,d.display_name FROM roles AS r "
        "LEFT JOIN user_group_directory AS d ON d.chat_id=r.chat_id AND d.user_id=r.user_id "
        f"WHERE r.chat_id=? AND r.role IN ({placeholders}) ORDER BY r.user_id",
        (m.chat.id, *names),
    )
    title = html.escape(m.text.strip())
    lines = [f"👑 <b>{title} في المجموعة</b>"]
    for index, (user_id, role, username, display_name) in enumerate(rows, 1):
        label = f"@{username}" if username else (display_name or f"عضو {user_id}")
        linked = f'<a href="tg://user?id={user_id}">{html.escape(label)}</a>'
        lines.append(f"{index}. {linked} — {html.escape(role)}")
    if not rows:
        lines.append("لا يوجد أعضاء بهذه الرتبة حالياً.")
    await m.reply("\n".join(lines))

async def _exempt_list(m: Message):
    rows = await all_rows(
        "SELECT e.user_id,d.username,d.display_name FROM exemptions AS e "
        "LEFT JOIN user_group_directory AS d ON d.chat_id=e.chat_id AND d.user_id=e.user_id "
        "WHERE e.chat_id=? ORDER BY e.created_at",
        (m.chat.id,),
    )
    lines = ["🛡 <b>المستثنين من الحماية</b> (ليست رتبة)"]
    for index, (user_id, username, display_name) in enumerate(rows, 1):
        label = display_name or (f"@{username}" if username else f"عضو {user_id}")
        lines.append(f'{index}. <a href="tg://user?id={user_id}">{html.escape(label)}</a>')
    if not rows:
        lines.append("لا يوجد مستثنين حالياً.")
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
        except TelegramAPIError:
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
            known = None if raw.isdigit() else await resolve_member_target(m)   # يوزر شافه البوت بالقروب
            if raw.isdigit():
                target_id = int(raw)
            elif known is not None:
                target_user, target_id = known, known.id
            else:
                try:
                    target = await m.bot.get_chat("@" + raw)
                    if getattr(target, "id", None):
                        target_id = target.id
                        target_user = target
                except TelegramAPIError:
                    logger.debug("Could not resolve inspected member %r", raw, exc_info=True)
    if not target_id:
        await m.reply("الصيغة: كشف بالرد على العضو، أو كشف آيدي/يوزر.")
        return
    try:
        member = await m.bot.get_chat_member(m.chat.id, target_id)
    except TelegramAPIError:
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


@router.message(F.text.startswith((".افتار", "افتار", ".اا", "اا", ".صورتي", "صورتي")))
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
                except TelegramAPIError:
                    logger.debug("Could not resolve avatar target %r", raw, exc_info=True)
    if not target_id:
        if m.from_user:
            target_id = m.from_user.id
            target_user = m.from_user
        else:
            await m.reply("استخدم افتار بالرد على العضو أو بكتابة آيديه/يوزره.")
            return
    name = getattr(target_user, "full_name", None) or f"عضو {target_id}"
    username = getattr(target_user, "username", None)
    mention = f'<a href="tg://user?id={target_id}">{html.escape(name)}</a>'
    likes = await _profile_likes_count(target_id)
    keyboard = _profile_keyboard(target_id, name, username, likes)
    compliment = random.choice(_PROFILE_COMPLIMENTS)
    try:
        photos = await m.bot.get_user_profile_photos(target_id, limit=1)
        photo_count = int(getattr(photos, "total_count", len(photos.photos)))
        caption = (
            f"🖼 صورة {mention}\n"
            f"{html.escape(compliment)}\n"
            f"📸 عدد الافتارات في ملفه: <b>{photo_count}</b>"
        )
        if photos.photos:
            upload = await outgoing_photo_upload(m, photos.photos[0][-1].file_id)
            await m.reply_photo(upload, caption=caption, reply_markup=keyboard)
        else:
            await m.reply(
                f"{caption}\nلا توجد صورة ملف شخصي متاحة حالياً.",
                reply_markup=keyboard,
            )
    except (TelegramAPIError, OSError, ValueError):
        logger.exception("Could not fetch or blur profile photo for %s", target_id)
        await m.reply(
            f"🖼 {mention}\n{html.escape(compliment)}\nتعذر جلب عدد الافتارات حالياً.",
            reply_markup=keyboard,
        )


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
    # Keep usernames searchable even before newly added members send a message.
    if m.chat.type != "private":
        for member in (m.new_chat_members or []):
            if member.is_bot:
                continue
            await execute(
                "INSERT INTO user_group_directory(chat_id,user_id,username,display_name) "
                "VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET "
                "username=excluded.username,display_name=excluded.display_name,updated_at=CURRENT_TIMESTAMP",
                (
                    m.chat.id,
                    member.id,
                    getattr(member, "username", None),
                    getattr(member, "full_name", None) or getattr(member, "first_name", ""),
                ),
            )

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
    # This router precedes the core welcome handler; let both process join events.
    raise SkipHandler


@router.message(F.text.in_({".معرف ايموجي", "معرف ايموجي"}))
async def custom_emoji_id_command(message: Message):
    if not message.reply_to_message:
        await message.reply("رد على رسالة تحتوي إيموجياً مميزاً ثم اكتب: معرف ايموجي")
        return
    source = message.reply_to_message
    entities = (source.entities or []) + (source.caption_entities or [])
    emoji_ids = [
        entity.custom_emoji_id
        for entity in entities
        if getattr(getattr(entity, "type", None), "value", getattr(entity, "type", None)) == "custom_emoji"
        and getattr(entity, "custom_emoji_id", None)
    ]
    if not emoji_ids:
        await message.reply("لم أجد إيموجياً مميزاً في الرسالة التي رددت عليها.")
        return
    unique_ids = list(dict.fromkeys(emoji_ids))
    await message.reply("معرّف الإيموجي المميز:\n" + "\n".join(f"<code>{value}</code>" for value in unique_ids))


ID_CARD_TEMPLATE = (
    "𝙽𝙰𝙼𝙴 #الاسم\n"
    "𝙺𝚂𝙴 #اليوزر\n"
    "𝚂𝚃𝙰 #الرتبه\n"
    "𝙼𝚂𝙶 #الرسائل\n"
    "𝙸𝙳 #الايدي\n"
    "𝚃𝙸𝚃𝙻𝙴 #اللقب\n"
    "𝙱𝙸𝙾 #البايو ௸"
)


async def identity_card(bot, chat_id: int, user):
    """بطاقة «ايدي» (النص + زر الاسم والإعجاب) — نفسها يستخدمها «نادهم»."""
    card = await render_reply_template(bot, chat_id, user, ID_CARD_TEMPLATE)
    mention = f'<a href="tg://user?id={user.id}">{html.escape(user.full_name)}</a>'
    card = f"{custom_emoji('🌟', 0)} <b>{mention}</b>\n{card}"
    likes = await _profile_likes_count(user.id)
    return card, _profile_keyboard(user.id, user.full_name, user.username, likes)


@router.message(F.text.in_({".ايدي", "ايدي", ".ا", "ا"}))
async def text_id_command(m: Message):
    if m.chat.type != "private" and not await is_feature_enabled(m.chat.id, "id_enabled"):
        await m.reply("ميزة الآيدي معطلة في هذه المجموعة.")
        return
    user = await resolve_member_target(m) or m.from_user
    if not user:
        return
    card, keyboard = await identity_card(m.bot, m.chat.id, user)
    photo_setting = await one(
        "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='id_with_photo'",
        (m.chat.id,),
    ) if m.chat.type != "private" else None
    if photo_setting and photo_setting[0]:
        try:
            photos = await m.bot.get_user_profile_photos(user.id, limit=1)
            if photos.photos:
                file_id = photos.photos[0][-1].file_id
                upload = await outgoing_photo_upload(m, file_id)
                await m.reply_photo(upload, caption=card[:1024], reply_markup=keyboard)
                return
        except (TelegramAPIError, OSError, ValueError):
            logger.debug("Could not attach or blur profile photo for identity card %s", user.id, exc_info=True)
    await m.reply(card, reply_markup=keyboard)


async def _set_id_photo(message: Message, enabled: bool):
    if not message.from_user or message.chat.type == "private" or await power(
        message.bot, message.chat.id, message.from_user.id
    ) < ROLE_POWER["مدير"]:
        await message.answer("إعداد صورة رسالة الآيدي متاح للمدير والرتب الأعلى داخل المجموعة.")
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'id_with_photo',?,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, int(enabled), message.from_user.id),
    )
    await message.answer("✅ تم تفعيل صورة الآيدي." if enabled else "⛔ تم تعطيل صورة الآيدي.")


@router.message(F.text.in_({".تفعيل الايدي بالصورة", "تفعيل الايدي بالصورة"}))
async def enable_id_photo(message: Message):
    await _set_id_photo(message, True)


@router.message(F.text.in_({".تعطيل الايدي بالصورة", "تعطيل الايدي بالصورة"}))
async def disable_id_photo(message: Message):
    await _set_id_photo(message, False)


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
        "SELECT s.user_id,s.messages,d.display_name,d.username "
        "FROM stats AS s LEFT JOIN user_group_directory AS d "
        "ON d.chat_id=s.chat_id AND d.user_id=s.user_id "
        "WHERE s.chat_id=? ORDER BY s.messages DESC LIMIT ?",
        (m.chat.id, limit),
    )
    if not rows:
        await m.reply("لا توجد تفاعلات مسجلة بعد.")
        return

    semaphore = asyncio.Semaphore(5)

    async def linked_member_name(user_id, display_name, username):
        if username:
            label = f"@{username}"
        else:
            async with semaphore:
                try:
                    member = await m.bot.get_chat_member(m.chat.id, user_id)
                    profile = member.user
                    label = f"@{profile.username}" if profile.username else (display_name or profile.full_name)
                except TelegramAPIError:
                    label = display_name
        return html.escape(label or "عضو")

    names = await asyncio.gather(
        *(linked_member_name(user_id, display_name, username)
          for user_id, _count, display_name, username in rows)
    )
    lines = ["👥 <b>الأعضاء المتفاعلون</b>"]
    lines.extend(
        f'<a href="tg://user?id={user_id}">{index}. {name}</a> — {count} رسالة'
        for index, ((user_id, count, _display_name, _username), name) in enumerate(
            zip(rows, names, strict=True), 1
        )
    )
    current = [lines[0]]
    chunks = []
    for line in lines[1:]:
        if sum(map(len, current)) + len(line) + len(current) > 3500:
            chunks.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        chunks.append("\n".join(current))
    await m.reply(chunks[0])
    for chunk in chunks[1:]:
        await m.answer(chunk)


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
