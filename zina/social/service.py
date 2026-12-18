"""حساب نايا: تشغيله، دخوله للقروبات، والإرسال بحدود آمنة.

- حساب مستقل بجلسة SOCIAL_SESSION_STRING (غير حساب مساعد الموسيقى).
- يشتغل بوضع «بدون استقبال تحديثات»: بوت زينا هو اللي يقرأ القروب، ونايا تتكلم بس.
  كذا ما تستهلك المعالج بقراءة رسائل آلاف الأعضاء.
- أي خطأ هنا ما يطلع برا: زينا والموسيقى يكملون عادي.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque

from zina.social import config

log = logging.getLogger("zina.social")

BOT = None
CLIENT = None
ME_ID = 0
USERNAME = ""
READY = False
REASON = "لسا ما اشتغلت."
PAUSED_UNTIL = 0.0
MEMBER_READY: set[int] = set()

_SENT_TIMES: deque[float] = deque()
_LAST_IN_CHAT: dict[int, float] = {}
_CHAT_LOCKS: dict[int, asyncio.Lock] = {}

# حساب مساعد الموسيقى المعروف — حماية إضافية: نايا ما تشتغل عليه أبداً
KNOWN_MUSIC_ASSISTANT_IDS = {6718096038}
ASSISTANT_REASON = "⛔ الجلسة حقت حساب مساعد الموسيقى! نايا تحتاج حساب جديد مستقل."


def _calls_need_updates() -> bool:
    try:
        from zina.social import voice_call

        return voice_call.enabled()
    except Exception:  # noqa: BLE001
        return False


def _music_assistant_ids() -> set[int]:
    ids = set(KNOWN_MUSIC_ASSISTANT_IDS)
    try:
        from zina.music import engine

        if engine.ASSISTANT_ID:
            ids.add(int(engine.ASSISTANT_ID))
    except Exception:  # noqa: BLE001
        pass
    return ids


def status_line() -> str:
    if READY:
        return f"🟢 متصل{(' (@' + USERNAME + ')') if USERNAME else ''}"
    return f"🔴 مو شغال — {REASON}"


def _reason_from_error(text: str) -> str:
    if "USER_DEACTIVATED" in text:
        return "حساب نايا محذوف أو محظور من تلجرام."
    if any(code in text for code in ("AUTH_KEY_UNREGISTERED", "SESSION_REVOKED", "SESSION_EXPIRED",
                                     "AUTH_KEY_DUPLICATED")):
        return "جلسة نايا (SOCIAL_SESSION_STRING) انتهت أو انحذفت — استخرج واحدة جديدة."
    if "API_ID" in text:
        return "API_ID أو API_HASH غلط."
    if "unpack requires" in text or "Incorrect padding" in text:
        return "الجلسة (SOCIAL_SESSION_STRING) منسوخة غلط — انسخها كاملة مرة ثانية على سطر واحد."
    return f"تعذّر تشغيل حساب نايا: {text[:150]}"


async def start(bot) -> bool:
    """يشغّل حساب نايا. ما يرمي أخطاء أبداً."""
    global BOT, CLIENT, ME_ID, USERNAME, READY, REASON
    BOT = bot
    if config.kill_switch():
        REASON = "موقوفة من الإعدادات (SOCIAL_DISABLED)."
        log.info("🌸 نايا موقوفة (SOCIAL_DISABLED)")
        return False
    missing = [label for label, value in (("SOCIAL_SESSION_STRING", config.session_string()),
                                          ("API_ID", config.api_id()), ("API_HASH", config.api_hash()))
               if not value]
    if missing:
        REASON = "ناقص في ملف .env: " + "، ".join(missing)
        log.info("🌸 نايا متوقفة: ناقص %s", ", ".join(missing))
        return False
    problem = config.session_problem(config.session_string())
    if problem:
        REASON = problem
        log.error("🌸 نايا متوقفة: %s", problem)
        return False
    if config.session_string() == config.clean_session(os.getenv("SESSION_STRING")):
        # ما نفتح الجلسة أصلاً: فتح نفس الجلسة مرتين ممكن يطفّي حساب المساعد.
        REASON = ASSISTANT_REASON
        log.error("🌸 نايا متوقفة: SOCIAL_SESSION_STRING نفس SESSION_STRING حق المساعد")
        return False
    try:
        from pyrogram import Client

        CLIENT = Client(
            name="naya_social",
            api_id=config.api_id(),
            api_hash=config.api_hash(),
            session_string=config.session_string(),
            in_memory=True,
            # مكتبة المكالمات (py-tgcalls) تعتمد على تحديثات تلجرام (مين بالمكالمة، انقطعت/انطردت...)،
            # فلو المكالمات شغالة لازم التحديثات تكون مفتوحة — وإلا تدخل المكالمة وما تسمع وتطيح بدون ما ندري.
            no_updates=not _calls_need_updates(),
        )
        await CLIENT.start()
        me = await CLIENT.get_me()
    except Exception as exc:  # noqa: BLE001
        REASON = _reason_from_error(str(exc))
        log.error("🌸 نايا متوقفة: %s", REASON)
        CLIENT = None
        return False
    if me.id in _music_assistant_ids():
        REASON = ASSISTANT_REASON
        log.error("🌸 نايا متوقفة: الجلسة حقت حساب المساعد")
        try:
            await CLIENT.stop()
        except Exception:  # noqa: BLE001
            pass
        CLIENT = None
        return False
    ME_ID, USERNAME = me.id, me.username or ""
    READY = True
    REASON = ""
    log.info("🌸 نايا جاهزة: %s (%s)", USERNAME or "-", ME_ID)
    return True


async def stop() -> None:
    global READY, CLIENT
    READY = False
    if CLIENT is not None:
        try:
            await CLIENT.stop()
        except Exception:  # noqa: BLE001
            log.debug("naya stop", exc_info=True)
    CLIENT = None


# ═══════════════════════════ الدخول للقروب ═══════════════════════════
async def _resolve(chat_id: int) -> None:
    try:
        await CLIENT.resolve_peer(chat_id)
    except Exception:  # noqa: BLE001
        async for dialog in CLIENT.get_dialogs():
            if dialog.chat and dialog.chat.id == chat_id:
                break


async def ensure_member(chat_id: int) -> list[str]:
    """يتأكد إن نايا داخل القروب (زينا يدخّلها برابط دعوة) ويرفعها مشرف بأقل صلاحية.

    يرجّع ملاحظات للمشرفين (فاضية = كل شي تمام). يرمي RuntimeError لو ما قدرت تدخل.
    """
    from aiogram.exceptions import TelegramAPIError
    from pyrogram.errors import InviteRequestSent, RPCError, UserAlreadyParticipant

    if not READY:
        raise RuntimeError(REASON or "حساب نايا مو شغال.")
    notes: list[str] = []
    need_join = False
    status = ""
    try:
        member = await BOT.get_chat_member(chat_id, ME_ID)
        status = str(getattr(member, "status", ""))
        if status.endswith("kicked"):
            try:
                await BOT.unban_chat_member(chat_id, ME_ID, only_if_banned=True)
            except TelegramAPIError as exc:
                raise RuntimeError("نايا محظورة بالقروب، فكّوا الحظر عنها.") from exc
            need_join = True
        elif status.endswith("left"):
            need_join = True
    except TelegramAPIError:
        need_join = True
    if need_join:
        try:
            chat = await BOT.get_chat(chat_id)
            link = (f"@{chat.username}" if chat.username else None) or chat.invite_link
            if not link:
                link = await BOT.export_chat_invite_link(chat_id)
        except TelegramAPIError as exc:
            raise RuntimeError("ارفعوا زينا مشرف بصلاحية «دعوة المستخدمين» عشان يدخّل نايا.") from exc
        try:
            await CLIENT.join_chat(link.lstrip("@") if link.startswith("@") else link)
        except UserAlreadyParticipant:
            pass
        except InviteRequestSent:
            try:
                await BOT.approve_chat_join_request(chat_id, ME_ID)
            except TelegramAPIError as exc:
                raise RuntimeError("وافقوا على طلب انضمام نايا للقروب.") from exc
        except RPCError as exc:
            raise RuntimeError(f"تعذّر دخول نايا للقروب: {exc}") from exc
        await asyncio.sleep(1)
    await _resolve(chat_id)
    if not status.endswith(("administrator", "creator")):
        # مشرف بأقل صلاحية ممكنة (بس عشان الوضع البطيء ما يأخرها) — بدون حذف أو حظر أو أي شي ثاني.
        try:
            await BOT.promote_chat_member(chat_id, ME_ID, can_manage_chat=True)
            try:
                await BOT.set_chat_administrator_custom_title(chat_id, ME_ID, config.name()[:16])
            except TelegramAPIError:
                pass
        except TelegramAPIError:
            notes.append("ما قدرت أرفع نايا مشرف (زينا يحتاج صلاحية «إضافة مشرفين»). تشتغل عادي، "
                         "بس لو القروب فيه وضع بطيء بتتأخر رسائلها.")
    MEMBER_READY.add(chat_id)
    return notes


async def leave(chat_id: int) -> None:
    MEMBER_READY.discard(chat_id)
    if not READY:
        return
    try:
        await CLIENT.leave_chat(chat_id)
    except Exception as exc:  # noqa: BLE001
        log.info("🌸 نايا ما قدرت تطلع من %s: %s", chat_id, exc)


# ═══════════════════════════ الإرسال ═══════════════════════════
async def typing(chat_id: int, action: str = "typing") -> None:
    """«نايا تكتب...» (أو «تسجل صوت...» لما action="record") — شكلي بس، وأي خطأ يتجاهل."""
    if not READY:
        return
    try:
        from pyrogram import enums

        kind = enums.ChatAction.RECORD_AUDIO if action == "record" else enums.ChatAction.TYPING
        await CLIENT.send_chat_action(chat_id, kind)
    except Exception:  # noqa: BLE001
        log.debug("naya typing", exc_info=True)


def _global_budget_ok(now: float) -> bool:
    while _SENT_TIMES and now - _SENT_TIMES[0] > 60:
        _SENT_TIMES.popleft()
    return len(_SENT_TIMES) < config.MAX_MESSAGES_PER_MINUTE


_PEERS_OK: set[int] = set()


async def _ensure_peers(chat_id: int, text: str) -> None:
    """رابط الاسم (tg://user?id=) يحتاج نايا تعرف حساب الشخص، وإلا تلجرام يشيل الرابط ويبقى الاسم عادي.

    لو ما تعرفه: نجيبه باليوزر (لو معروف) أو ندوّر عليه بأعضاء القروب باسمه.
    """
    from pyrogram.errors import RPCError

    from zina.social import context, mentions

    for user_id, name in mentions.linked_ids(text)[:5]:
        if user_id in _PEERS_OK:
            continue
        try:
            await CLIENT.resolve_peer(user_id)
            _PEERS_OK.add(user_id)
            continue
        except (RPCError, KeyError, ValueError):
            pass
        username = context.username_of(user_id) or await _directory_username(chat_id, user_id)
        if username:
            try:
                await CLIENT.resolve_peer(username)
            except (RPCError, KeyError, ValueError):
                pass
        if user_id not in _PEERS_OK:
            try:
                async for member in CLIENT.get_chat_members(chat_id, query=name[:30], limit=20):
                    if getattr(getattr(member, "user", None), "id", None) == user_id:
                        break
            except (RPCError, KeyError, ValueError):
                pass
        try:
            await CLIENT.resolve_peer(user_id)
            _PEERS_OK.add(user_id)
        except (RPCError, KeyError, ValueError):
            log.debug("🌸 ما قدرت أعرف حساب %s للمنشن", user_id)
    if len(_PEERS_OK) > 20000:
        _PEERS_OK.clear()


async def _directory_username(chat_id: int, user_id: int) -> str:
    try:
        from zina.db import one as zina_one

        row = await zina_one("SELECT username FROM user_group_directory WHERE chat_id=? AND user_id=?",
                             (chat_id, user_id))
        return str(row[0]).lstrip("@") if row and row[0] else ""
    except Exception:  # noqa: BLE001
        return ""


async def send(chat_id: int, text: str, reply_to: int | None = None, *, context_text: str = "") -> int | None:
    """ترسل نايا رسالة. ترجّع رقم الرسالة، أو None لو انمنعت (حدود/خطأ).

    context_text: النص اللي ينحفظ بسياقها (لو الرسالة فيها منشنات/روابط) — افتراضياً نفس النص.
    """
    global PAUSED_UNTIL
    from pyrogram.errors import FloodWait

    if not READY or not text.strip():
        return None
    original = context_text or text
    try:  # تذكر المتفاعلين بـ @اليوزر عشان يوصلهم منشن
        from zina.social import mentions

        text = mentions.apply(chat_id, text)
    except Exception:  # noqa: BLE001
        log.debug("naya mentions", exc_info=True)     # النص يبقى مثل ما هو
    if "tg://user?id=" in text:
        try:
            await asyncio.wait_for(_ensure_peers(chat_id, text), timeout=8)
        except Exception:  # noqa: BLE001 — لو ما قدرنا يطلع الاسم عادي بدون رابط
            log.debug("naya peers", exc_info=True)
    lock = _CHAT_LOCKS.setdefault(chat_id, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        if now < PAUSED_UNTIL or not _global_budget_ok(now):
            log.info("🌸 رسالة نايا انلغت (حد الإرسال)")
            return None
        gap = config.MIN_GAP_PER_CHAT_SECONDS - (now - _LAST_IN_CHAT.get(chat_id, float("-inf")))
        if gap > 0:
            await asyncio.sleep(gap)
        for attempt in (1, 2):
            try:
                message = await CLIENT.send_message(chat_id, text[:4000], reply_to_message_id=reply_to)
            except FloodWait as exc:
                wait = int(getattr(exc, "value", 0) or 0)
                if attempt == 1 and wait <= config.MAX_FLOOD_WAIT_SLEEP:
                    await asyncio.sleep(wait + 1)
                    continue
                PAUSED_UNTIL = time.monotonic() + wait
                log.warning("🌸 تلجرام طلب من نايا تنتظر %s ثانية — وقفنا الإرسال مؤقتاً", wait)
                return None
            except Exception as exc:  # noqa: BLE001
                log.info("🌸 نايا ما قدرت ترسل في %s: %s", chat_id, exc)
                return None
            sent_at = time.monotonic()
            _SENT_TIMES.append(sent_at)
            _LAST_IN_CHAT[chat_id] = sent_at
            message_id = getattr(message, "id", None)
            from zina.social import context

            context.add_naya(chat_id, original, message_id or 0)   # السياق يحفظ الأسماء مو المنشن
            _stats_bump(chat_id)
            return message_id
    return None


def _stats_bump(chat_id: int) -> None:
    try:
        from zina.bot_stats import bump

        bump("naya", chat_id)
    except Exception:  # noqa: BLE001
        pass


async def send_voice(chat_id: int, ogg: bytes, *, duration: int = 0, reply_to: int | None = None,
                     transcript: str = "") -> int | None:
    """ترسل نايا بصمة (OGG/Opus) بنفس حدود الإرسال حقت send. transcript = نص البصمة (للسياق بس)."""
    global PAUSED_UNTIL
    import io

    from pyrogram.errors import FloodWait

    if not READY or not ogg:
        return None
    lock = _CHAT_LOCKS.setdefault(chat_id, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        if now < PAUSED_UNTIL or not _global_budget_ok(now):
            log.info("🌸 بصمة نايا انلغت (حد الإرسال)")
            return None
        gap = config.MIN_GAP_PER_CHAT_SECONDS - (now - _LAST_IN_CHAT.get(chat_id, float("-inf")))
        if gap > 0:
            await asyncio.sleep(gap)
        for attempt in (1, 2):
            data = io.BytesIO(ogg)
            data.name = "naya.ogg"
            try:
                message = await CLIENT.send_voice(chat_id, data, duration=duration, reply_to_message_id=reply_to)
            except FloodWait as exc:
                wait = int(getattr(exc, "value", 0) or 0)
                if attempt == 1 and wait <= config.MAX_FLOOD_WAIT_SLEEP:
                    await asyncio.sleep(wait + 1)
                    continue
                PAUSED_UNTIL = time.monotonic() + wait
                log.warning("🌸 تلجرام طلب من نايا تنتظر %s ثانية — وقفنا الإرسال مؤقتاً", wait)
                return None
            except Exception as exc:  # noqa: BLE001
                log.info("🌸 نايا ما قدرت ترسل بصمة في %s: %s", chat_id, exc)
                return None
            sent_at = time.monotonic()
            _SENT_TIMES.append(sent_at)
            _LAST_IN_CHAT[chat_id] = sent_at
            message_id = getattr(message, "id", None)
            if transcript:
                from zina.social import context

                context.add_naya(chat_id, transcript, message_id or 0)
            _stats_bump(chat_id)
            return message_id
    return None
