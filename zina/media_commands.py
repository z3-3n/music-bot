import html
import time
from collections import defaultdict, deque

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import Message

from zina.db import all_rows, execute, one
from zina.roles import ROLE_POWER, power

router = Router()

_pending_audio = {}
_dm_rate = defaultdict(lambda: deque(maxlen=6))

FUN_RANKS = (
    "دين", "عامة", "المختلف", "أمثلة", "العكس", "حزورة", "معاني",
    "بات", "خمن", "الأسرع", "إيموجي", "أسئلة", "اسألني", "لغز",
    "روليت", "رياضيات", "إنجليزي", "كت تويت", "حروف", "أحكام",
    "عقاب", "زووم", "كتابة", "كلمات", "ترتيب", "عواصم", "تفكيك", "أعلام", "اسألني",
)


async def _group_admin(m: Message, minimum: int = ROLE_POWER["مدير"]) -> bool:
    if m.chat.type == "private" or not m.from_user:
        await m.reply("هذا الأمر متاح للمخولين داخل المجموعة.")
        return False
    if await power(m.bot, m.chat.id, m.from_user.id) < minimum:
        await m.reply("ليس لديك صلاحية استخدام هذا الأمر.")
        return False
    return True


@router.message(F.text.regexp(r"^\.(أرسل خاص|ارسل خاص)(?:\s|$)"))
async def send_private_message(m: Message):
    if not await _group_admin(m):
        return
    command = ".أرسل خاص" if (m.text or "").startswith(".أرسل خاص") else ".ارسل خاص"
    payload = (m.text or "")[len(command):].strip()
    parts = payload.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await m.reply("الصيغة: أرسل خاص @username أو الآيدي ثم نص الرسالة.")
        return
    target_ref, body = parts[0].strip(), parts[1].strip()
    if len(body) > 3500:
        await m.reply("الرسالة طويلة؛ الحد الأقصى 3500 حرف.")
        return
    now = time.monotonic()
    bucket = _dm_rate[(m.chat.id, m.from_user.id)]
    while bucket and now - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= 5:
        await m.reply("وصلت إلى الحد المؤقت: 5 رسائل خاصة في الدقيقة.")
        return
    try:
        if target_ref.startswith("@"):
            target_row = await one(
                "SELECT user_id FROM user_group_directory WHERE chat_id=? AND username=? COLLATE NOCASE",
                (m.chat.id, target_ref[1:]),
            )
            if not target_row:
                await m.reply("لم أجد هذا اليوزر ضمن المستخدمين الذين رصدهم زينا في المجموعات. يجب أن يظهر العضو برسالة واحدة على الأقل أولاً.")
                return
            target_id = target_row[0]
            member = await m.bot.get_chat_member(m.chat.id, target_id)
            if member.status in ("left", "kicked") or getattr(getattr(member, "user", None), "is_bot", False):
                await m.reply("المستلم ليس عضواً حالياً في هذه المجموعة.")
                return
        elif target_ref.isdigit():
            target_id = int(target_ref)
        else:
            await m.reply("حدد المستلم بيوزر يبدأ بـ @ أو آيدي رقمي.")
            return
        if target_id == m.from_user.id:
            await m.reply("لا حاجة لإرسال رسالة خاصة إلى حسابك.")
            return
        await m.bot.send_message(target_id, html.escape(body))
    except TelegramAPIError:
        await m.reply("تعذر الإرسال. يجب أن يكون المستلم قد بدأ محادثة مع زينا، وأن يكون اليوزر صحيحاً أو الآيدي صالحاً.")
        return
    bucket.append(now)
    await m.reply("📨 تم إرسال الرسالة الخاصة.")


@router.message(F.text.regexp(r"^\.اضف صوت(?:\s|$)"))
async def add_audio_start(m: Message):
    if not await _group_admin(m, ROLE_POWER["مالك اساسي"]):
        return
    parts = (m.text or "").split(maxsplit=2)
    name = parts[2].strip() if len(parts) > 2 else ""
    if not name:
        await m.reply("اكتب اسم الصوت مع الأمر. مثال: اضف صوت نشيد")
        return
    if len(name) > 60:
        await m.reply("اسم الصوت يجب ألا يتجاوز 60 حرفاً.")
        return
    _pending_audio[(m.chat.id, m.from_user.id)] = (name, time.monotonic() + 300)
    await m.reply("أرسل الآن ملف الصوت أو الرسالة الصوتية لحفظها باسم: " + html.escape(name))


class PendingAudioFileFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user or message.chat.type == "private":
            return False
        return (message.chat.id, message.from_user.id) in _pending_audio


@router.message((F.audio | F.voice | F.document), PendingAudioFileFilter())
async def save_audio_file(m: Message):
    if not m.from_user or m.chat.type == "private":
        return
    state = _pending_audio.get((m.chat.id, m.from_user.id))
    if not state:
        return
    name, expires_at = state
    if time.monotonic() > expires_at:
        _pending_audio.pop((m.chat.id, m.from_user.id), None)
        await m.reply("انتهت مهلة إضافة الصوت. ابدأ من جديد بأمر: اضف صوت")
        return
    file_id = None
    if m.audio:
        file_id = m.audio.file_id
    elif m.voice:
        file_id = m.voice.file_id
    elif m.document and (m.document.mime_type or "").startswith("audio/"):
        file_id = m.document.file_id
    if not file_id:
        await m.reply("أرسل ملفاً صوتياً أو رسالة صوتية فقط.")
        return
    await execute(
        "INSERT INTO audios(chat_id,name,file_id,added_by) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id,name) DO UPDATE SET file_id=excluded.file_id,added_by=excluded.added_by",
        (m.chat.id, name, file_id, m.from_user.id),
    )
    _pending_audio.pop((m.chat.id, m.from_user.id), None)
    await m.reply("🎵 تم حفظ الصوت باسم: " + html.escape(name))


@router.message(F.text.regexp(r"^\.الصوتيات$"))
async def list_audios(m: Message):
    if m.chat.type == "private":
        await m.reply("قائمة الصوتيات تظهر داخل المجموعة.")
        return
    rows = await all_rows("SELECT name FROM audios WHERE chat_id=? ORDER BY name COLLATE NOCASE", (m.chat.id,))
    if not rows:
        await m.reply("لا توجد صوتيات محفوظة في هذه المجموعة.")
        return
    lines = ["🎵 <b>الصوتيات المحفوظة</b>"]
    lines.extend(f"{i}. {html.escape(row[0])}" for i, row in enumerate(rows, 1))
    await m.reply("\n".join(lines))


@router.message(F.text.regexp(r"^\.مسح صوت(?:\s|$)"))
async def delete_audio(m: Message):
    if not await _group_admin(m, ROLE_POWER["مالك اساسي"]):
        return
    parts = (m.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[2].strip():
        await m.reply("الصيغة: مسح صوت اسم الصوت")
        return
    cur = await execute("DELETE FROM audios WHERE chat_id=? AND name=?", (m.chat.id, parts[2].strip()))
    await m.reply("تم حذف الصوت." if cur.rowcount else "لم أجد صوتاً بهذا الاسم.")


@router.message(F.text == ".مسح الصوتيات")
async def clear_audios(m: Message):
    if not await _group_admin(m, ROLE_POWER["مالك اساسي"]):
        return
    await execute("DELETE FROM audios WHERE chat_id=?", (m.chat.id,))
    await m.reply("🗑 تم مسح جميع الصوتيات المحفوظة في المجموعة.")


@router.message(F.text == ".رتب التسلية")
async def list_fun_ranks(m: Message):
    if m.chat.type == "private":
        await m.reply("قائمة رتب التسلية تظهر داخل المجموعة.")
        return
    setting = await one(
        "SELECT enabled FROM feature_settings WHERE chat_id=? AND feature='fun_ranks'",
        (m.chat.id,),
    )
    if setting and not setting[0]:
        await m.reply("رتب التسلية معطلة في هذه المجموعة.")
        return
    lines = ["🎮 <b>رتب وأقسام التسلية</b>"]
    lines.extend(f"{i}. {html.escape(name)}" for i, name in enumerate(FUN_RANKS, 1))
    await m.reply("\n".join(lines))


@router.message(F.text.in_({".تفعيل رتب التسلية", ".تعطيل رتب التسلية"}))
async def toggle_fun_ranks(m: Message):
    if not await _group_admin(m):
        return
    enabled = int((m.text or "").startswith(".تفعيل"))
    await execute(
        "INSERT INTO feature_settings(chat_id,feature,enabled) VALUES(?,'fun_ranks',?) "
        "ON CONFLICT(chat_id,feature) DO UPDATE SET enabled=excluded.enabled",
        (m.chat.id, enabled),
    )
    await m.reply("تم تفعيل رتب التسلية." if enabled else "تم تعطيل رتب التسلية.")
