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
from zina.member_names import member_label, member_link
from zina.member_targets import resolve_member_target
from zina.reply_templates import render_reply_template
from zina.roles import ALL_ROLE_ROWS, ROLE_POWER, get_role, power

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
    label = (full_name or "عضو")[:45]
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"👤 {label}", url=profile_url)],
        [InlineKeyboardButton(text=f"🖤 إعجاب ({likes:,})", callback_data=f"profile:like:{user_id}")],
    ])


async def _profile_likes_count(user_id: int) -> int:
    from zina.like_gifts import _bonus           # + الرصيد (إهداءات / رصيد المطور)

    row = await one("SELECT COUNT(*) FROM profile_likes WHERE target_user_id=?", (user_id,))
    return max(0, int(row[0] if row else 0) + await _bonus(user_id))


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
        else InlineKeyboardButton(text="👤 الملف الشخصي", url=f"tg://user?id={target_id}")
    )
    await query.message.edit_reply_markup(
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [profile_button],
            [InlineKeyboardButton(text=f"🖤 إعجاب ({likes:,})", callback_data=f"profile:like:{target_id}")],
        ])
    )
    await query.answer("وصل إعجابك 🖤")


ROLE_ALIASES = {
    "الأساسيين": ("اساسي", "أساسي"),
    "الأساسي": ("اساسي", "أساسي"),
    "الاساسيين": ("اساسي", "أساسي"),      # R65: بدون همزة كمان
    "الاساسي": ("اساسي", "أساسي"),
    "المالكين الاساسيين": ("مالك اساسي",),
    "المالك الاساسيين": ("مالك اساسي",),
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
        f"SELECT r.user_id,r.role,d.username,d.display_name FROM {ALL_ROLE_ROWS} AS r "
        "LEFT JOIN user_group_directory AS d ON d.chat_id=r.chat_id AND d.user_id=r.user_id "
        f"WHERE r.chat_id=? AND r.role IN ({placeholders}) ORDER BY r.user_id",
        (m.chat.id, *names),
    )
    title = html.escape(m.text.strip())
    lines = [f"👑 <b>{title} في المجموعة</b>"]
    for index, (user_id, role, username, display_name) in enumerate(rows, 1):
        linked = member_link(user_id, display_name)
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
        lines.append(f"{index}. {member_link(user_id, display_name)}")
    if not rows:
        lines.append("لا يوجد مستثنين حالياً.")
    await m.reply("\n".join(lines))


@router.message(F.text.in_({".رتبتي", "رتبتي", ".صلاحياتي", "صلاحياتي"}))
async def my_rank(m: Message):
    if not m.from_user:
        return
    await send_rank_card(m, m.from_user)


async def send_rank_card(m: Message, user):
    """الرتبة طوالي — «رتبتي» لصاحب الأمر أو «رتبته» لعضو ثاني."""
    from zina.roles import rank_label

    label = html.escape(await rank_label(m.bot, m.chat.id, user.id))
    if m.from_user and user.id == m.from_user.id:
        await m.reply(f"👑 رتبتك: <b>{label}</b>")
    else:
        await m.reply(f"👑 رتبة {member_link(user.id, user.full_name)}: <b>{label}</b>")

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
        # لقبك بالقروب (لو مشرف) أو وسامك (لو عضو) — نفس «لقبه» بس عنك أنت
        if m.chat.type == "private":
            await m.reply("لقبك يبان داخل القروب — اكتب «لقبي» هناك 👀")
            return
        from zina.member_lookup import _title

        await _title(m, user, you=True)
        return
    value = user.first_name or "غير معروف"
    await m.reply(f"👤 الاسم: <b>{html.escape(value)}</b>")


# ═══════════ «موقعي»: بطاقة العضو بالقروب + صلاحياته المفتوحة والمقفلة ═══════════
YES, NO = "〖  نعم 〗", "〖  لا 〗"
ADMIN_RIGHTS = (
    ("can_change_info", "تغيير المعلومات"),
    ("can_pin_messages", "تثبيت الرسائل"),
    ("can_invite_users", "اضافه مستخدمين"),
    ("can_delete_messages", "مسح الرسائل"),
    ("can_restrict_members", "حظر المستخدمين"),
    ("can_promote_members", "اضافه المشرفين"),
    ("can_manage_video_chats", "ادارة المكالمات"),
    ("can_manage_topics", "ادارة المواضيع"),
    ("can_post_stories", "نشر القصص"),
    ("can_edit_stories", "تعديل القصص"),
    ("can_delete_stories", "حذف القصص"),
    ("can_manage_tags", "ادارة الاوسمة"),
    ("is_anonymous", "مشرف مخفي"),
)
MEMBER_RIGHTS = (
    ("can_send_messages", "ارسال الرسائل"),
    ("can_send_photos", "ارسال الصور"),
    ("can_send_videos", "ارسال الفيديو"),
    ("can_send_audios", "ارسال الصوتيات"),
    ("can_send_voice_notes", "البصمات الصوتية"),
    ("can_send_video_notes", "رسائل الفيديو الدائرية"),
    ("can_send_documents", "ارسال الملفات"),
    ("can_send_other_messages", "الملصقات والمتحركات"),
    ("can_send_polls", "الاستفتاءات"),
    ("can_add_web_page_previews", "معاينة الروابط"),
    ("can_invite_users", "اضافه مستخدمين"),
    ("can_pin_messages", "تثبيت الرسائل"),
    ("can_change_info", "تغيير المعلومات"),
    ("can_manage_topics", "انشاء المواضيع"),
    ("can_edit_tag", "تعديل وسامه"),
)
GROUP_STATUS = {"creator": "مالك المجموعه", "administrator": "مشرف المجموعه", "member": "عضو",
                "restricted": "مقيّد", "left": "مو موجود بالمجموعه", "kicked": "محظور"}
# تفاعل الشخص بالقروب حسب عدد رسائله: (أقل من، الوصف)
ACTIVITY_LEVELS = ((1, "ما بدأ"), (100, "ضعيف"), (1000, "متوسط"), (5000, "نشيط"))
ACTIVITY_TOP = "متفاعل جداً 🔥"
OPTIONAL_RIGHTS = {"can_manage_topics", "can_manage_tags", "can_edit_tag"}   # تنعرض بس لو تلجرام رجّعها


def activity_level(messages: int) -> str:
    for limit, label in ACTIVITY_LEVELS:
        if messages < limit:
            return label
    return ACTIVITY_TOP


def _rights_lines(source, rights) -> list[str]:
    lines = []
    for field, label in rights:
        value = getattr(source, field, None)
        if value is None and field in OPTIONAL_RIGHTS:
            continue                    # مواضيع بقروب مو منتدى / أوسمة بنسخة تلجرام قديمة
        lines.append(f"• {label} : {YES if value else NO}")
    return lines


@router.message(F.text.in_({".موقعي", "موقعي"}))
async def my_position(m: Message):
    if not m.from_user:
        return
    if m.chat.type == "private":
        await m.reply("هذا الأمر يعمل داخل المجموعة.")
        return
    await send_position_card(m, m.from_user)


async def send_position_card(m: Message, user):
    from zina.roles import rank_label

    chat_id = m.chat.id
    try:
        member = await m.bot.get_chat_member(chat_id, user.id)
    except TelegramAPIError:
        member = None
    status = getattr(member, "status", None)
    stats = await one("SELECT messages FROM stats WHERE chat_id=? AND user_id=?", (chat_id, user.id))
    messages = int(stats[0]) if stats and stats[0] else 0
    edits = await one("SELECT COUNT(*) FROM audit WHERE chat_id=? AND actor=?", (chat_id, user.id))
    lines = [
        f"• ايديك : <code>{user.id}</code>",
        f"• معرفك : {'@' + html.escape(user.username) if user.username else 'ما عندك معرف'}",
        f"• رتبتك : {html.escape(await rank_label(m.bot, chat_id, user.id))}",
        f"• رتبتك بالمجموعه : {GROUP_STATUS.get(status, 'غير معروفة')}",
        f"• رسائلك : {messages:,}",
        f"• تعديلاتك : {int(edits[0]) if edits else 0:,}",
        f"• تفاعلك : {activity_level(messages)}",
        "• صلاحيات المستخدم :",
        "━━━━━━━━━━━━",
    ]
    if status == "creator":
        lines.append(f"• مالك المجموعه — كل الصلاحيات مفتوحة : {YES}")
    elif status == "administrator":
        lines += _rights_lines(member, ADMIN_RIGHTS)
    elif status == "restricted":
        lines += _rights_lines(member, MEMBER_RIGHTS)
        until = getattr(member, "until_date", None)
        if until and 1971 <= until.year < 2100:          # 0 = تقييد دائم
            lines.append(f"• التقييد لين : {until.strftime('%Y-%m-%d %H:%M')} UTC")
    elif status == "member":
        try:
            chat = await m.bot.get_chat(chat_id)
            permissions = chat.permissions
        except TelegramAPIError:
            permissions = None
        if permissions is None:
            lines.append("• ما قدرت أجيب صلاحيات الأعضاء الحين")
        else:
            lines += _rights_lines(permissions, MEMBER_RIGHTS)
    else:
        lines.append("• ما فيه صلاحيات (مو موجود بالمجموعه)" if status in ("left", "kicked")
                     else "• ما قدرت أجيب صلاحياتك الحين")
    await m.reply("\n".join(lines))

@router.message(F.text.regexp(r"^\.?كشف(?:\s|$)"))              # «كشفت السالفة» مو أمر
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


# كلمات الافتار: «لي» = صورتي أنا حتى لو راد على أحد • «له» = صورة اللي راد عليه • «افتار» = زي ما كان (الرد ← هو)
# ورقم بعدها = رقم الصورة بالملف («صورته 3» = ثالث صورة).
AVATAR_SELF_WORDS = frozenset({"افتاري", "اا", "صورتي"})
AVATAR_OTHER_WORDS = frozenset({"صورته", "افتاره"})
AVATAR_WORDS = AVATAR_SELF_WORDS | AVATAR_OTHER_WORDS | {"افتار"}
ID_OTHER_WORDS = frozenset({"ايده"})
MAX_PHOTO_INDEX = 100


def typed_command(m: Message, data: dict, words) -> tuple[str | None, str]:
    """الكلمة اللي كتبها العضو فعلاً (قبل ما تتحول «صورتي» ← «.افتار» بالاختصارات) + اللي بعدها."""
    from zina.command_locks import COMMAND_SOURCE_TEXT_KEY, strip_zeena_command_prefix

    for raw in (data.get(COMMAND_SOURCE_TEXT_KEY), m.text):
        text = (raw or "").strip()
        text = strip_zeena_command_prefix(text) or text
        parts = text.lstrip(".").split(maxsplit=1)
        if parts and parts[0] in words:
            return parts[0], (parts[1].strip() if len(parts) > 1 else "")
    return None, ""


def _photo_index(arg: str) -> int | None:
    """«3» ← رقم صورة (1..100). الآيدي الطويل مو رقم صورة."""
    return int(arg) if arg.isdigit() and len(arg) <= 3 and 1 <= int(arg) <= MAX_PHOTO_INDEX else None


@router.message(F.text.regexp(r"^\.?(?:افتار|افتاري|اا|صورتي|صورته|افتاره)(?:\s|$)"))   # «ااااه» / «صورتيه» مو أمر
async def member_avatar(m: Message, **data):
    word, arg = typed_command(m, data, AVATAR_WORDS)
    word = word or "افتار"
    index = _photo_index(arg)
    target_id = None
    target_user = None
    if arg and index is None:                       # «افتار @يوزر» / «اا 12345678» ← الشخص المكتوب
        raw = arg.lstrip("@")
        if raw.isdigit():
            target_id = int(raw)
        elif word in AVATAR_OTHER_WORDS and not raw.replace("_", "").isascii():
            raise SkipHandler                       # «صورته حلوة» كلام عادي مو أمر
        else:
            try:
                target_user = await m.bot.get_chat("@" + raw)
                target_id = target_user.id
            except TelegramAPIError:
                logger.debug("Could not resolve avatar target %r", raw, exc_info=True)
                if word in AVATAR_OTHER_WORDS:
                    await m.reply("ما لقيت هالحساب — رد على رسالته واكتب «صورته».")
                    return
    elif word in AVATAR_OTHER_WORDS or word == "افتار":
        if m.reply_to_message and m.reply_to_message.from_user:
            target_user = m.reply_to_message.from_user
            target_id = target_user.id
        elif word in AVATAR_OTHER_WORDS:
            await m.reply(f"رد على رسالة الشخص واكتب «{word}» (وتقدر تحط رقم الصورة: «{word} 2»).")
            return
    if not target_id:                               # «صورتي» / «اا» (حتى لو راد على أحد) ← صورتي أنا
        if m.from_user:
            target_id = m.from_user.id
            target_user = m.from_user
        else:
            await m.reply("استخدم افتار بالرد على العضو أو بكتابة آيديه/يوزره.")
            return
    name = getattr(target_user, "full_name", None) or member_label()
    username = getattr(target_user, "username", None)
    mention = f'<a href="tg://user?id={target_id}">{html.escape(name)}</a>'
    likes = await _profile_likes_count(target_id)
    keyboard = _profile_keyboard(target_id, name, username, likes)
    compliment = random.choice(_PROFILE_COMPLIMENTS)
    try:
        photos = await m.bot.get_user_profile_photos(target_id, offset=(index or 1) - 1, limit=1)
        photo_count = int(getattr(photos, "total_count", len(photos.photos)))
        number = f" رقم {index}" if index else ""
        caption = (
            f"🖼 صورة{number} {mention}\n"
            f"{html.escape(compliment)}\n"
            f"📸 عدد الافتارات في ملفه: <b>{photo_count}</b>"
        )
        if photos.photos:
            upload = await outgoing_photo_upload(m, photos.photos[0][-1].file_id)
            await m.reply_photo(upload, caption=caption, reply_markup=keyboard)
        elif index and photo_count:
            await m.reply(f"🖼 {mention} عنده <b>{photo_count}</b> صورة بس — اختار رقم من 1 لين {photo_count}.",
                          reply_markup=keyboard)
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
    """«ايدي» / «ا» ← آيديك أنت دايم، حتى لو راد على أحد (لآيدي غيرك: «ايده»)."""
    if m.chat.type != "private" and not await is_feature_enabled(m.chat.id, "id_enabled"):
        await m.reply("ميزة الآيدي معطلة في هذه المجموعة.")
        return
    if m.from_user:
        await _send_identity(m, m.from_user)


@router.message(F.text.regexp(r"^\.?ايده(?:\s+\S+)?$"))
async def other_id_command(m: Message):
    """«ايده» بالرد (أو «ايده @يوزر» / آيدي) ← آيدي الشخص الثاني."""
    has_arg = len((m.text or "").split()) > 1
    user = await resolve_member_target(m)
    if not user:
        if has_arg:
            raise SkipHandler                       # «ايده حلوة» كلام عادي
        await m.reply("رد على رسالة الشخص واكتب «ايده» (أو «ايده @يوزره»).")
        return
    if m.chat.type != "private" and not await is_feature_enabled(m.chat.id, "id_enabled"):
        await m.reply("ميزة الآيدي معطلة في هذه المجموعة.")
        return
    await _send_identity(m, user)


async def _send_identity(m: Message, user):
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
        label = display_name                       # الاسم بس — مش @يوزر ولا آيدي
        if not label:
            async with semaphore:
                try:
                    member = await m.bot.get_chat_member(m.chat.id, user_id)
                    label = member.user.full_name
                except TelegramAPIError:
                    label = ""
        return html.escape(member_label(label))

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
        "SELECT CASE WHEN chat_id=0 THEN '🌐 ' || alias ELSE alias END,command FROM command_aliases "
        "WHERE chat_id IN (?,0) ORDER BY chat_id=0, alias COLLATE NOCASE",
        (m.chat.id,),
    ) if m.chat.type != "private" else []
    lines = [
        "⚡ <b>اختصارات زينا</b>",
        "مت — المتفاعلين",
        "ا — ايدي",
        "اا / افتاري / صورتي — صورتك أنت (حتى لو راد على أحد)",
        "صورته / افتاره — صورة اللي راد عليه، ورقم بعدها = رقم الصورة (صورته 3)",
        "ايده — آيدي اللي راد عليه (ايدي / ا = آيديك أنت)",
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
