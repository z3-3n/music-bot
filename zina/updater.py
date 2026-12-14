"""🔄 «تحديث البوت» من تلجرام — لمالك البوت (OWNER_IDS) بس.

1. يجيب آخر التحديثات المدموجة في main من GitHub (git fetch + fast-forward).
2. لو تغيّر requirements.txt يثبّت المكتبات.
3. يفحص إن النسخة الجديدة تشتغل (استيراد main.py بعملية منفصلة) — لو فيها خطأ يرجّع النسخة القديمة
   والبوت يكمل شغال بدون ما يوقف.
4. يرسل «⏳ جاري التحديث، انتظروا دقيقة» (للي طلب التحديث والقروبات اللي فيها أغاني شغالة)،
   يحفظ الحالة، ويعيد تشغيل نفسه بنفس العملية (os.execv) — بدون ما توقف الاستضافة.
5. بعد ما يرجع: الأغاني تكمل من نفس الثانية، الإذاعات تكمل، ورسالة التحديث تتعدل لـ«✅ تم التحديث».

«اعادة تشغيل البوت»: نفس الشي بدون سحب تحديثات.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import time
from pathlib import Path

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from zina import runtime_state
from zina.config import OWNER_IDS

router = Router(name="updater")
log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
UPDATE_COMMANDS = {"تحديث", "تحديث البوت", "تحديث زينا", "حدث البوت", "حدّث البوت"}
RESTART_COMMANDS = {"اعادة تشغيل البوت", "إعادة تشغيل البوت", "ريستارت البوت", "رستارت البوت"}
WAIT_TEXT = "⏳ البوت يتحدث الحين، انتظروا دقيقة… والأغنية بترجع تكمل من حيث وقفت."
GIT_TIMEOUT = 90
PIP_TIMEOUT = 600
CHECK_TIMEOUT = 180

DISPATCHER = None                    # يتحط من main.py
RESTART = {"requested": False}
LAST_UPDATE = {"id": 0}
STARTED_AT = time.time()
_LOCK = asyncio.Lock()


class UpdateTracker(BaseMiddleware):
    """يحفظ آخر رقم تحديث وصل — قبل إعادة التشغيل نأكده لتلجرام عشان ما يرجع يرسله (ولا يتكرر الأمر)."""

    async def __call__(self, handler, event, data):
        update_id = getattr(event, "update_id", 0) or 0
        if update_id > LAST_UPDATE["id"]:
            LAST_UPDATE["id"] = update_id
        return await handler(event, data)


def _clean(text: str) -> str:
    return re.sub(r"^\.\s*", "", (text or "").strip())


def _is_owner_command(message: Message) -> bool:
    user = message.from_user
    if not (user and user.id in OWNER_IDS and _clean(message.text) in UPDATE_COMMANDS | RESTART_COMMANDS):
        return False
    date = getattr(message, "date", None)
    # أمر قبل هالتشغيل (انرسل وقت ما البوت يعيد التشغيل/رجع من تلجرام): ما ننفذه مرة ثانية
    return date is None or date.timestamp() >= STARTED_AT - 2


def redact(text: str) -> str:
    """رسائل git ممكن يكون فيها رابط فيه توكن — نخفيه."""
    text = re.sub(r"(https?://)[^/\s@]+@", r"\1***@", text or "")
    return re.sub(r"(gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,})", "***", text)


async def run(*args: str, timeout: float = GIT_TIMEOUT) -> tuple[int, str]:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=str(BASE_DIR), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    except (FileNotFoundError, PermissionError) as exc:
        return 127, str(exc)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "انتهى الوقت"
    return proc.returncode or 0, redact(out.decode("utf-8", "replace")).strip()


async def _git(*args: str, timeout: float = GIT_TIMEOUT) -> tuple[int, str]:
    return await run("git", *args, timeout=timeout)


async def _upstream() -> str:
    code, out = await _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code == 0 and out and "/" in out:
        return out.splitlines()[-1].strip()
    return "origin/" + (os.getenv("UPDATE_BRANCH") or "main")


async def pull() -> dict:
    """يسحب التحديثات. يرجّع {ok, old, new, count, log, files, error}."""
    result = {"ok": False, "old": "", "new": "", "count": 0, "log": "", "files": [], "error": ""}
    if not (BASE_DIR / ".git").exists():
        result["error"] = "مجلد البوت مو نسخة git (فعّل AUTO_UPDATE واربط المستودع بالاستضافة)."
        return result
    code, old = await _git("rev-parse", "HEAD")
    if code != 0:
        result["error"] = "git مو متاح على الاستضافة."
        return result
    result["old"] = old.strip()
    code, out = await _git("fetch", "--quiet", "origin")
    if code != 0:
        result["error"] = "ما قدرت أوصل GitHub:\n" + out[-400:]
        return result
    target = await _upstream()
    code, count = await _git("rev-list", "--count", f"HEAD..{target}")
    result["count"] = int(count) if code == 0 and count.strip().isdigit() else 0
    if result["count"] == 0:
        result["ok"], result["new"] = True, result["old"]
        return result
    _, result["log"] = await _git("log", "--format=• %s", "-n", "8", f"HEAD..{target}")
    _, files = await _git("diff", "--name-only", "HEAD", target)
    result["files"] = [line for line in files.splitlines() if line.strip()]
    code, out = await _git("merge", "--ff-only", target)
    if code != 0:
        result["error"] = "ما قدرت أسحب التحديث:\n" + out[-400:]
        return result
    _, new = await _git("rev-parse", "HEAD")
    result["ok"], result["new"] = True, new.strip()
    return result


async def install_requirements() -> tuple[bool, str]:
    args = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", "requirements.txt"]
    if (BASE_DIR / ".local").is_dir():          # استضافة Pterodactyl تثبّت المكتبات بـ.local
        args[4:4] = ["-U", "--prefix", ".local"]
    code, out = await run(*args, timeout=PIP_TIMEOUT)
    return code == 0, out[-400:]


async def check_new_code() -> tuple[bool, str]:
    """نستورد main.py بعملية منفصلة: لو فيه خطأ كتابة أو مكتبة ناقصة نعرف قبل ما نعيد التشغيل."""
    code, out = await run(sys.executable, "-c", "import main", timeout=CHECK_TIMEOUT)
    return code == 0, out[-600:]


async def rollback(old: str) -> None:
    if old:                                         # --keep: يرجع الكود بس، وبيانات السيرفر (المفضلة…) تبقى
        await _git("reset", "--keep", old)


# ═══════════════════════════ إعادة التشغيل ═══════════════════════════
def _music_chats() -> list[int]:
    try:
        from zina.music import engine

        return [chat_id for chat_id, st in engine.STATES.items() if st.current]
    except Exception:  # noqa: BLE001
        return []


async def announce_wait(bot: Bot, skip: int = 0) -> None:
    for chat_id in _music_chats():
        if chat_id == skip:
            continue
        try:
            await bot.send_message(chat_id, WAIT_TEXT)
        except TelegramAPIError:
            pass


async def request_restart(bot: Bot | None = None) -> None:
    """يوقف الاستقبال بهدوء؛ main.py يقفل كل شي (ويحفظ الحالة) وبعدها يعيد تشغيل العملية."""
    RESTART["requested"] = True
    runtime_state.freeze()
    if DISPATCHER is not None:
        try:
            await DISPATCHER.stop_polling()
        except RuntimeError:
            pass
    if bot is not None and LAST_UPDATE["id"]:
        try:   # نأكد لتلجرام إن الرسايل وصلت (وإلا يرجع يرسلها بعد التشغيل)
            await bot.get_updates(offset=LAST_UPDATE["id"] + 1, limit=1, timeout=0)
        except Exception as exc:  # noqa: BLE001
            log.info("🔄 تأكيد آخر تحديث فشل: %s", exc)


def exec_self() -> None:
    """نفس العملية تبدأ من جديد بالكود الجديد (الاستضافة ما تحس إن البوت طفى)."""
    logging.shutdown()
    argv = list(getattr(sys, "orig_argv", None) or [sys.executable, *sys.argv])
    os.chdir(str(BASE_DIR))
    os.execv(sys.executable, argv)


async def after_restart(bot: Bot) -> None:
    """بعد ما يرجع: رسالة «جاري التحديث» تتعدل لـ«تم التحديث»."""
    notice = runtime_state.pop("update_notice")
    if not isinstance(notice, dict) or not runtime_state.fresh(notice.get("at")):
        return
    text = notice.get("done_text") or "✅ تم التحديث والبوت رجع يشتغل."
    try:
        await bot.edit_message_text(text, chat_id=notice["chat_id"], message_id=notice["message_id"])
    except (TelegramAPIError, KeyError):
        try:
            await bot.send_message(notice["chat_id"], text)
        except (TelegramAPIError, KeyError):
            pass


# ═══════════════════════════ الأمر ═══════════════════════════
@router.message(F.text, _is_owner_command)
async def update_command(message: Message):
    if _LOCK.locked() or RESTART["requested"]:
        await message.reply("⏳ فيه تحديث شغال الحين، انتظر شوي.")
        return
    async with _LOCK:
        restart_only = _clean(message.text) in RESTART_COMMANDS
        status = await message.reply("🔄 جاري إعادة التشغيل…" if restart_only else "🔄 جاري فحص التحديثات في GitHub…")
        done_text = "✅ تمت إعادة التشغيل والبوت رجع يشتغل."
        if not restart_only:
            result = await pull()
            if not result["ok"]:
                await _say(status, message, "❌ " + result["error"])
                return
            if result["count"] == 0:
                await _say(status, message, "✅ البوت محدث، ما فيه تحديثات جديدة في main.")
                return
            await _say(status, message, f"⬇️ نزلت {result['count']} تحديث، أفحصها قبل التشغيل…")
            if "requirements.txt" in result["files"]:
                ok, out = await install_requirements()
                if not ok:
                    log.warning("🔄 تثبيت المكتبات فشل: %s", out)
            ok, out = await check_new_code()
            if not ok:
                await rollback(result["old"])
                log.error("🔄 التحديث فيه خطأ، رجعت النسخة القديمة:\n%s", out)
                await _say(status, message, "❌ التحديث الجديد فيه خطأ يمنع التشغيل، فرجّعت النسخة القديمة "
                                            "والبوت شغال عادي.\n<code>" + _html(out[-300:]) + "</code>")
                return
            done_text = f"✅ تم التحديث ({result['count']}) والبوت رجع يشتغل.\n" + _html(result["log"])
        await _say(status, message, "⏳ جاري التحديث… انتظروا دقيقة والبوت يرجع يكمل من حيث وقف."
                   if not restart_only else "⏳ جاري إعادة التشغيل… انتظروا دقيقة.")
        target = status or message
        runtime_state.update(update_notice={"chat_id": message.chat.id, "message_id": target.message_id,
                                            "done_text": done_text[:3500], "at": time.time()})
        await announce_wait(message.bot, skip=message.chat.id)
        log.info("🔄 إعادة تشغيل البوت (%s)", "ريستارت" if restart_only else "تحديث")
        await request_restart(message.bot)


def _html(text: str) -> str:
    import html

    return html.escape(text or "")


async def _say(status: Message | None, message: Message, text: str) -> None:
    if status is not None:
        try:
            await status.edit_text(text)
            return
        except TelegramAPIError:
            pass
    await message.reply(text)
