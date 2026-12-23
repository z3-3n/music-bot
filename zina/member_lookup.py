"""أوامر «عن عضو ثاني» — بالرد على رسالته أو بيوزره (أو آيديه).

رده · رتبته · تفاعله/تفاعلي · اسمه · لقبه · نبذته · نقاطه · سمعته · رصيده
(لقبه = لقب المشرف بالقروب، أو وسام العضو العادي)

العضو ينذكر دايماً باسمه كرابط لحسابه — مش @يوزر ولا آيدي.
"""
import html
import re

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import Message, User

from zina.db import one
from zina.member_names import member_link

router = Router()

COMMANDS = ("رده", "رتبته", "صلاحياته", "تفاعله", "تفاعلي", "اسمه", "لقبه", "نبذته", "بايوه", "نقاطه", "سمعته", "رصيده")
SELF_ONLY = {"تفاعلي"}                                  # «تفاعلي» ← تفاعلك أنت دايماً
PATTERN = re.compile(rf"^\.?({'|'.join(COMMANDS)})(?:\s+(.*))?$", re.S)
# بعد الأمر: لا شي (مع رد)، أو يوزر/آيدي بس — عشان «اسمه احمد» و«رده كان حلو» بالسوالف ما تنمسك.
TARGET_ONLY = re.compile(r"^(?:@[A-Za-z0-9_]{5,32}|[1-9][0-9]{4,19})$")
HINT = "رد على رسالة العضو أو اكتب يوزره، مثل: {cmd} @user"


async def _directory_user(username: str) -> User | None:
    """يوزر شافه البوت في أي قروب (النقاط والرصيد عامة بين القروبات)."""
    row = await one(
        "SELECT user_id,username,display_name FROM user_group_directory "
        "WHERE username=? COLLATE NOCASE ORDER BY updated_at DESC LIMIT 1",
        (username,),
    )
    if not row:
        return None
    return User(id=row[0], is_bot=False, first_name=row[2] or "عضو", username=row[1] or username)


async def target_of(m: Message, command: str) -> User | None:
    from zina.member_targets import _USERNAME_PATTERN, resolve_member_target

    if command in SELF_ONLY:
        return m.from_user
    target = await resolve_member_target(m)
    if target:
        return target
    match = _USERNAME_PATTERN.search(m.text or "")
    if match:
        return await _directory_user(match.group(1))
    return None


def is_lookup_command(text: str) -> bool:
    """فحص نصي بس (لنايا): «رتبته» لحالها أو معها يوزر/آيدي ← أمر مش سالفة."""
    match = PATTERN.match((text or "").strip())
    if not match:
        return False
    rest = (match.group(2) or "").strip()
    return not rest or (match.group(1) not in SELF_ONLY and bool(TARGET_ONLY.match(rest)))


def _command_of(m: Message) -> str | None:
    match = PATTERN.match((m.text or "").strip())
    if not match:
        return None
    command, rest = match.group(1), (match.group(2) or "").strip()
    if not rest:
        return command
    if command in SELF_ONLY:
        return None
    if TARGET_ONLY.match(rest):
        return command
    mentions = [e for e in (m.entities or []) if getattr(e, "type", None) in ("text_mention", "mention")]
    if mentions and len(mentions) == 1:
        entity = mentions[0]
        text = (m.text or "").strip()
        tail = text[:entity.offset].strip() + text[entity.offset + entity.length:].strip()
        if PATTERN.match(tail) and not (PATTERN.match(tail).group(2) or "").strip():
            return command                                  # «رتبته <اسم عليه منشن>»
    return None


class AboutMemberFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return bool(message.from_user and not message.from_user.is_bot and _command_of(message))


@router.message(AboutMemberFilter())
async def about_member(m: Message):
    command = _command_of(m)
    if m.chat.type == "private":
        await m.reply("هذا الأمر يعمل داخل المجموعة.")
        return
    target = await target_of(m, command)
    if not target:
        if "@" in (m.text or ""):
            await m.reply("ما لقيت صاحب اليوزر ذا 🤷‍♀️ خلّه يكتب بالقروب أو رد على رسالته.")
        else:
            await m.reply(HINT.format(cmd=command))
        return
    await HANDLERS[command](m, target)


async def _reply(m: Message, target: User):
    from zina import member_replies

    enabled, _with_photo = await member_replies._personal_settings(m.chat.id, target.id)
    row = await member_replies._reply_record(m, target.id)
    if not row:
        await m.reply(f"{member_link(target.id, target.full_name)} ما عنده رد محفوظ.")
        return
    if not enabled:
        await m.reply(f"رد {member_link(target.id, target.full_name)} معطل حالياً.")
        return
    _keyword, content_type, content, caption = row
    await member_replies._send_saved_reply(m, content_type, content, caption, owner_id=target.id)


async def _rank(m: Message, target: User):
    from zina.rank_commands import send_rank_card

    await send_rank_card(m, target)


async def _interaction(m: Message, target: User):
    stats = await one("SELECT messages FROM stats WHERE chat_id=? AND user_id=?", (m.chat.id, target.id))
    total = await one("SELECT COALESCE(SUM(messages),0) FROM stats WHERE chat_id=?", (m.chat.id,))
    messages = int(stats[0]) if stats else 0
    total_messages = int(total[0]) if total else 0
    share = f"{(messages * 100 / total_messages):.1f}%" if total_messages else "0%"
    await m.reply(
        f"📊 تفاعل {member_link(target.id, target.full_name)}\n"
        f"💬 الرسائل: <b>{messages:,}</b>\n📈 نسبته من القروب: <b>{share}</b>"
    )


async def _fresh_user(m: Message, target: User) -> User:
    try:
        return (await m.bot.get_chat_member(m.chat.id, target.id)).user
    except TelegramAPIError:
        return target


async def _name(m: Message, target: User):
    user = await _fresh_user(m, target)
    value = user.first_name or "غير معروف"
    await m.reply(f"👤 اسم {member_link(target.id, user.full_name)}: <b>{html.escape(value)}</b>")


async def title_info(m: Message, target: User):
    """(الحالة، اللقب/الوسام، العضو) — لقب المشرف/المالك (custom_title) أو وسام العضو العادي (tag — Bot API 9.5).
    aiogram الحالية تقرا الحقول الجديدة كحقول إضافية، فنقراها بـgetattr.
    احتياط: الرسالة اللي ردّيت عليها فيها sender_tag (وسام/لقب مرسلها) لو ما قدرنا نجيب العضو."""
    try:
        member = await m.bot.get_chat_member(m.chat.id, target.id)
    except TelegramAPIError:
        member = None
    replied = m.reply_to_message
    sender_tag = None
    if replied and replied.from_user and replied.from_user.id == target.id:
        sender_tag = getattr(replied, "sender_tag", None)
    status = getattr(member, "status", None)
    if status in ("creator", "administrator"):
        return status, getattr(member, "custom_title", None) or sender_tag, member
    if status in ("left", "kicked"):
        return status, None, member
    return status, getattr(member, "tag", None) or sender_tag, member


async def _title(m: Message, target: User, you: bool = False):
    """«لقبه» (you=False) و«لقبي» (you=True)."""
    status, value, member = await title_info(m, target)
    link = member_link(target.id, member.user.full_name if member else target.full_name)
    shown = f"<b>{html.escape(value)}</b>" if value else ""
    if status in ("creator", "administrator"):
        role = "المالك" if status == "creator" else "المشرف"
        word = "مالك القروب" if status == "creator" else "مشرف"
        if you:
            text = f"🏷 لقبك بالقروب: {shown}" if value else f"🛡 أنت {word} بس ما عندك لقب."
        else:
            text = f"🏷 لقب {role} {link}: {shown}" if value else f"🛡 {link} {word} بس ما عنده لقب."
    elif status in ("left", "kicked"):
        text = f"{link} مو موجود بالقروب."
    elif value:
        text = f"🎖 وسامك: {shown}" if you else f"🎖 وسام {link}: {shown}"
    elif member is None:
        text = "ما قدرت أعرف لقبك الحين 🤷‍♀️" if you else f"ما قدرت أعرف لقب {link} الحين 🤷‍♀️"
    else:
        text = "👤 أنت عضو وما عندك وسام." if you else f"👤 {link} عضو وما عنده وسام."
    await m.reply(text)


async def _bio(m: Message, target: User):
    from zina.profile_commands import _send_bio

    await _send_bio(m, target)


async def _global_points(target_id: int) -> int:
    row = await one("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (target_id,))
    return int(row[0]) if row else 0


async def _points(m: Message, target: User):
    await m.reply(f"⭐ نقاط {member_link(target.id, target.full_name)} العالمية: {await _global_points(target.id)}")


async def _reputation(m: Message, target: User):
    points = await _global_points(target.id)
    await m.reply(f"🌟 سمعة {member_link(target.id, target.full_name)} وتفاعله العالمي: {points} نقطة")


async def _balance(m: Message, target: User):
    from zina.bank import format_balance

    points = await _global_points(target.id)
    await m.reply(f"🏦 رصيد {member_link(target.id, target.full_name)} بالبنك: <b>{format_balance(points)}</b> نقطة")


HANDLERS = {
    "رده": _reply,
    "رتبته": _rank, "صلاحياته": _rank,
    "تفاعله": _interaction, "تفاعلي": _interaction,
    "اسمه": _name, "لقبه": _title,
    "نبذته": _bio, "بايوه": _bio,
    "نقاطه": _points, "سمعته": _reputation, "رصيده": _balance,
}
