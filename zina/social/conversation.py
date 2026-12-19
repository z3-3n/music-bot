"""المرحلة 4 (R70): سالفة نايا مع العضو.

- السالفة تبدأ بس لما أحد يرد عليها أو يذكر اسمها (addressing.is_addressed).
- بعد ما ترد عليه، تبقى «السالفة شغالة» معه CONVERSATION_SECONDS: رسايله اللي بعدها تفهم إنها لها
  حتى بدون رد ولا اسم — لو محد ثاني تكلم بينهم.
- لو تكلم أحد ثاني بالنص (مش واضح يكلمها ولا يكلمهم) تسأله «تكلمني؟» / «من قصدك؟» (مرة وحدة بالسالفة):
  - «ايوه» ← تكمل وترد على رسالته الأولى.
  - «لا» / «اكلم فلان» ← «اهااا طيب» / «طيب» (ولو شكرها «العفو») وتنتهي السالفة.
- اللي يرد على عضو ثاني أو يمنشن أحد أو يبدأ باسم واحد من الحاضرين ← مو لها.
- الضحك والإيموجي لحالهم ما ترد عليهم (عشان ما تزعج).
كل شي بالرام بس.
"""
from __future__ import annotations

import contextvars
import logging
import random
import re
import time

from aiogram import BaseMiddleware
from aiogram.client.session.middlewares.base import BaseRequestMiddleware

log = logging.getLogger(__name__)

CONVERSATION_SECONDS = 180.0        # كم تبقى السالفة شغالة بعد آخر رد لها
ASK_SECONDS = 90.0                  # كم تنتظر جواب «تكلمني؟»
MAX_TRACKED = 5000

ASK_TEXTS = ("تكلمني؟", "من قصدك؟")
NO_TEXTS = ("اهااا طيب", "طيب")
THANKS_TEXT = "العفو"

_YES = re.compile(
    r"^(?:اي+وه|اي+وة|اي+وا|ايه|اي|أي+وه|أيوة|إي+ه|ايوه والله|نعم|اكيد|أكيد|يب|يس|yes|yep|ya|"
    r"(?:اي+وه\s+)?(?:انتي|إنتي|انتِ|اياك|إياك|اكلمك|أكلمك)(?:\s+(?:انتي|إنتي))?)"
    r"[\s!.؟?]*$",
    re.IGNORECASE,
)
_NO = re.compile(
    r"^(?:لا+ء?|لأ|لا\s*لا|no|nope|"
    r"(?:لا\s+)?(?:مو|مش|مب|موب)\s+(?:انتي|إنتي|انتِ|لك|ليك)|"
    r"(?:لا\s+)?(?:ا|أ)كلم\s+.+|(?:لا\s+)?(?:قصدي|اقصد|أقصد)\s+.+|"
    r"(?:لا\s+)?(?:شكرا|شكراً|مشكورة|مشكوره|تسلمي|thanks).*)"
    r"[\s!.؟?]*$",
    re.IGNORECASE,
)
_THANKS = re.compile(r"شكر|مشكور|تسلمي|thanks", re.IGNORECASE)
_LAUGH_OR_EMOJI = re.compile(r"^(?:[هخ]{2,}|ه+ه+|[\W\d_]+|lo+l|ha+h[ah]*|[😂🤣😹😅😆]+)+$", re.IGNORECASE)

_ACTIVE: dict[tuple[int, int], float] = {}       # (قروب، عضو) ← لين متى السالفة شغالة
_ASKED: dict[tuple[int, int], float] = {}        # سألته «تكلمني؟» بهالسالفة (لين متى)
_PENDING: dict[tuple[int, int], tuple[float, object]] = {}   # تنتظر جوابه ← (المهلة، رسالته الأولى)


def _now(now: float | None) -> float:
    return time.monotonic() if now is None else now


def _trim(store: dict) -> None:
    if len(store) > MAX_TRACKED:
        for key in list(store)[: len(store) - MAX_TRACKED]:
            store.pop(key, None)


def start(chat_id: int, user_id: int, now: float | None = None) -> None:
    """ردت عليه ← السالفة شغالة (أو تتجدد)."""
    key = (chat_id, user_id)
    _ACTIVE[key] = _now(now) + CONVERSATION_SECONDS
    _ASKED.pop(key, None)
    _trim(_ACTIVE)


def end(chat_id: int, user_id: int) -> None:
    for store in (_ACTIVE, _ASKED, _PENDING):
        store.pop((chat_id, user_id), None)


def forget(chat_id: int) -> None:
    for store in (_ACTIVE, _ASKED, _PENDING):
        for key in [k for k in store if k[0] == chat_id]:
            store.pop(key, None)


def active(chat_id: int, user_id: int, now: float | None = None) -> bool:
    until = _ACTIVE.get((chat_id, user_id))
    if until is None:
        return False
    if _now(now) > until:
        end(chat_id, user_id)
        return False
    return True


def pending(chat_id: int, user_id: int, now: float | None = None):
    """رسالته الأولى لو نايا تنتظر جوابه على «تكلمني؟»، وإلا None."""
    item = _PENDING.get((chat_id, user_id))
    if item is None:
        return None
    if _now(now) > item[0]:
        _PENDING.pop((chat_id, user_id), None)
        end(chat_id, user_id)                      # ما رد ← السالفة خلصت
        return None
    return item[1]


def mark_asked(chat_id: int, user_id: int, message, now: float | None = None) -> None:
    key = (chat_id, user_id)
    current = _now(now)
    _PENDING[key] = (current + ASK_SECONDS, message)
    _ASKED[key] = _ACTIVE.get(key, current + CONVERSATION_SECONDS)
    _trim(_PENDING)


def answer_kind(text: str) -> str | None:
    """جوابه على «تكلمني؟»: "yes" / "no" / None (كلام ثاني)."""
    value = " ".join((text or "").split())
    if not value:
        return None
    if _YES.match(value):
        return "yes"
    if _NO.match(value):
        return "no"
    return None


def no_reply_text(text: str, rng=random) -> str:
    if _THANKS.search(text or ""):
        return THANKS_TEXT
    return rng.choice(NO_TEXTS)


def ask_text(rng=random) -> str:
    return rng.choice(ASK_TEXTS)


def _mentions_someone_else(message, naya_id: int, naya_username: str) -> bool:
    text = getattr(message, "text", None) or ""
    for entity in (getattr(message, "entities", None) or ()):
        kind = getattr(getattr(entity, "type", None), "value", getattr(entity, "type", None))
        user = getattr(entity, "user", None)
        if kind == "text_mention" and user is not None and user.id != naya_id:
            return True
    for username in re.findall(r"@(\w{4,32})", text):
        if not naya_username or username.casefold() != naya_username.casefold():
            return True
    return False


def _starts_with_member_name(text: str, lines, user_id: int) -> bool:
    """«احمد تعال» / «يا احمد» / «ياحمد…» ← يكلم واحد من الحاضرين مو نايا."""
    from zina.social.context import NO_NAME

    words = text.split()
    if not words:
        return False
    candidates = {words[0]}
    if words[0] == "يا" and len(words) > 1:
        candidates.add(words[1])
    elif words[0].startswith("يا") and len(words[0]) > 3:
        candidates.add(words[0][2:])
    names = {line.name.split()[0] for line in lines
             if not line.is_naya and line.user_id != user_id and line.name and line.name != NO_NAME}
    return any(len(word) >= 2 and word in names for word in candidates)


def classify(message, lines, *, naya_id: int, naya_username: str = "", now: float | None = None) -> str | None:
    """رسالة عضو سالفته شغالة مع نايا (بدون رد عليها ولا اسمها):
    "reply" = لها أكيد · "ask" = مش واضح ← تسأله · None = مو لها."""
    chat_id = message.chat.id
    user_id = message.from_user.id
    if not active(chat_id, user_id, now):
        return None
    text = " ".join((getattr(message, "text", None) or "").split())
    if not text or _LAUGH_OR_EMOJI.match(text):
        return None
    reply = getattr(message, "reply_to_message", None)
    target = getattr(reply, "from_user", None) if reply else None
    if target is not None and target.id not in {naya_id, user_id}:
        return None                                # يرد على عضو ثاني
    if _mentions_someone_else(message, naya_id, naya_username):
        return None
    message_id = getattr(message, "message_id", 0) or 0
    history = [line for line in lines if line.message_id != message_id or line.is_naya]
    if _starts_with_member_name(text, history, user_id):
        return None
    last_naya = max((i for i, line in enumerate(history) if line.is_naya), default=None)
    if last_naya is None:
        return None
    others = [line for line in history[last_naya + 1:] if not line.is_naya and line.user_id != user_id]
    if not others:
        return "reply"                             # محد تكلم بينهم ← يكلمها
    if (chat_id, user_id) in _ASKED:
        return None                                # سألته قبل بهالسالفة — ما نزعجه
    return "ask"


async def act(message, action: str) -> None:
    """تنفّذ قرار السالفة: "reply" / "ask" / "yes" / "no"."""
    from zina.social import service, talk

    chat_id, user_id = message.chat.id, message.from_user.id
    from zina.social.events import core as events

    if events.quiet(chat_id):
        return                                      # R78: وقت الفعالية نايا ساكتة (حتى «تكلمني؟»)
    if action == "ask":
        mark_asked(chat_id, user_id, message)
        await service.send(chat_id, ask_text(), reply_to=message.message_id)
    elif action == "no":
        end(chat_id, user_id)
        await service.send(chat_id, no_reply_text(message.text or ""), reply_to=message.message_id)
    elif action == "yes":
        original = pending(chat_id, user_id)
        end(chat_id, user_id)
        talk.spawn_reply(original if original is not None else message)
    elif action == "reply":
        talk.spawn_reply(message)


# ── زينا ردت على الرسالة؟ (عشان نايا ما تكمل سالفة فوق رد زينا أو لعبة أو أمر) ──
_CURRENT: contextvars.ContextVar[dict | None] = contextvars.ContextVar("naya_conversation_watch", default=None)
_REACTION_PREFIXES = ("Send", "Delete", "Restrict", "Ban", "Copy", "Forward", "Edit", "Pin", "Answer")
_NOT_REACTIONS = {"SendChatAction"}


def note_bot_call(method) -> None:
    """أي رسالة/حذف/كتم من زينا بنفس القروب أثناء معالجة الرسالة ← زينا تفاعلت معها."""
    state = _CURRENT.get()
    if state is None:
        return
    name = type(method).__name__
    if name in _NOT_REACTIONS or not name.startswith(_REACTION_PREFIXES):
        return
    chat_id = getattr(method, "chat_id", None)
    if chat_id is None or chat_id == state["chat"]:
        state["reacted"] = True


class ZeenaReactionTracker(BaseRequestMiddleware):
    """ميدلوير جلسة البوت (bot.session.middleware): يسجّل طلبات زينا."""

    async def __call__(self, make_request, bot, method):
        note_bot_call(method)
        return await make_request(bot, method)


class ConversationMiddleware(BaseMiddleware):
    """آخر ميدلوير للرسائل: لو زينا سكتت عن رسالة عضو سالفته شغالة مع نايا ← نايا تكمل معه."""

    async def __call__(self, handler, event, data):
        from zina.social import addressing

        action = None
        try:
            action = await addressing.continuation_action(event)
        except Exception:  # noqa: BLE001
            log.debug("naya conversation", exc_info=True)
        if action is None:
            return await handler(event, data)
        state = {"chat": event.chat.id, "reacted": False}
        token = _CURRENT.set(state)
        try:
            result = await handler(event, data)
        finally:
            _CURRENT.reset(token)
        if not state["reacted"]:
            try:
                from zina.developer_blocks import is_ignored

                if not is_ignored(event.from_user.id):
                    await act(event, action)
            except Exception:  # noqa: BLE001
                log.debug("naya conversation act", exc_info=True)
        return result
