"""حفظ حالة التشغيل عشان البوت يكمل من حيث وقف بعد التحديث أو ريستارت الاستضافة.

- الأغاني الشغالة بكل قروب: الأغنية الحالية + وين وصلت + قائمة الانتظار + التكرار + الإيقاف المؤقت.
- مكالمات نايا (اللي نادوها، مو المراقبة — المراقبة ترجع لحالها).
- رسالة «جاري التحديث» عشان تتعدل لـ«تم التحديث» بعد ما يرجع.

الحالة تنحفظ كل كم ثانية (لو الاستضافة انقفلت فجأة ما يضيع إلا ثواني) وعند الإطفاء.
الملف بيانات تشغيل (بـ.gitignore) — ما ينرفع ولا يتعارض مع التحديث.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
STATE_FILE = Path(os.getenv("RUNTIME_STATE_FILE") or (BASE_DIR / "runtime_state.json"))
SAVE_EVERY = 5.0
FROZEN = {"on": False}               # بعد حفظ الإطفاء: ما نكتب فوقه (الخروج من المكالمات يصفّر الحالة)


def max_age() -> float:
    try:
        minutes = float(os.getenv("RESUME_MAX_MINUTES") or 30)
    except ValueError:
        minutes = 30
    return max(0.0, minutes) * 60


# ═══════════════════════════ الملف ═══════════════════════════
def load() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data: dict) -> None:
    tmp = STATE_FILE.with_suffix(STATE_FILE.suffix + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except OSError as exc:
        log.warning("💾 حفظ حالة التشغيل فشل: %s", exc)


def update(**parts) -> None:
    data = load()
    data.update(parts)
    _write(data)


def pop(key: str):
    data = load()
    value = data.pop(key, None)
    if value is not None:
        _write(data)
    return value


def fresh(saved_at) -> bool:
    try:
        return 0 <= time.time() - float(saved_at) <= max_age()
    except (TypeError, ValueError):
        return False


# ═══════════════════════════ الموسيقى ═══════════════════════════
_TRACK_FIELDS = ("title", "url", "file_id", "duration", "performer", "requester", "requester_id", "path",
                 "source", "tg_chat_id", "tg_message_id", "uid")


def _track_dict(track) -> dict:
    data = dataclasses.asdict(track) if dataclasses.is_dataclass(track) else dict(vars(track))
    return {key: data.get(key) for key in _TRACK_FIELDS if key in data}


def music_snapshot() -> list[dict]:
    from zina.music import engine

    items = []
    for chat_id, st in list(engine.STATES.items()):
        if not st.current:
            continue
        items.append({
            "chat_id": chat_id,
            "current": _track_dict(st.current),
            "position": st.position(),
            "paused": bool(st.paused),
            "loop_mode": int(st.loop_mode),
            "queue": [_track_dict(track) for track in st.queue],
        })
    return items


def naya_snapshot() -> list[dict]:
    try:
        from zina.social import voice_call
    except Exception:  # noqa: BLE001
        return []
    return [{"chat_id": chat_id, "silent": bool(session.silent)}
            for chat_id, session in list(voice_call.SESSIONS.items()) if session.origin == "invite"]


def save_now() -> None:
    if FROZEN["on"]:
        return
    try:
        update(saved_at=time.time(), music=music_snapshot(), naya_calls=naya_snapshot())
    except Exception:  # noqa: BLE001
        log.exception("💾 حفظ حالة التشغيل فشل")


def freeze() -> None:
    """ينادى أول الإطفاء (قبل ما يطلع المساعد ونايا من المكالمات)."""
    save_now()
    FROZEN["on"] = True


async def autosave_worker() -> None:
    last = None
    while True:
        await asyncio.sleep(SAVE_EVERY)
        try:
            music, naya = music_snapshot(), naya_snapshot()
            if music or naya or last:
                save_now()
            last = bool(music or naya)
        except Exception:  # noqa: BLE001
            log.exception("💾 الحفظ الدوري فشل")


def resume_paths() -> set[str]:
    """ملفات الأغاني المحفوظة (ما نمسحها أول التشغيل عشان الرجوع يكون أسرع)."""
    data = load()
    if not fresh(data.get("saved_at")):
        return set()
    paths = set()
    for item in data.get("music") or []:
        for track in [item.get("current") or {}, *(item.get("queue") or [])]:
            if track.get("path"):
                paths.add(str(track["path"]))
    return paths


def _track(engine, data: dict):
    kwargs = {key: data[key] for key in _TRACK_FIELDS if key in data and data[key] is not None}
    track = engine.Track(**kwargs)
    if track.path and not os.path.exists(track.path):
        track.path = ""
    return engine.register(track)


async def restore_music() -> int:
    """بعد ما يشتغل المساعد: كل قروب كانت فيه أغنية شغالة ترجع تكمل من نفس الثانية."""
    from zina.music import engine

    data = load()
    items = data.get("music") or []
    if not items or not fresh(data.get("saved_at")):
        return 0
    restored = 0
    for item in items:
        chat_id = int(item.get("chat_id") or 0)
        if not chat_id or (engine.STATES.get(chat_id) and engine.STATES[chat_id].current):
            continue
        try:
            st = engine.get_state(chat_id)
            track = _track(engine, item.get("current") or {})
            position = max(0, int(item.get("position") or 0))
            if track.duration and position >= track.duration - 2:
                position = 0
            async with st.lock:
                st.queue = [_track(engine, row) for row in item.get("queue") or []]
                st.loop_mode = int(item.get("loop_mode") or 0) if int(item.get("loop_mode") or 0) in (0, 1, 2) else 0
                await engine.ensure_assistant(chat_id)
                await engine.stream(st, track, seek=position)
                st.current = track
                st.mark_started(position)
                engine.cancel_auto_leave(chat_id)
                if item.get("paused"):
                    try:
                        await engine.CALLS.pause(chat_id)
                        st.mark_paused()
                    except Exception:  # noqa: BLE001
                        pass
                await engine.show_panel(st)
            await engine.send(chat_id, f"🔄 رجعت الأغنية تكمل من حيث وقفت ({engine.fmt_time(position)}).")
            restored += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("🎵 ما قدرت أرجّع التشغيل في %s: %s", chat_id, exc)
            st = engine.STATES.get(chat_id)
            if st and not st.current:
                st.queue = []
            try:
                await engine.send(chat_id, "⚠️ ما قدرت أكمل الأغنية بعد التحديث، شغلوها من جديد 🙏")
            except Exception:  # noqa: BLE001
                pass
    if restored:
        log.info("🎵 رجّعت التشغيل في %s قروب من حيث وقف", restored)
    return restored


async def restore_naya_calls() -> int:
    """بعد ما يشتغل حساب نايا: ترجع للمكالمات اللي كانت فيها (اللي نادوها)."""
    data = load()
    items = data.get("naya_calls") or []
    if not items or not fresh(data.get("saved_at")):
        return 0
    try:
        from zina.social import voice_call
    except Exception:  # noqa: BLE001
        return 0
    back = 0
    for item in items:
        chat_id = int(item.get("chat_id") or 0)
        if not chat_id or chat_id in voice_call.SESSIONS:
            continue
        try:
            await voice_call.join(chat_id, origin="invite", silent=bool(item.get("silent")))
            back += chat_id in voice_call.SESSIONS
        except Exception as exc:  # noqa: BLE001
            log.info("🎙 نايا ما رجعت لمكالمة %s: %s", chat_id, exc)
    return back
