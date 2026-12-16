import html
import logging
import re
import time

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import (
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from zina.config import OWNER_IDS
from zina.db import execute, one
from zina.group_controls import is_feature_enabled
from zina.roles import BASIC_POWER, power

router = Router(name="developer_alerts")
logger = logging.getLogger(__name__)
LINK_RE = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{5,})/?$")
MENTION_RE = re.compile(r"(?<!\w)@([A-Za-z0-9_]{5,})")


def _link_target(value: str):
    value = (value or "").strip().lstrip("+").strip()
    if re.fullmatch(r"-100\d{5,}", value):         # آيدي القناة الخاصة (-100…)
        return int(value)
    if value.startswith("@"):
        username = value[1:]
        return "@" + username if re.fullmatch(r"[A-Za-z0-9_]{5,}", username) else None
    match = LINK_RE.fullmatch(value)
    return "@" + match.group(1) if match else None


def _user_label(user):
    name = html.escape(user.full_name if user else "غير معروف")
    if user and user.username:
        return f'{name} (@{html.escape(user.username)})'
    return name


async def _is_bot_admin(bot, chat_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, (await bot.get_me()).id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)
    except TelegramAPIError:
        return False


_ANY_ID = re.compile(r"^-?\d{6,20}$")
_PRIVATE_INVITE = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/(?:\+|joinchat/)([\w-]+)/?$")
_BAD_TARGET = ("اكتب يوزر القناة أو القروب (@username) أو رابطه أو آيديه (-100…)، "
               "أو اكتب الأمر لحاله وحوّل لي أي رسالة منه (للقنوات والقروبات الخاصة).")
_PRIVATE_HELP = ("الرابط خاص (+) وتلجرام ما يعطيني القروب منه 🙁\n"
                 "اكتب آيدي القروب بداله (اكتب /id داخل القروب ويطلع لك «آيدي المجموعة»)، أو يوزره لو عنده.")


def _any_id(value: str) -> int | None:
    """-1001234567890 / 1001234567890 / 1234567890 ← -1001234567890."""
    if not _ANY_ID.match(value):
        return None
    if value.startswith("-"):
        return int(value)
    return -int(value) if value.startswith("100") and len(value) >= 13 else int("-100" + value)


async def _private_link_chat(message: Message, invite_hash: str):
    """رابط خاص: (1) نفس القروب اللي انكتب فيه الأمر؟ (2) حسابات المساعد/نايا لو هي داخله."""
    try:
        here = await message.bot.get_chat(message.chat.id)
        link = getattr(here, "invite_link", None)
        if isinstance(link, str) and link.rstrip("/").endswith(invite_hash):
            return message.chat.id
    except Exception:  # noqa: BLE001
        pass
    try:
        from zina.developer_blocks import _resolve_private_link

        found = await _resolve_private_link(f"https://t.me/+{invite_hash}")
        if found:
            return int(found[0])
    except Exception:  # noqa: BLE001
        pass
    return None


async def _resolve_target(message: Message, key: str, raw):
    """(هدف لـ get_chat، أو None + رسالة الخطأ)."""
    if not isinstance(raw, str):
        return raw, ""
    value = raw.strip()
    target = _any_id(value) or _link_target(value)
    if target:
        return target, ""
    private = _PRIVATE_INVITE.match(value)
    if private:
        found = await _private_link_chat(message, private.group(1))
        if found:
            return found, ""
        if key == "developers" and message.chat.type in ("group", "supergroup", "channel"):
            return message.chat.id, ""             # المطور كتبه داخل قروب المطورين نفسه
        return None, _PRIVATE_HELP
    return None, _BAD_TARGET


def _is_channel_type(chat) -> bool:
    kind = getattr(chat, "type", None)
    return str(getattr(kind, "value", kind) or "") == "channel"


async def _user_can_manage(bot, chat_id: int, user_id: int) -> bool:
    if await power(bot, chat_id, user_id) >= BASIC_POWER:
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return getattr(member.status, "value", member.status) == "creator"
    except TelegramAPIError:
        return False


async def _save_destination(message: Message, key: str, raw):
    """قروب المطور: الهدف = الوجهة.
    قروب السجل/الانذارات:
      • الهدف قناة ← سجل القروب اللي انكتب فيه الأمر يوصل القناة (مثل قبل).
      • الهدف قروب ← الأمر ينكتب بالقروب الجديد (الوجهة)، والرابط للقروب القديم (المصدر):
        إنذارات القروب القديم توصل هنا — وما يحتاج تنشر رابط القروب الجديد بالقديم."""
    target, error = await _resolve_target(message, key, raw)
    if target is None:
        await message.reply(error)
        return
    try:
        chat = await message.bot.get_chat(target)
        kind = str(getattr(getattr(chat, "type", None), "value", getattr(chat, "type", "")) or "")
        if kind not in ("group", "supergroup", "channel"):
            await message.reply("الرابط يجب أن يشير إلى مجموعة أو قناة.")
            return
        source, dest = message.chat, chat
        if key == "group" and not _is_channel_type(chat):
            source, dest = chat, message.chat          # القروب الجديد (هنا) يستقبل إنذارات القروب القديم
            if chat.id == message.chat.id:
                await message.reply("اكتب الأمر داخل القروب الجديد اللي تبي توصله الإنذارات، "
                                    "وبعده رابط أو آيدي القروب القديم.")
                return
            if not await _user_can_manage(message.bot, chat.id, message.from_user.id):
                await message.reply("⛔ لازم تكون مالك القروب القديم أو الأساسي فيه وفوق عشان توصل إنذاراته هنا.")
                return
        if not await _is_bot_admin(message.bot, dest.id):
            await message.reply("يجب إضافة زينا إلى الوجهة ورفعه مشرفاً أولاً.")
            return
        if key == "group" and source.id == dest.id:
            await message.reply("اختر قناة أو قروب ثاني غير القروب نفسه.")
            return
        hello = ("📡 <b>تم الربط بإشعارات مطور زينا</b>\n"
                 "هنا يوصل: «نادي المطور»، «صيح» للمطور، إضافة زينا لقروب/قناة أو رفعها مشرفة، حظرها وإزالتها، "
                 "والمشتركين الجدد.") if key == "developers" else (
                 f"📡 <b>تم الربط بسجل {html.escape(source.title or 'المجموعة')}</b>\n"
                 "هنا يوصل: الحظر والكتم والطرد والتحذير، رفع وتنزيل الرتب، دخول وخروج الأعضاء، "
                 "تغيير اسم وصورة القروب والتثبيت، تقرير نشاط كل يوم، وتقرير نايا الأسبوعي.")
        await message.bot.send_message(dest.id, hello, disable_web_page_preview=True)
        await execute(
            "INSERT INTO developer_alert_destinations(scope,source_chat_id,target_chat_id,target_title,target_username) "
            "VALUES(?,?,?,?,?) ON CONFLICT(scope,source_chat_id) DO UPDATE SET "
            "target_chat_id=excluded.target_chat_id,target_title=excluded.target_title,target_username=excluded.target_username",
            (key, source.id if key == "group" else 0, dest.id,
             getattr(dest, "title", None) or getattr(dest, "full_name", None) or "وجهة التنبيهات",
             getattr(dest, "username", None)),
        )
        if key == "developers":
            await message.reply(f"✅ تم ضبط وجهة إشعارات المطورين بنجاح: {html.escape(dest.title or '')}")
        elif dest.id == message.chat.id:
            await message.reply(f"✅ تم! إنذارات «{html.escape(source.title or 'القروب القديم')}» بتوصل هنا.")
        else:
            await message.reply(f"✅ تم ضبط وجهة إنذارات المجموعة بنجاح: «{html.escape(dest.title or '')}».")
    except TelegramAPIError:
        await message.reply("لم أستطع الوصول إلى الوجهة. تأكد أن الرابط صحيح وأن زينا موجود فيها ومشرف.")


async def _send_owner_dm(bot, text: str):
    for owner_id in OWNER_IDS:
        try:
            await bot.send_message(owner_id, text, disable_web_page_preview=True)
        except TelegramAPIError:
            logger.info("Could not DM configured ZEENA owner %s; owner may not have started the bot", owner_id)


async def _send_dev_channel(bot, text: str) -> bool:
    row = await one(
        "SELECT target_chat_id FROM developer_alert_destinations WHERE scope='developers' AND source_chat_id=0"
    )
    if row:
        try:
            await bot.send_message(row[0], text, disable_web_page_preview=True)
            return True
        except TelegramAPIError:
            logger.exception("Could not deliver ZEENA developer alert channel notification")
    return False


async def send_group_log(bot, chat_id: int, text: str) -> bool:
    """منشور جاهز (تقرير نايا/تقرير النشاط) لقناة سجل القروب — بدون ترويسة التنبيه."""
    setting = await one("SELECT enabled FROM group_alert_settings WHERE chat_id=?", (chat_id,))
    if setting and not setting[0]:
        return False
    row = await one(
        "SELECT target_chat_id FROM developer_alert_destinations WHERE scope='group' AND source_chat_id=?",
        (chat_id,),
    )
    if not row:
        return False
    try:
        await bot.send_message(row[0], text, disable_web_page_preview=True)
        return True
    except TelegramAPIError:
        logger.info("Could not deliver group log post for %s", chat_id)
        return False


async def notify_owner_shout(bot, message: Message, target_id: int) -> None:
    """«صيح» على مطور البوت: يوصل كمان لقناة إشعارات المطور."""
    if target_id not in OWNER_IDS or not message.from_user:
        return
    chat = message.chat
    group = f'<a href="{_chat_link(chat)}">{html.escape(chat.title or "المجموعة")}</a>'
    await _send_dev_channel(bot, f"📣 <b>صيح للمطور</b>\nالمنادي: {await _format_person(bot, message.from_user)}\n"
                                 f"المجموعة: {group}")


async def notify_group_event(bot, chat, actor, target, action: str, details: str = ""):
    actor_text = _user_label(actor) + f" (<code>{actor.id}</code>)" if actor else "غير معروف"
    target_text = _user_label(target) + f" (<code>{target.id}</code>)" if target else "—"   # R58: كان «غير معروفغير محدد»
    group = f'<a href="{_chat_link(chat)}">{html.escape(chat.title or "المجموعة")}</a>'
    report = (
        f"نوع المخالفة/الإجراء: <b>{html.escape(action)}</b>\n"
        f"المنفذ: {actor_text}\n"
        f"المستهدف: {target_text}\n"
        f"المجموعة: {group}\n"
        f"آيدي المجموعة: <code>{chat.id}</code>"
    )
    if details:
        report += "\nالتفاصيل: " + html.escape(details[:500])
    # R54: لسجل القروب نفسه بس — قبل كانت توصل كمان لقروب المطورين من كل القروبات (إزعاج)
    await _group_alert(bot, chat.id, report)


async def _group_alert(bot, chat_id: int, text: str):
    setting = await one(
        "SELECT enabled FROM group_alert_settings WHERE chat_id=?",
        (chat_id,),
    )
    if setting and not setting[0]:
        return
    row = await one(
        "SELECT target_chat_id FROM developer_alert_destinations WHERE scope='group' AND source_chat_id=?",
        (chat_id,),
    )
    if not row:
        return
    owner_mentions = ""
    try:
        admins = await bot.get_chat_administrators(chat_id)
        creator = next((member.user for member in admins if getattr(member.status, "value", member.status) == "creator"), None)
        if creator:
            owner_mentions = f"<a href=\"tg://user?id={creator.id}\">مالك المجموعة</a>"
    except TelegramAPIError:
        logger.info("Could not resolve the source group creator for alert %s", chat_id)
    if not owner_mentions:
        owner_mentions = " ".join(f"<a href=\"tg://user?id={uid}\">مالك زينا</a>" for uid in OWNER_IDS)
    try:
        await bot.send_message(row[0], f"🚨 <b>تنبيه زينا</b>\n{owner_mentions}\n{text}", disable_web_page_preview=True)
    except TelegramAPIError:
        logger.exception("Could not deliver group alert for %s", chat_id)


def _chat_link(chat):
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}"
    return f"tg://openmessage?chat_id={chat.id}"


async def _format_person(bot, user):
    username = f"@{user.username}" if user.username else "لا يوجد"
    return (
        f"الاسم: {html.escape(user.full_name)}\n"
        f"المعرف: {html.escape(username)}\n"
        f"الآيدي: <code>{user.id}</code>"
    )


@router.message(F.text.regexp(r"^(?:\.)?نادي المطور$"))
async def call_developer(message: Message):
    if not message.from_user or message.chat.type == "private":
        await message.reply("استخدم الأمر داخل مجموعة.")
        return
    user = message.from_user
    chat = message.chat
    group = f'<a href="{_chat_link(chat)}">{html.escape(chat.title or "المجموعة")}</a>'
    details = await _format_person(message.bot, user)
    notice = (
        "📣 <b>نداء جديد للمطور</b>\n"
        f"المنادي: {details}\n"
        f"المجموعة: {group}\n"
        f"رابط الرسالة: <a href=\"https://t.me/c/{str(chat.id)[4:]}/{message.message_id}\">فتح النداء</a>"
        if chat.id < 0 and chat.username is None else
        "📣 <b>نداء جديد للمطور</b>\n"
        f"المنادي: {details}\nالمجموعة: {group}"
    )
    await message.reply("📨 أرسلت للمطور أنك طلبته، إن شاء الله يكون الموضوع يستاهل 😄")
    await _send_owner_dm(message.bot, notice)
    await _send_dev_channel(message.bot, notice)


# الوجهة تقدر تكون قناة أو قروب — والأمر ينكتب بالاثنين («قناة» أو «قروب»)
GROUP_SET_RE = re.compile(r"^\.?(?:ضع قروب الانذارات|ضع (?:قناة|قروب) السجل|ضع قناة الانذارات)(?:\s+(.+))?$")
DEV_SET_RE = re.compile(r"^\.?(?:ضع اشعارات المطورين|ضع (?:قناة|قروب) المطور|ضع (?:قناة|قروب) اشعارات المطور)(?:\s+(.+))?$")
GROUP_DEL_RE = re.compile(r"^\.?(?:حذف قروب الانذارات|حذف (?:قناة|قروب) السجل|حذف قناة الانذارات)$")
DEV_DEL_RE = re.compile(r"^\.?(?:حذف اشعارات المطورين|حذف (?:قناة|قروب) المطور|حذف (?:قناة|قروب) اشعارات المطور)$")
PENDING_SECONDS = 300
# (الشات، الشخص) ← (النوع، وقت الانتهاء): الأمر لحاله ← ينتظر منشور محوّل من القناة
_PENDING: dict[tuple[int, int], tuple[str, float]] = {}
_ASK_FORWARD = ("📡 حوّل لي هنا أي رسالة من القناة أو القروب (خلال 5 دقايق)، أو اكتب يوزره/رابطه/آيديه بعد الأمر.\n"
                "ولا تنسى ترفع زينا مشرفة فيه (وبالقناة بصلاحية النشر).")


async def _group_log_allowed(message: Message) -> bool:
    if not message.from_user or message.chat.type == "private":
        await message.reply("نفّذ الأمر داخل القروب الجديد اللي تبي توصله الإنذارات (أو داخل قروبك لو الوجهة قناة).")
        return False
    if await power(message.bot, message.chat.id, message.from_user.id) >= BASIC_POWER:
        return True
    try:
        member = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
        if getattr(member.status, "value", member.status) == "creator":
            return True
    except TelegramAPIError:
        pass
    await message.reply("ضبط قروب/قناة السجل متاح للمالك الأساسي ومالك المجموعة وما فوق.")
    return False


@router.message(F.text.regexp(GROUP_SET_RE))
async def set_group_alerts(message: Message):
    if not await _group_log_allowed(message):
        return
    raw = GROUP_SET_RE.match(message.text.strip()).group(1)
    if not raw:
        _PENDING[(message.chat.id, message.from_user.id)] = ("group", time.monotonic() + PENDING_SECONDS)
        await message.reply(_ASK_FORWARD)
        return
    await _save_destination(message, "group", raw)


@router.message(F.text.regexp(DEV_SET_RE))
async def set_developer_alerts(message: Message):
    if not message.from_user or message.from_user.id not in OWNER_IDS:
        await message.reply("هذا الأمر مخصص للمالك الأساسي للبوت.")
        return
    raw = DEV_SET_RE.match(message.text.strip()).group(1)
    if not raw and message.chat.type in ("group", "supergroup"):
        await _save_destination(message, "developers", message.chat.id)   # الأمر لحاله داخل قروب المطورين
        return
    if not raw:
        _PENDING[(message.chat.id, message.from_user.id)] = ("developers", time.monotonic() + PENDING_SECONDS)
        await message.reply(_ASK_FORWARD)
        return
    await _save_destination(message, "developers", raw)


@router.message(F.text.regexp(GROUP_DEL_RE))
async def remove_group_alerts(message: Message):
    if not await _group_log_allowed(message):
        return
    # من القروب القديم (يوقف إرسال إنذاراته) أو من القروب الجديد (يوقف وصولها له)
    await execute("DELETE FROM developer_alert_destinations WHERE scope='group' AND (source_chat_id=? OR target_chat_id=?)",
                  (message.chat.id, message.chat.id))
    await message.reply("🗑 تم حذف قناة/قروب سجل المجموعة.")


@router.message(F.text.regexp(DEV_DEL_RE))
async def remove_developer_alerts(message: Message):
    if not message.from_user or message.from_user.id not in OWNER_IDS:
        await message.reply("هذا الأمر مخصص للمالك الأساسي للبوت.")
        return
    await execute("DELETE FROM developer_alert_destinations WHERE scope='developers' AND source_chat_id=0")
    await message.reply("🗑 تم حذف قناة/قروب إشعارات المطور — يبقى يوصلك بالخاص مثل قبل.")


def _forwarded_chat(message: Message):
    origin = getattr(message, "forward_origin", None)
    return getattr(origin, "chat", None) or getattr(origin, "sender_chat", None) or getattr(
        message, "forward_from_chat", None)


class PendingForwardFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user or not _PENDING:
            return False
        key = (message.chat.id, message.from_user.id)
        pending = _PENDING.get(key)
        if not pending:
            return False
        if pending[1] < time.monotonic():
            _PENDING.pop(key, None)
            return False
        return _forwarded_chat(message) is not None


@router.message(PendingForwardFilter())
async def pending_forward(message: Message):
    scope, _expires = _PENDING.pop((message.chat.id, message.from_user.id))
    await _save_destination(message, scope, _forwarded_chat(message).id)


@router.message(F.text.in_({"المطور", ".المطور"}))
async def developer_profile(message: Message):
    from zina.developer_profile import shown_developer

    shown = await shown_developer()          # «تغير يوزر المطور»: المالك حدد مين يطلع هنا
    if not OWNER_IDS and not shown:
        await message.reply("لم يتم ضبط حساب المالك في إعدادات التشغيل.")
        return
    owner_id = shown[0] if shown else min(OWNER_IDS)
    try:
        try:
            user = await message.bot.get_chat(owner_id)
        except TelegramAPIError:
            if not shown:
                raise
            user = None                      # البوت ما يقدر يفتح ملفه (ما كلّمه): نعرض الاسم المحفوظ
        name = html.escape(getattr(user, "full_name", None) or getattr(user, "first_name", None)
                           or (shown[2] if shown else "") or "مطور زينا")
        bio = html.escape(getattr(user, "bio", None) or "مطوّر ZEENA")
        username = getattr(user, "username", None) or (shown[1] if shown else None)
        url = f"https://t.me/{username}" if username else f"tg://user?id={owner_id}"
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=name, url=url)
        ]])
        try:
            photos = await message.bot.get_user_profile_photos(owner_id, limit=1)
        except TelegramAPIError:
            if not shown:
                raise
            photos = None
        name_text = f'<a href="tg://user?id={owner_id}">{name}</a>' if shown else name
        caption = f"🛠️ <b>مطور زينا</b>\n{name_text}\n\n📝 <b>النبذة</b>\n{bio}"
        if photos and photos.total_count:
            await message.answer_photo(photos.photos[0][-1].file_id, caption=caption, reply_markup=keyboard)
        else:
            await message.answer(caption, reply_markup=keyboard)
    except TelegramAPIError:
        await message.reply("تعذر جلب صورة المطور أو بيانات ملفه حالياً.")


def _member_present(member) -> bool:
    status = getattr(member.status, "value", member.status)
    if status in ("member", "administrator", "creator"):
        return True
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    return False


def _admin_rights_changes(old, new) -> str:
    fields = (
        ("can_change_info", "تعديل معلومات المجموعة"),
        ("can_delete_messages", "حذف الرسائل"),
        ("can_invite_users", "دعوة الأعضاء"),
        ("can_restrict_members", "تقييد الأعضاء"),
        ("can_pin_messages", "تثبيت الرسائل"),
        ("can_promote_members", "ترقية المشرفين"),
        ("can_manage_video_chats", "إدارة المحادثات الصوتية"),
        ("can_post_messages", "نشر رسائل القناة"),
        ("can_edit_messages", "تعديل رسائل القناة"),
        ("can_manage_topics", "إدارة المواضيع"),
        ("is_anonymous", "الإشراف المجهول"),
    )
    changed = []
    for field, label in fields:
        before = getattr(old, field, None)
        after = getattr(new, field, None)
        if before != after and (before is not None or after is not None):
            changed.append(f"{label}: {'مفعّل' if after else 'معطّل'}")
    return "، ".join(changed)


@router.chat_member()
async def membership_audit(event: ChatMemberUpdated):
    chat = event.chat
    actor = event.from_user
    bot_id = (await event.bot.get_me()).id
    if actor and actor.id == bot_id:
        return

    old = event.old_chat_member
    new = event.new_chat_member
    target = new.user
    old_present = _member_present(old)
    new_present = _member_present(new)
    old_status = getattr(old.status, "value", old.status)
    new_status = getattr(new.status, "value", new.status)

    if not old_present and new_present:
        action, details = "انضمام عضو", "انضم العضو إلى المجموعة."
    elif old_present and not new_present:
        action = "مغادرة عضو" if new_status == "left" else "حظر/إزالة عضو"
        details = "غادر العضو المجموعة أو تمت إزالته منها."
    elif new_status == "administrator" and old_status != "administrator":
        action, details = "ترقية عضو إلى مشرف", "تمت ترقية العضو إلى مشرف في تيليجرام."
    elif old_status == "administrator" and new_status != "administrator":
        action, details = "تنزيل مشرف", "تم سحب صلاحيات الإشراف من العضو."
    elif old_status == "administrator" and new_status == "administrator":
        details = _admin_rights_changes(old, new)
        if not details:
            return
        action = "تعديل صلاحيات مشرف"
    elif new_status == "restricted" and old_status != "restricted":
        action, details = "تقييد/كتم عضو", "تم تقييد صلاحيات العضو."
    elif old_status == "restricted" and new_status == "member":
        action, details = "رفع تقييد عضو", "تمت إعادة صلاحيات العضو."
    else:
        return

    actor_text = _user_label(actor) + (f" (<code>{actor.id}</code>)" if actor else "غير معروف")
    target_text = _user_label(target) + f" (<code>{target.id}</code>)"
    report = (
        f"📋 <b>{html.escape(action)}</b>\n"
        f"المنفذ: {actor_text}\n"
        f"العضو: {target_text}\n"
        f"المجموعة: <a href=\"{_chat_link(chat)}\">{html.escape(chat.title or 'المجموعة')}</a>\n"
        f"آيدي المجموعة: <code>{chat.id}</code>\n"
        f"التفاصيل: {html.escape(details)}"
    )
    await _group_alert(event.bot, chat.id, report)


@router.message(F.text.in_({
    "تفعيل الانذارات", ".تفعيل الانذارات",
    "تعطيل الانذارات", ".تعطيل الانذارات",
}))
async def toggle_owner_alerts(message: Message):
    if not message.from_user or message.chat.type == "private":
        await message.reply("استخدم الأمر داخل المجموعة أو القناة.")
        return

    authorized = await power(message.bot, message.chat.id, message.from_user.id) >= BASIC_POWER
    if not authorized:
        try:
            member = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
            authorized = getattr(member.status, "value", member.status) == "creator"
        except TelegramAPIError:
            authorized = False
    if not authorized:
        await message.reply("هذا الأمر للمالك الأساسي أو مالك المجموعة/القناة فقط.")
        return

    enabled = int(message.text.strip().lstrip(".") == "تفعيل الانذارات")
    await execute(
        "INSERT INTO group_alert_settings(chat_id,enabled,updated_by) VALUES(?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, enabled, message.from_user.id),
    )
    await message.reply("✅ تم تفعيل إنذارات المالك لهذه المجموعة." if enabled else "🔕 تم تعطيل إنذارات المالك لهذه المجموعة.")


@router.message(F.new_chat_title | F.new_chat_photo | F.delete_chat_photo | F.pinned_message)
async def group_settings_audit(message: Message):
    if message.chat.type == "private":
        return
    if message.new_chat_title:
        change = "تغيير اسم المجموعة"
    elif message.new_chat_photo:
        change = "تغيير صورة المجموعة"
    elif message.delete_chat_photo:
        change = "حذف صورة المجموعة"
    else:
        change = "تثبيت رسالة"
    actor = message.from_user
    actor_text = _user_label(actor) + (f" (<code>{actor.id}</code>)" if actor else "غير معروف")
    text = (
        f"الإعداد المعدل: <b>{change}</b>\n"
        f"المنفذ: {actor_text}\n"
        f"المجموعة: <a href=\"{_chat_link(message.chat)}\">{html.escape(message.chat.title or 'المجموعة')}</a>\n"
        f"الآيدي: <code>{message.chat.id}</code>"
    )
    await _group_alert(message.bot, message.chat.id, text)          # R54: سجل القروب بس، مش قروب المطورين


class OwnerMentionFilter(BaseFilter):
    """Match only messages that mention a configured ZEENA owner.

    Keep this condition in a filter: a plain ``@router.message()`` catch-all
    would consume every update and block later routers; non-mentions must return
    False so normal command and message handlers can continue.
    """

    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.chat.type == "private":
            return False
        chat_id = getattr(message.chat, "id", None)
        if chat_id is not None and not await is_feature_enabled(chat_id, "owner_mention_monitor"):
            return False
        text = message.text or message.caption or ""
        if not text:
            return False
        # ``اهمسلي`` is a bot command; an optional legacy @username argument
        # must not be mistaken for a callout to a ZEENA owner.
        if re.match(r"^\.?اهمسلي(?:\s|$)", text.strip(), re.IGNORECASE):
            return False
        entities = (message.entities or []) + (message.caption_entities or [])
        if any(
            entity.type == "text_mention" and entity.user and entity.user.id in OWNER_IDS
            for entity in entities
        ):
            return True
        if not MENTION_RE.search(text):
            return False
        for owner_id in OWNER_IDS:
            try:
                profile = await message.bot.get_chat(owner_id)
            except TelegramAPIError:
                continue
            username = getattr(profile, "username", None)
            if username and re.search(
                rf"(?<!\w)@{re.escape(username)}(?![A-Za-z0-9_])",
                text,
                re.IGNORECASE,
            ):
                return True
        return False


@router.message(OwnerMentionFilter())
async def owner_mention_monitor(message: Message):
    details = await _format_person(message.bot, message.from_user)
    group = f'<a href="{_chat_link(message.chat)}">{html.escape(message.chat.title or "المجموعة")}</a>'
    report = f"👑 <b>تمت مناداة المالك</b>\nالمنادي: {details}\nالمجموعة: {group}"
    # طلب المطور: ما يوصله خاص إلا «نادي المطور» و«صيح» — المنشن يروح لسجل القروب بس
    await _group_alert(message.bot, message.chat.id, report)
    # Alerts are an additional side effect; continue normal group routing so
    # commands, stats, reactions, and other handlers can process this message.
    raise SkipHandler
