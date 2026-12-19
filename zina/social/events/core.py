"""أساس فعاليات نايا (المرحلة 4).

- زينا (البوت) هو اللي ينزل البطاقات والأزرار — حساب نايا ما يقدر يرسل أزرار.
- نايا تعلّق (رسالة قصيرة بالذكاء) على البداية والنتيجة لو حسابها وذكاؤها شغالين؛ لو لا، الفعالية تكمل عادي.
- فعالية وحدة بس بكل قروب في نفس الوقت. الفعاليات قصيرة (دقايق) وبالرام؛ لو انعاد التشغيل وسطها تنلغي.
- النتايج والنقاط تنحفظ بقاعدة نايا (social_events / social_event_points) عشان «نجوم القروب» بالمرحلة 5.
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import time
from dataclasses import dataclass, field

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters

from zina.social import db, service

log = logging.getLogger("zina.social.events")

START_POWER_ROLE = "ادمن"            # يبدأ الفعاليات يدوياً: ادمن وفوق (ومشرفين تلجرام)
EDIT_GAP = 1.5                       # أقل فاصل بين تعديلين لنفس البطاقة (حدود تلجرام)


@dataclass
class Event:
    kind: str
    chat_id: int
    started_by: int = 0
    card_id: int = 0
    stage: str = "open"
    started_at: float = field(default_factory=time.time)
    data: dict = field(default_factory=dict)
    task: asyncio.Task | None = None
    last_edit: float = 0.0
    edit_task: asyncio.Task | None = None


ACTIVE: dict[int, Event] = {}
_BACKGROUND: set[asyncio.Task] = set()
sleep = asyncio.sleep               # الاختبارات تبدّله


def running(chat_id: int) -> Event | None:
    return ACTIVE.get(chat_id)


def button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def markup(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def esc(text: str) -> str:
    return html.escape(text or "", quote=False)


def name_of(user) -> str:
    """R79: اسم العضو كامل مثل ما هو بحسابه (حتى الرموز واللغات الثانية)."""
    from zina.social import names

    return names.full(user) or "عضو"


async def can_start(bot, chat_id: int, user_id: int) -> bool:
    from zina.roles import ROLE_POWER, power

    try:
        return await power(bot, chat_id, user_id) >= ROLE_POWER[START_POWER_ROLE]
    except Exception:  # noqa: BLE001
        return False


async def send(chat_id: int, text: str, *, reply_markup=None, reply_to: int | None = None) -> int:
    """زينا يرسل. يرجّع رقم الرسالة (0 لو فشل)."""
    if service.BOT is None:
        return 0
    try:
        message = await service.BOT.send_message(
            chat_id, text, reply_markup=reply_markup,
            reply_parameters=ReplyParameters(message_id=reply_to, allow_sending_without_reply=True) if reply_to else None,
        )
        return int(message.message_id)
    except Exception as exc:  # noqa: BLE001
        log.info("🎉 زينا ما قدر يرسل بطاقة الفعالية في %s: %s", chat_id, exc)
        return 0


async def edit(ev: Event, text: str, reply_markup=None) -> None:
    if service.BOT is None or not ev.card_id:
        return
    ev.last_edit = time.monotonic()
    try:
        await service.BOT.edit_message_text(text, chat_id=ev.chat_id, message_id=ev.card_id, reply_markup=reply_markup)
    except Exception as exc:  # noqa: BLE001
        if "not modified" not in str(exc):
            log.debug("🎉 تعديل البطاقة فشل: %s", exc)


def refresh_later(ev: Event, render) -> None:
    """تحديث البطاقة (عدّاد الأصوات/الأسماء) بدون ما نتجاوز حدود تلجرام: تعديل واحد كل EDIT_GAP."""
    if ev.edit_task and not ev.edit_task.done():
        return

    async def runner():
        wait = EDIT_GAP - (time.monotonic() - ev.last_edit)
        if wait > 0:
            await asyncio.sleep(wait)
        if ACTIVE.get(ev.chat_id) is ev:
            text, keyboard = render(ev)
            await edit(ev, text, keyboard)

    ev.edit_task = spawn(runner())


def spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return task


def begin(ev: Event, timeline) -> Event:
    """يسجل الفعالية ويشغّل جدولها الزمني بالخلفية."""
    ACTIVE[ev.chat_id] = ev

    async def runner():
        try:
            await timeline(ev)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("🎉 فعالية %s فشلت", ev.kind)
        finally:
            finish(ev)

    ev.task = spawn(runner())
    return ev


def finish(ev: Event) -> None:
    if ACTIVE.get(ev.chat_id) is ev:
        ACTIVE.pop(ev.chat_id, None)
        from zina.social import initiative

        initiative.note_event_end(ev.chat_id)          # بعد الفعالية تنتظر دقيقتين قبل السالفة الجاية


def cancel(chat_id: int) -> bool:
    ev = ACTIVE.pop(chat_id, None)
    if ev is None:
        return False
    if ev.task and not ev.task.done() and ev.task is not asyncio.current_task():
        ev.task.cancel()
    try:
        from zina.social import initiative

        initiative.note_event_end(chat_id)
    except Exception:  # noqa: BLE001
        log.debug("note_event_end", exc_info=True)
    return True


def cancel_all() -> None:
    for chat_id in list(ACTIVE):
        cancel(chat_id)


async def record(ev: Event, participants: int, points: dict[int, int] | None = None, detail: str = "") -> int:
    """يحفظ نتيجة الفعالية + نقاط الفائزين (تتحول لنجوم بالمرحلة 5). يرجّع رقم الفعالية."""
    now = int(time.time())
    await db.execute(
        "INSERT INTO social_events(chat_id, kind, started_by, started_at, ended_at, participants, detail) "
        "VALUES(?,?,?,?,?,?,?)",
        (ev.chat_id, ev.kind, ev.started_by, int(ev.started_at), now, participants, detail[:300]),
    )
    row = await db.one("SELECT MAX(id) FROM social_events WHERE chat_id=?", (ev.chat_id,))
    event_id = int(row[0]) if row and row[0] else 0
    if points:
        await db.executemany(
            "INSERT INTO social_event_points(event_id, chat_id, user_id, points, reason, at) VALUES(?,?,?,?,?,?)",
            [(event_id, ev.chat_id, uid, pts, ev.kind, now) for uid, pts in points.items() if pts > 0],
        )
    return event_id


async def naya_says(chat_id: int, situation: str, *, reply_to: int | None = None) -> bool:
    """نايا تعلّق بجملة قصيرة على الفعالية (ذكاء). لو مو متاح ← تسكت والفعالية تكمل."""
    if not service.READY:
        return False
    from zina.ai_pool import AIUnavailable
    from zina.social import ai, context, persona, style, talk

    messages = [
        {"role": "system", "content": persona.system_prompt("joke")},
        {"role": "user", "content": (
            f"زينا (البوت) نزّل فعالية بالقروب دحين وأنتِ تعلّقي عليها.\n{situation}\n\n"
            "اكتبي تعليق قصير جداً (جملة وحدة، بالكثير 15 كلمة) يحمّس الأعضاء يشاركوا ويتكلموا مع بعض. "
            "بدون شرح قواعد الفعالية."
        )},
    ]
    try:
        raw = await ai.chat(messages, max_tokens=90)
    except AIUnavailable:
        return False
    except Exception:  # noqa: BLE001
        log.exception("🎉 تعليق نايا فشل")
        return False
    text = style.clean_reply(raw, tone="joke", previous=context.naya_recent_texts(chat_id), max_chars=200)
    if not text:
        return False
    await service.typing(chat_id)
    if talk.human_delay_enabled():
        await sleep(min(4.0, talk.typing_seconds(text)))
    return bool(await service.send(chat_id, text, reply_to=reply_to))


def comments_on(env=None) -> bool:
    """R78 (طلب المالك): نايا ما تحكي مع الفعاليات — تعليقاتها مطفية. SOCIAL_EVENT_COMMENTS=1 يرجّعها."""
    env = os.environ if env is None else env
    return str(env.get("SOCIAL_EVENT_COMMENTS", "0")).strip().lower() in {"1", "true", "yes", "on"}


def quiet(chat_id: int) -> bool:
    """فيه فعالية شغالة بالقروب ← نايا ساكتة (لا تعليق ولا سوالف) لين تخلص."""
    return running(chat_id) is not None


def comment(chat_id: int, situation: str, *, reply_to: int | None = None) -> None:
    """تعليق نايا بالخلفية (ما يأخر الفعالية) — مطفي افتراضياً (R78)."""
    if not comments_on():
        return
    spawn(naya_says(chat_id, situation, reply_to=reply_to))


def names_line(names: list[str], limit: int = 5) -> str:
    shown = "، ".join(names[:limit])
    return shown + (f" و{len(names) - limit} غيرهم" if len(names) > limit else "")
