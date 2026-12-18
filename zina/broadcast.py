"""📣 الإذاعة — لمالك البوت (OWNER_IDS) والمطور والمطور الثانوي (المرفوعين بأي قروب أو من فريق المطورين).

بالرد على أي رسالة (نص/صورة/فيديو/صوت…) أو بكتابة الكلام بعد الأمر:
- «اذاعة خاص»               ← لكل مشتركين البوت (اللي ضغطوا Start) توصلهم بخاصهم.
- «اذاعة قروبات»            ← لكل القروبات والقنوات (بدون تثبيت).
- «اذاعة قروبات بالتثبيت»   ← لكل القروبات والقنوات وتتثبت.
- «اذاعة عام»               ← للكل: القروبات والقنوات + المشتركين بالخاص (بدون تثبيت).
- «اذاعة عام بالتثبيت»      ← للكل، وتتثبت بالقروبات والقنوات.
- «ايقاف الاذاعة»           ← يوقف الإذاعة الشغالة (المطور يوقف إذاعته هو، ومالك البوت يوقف الكل).

بالأزرار (الجولة 36): «اذاعة» لحالها بخاص البوت (أو زر «📣 ابدأ إذاعة» بقسم أوامر Dev)
← أزرار أنواع الإذاعة ← تختار ← ترسل الرسالة ← البوت يطلب التأكيد ← «✅ تأكيد الإرسال» يرسلها.

الإذاعة تنحفظ بقاعدة البيانات أول بأول: لو البوت انعاد تشغيله (تحديث/ريستارت الاستضافة) تكمل من حيث وقفت.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from zina.config import OWNER_IDS
from zina.db import all_rows, execute, one

router = Router(name="broadcast")
log = logging.getLogger(__name__)

PRIVATE, GROUPS, ALL = "private", "groups", "all"
KIND_LABELS = {PRIVATE: "المشتركين بالخاص", GROUPS: "القروبات والقنوات", ALL: "الكل (القروبات والقنوات + المشتركين)"}
SEND_GAP = 0.05                      # ~20 رسالة بالثانية (تحت حد تلجرام 30/ث)
SAVE_EVERY = 5                       # نحفظ مكان الإذاعة كل كم رسالة
PROGRESS_EVERY = 4.0                 # تحديث رسالة التقدم كل كم ثانية

_COMMAND = re.compile(r"^\.?\s*[اإأ]ذاع[ةه](?:\s+(.*))?$", re.DOTALL)
_STOP = re.compile(r"^\.?\s*(?:ايقاف|إيقاف|وقف|الغاء|إلغاء)\s+(?:ال)?[اإأ]ذاع[ةه]\s*$")
_TARGETS = {
    PRIVATE: ("خاص", "للخاص", "بالخاص", "الخاص", "مشتركين", "للمشتركين", "المشتركين"),
    GROUPS: ("قروبات", "للقروبات", "القروبات", "مجموعات", "للمجموعات", "المجموعات", "قنوات", "للقنوات", "القنوات"),
    ALL: ("عام", "عامة", "عامه", "للكل", "الكل", "كل", "للجميع", "الجميع"),
}
_PIN_WORDS = ("بالتثبيت", "تثبيت", "بتثبيت", "مثبتة", "مثبته")
_FILLER = ("مع", "و", "والقنوات", "والمجموعات", "والقروبات")

RUNNING: dict[int, asyncio.Task] = {}
STOPPED: set[int] = set()
_PACE = asyncio.Lock()


def is_owner(user) -> bool:
    return bool(user) and user.id in OWNER_IDS


async def can_broadcast(user) -> bool:
    """مالك البوت + المطور والمطور الثانوي (رتبة عامة من «رفع مطور» أو فريق المطورين). «تحديث البوت» يبقى للمالك بس."""
    if not user:
        return False
    if is_owner(user):
        return True
    try:
        from zina.roles import GLOBAL_DEVELOPER_POWER, developer_group_power

        return await developer_group_power(user.id) >= GLOBAL_DEVELOPER_POWER
    except Exception:  # noqa: BLE001
        return False


def parse(text: str) -> tuple[str, bool, str] | None:
    """«اذاعة <لمين> [بالتثبيت] [الكلام]» ← (النوع، تثبيت؟، الكلام). None لو مو أمر إذاعة."""
    match = _COMMAND.match((text or "").strip())
    if not match:
        return None
    rest = (match.group(1) or "").strip()
    first_line, _, more = rest.partition("\n")
    words = first_line.split()
    kind, pin, used = "", False, 0
    for index, word in enumerate(words):
        clean = word.strip("،,:.")
        if not kind and any(clean == item for items in _TARGETS.values() for item in items):
            kind = next(name for name, items in _TARGETS.items() if clean in items)
        elif clean in _PIN_WORDS:
            pin = True
        elif clean in _FILLER and index < 3:
            pass
        else:
            break
        used = index + 1
    if not kind:
        return "", pin, rest
    content = " ".join(words[used:])
    content = (content + ("\n" + more if more else "")).strip()
    return kind, pin, content


USAGE = (
    "📣 <b>أوامر الإذاعة</b> (رد على الرسالة اللي تبي تذيعها، أو اكتب الكلام بعد الأمر):\n"
    "• <code>اذاعة خاص</code> — لكل المشتركين بخاصهم\n"
    "• <code>اذاعة قروبات</code> — للقروبات والقنوات بدون تثبيت\n"
    "• <code>اذاعة قروبات بالتثبيت</code> — للقروبات والقنوات مع التثبيت\n"
    "• <code>اذاعة عام</code> — للكل (القروبات والقنوات + المشتركين)\n"
    "• <code>اذاعة عام بالتثبيت</code> — للكل مع التثبيت بالقروبات والقنوات\n"
    "• <code>ايقاف الاذاعة</code> — يوقف الإذاعة الشغالة"
)


# ═══════════════════════════ قاعدة البيانات ═══════════════════════════
async def init_broadcast_db() -> None:
    await execute("""CREATE TABLE IF NOT EXISTS broadcast_jobs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        pin INTEGER NOT NULL DEFAULT 0,
        from_chat_id INTEGER,
        message_id INTEGER,
        text TEXT,
        targets TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        sent INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0,
        pinned INTEGER NOT NULL DEFAULT 0,
        status_chat_id INTEGER,
        status_message_id INTEGER,
        started_by INTEGER,
        done INTEGER NOT NULL DEFAULT 0,
        command_key TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


async def targets_for(bot: Bot, kind: str) -> list[int]:
    chats: list[int] = []
    if kind in (GROUPS, ALL):
        rows = await all_rows("SELECT chat_id FROM groups_cfg WHERE chat_id < 0")
        chats.extend(int(row[0]) for row in rows)
        try:
            from zina import roles

            chats.extend(int(chat_id) for chat_id in roles.CHANNEL_IDS)
        except Exception:  # noqa: BLE001
            pass
    if kind in (PRIVATE, ALL):
        rows = await all_rows("SELECT user_id FROM bot_subscribers")
        chats.extend(int(row[0]) for row in rows)
    seen: set[int] = set()
    return [chat_id for chat_id in chats if not (chat_id in seen or seen.add(chat_id))]


async def _save(job_id: int, job: dict, done: bool = False) -> None:
    await execute("UPDATE broadcast_jobs SET position=?, sent=?, failed=?, pinned=?, done=? WHERE id=?",
                  (job["position"], job["sent"], job["failed"], job["pinned"], 1 if done else 0, job_id))


async def _load(job_id: int) -> dict | None:
    row = await one("SELECT id,kind,pin,from_chat_id,message_id,text,targets,position,sent,failed,pinned,"
                    "status_chat_id,status_message_id,done FROM broadcast_jobs WHERE id=?", (job_id,))
    if not row:
        return None
    keys = ("id", "kind", "pin", "from_chat_id", "message_id", "text", "targets", "position", "sent", "failed",
            "pinned", "status_chat_id", "status_message_id", "done")
    job = dict(zip(keys, row))
    job["targets"] = json.loads(job["targets"] or "[]")
    return job


# ═══════════════════════════ الإرسال ═══════════════════════════
def progress_text(job: dict, finished: bool = False, stopped: bool = False) -> str:
    total = len(job["targets"])
    head = ("⏹ <b>توقفت الإذاعة</b>" if stopped else "✅ <b>انتهت الإذاعة</b>" if finished
            else "📣 <b>جاري الإذاعة…</b>")
    lines = [head, f"• لـ: {KIND_LABELS.get(job['kind'], job['kind'])}" + (" (مع التثبيت)" if job["pin"] else ""),
             f"• التقدم: {job['position']}/{total}",
             f"• وصلت: {job['sent']}", f"• ما وصلت: {job['failed']}"]
    if job["pin"]:
        lines.append(f"• تثبتت: {job['pinned']}")
    if finished and job["failed"]:
        lines.append("<i>اللي ما وصلت غالباً حاظرين البوت أو طلّعوه من القروب.</i>")
    return "\n".join(lines)


async def _edit_status(bot: Bot, job: dict, **kwargs) -> None:
    if not job.get("status_chat_id") or not job.get("status_message_id"):
        return
    try:
        await bot.edit_message_text(progress_text(job, **kwargs), chat_id=job["status_chat_id"],
                                    message_id=job["status_message_id"])
    except TelegramAPIError:
        pass


async def _deliver(bot: Bot, job: dict, chat_id: int):
    """يرسل الإذاعة لمحادثة وحدة. يرجّع الرسالة المرسلة أو None. يرمي LookupError لو رسالة الأصل انحذفت."""
    for attempt in range(2):
        try:
            async with _PACE:
                if job.get("message_id"):
                    sent = await bot.copy_message(chat_id, job["from_chat_id"], job["message_id"])
                else:
                    sent = await bot.send_message(chat_id, job["text"], parse_mode=None)
                await asyncio.sleep(SEND_GAP)
            return sent
        except TelegramRetryAfter as exc:
            await asyncio.sleep(min(float(exc.retry_after) + 1, 60))
        except TelegramForbiddenError:
            if chat_id > 0:                                  # R62: حاظر البوت ← «إحصائيات زينا»
                try:
                    from zina.bot_stats import private_blocked

                    private_blocked(chat_id)
                except Exception:  # noqa: BLE001
                    pass
            return None
        except TelegramAPIError as exc:
            text = str(exc).lower()
            if "message to copy not found" in text or "message_id_invalid" in text:
                raise LookupError("رسالة الإذاعة انحذفت") from exc
            if attempt == 0 and "too many requests" in text:
                await asyncio.sleep(3)
                continue
            return None
        except Exception:  # noqa: BLE001
            log.exception("📣 إرسال الإذاعة لـ %s فشل", chat_id)
            return None
    return None


async def _pin(bot: Bot, chat_id: int, message_id: int) -> bool:
    try:
        await bot.pin_chat_message(chat_id, message_id)
        return True
    except TelegramRetryAfter as exc:
        await asyncio.sleep(min(float(exc.retry_after) + 1, 60))
        try:
            await bot.pin_chat_message(chat_id, message_id)
            return True
        except TelegramAPIError:
            return False
    except TelegramAPIError:
        return False


async def run_job(bot: Bot, job_id: int) -> None:
    job = await _load(job_id)
    if not job or job["done"]:
        return
    last_edit = 0.0
    stopped = False
    try:
        while job["position"] < len(job["targets"]):
            if job_id in STOPPED:
                stopped = True
                break
            chat_id = job["targets"][job["position"]]
            try:
                sent = await _deliver(bot, job, chat_id)
            except LookupError:
                stopped = True
                job["failed"] += len(job["targets"]) - job["position"]
                job["position"] = len(job["targets"])
                break
            if sent is not None:
                job["sent"] += 1
                if job["pin"] and chat_id < 0 and await _pin(bot, chat_id, sent.message_id):
                    job["pinned"] += 1
            else:
                job["failed"] += 1
            job["position"] += 1
            if job["position"] % SAVE_EVERY == 0:
                await _save(job_id, job)
            if time.monotonic() - last_edit >= PROGRESS_EVERY:
                last_edit = time.monotonic()
                await _edit_status(bot, job)
        await _save(job_id, job, done=True)
        await _edit_status(bot, job, finished=not stopped, stopped=stopped)
        log.info("📣 الإذاعة %s خلصت: وصلت %s، ما وصلت %s", job_id, job["sent"], job["failed"])
    except asyncio.CancelledError:
        await _save(job_id, job)                 # البوت يطفى: نحفظ المكان ونكمل بعد التشغيل
        raise
    finally:
        RUNNING.pop(job_id, None)
        STOPPED.discard(job_id)


def _spawn(bot: Bot, job_id: int) -> None:
    RUNNING[job_id] = asyncio.create_task(run_job(bot, job_id), name=f"broadcast-{job_id}")


async def start_job(bot: Bot, *, kind: str, pin: bool, from_chat_id: int = 0, message_id: int = 0,
                    text: str = "", status_chat_id: int = 0, status_message_id: int = 0,
                    started_by: int = 0, command_key: str = "") -> int:
    targets = await targets_for(bot, kind)
    cur = await execute(
        "INSERT INTO broadcast_jobs(kind,pin,from_chat_id,message_id,text,targets,status_chat_id,"
        "status_message_id,started_by,command_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (kind, 1 if pin else 0, from_chat_id or None, message_id or None, text or None, json.dumps(targets),
         status_chat_id or None, status_message_id or None, started_by or None, command_key or None))
    job_id = int(cur.lastrowid)
    _spawn(bot, job_id)
    return job_id


async def resume_jobs(bot: Bot) -> int:
    """بعد التشغيل: الإذاعات اللي ما خلصت تكمل من حيث وقفت."""
    try:
        rows = await all_rows("SELECT id FROM broadcast_jobs WHERE done=0 ORDER BY id")
    except Exception:  # noqa: BLE001
        log.exception("📣 قراءة الإذاعات المعلّقة فشلت")
        return 0
    for (job_id,) in rows:
        if job_id not in RUNNING:
            _spawn(bot, int(job_id))
    if rows:
        log.info("📣 رجعت أكمل %s إذاعة من حيث وقفت", len(rows))
    return len(rows)


# ═══════════════════════════ الأوامر ═══════════════════════════
async def _is_command(message: Message) -> bool:
    text = message.text or ""
    if parse(text) is None and not _STOP.match(text.strip()):
        return False                                 # أول شي النص (سريع) — بعدين الرتبة
    return await can_broadcast(message.from_user)


@router.message(F.text, _is_command)
async def broadcast_command(message: Message):
    text = (message.text or "").strip()
    if _STOP.match(text):
        mine = set(RUNNING)
        if not is_owner(message.from_user):          # المطور يوقف إذاعته هو بس
            rows = await all_rows("SELECT id FROM broadcast_jobs WHERE started_by=? AND done=0",
                                  (message.from_user.id,))
            mine &= {int(row[0]) for row in rows}
        if not mine:
            await message.reply("ما فيه إذاعة شغالة الحين.")
            return
        STOPPED.update(mine)
        await message.reply("⏹ تم إيقاف الإذاعة.")
        return
    kind, pin, content = parse(text)
    reply = message.reply_to_message
    if not kind and not content and not reply:
        if message.chat.type == "private":           # «اذاعة» لحالها بالخاص ← الأزرار
            await message.answer(KINDS_TEXT, reply_markup=kinds_markup(message.from_user.id))
            return
        await message.reply(USAGE + "\n\n💡 أو أرسل <code>اذاعة</code> بخاص البوت وتطلع لك الأزرار.")
        return
    if not kind or (not reply and not content):
        await message.reply(USAGE)
        return
    if kind == PRIVATE and pin:
        pin = False                                  # التثبيت للقروبات والقنوات بس
    command_key = f"{message.chat.id}:{message.message_id}"
    if await one("SELECT 1 FROM broadcast_jobs WHERE command_key=?", (command_key,)):
        return                                       # نفس الأمر وصل مرة ثانية (بعد ريستارت): ما نكرر الإذاعة
    status = await message.reply(f"📣 <b>بدأت الإذاعة</b> لـ {KIND_LABELS[kind]}{' (مع التثبيت)' if pin else ''}…")
    job_id = await start_job(
        message.bot, kind=kind, pin=pin,
        from_chat_id=message.chat.id if reply else 0, message_id=reply.message_id if reply else 0,
        text="" if reply else content, status_chat_id=message.chat.id,
        status_message_id=status.message_id if status else 0, started_by=message.from_user.id,
        command_key=command_key)
    log.info("📣 إذاعة %s بدأت (%s، تثبيت=%s)", job_id, kind, pin)


# ═══════════════════════════ الإذاعة بالأزرار (خاص البوت) ═══════════════════════════
WIZARD_TTL = 15 * 60
DRAFTS: dict[int, dict] = {}         # user_id ← {"step": content/confirm, kind, pin, chat_id, message_id, expires}
KIND_BUTTONS = (
    ("📩 للمشتركين بالخاص", PRIVATE, 0),
    ("👥 للقروبات والقنوات", GROUPS, 0),
    ("📌 للقروبات والقنوات بالتثبيت", GROUPS, 1),
    ("🌍 للكل (القروبات والقنوات + المشتركين)", ALL, 0),
    ("🌍📌 للكل بالتثبيت", ALL, 1),
)
KINDS_TEXT = "📣 <b>الإذاعة</b>\nاختر لمين تبي ترسل الإذاعة:"
NOT_ALLOWED = "⛔ الإذاعة للمطورين ومالك البوت بس."


def _btn(text: str, data: str, style: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def kinds_markup(user_id: int) -> InlineKeyboardMarkup:
    rows = [[_btn(label, f"bc:{user_id}:k:{kind}:{pin}", "primary")] for label, kind, pin in KIND_BUTTONS]
    rows.append([_btn("❌ إلغاء", f"bc:{user_id}:x", "danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _label(draft: dict) -> str:
    return KIND_LABELS[draft["kind"]] + (" (مع التثبيت)" if draft["pin"] else "")


def _draft(user_id: int, step: str) -> dict | None:
    draft = DRAFTS.get(user_id)
    if not draft or draft["step"] != step:
        return None
    if draft["expires"] < time.monotonic():
        DRAFTS.pop(user_id, None)
        return None
    return draft


class DraftContent(BaseFilter):
    """رسالته الجاية بالخاص (بعد ما اختار نوع الإذاعة) = محتوى الإذاعة."""

    async def __call__(self, message: Message) -> bool:
        if message.chat.type != "private" or not message.from_user or not _draft(message.from_user.id, "content"):
            return False
        text = (message.text or "").strip()
        return not (text and (parse(text) is not None or _STOP.match(text)))


@router.message(DraftContent())
async def draft_content(message: Message):
    draft = DRAFTS[message.from_user.id]
    if not await can_broadcast(message.from_user):
        DRAFTS.pop(message.from_user.id, None)
        return
    draft.update(step="confirm", chat_id=message.chat.id, message_id=message.message_id,
                 expires=time.monotonic() + WIZARD_TTL)
    count = len(await targets_for(message.bot, draft["kind"]))
    uid = message.from_user.id
    await message.reply(
        f"👆 هذي رسالة الإذاعة.\n• لـ: {_label(draft)}\n• توصل لـ: <b>{count}</b>\n\nأكيد ترسلها؟",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [_btn("✅ تأكيد الإرسال", f"bc:{uid}:ok", "success")],
            [_btn("✏️ غيّر الرسالة", f"bc:{uid}:e", "primary"), _btn("❌ إلغاء", f"bc:{uid}:x", "danger")],
        ]),
    )


async def _edit(query: CallbackQuery, text: str, markup=None) -> None:
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except TelegramAPIError:
        pass


@router.callback_query(F.data.startswith("bc:"))
async def wizard_callback(query: CallbackQuery):
    parts = (query.data or "").split(":")
    user = query.from_user
    if len(parts) < 3 or not parts[1].isdigit() or not user or int(parts[1]) != user.id:
        await query.answer("هذي الأزرار تخص اللي فتحها.", show_alert=True)
        return
    if not await can_broadcast(user):
        await query.answer(NOT_ALLOWED, show_alert=True)
        return
    action = parts[2]
    message = query.message
    private = bool(message) and message.chat.type == "private"
    if action == "start":                                   # زر «📣 ابدأ إذاعة» من قسم أوامر Dev
        DRAFTS.pop(user.id, None)
        if private:
            await _edit(query, KINDS_TEXT, kinds_markup(user.id))
            await query.answer()
            return
        try:
            await query.bot.send_message(user.id, KINDS_TEXT, reply_markup=kinds_markup(user.id))
        except TelegramAPIError:
            await query.answer("افتح خاص البوت واضغط Start، بعدها أرسل «اذاعة» هناك.", show_alert=True)
            return
        await query.answer("📩 أرسلت لك أزرار الإذاعة بالخاص", show_alert=True)
        return
    if not message:
        await query.answer("⌛ الرسالة قديمة.", show_alert=True)
        return
    if action == "k" and len(parts) >= 5 and parts[3] in KIND_LABELS:
        kind, pin = parts[3], parts[4] == "1" and parts[3] != PRIVATE
        DRAFTS[user.id] = {"step": "content", "kind": kind, "pin": pin, "expires": time.monotonic() + WIZARD_TTL}
        await _edit(query, f"✍️ أرسل الحين الرسالة اللي تبي تذيعها لـ {_label(DRAFTS[user.id])}\n"
                           "(نص، صورة، فيديو، صوت، ملف… مثل ما هي)",
                    InlineKeyboardMarkup(inline_keyboard=[[_btn("❌ إلغاء", f"bc:{user.id}:x", "danger")]]))
        await query.answer()
        return
    if action == "e":
        draft = _draft(user.id, "confirm")
        if not draft:
            await query.answer("⌛ انتهت الإذاعة، أرسل «اذاعة» من جديد.", show_alert=True)
            return
        draft.update(step="content", expires=time.monotonic() + WIZARD_TTL)
        await _edit(query, f"✍️ أرسل الرسالة الجديدة لـ {_label(draft)}",
                    InlineKeyboardMarkup(inline_keyboard=[[_btn("❌ إلغاء", f"bc:{user.id}:x", "danger")]]))
        await query.answer()
        return
    if action == "x":
        DRAFTS.pop(user.id, None)
        await _edit(query, "❌ انلغت الإذاعة.")
        await query.answer("انلغت")
        return
    if action == "ok":
        draft = _draft(user.id, "confirm")
        if not draft:
            await query.answer("⌛ انتهت الإذاعة أو انرسلت، أرسل «اذاعة» من جديد.", show_alert=True)
            return
        DRAFTS.pop(user.id, None)
        command_key = f"wiz:{draft['chat_id']}:{draft['message_id']}"
        if await one("SELECT 1 FROM broadcast_jobs WHERE command_key=?", (command_key,)):
            await query.answer("انرسلت من قبل ✅")
            return
        await _edit(query, f"📣 <b>بدأت الإذاعة</b> لـ {_label(draft)}…")
        await query.answer("📣 بدأت الإذاعة")
        job_id = await start_job(query.bot, kind=draft["kind"], pin=draft["pin"], from_chat_id=draft["chat_id"],
                                 message_id=draft["message_id"], status_chat_id=message.chat.id,
                                 status_message_id=message.message_id, started_by=user.id, command_key=command_key)
        log.info("📣 إذاعة %s بدأت بالأزرار (%s، تثبيت=%s)", job_id, draft["kind"], draft["pin"])
        return
    await query.answer()
