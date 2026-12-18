import html
import json
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from zina.db import all_rows, execute, one
from zina.emoji import custom_emoji
from zina.group_controls import is_feature_enabled
from zina.roles import ROLE_POWER, power

router = Router()
pending_replies = {}
SPECIAL_PENDING: set[tuple[int, int]] = set()   # «اضف ردي مميز» بانتظار كلمة الرد
PENDING_SECONDS = 300


async def _personal_settings(chat_id: int, user_id: int):
    row = await one(
        "SELECT enabled,with_photo FROM member_reply_settings WHERE chat_id=? AND user_id=?",
        (chat_id, user_id),
    )
    return (bool(row[0]), bool(row[1])) if row else (True, True)


def _personal_reply_keyboard(chat_id: int, user_id: int, enabled=True, with_photo=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="✅ ردي مفعّل" if enabled else "⛔ تفعيل ردي",
            callback_data=f"mr:{chat_id}:{user_id}:enabled:{int(not enabled)}",
        )],
        [InlineKeyboardButton(
            text="🖼 ردي بالصورة: مفعّل" if with_photo else "🖼 تفعيل ردي بالصورة",
            callback_data=f"mr:{chat_id}:{user_id}:photo:{int(not with_photo)}",
        )],
    ])


def _extract_reply_payload(message: Message):
    if message.text:
        return "text", message.text, ""
    if message.photo:
        photo = max(message.photo, key=lambda item: item.width * item.height)
        return "photo", photo.file_id, message.caption or ""
    for kind in ("video", "animation", "document", "audio", "voice", "sticker"):
        item = getattr(message, kind, None)
        if item:
            return kind, item.file_id, message.caption or ""
    return None


async def _member_replies_enabled(chat_id: int) -> bool:
    if not await is_feature_enabled(chat_id, "responses_enabled"):
        return False
    row = await one(
        "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='member_replies'",
        (chat_id,),
    )
    return bool(row and row[0])


async def _reply_record(message: Message, user_id: int):
    return await one(
        "SELECT keyword,content_type,content,caption FROM member_replies WHERE chat_id=? AND user_id=?",
        (message.chat.id, user_id),
    )


@router.message(F.text.in_({".تفعيل ردود الاعضاء", "تفعيل ردود الاعضاء"}))
async def enable_member_replies(message: Message):
    if not message.from_user or await power(message.bot, message.chat.id, message.from_user.id) < ROLE_POWER["مدير"]:
        await message.reply("هذا الإعداد للمدير والرتب الأعلى.")
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'member_replies',1,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=1,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, message.from_user.id),
    )
    await message.reply("تم تفعيل ردود الأعضاء.")


@router.message(F.text.in_({".تعطيل ردود الاعضاء", "تعطيل ردود الاعضاء"}))
async def disable_member_replies(message: Message):
    if not message.from_user or await power(message.bot, message.chat.id, message.from_user.id) < ROLE_POWER["مدير"]:
        await message.reply("هذا الإعداد للمدير والرتب الأعلى.")
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'member_replies',0,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=0,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, message.from_user.id),
    )
    await message.reply("تم تعطيل ردود الأعضاء.")


@router.message(F.text.in_({".اضف ردي", "اضف ردي", ".اضف ردي مميز", "اضف ردي مميز"}))
async def add_member_reply(message: Message):
    """«اضف ردي» = الرسالة كلها لازم تكون كلمة الرد. «اضف ردي مميز» = كلمة الرد تشتغل حتى لو جات داخل جملة
    (لحالها، نفس قاعدة الرد المميز). لكل عضو رد واحد — آخر أمر يحدد نوعه."""
    special = (message.text or "").strip().lstrip(".").endswith("مميز")
    if not message.from_user or message.chat.type == "private":
        await message.reply("هذا الأمر يعمل داخل المجموعة.")
        return
    if not await _member_replies_enabled(message.chat.id):
        await message.reply("إضافة الردود للأعضاء معطلة. لتفعيلها اكتب: تفعيل ردود الاعضاء")
        return
    # المرحلة 2 (R68): «اضف ردي» يتجاهل الرسالة اللي رديت عليها — ردك دايماً بطاقتك أنت
    # (قبل كان ياخذ محتوى الرسالة المردود عليها ويحفظها ردك بالغلط).
    payload = (
        "profile", str(message.from_user.id),
        json.dumps({"name": message.from_user.full_name, "username": message.from_user.username}),
    )
    key = (message.chat.id, message.from_user.id)
    pending_replies[key] = (*payload, time.monotonic() + PENDING_SECONDS)
    (SPECIAL_PENDING.add if special else SPECIAL_PENDING.discard)(key)
    hint = " (تشتغل حتى لو انكتبت داخل كلام ✨)" if special else ""
    await message.reply(f"{custom_emoji('💫', 1)} طيب، عطني كلمة الرد اللي تبغى ينادوك بها{hint}.")


ADD_FOR_MEMBER_DEFAULT_ROLE = "اساسي"
ADD_FOR_MEMBER_MIN_POWER = ROLE_POWER[ADD_FOR_MEMBER_DEFAULT_ROLE]
ADD_FOR_MEMBER_RE = r"^\.?اضف رده(?:\s+مميز)?(?:\s|$)"


async def _add_for_member_role(chat_id: int) -> str:
    """رتبة «اضف رده»: لو المالك قفل الأمر على رتبة («قفل امر اضف رده») تمشي هي — أي رتبة،
    حتى أقل من الأساسي (مثلاً مالك+). بدون قفل: الأساسي وفوق (الافتراضي القديم)."""
    from zina.command_locks import fold_taa, normalize_command

    rows = await all_rows("SELECT command,min_role FROM command_locks WHERE chat_id=?", (chat_id,))
    for command, role in rows:
        if fold_taa(normalize_command(command)) == "اضف رده" and role in ROLE_POWER:
            return role
    return ADD_FOR_MEMBER_DEFAULT_ROLE


@router.message(F.text.regexp(ADD_FOR_MEMBER_RE))
async def add_reply_for_member(message: Message):
    """«اضف رده» / «اضف رده مميز» بالرد أو باليوزر — يسوي رد لعضو ثاني.
    الرتبة حسب قفل الأمر (الافتراضي الأساسي وفوق)."""
    if not message.from_user or message.chat.type == "private":
        await message.reply("هذا الأمر يعمل داخل المجموعة.")
        return
    role = await _add_for_member_role(message.chat.id)
    if await power(message.bot, message.chat.id, message.from_user.id) < ROLE_POWER[role]:
        await message.reply(f"⛔ «اضف رده» لرتبة {html.escape(role)} وفوق بس.")
        return
    special = bool(re.match(r"^\.?اضف رده\s+مميز(?:\s|$)", (message.text or "").strip()))
    if not await _member_replies_enabled(message.chat.id):
        await message.reply("إضافة الردود للأعضاء معطلة. لتفعيلها اكتب: تفعيل ردود الاعضاء")
        return
    from zina.member_targets import resolve_member_target

    target = await resolve_member_target(message)
    if not target:
        await message.reply("رد على رسالة العضو أو اكتب يوزره: اضف رده @user")
        return
    if target.is_bot:
        await message.reply("ما ينفع رد شخصي لبوت.")
        return
    from zina.member_names import member_link

    payload = ("profile", str(target.id), json.dumps({"name": target.full_name, "username": target.username}))
    pending_replies[(message.chat.id, message.from_user.id)] = (
        *payload, time.monotonic() + PENDING_SECONDS, target.id, target.full_name,
    )
    key = (message.chat.id, message.from_user.id)
    (SPECIAL_PENDING.add if special else SPECIAL_PENDING.discard)(key)
    hint = " (تشتغل حتى لو انكتبت داخل كلام ✨)" if special else ""
    await message.reply(
        f"{custom_emoji('💫', 1)} طيب، عطني كلمة الرد اللي ينادون بها {member_link(target.id, target.full_name)}{hint}."
    )


class PendingMemberReplyFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user or not message.text or message.chat.type == "private":
            return False
        key = (message.chat.id, message.from_user.id)
        state = pending_replies.get(key)
        if not state:
            return False
        if time.monotonic() > state[3]:
            pending_replies.pop(key, None)
            return False
        return not message.text.strip().startswith((".", "/", "!"))


@router.message(PendingMemberReplyFilter())
async def save_member_reply_keyword(message: Message):
    key = (message.chat.id, message.from_user.id)
    state = pending_replies.pop(key, None)
    special = key in SPECIAL_PENDING
    SPECIAL_PENDING.discard(key)
    if not state:
        return
    content_type, content, caption, _expires, *for_member = state
    owner_id = int(for_member[0]) if for_member else message.from_user.id
    keyword = message.text.strip()
    if not keyword or len(keyword) > 80:
        again = ("اضف رده مميز" if special else "اضف رده") if for_member else ("اضف ردي مميز" if special else "اضف ردي")
        await message.reply(f"كلمة الرد يجب أن تكون بين حرف واحد و80 حرفاً. أعد أمر «{again}».")
        return
    await execute(
        "INSERT INTO member_replies(chat_id,user_id,keyword,content_type,content,caption,special) VALUES(?,?,?,?,?,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET keyword=excluded.keyword,content_type=excluded.content_type,"
        "content=excluded.content,caption=excluded.caption,special=excluded.special,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, owner_id, keyword.casefold(), content_type, content, caption, int(special)),
    )
    await execute(
        "INSERT OR IGNORE INTO member_reply_settings(chat_id,user_id,enabled,with_photo) VALUES(?,?,1,1)",
        (message.chat.id, owner_id),
    )
    if for_member:
        from zina.member_names import member_link

        await message.reply(
            f"{custom_emoji('✅', 2)} تم حفظ رد{' مميز ✨ لـ' if special else ''} "
            f"{member_link(owner_id, for_member[1] if len(for_member) > 1 else None)}. "
            f"كلمة الاستدعاء: {html.escape(keyword)}"
        )
        return
    enabled, with_photo = await _personal_settings(message.chat.id, message.from_user.id)
    await message.reply(
        f"{custom_emoji('✅', 2)} تم حفظ ردك{' المميز ✨' if special else ''} بنجاح. كلمة الاستدعاء: {html.escape(keyword)}"
        + ("\nيشتغل حتى لو أحد كتبها داخل كلامه." if special else ""),
        reply_markup=_personal_reply_keyboard(message.chat.id, message.from_user.id, enabled, with_photo),
    )


async def _notify_reply_owner(message: Message, owner_id: int):
    if not message.from_user or message.from_user.id == owner_id:
        return
    from zina.config import OWNER_IDS

    if owner_id in OWNER_IDS:      # طلب المطور: ما ينبهه إلا «نادي المطور» و«صيح»
        return
    requester = message.from_user
    requester_link = f'<a href="tg://user?id={requester.id}">{html.escape(requester.full_name)}</a>'
    group_link = ""
    if getattr(message.chat, "username", None):
        group_link = f"\nالمجموعة: https://t.me/{message.chat.username}/{message.message_id}"
    elif str(message.chat.id).startswith("-100"):
        group_link = f"\nالمجموعة: https://t.me/c/{str(message.chat.id)[4:]}/{message.message_id}"
    notice = f"🔔 أحدهم ناداك بكلمة ردك في {html.escape(message.chat.title or 'المجموعة')}: {requester_link}{group_link}"
    try:
        await message.bot.send_message(owner_id, notice)
    except TelegramAPIError:
        await message.answer(f"🔔 نادى {requester_link} صاحب هذا الرد.")


async def _send_profile_card(message: Message, owner_id: int, snapshot=""):
    profile = None
    try:
        profile = await message.bot.get_chat(owner_id)
    except TelegramAPIError:
        pass
    try:
        saved = json.loads(snapshot or "{}")
    except (TypeError, ValueError):
        saved = {}
    first_name = getattr(profile, "first_name", None) or saved.get("name") or str(owner_id)
    username = getattr(profile, "username", None) or saved.get("username")
    name = html.escape(first_name)
    bio = html.escape((getattr(profile, "bio", None) or "نبذة غير متوفرة")[:450])
    mention = f'<a href="tg://user?id={owner_id}">{name}</a>'
    caption = f"{custom_emoji('🌟', 3)} 👤 {mention}\n💎 يوزر: @{html.escape(username) if username else 'غير متوفر'}\n📝 النبذة: {bio}"
    _enabled, with_photo = await _personal_settings(message.chat.id, owner_id)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text=f"👤 افتح ملف {first_name}"[:64],
            url=f"https://t.me/{username}" if username else f"tg://user?id={owner_id}",
        )
    ]])
    sent = None
    if with_photo:
        try:
            photos = await message.bot.get_user_profile_photos(owner_id, limit=1)
            if photos.photos:
                sent = await message.reply_photo(
                    photos.photos[0][-1].file_id, caption=caption[:1024], reply_markup=keyboard
                )
        except TelegramAPIError:
            pass
    if sent is None:
        sent = await message.reply(caption, reply_markup=keyboard)
    return sent


async def _member_replies_page(bot, chat_id: int, page: int, owner_id: int):
    count_row = await one("SELECT COUNT(*) FROM member_replies WHERE chat_id=?", (chat_id,))
    total = count_row[0] if count_row else 0
    page_size = 40
    page_count = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(page, page_count - 1))
    records = await all_rows(
        "SELECT user_id,keyword || CASE WHEN special=1 THEN ' ✨' ELSE '' END FROM member_replies WHERE chat_id=? "
        "ORDER BY keyword COLLATE NOCASE LIMIT ? OFFSET ?",
        (chat_id, page_size, page * page_size),
    )
    lines = [f"👥 <b>ردود الأعضاء</b> ({total}) · صفحة {page + 1}/{page_count}"]
    from zina.member_names import linked_member_names

    names = await linked_member_names([int(user_id) for user_id, _keyword in records])
    lines.extend(                                   # الاسم كرابط — مش الآيدي
        f"• {names[int(user_id)]} — <code>{html.escape(keyword)}</code>"
        for user_id, keyword in records
    )
    buttons = []
    if page > 0:
        buttons.append(InlineKeyboardButton(text="⬅️ السابق", callback_data=f"mrlist:{owner_id}:{chat_id}:{page - 1}"))
    if page + 1 < page_count:
        buttons.append(InlineKeyboardButton(text="التالي ➡️", callback_data=f"mrlist:{owner_id}:{chat_id}:{page + 1}"))
    markup = InlineKeyboardMarkup(inline_keyboard=[buttons]) if buttons else None
    return "\n".join(lines), markup


@router.message(F.text.in_({".ردود الاعضاء", "ردود الاعضاء", ".ردود الأعضاء", "ردود الأعضاء"}))
async def list_member_replies(message: Message):
    if message.chat.type == "private":
        await message.reply("ردود الأعضاء تظهر داخل المجموعة.")
        return
    text, markup = await _member_replies_page(message.bot, message.chat.id, 0, message.from_user.id)
    await message.reply(text, reply_markup=markup)


@router.callback_query(F.data.startswith("mrlist:"))
async def member_reply_list_page_callback(query: CallbackQuery):
    try:
        _, owner_raw, chat_raw, page_raw = (query.data or "").split(":", 3)
        owner_id, chat_id, page = int(owner_raw), int(chat_raw), int(page_raw)
    except ValueError:
        await query.answer("زر القائمة غير صالح.", show_alert=True)
        return
    if not query.message or query.message.chat.id != chat_id or query.from_user.id != owner_id:
        await query.answer("هذه القائمة تخص صاحب الأمر فقط.", show_alert=True)
        return
    text, markup = await _member_replies_page(query.bot, chat_id, page, owner_id)
    await query.message.edit_text(text, reply_markup=markup)
    await query.answer()


@router.message(F.text.in_({".ردي", "ردي"}))
async def get_member_reply(message: Message):
    target = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    if not target:
        await message.reply("رد على العضو أو استخدم «ردي» لعرض ردك.")
        return
    enabled, _with_photo = await _personal_settings(message.chat.id, target.id)
    if not enabled:
        await message.reply("هذا الرد الشخصي معطل حالياً.")
        return
    row = await _reply_record(message, target.id)
    if not row:
        await message.reply("ليس لديه رد محفوظ." if target.id != getattr(message.from_user, "id", None) else "ليس لديك رد محفوظ.")
        return
    _keyword, content_type, content, caption = row
    await _send_saved_reply(message, content_type, content, caption, owner_id=target.id)


@router.message(F.text.in_({".إعدادات ردي", "إعدادات ردي"}))
async def personal_reply_settings_menu(message: Message):
    if not message.from_user or message.chat.type == "private":
        await message.reply("إعدادات ردك متاحة داخل المجموعة.")
        return
    enabled, with_photo = await _personal_settings(message.chat.id, message.from_user.id)
    await message.reply(
        "⚙️ إعدادات ردك الشخصي:",
        reply_markup=_personal_reply_keyboard(message.chat.id, message.from_user.id, enabled, with_photo),
    )


@router.message(F.text.in_({".تفعيل ردي", "تفعيل ردي", ".تعطيل ردي", "تعطيل ردي", ".تفعيل ردي بالصورة", "تفعيل ردي بالصورة", ".تعطيل ردي بالصورة", "تعطيل ردي بالصورة"}))
async def toggle_personal_reply(message: Message):
    if not message.from_user or message.chat.type == "private":
        await message.reply("إعدادات ردك متاحة داخل المجموعة.")
        return
    text = (message.text or "").strip().lstrip(".")
    enabled, with_photo = await _personal_settings(message.chat.id, message.from_user.id)
    value = text.startswith("تفعيل")
    if "بالصورة" in text:
        with_photo = value
    else:
        enabled = value
    await execute(
        "INSERT INTO member_reply_settings(chat_id,user_id,enabled,with_photo) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET enabled=excluded.enabled,"
        "with_photo=excluded.with_photo,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, message.from_user.id, int(enabled), int(with_photo)),
    )
    await message.reply("✅ تم تحديث إعداد ردك.")       # بدون أزرار (الأزرار بـ«إعدادات ردي»)


@router.callback_query(F.data.startswith("mr:"))
async def member_reply_settings_callback(query: CallbackQuery):
    try:
        _, chat_raw, owner_raw, field, value_raw = (query.data or "").split(":", 4)
        chat_id, owner_id, value = int(chat_raw), int(owner_raw), int(value_raw)
    except (ValueError, AttributeError):
        await query.answer("زر إعداد الرد غير صالح.", show_alert=True)
        return
    if query.from_user.id != owner_id or not query.message or query.message.chat.id != chat_id:
        await query.answer("هذه الإعدادات ليست لك.", show_alert=True)
        return
    if field not in ("enabled", "photo") or value not in (0, 1):
        await query.answer("إعداد غير صالح.", show_alert=True)
        return
    enabled, with_photo = await _personal_settings(chat_id, owner_id)
    if field == "photo":
        with_photo = bool(value)
    else:
        enabled = bool(value)
    await execute(
        "INSERT INTO member_reply_settings(chat_id,user_id,enabled,with_photo) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET enabled=excluded.enabled,with_photo=excluded.with_photo,updated_at=CURRENT_TIMESTAMP",
        (chat_id, owner_id, int(enabled), int(with_photo)),
    )
    await query.message.edit_reply_markup(
        reply_markup=_personal_reply_keyboard(chat_id, owner_id, enabled, with_photo)
    )
    await query.answer("تم تحديث إعداد ردك.")


@router.message(F.text.in_({".حذف ردي", "حذف ردي"}))
async def delete_member_reply(message: Message):
    target = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    if not target:
        await message.reply("رد على العضو الذي تريد حذف رده.")
        return
    if target.id != message.from_user.id and await power(
        message.bot, message.chat.id, message.from_user.id
    ) < ROLE_POWER["مالك"]:
        await message.reply("تقدر تحذف ردك أنت بس؛ حذف رد عضو ثاني للمالك والمالك الأساسي وفوق.")
        return
    cur = await execute(
        "DELETE FROM member_replies WHERE chat_id=? AND user_id=?",
        (message.chat.id, target.id),
    )
    await message.reply("تم حذف الرد بنجاح." if cur.rowcount else "لا يوجد رد محفوظ لهذا العضو.")


async def _send_saved_reply(message: Message, content_type: str, content: str, caption: str, owner_id=None):
    owner_id = owner_id or (int(content) if content_type == "profile" else None)
    if content_type == "profile":
        await _send_profile_card(message, owner_id, caption)
    else:
        safe_caption = html.escape(caption) if caption else None
        if content_type == "text":
            await message.reply(html.escape(content))
        else:
            method = {
                "photo": message.reply_photo,
                "video": message.reply_video,
                "video_note": message.reply_video_note,
                "animation": message.reply_animation,
                "document": message.reply_document,
                "audio": message.reply_audio,
                "voice": message.reply_voice,
                "sticker": message.reply_sticker,
            }.get(content_type)
            if not method:
                await message.reply("نوع الرد المحفوظ غير مدعوم.")
                return
            kwargs = {"caption": safe_caption} if content_type not in ("sticker", "video_note") and safe_caption else {}
            try:
                await method(content, **kwargs)
            except TelegramAPIError:
                await message.reply("تعذر إرسال الرد المحفوظ؛ ربما حُذفت الوسائط من خوادم تيليجرام.")
                return
    if owner_id:
        await _notify_reply_owner(message, owner_id)


class MemberReplyTriggerFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.text or not message.from_user or message.from_user.is_bot:
            return False
        if message.text.strip().startswith((".", "/", "!")):
            return False
        if not await _member_replies_enabled(message.chat.id):
            return False
        rows = await one(
            "SELECT user_id,content_type,content,caption FROM member_replies "
            "WHERE chat_id=? AND keyword=? COLLATE NOCASE ORDER BY updated_at DESC LIMIT 1",
            (message.chat.id, message.text.strip().casefold()),
        )
        if not rows:                                # «اضف ردي مميز»: كلمته لحالها داخل الجملة
            rows = await _special_match(message.chat.id, message.text)
        if not rows:
            return False
        enabled, _with_photo = await _personal_settings(message.chat.id, rows[0])
        return {"member_reply_row": rows} if enabled else False


async def _special_match(chat_id: int, text: str):
    from zina.handlers import _special_trigger_match

    candidates = await all_rows(
        "SELECT user_id,content_type,content,caption,keyword FROM member_replies WHERE chat_id=? AND special=1 "
        "ORDER BY LENGTH(keyword) DESC, updated_at DESC",
        (chat_id,),
    )
    for user_id, content_type, content, caption, keyword in candidates:
        if _special_trigger_match(keyword, text):
            return user_id, content_type, content, caption
    return None


@router.message(MemberReplyTriggerFilter())
async def trigger_member_reply(message: Message, member_reply_row=None):
    rows = member_reply_row
    if rows:
        await _send_saved_reply(message, rows[1], rows[2], rows[3], owner_id=rows[0])
