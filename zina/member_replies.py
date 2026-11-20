import html
import time

from aiogram import Router, F
from aiogram.filters import BaseFilter
from aiogram.types import Message
from aiogram.exceptions import TelegramAPIError

from zina.db import execute, one
from zina.roles import power, ROLE_POWER

router = Router()
pending_replies = {}
PENDING_SECONDS = 300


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


@router.message(F.text.in_({".اضف ردي", "اضف ردي"}))
async def add_member_reply(message: Message):
    if not message.from_user or message.chat.type == "private":
        await message.reply("هذا الأمر يعمل داخل المجموعة.")
        return
    if not await _member_replies_enabled(message.chat.id):
        await message.reply("إضافة الردود للأعضاء معطلة. لتفعيلها اكتب: تفعيل ردود الاعضاء")
        return
    source = message.reply_to_message
    if not source:
        await message.reply("رد على الرسالة أو الصورة التي تريد حفظها، ثم اكتب: اضف ردي")
        return
    payload = _extract_reply_payload(source)
    if not payload:
        await message.reply("نوع هذه الرسالة غير مدعوم. أرسل نصاً أو صورة أو ملفاً مدعوماً.")
        return
    pending_replies[(message.chat.id, message.from_user.id)] = (*payload, time.monotonic() + PENDING_SECONDS)
    await message.reply("أرسل الآن كلمة الرد التي ستستدعي هذه الرسالة.")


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
    if not state:
        return
    keyword = message.text.strip()
    if not keyword or len(keyword) > 80:
        await message.reply("كلمة الرد يجب أن تكون بين حرف واحد و80 حرفاً. أعد أمر «اضف ردي».")
        return
    content_type, content, caption, _expires = state
    await execute(
        "INSERT INTO member_replies(chat_id,user_id,keyword,content_type,content,caption) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET keyword=excluded.keyword,content_type=excluded.content_type,"
        "content=excluded.content,caption=excluded.caption,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, message.from_user.id, keyword.casefold(), content_type, content, caption),
    )
    await message.reply(f"تم حفظ ردك بنجاح. كلمة الاستدعاء: {html.escape(keyword)}")


@router.message(F.text.in_({".ردي", "ردي"}))
async def get_member_reply(message: Message):
    target = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    if not target:
        await message.reply("رد على العضو أو استخدم «ردي» لعرض ردك.")
        return
    row = await _reply_record(message, target.id)
    if not row:
        await message.reply("ليس لديه رد محفوظ." if target.id != getattr(message.from_user, "id", None) else "ليس لديك رد محفوظ.")
        return
    keyword, content_type, content, caption = row
    await _send_saved_reply(message, content_type, content, caption)


@router.message(F.text.in_({".حذف ردي", "حذف ردي"}))
async def delete_member_reply(message: Message):
    target = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    if not target:
        await message.reply("رد على العضو الذي تريد حذف رده.")
        return
    cur = await execute(
        "DELETE FROM member_replies WHERE chat_id=? AND user_id=?",
        (message.chat.id, target.id),
    )
    await message.reply("تم حذف الرد بنجاح." if cur.rowcount else "لا يوجد رد محفوظ لهذا العضو.")


async def _send_saved_reply(message: Message, content_type: str, content: str, caption: str):
    safe_caption = html.escape(caption) if caption else None
    if content_type == "text":
        await message.reply(html.escape(content))
        return
    method = {
        "photo": message.reply_photo,
        "video": message.reply_video,
        "animation": message.reply_animation,
        "document": message.reply_document,
        "audio": message.reply_audio,
        "voice": message.reply_voice,
        "sticker": message.reply_sticker,
    }.get(content_type)
    if not method:
        await message.reply("نوع الرد المحفوظ غير مدعوم.")
        return
    kwargs = {"caption": safe_caption} if content_type != "sticker" and safe_caption else {}
    try:
        await method(content, **kwargs)
    except TelegramAPIError:
        await message.reply("تعذر إرسال الرد المحفوظ؛ ربما حُذفت الوسائط من خوادم تيليجرام.")


class MemberReplyTriggerFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.text or not message.from_user or message.from_user.is_bot:
            return False
        if message.text.strip().startswith((".", "/", "!")):
            return False
        if not await _member_replies_enabled(message.chat.id):
            return False
        return bool(await one(
            "SELECT 1 FROM member_replies WHERE chat_id=? AND keyword=? COLLATE NOCASE LIMIT 1",
            (message.chat.id, message.text.strip().casefold()),
        ))


@router.message(MemberReplyTriggerFilter())
async def trigger_member_reply(message: Message):
    rows = await one(
        "SELECT content_type,content,caption FROM member_replies "
        "WHERE chat_id=? AND keyword=? COLLATE NOCASE ORDER BY updated_at DESC LIMIT 1",
        (message.chat.id, message.text.strip().casefold()),
    )
    if rows:
        await _send_saved_reply(message, rows[0], rows[1], rows[2])
