"""Private, persistent group whispers with sender controls and recipient-only reading."""
import html
import json
import logging
import random
import re
import time
from collections import defaultdict, deque

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageEntity,
)

from zina.db import all_rows, execute, one
from zina.extra import _ai as _AI
from zina.extra import _ai_model as _AI_MODEL
from zina.member_targets import resolve_member_target
from zina.roles import ROLE_POWER, power

router = Router(name="whispers")
logger = logging.getLogger(__name__)
_RANDOM_WHISPER_TTL = 5 * 60
_RANDOM_WHISPER_FALLBACKS = (
    "يا زين حضورك، حتى اليوم العادي معك يصير له طعم ثاني.",
    "ضحكتك تسوي في الخاطر فرحة ما تحتاج موعد.",
    "لا تغيب كثير، للمجموعة وحشة من دون سوالفك.",
    "يا صاحبي، خذها بهون؛ كل تعب وله آخر.",
    "عادك من الناس اللي يخلّوا المكان أونس بمجرد ما يدخلوا.",
    "لو كان للراحة صوت، كان يشبه سلامك.",
)
_whisper_rate = defaultdict(deque)
_INPUT_STATES = ("awaiting_text", "awaiting_media", "editing_text", "editing_media")

# Message ids in the sender's private chat that reveal a whisper's content
# (the sender's own input plus the bot's preview). They are removed once the
# sender confirms sending so the content does not linger in the sender's chat.
_SENDER_TRAIL: dict[int, list[int]] = {}


def _remember_trail(whisper_id: int, *message_ids) -> None:
    trail = _SENDER_TRAIL.setdefault(whisper_id, [])
    for message_id in message_ids:
        if isinstance(message_id, int) and message_id not in trail:
            trail.append(message_id)
    del trail[:-20]


async def _persist_trail(whisper_id: int, *message_ids) -> None:
    """نفس _remember_trail بس ينحفظ بالقاعدة كمان — عشان لو البوت رجع اشتغل قبل الإرسال ينحذف المحتوى برضو."""
    _remember_trail(whisper_id, *message_ids)
    for message_id in message_ids:
        if isinstance(message_id, int):
            try:
                await execute("INSERT OR IGNORE INTO whisper_trail(whisper_id,message_id) VALUES(?,?)",
                              (whisper_id, message_id))
            except Exception:  # noqa: BLE001 — الحذف من الذاكرة يكفي لو القاعدة ما زبطت
                logger.debug("whisper trail persist failed", exc_info=True)


async def _wipe_sender_trail(bot, sender_id: int, whisper_id: int, *extra_ids) -> None:
    ids = list(_SENDER_TRAIL.pop(whisper_id, []))
    try:
        rows = await all_rows("SELECT message_id FROM whisper_trail WHERE whisper_id=? ORDER BY message_id",
                              (whisper_id,))
        await execute("DELETE FROM whisper_trail WHERE whisper_id=?", (whisper_id,))
    except Exception:  # noqa: BLE001
        rows = []
    ids.extend(row[0] for row in rows if row[0] not in ids)
    ids.extend(i for i in extra_ids if isinstance(i, int) and i not in ids)
    for message_id in ids:
        try:
            await bot.delete_message(sender_id, message_id)
        except (TelegramAPIError, AttributeError, TypeError):
            logger.info("Could not remove whisper trail message %s", message_id)
_WHISPER_FIELDS = (
    "id", "group_id", "group_name", "sender_id", "recipient_id", "sender_name", "sender_username",
    "recipient_name", "recipient_username", "state", "content_type", "text_content",
    "media_file_id", "caption", "entities_json", "pending_content_type", "pending_text",
    "pending_media_file_id", "pending_caption", "pending_entities_json", "notification_message_id",
    "read_message_id", "sent_at", "read_at", "expires_at",
    "group_notification_message_id", "group_warning_sent", "locked",
)


def _row_dict(row):
    return dict(zip(_WHISPER_FIELDS, row)) if row else None


def _type_keyboard(whisper_id: int, *, editing=False):
    action = "edit_type" if editing else "type"
    rows = [[
        InlineKeyboardButton(text="✉️ همسة نصية", callback_data=f"wh:{action}:{whisper_id}:t"),
        InlineKeyboardButton(text="📎 همسة وسائط", callback_data=f"wh:{action}:{whisper_id}:m"),
    ]]
    if editing:
        rows.append([
            InlineKeyboardButton(text="⏹ إلغاء التعديل", callback_data=f"wh:cancel_edit:{whisper_id}"),
            InlineKeyboardButton(text="🗑 حذف الهمسة", callback_data=f"wh:delete:{whisper_id}"),
        ])
    else:
        rows.append([InlineKeyboardButton(text="🗑 حذف الهمسة", callback_data=f"wh:delete:{whisper_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _input_keyboard(whisper_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⏹ إيقاف الإدخال", callback_data=f"wh:cancel_input:{whisper_id}"),
        InlineKeyboardButton(text="🗑 حذف الهمسة", callback_data=f"wh:delete:{whisper_id}"),
    ]])


def _private_whisper_keyboard(bot_username: str, whisper_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="📩 أرسلها للبوت بالخاص",
            url=f"https://t.me/{bot_username}?start=whisper_{whisper_id}",
        ),
        InlineKeyboardButton(text="⏹ إلغاء", callback_data=f"wh:cancel_input:{whisper_id}"),
    ]])


def _owner_keyboard(whisper):
    wid = whisper["id"]
    state = whisper["state"]
    if state == "confirm_edit":
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ تأكيد التعديل", callback_data=f"wh:confirm_edit:{wid}"),
            InlineKeyboardButton(text="❌ إلغاء", callback_data=f"wh:cancel_edit:{wid}"),
        ]])
    rows = []
    if state == "draft_ready":
        rows.append([
            InlineKeyboardButton(text="🔵 إرسال الهمسة", callback_data=f"wh:send:{wid}"),
            InlineKeyboardButton(text="🟢 تعديل الهمسة", callback_data=f"wh:edit:{wid}"),
        ])
    elif state == "sent":
        rows.append([InlineKeyboardButton(text="🟢 تعديل الهمسة", callback_data=f"wh:edit:{wid}")])
    if state in ("draft_ready", "sent", "choosing_type", "awaiting_text", "awaiting_media"):
        rows.append([InlineKeyboardButton(text="🗑 حذف الهمسة", callback_data=f"wh:delete:{wid}")])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def _recipient_keyboard(whisper):
    wid = whisper["id"]
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👁️ رؤية الهمسة", callback_data=f"wh:read:{wid}")
    ]])


# صندوق التنبيه بتلجرام (show_alert) يشيل 200 حرف بالكثير
POPUP_MAX = 200


def _reads_in_group(whisper) -> bool:
    """الهمسة النصية تنقرا بالقروب نفسه بصندوق ما يشوفه إلا المستلم (الطويلة صفحات). الوسائط ← الخاص."""
    text = (whisper.get("text_content") if hasattr(whisper, "get") else whisper["text_content"]) or ""
    return whisper["content_type"] == "text" and bool(text.strip())


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _pages(text: str, limit: int = POPUP_MAX) -> list[str]:
    """يقسم النص لصفحات كل وحدة تدخل صندوق تلجرام (200) — يقص عند المسافة/السطر لو قدر، والنص نفسه ما يتغير."""
    text = text or ""
    pages = []
    while _utf16_len(text) > limit:
        cut = 0
        for i in range(1, len(text) + 1):
            if _utf16_len(text[:i]) > limit:
                break
            cut = i
        head = text[:cut]
        space = max(head.rfind("\n"), head.rfind(" "))
        if space >= cut // 2:
            cut = space + 1
        pages.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text or not pages:
        pages.append(text)
    return pages


_PAGE_CURSOR: dict[tuple[int, int], int] = {}


def _next_page(whisper, user_id: int) -> str:
    """كل ضغطة تفتح الصفحة اللي بعدها، وبعد الأخيرة ترجع للأولى."""
    pages = _pages(whisper["text_content"] or "")
    key = (whisper["id"], user_id)
    index = _PAGE_CURSOR.get(key, 0) % len(pages)
    _PAGE_CURSOR[key] = (index + 1) % len(pages)
    if len(_PAGE_CURSOR) > 5000:
        _PAGE_CURSOR.pop(next(iter(_PAGE_CURSOR)))
    return pages[index]


def _read_button_text(whisper) -> str:
    count = len(_pages(whisper["text_content"] or "")) if _reads_in_group(whisper) else 1
    return "👁️ رؤية الهمسة" if count <= 1 else f"👁️ رؤية الهمسة ({count} صفحات)"


def _back_label(whisper) -> str:
    """زر الرد يبين اسم المرسل (مو اليوزر)."""
    name = " ".join(str(whisper["sender_name"] or "").split()) or "المرسل"
    return f"💌 اهمس لـ {name}"[:64]


def _whisper_back_button(bot_username: str, whisper):
    """«💌 اهمس لـ المرسل»: يودّي لخاص البوت ويبدأ همسة جديدة للمرسل."""
    return InlineKeyboardButton(text=_back_label(whisper), url=f"https://t.me/{bot_username}?start=whisper_to_{whisper['id']}")


def _group_recipient_keyboard(bot_username: str, whisper_id: int, whisper=None, *, read=False):
    rows = []
    if whisper is not None and _reads_in_group(whisper):
        rows.append([InlineKeyboardButton(text=_read_button_text(whisper), callback_data=f"wh:read:{whisper_id}")])
    elif not read:
        rows.append([InlineKeyboardButton(
            text="👁️ رؤية الهمسة",
            url=f"https://t.me/{bot_username}?start=whisper_read_{whisper_id}",
        )])
    if whisper is not None and bot_username:
        rows.append([_whisper_back_button(bot_username, whisper)])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def _after_read_keyboard(whisper):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=_back_label(whisper), callback_data=f"wh:reply:{whisper['id']}")
    ]])


async def _get_whisper(whisper_id: int):
    row = await one(
        "SELECT id,group_id,group_name,sender_id,recipient_id,sender_name,sender_username,"
        "recipient_name,recipient_username,state,content_type,text_content,media_file_id,caption,entities_json,"
        "pending_content_type,pending_text,pending_media_file_id,pending_caption,pending_entities_json,"
        "notification_message_id,read_message_id,sent_at,read_at,expires_at,"
        "group_notification_message_id,group_warning_sent,locked "
        "FROM whispers WHERE id=?",
        (whisper_id,),
    )
    return _row_dict(row)


async def _set_input_session(user_id: int, whisper_id: int) -> None:
    await execute(
        "INSERT INTO whisper_input_sessions(user_id,whisper_id,created_at) VALUES(?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET whisper_id=excluded.whisper_id,created_at=excluded.created_at",
        (user_id, whisper_id, time.time()),
    )


async def _clear_input_session(user_id: int, whisper_id: int | None = None) -> None:
    if whisper_id is None:
        await execute("DELETE FROM whisper_input_sessions WHERE user_id=?", (user_id,))
    else:
        await execute(
            "DELETE FROM whisper_input_sessions WHERE user_id=? AND whisper_id=?",
            (user_id, whisper_id),
        )


async def _active_input_whisper(user_id: int):
    row = await one(
        "SELECT w.id,w.state,w.expires_at,w.sent_at,w.group_id "
        "FROM whisper_input_sessions s JOIN whispers w ON w.id=s.whisper_id "
        "WHERE s.user_id=?",
        (user_id,),
    )
    if not row or row[1] not in _INPUT_STATES:
        await _clear_input_session(user_id)
        return None
    if row[2] and row[2] < time.time():
        fallback = ("sent" if row[3] else "draft_ready") if row[1].startswith("editing_") else "choosing_type"
        await execute(
            "UPDATE whispers SET state=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (fallback, row[0]),
        )
        await _clear_input_session(user_id, row[0])
        return None
    return row


async def _delete_delivery_messages(bot, whisper) -> bool:
    """Try to retract only this whisper's notification and revealed content."""
    deliveries = (
        (whisper["recipient_id"], whisper["notification_message_id"]),
        (whisper["recipient_id"], whisper["read_message_id"]),
        (whisper["group_id"], whisper["group_notification_message_id"]),
    )
    for chat_id, message_id in deliveries:
        if not message_id:
            continue
        try:
            await bot.delete_message(chat_id, message_id)
        except TelegramAPIError as error:
            # A previous retry may already have removed that message.
            if "message to delete not found" in str(error).casefold():
                continue
            logger.warning("Could not retract whisper %s message %s: %s", whisper["id"], message_id, error)
            return False
    return True


def _serialize_entities(entities):
    return json.dumps(
        [entity.model_dump(mode="json", exclude_none=True) for entity in (entities or [])],
        ensure_ascii=False,
    )


def _message_entities(raw: str):
    try:
        values = json.loads(raw or "[]")
        return [MessageEntity.model_validate(value) for value in values]
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def _extract_message_content(message: Message):
    if message.photo:
        item = max(message.photo, key=lambda photo: photo.width * photo.height)
        return "photo", "", item.file_id, message.caption or "", _serialize_entities(message.caption_entities)
    for content_type, attr in (
        ("video", "video"), ("video_note", "video_note"), ("audio", "audio"),
        ("voice", "voice"), ("document", "document"), ("animation", "animation"),
    ):
        media = getattr(message, attr, None)
        if media:
            return content_type, "", media.file_id, message.caption or "", _serialize_entities(message.caption_entities)
    sticker = getattr(message, "sticker", None)
    if sticker:
        # Reusing Telegram's sticker file_id preserves animated TGS/WebM stickers and custom emoji.
        return "sticker", "", sticker.file_id, "", "[]"
    if message.text:
        return "text", message.text, None, "", _serialize_entities(message.entities)
    return None


async def _send_content(bot, chat_id: int, content_type: str, text: str, file_id, caption: str, entities_json="[]"):
    entities = _message_entities(entities_json)
    if content_type == "text":
        return await bot.send_message(
            chat_id, text, entities=entities or None, parse_mode=None
        )
    method = {
        "photo": bot.send_photo,
        "video": bot.send_video,
        "video_note": bot.send_video_note,
        "audio": bot.send_audio,
        "voice": bot.send_voice,
        "document": bot.send_document,
        "animation": bot.send_animation,
        "sticker": bot.send_sticker,
    }.get(content_type)
    if not method or not file_id:
        raise ValueError("Unsupported whisper media type")
    kwargs = {"chat_id": chat_id, content_type: file_id}
    if caption and content_type != "video_note":
        kwargs["caption"] = caption
        kwargs["caption_entities"] = entities or None
        kwargs["parse_mode"] = None
    return await method(**kwargs)


async def _send_owner_preview(bot, whisper) -> bool:
    """Show a private text preview with its original Telegram entities."""
    try:
        if whisper["state"] == "confirm_edit":
            text = whisper["pending_text"] or ""
            entities_json = whisper["pending_entities_json"] or "[]"
            heading = f"✏️ معاينة التعديل على الهمسة #{whisper['id']}"
        else:
            text = whisper["text_content"] or ""
            entities_json = whisper["entities_json"] or "[]"
            heading = f"💌 همسة إلى {html.escape(whisper['recipient_name'])} في المجموعة"
        head = await bot.send_message(whisper["sender_id"], heading)
        preview = await _send_content(
            bot, whisper["sender_id"], "text", text, None, "", entities_json
        )
        await _persist_trail(whisper["id"], getattr(head, "message_id", None), getattr(preview, "message_id", None))
        keyboard = _owner_keyboard(whisper)
        if keyboard:
            await preview.edit_reply_markup(reply_markup=keyboard)
        return True
    except TelegramAPIError:
        logger.info("Could not send whisper preview to sender %s", whisper["sender_id"])
        return False


async def _send_owner_media_preview(bot, whisper) -> bool:
    try:
        if whisper["state"] == "confirm_edit":
            kind = whisper["pending_content_type"]
            file_id = whisper["pending_media_file_id"]
            caption = whisper["pending_caption"] or ""
            entities_json = whisper["pending_entities_json"] or "[]"
            heading = f"✏️ معاينة التعديل على الهمسة #{whisper['id']}"
        else:
            kind = whisper["content_type"]
            file_id = whisper["media_file_id"]
            caption = whisper["caption"] or ""
            entities_json = whisper["entities_json"] or "[]"
            heading = f"💌 همسة إلى {html.escape(whisper['recipient_name'])} في المجموعة"
        head = await bot.send_message(whisper["sender_id"], heading)
        preview = await _send_content(
            bot, whisper["sender_id"], kind, "", file_id, caption, entities_json
        )
        await _persist_trail(whisper["id"], getattr(head, "message_id", None), getattr(preview, "message_id", None))
        keyboard = _owner_keyboard(whisper)
        if keyboard:
            await preview.edit_reply_markup(reply_markup=keyboard)
        return True
    except TelegramAPIError:
        logger.info("Could not send whisper media preview to sender %s", whisper["sender_id"])
        return False


async def _send_sent_card(bot, whisper, note: str = "") -> None:
    """بطاقة بدون محتوى لهمسة مرسلة (تعديل/حذف) — المحتوى ما يرجع يظهر عند المرسل."""
    try:
        await bot.send_message(
            whisper["sender_id"],
            (note or f"💌 همستك #{whisper['id']} إلى {html.escape(whisper['recipient_name'])} مرسلة.")
            + "\nحُذف محتواها من هنا للخصوصية.",
            reply_markup=_owner_keyboard({**whisper, "state": "sent"}),
        )
    except TelegramAPIError:
        logger.info("Could not send whisper card %s", whisper["id"])


async def _present_whisper(bot, whisper) -> bool:
    if whisper["state"] == "confirm_edit" and whisper["pending_content_type"] == "text":
        return await _send_owner_preview(bot, whisper)
    if whisper["state"] != "confirm_edit" and whisper["content_type"] == "text":
        return await _send_owner_preview(bot, whisper)
    return await _send_owner_media_preview(bot, whisper)


async def _whispers_enabled(chat_id: int) -> bool:
    row = await one(
        "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='whispers'",
        (chat_id,),
    )
    return bool(row[0]) if row else True


@router.message(F.text.in_({".تفعيل اهمس", "تفعيل اهمس"}))
async def enable_whispers(message: Message):
    if not message.from_user or message.chat.type == "private" or await power(
        message.bot, message.chat.id, message.from_user.id
    ) < ROLE_POWER["مدير"]:
        await message.answer("تفعيل الهمسات متاح للمدير والرتب الأعلى داخل المجموعة.")
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'whispers',1,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=1,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, message.from_user.id),
    )
    await message.answer("✅ تم تفعيل الهمسات في هذه المجموعة.")


@router.message(F.text.in_({".تعطيل اهمس", "تعطيل اهمس"}))
async def disable_whispers(message: Message):
    if not message.from_user or message.chat.type == "private" or await power(
        message.bot, message.chat.id, message.from_user.id
    ) < ROLE_POWER["مدير"]:
        await message.answer("تعطيل الهمسات متاح للمدير والرتب الأعلى داخل المجموعة.")
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'whispers',0,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=0,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, message.from_user.id),
    )
    await message.answer("⛔ تم تعطيل الهمسات في هذه المجموعة.")


# ═══════════ «حد الهمسات N» + «استثناء همسات» — للمدير والرتب الأعلى ═══════════
_RATE_CMD = re.compile(r"^\.?حد\s+(?:الهمسات|الهمس)(?:\s+(\S+))?\s*$")
_EXEMPT_CMD = re.compile(r"^\.?(الغاء\s+|إلغاء\s+)?استثناء\s+(?:الهمسات|همسات|من\s+حد\s+الهمسات)(?:\s+.*)?$")
_EXEMPT_LIST = {"المستثنين من الهمسات", "المستثنين من حد الهمسات", "مستثنين الهمسات"}
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


async def _can_manage_whispers(message: Message) -> bool:
    return bool(message.from_user) and message.chat.type != "private" and await power(
        message.bot, message.chat.id, message.from_user.id
    ) >= ROLE_POWER["مدير"]


@router.message(F.text.regexp(_RATE_CMD))
async def whisper_rate_command(message: Message):
    if not await _can_manage_whispers(message):
        await message.answer("حد الهمسات متاح للمدير والرتب الأعلى داخل المجموعة.")
        return
    raw = (_RATE_CMD.match(message.text.strip()).group(1) or "").translate(_ARABIC_DIGITS)
    if not raw:
        await message.reply(f"حد الهمسات الحالي: {await _rate_limit(message.chat.id)} في الدقيقة لكل عضو.")
        return
    if not raw.isdigit() or not 1 <= int(raw) <= MAX_RATE_PER_MINUTE:
        await message.reply(f"⚠️ اكتب رقم من 1 إلى {MAX_RATE_PER_MINUTE}، مثل: حد الهمسات 10")
        return
    await execute(
        "INSERT INTO whisper_rate_settings(chat_id,per_minute,updated_by) VALUES(?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET per_minute=excluded.per_minute,"
        "updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, int(raw), message.from_user.id),
    )
    await message.reply(f"✅ تم تعديل حد الهمسات إلى {int(raw)} في الدقيقة")


@router.message(F.text.regexp(_EXEMPT_CMD))
async def whisper_exempt_command(message: Message):
    if not await _can_manage_whispers(message):
        await message.answer("استثناء الهمسات متاح للمدير والرتب الأعلى داخل المجموعة.")
        return
    target = await resolve_member_target(message)
    if not target:
        await message.reply("رد على رسالة العضو أو اكتب يوزره أو الآيدي بعد الأمر.")
        return
    removing = bool(_EXEMPT_CMD.match(message.text.strip()).group(1))
    name = html.escape(" ".join((target.full_name or "").split()) or "العضو")
    if removing:
        await execute("DELETE FROM whisper_rate_exempt WHERE chat_id=? AND user_id=?", (message.chat.id, target.id))
        await message.reply(f"⛔ تم إلغاء استثناء {name} من حد الهمسات")
        return
    await execute(
        "INSERT INTO whisper_rate_exempt(chat_id,user_id,user_name,added_by) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET user_name=excluded.user_name,added_by=excluded.added_by",
        (message.chat.id, target.id, target.full_name, message.from_user.id),
    )
    _whisper_rate.pop((message.chat.id, target.id), None)
    await message.reply(f"✅ تم استثناء {name} من حد الهمسات")


@router.message(F.text.func(lambda t: (t or "").strip().lstrip(".") in _EXEMPT_LIST))
async def whisper_exempt_list(message: Message):
    if not await _can_manage_whispers(message):
        await message.answer("القائمة متاحة للمدير والرتب الأعلى داخل المجموعة.")
        return
    rows = await all_rows(
        "SELECT user_id,user_name FROM whisper_rate_exempt WHERE chat_id=? ORDER BY created_at",
        (message.chat.id,),
    )
    if not rows:
        await message.reply("ما فيه أحد مستثنى من حد الهمسات.")
        return
    lines = [f"{i}. {_user_link(uid, name)}" for i, (uid, name) in enumerate(rows, 1)]
    await message.reply("🔓 <b>المستثنين من حد الهمسات</b>\n" + "\n".join(lines))


# ═══════════ «قفل همستي» / «فتح همستي» / «حذف همستي» — على آخر همسة سواها صاحب الأمر بهالقروب ═══════════
LOCK_MY_WHISPER = {"قفل همستي"}
UNLOCK_MY_WHISPER = {"فتح همستي"}
DELETE_MY_WHISPER = {"حذف همستي", "مسح همستي"}
MY_WHISPER_COMMANDS = LOCK_MY_WHISPER | UNLOCK_MY_WHISPER | DELETE_MY_WHISPER
LOCKED_TEXT = "🔒 الهمسة مقفولة من المرسل، ما تنقرا إلا لما يفتحها."


def _my_whisper_command(text: str | None) -> str:
    clean = " ".join((text or "").strip().lstrip(".").split())
    return clean if clean in MY_WHISPER_COMMANDS else ""


async def _last_whisper_of(chat_id: int, sender_id: int):
    """آخر همسة فيها محتوى سواها العضو بهالقروب (مرسلة أو جاهزة للإرسال)."""
    row = await one(
        "SELECT id FROM whispers WHERE group_id=? AND sender_id=? AND content_type IS NOT NULL "
        "AND state NOT IN ('deleted','cancelled') ORDER BY id DESC LIMIT 1",
        (chat_id, sender_id),
    )
    return await _get_whisper(row[0]) if row else None


async def _refresh_group_card(bot, whisper) -> None:
    """يحدّث بطاقة الهمسة بالقروب (يبين 🔒 لو مقفولة) — لو لسا ما انقرت."""
    if not whisper["group_notification_message_id"] or whisper["read_at"]:
        return
    public = await _public_info(whisper["id"])
    try:
        username = (await bot.get_me()).username
        await bot.edit_message_text(
            chat_id=whisper["group_id"], message_id=whisper["group_notification_message_id"],
            text=_group_card_body(whisper, public, await _public_views(whisper["id"]) if public else 0),
            reply_markup=_group_recipient_keyboard(username, whisper["id"], whisper) if username else None,
        )
    except TelegramAPIError:
        logger.info("Could not refresh group whisper card %s", whisper["id"])


@router.message(F.text.func(lambda t: bool(_my_whisper_command(t))))
async def my_whisper_command(message: Message):
    if not message.from_user or message.chat.type == "private":
        await message.answer("اكتب الأمر داخل القروب اللي سويت فيه الهمسة.")
        return
    command = _my_whisper_command(message.text)
    whisper = await _last_whisper_of(message.chat.id, message.from_user.id)
    if not whisper:
        await message.reply("⚠️ ما عندك همسة بهالقروب.")
        return
    if command in DELETE_MY_WHISPER:
        if not await _delete_delivery_messages(message.bot, whisper):
            await message.reply("⚠️ ما قدرت أحذفها من القروب — البوت يحتاج صلاحية حذف الرسائل.")
            return
        await execute("DELETE FROM whispers WHERE id=? AND sender_id=?", (whisper["id"], message.from_user.id))
        await _clear_input_session(message.from_user.id, whisper["id"])
        await _wipe_sender_trail(message.bot, whisper["sender_id"], whisper["id"])
        await message.reply("🗑 تم حذف همستك")
        return
    lock = command in LOCK_MY_WHISPER
    if lock and whisper["read_at"]:
        await message.reply("⚠️ آخر همسة لك انقرت خلاص.")
        return
    await execute("UPDATE whispers SET locked=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND sender_id=?",
                  (int(lock), whisper["id"], message.from_user.id))
    await _refresh_group_card(message.bot, {**whisper, "locked": int(lock)})
    await message.reply("🔒 تم قفل همستك" if lock else "🔓 تم فتح همستك")


async def _ai_enabled_for_whispers(chat_id: int) -> bool:
    row = await one(
        "SELECT enabled FROM ai_settings WHERE chat_id IN (?,0) "
        "ORDER BY CASE WHEN chat_id=? THEN 0 ELSE 1 END LIMIT 1",
        (chat_id, chat_id),
    )
    return bool(row[0]) if row else True


async def _generate_sanaani_whisper(chat_id: int) -> str | None:
    if not _AI:
        return None
    if not await _ai_enabled_for_whispers(chat_id):
        return "__AI_DISABLED__"
    response = await _AI.chat.completions.create(
        model=_AI_MODEL,
        messages=[
            {
                "role": "system",
                "content": (
                    "اكتب همسة عربية قصيرة جداً باللهجة الصنعانية اليمنية، أصلية وعفوية. "
                    "اجعلها إما غزلاً لطيفاً غير صريح أو مزحة/زبجاً خفيفاً بين أصحاب، "
                    "من دون شتائم جارحة أو تنمر أو محتوى جنسي أو إساءة لفئة. "
                    "اكتب جملة أو جملتين فقط، بلا مقدمة أو عنوان أو علامات Markdown، "
                    "وبحد أقصى 150 حرفاً."
                ),
            },
            {
                "role": "user",
                "content": "اكتب همسة جديدة مختلفة. استخدم تعابير صنعانية طبيعية ولا تذكر اسماً أو معلومات شخصية.",
            },
        ],
        max_tokens=100,
        temperature=0.9,
    )
    text = (response.choices[0].message.content or "").strip().strip("`\"'«»")
    text = " ".join(text.split())
    if not text:
        return None
    return text[:160]


@router.message(F.text.regexp(re.compile(r"^\.?اهمسلي(?:\s+.*)?$", re.IGNORECASE)))
async def send_random_whisper(message: Message):
    if message.chat.type == "private" or not message.from_user:
        await message.answer("اكتب «اهمسلي» داخل المجموعة لتحصل على همسة سرية لك وحدك.")
        return
    if not await _whispers_enabled(message.chat.id):
        await message.answer("الهمسات معطلة في هذه المجموعة حالياً.")
        return
    if not await _ai_enabled_for_whispers(message.chat.id):
        await message.answer("الذكاء الاصطناعي متوقف في هذه المجموعة؛ شغّله ثم جرّب «اهمسلي».")
        return
    if not await _rate_allowed(message.chat.id, message.from_user.id):
        await message.answer("تمهل شوي، تقدر تطلب همسة ثانية بعد دقيقة.")
        return
    content = None
    if _AI:
        try:
            content = await _generate_sanaani_whisper(message.chat.id)
        except Exception:
            logger.exception("Could not generate Sanaani random whisper")
    else:
        logger.info("Groq is not configured; using a local Sanaani whisper for chat %s", message.chat.id)
    if content == "__AI_DISABLED__":
        await message.answer("الذكاء الاصطناعي متوقف في هذه المجموعة حالياً.")
        return
    if not content:
        logger.warning("AI did not return a whisper for chat %s; using a local Sanaani fallback", message.chat.id)
        content = random.choice(_RANDOM_WHISPER_FALLBACKS)

    now = time.time()
    await execute("DELETE FROM random_whisper_cards WHERE expires_at<=?", (now,))
    cursor = await execute(
        "INSERT INTO random_whisper_cards(chat_id,requester_id,text_content,expires_at) VALUES(?,?,?,?)",
        (message.chat.id, message.from_user.id, content, now + _RANDOM_WHISPER_TTL),
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="👁️ رؤية الهمسة",
            callback_data=f"wh:random:{cursor.lastrowid}",
        )
    ]])
    await message.reply(
        "💌 همستك السرية جاهزة؛ اضغط «رؤية الهمسة» لتقرأها وحدك 🤫",
        reply_markup=keyboard,
    )


DEFAULT_RATE_PER_MINUTE = 3
MAX_RATE_PER_MINUTE = 100


async def _rate_limit(chat_id: int) -> int:
    row = await one("SELECT per_minute FROM whisper_rate_settings WHERE chat_id=?", (chat_id,))
    return int(row[0]) if row and row[0] else DEFAULT_RATE_PER_MINUTE


async def _rate_exempt(chat_id: int, user_id: int) -> bool:
    return bool(await one(
        "SELECT 1 FROM whisper_rate_exempt WHERE chat_id=? AND user_id=?", (chat_id, user_id)
    ))


async def _rate_allowed(chat_id: int, sender_id: int, *, consume: bool = True) -> bool:
    if await _rate_exempt(chat_id, sender_id):
        return True
    limit = await _rate_limit(chat_id)
    now = time.monotonic()
    entries = _whisper_rate[(chat_id, sender_id)]
    while entries and now - entries[0] > 60:
        entries.popleft()
    if len(entries) >= limit:
        return False
    if consume:
        entries.append(now)
    return True


async def _rate_text(chat_id: int) -> str:
    return f"وصلت إلى الحد المؤقت: {await _rate_limit(chat_id)} همسات في الدقيقة."


async def _create_whisper(message: Message, target, payload: str = ""):
    if not await _rate_allowed(message.chat.id, message.from_user.id):
        await message.answer(await _rate_text(message.chat.id))
        return
    cur = await execute(
        "INSERT INTO whispers(group_id,group_name,sender_id,recipient_id,sender_name,sender_username,"
        "recipient_name,recipient_username,state,content_type,text_content) "
        "VALUES(?,?,?,?,?,?,?,?, 'choosing_type',NULL,'')",
        (
            message.chat.id, message.chat.title or "", message.from_user.id, target.id,
            message.from_user.full_name, message.from_user.username,
            target.full_name, target.username,
        ),
    )
    whisper_id = cur.lastrowid
    if payload:
        if len(payload) > 500:
            await execute("DELETE FROM whispers WHERE id=?", (whisper_id,))
            await message.answer("الهمسة طويلة. الحد الأقصى 500 حرف.")
            return
        await execute(
            "UPDATE whispers SET state='draft_ready',content_type='text',text_content=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (payload, whisper_id),
        )
        whisper = await _get_whisper(whisper_id)
        if await _present_whisper(message.bot, whisper):
            await message.answer("حفظت الهمسة في الخاص. اضغط زر إرسالها بعد مراجعتها.")
        else:
            await message.answer("ابدأ محادثة خاصة مع زينا عبر /start، ثم استخدم «همسات» لإدارة الهمسة المحفوظة.")
        return
    keyboard = _type_keyboard(whisper_id)
    await message.answer(
        f"💌 تم تحديد الهمسة لـ {_user_link(target.id, target.full_name)}",
        reply_markup=keyboard,
    )


def _user_link(user_id: int, name: str | None) -> str:
    return f'<a href="tg://user?id={user_id}">{html.escape(name or "عضو")}</a>'


# ═══════════ همسة للجميع: «ه» لحالها ← المرسل يختار للجميع أو لأول عدد ═══════════
PUBLIC_NAME = "الجميع"
PUBLIC_MAX_VIEWERS = 1000
_AUDIENCE_CHOICES = (1, 2, 3, 5, 10, 20)
_AUDIENCE_WAIT: dict[int, int] = {}          # المرسل ← الهمسة اللي ينتظر يكتب عددها


async def _public_info(whisper_id: int):
    """(max_viewers, chosen) لو الهمسة للجميع، وإلا None."""
    return await one("SELECT max_viewers,chosen FROM whisper_public WHERE whisper_id=?", (whisper_id,))


async def _public_views(whisper_id: int) -> int:
    row = await one("SELECT COUNT(*) FROM whisper_public_views WHERE whisper_id=?", (whisper_id,))
    return int(row[0]) if row else 0


def _audience_keyboard(whisper_id: int):
    numbers = [InlineKeyboardButton(text=f"أول {n}", callback_data=f"wh:aud:{whisper_id}:{n}")
               for n in _AUDIENCE_CHOICES]
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 للجميع", callback_data=f"wh:aud:{whisper_id}:0")],
        numbers[:3], numbers[3:],
        [InlineKeyboardButton(text="✍️ عدد ثاني", callback_data=f"wh:audn:{whisper_id}")],
    ])


async def _create_public_whisper(message: Message) -> None:
    if not await _rate_allowed(message.chat.id, message.from_user.id):
        await message.answer(await _rate_text(message.chat.id))
        return
    cur = await execute(
        "INSERT INTO whispers(group_id,group_name,sender_id,recipient_id,sender_name,sender_username,"
        "recipient_name,recipient_username,state,content_type,text_content) "
        "VALUES(?,?,?,0,?,?,?,NULL,'choosing_type',NULL,'')",
        (message.chat.id, message.chat.title or "", message.from_user.id,
         message.from_user.full_name, message.from_user.username, PUBLIC_NAME),
    )
    await execute("INSERT OR REPLACE INTO whisper_public(whisper_id,max_viewers,chosen) VALUES(?,NULL,0)",
                  (cur.lastrowid,))
    await message.answer(
        f"💌 همسة للجميع من {_user_link(message.from_user.id, message.from_user.full_name)}",
        reply_markup=_type_keyboard(cur.lastrowid),
    )


async def _public_read(query: CallbackQuery, whisper, limit) -> None:
    """أي عضو يفتحها؛ لو محددة بعدد: أول N بس (اللي شافها يقدر يرجع يفتحها)."""
    if whisper["state"] != "sent":
        await query.answer("الهمسة غير متاحة حالياً.", show_alert=True)
        return
    if whisper.get("locked"):
        await query.answer(LOCKED_TEXT, show_alert=True)
        return
    claim = await _claim_public_view(whisper, query.from_user.id, limit)
    if not claim:
        await query.answer("👀 اكتمل عدد اللي يشوفون الهمسة.", show_alert=True)
        return
    if _reads_in_group(whisper):
        await query.answer(_next_page(whisper, query.from_user.id), show_alert=True)
    else:
        await query.answer("افتحها من زر «👁️ رؤية الهمسة».", show_alert=True)
    if claim == "new":
        await _refresh_group_card(query.bot, await _get_whisper(whisper["id"]) or whisper)


async def _claim_public_view(whisper, user_id: int, limit) -> str:
    """"" = اكتمل العدد، "old" = مسموح (شافها قبل/المرسل/للجميع)، "new" = انحسب الحين."""
    if user_id == whisper["sender_id"] or not limit:
        return "old"
    if await one("SELECT 1 FROM whisper_public_views WHERE whisper_id=? AND user_id=?", (whisper["id"], user_id)):
        return "old"
    claim = await execute(
        "INSERT OR IGNORE INTO whisper_public_views(whisper_id,user_id,created_at) "
        "SELECT ?,?,? WHERE (SELECT COUNT(*) FROM whisper_public_views WHERE whisper_id=?) < ?",
        (whisper["id"], user_id, time.time(), whisper["id"], int(limit)),
    )
    return "new" if claim.rowcount == 1 else ""


@router.message(F.text.regexp(re.compile(r"^\.?((?:همس|همسة|همسه|اهمس|ه))(?:\s|$)")))
async def whisper_start(message: Message):
    if message.chat.type == "private" or not message.from_user or message.from_user.is_bot:
        return
    target = await resolve_member_target(message)
    parts = (message.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    if target:
        payload = re.sub(rf"^{target.id}(?:\s+|$)", "", payload, count=1).strip()
    if target and target.username:
        payload = re.sub(
            rf"(?<![\w@])@{re.escape(target.username)}\b",
            "",
            payload,
            count=1,
            flags=re.IGNORECASE,
        ).strip()
        payload = re.sub(r"^(?:باليوزر|باسم المستخدم)\s*", "", payload, flags=re.IGNORECASE)
    # Remove the command immediately: legacy syntax may carry private text.
    try:
        await message.delete()
    except TelegramAPIError:
        await message.answer("الهمس يتطلب صلاحية حذف الرسائل لدى زينا؛ لم أبدأ حفظ المحتوى.")
        return
    if not await _whispers_enabled(message.chat.id):
        await message.answer("الهمسات معطلة في هذه المجموعة حالياً.")
        return
    if not target and not payload:
        await _create_public_whisper(message)
        return
    if not target:
        await message.answer(
            "ابدأ الهمس بالرد على رسالة المستلم أو اكتب «همس @username» أو «همس الآيدي». "
            "لازم يكون البوت قد شاهد العضو يكتب في هذه المجموعة كي يحل الاسم أو الآيدي."
        )
        return
    if target.is_bot or target.id == message.from_user.id:
        await message.answer("اختر عضواً آخر من المجموعة.")
        return
    await _create_whisper(message, target, payload)


class PendingWhisperInputFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.from_user.is_bot:
            return False
        if message.text and (message.text.strip().startswith(("/", ".")) or message.text.strip() == "همسات"):
            return False
        if message.chat.type == "private":
            row = await one(
                "SELECT w.id,w.state,w.expires_at,w.sent_at,w.group_id "
                "FROM whisper_input_sessions s JOIN whispers w ON w.id=s.whisper_id "
                "WHERE s.user_id=? AND w.state IN (?,?,?,?)",
                (message.from_user.id, *_INPUT_STATES),
            )
        else:
            row = await one(
                "SELECT id,state,expires_at,sent_at,group_id FROM whispers "
                "WHERE group_id=? AND sender_id=? AND state IN (?,?,?,?) "
                "AND private_started_at IS NULL ORDER BY id DESC LIMIT 1",
                (message.chat.id, message.from_user.id, *_INPUT_STATES),
            )
        if not row:
            return False
        whisper_id, state, expires_at, sent_at, _group_id = row
        if expires_at and expires_at < time.time():
            fallback = ("sent" if sent_at else "draft_ready") if state.startswith("editing_") else "choosing_type"
            await execute(
                "UPDATE whispers SET state=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (fallback, whisper_id),
            )
            await _clear_input_session(message.from_user.id, whisper_id)
            if message.chat.type != "private":
                try:
                    await message.delete()
                except TelegramAPIError:
                    logger.warning("Could not remove expired whisper input in group %s", message.chat.id)
                warning = await execute(
                    "UPDATE whispers SET group_warning_sent=1 WHERE id=? AND group_warning_sent=0",
                    (whisper_id,),
                )
                if warning.rowcount:
                    await message.answer("انتهت مهلة إدخال الهمسة؛ لم يُحفظ هذا المحتوى. أعد بدء العملية من الخاص.")
                return True
            await message.answer("انتهت مهلة إدخال الهمسة؛ لم يُحفظ هذا المحتوى. أعد فتح «همسات» للمتابعة.")
            return True
        return True


@router.message(
    F.text | F.photo | F.video | F.video_note | F.audio | F.voice | F.document | F.animation | F.sticker,
    PendingWhisperInputFilter(),
)
async def whisper_content_input(message: Message):
    if not message.from_user:
        return
    if message.chat.type == "private":
        active = await _active_input_whisper(message.from_user.id)
        if not active:
            return
        whisper_id, state, _expires_at, sent_at, group_id = active
        row = (whisper_id, state, sent_at, group_id)
    else:
        row = await one(
            "SELECT id,state,sent_at,group_id FROM whispers WHERE group_id=? AND sender_id=? "            "AND state IN (?,?,?,?) ORDER BY id DESC LIMIT 1",
            (message.chat.id, message.from_user.id, *_INPUT_STATES),
        )
    if not row:
        return
    whisper_id, state, sent_at, group_id = row
    if message.chat.type != "private":
        try:
            await message.delete()
        except TelegramAPIError:
            await message.answer(
                "لم أحفظ المحتوى. أحتاج صلاحية حذف الرسائل، ومحتوى الهمسة يُرسل في الخاص فقط."
            )
            return
        markup = None
        try:
            bot_username = (await message.bot.get_me()).username
            if bot_username:
                markup = _private_whisper_keyboard(bot_username, whisper_id)
        except TelegramAPIError:
            logger.info("Could not create private whisper link for %s", whisper_id)
        warning = await execute(
            "UPDATE whispers SET group_warning_sent=1 WHERE id=? AND group_warning_sent=0",
            (whisper_id,),
        )
        if warning.rowcount:
            await message.answer(
                "🔒 لا ترسل محتوى الهمسة في المجموعة. أرسلها للبوت في الخاص عبر الزر.",
                reply_markup=markup,
            )
        return
    if not await _whispers_enabled(group_id):
        if message.chat.type != "private":
            try:
                await message.delete()
            except TelegramAPIError:
                await message.answer("الهمسات معطلة ولم أستطع إخفاء المحتوى؛ لم يُحفظ.")
                return
        fallback = ("sent" if sent_at else "draft_ready") if state.startswith("editing_") else "choosing_type"
        await execute(
            "UPDATE whispers SET state=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (fallback, whisper_id),
        )
        await _clear_input_session(message.from_user.id, whisper_id)
        await message.answer("الهمسات معطلة في هذه المجموعة؛ لم يُحفظ المحتوى.")
        return
    content = _extract_message_content(message)
    if not content:
        await message.answer("أرسل نصاً أو وسائط مدعومة لإكمال الهمسة.")
        return
    if (content[0] == "text" and len(content[1]) > 500) or len(content[3]) > 1024:
        if message.chat.type != "private":
            try:
                await message.delete()
            except TelegramAPIError:
                await message.answer("تعذر إخفاء المحتوى الطويل؛ لم يُحفظ كهمسة.")
                return
        await message.answer("الحد الأقصى للنص 500 حرف وللتعليق على الوسائط 1024 حرفاً.")
        return
    # النوع اللي انرسل هو اللي ينحفظ (نص أو وسائط) — ما نرفض لو اختلف عن الزر المختار،
    # عشان التعديل ما يعلق ويطلب وسائط وهو كاتب نص (أو العكس).
    if message.chat.type != "private":
        try:
            await message.delete()
        except TelegramAPIError:
            await message.answer("لم أستطع إخفاء الرسالة؛ تحقق من صلاحية حذف الرسائل. لم أحفظ محتواها.")
            return
    content_type, text, media_file_id, caption, entities_json = content
    if state in ("editing_text", "editing_media"):
        await execute(
            "UPDATE whispers SET state='confirm_edit',pending_content_type=?,pending_text=?,"
            "pending_media_file_id=?,pending_caption=?,pending_entities_json=?,expires_at=NULL,"
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND sender_id=?",
            (content_type, text, media_file_id, caption, entities_json, whisper_id, message.from_user.id),
        )
    else:
        await execute(
            "UPDATE whispers SET state='draft_ready',content_type=?,text_content=?,media_file_id=?,"
            "caption=?,entities_json=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND sender_id=?",
            (content_type, text, media_file_id, caption, entities_json, whisper_id, message.from_user.id),
        )
    if message.chat.type == "private":
        await _clear_input_session(message.from_user.id, whisper_id)
        await _persist_trail(whisper_id, getattr(message, "message_id", None))
    whisper = await _get_whisper(whisper_id)
    if not await _present_whisper(message.bot, whisper):
        await message.answer("تعذر عرض المعاينة. تأكد من بدء محادثة زينا عبر الزر ثم أعد المحاولة من «همسات».")


@router.message(F.text.regexp(re.compile(r"^\.?همسات$")))
async def whisper_manager(message: Message):
    if not message.from_user or message.from_user.is_bot:
        return
    if message.chat.type != "private":
        await message.answer("أرسل «همسات» في الخاص لإدارة همساتك بأمان.")
        return
    rows = await all_rows(
        "SELECT id,state,content_type,recipient_name FROM whispers "
        "WHERE sender_id=? AND state NOT IN ('deleted','cancelled') ORDER BY id DESC LIMIT 10",
        (message.from_user.id,),
    )
    if not rows:
        await message.answer("لا توجد همسات محفوظة. في المجموعة، رد على رسالة المستلم واكتب «همس».")
        return
    buttons = []
    for whisper_id, state, content_type, recipient_name in rows:
        kind = "نصية" if content_type == "text" else "وسائط" if content_type else "جديدة"
        buttons.append([InlineKeyboardButton(
            text=f"💌 #{whisper_id} · {kind} · {recipient_name[:20]}",
            callback_data=f"wh:manage:{whisper_id}",
        )])
    await message.answer(
        "💌 <b>إدارة الهمسات</b>\nاختر الهمسة لعرض أزرار الإرسال والتعديل والحذف:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


async def _notify_unauthorized(bot, whisper):
    try:
        await bot.send_message(
            whisper["sender_id"],
            f"⚠️ حاول مستخدم غير مستلم الهمسة #{whisper['id']} فتح إشعارها.",
        )
    except TelegramAPIError:
        logger.info("Could not report unauthorized whisper access for %s", whisper["id"])


async def _expose_whisper_attempt(bot, whisper, reader) -> None:
    """Publicly identify an unauthorized reader without exposing the whisper."""
    reader_id = getattr(reader, "id", None)
    if not reader_id:
        return
    reader_name = html.escape(getattr(reader, "full_name", None) or "عضو")
    reader_link = f'<a href="tg://user?id={reader_id}">{reader_name}</a>'
    try:
        await bot.send_message(
            whisper["group_id"],
            f"🙈 حاول {reader_link} قراءة همسة ليست له… وانكشف!",
        )
    except TelegramAPIError:
        logger.info("Could not expose unauthorized reader for whisper %s", whisper["id"])


async def _send_whisper_notice(bot, whisper):
    body = (
        f"📩 <b>وصلتك همسة من {html.escape(whisper['sender_name'])}</b>\n"
        f"في مجموعة: {html.escape(whisper['group_name'] or 'مجموعة')}. "
        "اضغط «رؤية الهمسة» لعرض المحتوى الخاص بك."
    )
    return await bot.send_message(
        whisper["recipient_id"], body, reply_markup=_recipient_keyboard(whisper)
    )


def _group_card_body(whisper, public=None, views: int = 0) -> str:
    sender_link = _user_link(whisper["sender_id"], whisper["sender_name"])
    locked = "\n🔒 مقفولة من المرسل" if whisper.get("locked") else ""
    if public is not None:
        body = f"📩 <b>همسة للجميع</b>\nمن: {sender_link}"
        if public[0]:
            body += (f"\n👥 اكتمل العدد ({public[0]})" if views >= public[0]
                     else f"\n👥 لأول {public[0]} · شافها {views}")
        return body + locked
    recipient = (
        f'<a href="tg://user?id={whisper["recipient_id"]}">'
        f'{html.escape(whisper["recipient_name"])}</a>'
    )
    sender = (
        f'<a href="tg://user?id={whisper["sender_id"]}">'
        f'{html.escape(whisper["sender_name"])}</a>'
    )
    body = f"📩 <b>رسالة غير مقروءة</b>\nإلى: {recipient}\nمن: {sender}"
    return body + ("\n🔒 مقفولة من المرسل" if whisper.get("locked") else "")


async def _send_group_whisper_card(bot, whisper, bot_username: str):
    public = await _public_info(whisper["id"])
    body = _group_card_body(whisper, public, await _public_views(whisper["id"]) if public else 0)
    return await bot.send_message(
        whisper["group_id"], body,
        reply_markup=_group_recipient_keyboard(bot_username, whisper["id"], whisper),
    )


async def _deliver_whisper(bot, whisper_id: int, sender_id: int) -> bool:
    whisper = await _get_whisper(whisper_id)
    if (
        not whisper or whisper["sender_id"] != sender_id
        or whisper["state"] != "draft_ready"
        or not await _whispers_enabled(whisper["group_id"])
    ):
        return False
    claimed = await execute(
        "UPDATE whispers SET state='sending',updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND sender_id=? AND state='draft_ready'",
        (whisper_id, sender_id),
    )
    if claimed.rowcount != 1:
        return False
    public = await _public_info(whisper_id)
    if public:                                   # نسخة جديدة (أو تعديل) ← العدّ يبدأ من الصفر
        await execute("DELETE FROM whisper_public_views WHERE whisper_id=?", (whisper_id,))
    try:
        bot_username = (await bot.get_me()).username
        if not bot_username:
            raise ValueError("Bot username is required for a private whisper link")
        group_card = await _send_group_whisper_card(bot, whisper, bot_username)
    except (TelegramAPIError, ValueError):
        await execute(
            "UPDATE whispers SET state='draft_ready',updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND state='sending'",
            (whisper_id,),
        )
        return False

    # The group card is the primary notification. A recipient who has never
    # started the bot can open its deep link from that card; a private notice is
    # an additional convenience, not a prerequisite for publishing the card.
    private_notice = None
    if not public:
        try:
            private_notice = await _send_whisper_notice(bot, whisper)
        except TelegramAPIError:
            logger.info("Recipient %s has not opened ZEENA privately yet", whisper["recipient_id"])
    await execute(
        "UPDATE whispers SET state='sent',notification_message_id=?,"
        "group_notification_message_id=?,sent_at=?,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND state='sending'",
        (
            private_notice.message_id if private_notice else None,
            group_card.message_id,
            time.time(),
            whisper_id,
        ),
    )
    return True


@router.message(
    CommandStart(deep_link=True),
    F.text.regexp(re.compile(r"^/start(?:@[A-Za-z0-9_]+)?\s+whisper_\d+$", re.IGNORECASE)),
)
async def whisper_private_start(message: Message):
    if message.chat.type != "private" or not message.from_user:
        return
    match = re.search(r"\bwhisper_(\d+)\s*$", message.text or "", re.IGNORECASE)
    if not match:
        return
    whisper_id = int(match.group(1))
    whisper = await _get_whisper(whisper_id)
    if not whisper or whisper["sender_id"] != message.from_user.id:
        await message.answer("رابط الهمسة غير صالح أو لا يخصك.")
        return
    state = whisper["state"]
    if state not in _INPUT_STATES:
        await message.answer("لم يعد إدخال هذه الهمسة بانتظارك. ابدأ من المجموعة من جديد.")
        return
    if whisper["expires_at"] and whisper["expires_at"] < time.time():
        fallback = ("sent" if whisper["sent_at"] else "draft_ready") if state.startswith("editing_") else "choosing_type"
        await execute(
            "UPDATE whispers SET state=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (fallback, whisper_id),
        )
        await _clear_input_session(message.from_user.id, whisper_id)
        await message.answer("انتهت مهلة إدخال الهمسة؛ لم يُحفظ أي محتوى. أعد اختيار النوع من المجموعة.")
        return
    if not await _whispers_enabled(whisper["group_id"]):
        fallback = ("sent" if whisper["sent_at"] else "draft_ready") if state.startswith("editing_") else "choosing_type"
        await execute(
            "UPDATE whispers SET state=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (fallback, whisper_id),
        )
        await _clear_input_session(message.from_user.id, whisper_id)
        await message.answer("الهمسات معطلة في المجموعة؛ لم يبدأ إدخال المحتوى.")
        return
    await execute(
        "UPDATE whispers SET private_started_at=COALESCE(private_started_at,?) WHERE id=?",
        (time.time(), whisper_id),
    )
    await _set_input_session(message.from_user.id, whisper_id)
    prompt = "أرسل نص الهمسة الآن." if state.endswith("text") else "أرسل صورة أو فيديو أو ملفاً أو صوتاً أو بصمة صوتية/فيديو الآن."
    await message.answer(prompt, reply_markup=_input_keyboard(whisper_id))


async def _reveal_whisper_content(bot, whisper_id: int, recipient_id: int):
    whisper = await _get_whisper(whisper_id)
    if not whisper or whisper["recipient_id"] != recipient_id:
        return "not_owner", whisper, None
    if whisper["state"] != "sent":
        return ("already_read" if whisper["read_at"] else "unavailable"), whisper, None
    if whisper.get("locked") and not whisper["read_at"]:
        return "locked", whisper, None                  # «قفل همستي»: ما تنقرا لين يفتحها المرسل
    claim = await execute(
        "UPDATE whispers SET state='reading' WHERE id=? AND recipient_id=? "
        "AND state='sent' AND read_at IS NULL AND COALESCE(locked,0)=0",
        (whisper_id, recipient_id),
    )
    if claim.rowcount != 1:
        refreshed = await _get_whisper(whisper_id)
        return ("already_read" if refreshed and refreshed["read_at"] else "unavailable"), refreshed, None
    try:
        content_message = await _send_content(
            bot, recipient_id, whisper["content_type"], whisper["text_content"],
            whisper["media_file_id"], whisper["caption"], whisper["entities_json"],
        )
    except (TelegramAPIError, ValueError):
        await execute(
            "UPDATE whispers SET state='sent' WHERE id=? AND state='reading'",
            (whisper_id,),
        )
        return "delivery_failed", whisper, None
    await execute(
        "UPDATE whispers SET state='sent',read_at=?,read_message_id=? "
        "WHERE id=? AND state='reading'",
        (time.time(), content_message.message_id, whisper_id),
    )
    return "read", whisper, content_message


async def _edit_sent_in_place(bot, whisper) -> bool:
    """تعديل همسة مرسلة: نفس بطاقتها بالقروب تتعدل (ما تنحذف وتنرسل جديدة).
    يرجع False لو ما قدرنا نعدل البطاقة ← يكمل المسار القديم (سحب + إرسال من جديد)."""
    whisper_id = whisper["id"]
    card_id = whisper["group_notification_message_id"]
    if not card_id:
        return False
    updated = {
        **whisper,
        "content_type": whisper["pending_content_type"], "text_content": whisper["pending_text"],
        "media_file_id": whisper["pending_media_file_id"], "caption": whisper["pending_caption"],
        "entities_json": whisper["pending_entities_json"], "read_at": None, "state": "sent",
    }
    public = await _public_info(whisper_id)
    try:
        username = (await bot.get_me()).username
        await bot.edit_message_text(
            chat_id=whisper["group_id"], message_id=card_id,
            text=_group_card_body(updated, public, 0),
            reply_markup=_group_recipient_keyboard(username, whisper_id, updated) if username else None,
        )
    except TelegramAPIError as error:
        if "message is not modified" not in str(error).casefold():
            logger.info("Could not edit whisper card %s in place: %s", whisper_id, error)
            return False
    if whisper["read_message_id"]:                     # المحتوى القديم اللي انفتح بالخاص ما يبقى
        try:
            await bot.delete_message(whisper["recipient_id"], whisper["read_message_id"])
        except TelegramAPIError:
            logger.info("Could not remove old revealed whisper content %s", whisper_id)
    if public:
        await execute("DELETE FROM whisper_public_views WHERE whisper_id=?", (whisper_id,))
    await execute(
        "UPDATE whispers SET state='sent',content_type=pending_content_type,"
        "text_content=pending_text,media_file_id=pending_media_file_id,caption=pending_caption,"
        "entities_json=pending_entities_json,pending_content_type=NULL,pending_text='',"
        "pending_media_file_id=NULL,pending_caption='',pending_entities_json='[]',"
        "read_message_id=NULL,read_at=NULL,expires_at=NULL,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND sender_id=?",
        (whisper_id, whisper["sender_id"]),
    )
    for key in [key for key in _PAGE_CURSOR if key[0] == whisper_id]:
        _PAGE_CURSOR.pop(key, None)
    if whisper["notification_message_id"]:
        try:
            await bot.edit_message_text(
                chat_id=whisper["recipient_id"], message_id=whisper["notification_message_id"],
                text=f"📩 <b>همسة من {html.escape(whisper['sender_name'])} (معدّلة)</b>\n"
                     f"في مجموعة: {html.escape(whisper['group_name'] or '')}. اضغط «رؤية الهمسة» لعرضها.",
                reply_markup=_recipient_keyboard(updated),
            )
        except TelegramAPIError:
            logger.info("Could not edit private whisper notice %s", whisper_id)
    return True


async def _mark_group_card_read(bot, whisper) -> None:
    """البطاقة بالقروب بعد القراءة: «تمت القراءة» + (رؤية الهمسة للمستلم لو نصية) + «اهمس لـ المرسل»."""
    if not whisper or not whisper["group_notification_message_id"]:
        return
    try:
        username = (await bot.get_me()).username
    except (TelegramAPIError, AttributeError, TypeError):
        username = None
    try:
        await bot.edit_message_text(
            chat_id=whisper["group_id"],
            message_id=whisper["group_notification_message_id"],
            text="✅ تمت قراءة الهمسة الخاصة.",
            reply_markup=_group_recipient_keyboard(username, whisper["id"], whisper, read=True) if username else None,
        )
    except TelegramAPIError:
        logger.info("Could not update group whisper card %s", whisper["id"])


async def _notify_whisper_read(bot, whisper) -> None:
    try:
        await bot.send_message(
            whisper["sender_id"],
            f"👁️ قرأ {html.escape(whisper['recipient_name'])} همستك #{whisper['id']}.",
        )
    except TelegramAPIError:
        logger.info("Could not notify sender about whisper read %s", whisper["id"])


@router.message(
    CommandStart(deep_link=True),
    F.text.regexp(re.compile(r"^/start(?:@[A-Za-z0-9_]+)?\s+whisper_read_\d+$", re.IGNORECASE)),
)
async def whisper_read_private_start(message: Message):
    if message.chat.type != "private" or not message.from_user:
        return
    match = re.search(r"\bwhisper_read_(\d+)\s*$", message.text or "", re.IGNORECASE)
    if not match:
        return
    whisper_id = int(match.group(1))
    own = await _get_whisper(whisper_id)
    if own and own["sender_id"] == message.from_user.id and own["recipient_id"] != message.from_user.id:
        await _show_sender_copy(message, own)
        return
    public = await _public_info(whisper_id) if own else None
    if public:
        await _public_private_read(message, own, public[0])
        return
    status, whisper, _content = await _reveal_whisper_content(
        message.bot, whisper_id, message.from_user.id
    )
    if status == "not_owner":
        await message.answer("رابط الهمسة غير صالح أو لا يخصك.")
        if whisper:
            await _notify_unauthorized(message.bot, whisper)
            await _expose_whisper_attempt(message.bot, whisper, message.from_user)
    elif status == "already_read":
        await message.answer("قرأت هذه الهمسة من قبل.")
    elif status == "locked":
        await message.answer(LOCKED_TEXT)
    elif status == "unavailable":
        await message.answer("الهمسة غير متاحة حالياً.")
    elif status == "delivery_failed":
        await message.answer("تعذر عرض محتوى الهمسة. حاول مرة أخرى.")
    else:
        await _mark_group_card_read(message.bot, whisper)
        if whisper["notification_message_id"]:
            try:
                await message.bot.edit_message_text(
                    chat_id=message.from_user.id,
                    message_id=whisper["notification_message_id"],
                    text=f"✅ قرأت همسة {html.escape(whisper['sender_name'])}.",
                    reply_markup=_after_read_keyboard(whisper),
                )
            except TelegramAPIError:
                logger.info("Could not update private notice for whisper %s", whisper_id)
        await _notify_whisper_read(message.bot, whisper)
        await message.answer("👁️ عُرضت الهمسة في هذه المحادثة الخاصة فقط.")


def _sender_popup(whisper, user_id: int | None = None) -> str:
    """المرسل يشوف همسته عشان يتأكد منها (مثل ما كتبها) — بدون ما تنحسب قراءة ولا يوصل إشعار لأحد."""
    if whisper["state"] not in ("sent", "reading") or not whisper["content_type"]:
        return "الهمسة غير متاحة حالياً."
    if _reads_in_group(whisper):
        return _next_page(whisper, whisper["sender_id"] if user_id is None else user_id)
    return "همستك فيها وسائط — اضغط «👁️ رؤية الهمسة» وتنفتح لك نسختك بخاص البوت."[:POPUP_MAX]


async def _show_sender_copy(message: Message, whisper) -> None:
    """المرسل فتح رابط «رؤية الهمسة» حق همسته: نرسل له نسخته بالخاص بدون ما تنحسب قراءة."""
    if whisper["state"] not in ("sent", "reading") or not whisper["content_type"]:
        await message.answer("الهمسة غير متاحة حالياً.")
        return
    await message.answer(
        f"📝 هذي همستك لـ {_user_link(whisper['recipient_id'], whisper['recipient_name'])} "
        "(نسختك أنت — ما تنحسب قراءة):"
    )
    try:
        await _send_content(
            message.bot, message.from_user.id, whisper["content_type"], whisper["text_content"],
            whisper["media_file_id"], whisper["caption"], whisper["entities_json"],
        )
    except (TelegramAPIError, ValueError):
        await message.answer("تعذر عرض محتوى الهمسة. حاول مرة أخرى.")


async def _read_in_group(query: CallbackQuery, whisper) -> None:
    """الهمسة النصية تنفتح بالقروب نفسه بصندوق ما يشوفه إلا المستلم (ويقدر يفتحه مرة ثانية)."""
    whisper_id = whisper["id"]
    if whisper["state"] != "sent":
        await query.answer("الهمسة غير متاحة حالياً.", show_alert=True)
        return
    if whisper.get("locked") and not whisper["read_at"]:
        await query.answer(LOCKED_TEXT, show_alert=True)
        return
    first = False
    if not whisper["read_at"]:
        claim = await execute(
            "UPDATE whispers SET read_at=? WHERE id=? AND recipient_id=? AND state='sent' "
            "AND read_at IS NULL AND COALESCE(locked,0)=0",
            (time.time(), whisper_id, query.from_user.id),
        )
        first = claim.rowcount == 1
    await query.answer(_next_page(whisper, query.from_user.id), show_alert=True)
    if first:
        updated = await _get_whisper(whisper_id) or whisper
        await _mark_group_card_read(query.bot, updated)
        await _notify_whisper_read(query.bot, updated)


@router.message(
    CommandStart(deep_link=True),
    F.text.regexp(re.compile(r"^/start(?:@[A-Za-z0-9_]+)?\s+whisper_to_\d+$", re.IGNORECASE)),
)
async def whisper_back_start(message: Message):
    """زر «💌 اهمس لـ المرسل» من بطاقة الهمسة بالقروب ← همسة جديدة للمرسل (يختار نوعها هنا بالخاص)."""
    if message.chat.type != "private" or not message.from_user:
        return
    match = re.search(r"\bwhisper_to_(\d+)\s*$", message.text or "", re.IGNORECASE)
    if not match:
        return
    original = await _get_whisper(int(match.group(1)))
    if not original:
        await message.answer("الهمسة هذي ما عادت موجودة. اهمس من القروب من جديد.")
        return
    if original["sender_id"] == message.from_user.id:
        await message.answer("ما تقدر تهمس لنفسك 🙂")
        return
    if not await _whispers_enabled(original["group_id"]):
        await message.answer("الهمسات معطلة في هذه المجموعة حالياً.")
        return
    if not await _rate_allowed(original["group_id"], message.from_user.id):
        await message.answer(await _rate_text(original["group_id"]))
        return
    cur = await execute(
        "INSERT INTO whispers(group_id,group_name,sender_id,recipient_id,sender_name,sender_username,"
        "recipient_name,recipient_username,state) VALUES(?,?,?,?,?,?,?,?,'choosing_type')",
        (
            original["group_id"], original["group_name"], message.from_user.id, original["sender_id"],
            message.from_user.full_name, message.from_user.username,
            original["sender_name"], original["sender_username"],
        ),
    )
    await message.answer(
        f"💌 تم تحديد الهمسة لـ {_user_link(original['sender_id'], original['sender_name'])}\nاختر نوعها:",
        reply_markup=_type_keyboard(cur.lastrowid),
    )


class PendingWhisperStartFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if message.chat.type != "private" or not message.from_user:
            return False
        if not re.fullmatch(r"/start(?:@[A-Za-z0-9_]+)?\s*", message.text or "", re.IGNORECASE):
            return False
        return bool(await _active_input_whisper(message.from_user.id))


@router.message(CommandStart(), PendingWhisperStartFilter())
async def resume_pending_whisper_start(message: Message):
    active = await _active_input_whisper(message.from_user.id)
    if not active:
        return
    whisper_id, state, _expires_at, _sent_at, _group_id = active
    await execute(
        "UPDATE whispers SET private_started_at=COALESCE(private_started_at,?) WHERE id=?",
        (time.time(), whisper_id),
    )
    prompt = "أرسل نص الهمسة الآن." if state.endswith("text") else "أرسل صورة أو فيديو أو ملفاً أو صوتاً أو بصمة صوتية/فيديو الآن."
    await message.answer(prompt, reply_markup=_input_keyboard(whisper_id))


async def _publish_public(bot, whisper, limit, prompt_message=None) -> None:
    """المرسل اختار مين يشوفها ← تنرسل البطاقة للقروب على طول."""
    whisper_id = whisper["id"]
    await execute("UPDATE whisper_public SET max_viewers=?,chosen=1 WHERE whisper_id=?", (limit, whisper_id))
    if not await _deliver_whisper(bot, whisper_id, whisper["sender_id"]):
        await execute("UPDATE whisper_public SET chosen=0 WHERE whisper_id=?", (whisper_id,))
        await bot.send_message(
            whisper["sender_id"],
            "تعذر نشر بطاقة الهمسة. تأكد من صلاحية زينا لإرسال الرسائل في المجموعة ثم أعد المحاولة.",
        )
        return
    await _wipe_sender_trail(bot, whisper["sender_id"], whisper_id,
                             getattr(prompt_message, "message_id", None))
    audience = f"لأول {limit}" if limit else "للجميع"
    try:
        await bot.send_message(
            whisper["sender_id"],
            f"✅ تم إرسال همستك #{whisper_id} {audience}.\nحُذف محتواها من هنا للخصوصية.",
            reply_markup=_owner_keyboard({**whisper, "state": "sent"}),
        )
    except TelegramAPIError:
        logger.info("Could not confirm public whisper %s", whisper_id)


async def _public_private_read(message: Message, whisper, limit) -> None:
    """همسة وسائط للجميع: تنفتح بالخاص لأي عضو (أو لأول N)."""
    if whisper["state"] not in ("sent", "reading") or not whisper["content_type"]:
        await message.answer("الهمسة غير متاحة حالياً.")
        return
    if whisper.get("locked"):
        await message.answer(LOCKED_TEXT)
        return
    claim = await _claim_public_view(whisper, message.from_user.id, limit)
    if not claim:
        await message.answer("👀 اكتمل عدد اللي يشوفون الهمسة.")
        return
    try:
        await _send_content(
            message.bot, message.from_user.id, whisper["content_type"], whisper["text_content"],
            whisper["media_file_id"], whisper["caption"], whisper["entities_json"],
        )
    except (TelegramAPIError, ValueError):
        await message.answer("تعذر عرض محتوى الهمسة. حاول مرة أخرى.")
        return
    if claim == "new":
        await _refresh_group_card(message.bot, whisper)


class AudienceNumberFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return bool(
            message.chat.type == "private" and message.from_user
            and message.from_user.id in _AUDIENCE_WAIT and message.text
            and re.fullmatch(r"\s*[0-9٠-٩]{1,4}\s*", message.text)
        )


@router.message(AudienceNumberFilter())
async def whisper_audience_number(message: Message):
    whisper_id = _AUDIENCE_WAIT.get(message.from_user.id)
    whisper = await _get_whisper(whisper_id) if whisper_id else None
    if not whisper or whisper["state"] != "draft_ready" or whisper["sender_id"] != message.from_user.id:
        _AUDIENCE_WAIT.pop(message.from_user.id, None)
        await message.answer("الهمسة انرسلت أو ما عادت جاهزة.")
        return
    count = int(message.text.strip().translate(_ARABIC_DIGITS))
    if not 1 <= count <= PUBLIC_MAX_VIEWERS:
        await message.answer(f"⚠️ اكتب رقم من 1 إلى {PUBLIC_MAX_VIEWERS}.")
        return
    _AUDIENCE_WAIT.pop(message.from_user.id, None)
    await _publish_public(message.bot, whisper, count)


@router.callback_query(F.data.startswith("wh:"))
async def whisper_callback(query: CallbackQuery):
    if not query.from_user or not query.data:
        await query.answer("هذا الزر غير صالح.", show_alert=True)
        return
    parts = query.data.split(":")
    if len(parts) < 3:
        await query.answer("هذا الزر غير صالح.", show_alert=True)
        return
    action = parts[1]
    try:
        whisper_id = int(parts[2])
    except ValueError:
        await query.answer("هذه الهمسة غير صالحة.", show_alert=True)
        return
    if action == "random":
        row = await one(
            "SELECT chat_id,requester_id,text_content,expires_at FROM random_whisper_cards WHERE id=?",
            (whisper_id,),
        )
        if not row or not query.message or query.message.chat.type == "private":
            await query.answer("انتهت صلاحية الهمسة أو لم تعد موجودة.", show_alert=True)
            return
        chat_id, requester_id, content, expires_at = row
        if query.message.chat.id != chat_id or query.from_user.id != requester_id:
            await query.answer("هذه الهمسة لصاحب الطلب فقط 🤫", show_alert=True)
            return
        if expires_at <= time.time():
            await execute("DELETE FROM random_whisper_cards WHERE id=?", (whisper_id,))
            await query.answer("انتهت صلاحية الهمسة. اكتب «اهمسلي» لتحصل على واحدة جديدة.", show_alert=True)
            return
        await query.answer(content[:200], show_alert=True)
        return

    whisper = await _get_whisper(whisper_id)
    if not whisper:
        await query.answer("الهمسة غير موجودة أو حُذفت.", show_alert=True)
        return

    if action in ("type", "edit_type"):
        if query.from_user.id != whisper["sender_id"]:
            await query.answer("هذه الواجهة ليست لك.", show_alert=True)
            return
        if len(parts) != 4 or parts[3] not in ("t", "m"):
            await query.answer("اختر نوعاً صالحاً.", show_alert=True)
            return
        source_is_group = query.message and query.message.chat.id == whisper["group_id"]
        source_is_private = query.message and query.message.chat.type == "private" and query.message.chat.id == whisper["sender_id"]
        if not (source_is_group or source_is_private):
            await query.answer("افتح لوحة الهمسة من محادثتها الأصلية.", show_alert=True)
            return
        editing = action == "edit_type"
        if not editing and not await _whispers_enabled(whisper["group_id"]):
            await query.answer("الهمسات معطلة في هذه المجموعة حالياً.", show_alert=True)
            return
        expected_state = "choosing_edit_type" if editing else "choosing_type"
        if whisper["state"] != expected_state:
            await query.answer("انتهت صلاحية اختيار نوع الهمسة.", show_alert=True)
            return
        if whisper["expires_at"] and whisper["expires_at"] < time.time():
            fallback = "sent" if whisper["sent_at"] else "draft_ready"
            await execute(
                "UPDATE whispers SET state=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (fallback, whisper_id),
            )
            await query.answer("انتهت مهلة اختيار المحتوى. أعد فتح إدارة الهمسة.", show_alert=True)
            return
        bot_username = None
        if source_is_group:
            try:
                bot_username = (await query.bot.get_me()).username
            except TelegramAPIError:
                bot_username = None
            if not bot_username:
                await query.answer("تعذر إنشاء رابط الخاص الآن. أعد المحاولة بعد قليل.", show_alert=True)
                return

        state = ("editing_" if editing else "awaiting_") + ("text" if parts[3] == "t" else "media")
        await execute(
            "UPDATE whispers SET state=?,expires_at=?,updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND sender_id=?",
            (state, time.time() + 600, whisper_id, query.from_user.id),
        )
        await _set_input_session(query.from_user.id, whisper_id)
        if source_is_private:
            await execute(
                "UPDATE whispers SET private_started_at=COALESCE(private_started_at,?) WHERE id=?",
                (time.time(), whisper_id),
            )
        if source_is_group:
            prompt = (
                "✅ اخترت نوع الهمسة. محتوى الهمسة يُرسل للبوت في الخاص فقط، ولن يُطلب منك إرساله في المجموعة. "
                "اضغط الزر ثم اضغط Start."
            )
            markup = _private_whisper_keyboard(bot_username, whisper_id)
        else:
            prompt = "أرسل نص الهمسة الآن." if parts[3] == "t" else "أرسل صورة أو فيديو أو ملفاً أو صوتاً أو بصمة صوتية/فيديو الآن."
            markup = _input_keyboard(whisper_id)
        if query.message:
            await query.message.edit_text(prompt, reply_markup=markup)
        else:
            await query.bot.send_message(query.from_user.id, prompt, reply_markup=markup)
        await query.answer()
        return

    if action in ("aud", "audn"):
        if (
            query.from_user.id != whisper["sender_id"] or not query.message
            or query.message.chat.type != "private" or not await _public_info(whisper_id)
        ):
            await query.answer("هذه الهمسة ليست لك.", show_alert=True)
            return
        if whisper["state"] != "draft_ready":
            await query.answer("الهمسة انرسلت أو ما عادت جاهزة.", show_alert=True)
            return
        if action == "audn":
            _AUDIENCE_WAIT[query.from_user.id] = whisper_id
            await query.message.edit_text("✍️ اكتب العدد (رقم من 1 إلى 1000):", reply_markup=None)
            await query.answer()
            return
        try:
            count = int(parts[3]) if len(parts) == 4 else -1
        except ValueError:
            count = -1
        if not 0 <= count <= PUBLIC_MAX_VIEWERS:
            await query.answer("اختيار غير صالح.", show_alert=True)
            return
        _AUDIENCE_WAIT.pop(query.from_user.id, None)
        await _publish_public(query.bot, whisper, count or None, query.message)
        await query.answer()
        return

    if action in ("send", "edit", "delete", "confirm_edit", "cancel_edit", "cancel_input", "delete_yes", "delete_no", "manage"):
        is_private_owner_chat = (
            query.message is not None and query.message.chat.type == "private"
            and query.message.chat.id == whisper["sender_id"]
        )
        is_source_group = (
            query.message is not None and query.message.chat.id == whisper["group_id"]
            and action in ("delete", "delete_yes", "delete_no", "cancel_input")
        )
        if query.from_user.id != whisper["sender_id"] or not (is_private_owner_chat or is_source_group):
            await query.answer("هذه الهمسة ليست لك.", show_alert=True)
            return
        if action == "send":
            if not await _whispers_enabled(whisper["group_id"]):
                await query.answer("الهمسات معطلة في هذه المجموعة حالياً.", show_alert=True)
                return
            public = await _public_info(whisper_id)
            if public and not public[1] and whisper["state"] == "draft_ready":
                await query.bot.send_message(
                    query.from_user.id, "👥 مين يشوف الهمسة؟", reply_markup=_audience_keyboard(whisper_id),
                )
                await query.answer()
                return
            sent = await _deliver_whisper(query.bot, whisper_id, query.from_user.id)
            if not sent:
                await query.answer("تعذر نشر بطاقة الهمسة. تأكد من صلاحية زينا لإرسال الرسائل في المجموعة ثم أعد المحاولة.", show_alert=True)
                return
            try:
                if is_source_group:
                    await query.message.edit_text(
                        "✅ تم إرسال إشعار الهمسة للمستلم. محتوى الهمسة خاص ولا يظهر في المجموعة.",
                        reply_markup=None,
                    )
                else:
                    # Remove the whisper content (sender input + preview) from
                    # the sender's chat, leaving a content-free confirmation
                    # that still offers edit/delete.
                    await _wipe_sender_trail(
                        query.bot, whisper["sender_id"], whisper_id,
                        getattr(query.message, "message_id", None),
                    )
                    await query.bot.send_message(
                        whisper["sender_id"],
                        f"✅ تم إرسال همستك #{whisper_id} إلى {html.escape(whisper['recipient_name'])}.\n"
                        "حُذف محتواها من هنا للخصوصية.",
                        reply_markup=_owner_keyboard({**whisper, "state": "sent"}),
                    )
            except TelegramAPIError:
                logger.info("Could not update whisper approval message %s", whisper_id)
            await query.answer("تم إرسال إشعار الهمسة للمستلم.")
            return
        if action == "manage":
            if whisper["state"] == "choosing_type":
                await query.bot.send_message(
                    query.from_user.id, "اختر نوع الهمسة:",
                    reply_markup=_type_keyboard(whisper_id),
                )
            elif whisper["state"] == "choosing_edit_type":
                await query.bot.send_message(
                    query.from_user.id, "اختر نوع المحتوى الجديد:",
                    reply_markup=_type_keyboard(whisper_id, editing=True),
                )
            elif whisper["state"] in _INPUT_STATES:
                prompt = "أرسل النص الجديد للهمسة." if whisper["state"] == "editing_text" else (
                    "أرسل وسائط الهمسة الجديدة." if whisper["state"] == "editing_media" else
                    "أرسل نص الهمسة." if whisper["state"] == "awaiting_text" else
                    "أرسل صورة أو فيديو أو صوتاً أو ملفاً للهمسة."
                )
                await query.bot.send_message(
                    query.from_user.id, prompt, reply_markup=_input_keyboard(whisper_id)
                )
            elif whisper["state"] == "sent":
                await _send_sent_card(query.bot, whisper)
            else:
                await _present_whisper(query.bot, whisper)
            await query.answer()
            return
        if action == "edit":
            if whisper["state"] not in ("draft_ready", "sent"):
                await query.answer("لا يمكن تعديل هذه الهمسة في حالتها الحالية.", show_alert=True)
                return
            await execute(
                "UPDATE whispers SET state='choosing_edit_type',expires_at=?,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND sender_id=?",
                (time.time() + 600, whisper_id, query.from_user.id),
            )
            await query.bot.send_message(
                query.from_user.id,
                "اختر نوع المحتوى الجديد للهمسة:",
                reply_markup=_type_keyboard(whisper_id, editing=True),
            )
            await query.answer()
            return
        if action == "delete":
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ تأكيد الحذف", callback_data=f"wh:delete_yes:{whisper_id}"),
                InlineKeyboardButton(text="❌ إلغاء", callback_data=f"wh:delete_no:{whisper_id}"),
            ]])
            confirmation = f"هل تريد حذف الهمسة #{whisper_id}؟"
            if is_private_owner_chat:
                await query.bot.send_message(query.from_user.id, confirmation, reply_markup=keyboard)
            else:
                await query.message.answer(confirmation, reply_markup=keyboard)
            await query.answer()
            return
        if action == "delete_no":
            if query.message:
                await query.message.edit_text(f"تم إلغاء حذف الهمسة #{whisper_id}.", reply_markup=None)
            await query.answer("تم إلغاء الحذف.")
            return
        if action == "cancel_input":
            if whisper["state"] not in _INPUT_STATES:
                await query.answer("لا يوجد إدخال قيد الانتظار.", show_alert=True)
                return
            if is_source_group:
                await execute(
                    "DELETE FROM whispers WHERE id=? AND sender_id=? AND state IN (?,?,?,?)",
                    (whisper_id, query.from_user.id, *_INPUT_STATES),
                )
                await _clear_input_session(query.from_user.id, whisper_id)
                if query.message:
                    await query.message.edit_text("⏹ أُلغيت عملية الهمسة.", reply_markup=None)
                await query.answer("أُلغيت العملية وحُذفت مسودتها.")
                return
            is_editing = whisper["state"].startswith("editing_")
            new_state = ("sent" if whisper["sent_at"] else "draft_ready") if is_editing else "choosing_type"
            await execute(
                "UPDATE whispers SET state=?,expires_at=NULL,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND sender_id=?",
                (new_state, whisper_id, query.from_user.id),
            )
            await _clear_input_session(query.from_user.id, whisper_id)
            await query.answer("تم إيقاف إدخال المحتوى.")
            if is_editing:
                await _present_whisper(query.bot, await _get_whisper(whisper_id))
            elif query.message:
                await query.message.edit_text(
                    "تم إيقاف الإدخال. يمكنك اختيار نوع آخر أو حذف الهمسة.",
                    reply_markup=_type_keyboard(whisper_id),
                )
            return
        if action == "delete_yes":
            if whisper["state"] in ("sent", "reading") and not await _delete_delivery_messages(query.bot, whisper):
                await query.answer("تعذر سحب الرسالة من محادثة المستلم. لم أحذف سجل الهمسة.", show_alert=True)
                return
            await execute("DELETE FROM whispers WHERE id=? AND sender_id=?", (whisper_id, query.from_user.id))
            await _clear_input_session(query.from_user.id, whisper_id)
            await _wipe_sender_trail(query.bot, whisper["sender_id"], whisper_id)
            await query.answer("تم حذف الهمسة المحددة.")
            if query.message:
                await query.message.edit_text(f"🗑 تم حذف الهمسة #{whisper_id}.", reply_markup=None)
            return
        if action == "cancel_edit":
            new_state = "sent" if whisper["sent_at"] else "draft_ready"
            await execute(
                "UPDATE whispers SET state=?,pending_content_type=NULL,pending_text='',"
                "pending_media_file_id=NULL,pending_caption='',pending_entities_json='[]',"
                "expires_at=NULL,updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND sender_id=?",
                (new_state, whisper_id, query.from_user.id),
            )
            await query.answer("تم إلغاء التعديل.")
            if new_state == "sent":                     # مرسلة: لا نرجع نعرض المحتوى، ونمسح المعاينة
                await _wipe_sender_trail(query.bot, whisper["sender_id"], whisper_id,
                                         getattr(query.message, "message_id", None))
                await _send_sent_card(query.bot, whisper)
            else:
                await _present_whisper(query.bot, await _get_whisper(whisper_id))
            return
        if action == "confirm_edit":
            if whisper["state"] != "confirm_edit" or not whisper["pending_content_type"]:
                await query.answer("لا يوجد تعديل بانتظار التأكيد.", show_alert=True)
                return
            was_sent = whisper["sent_at"] is not None
            if was_sent and not await _whispers_enabled(whisper["group_id"]):
                await query.answer("الهمسات معطلة؛ لم أغيّر النسخة المرسلة.", show_alert=True)
                return
            if was_sent and await _edit_sent_in_place(query.bot, whisper):
                await query.answer("تم تعديل الهمسة.")
                await _wipe_sender_trail(query.bot, whisper["sender_id"], whisper_id,
                                         getattr(query.message, "message_id", None))
                await _send_sent_card(query.bot, whisper, f"✅ تم تعديل همستك #{whisper_id} بنفس رسالتها.")
                return
            if was_sent and not await _delete_delivery_messages(query.bot, whisper):
                await query.answer("تعذر سحب النسخة القديمة؛ لم أغيّر الهمسة.", show_alert=True)
                return
            await execute(
                "UPDATE whispers SET state='draft_ready',content_type=pending_content_type,"
                "text_content=pending_text,media_file_id=pending_media_file_id,caption=pending_caption,"
                "entities_json=pending_entities_json,pending_content_type=NULL,pending_text='',"
                "pending_media_file_id=NULL,pending_caption='',pending_entities_json='[]',"
                "notification_message_id=NULL,group_notification_message_id=NULL,"
                "read_message_id=NULL,read_at=NULL,sent_at=NULL,expires_at=NULL,"
                "updated_at=CURRENT_TIMESTAMP WHERE id=? AND sender_id=?",
                (whisper_id, query.from_user.id),
            )
            await query.answer("تم تأكيد تعديل الهمسة.")
            if was_sent:
                delivered = await _deliver_whisper(query.bot, whisper_id, query.from_user.id)
                if not delivered:
                    refreshed = await _get_whisper(whisper_id)
                    await _present_whisper(query.bot, refreshed)
                    await query.bot.send_message(query.from_user.id, "حُفظ التعديل، لكن تعذر إرسال النسخة الجديدة للمستلم. استخدم زر إرسال الهمسة.")
                else:                                   # انرسلت النسخة الجديدة: نمسح محتواها من عند المرسل
                    await _wipe_sender_trail(query.bot, whisper["sender_id"], whisper_id,
                                             getattr(query.message, "message_id", None))
                    await _send_sent_card(query.bot, whisper, f"✅ تم تعديل همستك #{whisper_id} وانرسلت من جديد.")
            else:
                await _present_whisper(query.bot, await _get_whisper(whisper_id))
            return
        return

    if action == "read":
        is_recipient = query.from_user.id == whisper["recipient_id"]
        in_recipient_private = (
            query.message is not None
            and query.message.chat.type == "private"
            and query.message.chat.id == whisper["recipient_id"]
            and query.message.message_id == whisper["notification_message_id"]
        )
        on_group_card = (
            query.message is not None
            and query.message.chat.id == whisper["group_id"]
            and query.message.message_id == whisper["group_notification_message_id"]
        )
        in_source_group = query.message is not None and query.message.chat.id == whisper["group_id"]
        if query.from_user.id == whisper["sender_id"] and (on_group_card or in_source_group):
            # المرسل يشوف همسته بس: ما تنحسب قراءة ولا تتغير البطاقة ولا يوصل إشعار لأحد
            await query.answer(_sender_popup(whisper, query.from_user.id), show_alert=True)
            return
        public = await _public_info(whisper_id)
        if public:
            if on_group_card:
                await _public_read(query, whisper, public[0])
            else:
                await query.answer("افتح الهمسة من بطاقتها بالقروب.", show_alert=True)
            return
        if not is_recipient or not (in_recipient_private or on_group_card):
            await query.answer("الهمسة لا تخصك.", show_alert=True)
            if query.from_user.id != whisper["recipient_id"]:
                await _notify_unauthorized(query.bot, whisper)
                if on_group_card:
                    await _expose_whisper_attempt(query.bot, whisper, query.from_user)
            return
        if on_group_card and _reads_in_group(whisper):
            await _read_in_group(query, whisper)
            return
        status, updated_whisper, _content = await _reveal_whisper_content(
            query.bot, whisper_id, query.from_user.id
        )
        if status == "already_read":
            await query.answer("قرأت هذه الهمسة من قبل.")
            return
        if status == "locked":
            await query.answer(LOCKED_TEXT, show_alert=True)
            return
        if status == "unavailable":
            await query.answer("الهمسة غير متاحة حالياً.", show_alert=True)
            return
        if status == "delivery_failed":
            await query.answer("تعذر عرض محتوى الهمسة. حاول لاحقاً.", show_alert=True)
            return
        if status != "read":
            await query.answer("الهمسة لا تخصك.", show_alert=True)
            return
        try:
            if on_group_card:
                await query.message.edit_text("✅ تمت قراءة الهمسة الخاصة.", reply_markup=None)
            else:
                await query.message.edit_text(
                    f"✅ قرأت همسة {html.escape(updated_whisper['sender_name'])}.",
                    reply_markup=_after_read_keyboard(updated_whisper),
                )
        except TelegramAPIError:
            logger.info("Could not update read notice for whisper %s", whisper_id)
        await _mark_group_card_read(query.bot, updated_whisper)
        await _notify_whisper_read(query.bot, updated_whisper)
        await query.answer("تم عرض الهمسة لك وحدك.")
        return

    if action == "reply":
        if (
            query.from_user.id != whisper["recipient_id"] or not query.message
            or query.message.chat.type != "private" or query.message.chat.id != whisper["recipient_id"]
        ):
            await query.answer("زر الرد متاح لمستلم الهمسة فقط.", show_alert=True)
            return
        if not whisper["read_at"]:
            await query.answer("اعرض الهمسة أولاً قبل الرد.", show_alert=True)
            return
        if not await _whispers_enabled(whisper["group_id"]):
            await query.answer("الهمسات معطلة في هذه المجموعة حالياً.", show_alert=True)
            return
        if not await _rate_allowed(whisper["group_id"], query.from_user.id):
            await query.answer(await _rate_text(whisper["group_id"]), show_alert=True)
            return
        cur = await execute(
            "INSERT INTO whispers(group_id,group_name,sender_id,recipient_id,sender_name,sender_username,"
            "recipient_name,recipient_username,state) VALUES(?,?,?,?,?,?,?,?,'choosing_type')",
            (
                whisper["group_id"], whisper["group_name"], query.from_user.id, whisper["sender_id"],
                query.from_user.full_name, query.from_user.username,
                whisper["sender_name"], whisper["sender_username"],
            ),
        )
        reply_id = cur.lastrowid
        await query.bot.send_message(
            query.from_user.id,
            "💌 اختر نوع ردك الخاص:",
            reply_markup=_type_keyboard(reply_id),
        )
        await query.answer("أرسلت لك واجهة الرد الخاص.")
        return

    await query.answer("هذا الإجراء غير معروف.", show_alert=True)
