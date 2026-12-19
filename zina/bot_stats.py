"""R62: «إحصائيات زينا» / «حالة البوت» — إحصائيات كاملة لفريق التطوير (بالخاص).

يسجّل بدون ما يبطّئ البوت:
- حالة زينا بكل قروب/قناة (bot_chat_status): من أحداث إضافتها/طردها/رفعها، ومن أول رسالة بالقروب.
- اللي حظروا البوت بالخاص (bot_private_blocks): من حدث الحظر، ومن فشل الإذاعة.
- عدادات الاستخدام لكل قروب (usage_stats): أوامر البوت «bot»، تشغيل الميوزك «music»، رسائل نايا «naya».
"""
import asyncio
import html
import logging
import time

from aiogram import BaseMiddleware
from aiogram.types import ChatMemberUpdated, Message

from zina.db import all_rows, execute, one

log = logging.getLogger(__name__)

STARTED_AT = time.time()
_BACKGROUND: set[asyncio.Task] = set()
_SEEN: set[int] = set()
GROUP_KINDS = {"group", "supergroup", "channel"}
PRESENT = ("member", "administrator", "creator", "restricted")


_LAST_WRITE: dict = {}      # loop ← آخر كتابة (R76: الكتابات بالترتيب)


async def _after(previous: asyncio.Task | None, coro) -> None:
    if previous is not None and not previous.done():
        await asyncio.gather(previous, return_exceptions=True)
    await coro


def _spawn(coro) -> None:
    """بالخلفية بس بالترتيب: «حظر ثم فك حظر» كانوا يتسابقون (كل واحد باتصال) فيبقى العضو محظور."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        coro.close()
        return
    task = loop.create_task(_after(_LAST_WRITE.get(loop), coro))
    _LAST_WRITE.clear()
    _LAST_WRITE[loop] = task
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def _safe(query: str, args: tuple) -> None:
    try:
        await execute(query, args)
    except Exception:  # noqa: BLE001 — الإحصائيات ما توقف شي
        log.debug("bot_stats write failed", exc_info=True)


def bump(kind: str, chat_id: int) -> None:
    """+1 لعداد (bot/music/naya) بهذا القروب — بالخلفية."""
    if not chat_id or chat_id > 0:
        return
    _spawn(_safe("INSERT INTO usage_stats(kind,chat_id,count) VALUES(?,?,1) ON CONFLICT(kind,chat_id) "
                 "DO UPDATE SET count=count+1,last_at=CURRENT_TIMESTAMP", (kind, int(chat_id))))


def _kind(chat) -> str:
    return str(getattr(getattr(chat, "type", None), "value", getattr(chat, "type", "")) or "")


def remember_chat(chat, status: str | None = None) -> None:
    """اسم/نوع القروب (وحالة زينا فيه لو معروفة)."""
    kind = _kind(chat)
    if kind not in GROUP_KINDS:
        return
    title = getattr(chat, "title", None) or ""
    if status is None:
        _spawn(_safe("INSERT INTO bot_chat_status(chat_id,title,kind) VALUES(?,?,?) ON CONFLICT(chat_id) "
                     "DO UPDATE SET title=excluded.title,kind=excluded.kind", (chat.id, title, kind)))
    else:
        _spawn(_safe("INSERT INTO bot_chat_status(chat_id,title,kind,status) VALUES(?,?,?,?) ON CONFLICT(chat_id) "
                     "DO UPDATE SET title=excluded.title,kind=excluded.kind,status=excluded.status,"
                     "updated_at=CURRENT_TIMESTAMP", (chat.id, title, kind, status)))


def private_blocked(user_id: int, blocked: bool = True) -> None:
    if not user_id or user_id < 0:
        return
    if blocked:
        _spawn(_safe("INSERT OR IGNORE INTO bot_private_blocks(user_id) VALUES(?)", (int(user_id),)))
    else:
        _spawn(_safe("DELETE FROM bot_private_blocks WHERE user_id=?", (int(user_id),)))


def on_my_status(event: ChatMemberUpdated) -> None:
    """حدث تغيّر حالة زينا نفسها (إضافة/طرد/رفع/حظر بالخاص)."""
    status = str(getattr(event.new_chat_member.status, "value", event.new_chat_member.status) or "")
    if _kind(event.chat) == "private":
        private_blocked(event.chat.id, status == "kicked")
        return
    remember_chat(event.chat, status)


class StatsMiddleware(BaseMiddleware):
    """رسالة بقروب: أول مرة ← نحفظ اسمه؛ أمر للبوت ← +1 «bot». وبعدها يكمل عادي."""

    async def __call__(self, handler, event, data):
        try:
            chat = getattr(event, "chat", None)
            if isinstance(event, Message) and chat is not None and _kind(chat) in ("group", "supergroup"):
                if chat.id not in _SEEN:
                    _SEEN.add(chat.id)
                    remember_chat(chat)
                user = getattr(event, "from_user", None)
                if user is not None and not user.is_bot:
                    from zina.developer_blocks import _looks_like_command

                    if _looks_like_command(event.text or event.caption or ""):
                        bump("bot", chat.id)
        except Exception:  # noqa: BLE001
            log.debug("stats middleware", exc_info=True)
        return await handler(event, data)


# ═══════════════════════════ التقرير ═══════════════════════════
async def _count(query: str, args: tuple = ()) -> int:
    try:
        row = await one(query, args)
        return int(row[0] or 0) if row else 0
    except Exception:  # noqa: BLE001
        return 0


async def _titles(ids: list[int]) -> dict[int, str]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    try:
        rows = await all_rows(f"SELECT chat_id,title FROM bot_chat_status WHERE chat_id IN ({marks})", tuple(ids))
    except Exception:  # noqa: BLE001
        return {}
    return {int(chat_id): title for chat_id, title in rows if title}


async def _top(kind: str, limit: int = 3) -> list[tuple[int, int]]:
    try:
        rows = await all_rows("SELECT chat_id,count FROM usage_stats WHERE kind=? ORDER BY count DESC LIMIT ?",
                              (kind, limit))
    except Exception:  # noqa: BLE001
        return []
    return [(int(chat_id), int(count)) for chat_id, count in rows]


async def _top_members_activity(limit: int = 3) -> list[tuple[int, int]]:
    try:
        rows = await all_rows("SELECT chat_id,SUM(messages) AS total FROM stats WHERE chat_id<0 GROUP BY chat_id "
                              "ORDER BY total DESC LIMIT ?", (limit,))
    except Exception:  # noqa: BLE001
        return []
    return [(int(chat_id), int(total or 0)) for chat_id, total in rows]


def _uptime() -> str:
    seconds = int(time.time() - STARTED_AT)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    parts = ([f"{days} يوم"] if days else []) + ([f"{hours} ساعة"] if hours else []) + [f"{minutes} دقيقة"]
    return " و".join(parts)


def _music_now() -> tuple[int, int]:
    """(مكالمات شغال فيها الميوزك، مجموع الأغاني بالانتظار)."""
    try:
        from zina.music import engine

        playing = [st for st in engine.STATES.values() if getattr(st, "current", None)]
        return len(playing), sum(len(getattr(st, "queue", []) or []) for st in playing)
    except Exception:  # noqa: BLE001
        return 0, 0


def _naya_now() -> tuple[int, int, str]:
    """(قروبات مفعّلة فيها، مكالمات شغالة فيها الحين، حالة حسابها)."""
    try:
        from zina.social import service, settings, voice_call

        return len(settings.ENABLED), len(voice_call.SESSIONS), ("🟢 متصل" if service.READY else "🔴 مو متصل")
    except Exception:  # noqa: BLE001
        return 0, 0, "غير معروف"


async def report() -> str:
    groups_seen = await _count("SELECT COUNT(*) FROM bot_chat_status WHERE kind IN ('group','supergroup') "
                               f"AND status IN {PRESENT}")
    admins = await _count("SELECT COUNT(*) FROM bot_chat_status WHERE kind IN ('group','supergroup') "
                          "AND status IN ('administrator','creator')")
    channels = await _count(f"SELECT COUNT(*) FROM bot_chat_status WHERE kind='channel' AND status IN {PRESENT}")
    gone = await _count("SELECT COUNT(*) FROM bot_chat_status WHERE status IN ('left','kicked')")
    registered = await _count("SELECT COUNT(*) FROM groups_cfg WHERE chat_id<0")
    subscribers = await _count("SELECT COUNT(*) FROM bot_subscribers")
    blocked = await _count("SELECT COUNT(*) FROM bot_private_blocks")
    members = await _count("SELECT COUNT(DISTINCT user_id) FROM stats")
    messages = await _count("SELECT COALESCE(SUM(messages),0) FROM stats")
    commands = await _count("SELECT COALESCE(SUM(count),0) FROM usage_stats WHERE kind='bot'")
    plays = await _count("SELECT COALESCE(SUM(count),0) FROM usage_stats WHERE kind='music'")
    naya_msgs = await _count("SELECT COALESCE(SUM(count),0) FROM usage_stats WHERE kind='naya'")
    gbans = await _count("SELECT COUNT(*) FROM global_sanctions WHERE kind='ban'")
    gmutes = await _count("SELECT COUNT(*) FROM global_sanctions WHERE kind='mute'")
    blocked_chats = await _count("SELECT COUNT(*) FROM zeena_blocked_chats")
    ignored = await _count("SELECT COUNT(*) FROM zeena_ignored_users")
    watched = await _count("SELECT COUNT(*) FROM zeena_watched_chats")
    team = await _count("SELECT COUNT(*) FROM developer_team")
    music_calls, queued = _music_now()
    naya_groups, naya_calls, naya_state = _naya_now()

    tops = {kind: await _top(kind) for kind in ("bot", "music", "naya")}
    active = await _top_members_activity()
    names = await _titles(sorted({chat_id for rows in (*tops.values(), active) for chat_id, _ in rows}))

    def ranking(rows: list[tuple[int, int]], unit: str) -> str:
        if not rows:
            return "  — ما فيه بيانات للحين"
        medals = ("🥇", "🥈", "🥉")
        return "\n".join(f"  {medals[i]} {html.escape(names.get(chat_id) or str(chat_id))} — {count} {unit}"
                         for i, (chat_id, count) in enumerate(rows))

    top_song = ""
    try:
        from zina.music import engine

        best = engine.plays_top(1)
        if best:
            top_song = f"\n• أكثر أغنية: {html.escape(best[0][0][:60])} ({best[0][1]} مرة)"
    except Exception:  # noqa: BLE001
        pass

    return (
        "📊 <b>إحصائيات زينا</b>\n"
        f"⏱ شغالة من: {_uptime()}\n\n"
        "👥 <b>القروبات والقنوات</b>\n"
        f"• قروبات زينا فيها: <b>{groups_seen}</b> (مشرفة في {admins})\n"
        f"• قنوات: <b>{channels}</b>\n"
        f"• طلعت/انطردت منها: {gone}\n"
        f"• كل القروبات المسجلة من البداية: {registered}\n\n"
        "👤 <b>المستخدمين</b>\n"
        f"• مشتركين بالخاص: <b>{subscribers}</b>\n"
        f"• حاظرين البوت: <b>{blocked}</b>\n"
        f"• أعضاء متفاعلين مسجلين: {members} · رسائلهم: {messages}\n"
        f"• أوامر انطلبت من البوت: {commands}\n\n"
        "🎵 <b>الميوزك</b>\n"
        f"• شغال الحين في: <b>{music_calls}</b> مكالمة (بالانتظار {queued} أغنية)\n"
        f"• تشغيلات مسجلة: {plays}{top_song}\n\n"
        "🌸 <b>نايا</b>\n"
        f"• الحساب: {naya_state}\n"
        f"• مفعّلة في: <b>{naya_groups}</b> قروب · بالمكالمة الحين: <b>{naya_calls}</b>\n"
        f"• رسائلها المسجلة: {naya_msgs}\n\n"
        "🏆 <b>أكثر القروبات شغل</b>\n"
        f"بأوامر البوت:\n{ranking(tops['bot'], 'أمر')}\n"
        f"بالميوزك:\n{ranking(tops['music'], 'تشغيل')}\n"
        f"بنايا:\n{ranking(tops['naya'], 'رسالة')}\n"
        f"بتفاعل الأعضاء:\n{ranking(active, 'رسالة')}\n\n"
        "🛡 <b>الحماية والإدارة</b>\n"
        f"• محظورين عام: {gbans} · مكتومين عام: {gmutes}\n"
        f"• قروبات ممنوعة: {blocked_chats} · ممنوعين من البوت: {ignored} · قروبات مراقبة: {watched}\n"
        f"• فريق التطوير: {team}\n\n"
        "ℹ️ عدد القروبات والحاظرين والأكثر شغل يبدأ يتسجل من هذا التحديث ويكمل مع الوقت."
    )
