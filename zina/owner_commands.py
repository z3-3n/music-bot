import html
import json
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
from zina.roles import ROLE_POWER, power

router = Router()
OWNER_BASIC_POWER = ROLE_POWER["مالك اساسي"]

SPECIAL_REPLY_ADD_PATTERN = r"^\.اضف رد مميز(?:\s|$)"
NORMAL_REPLY_ADD_PATTERN = r"^\.اضف رد(?:\s|$)"
NORMAL_REPLY_DELETE_PATTERN = r"^\.(?:حذف رد|مسح رد)(?:\s|$)"
PURGE_PATTERN = r"^\.(?:امسح|مسح)(?:\s+(\d+))?$"

ACTIVE_MEMBERS_LIMIT_PATTERN = r"^\.ضع عدد المتفاعلين\s+(\d+)$"
PURGE_DEFAULT_LIMIT_PATTERN = r"^\.ضع عدد المسح\s+(\d+)$"

COMMAND_LIST_ALIASES = {
    ".الأوامر", "الأوامر", "الاوامر", "اوامر",
    ".الأوامر المضافة", "الأوامر المضافة", "الاوامر المضافة",
}

pending_normal_replies = {}
pending_special_replies = {}

COMMAND_MENU_SECTIONS = {
    "basics": ("الأساسيات", """<b>التشغيل واللوحات</b>
<code>/start</code> — بدء زينا وفتح قائمة الأوامر.
<code>/commands</code> أو «الأوامر» — دليل الأوامر بالأقسام والأزرار.
<code>/help</code> — تعريف مختصر بالأوامر.
<code>/panel</code> — فتح إعدادات المجموعة.
<code>/stats</code> — إحصائيات المجموعة. <code>/id</code> أو «ايدي» — بطاقة الآيدي.
«الاختصارات» — الاختصارات المدمجة والمضافة للمجموعة."""),
    "moderation": ("الإدارة", """استخدم هذه الأوامر بالرد على رسالة العضو، ويلزم أن يكون زينا مشرفاً بالصلاحيات المطلوبة:
«حظر» — حظر العضو. «فك حظر» — إلغاء حظره.
«طرد» — إخراجه من المجموعة. «كتم» / «فك كتم» — تقييد الرسائل أو رفع التقييد.
«تحذير» — إضافة إنذار؛ قد يؤدي تكرار الإنذارات إلى إجراء تلقائي.
«مسح» — حذف الرسالة التي رددت عليها. «مسح 20» — حذف آخر 20 رسالة (من 1 إلى 100).
«تثبيت» — تثبيت الرسالة التي رددت عليها."""),
    "protection": ("الحماية", """أوامر إدارة الحماية للمخولين:
«ترحيب تشغيل» / «ترحيب ايقاف» — تشغيل أو إيقاف رسالة الترحيب.
«منع الروابط تشغيل» / «منع الروابط ايقاف» — التحكم بمنع الروابط.
«منع التكرار تشغيل» / «منع التكرار ايقاف» — التحكم بمنع الإغراق.
«قفل امر» ثم اسم الأمر — اختيار أقل رتبة تسمح باستخدامه. «فتح امر» ثم اسم الأمر — إزالة القفل.
من لوحة <code>/panel</code> يمكن الوصول إلى الأقفال وبقية إعدادات المجموعة."""),
    "ranks": ("الرتب والاستثناء", """بالرد على العضو: «رفع مميز» أو «تنزيل مميز»، ويمكن استخدام بقية أسماء الرتب المتاحة.
«رفع استثناء» أو «رفع اسثناء بالرد» بالرد — استثناء العضو من الحماية والتنظيف الآلي. إسناد/إزالة الاستثناء محصور بمالك المجموعة أو الأساسي/مالك الأساسي.
أي عضو لديه رتبة زينا محمي من الحذف التلقائي، ولا يُحظر أو يُكتم بأوامر الإدارة؛ حذف رسالته يظل متاحاً عبر «مسح بالرد» أو «مسح 10» للمخولين.
«رتبتي» و«صلاحياتي» — عرض رتبتك. قوائم «المالكين»، «المدراء»، «المميزين»، «المستثنين» وغيرها تعرض الأعضاء ذوي الرتب.
الرتبة لا تجعل العضو مشرفاً في تيليجرام ولا تمنحه صلاحيات Telegram الإدارية."""),
    "identity": ("الهوية والإحصاءات", """«ايدي» / «ا» — بطاقة الآيدي مع الاسم والرابط والرتبة.
«اسمي»، «لقبي»، «رتبتي»، «صلاحياتي» — معلومات حسابك في المجموعة.
«المتفاعلين» / «مت» — قائمة أكثر الأعضاء إرسالاً للرسائل مع روابط حساباتهم.
«ضع عدد المتفاعلين 25» — تغيير عدد النتائج (1–100). «مسح عدد المتفاعلين» — تصفير الإحصاءات.
«جهاتي» — أعضاء رصد البوت إضافتهم للمجموعة. «تعديلاتي» — سجل التعديلات المتاحة."""),
    "replies": ("الردود والاختصارات", """«اضف رد» ثم الكلمة والرد، أو «اضف رد الكلمة = الرد». «الردود» لعرضها؛ «حذف رد الكلمة» لحذف رد.
«اضف ردي» ثم كلمة النداء، و«إعدادات ردي» لإدارة ردك الشخصي.
«اضف رد مميز» ثم الكلمة، ثم اتبع الأزرار لإضافة الردود. «الردود المميزة» للعرض.
«اضف امر» — أرسل الأمر الأصلي أولاً ليُحفظ دون تنفيذه، ثم أرسل الاسم البديل. اكتب الاسم البديل لاحقاً لتنفيذ الأمر الأصلي.
«الأوامر» يعرض الدليل؛ «الأوامر المضافة» يعرض الأسماء البديلة المحفوظة. «مسح امر الاسم» لحذف اختصار.
«الغاء» يلغي إدخالاً جارياً قابلاً للإلغاء، ولا يوقف المسابقات أو أوامر الحماية."""),
    "points": ("النقاط والبنك", """«نقاطي»، «سمعتي»، «رصيدي»، «حسابي»، «كشف حساب»، «سجل البنك».
«متصدرين البنك» — ترتيب أصحاب النقاط. «تحويل» بالرد على المستلم ثم اكتب العدد.
«مكافأتي» — استلام المكافأة اليومية. «اضف نقاط» أو «خصم نقاط» بالرد على العضو وإدخال العدد (للمخولين)."""),
    "games": ("الألعاب والترفيه", """«الألعاب» / «قائمة الألعاب» لعرض الألعاب والاختصارات.
ألعاب الأسئلة: «لغز»، «رياضيات»، «عواصم»، «أعلام»، «إنجليزي»، «إيموجي»، «دين»، «عامة»، «كلمات»، «حروف»، «المختلف»، «العكس»، «أمثلة»، «الأسرع»، «ترتيب»، «تفكيك»، «كتابة»، «اسألني».
«نكتة»، «حقيقة»، «تحدي»، «روليت»، «أحكام»، «عقاب». «كت تويت» قد لا يكون مفعلاً في كل إصدار.
لعبة سؤال الذكاء مستقلة عن المسابقات: «سؤال ذكاء» أو «.سؤال ذكاء» ينشئ سؤالاً بأربعة أزرار؛ أول إجابة تحسمه، والصحيح يضيف 5 نقاط للبنك. تحتاج إعداد GROQ_API_KEY.
«رتب التسلية» ثم «تفعيل رتب التسلية» أو «تعطيل رتب التسلية»."""),
    "contests": ("المسابقات", """«المسابقات» لفتح قسم الأسئلة والتصويت والسحوبات. إعداد مسابقات الأسئلة يبدأ من رابط الإعداد في الخاص، ثم نشرها في المجموعة.
أثناء سؤال الأرقام أرسل رقم الخيار الظاهر (١–٤ أو 1–4 بحسب نمط المسابقة)، أو اضغط زر الخيار إذا كانت المسابقة بالأزرار.
«توكيل» بالرد على العضو لتوكيله بإدارة المسابقة؛ وأزرار الإيقاف والاستكمال والإنهاء موجودة برسائل المسابقة.
«تصويت» لبدء إعداد تصويت، و«سحب» أو «السحوبات» لإدارة السحب."""),
    "more": ("المزيد والذكاء", """«قوانين» لعرض القوانين، و«اضف قوانين» ثم النص لتعديلها.
«سؤال+» ثم سؤالك لتشغيل المحادثة الذكية إذا كانت مفعلة للمجموعة.
«همس» بالرد على عضو لإرسال همسة، «همسات» لإدارة الهمسات، و«صيح» لتنبيه العضو بالخاص.
«الصوتيات»، «اضف صوت الاسم» ثم أرسل الملف، «مسح صوت الاسم».
«لوحة المطورين» و«/dev» مخصصان لفريق زينا فقط. بعض الأوامر لا تظهر إلا للمخولين أو عند تفعيل الميزة."""),
}


def command_menu_keyboard():
    keys = list(COMMAND_MENU_SECTIONS)
    rows = [
        [InlineKeyboardButton(text=COMMAND_MENU_SECTIONS[key][0], callback_data=f"cmdmenu:section:{key}")]
        for key in keys
    ]
    rows.append([InlineKeyboardButton(text="🧩 الأوامر المضافة للمجموعة", callback_data="cmdmenu:custom")])
    rows.append([InlineKeyboardButton(text="⚙️ أزرار التفعيل والمنع والقفل", callback_data="cmdmenu:panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def show_command_menu(target: Message | CallbackQuery, section: str | None = None):
    message = target.message if isinstance(target, CallbackQuery) else target
    if section == "custom":
        rows = await all_rows(
            "SELECT alias,command FROM command_aliases WHERE chat_id=? ORDER BY alias COLLATE NOCASE",
            (message.chat.id,),
        ) if message.chat.type != "private" else []
        body = "🧩 <b>الأوامر المضافة للمجموعة</b>"
        body += "\n" + "\n".join(
            f"• <code>{html.escape(alias)}</code> ← {html.escape(command)}"
            for alias, command in rows[:50]
        ) if rows else "\nلا توجد اختصارات مضافة حالياً."
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ كل الأوامر", callback_data="cmdmenu:home")],
            [InlineKeyboardButton(text="⚙️ أزرار التحكم", callback_data="cmdmenu:panel")],
        ])
    elif section in COMMAND_MENU_SECTIONS:
        title, body = COMMAND_MENU_SECTIONS[section]
        body = f"📚 <b>{title}</b>\n\n{body}"
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ كل الأوامر", callback_data="cmdmenu:home")],
            [InlineKeyboardButton(text="⚙️ أزرار التحكم", callback_data="cmdmenu:panel")],
        ])
    else:
        body = (
            "📚 <b>دليل أوامر زينا</b>\n"
            "اختر القسم لمعرفة الأوامر وطريقة استخدامها. بعض الأوامر تتطلب رتبة أو صلاحية مشرف."
        )
        markup = command_menu_keyboard()
    if isinstance(target, CallbackQuery):
        try:
            await message.edit_text(body, reply_markup=markup)
        except TelegramAPIError:
            await message.answer(body, reply_markup=markup)
        await target.answer()
    else:
        await message.answer(body, reply_markup=markup)


@router.message(Command("commands"))
async def command_menu_slash(message: Message):
    await show_command_menu(message)


@router.callback_query(F.data.startswith("cmdmenu:"))
async def command_menu_callback(query: CallbackQuery):
    parts = (query.data or "").split(":")
    if len(parts) > 2 and parts[1] == "section":
        section = parts[2]
    else:
        section = parts[1] if len(parts) > 1 else "home"
    if section == "panel":
        if not query.message or query.message.chat.type == "private":
            await query.answer("افتح أزرار التحكم من داخل المجموعة بكتابة /panel.", show_alert=True)
            return
        from zina.db import ensure_group
        from zina.handlers import settings_keyboard
        from zina.roles import can_manage_group

        chat_id = query.message.chat.id
        if not query.from_user or not await can_manage_group(query.bot, chat_id, query.from_user.id):
            await query.answer("أزرار التحكم متاحة لمدير المجموعة والرتب الأعلى فقط.", show_alert=True)
            return
        await ensure_group(chat_id)
        cfg = await one(
            "SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?",
            (chat_id,),
        )
        await query.message.edit_text(
            "⚙️ <b>أزرار التحكم بالمجموعة</b>\n"
            "اختر قسماً للتفعيل أو التعطيل والمنع والقفل والفتح:",
            reply_markup=settings_keyboard(cfg),
        )
        await query.answer()
        return
    await show_command_menu(query, None if section == "home" else section)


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
    payload = (message.text or "").split(maxsplit=3)
    if len(payload) >= 4 and "=" in payload[3]:
        keyword, answer = (part.strip() for part in payload[3].split("=", 1))
        if not keyword or not answer or len(keyword) > 80 or len(answer) > 1500:
            await message.reply("تحقق من الكلمة والرد؛ الحد 80 حرفاً للكلمة و1500 للرد.")
            return
        await execute(
            "INSERT INTO special_replies(chat_id,keyword,answer,created_by) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,created_by=excluded.created_by",
            (message.chat.id, keyword.casefold(), answer, message.from_user.id),
        )
        await message.reply("✅ تم حفظ الرد المميز.")
        return
    if len(payload) >= 4:
        keyword = payload[3].strip()
        if not keyword or len(keyword) > 80:
            await message.reply("اسم الرد يجب ألا يتجاوز 80 حرفاً.")
            return
        old = await one(
            "SELECT answer FROM special_replies WHERE chat_id=? AND keyword=?",
            (message.chat.id, keyword.casefold()),
        )
        items = _decode_special_items(old[0]) if old else []
        if len(items) >= 10:
            await message.reply("هذه الكلمة لديها عشرة ردود بالفعل؛ احذفها قبل إنشاء قائمة جديدة.")
            return
        pending_special_replies[(message.chat.id, message.from_user.id)] = {
            "stage": "content", "keyword": keyword, "items": items,
            "expires": time.monotonic() + 600,
        }
        await message.reply("أرسل الرد التالي نصاً أو وسائط." if items else "أرسل الرد الأول نصاً أو وسائط.")
        return
    pending_special_replies[(message.chat.id, message.from_user.id)] = {
        "stage": "keyword", "items": [], "expires": time.monotonic() + 600,
    }
    await message.reply("أرسل كلمة الرد المميز التي تريد مطابقتها داخل الرسائل.")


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
            (message.chat.id, keyword.casefold()),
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
            (chat_id, state["keyword"].casefold(), json.dumps(value, ensure_ascii=False), user_id, count),
        )
        pending_special_replies.pop(key, None)
        await query.message.edit_text(
            f"✅ تم حفظ {len(state['items'])} ردود للكلمة «{html.escape(state['keyword'])}». "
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
    cur = await execute(
        "DELETE FROM special_replies WHERE chat_id=? AND keyword=?",
        (message.chat.id, parts[3].strip().casefold()),
    )
    await message.reply("🗑 تم حذف الرد المميز." if cur.rowcount else "لم أجد رداً مميزاً بهذه الكلمة.")


async def _reply_list_page(chat_id: int, kind: str, page: int):
    if kind == "normal":
        total_row = await one("SELECT COUNT(*) FROM filters WHERE chat_id=?", (chat_id,))
        total = total_row[0] if total_row else 0
        page_size = 20
        rows = await all_rows(
            "SELECT keyword,answer,content_type,caption FROM filters WHERE chat_id=? "
            "ORDER BY keyword COLLATE NOCASE LIMIT ? OFFSET ?",
            (chat_id, page_size, page * page_size),
        )
        heading = "💬 <b>الردود العادية</b>"
        lines = [f"{heading} ({total}) · صفحة {page + 1}/{max(1, (total + page_size - 1) // page_size)}"]
        for keyword, answer, content_type, caption in rows:
            sample = answer if content_type == "text" else caption or f"[{content_type}]"
            lines.append(f"• <code>{html.escape(keyword)}</code> = {html.escape((sample or '')[:90])}")
    elif kind == "special":
        total_row = await one("SELECT COUNT(*) FROM special_replies WHERE chat_id=?", (chat_id,))
        total = total_row[0] if total_row else 0
        page_size = 20
        rows = await all_rows(
            "SELECT keyword,answer FROM special_replies WHERE chat_id=? "
            "ORDER BY keyword COLLATE NOCASE LIMIT ? OFFSET ?",
            (chat_id, page_size, page * page_size),
        )
        page_count = max(1, (total + page_size - 1) // page_size)
        lines = [f"✨ <b>الردود المميزة</b> ({total}) · صفحة {page + 1}/{page_count}"]
        for keyword, answer in rows:
            items = _decode_special_items(answer)
            samples = [
                (item.get("answer") or item.get("caption") or f"[{item.get('content_type', 'وسائط')}]")[:35]
                for item in items[:2]
            ]
            lines.append(f"• <code>{html.escape(keyword)}</code> — {len(items)} ردود: {html.escape(' / '.join(samples))}")
    else:
        return "نوع القائمة غير معروف.", None
    page_count = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(page, page_count - 1))
    buttons = []
    if page > 0:
        buttons.append(InlineKeyboardButton(text="⬅️ السابق", callback_data=f"orlist:{kind}:{chat_id}:{page - 1}"))
    if page + 1 < page_count:
        buttons.append(InlineKeyboardButton(text="التالي ➡️", callback_data=f"orlist:{kind}:{chat_id}:{page + 1}"))
    keyboard = InlineKeyboardMarkup(inline_keyboard=[buttons]) if buttons else None
    return "\n".join(lines), keyboard


@router.callback_query(F.data.startswith("orlist:"))
async def owner_reply_list_page_callback(query: CallbackQuery):
    try:
        _, kind, chat_raw, page_raw = (query.data or "").split(":", 3)
        chat_id, page = int(chat_raw), int(page_raw)
    except ValueError:
        await query.answer("زر القائمة غير صالح.", show_alert=True)
        return
    if not query.message or query.message.chat.id != chat_id:
        await query.answer("هذه القائمة ليست في هذه المحادثة.", show_alert=True)
        return
    text, keyboard = await _reply_list_page(chat_id, kind, page)
    await query.message.edit_text(text, reply_markup=keyboard)
    await query.answer()


@router.message(F.text.in_({".الردود المميزة", "الردود المميزة"}))
async def list_special_replies(message: Message):
    if message.chat.type == "private":
        await message.reply("قائمة الردود المميزة تظهر داخل المجموعة.")
        return
    text, keyboard = await _reply_list_page(message.chat.id, "special", 0)
    await message.reply(text, reply_markup=keyboard)


@router.message(F.text.regexp(r"^\.مسح امر(?:\s|$)"))
async def delete_custom_alias(message: Message):
    if not await require_owner_basic(message):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[2].strip():
        await message.reply("الصيغة: مسح امر اسم_الاختصار")
        return
    alias = parts[2].strip()
    cur = await execute(
        "DELETE FROM command_aliases WHERE chat_id=? AND alias=?",
        (message.chat.id, alias),
    )
    await message.reply("🗑 تم حذف الاختصار." if cur.rowcount else "لم أجد هذا الاختصار.")


@router.message(F.text.in_({".الأوامر", ".الاوامر", ".اوامر", "الأوامر", "الاوامر", "اوامر"}))
async def list_all_commands(message: Message):
    await show_command_menu(message)


@router.message(F.text.in_({".الأوامر المضافة", "الأوامر المضافة", "الاوامر المضافة"}))
async def list_custom_aliases(message: Message):
    await show_command_menu(message, "custom")


@router.message(F.text.regexp(NORMAL_REPLY_ADD_PATTERN))
async def add_normal_reply(message: Message):
    if not await require_owner_basic(message):
        return
    payload = (message.text or "").split(maxsplit=2)
    if len(payload) >= 3 and "=" in payload[2]:
        keyword, answer = (part.strip() for part in payload[2].split("=", 1))
        if not keyword or not answer or len(keyword) > 80 or len(answer) > 1500:
            await message.reply("تحقق من الكلمة والرد؛ الحد 80 حرفاً للكلمة و1500 للرد.")
            return
        await execute(
            "INSERT INTO filters(chat_id,keyword,answer,content_type) VALUES(?,?,?,'text') "
            "ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer,"
            "content_type='text',media_file_id=NULL,caption=''",
            (message.chat.id, keyword.casefold(), answer),
        )
        await message.reply("✅ تم حفظ الرد العادي.")
        return
    pending_normal_replies[(message.chat.id, message.from_user.id)] = {
        "stage": "keyword", "expires": time.monotonic() + 300,
    }
    await message.reply("عيوني، وش تبي اسم الرد؟ أرسل الكلمة أو الجملة.")


class PendingNormalReplyFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.chat.type == "private":
            return False
        key = (message.chat.id, message.from_user.id)
        state = pending_normal_replies.get(key)
        if not state:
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
        (message.chat.id, state["keyword"].casefold(), answer, content_type, media_file_id or None, caption),
    )
    pending_normal_replies.pop(key, None)
    await message.reply(f"✅ تم حفظ الرد «{html.escape(state['keyword'])}».")


@router.message(F.text.regexp(NORMAL_REPLY_DELETE_PATTERN))
async def delete_normal_reply(message: Message):
    if not await require_owner_basic(message):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[2].strip():
        await message.reply("الصيغة: حذف رد الكلمة")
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
    text, keyboard = await _reply_list_page(message.chat.id, "normal", 0)
    await message.reply(text, reply_markup=keyboard)



@router.message(F.text.regexp(r"^\.اضف رد ماركداون(?:\s|$)"))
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


@router.message(F.text.regexp(r"^\.مسح رد ماركداون(?:\s|$)"))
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
    rows = await all_rows(
        "SELECT keyword,answer FROM markdown_replies WHERE chat_id=? ORDER BY keyword COLLATE NOCASE",
        (message.chat.id,),
    )
    if not rows:
        await message.reply("لا توجد ردود ماركداون محفوظة.")
        return
    lines = ["📝 <b>ردود الماركداون</b>"]
    lines.extend(f"• <code>{html.escape(k)}</code> = {html.escape(a[:160])}" for k, a in rows[:50])
    await message.reply("\n".join(lines))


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
    "المستثنين": ("roles", "role", "استثناء"),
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
}


@router.message(F.text.regexp(r"^\.مسح\s+(.+)$"))
async def clear_named_list(message: Message):
    if not await require_owner_basic(message):
        return
    name = (message.text or "").strip()[len(".مسح"):].strip()
    spec = CLEARABLE_LISTS.get(name)
    if not spec:
        await message.reply(
            "هذه القائمة غير قابلة للمسح بهذا الأمر، أو أن بياناتها غير محفوظة في قاعدة زينا. "
            "استخدم اسماً من القوائم المدعومة: المالكون الأساسيون، المالكون، المدراء، الأدمنية، "
            "المميزون، الأساسيون، المستثنون، المنشئون، المطورون، المطورون الثانويون، الردود، ردود الماركداون، الردود المميزة، الأوامر المضافة، الصوتيات، المتفاعلون."
        )
        return
    table, column, value = spec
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
