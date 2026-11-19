import html

from aiogram import Router, F
from aiogram.types import Message
from aiogram.exceptions import TelegramAPIError

from zina.db import execute, all_rows
from zina.roles import power, ROLE_POWER

router = Router()
OWNER_BASIC_POWER = ROLE_POWER["مالك اساسي"]

NORMAL_REPLY_ADD_PATTERN = r"^\.اضف رد(?:\s|$)"
NORMAL_REPLY_DELETE_PATTERN = r"^\.(?:حذف رد|مسح رد)(?:\s|$)"
PURGE_PATTERN = r"^\.(?:امسح|مسح)(?:\s+(\d+))?$"

ACTIVE_MEMBERS_LIMIT_PATTERN = r"^\.ضع عدد المتفاعلين\s+(\d+)$"
PURGE_DEFAULT_LIMIT_PATTERN = r"^\.ضع عدد المسح\s+(\d+)$"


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


@router.message(F.text.regexp(r"^\.اضف رد مميز(?:\s|$)"))
async def add_special_reply(message: Message):
    if not await require_owner_basic(message):
        return
    payload = (message.text or "").split(maxsplit=3)
    if len(payload) < 4 or "=" not in payload[3]:
        await message.reply("الصيغة: اضف رد مميز الكلمة = الرد")
        return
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


@router.message(F.text.in_({".الردود المميزة", "الردود المميزة"}))
async def list_special_replies(message: Message):
    if message.chat.type == "private":
        await message.reply("قائمة الردود المميزة تظهر داخل المجموعة.")
        return
    rows = await all_rows(
        "SELECT keyword,answer FROM special_replies WHERE chat_id=? ORDER BY keyword COLLATE NOCASE",
        (message.chat.id,),
    )
    if not rows:
        await message.reply("لا توجد ردود مميزة محفوظة.")
        return
    lines = ["✨ <b>الردود المميزة</b>"]
    lines.extend(f"• <code>{html.escape(keyword)}</code> = {html.escape(answer[:180])}" for keyword, answer in rows[:50])
    await message.reply("\n".join(lines))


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


@router.message(F.text.in_({".الأوامر المضافة", "الأوامر المضافة"}))
async def list_custom_aliases(message: Message):
    if message.chat.type == "private":
        await message.reply("الأوامر المضافة تظهر داخل المجموعة.")
        return
    rows = await all_rows(
        "SELECT alias,command FROM command_aliases WHERE chat_id=? ORDER BY alias COLLATE NOCASE",
        (message.chat.id,),
    )
    if not rows:
        await message.reply("لا توجد أوامر مضافة لهذه المجموعة.")
        return
    lines = ["🧩 <b>الأوامر المضافة</b>"]
    lines.extend(f"• {html.escape(alias)} ← {html.escape(command)}" for alias, command in rows[:50])
    await message.reply("\n".join(lines))


@router.message(F.text.regexp(NORMAL_REPLY_ADD_PATTERN))
async def add_normal_reply(message: Message):
    if not await require_owner_basic(message):
        return
    payload = (message.text or "").split(maxsplit=2)
    if len(payload) < 3 or "=" not in payload[2]:
        await message.reply("الصيغة: اضف رد الكلمة = الرد")
        return
    keyword, answer = (part.strip() for part in payload[2].split("=", 1))
    if not keyword or not answer or len(keyword) > 80 or len(answer) > 1500:
        await message.reply("تحقق من الكلمة والرد؛ الحد 80 حرفاً للكلمة و1500 للرد.")
        return
    await execute(
        "INSERT INTO filters(chat_id,keyword,answer) VALUES(?,?,?) "
        "ON CONFLICT(chat_id,keyword) DO UPDATE SET answer=excluded.answer",
        (message.chat.id, keyword.casefold(), answer),
    )
    await message.reply("✅ تم حفظ الرد العادي.")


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
    rows = await all_rows(
        "SELECT keyword,answer FROM filters WHERE chat_id=? ORDER BY keyword COLLATE NOCASE",
        (message.chat.id,),
    )
    if not rows:
        await message.reply("لا توجد ردود عادية محفوظة.")
        return
    lines = ["💬 <b>الردود العادية</b>"]
    lines.extend(f"• <code>{html.escape(k)}</code> = {html.escape(a[:160])}" for k, a in rows[:50])
    await message.reply("\n".join(lines))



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
