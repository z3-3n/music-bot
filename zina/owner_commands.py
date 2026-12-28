import html
import json
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from zina.db import all_rows, execute, one
from zina.roles import ALL_ROLE_ROWS, ROLE_POWER, power, remove_member_role

router = Router()
logger = logging.getLogger(__name__)
OWNER_BASIC_POWER = ROLE_POWER["مالك اساسي"]

SPECIAL_REPLY_ADD_PATTERN = r"^\.?اضف رد مميز(?:\s|$)"
NORMAL_REPLY_ADD_PATTERN = r"^\.?اضف رد(?!\s+(?:مميز|ماركداون))(?:\s|$)"
NORMAL_REPLY_DELETE_PATTERN = r"^\.?(?:حذف رد|مسح رد)(?:\s|$)"
MARKDOWN_REPLY_ADD_PATTERN = r"^\.?اضف رد ماركداون(?:\s|$)"
MARKDOWN_REPLY_DELETE_PATTERN = r"^\.?(?:مسح|حذف) رد ماركداون(?:\s|$)"
PURGE_PATTERN = r"^\.(?:امسح|مسح)(?:\s+(\d+))?$"

ACTIVE_MEMBERS_LIMIT_PATTERN = r"^\.ضع عدد المتفاعلين\s+(\d+)$"
PURGE_DEFAULT_LIMIT_PATTERN = r"^\.ضع عدد المسح\s+(\d+)$"

COMMAND_LIST_ALIASES = {
    ".الأوامر", "الأوامر", "الاوامر", "اوامر",
    ".الأوامر المضافة", "الأوامر المضافة", "الاوامر المضافة",
}


# Replies created with «عام» by the bot developers are stored under this
# pseudo chat id and answered in every group (the group's own reply wins).
GLOBAL_REPLY_CHAT_ID = 0
GLOBAL_REPLY_POWER = ROLE_POWER["مطور"]


def _is_general_reply_mode(value: str) -> bool:
    parts = (value or "").strip().split(maxsplit=1)
    return bool(parts) and parts[0].casefold() == "عام"


async def _reply_scope(message: Message, general: bool):
    """Return (chat_id to store under, note) for a reply being added."""
    if not general:
        return message.chat.id, ""
    if await power(message.bot, message.chat.id, message.from_user.id) >= GLOBAL_REPLY_POWER:
        return GLOBAL_REPLY_CHAT_ID, " 🌐 (عام لكل المجموعات)"
    return message.chat.id, (
        "\nملاحظة: الرد العام لكل المجموعات للمطورين فقط، فحفظته لهذه المجموعة."
    )


def _strip_general_reply_mode(value: str) -> str:
    parts = (value or "").strip().split(maxsplit=1)
    if parts and parts[0].casefold() == "عام":
        return parts[1].strip() if len(parts) > 1 else ""
    return (value or "").strip()


pending_normal_replies = {}
pending_special_replies = {}

# لوحة الأوامر انتقلت لـ zina/command_menu.py (ملوّنة ومرتبة بالرتب). هنا بس واجهات قديمة.
from zina import command_menu  # noqa: E402

COMMAND_MENU_SECTIONS = {key: (node.label, node.text) for key, node in command_menu.NODES.items()}


async def command_menu_keyboard(include_developer=False, page=0, owner_id=0):
    return await command_menu.home_markup(owner_id)


async def _menu_developer_access(user_id):
    return await command_menu.is_developer(user_id)


async def show_command_menu(target: Message | CallbackQuery, section: str | None = None, page=0):
    await command_menu.show(target, section, page)


async def show_updated_shortcuts(message: Message):
    """Immediately show the live group aliases after a successful add/update."""
    try:
        await show_command_menu(message, "shortcuts")
    except Exception:
        logger.exception("Saved a group command alias, but could not refresh the shortcut menu")


@router.message(Command("commands"))
async def command_menu_slash(message: Message):
    await show_command_menu(message)


@router.callback_query(F.data.startswith("cmdmenu:"))
async def command_menu_callback(query: CallbackQuery):
    parts = (query.data or "").split(":")
    if len(parts) >= 3 and parts[2] == "panel":
        await _open_settings_panel(query, parts)
        return
    await command_menu.handle_callback(query)


PICKER_COMMANDS = {"اختيار ميزات زينا", ".اختيار ميزات زينا", "/features"}


@router.message(F.text.in_(PICKER_COMMANDS))
async def featured_picker_command(message: Message):
    await command_menu.open_picker(message)


REMOVER_COMMANDS = {f"{dot}{verb} ميزات زينا" for dot in ("", ".") for verb in ("ازالة", "إزالة", "حذف", "مسح", "شيل")}


@router.message(F.text.in_(REMOVER_COMMANDS))
async def featured_remover_command(message: Message):
    await command_menu.open_remover(message)


async def _open_settings_panel(query: CallbackQuery, parts):
    if not parts[1].isdigit() or not query.from_user or int(parts[1]) != query.from_user.id:
        await query.answer("هذه الأزرار تخص صاحب الأمر الذي فتح القائمة.", show_alert=True)
        return
    if not query.message or query.message.chat.type == "private":
        await query.answer("افتح إعدادات المجموعة بكتابة /panel داخل المجموعة.", show_alert=True)
        return
    from zina.db import ensure_group
    from zina.handlers import settings_keyboard
    from zina.roles import can_manage_group

    chat_id = query.message.chat.id
    if not await can_manage_group(query.bot, chat_id, query.from_user.id):
        await query.answer("إعدادات المجموعة متاحة لمدير المجموعة والرتب الأعلى فقط.", show_alert=True)
        return
    await ensure_group(chat_id)
    cfg = await one(
        "SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?",
        (chat_id,),
    )
    await query.message.edit_text(
        "⚙️ <b>أزرار التحكم بالمجموعة</b>\nاختر قسماً للتحكم بالإعدادات الفعلية:",
        reply_markup=settings_keyboard(cfg, query.from_user.id),
    )
    await query.answer()


def _extract_response_content(message: Message):
    if message.text:
        return "text", message.text, "", ""
    if message.photo:
        item = max(message.photo, key=lambda media: media.width * media.height)
        return "photo", "", item.file_id, message.caption or ""
    for kind in ("video", "video_note", "animation", "document", "audio", "voice", "sticker"):
        item = getattr(message, kind, None)
        if item:
            return kind, "", item.file_id, message.caption or ""
    return None


def _decode_special_items(raw: str):
    try:
        value = json.loads(raw)
        if isinstance(value, dict) and isinstance(value.get("__zeena_special_v1"), list):
            return value["__zeena_special_v1"][:10]
    except (TypeError, ValueError):
        pass
    return ([{"content_type": "text", "answer": raw, "media_file_id": None, "caption": ""}]
            if raw else [])


def parse_purge_default_count(text: str) -> int:
    import re
    match = re.fullmatch(PURGE_DEFAULT_LIMIT_PATTERN, (text or "").strip())
    if not match:
        raise ValueError("الصيغة: ضع عدد المسح ثم العدد")
    value = int(match.group(1))
    if not 1 <= value <= 100:
        raise ValueError("العدد يجب أن يكون من 1 إلى 100")
    return value

def parse_active_members_limit(text: str) -> int:
    import re
    match = re.fullmatch(ACTIVE_MEMBERS_LIMIT_PATTERN, (text or "").strip())
    if not match:
        raise ValueError("الصيغة: ضع عدد المتفاعلين ثم العدد")
    value = int(match.group(1))
    if not 1 <= value <= 100:
        raise ValueError("العدد يجب أن يكون من 1 إلى 100")
    return value



async def require_owner_basic(message: Message) -> bool:
    if not message.from_user or message.chat.type == "private":
        await message.reply("هذا الأمر متاح داخل المجموعة.")
        return False
    if await power(message.bot, message.chat.id, message.from_user.id) < OWNER_BASIC_POWER:
        await message.reply("هذا الأمر للمالك الأساسي والرتب الأعلى فقط.")
        return False
    return True


@router.message(F.text.regexp(SPECIAL_REPLY_ADD_PATTERN))
async def add_special_reply(message: Message):
    if not await require_owner_basic(message):
        return
    payload = (message.text or "").lstrip(".").split(maxsplit=3)
    general = len(payload) >= 4 and _is_general_reply_mode(payload[3])
    target, scope_note = await _reply_scope(message, general)
    if len(payload) >= 4:
        scoped_payload = _strip_general_reply_mode(payload[3])
        payload = payload[:3] + ([scoped_payload] if scoped_payload else [])
    if len(payload) >= 4 and "=" in payload[3]:
        keyword, answer = (part.strip() for part in payload[3].split("=", 1))
        if not keyword or not answer or len(keyword) > 80 or len(answer) > 1500:
            await message.reply("تحقق من الكلمة والرد؛ الحد 80 حرفاً للكلمة و1500 للرد.")
            return
        await execute(
            "INSERT INTO special_replies(chat_id,keyword,answer,created_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,created_by=excluded.created_by",
            (target, keyword.casefold(), answer, message.from_user.id),
        )
        await message.reply("✅ تم حفظ الرد المميز." + scope_note)
        return
    if len(payload) >= 4:
        keyword = payload[3].strip()
        if not keyword or len(keyword) > 80:
            await message.reply("اسم الرد يجب ألا يتجاوز 80 حرفاً.")
            return
        old = await one(
            "SELECT answer FROM special_replies WHERE chat_id=? AND keyword=?",
            (target, keyword.casefold()),
        )
        items = _decode_special_items(old[0]) if old else []
        if len(items) >= 10:
            await message.reply("هذه الكلمة لديها عشرة ردود بالفعل؛ احذفها قبل إنشاء قائمة جديدة.")
            return
        pending_special_replies[(message.chat.id, message.from_user.id)] = {
            "stage": "content", "keyword": keyword, "items": items,
            "expires": time.monotonic() + 600, "target": target,
        }
        await message.reply(
            ("أرسل الرد التالي نصاً أو وسائط." if items else "أرسل الرد الأول نصاً أو وسائط.") + scope_note
        )
        return
    pending_special_replies[(message.chat.id, message.from_user.id)] = {
        "stage": "keyword", "items": [], "expires": time.monotonic() + 600, "target": target,
    }
    await message.reply("أرسل كلمة الرد المميز التي تريد مطابقتها داخل الرسائل." + scope_note)


def _special_reply_keyboard(chat_id, user_id):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🟢 إضافة رد", callback_data=f"sr:add:{chat_id}:{user_id}"),
        InlineKeyboardButton(text="🔴 تم", callback_data=f"sr:done:{chat_id}:{user_id}"),
    ]])


class PendingSpecialReplyFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.chat.type == "private":
            return False
        state = pending_special_replies.get((message.chat.id, message.from_user.id))
        if not state or time.monotonic() > state["expires"]:
            return False
        if message.text and message.text.strip().startswith((".", "/", "!")):
            return False
        if state["stage"] == "keyword":
            return bool(message.text)
        if state["stage"] == "count":
            return False
        return bool(_extract_response_content(message))


@router.message(PendingSpecialReplyFilter())
async def continue_special_reply(message: Message):
    key = (message.chat.id, message.from_user.id)
    state = pending_special_replies.get(key)
    if not state:
        return
    if not await require_owner_basic(message):
        pending_special_replies.pop(key, None)
        return
    if state["stage"] == "keyword":
        keyword = (message.text or "").strip()
        if not keyword or len(keyword) > 80:
            await message.reply("اسم الرد يجب أن يكون من حرف إلى 80 حرفاً.")
            return
        old = await one(
            "SELECT answer FROM special_replies WHERE chat_id=? AND keyword=?",
            (state.get("target", message.chat.id), keyword.casefold()),
        )
        items = _decode_special_items(old[0]) if old else []
        if len(items) >= 10:
            await message.reply("هذه الكلمة لديها عشرة ردود بالفعل؛ احذفها قبل إنشاء قائمة جديدة.")
            pending_special_replies.pop(key, None)
            return
        state.update(stage="content", keyword=keyword, items=items, expires=time.monotonic() + 600)
        if items:
            await message.reply(f"وجدت {len(items)} ردود محفوظة. أرسل رداً جديداً أو اضغط تم بعد الإضافة.")
        else:
            await message.reply("أرسل الرد الأول نصاً أو وسائط.")
        return
    payload = _extract_response_content(message)
    if not payload:
        return
    content_type, answer, media_file_id, caption = payload
    if (content_type == "text" and len(answer) > 1500) or len(caption) > 1024:
        await message.reply("حد الرد النصي 1500 حرف، وحد تعليق الوسائط 1024 حرفاً.")
        return
    if len(state["items"]) >= 10:
        await message.reply("وصلت إلى الحد الأقصى: عشرة ردود للكلمة الواحدة.")
        return
    state["items"].append({
        "content_type": content_type, "answer": answer,
        "media_file_id": media_file_id, "caption": caption,
    })
    state["expires"] = time.monotonic() + 600
    remaining = 10 - len(state["items"])
    await message.reply(
        f"✅ تمت إضافة الرد ({len(state['items'])}/10). متبقي لك {remaining}. أضف المزيد أو اضغط تم.",
        reply_markup=_special_reply_keyboard(message.chat.id, message.from_user.id),
    )


@router.callback_query(F.data.startswith("sr:"))
async def special_reply_flow_callback(query: CallbackQuery):
    try:
        parts = (query.data or "").split(":")
        action, chat_id, user_id = parts[1], int(parts[2]), int(parts[3])
    except (ValueError, IndexError):
        await query.answer("زر الرد المميز غير صالح.", show_alert=True)
        return
    key = (chat_id, user_id)
    state = pending_special_replies.get(key)
    if (
        query.from_user.id != user_id or not query.message
        or query.message.chat.id != chat_id or not state
        or time.monotonic() > state["expires"]
    ):
        pending_special_replies.pop(key, None)
        await query.answer("انتهت صلاحية هذه الجلسة أو أنها ليست لك.", show_alert=True)
        return
    if await power(query.bot, chat_id, user_id) < OWNER_BASIC_POWER:
        pending_special_replies.pop(key, None)
        await query.answer("هذا الإجراء للمالك الأساسي والرتب الأعلى.", show_alert=True)
        return
    if action == "add":
        if len(state["items"]) >= 10:
            await query.answer("وصلت إلى عشرة ردود لهذه الكلمة.", show_alert=True)
            return
        state["stage"] = "content"
        state["expires"] = time.monotonic() + 600
        await query.answer("أرسل الرد التالي نصاً أو وسائط.")
        await query.message.answer("أرسل الرد التالي نصاً أو وسائط.")
        return
    if action == "done":
        if not state["items"]:
            await query.answer("أضف رداً واحداً على الأقل أولاً.", show_alert=True)
            return
        state["stage"] = "count"
        state["expires"] = time.monotonic() + 300
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="رد واحد لكل رسالة", callback_data=f"sr:count:{chat_id}:{user_id}:1"),
            InlineKeyboardButton(text="ردان لكل رسالة", callback_data=f"sr:count:{chat_id}:{user_id}:2"),
        ]])
        await query.message.edit_text("كم رداً تريد إرساله لكل رسالة تطابق الكلمة؟", reply_markup=keyboard)
        await query.answer()
        return
    if action == "count" and len(parts) == 5 and state["stage"] == "count":
        try:
            count = int(parts[4])
        except ValueError:
            count = 0
        if count not in (1, 2):
            await query.answer("اختر رداً واحداً أو ردين.", show_alert=True)
            return
        value = {"__zeena_special_v1": state["items"]}
        await execute(
            "INSERT INTO special_replies(chat_id,keyword,answer,created_by,responses_per_trigger) "
            "VALUES(?,?,?,?,?) ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,"
            "created_by=excluded.created_by,responses_per_trigger=excluded.responses_per_trigger",
            (state.get("target", chat_id), state["keyword"].casefold(),
             json.dumps(value, ensure_ascii=False), user_id, count),
        )
        pending_special_replies.pop(key, None)
        scope = " في كل المجموعات 🌐" if state.get("target") == GLOBAL_REPLY_CHAT_ID else ""
        await query.message.edit_text(
            f"✅ تم حفظ {len(state['items'])} ردود للكلمة «{html.escape(state['keyword'])}»{scope}. "
            f"سيُرسل {count} لكل رسالة تطابقها."
        )
        await query.answer("تم حفظ الردود المميزة.")
        return
    await query.answer("الإجراء غير صالح.", show_alert=True)


@router.message(F.text.regexp(r"^\.مسح رد مميز(?:\s|$)"))
async def delete_special_reply(message: Message):
    if not await require_owner_basic(message):
        return
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) < 4 or not parts[3].strip():
        await message.reply("الصيغة: مسح رد مميز الكلمة")
        return
    if await _delete_global_reply(message, "special_replies", parts[3]):
        return
    cur = await execute(
        "DELETE FROM special_replies WHERE chat_id=? AND keyword=?",
        (message.chat.id, parts[3].strip().casefold()),
    )
    await message.reply("🗑 تم حذف الرد المميز." if cur.rowcount else "لم أجد رداً مميزاً بهذه الكلمة.")


async def _delete_global_reply(message: Message, table: str, spec: str) -> bool:
    """Developers delete an all-groups reply with «... عام الكلمة»."""
    if table not in ("special_replies", "filters") or not _is_general_reply_mode(spec):
        return False
    keyword = _strip_general_reply_mode(spec)
    if not keyword or await power(message.bot, message.chat.id, message.from_user.id) < GLOBAL_REPLY_POWER:
        return False
    cur = await execute(
        f"DELETE FROM {table} WHERE chat_id=? AND keyword=?",
        (GLOBAL_REPLY_CHAT_ID, keyword.casefold()),
    )
    if not cur.rowcount:
        return False
    await message.reply("🗑 تم حذف الرد العام من كل المجموعات.")
    return True


async def _reply_list_page(chat_id: int, kind: str, page: int, owner_id: int):
    if kind == "normal":
        total_row = await one(
            "SELECT COUNT(*) FROM filters WHERE chat_id IN (?,?)", (chat_id, GLOBAL_REPLY_CHAT_ID)
        )
        total = total_row[0] if total_row else 0
        page_size = 20
        rows = await all_rows(
            "SELECT keyword,answer,content_type,caption,chat_id FROM filters WHERE chat_id IN (?,?) "
            "ORDER BY chat_id=? DESC, keyword COLLATE NOCASE LIMIT ? OFFSET ?",
            (chat_id, GLOBAL_REPLY_CHAT_ID, chat_id, page_size, page * page_size),
        )
        heading = "💬 <b>الردود العادية</b>"
        lines = [f"{heading} ({total}) · صفحة {page + 1}/{max(1, (total + page_size - 1) // page_size)}"]
        for keyword, answer, content_type, caption, owner_chat in rows:
            sample = answer if content_type == "text" else caption or f"[{content_type}]"
            mark = "🌐 " if owner_chat == GLOBAL_REPLY_CHAT_ID else "• "
            lines.append(f"{mark}<code>{html.escape(keyword)}</code> = {html.escape((sample or '')[:90])}")
    elif kind == "special":
        total_row = await one(
            "SELECT COUNT(*) FROM special_replies WHERE chat_id IN (?,?)", (chat_id, GLOBAL_REPLY_CHAT_ID)
        )
        total = total_row[0] if total_row else 0
        page_size = 20
        rows = await all_rows(
            "SELECT keyword,answer,chat_id FROM special_replies WHERE chat_id IN (?,?) "
            "ORDER BY chat_id=? DESC, keyword COLLATE NOCASE LIMIT ? OFFSET ?",
            (chat_id, GLOBAL_REPLY_CHAT_ID, chat_id, page_size, page * page_size),
        )
        page_count = max(1, (total + page_size - 1) // page_size)
        lines = [f"✨ <b>الردود المميزة</b> ({total}) · صفحة {page + 1}/{page_count}"]
        if any(row[2] == GLOBAL_REPLY_CHAT_ID for row in rows):
            lines.append("🌐 = رد عام يشتغل في كل المجموعات")
        for keyword, answer, owner_chat in rows:
            items = _decode_special_items(answer)
            samples = [
                (item.get("answer") or item.get("caption") or f"[{item.get('content_type', 'وسائط')}]")[:35]
                for item in items[:2]
            ]
            mark = "🌐 " if owner_chat == GLOBAL_REPLY_CHAT_ID else "• "
            lines.append(f"{mark}<code>{html.escape(keyword)}</code> — {len(items)} ردود: {html.escape(' / '.join(samples))}")
    elif kind == "markdown":
        total_row = await one("SELECT COUNT(*) FROM markdown_replies WHERE chat_id=?", (chat_id,))
        total = total_row[0] if total_row else 0
        page_size = 20
        rows = await all_rows(
            "SELECT keyword,answer FROM markdown_replies WHERE chat_id=? "
            "ORDER BY keyword COLLATE NOCASE LIMIT ? OFFSET ?",
            (chat_id, page_size, page * page_size),
        )
        page_count = max(1, (total + page_size - 1) // page_size)
        lines = [f"📝 <b>ردود الماركداون</b> ({total}) · صفحة {page + 1}/{page_count}"]
        lines.extend(
            f"• <code>{html.escape(keyword)}</code> = {html.escape(answer[:90])}"
            for keyword, answer in rows
        )
    else:
        return "نوع القائمة غير معروف.", None
    page_count = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(page, page_count - 1))
    buttons = []
    if page > 0:
        buttons.append(InlineKeyboardButton(text="⬅️ السابق", callback_data=f"orlist:{owner_id}:{kind}:{chat_id}:{page - 1}"))
    if page + 1 < page_count:
        buttons.append(InlineKeyboardButton(text="التالي ➡️", callback_data=f"orlist:{owner_id}:{kind}:{chat_id}:{page + 1}"))
    keyboard = InlineKeyboardMarkup(inline_keyboard=[buttons]) if buttons else None
    return "\n".join(lines), keyboard


@router.callback_query(F.data.startswith("orlist:"))
async def owner_reply_list_page_callback(query: CallbackQuery):
    try:
        _, owner_raw, kind, chat_raw, page_raw = (query.data or "").split(":", 4)
        owner_id, chat_id, page = int(owner_raw), int(chat_raw), int(page_raw)
    except ValueError:
        await query.answer("زر القائمة غير صالح.", show_alert=True)
        return
    if not query.message or query.message.chat.id != chat_id or query.from_user.id != owner_id:
        await query.answer("هذه القائمة تخص صاحب الأمر فقط.", show_alert=True)
        return
    text, keyboard = await _reply_list_page(chat_id, kind, page, owner_id)
    await query.message.edit_text(text, reply_markup=keyboard)
    await query.answer()


@router.message(F.text.in_({".الردود المميزة", "الردود المميزة"}))
async def list_special_replies(message: Message):
    if message.chat.type == "private":
        await message.reply("قائمة الردود المميزة تظهر داخل المجموعة.")
        return
    text, keyboard = await _reply_list_page(message.chat.id, "special", 0, message.from_user.id)
    await message.reply(text, reply_markup=keyboard)


@router.message(F.text.regexp(r"^\.?(?:مسح|حذف) امر(?:\s|$)"))
async def delete_custom_alias(message: Message):
    if not await require_owner_basic(message):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[2].strip():
        await message.reply("الصيغة: مسح امر اسم_الاختصار")
        return
    alias = parts[2].strip()
    alias = alias.removeprefix("🌐").strip()
    cur = await execute(
        "DELETE FROM command_aliases WHERE chat_id=? AND alias=?",
        (message.chat.id, alias),
    )
    if not cur.rowcount and await power(message.bot, message.chat.id, message.from_user.id) >= ROLE_POWER["مطور"]:
        cur = await execute("DELETE FROM command_aliases WHERE chat_id=0 AND alias=?", (alias,))
        if cur.rowcount:
            from zina.command_locks import clear_alias_caches

            clear_alias_caches()
            await message.reply("🗑 تم حذف الاختصار العام من كل القروبات.")
            return
    await message.reply("🗑 تم حذف الاختصار." if cur.rowcount else "لم أجد هذا الاختصار.")


@router.message(F.text.in_({".الأوامر", ".الاوامر", ".اوامر", "الأوامر", "الاوامر", "اوامر"}))
async def list_all_commands(message: Message):
    await show_command_menu(message)


@router.message(F.text.in_({".الأوامر المضافة", "الأوامر المضافة", "الاوامر المضافة"}))
async def list_custom_aliases(message: Message):
    await show_command_menu(message, "custom")


async def _require_reply_admin(message: Message, general: bool) -> bool:
    """بالقروب: المالك الأساسي وفوق. بالخاص: الرد العام بس، للمطورين (يشتغل بكل القروبات)."""
    if message.from_user and message.chat.type == "private":
        if general and await power(message.bot, message.chat.id, message.from_user.id) >= GLOBAL_REPLY_POWER:
            return True
        await message.reply("بالخاص تقدر تضيف/تحذف الرد العام بس (للمطورين): اضف رد عام")
        return False
    return await require_owner_basic(message)


@router.message(F.text.regexp(NORMAL_REPLY_ADD_PATTERN))
async def add_normal_reply(message: Message):
    payload = (message.text or "").lstrip(".").split(maxsplit=2)
    general = len(payload) >= 3 and _is_general_reply_mode(payload[2])
    if not await _require_reply_admin(message, general):
        return
    target, scope_note = await _reply_scope(message, general)
    response_spec = _strip_general_reply_mode(payload[2]) if len(payload) >= 3 else ""
    if response_spec and "=" in response_spec:
        keyword, answer = (part.strip() for part in response_spec.split("=", 1))
        if not keyword or not answer or len(keyword) > 80 or len(answer) > 1500:
            await message.reply("تحقق من الكلمة والرد؛ الحد 80 حرفاً للكلمة و1500 للرد.")
            return
        await execute(
            "INSERT INTO filters(chat_id,keyword,answer,content_type) VALUES(?,?,?,'text') "
            "ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,"
            "content_type='text',media_file_id=NULL,caption=''",
            (target, keyword.casefold(), answer),
        )
        await message.reply("✅ تم حفظ الرد العادي." + scope_note)
        return
    pending_normal_replies[(message.chat.id, message.from_user.id)] = {
        "stage": "keyword", "expires": time.monotonic() + 300, "target": target,
    }
    await message.reply("عيوني، وش تبي اسم الرد؟ أرسل الكلمة أو الجملة." + scope_note)


class PendingNormalReplyFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user:
            return False
        key = (message.chat.id, message.from_user.id)
        state = pending_normal_replies.get(key)
        if not state:
            return False
        if message.chat.type == "private" and state.get("target") != GLOBAL_REPLY_CHAT_ID:
            return False
        if time.monotonic() > state["expires"]:
            pending_normal_replies.pop(key, None)
            return False
        if message.text and message.text.strip().startswith((".", "/", "!")):
            return False
        if state["stage"] == "keyword":
            return bool(message.text)
        return bool(_extract_response_content(message))


@router.message(PendingNormalReplyFilter())
async def continue_normal_reply(message: Message):
    key = (message.chat.id, message.from_user.id)
    state = pending_normal_replies.get(key)
    if not state:
        return
    if state["stage"] == "keyword":
        keyword = (message.text or "").strip()
        if not keyword or len(keyword) > 80:
            await message.reply("اسم الرد يجب أن يكون من حرف إلى 80 حرفاً. أعد أمر «اضف رد».")
            pending_normal_replies.pop(key, None)
            return
        state.update(stage="content", keyword=keyword, expires=time.monotonic() + 300)
        await message.reply("آمر تدلل، هات الكلام أو الملصق أو الصورة أو الفيديو الذي تبي أسويه رد.")
        return
    payload = _extract_response_content(message)
    if not payload:
        return
    content_type, answer, media_file_id, caption = payload
    if content_type == "text" and len(answer) > 1500:
        await message.reply("الرد النصي طويل؛ الحد الأقصى 1500 حرف.")
        return
    if len(caption) > 1024:
        await message.reply("التعليق على الوسائط لا يتجاوز 1024 حرفاً.")
        return
    await execute(
        "INSERT INTO filters(chat_id,keyword,answer,content_type,media_file_id,caption) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,content_type=excluded.content_type,"
        "media_file_id=excluded.media_file_id,caption=excluded.caption",
        (state.get("target", message.chat.id), state["keyword"].casefold(), answer,
         content_type, media_file_id or None, caption),
    )
    pending_normal_replies.pop(key, None)
    scope = " لكل المجموعات 🌐" if state.get("target") == GLOBAL_REPLY_CHAT_ID else ""
    await message.reply(f"✅ تم حفظ الرد «{html.escape(state['keyword'])}»{scope}.")


@router.message(F.text.regexp(NORMAL_REPLY_DELETE_PATTERN))
async def delete_normal_reply(message: Message):
    parts = (message.text or "").split(maxsplit=2)
    if not await _require_reply_admin(message, len(parts) >= 3 and _is_general_reply_mode(parts[2])):
        return
    if len(parts) < 3 or not parts[2].strip():
        await message.reply("الصيغة: حذف رد الكلمة")
        return
    if await _delete_global_reply(message, "filters", parts[2]):
        return
    cur = await execute(
        "DELETE FROM filters WHERE chat_id=? AND keyword=?",
        (message.chat.id, parts[2].strip().casefold()),
    )
    await message.reply("🗑 تم حذف الرد." if cur.rowcount else "لم أجد رداً بهذه الكلمة.")


@router.message(F.text.in_({".الردود", "الردود"}))
async def list_normal_replies(message: Message):
    if message.chat.type == "private":
        await message.reply("قائمة الردود تظهر داخل المجموعة.")
        return
    text, keyboard = await _reply_list_page(message.chat.id, "normal", 0, message.from_user.id)
    await message.reply(text, reply_markup=keyboard)



@router.message(F.text.regexp(MARKDOWN_REPLY_ADD_PATTERN))
async def add_markdown_reply(message: Message):
    if not await require_owner_basic(message):
        return
    payload = (message.text or "").split(maxsplit=3)
    if len(payload) < 4 or "=" not in payload[3]:
        await message.reply("الصيغة: اضف رد ماركداون الكلمة = النص")
        return
    keyword, answer = (part.strip() for part in payload[3].split("=", 1))
    if not keyword or not answer or len(keyword) > 80 or len(answer) > 1500:
        await message.reply("تحقق من الكلمة والنص؛ الحد 80 حرفاً للكلمة و1500 للنص.")
        return
    await execute(
        "INSERT INTO markdown_replies(chat_id,keyword,answer,created_by) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,created_by=excluded.created_by",
        (message.chat.id, keyword.casefold(), answer, message.from_user.id),
    )
    await message.reply("✅ تم حفظ رد الماركداون.")


@router.message(F.text.regexp(MARKDOWN_REPLY_DELETE_PATTERN))
async def delete_markdown_reply(message: Message):
    if not await require_owner_basic(message):
        return
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) < 4 or not parts[3].strip():
        await message.reply("الصيغة: مسح رد ماركداون الكلمة")
        return
    cur = await execute(
        "DELETE FROM markdown_replies WHERE chat_id=? AND keyword=?",
        (message.chat.id, parts[3].strip().casefold()),
    )
    await message.reply("🗑 تم حذف رد الماركداون." if cur.rowcount else "لم أجد رداً بهذا الاسم.")


@router.message(F.text.in_({".ردود الماركداون", "ردود الماركداون"}))
async def list_markdown_replies(message: Message):
    if message.chat.type == "private":
        await message.reply("قائمة ردود الماركداون تظهر داخل المجموعة.")
        return
    text, keyboard = await _reply_list_page(message.chat.id, "markdown", 0, message.from_user.id)
    await message.reply(text, reply_markup=keyboard)


@router.message(F.text.regexp(PURGE_PATTERN))
async def purge_messages(message: Message):
    if not await require_owner_basic(message):
        return
    match = __import__("re").fullmatch(PURGE_PATTERN, (message.text or "").strip())
    if not match:
        return
    configured = await all_rows(
        "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='purge_default_count'",
        (message.chat.id,),
    )
    count = int(match.group(1)) if match.group(1) else (int(configured[0][0]) if configured else 1)
    if not 1 <= count <= 100:
        await message.reply("العدد المسموح من 1 إلى 100 رسالة.")
        return
    if not message.reply_to_message and count == 1 and not configured:
        await message.reply("استخدم الأمر بالرد على الرسالة المراد حذفها، أو اكتب: مسح 20. ويمكن ضبط العدد الافتراضي: ضع عدد المسح 20")
        return
    ids = [message.message_id]
    if message.reply_to_message:
        ids.append(message.reply_to_message.message_id)
    else:
        ids.extend(range(max(1, message.message_id-count), message.message_id))
    deleted = 0
    for start in range(0, len(ids), 100):
        try:
            await message.bot.delete_messages(message.chat.id, ids[start:start+100])
            deleted += len(ids[start:start+100])
        except TelegramAPIError:
            for mid in ids[start:start+100]:
                try:
                    await message.bot.delete_message(message.chat.id, mid)
                    deleted += 1
                except TelegramAPIError:
                    pass
    # No confirmation message: keep the cleanup clean.


@router.message(F.text.regexp(PURGE_DEFAULT_LIMIT_PATTERN))
async def set_purge_default_count(message: Message):
    if not await require_owner_basic(message):
        return
    import re
    match = re.fullmatch(PURGE_DEFAULT_LIMIT_PATTERN, (message.text or "").strip())
    if not match:
        return
    try:
        count = parse_purge_default_count(message.text or "")
    except ValueError as exc:
        await message.reply(str(exc))
        return
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'purge_default_count',?,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, count, message.from_user.id),
    )
    await message.reply(f"تم ضبط عدد المسح الافتراضي على {count}. استخدم «امسح» لحذف هذا العدد، أو اكتب رقماً مختلفاً بعد «مسح».")

@router.message(F.text.regexp(ACTIVE_MEMBERS_LIMIT_PATTERN))
async def set_active_members_limit(message: Message):
    if not await require_owner_basic(message):
        return
    try:
        limit = parse_active_members_limit(message.text or "")
    except ValueError as exc:
        await message.reply(str(exc))
        return
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled,updated_by) VALUES(?,'active_members_limit',?,?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=excluded.enabled,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP",
        (message.chat.id, limit, message.from_user.id),
    )
    await message.reply(f"تم ضبط عدد قائمة المتفاعلين على {limit} عضواً.")


@router.message(F.text == ".مسح عدد المتفاعلين")
async def clear_interaction_counts(message: Message):
    if not await require_owner_basic(message):
        return
    cur = await execute("DELETE FROM stats WHERE chat_id=?", (message.chat.id,))
    await message.reply(f"🧹 تم تصفير سجل تفاعل الرسائل لهذه المجموعة. السجلات المحذوفة: {cur.rowcount}. لم تُمسح النقاط أو بيانات المجموعات الأخرى.")



@router.message(F.text == ".مسح الميديا")
async def delete_replied_media(message: Message):
    if not await require_owner_basic(message):
        return
    target = message.reply_to_message
    if not target:
        await message.reply("استخدم «مسح الميديا» بالرد على صورة أو فيديو أو ملف أو رسالة صوتية.")
        return
    is_media = bool(
        target.photo or target.video or target.animation or target.document
        or target.audio or target.voice or target.video_note or target.sticker
    )
    if not is_media:
        await message.reply("الرسالة التي رددت عليها لا تحتوي على وسائط.")
        return
    try:
        await message.bot.delete_messages(message.chat.id, [message.message_id, target.message_id])
    except TelegramAPIError:
        await message.reply("تعذر حذف الوسائط. تأكد من صلاحية زينا في حذف الرسائل وأن الرسالة قابلة للحذف.")


CLEARABLE_LISTS = {
    "المالكين الأساسيين": ("roles", "role", "مالك اساسي"),
    "المالكين": ("roles", "role", "مالك"),
    "المدراء": ("roles", "role", "مدير"),
    "الأدمنية": ("roles", "role", "ادمن"),
    "الادمنية": ("roles", "role", "ادمن"),
    "المميزين": ("roles", "role", "مميز"),
    "الأساسيين": ("roles", "role", "اساسي"),
    "الاساسيين": ("roles", "role", "اساسي"),
    "الأساسي": ("roles", "role", "أساسي"),
    "الاساسي": ("roles", "role", "اساسي"),
    "المستثنين": ("exemptions", None, None),
    "المنشئين": ("roles", "role", "منشئ"),
    "المنشئ": ("roles", "role", "منشئ"),
    "المطورين": ("roles", "role", "مطور"),
    "المطورين الثانويين": ("roles", "role", "مطور ثانوي"),
    "الردود": ("filters", None, None),
    "ردود الماركداون": ("markdown_replies", None, None),
    "الردود المميزة": ("special_replies", None, None),
    "الأوامر المضافة": ("command_aliases", None, None),
    "الصوتيات": ("audios", None, None),
    "المتفاعلين": ("stats", None, None),
    "عدد المسح": ("feature_settings", "feature", "purge_default_count"),
    "المحظورين": ("group_bans", None, None),
}


@router.message(F.text.regexp(r"^\.مسح\s+(?!تفاعل(?:\s|$))(.+)$"))   # «مسح تفاعل» بـ handlers
async def clear_named_list(message: Message):
    if not await require_owner_basic(message):
        return
    name = (message.text or "").strip()[len(".مسح"):].strip()
    spec = CLEARABLE_LISTS.get(name)
    if not spec:
        await message.reply(
            "هذه القائمة غير قابلة للمسح بهذا الأمر، أو أن بياناتها غير محفوظة في قاعدة زينا. "
            "استخدم اسماً من القوائم المدعومة: المالكون الأساسيون، المالكون، المدراء، الأدمنية، "
            "المميزون، الأساسيون، المستثنون، المحظورين، المنشئون، المطورون، المطورون الثانويون، الردود، ردود الماركداون، الردود المميزة، الأوامر المضافة، الصوتيات، المتفاعلون."
        )
        return
    table, column, value = spec
    if table == "group_bans":
        # فك الحظر عند تيليجرام نفسه، مو بس مسح السجل
        banned = await all_rows("SELECT user_id FROM group_bans WHERE chat_id=?", (message.chat.id,))
        freed = 0
        for (banned_id,) in banned:
            try:
                await message.bot.unban_chat_member(message.chat.id, banned_id, only_if_banned=True)
                freed += 1
            except TelegramAPIError as error:
                logger.warning("Could not unban %s: %s", banned_id, error)
        await execute("DELETE FROM group_bans WHERE chat_id=?", (message.chat.id,))
        await message.reply(f"✅ تم مسح قائمة المحظورين وفك الحظر عن {freed} عضو.")
        return
    if table == "roles":
        # العضو ممكن عنده أكثر من رتبة ← نشيل الرتبة ذي بس، والباقي يبقى له
        holders = await all_rows(
            f"SELECT DISTINCT user_id FROM {ALL_ROLE_ROWS} WHERE chat_id=? AND role=?",
            (message.chat.id, value),
        )
        for (holder_id,) in holders:
            await remove_member_role(message.chat.id, holder_id, value)
        await message.reply(
            f"🧹 تم مسح قائمة {html.escape(name)} لهذه المجموعة. السجلات المحذوفة: {len(holders)}."
        )
        return
    if column:
        cur = await execute(
            f"DELETE FROM {table} WHERE chat_id=? AND {column}=?",
            (message.chat.id, value),
        )
    else:
        cur = await execute(f"DELETE FROM {table} WHERE chat_id=?", (message.chat.id,))
    await message.reply(
        f"🧹 تم مسح قائمة {html.escape(name)} لهذه المجموعة. السجلات المحذوفة: {cur.rowcount}."
    )
