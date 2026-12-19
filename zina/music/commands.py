"""أوامر وأزرار الموسيقى داخل زينا (aiogram Router).

الصلاحيات:
- التشغيل والبحث والمفضلة: للجميع.
- التخطي/الإيقاف/التحكم: للمدير فما فوق (رتب زينا أو مشرفين تلجرام) أو صاحب طلب الأغنية الحالية.
- كل شي بالقروب يخضع لمفتاح «تشغيل/إيقاف الموسيقى» (music_enabled).
"""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from zina.command_locks import COMMAND_SOURCE_TEXT_KEY, KNOWN_COMMANDS
from zina.group_controls import is_feature_enabled
from zina.config import OWNER_IDS
from zina.music import doctor
from zina.music import engine as E
from zina.roles import ROLE_POWER, power

log = logging.getLogger("zina.music")
router = Router(name="music")
# يستقبل اسم قائمة المفضلة الجديدة. ينضاف بدري في main.py عشان الاسم (مثلاً «عود»)
# ما تاخذه ردود القروب أو الذكاء قبل ما يوصل هنا.
fav_name_router = Router(name="music_fav_name")

PREFIXES = ("/", "!", ".")
CONTROL_MIN_ROLE = "مدير"

PLAY_WORDS = {"play", "p", "شغل", "تشغيل", "موسيقى"}
VIDEO_WORDS = {"vplay", "بث"}                 # «بث» + اسم/رابط ← فيديو بالمكالمة
VIDEO_FILE_WORDS = {"vid", "فيد"}             # «فيد» + اسم/رابط ← يرسل المقطع كفيديو (≤10 دقايق، ≤50 ميجا)
YT_WORDS = {"yt", "يوت", "song"}
SEARCH_WORDS = {"search", "s", "بحث"}
QUEUE_WORDS = {"queue", "q", "القائمة", "الانتظار", "قائمة"}
FAV_WORDS = {"favorites", "fav", "favs", "مفضلاتي", "مفضلتي", "المفضلة"}
HELP_WORDS = {"music", "اوامر الموسيقى", "أوامر الموسيقى"}
CONTROL_WORDS = {
    "skip": "skip", "next": "skip", "تخطي": "skip", "التالي": "skip",
    "prev": "prev", "previous": "prev", "السابق": "prev", "السابقة": "prev",
    "stop": "stop", "end": "stop", "ايقاف": "stop", "إيقاف": "stop", "وقف": "stop", "انهاء": "stop",
    "pause": "pause", "مؤقت": "pause", "توقف": "pause",
    "resume": "resume", "كمل": "resume", "استئناف": "resume", "استمرار": "resume",
    "loop": "loop", "repeat": "loop", "تكرار": "loop",
    "shuffle": "shuffle", "عشوائي": "shuffle",
}
# كلمات تشتغل بدون "/" (زي بوت الموسيقى القديم). لازم تكون موجودة في KNOWN_COMMANDS
# عشان زينا يحوّلها لأوامر داخل القروبات.
MUSIC_BARE_COMMANDS = (
    "يوت", "بحث", "شغل", "تشغيل", "موسيقى", "مفضلاتي", "مفضلتي",
    "تخطي", "ايقاف", "القائمة", "الانتظار", "اوامر الموسيقى", "أوامر الموسيقى", "السابق", "بث", "فيد",
)
BARE_WORDS = set(MUSIC_BARE_COMMANDS)
# أوامر زينا اللي تبدأ بـ "تشغيل/ايقاف" (تشغيل الذكاء، تشغيل الموسيقى ...) ما نلمسها
RESERVED_PHRASES = tuple(
    command for command in KNOWN_COMMANDS
    if command.split(" ", 1)[0] in {"تشغيل", "ايقاف", "إيقاف"} and " " in command
)

MUSIC_OFF_TEXT = "ميزة الموسيقى متوقفة لهذه المجموعة.\nالمشرف يقدر يشغّلها بكتابة: <code>تشغيل الموسيقى</code>"

HELP_TEXT = """🎵 <b>أوامر الموسيقى</b>

<b>▶️ التشغيل بالمكالمة الصوتية:</b>
• <code>شغل</code> + اسم الأغنية أو رابط
• رد على أغنية أو ملف صوتي واكتب <code>شغل</code>
• <code>بث</code> + اسم المقطع أو رابط — يشتغل فيديو (صوت وصورة) بالمكالمة، أو رد على فيديو واكتب <code>بث</code>
• <code>القائمة</code> — قائمة الانتظار
• <code>تخطي</code>
• <code>السابق</code>
• <code>ايقاف</code>
• <code>/مؤقت</code>
• <code>/كمل</code>
• <code>/تكرار</code>
• <code>/عشوائي</code>
• أو استخدم أزرار لوحة التشغيل

<b>🔎 البحث:</b>
• <code>يوت</code> + اسم أو تلميح — بحث ذكي ويرسل لك الأغنية كملف
• <code>بحث</code> + كلمة — 5 نتائج بأزرار مع التالي/السابق، وتختار النتيجة وبعدها 🎵 صوت أو 🎬 فيديو
• <code>فيد</code> + اسم المقطع أو رابط — يرسل المقطع فيديو (أكبر مدة 10 دقايق، وأكبر حجم 50 ميجا)

<b>❤️ المفضلة (داخل القروب، مقسمة لقوائم):</b>
• <code>مفضلاتي</code> — قوائمك (عود، جلسات يمني، قرآن …) وتحتها ➕ إضافة مفضلة جديدة
• أول مرة يطلب منك البوت اسم القائمة، ترسله وتنشأ
• زر ❤️ مفضلة تحت أي أغنية يسألك: بأي قائمة تحفظها؟ (أو ➕ قائمة جديدة)
• داخل القائمة:
  – اضغط أي أغنية تنضاف للانتظار
  – التالي/السابق
  – 🗑 مسح اغنية
  – ▶️ تشغيل الكل

<b>🔐 الصلاحيات:</b> التشغيل للجميع، والتخطي والإيقاف والتحكم للمدير فما فوق أو صاحب طلب الأغنية.
<b>⚙️ المشرفين:</b> <code>تشغيل الموسيقى</code> / <code>إيقاف الموسيقى</code>"""


# ═══════════════════════════ قراءة الأوامر ═══════════════════════════
def parse_command(text: str | None) -> tuple[str, str, bool, str] | None:
    """يرجّع (الأمر, النص بعده, فيه بادئة؟, اسم البوت بعد @)."""
    text = (text or "").strip()
    if not text:
        return None
    has_prefix = text[0] in PREFIXES
    if has_prefix:
        text = text[1:].lstrip()
    parts = text.split(maxsplit=1)
    if not parts:
        return None
    cmd = parts[0].casefold()
    target = ""
    if "@" in cmd:
        cmd, _, target = cmd.partition("@")
    args = parts[1].strip() if len(parts) > 1 else ""
    return cmd, args, has_prefix, target


def is_reserved(cmd: str, args: str) -> bool:
    if cmd not in {"تشغيل", "ايقاف", "إيقاف"} or not args:
        return False
    full = f"{cmd} {' '.join(args.split())}"
    return any(full == phrase or full.startswith(phrase + " ") for phrase in RESERVED_PHRASES)


class MusicCommand(BaseFilter):
    """يطابق أوامر الموسيقى سواء بـ "/" أو "." أو بدون بادئة (للكلمات المسموحة)."""

    def __init__(self, words, *, allow_args: bool = True):
        self.words = {w.casefold() for w in words}
        self.allow_args = allow_args

    async def __call__(self, message: Message, bot: Bot, **data):
        if message.from_user is None or message.from_user.is_bot:
            return False
        raw = message.text or message.caption
        parsed = parse_command(raw)
        if not parsed:
            return False
        cmd, args, has_prefix, target = parsed
        full = " ".join(f"{cmd} {args}".split()) if args else cmd
        words = self.words
        if full in words and len(full.split()) > 1:   # أوامر من كلمتين (اوامر الموسيقى)
            cmd, args = full, ""
        elif cmd not in words:
            return False
        if args and not self.allow_args:
            return False
        if not has_prefix and not (cmd in BARE_WORDS and message.text):
            return False
        if is_reserved(cmd, args):
            return False
        if target:
            try:
                me = await bot.me()
                if me.username and target != me.username.casefold():
                    return False
            except TelegramAPIError:
                pass
        source = data.get(COMMAND_SOURCE_TEXT_KEY)
        bare = not has_prefix or (source is not None and not source.lstrip().startswith(PREFIXES))
        return {"music_args": args, "music_bare": bare, "music_cmd": cmd}


def is_private(message: Message) -> bool:
    return message.chat.type == "private"


async def music_allowed(message: Message) -> bool:
    """يرجّع False ويرد على العضو لو الموسيقى متوقفة بالقروب."""
    if is_private(message):
        return True
    if not await is_feature_enabled(message.chat.id, "music_enabled"):
        await message.reply(MUSIC_OFF_TEXT)
        return False
    return True


def libs_missing_text() -> str | None:
    if E.LIBS_ERROR is not None:
        return "❌ مكتبات الموسيقى غير مثبتة على السيرفر (requirements.txt)."
    return None


def assistant_missing_text() -> str:
    return (
        f"❌ {E.esc(E.DISABLED_REASON)}\n"
        "التشغيل بالمكالمة يحتاج حساب المساعد، لكن تقدر تستخدم <code>يوت</code> + اسم الأغنية وأرسلها لك كملف."
    )


async def can_control(bot: Bot, chat_id: int, user_id: int) -> bool:
    st = E.STATES.get(chat_id)
    if st and st.current and st.current.requester_id == user_id:
        return True
    try:
        return await power(bot, chat_id, user_id) >= ROLE_POWER[CONTROL_MIN_ROLE]
    except Exception:  # noqa: BLE001
        log.exception("music power check failed")
        return False


def spawn(coro) -> None:
    """التحميل ياخذ وقت، فنشغّله بالخلفية عشان زينا ما يتعطل."""
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


async def _delete_later(chat_id: int, message_id: int, delay: float) -> None:
    await asyncio.sleep(delay)
    await E.delete(chat_id, message_id)


_BACKGROUND: set[asyncio.Task] = set()


# ═══════════════════════════ الأوامر ═══════════════════════════
# ═══════════════════════════ R74: «فحص التحميل» + ملف الكوكيز (مطور البوت الأساسي) ═══════════════════════════
def _plain(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip("./!").split()).casefold()


class _PlainCommand(BaseFilter):
    def __init__(self, commands, *, caption: bool = False):
        self.commands = {_plain(c) for c in commands}
        self.caption = caption

    async def __call__(self, message: Message) -> bool:
        if message.from_user is None:
            return False
        if self.caption:
            return message.document is not None and _plain(message.caption) in self.commands
        return bool(message.text) and _plain(message.text) in self.commands


class _ReplyCookies(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        reply = message.reply_to_message
        return bool(message.text) and message.from_user is not None and reply is not None \
            and reply.document is not None and _plain(message.text) in {_plain(c) for c in doctor.COOKIES_CAPTIONS}


@router.message(_PlainCommand(doctor.DIAG_COMMANDS))
async def download_diagnose(message: Message):
    if message.from_user.id not in OWNER_IDS:
        await message.reply("هذا الأمر لمطور البوت الأساسي بس.")
        return
    if missing := libs_missing_text():
        await message.reply(missing)
        return
    wait = await message.reply("🔎 جاري فحص تحميل الأغاني (يوتيوب وساوندكلاود) ... ممكن ياخذ دقيقة أو دقيقتين")
    try:
        lines = await doctor.diagnose()
    except Exception as exc:  # noqa: BLE001
        log.exception("فحص التحميل")
        lines = [f"❌ صار خطأ بالفحص: {exc.__class__.__name__}"]
    text = "🎵 <b>فحص التحميل</b>\n" + "\n".join(E.esc(line) for line in lines)
    text = text.replace(E.esc("«كوكيز»"), "<code>كوكيز</code>")
    try:
        await wait.edit_text(text[:4000])
    except TelegramAPIError:
        await message.reply(text[:4000])


async def _take_cookies(message: Message, bot: Bot, document) -> None:
    if message.from_user.id not in OWNER_IDS:
        return                      # ملف عادي من عضو — ما نرد
    if not is_private(message):
        try:
            await message.delete()  # الكوكيز سر — ما تنترك بالقروب
        except TelegramAPIError:
            pass
        await bot.send_message(message.chat.id, "🍪 ملف الكوكيز سر — ارسله لي <b>بالخاص</b> مع كلمة <code>كوكيز</code>.")
        return
    try:
        data = await doctor.read_document(bot, document)
        ok, text = doctor.save_cookies(data)
    except Exception as exc:  # noqa: BLE001
        log.exception("حفظ الكوكيز")
        ok, text = False, f"صار خطأ وأنا أحفظ الملف ({exc.__class__.__name__})."
    await message.reply(text if ok else f"❌ {text}")


@router.message(_PlainCommand(doctor.COOKIES_CAPTIONS, caption=True))
async def cookies_upload(message: Message, bot: Bot):
    await _take_cookies(message, bot, message.document)


@router.message(_ReplyCookies())
async def cookies_upload_reply(message: Message, bot: Bot):
    await _take_cookies(message, bot, message.reply_to_message.document)


@router.message(_PlainCommand(doctor.DELETE_COOKIES_COMMANDS))
async def cookies_delete(message: Message):
    if message.from_user.id not in OWNER_IDS:
        await message.reply("هذا الأمر لمطور البوت الأساسي بس.")
        return
    removed = doctor.delete_cookies()
    await message.reply("🗑 انحذف ملف الكوكيز." if removed else "ما فيه ملف كوكيز أصلاً.")


@router.message(MusicCommand(HELP_WORDS | {"موسيقى"}, allow_args=False))
async def music_help(message: Message, music_cmd: str):
    await message.reply(HELP_TEXT, link_preview_options=E.NO_PREVIEW)


@router.message(MusicCommand(PLAY_WORDS | VIDEO_WORDS))
async def music_play(message: Message, music_args: str, music_bare: bool, music_cmd: str = ""):
    video = music_cmd in VIDEO_WORDS
    requester = message.from_user
    reply = message.reply_to_message
    track = None
    query = ""
    if missing := libs_missing_text():
        await message.reply(missing)
        return
    if reply:
        track = E.track_from_media(reply, requester)
    if not track and not music_args:
        track = E.track_from_media(message, requester)  # كابشن "/شغل" على الملف نفسه
    if not track:
        query = music_args
        if not query and reply:
            query = E.find_url(reply.text or reply.caption) or (reply.text or reply.caption or "").strip()
    if not track and not query:
        if music_bare:
            return  # كلمة "شغل" لحالها بدون رد — نتجاهلها
        if video:
            await message.reply("📺 الاستخدام:\n• <code>بث اسم المقطع</code>\n• <code>بث رابط</code>\n"
                                "• أو رد على فيديو واكتب <code>بث</code>")
            return
        await message.reply(
            "🎵 الاستخدام:\n• <code>شغل اسم الأغنية</code>\n• <code>شغل رابط</code>\n"
            "• أو رد على أغنية/ملف صوتي واكتب <code>شغل</code>"
        )
        return
    if not await music_allowed(message):
        return
    if not is_private(message) and not E.ENABLED:
        await message.reply(assistant_missing_text())
        return
    if track is not None and video:
        track.video = True
    status = await message.reply("📺 جاري البحث عن المقطع ..." if video else "🔎 جاري البحث ...")
    spawn(_play_flow(message, track, query, status, video=video))


async def _play_flow(message: Message, track, query: str, status: Message, video: bool = False) -> None:
    requester = message.from_user
    if not track:
        url = E.find_url(query)
        if url:
            track = E.Track(title=url, url=url)
        else:
            try:
                results = await E.search_youtube(query, 1)
            except Exception as exc:  # noqa: BLE001
                log.warning("بحث: %s", exc)
                results = []
            if not results:
                await E.edit(message.chat.id, status.message_id,
                             f"❌ ما لقيت شي باسم: <b>{E.esc(E.short(query, 60))}</b>")
                return
            r = results[0]
            track = E.Track(title=r["title"], url=r["url"], duration=r["duration"], performer=r["channel"])
        track.video = video and not is_private(message)   # بالخاص يوصل كملف صوتي زي «شغل»
        track.requester = E.user_name(requester)
        track.requester_id = requester.id
        E.register(track)
    await play_here(message.chat.id, is_private(message), track, status, reply_to=message.message_id)


async def play_here(chat_id: int, private: bool, track, status: Message | None, reply_to: int | None = None):
    """بالقروب: تشغيل بالمكالمة. بالخاص: إرسال الملف الصوتي."""
    if private:
        await E.deliver_audio(chat_id, track, reply_to, status, is_private=True)
    else:
        await E.enqueue(chat_id, track, status)


@router.message(MusicCommand(YT_WORDS))
async def music_yt(message: Message, music_args: str, music_bare: bool):
    hint = music_args
    if not hint and message.reply_to_message:
        hint = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
    if not hint:
        if not music_bare:
            await message.reply("🎧 اكتب: <code>يوت</code> + اسم الأغنية أو أي تلميح عنها\n"
                                "مثال: <code>يوت اغنية فيروز الصباح</code>")
        return
    if missing := libs_missing_text():
        await message.reply(missing)
        return
    if not await music_allowed(message):
        return
    status = await message.reply(f"🤖 جاري فهم طلبك والبحث عن: <b>{E.esc(E.short(hint, 60))}</b> ...")
    spawn(_yt_flow(message, hint, status))


async def _yt_flow(message: Message, hint: str, status: Message) -> None:
    url = E.find_url(hint)
    guess = None
    if url:
        track = E.Track(title=url, url=url)
    else:
        try:
            result, guess = await E.smart_search(hint)
        except Exception as exc:  # noqa: BLE001
            log.warning("smart_search: %s", exc)
            result = None
        if not result:
            await E.edit(message.chat.id, status.message_id,
                         f"❌ ما لقيت أغنية تطابق: <b>{E.esc(E.short(hint, 60))}</b>")
            return
        track = E.Track(title=result["title"], url=result["url"], duration=result["duration"],
                        performer=result["channel"])
    track.requester = E.user_name(message.from_user)
    track.requester_id = message.from_user.id
    E.register(track)
    extra = ""
    if guess and guess.get("song"):
        artist = guess.get("artist") or ""
        extra = f"\n🤖 فهمت إنك تقصد: <i>{E.esc(guess['song'])}{' - ' + E.esc(artist) if artist else ''}</i>"
    await E.deliver_audio(message.chat.id, track, message.message_id, status, extra,
                          is_private=is_private(message))


@router.message(MusicCommand(VIDEO_FILE_WORDS))
async def music_video_file(message: Message, music_args: str, music_bare: bool):
    query = music_args
    if not query and message.reply_to_message:
        reply = message.reply_to_message
        query = E.find_url(reply.text or reply.caption) or (reply.text or reply.caption or "").strip()
    if not query:
        if not music_bare:
            await message.reply("🎬 اكتب: <code>فيد</code> + اسم المقطع أو الرابط\n"
                                "(أكبر مدة 10 دقايق، وأكبر حجم 50 ميجا)")
        return
    if missing := libs_missing_text():
        await message.reply(missing)
        return
    if not await music_allowed(message):
        return
    status = await message.reply(f"🎬 جاري البحث عن: <b>{E.esc(E.short(query, 60))}</b> ...")
    spawn(_video_file_flow(message, query, status))


async def _video_file_flow(message: Message, query: str, status: Message) -> None:
    url = E.find_url(query)
    if url:
        track = E.Track(title=url, url=url)
    else:
        try:
            results = await E.search_youtube(query, 5)
        except Exception as exc:  # noqa: BLE001
            log.warning("فيد: %s", exc)
            results = []
        # أول نتيجة مدتها ≤10 دقايق (الأغاني الطويلة/الحفلات نتخطاها)
        fit = [r for r in results if 0 < int(r.get("duration") or 0) <= E.VIDEO_FILE_MAX_SECONDS]
        if not fit:
            text = ("❌ ما لقيت مقطع مدته 10 دقايق أو أقل باسم: " if results else "❌ ما لقيت شي باسم: ")
            await E.edit(message.chat.id, status.message_id, f"{text}<b>{E.esc(E.short(query, 60))}</b>")
            return
        r = fit[0]
        track = E.Track(title=r["title"], url=r["url"], duration=r["duration"], performer=r["channel"])
    track.requester = E.user_name(message.from_user)
    track.requester_id = message.from_user.id
    E.register(track)
    await E.deliver_video(message.chat.id, track, message.message_id, status, is_private=is_private(message))


@router.message(MusicCommand(SEARCH_WORDS))
async def music_search(message: Message, music_args: str, music_bare: bool):
    query = music_args
    if not query:
        if not music_bare:
            await message.reply("🔎 اكتب: <code>بحث</code> + كلمة\nمثال: <code>بحث عبدالمجيد عبدالله</code>")
        return
    if missing := libs_missing_text():
        await message.reply(missing)
        return
    if not await music_allowed(message):
        return
    status = await message.reply(f"🔎 جاري البحث عن: <b>{E.esc(E.short(query, 60))}</b> ...")
    spawn(_search_flow(message, query, status))


async def _search_flow(message: Message, query: str, status: Message) -> None:
    try:
        results = await E.search_youtube(query, E.SEARCH_RESULTS)
    except Exception as exc:  # noqa: BLE001
        log.warning("search: %s", exc)
        results = []
    if not results:
        await E.edit(message.chat.id, status.message_id, "❌ ما لقيت نتائج.")
        return
    sid = E.save_search(query, results, message.from_user.id)
    text, markup = E.search_page(sid, 0)
    await E.edit(message.chat.id, status.message_id, text, markup)


@router.message(MusicCommand(QUEUE_WORDS, allow_args=False))
async def music_queue(message: Message):
    if is_private(message):
        await message.reply("📜 قائمة الانتظار تكون داخل القروب.")
        return
    if not await music_allowed(message):
        return
    await message.reply(E.queue_text(E.STATES.get(message.chat.id)), link_preview_options=E.NO_PREVIEW)


FAV_GROUP_ONLY = (
    "❤️ المفضلة كلها تشتغل داخل القروب:\n"
    "• اكتب <code>مفضلاتي</code> بالقروب تطلع لك قوائمك (عود، قرآن، خليجي …)\n"
    "• زر ❤️ مفضلة تحت الأغنية يسألك بأي قائمة تحفظها\n"
    "• تضغط أي أغنية تنضاف لقائمة الانتظار، وآخر كل قائمة 🗑 مسح اغنية و▶️ تشغيل الكل"
)

# ── انتظار اسم قائمة مفضلة جديدة: (chat_id, user_id) → {"track": uid|None, "prompt": msg_id, "expires": t}
FAV_NAME_TIMEOUT = 180
FAV_NAME_PENDING: dict[tuple[int, int], dict] = {}
CANCEL_WORDS = {"الغاء", "إلغاء", "cancel", "لا"}


def ask_list_name(chat_id: int, user_id: int, track_uid: str | None = None, prompt_id: int | None = None) -> None:
    now = time.monotonic()
    for key in [k for k, v in FAV_NAME_PENDING.items() if v["expires"] < now]:
        FAV_NAME_PENDING.pop(key, None)
    FAV_NAME_PENDING[(chat_id, user_id)] = {
        "track": track_uid, "prompt": prompt_id, "expires": now + FAV_NAME_TIMEOUT,
    }


def name_prompt_text(user_id: int, name: str, track=None) -> str:
    head = f"✍️ {E.mention(user_id, name)} أرسل اسم قائمة المفضلة الجديدة"
    if track is not None:
        head += f" اللي بتنحفظ فيها:\n🎵 <b>{E.esc(E.short(track.title, 60))}</b>"
    return f"{head}\n{E.FAV_NAME_EXAMPLES}\n(عندك 3 دقايق، وللإلغاء اكتب: الغاء)"


class FavNameInput(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.from_user or not message.text or message.chat.type == "private":
            return False
        pending = FAV_NAME_PENDING.get((message.chat.id, message.from_user.id))
        if not pending:
            return False
        if pending["expires"] < time.monotonic():
            FAV_NAME_PENDING.pop((message.chat.id, message.from_user.id), None)
            return False
        text = message.text.strip()
        if text.startswith("/"):
            return False
        first = text.lstrip(".").split(maxsplit=1)
        # أوامر الموسيقى (مفضلاتي، شغل …) و«توب» تشتغل عادي وما تنحسب اسم قائمة
        return not (first and (first[0] in BARE_WORDS or first[0] in FAV_WORDS or first[0] in {"توب", "التوب"}))


@fav_name_router.message(FavNameInput())
async def fav_list_name_input(message: Message):
    user = message.from_user
    key = (message.chat.id, user.id)
    raw = message.text.strip().lstrip(".").strip()
    if raw.casefold() in CANCEL_WORDS:
        pending = FAV_NAME_PENDING.pop(key, None)
        if pending:
            await E.delete(message.chat.id, pending.get("prompt"))
        await message.reply("تم الإلغاء.")
        return
    if len(raw) > E.FAV_LIST_NAME_MAX or "\n" in raw or not E.clean_list_name(raw):
        await message.reply(f"✋ أرسل اسم قصير بسطر واحد (لين {E.FAV_LIST_NAME_MAX} حرف). {E.FAV_NAME_EXAMPLES}")
        return
    status, fav = E.fav_create_list(user.id, raw)
    if status == "full":
        FAV_NAME_PENDING.pop(key, None)
        await message.reply(f"📦 وصلت الحد ({E.MAX_FAV_LISTS} قائمة). احذف قائمة من «مفضلاتي» أول.")
        return
    pending = FAV_NAME_PENDING.pop(key, None) or {}
    await E.delete(message.chat.id, pending.get("prompt"))
    list_name = E.esc(fav["name"])
    made = f"✅ انشأت قائمة «<b>{list_name}</b>»" if status == "created" else f"📂 القائمة «<b>{list_name}</b>» موجودة من قبل"
    uid = pending.get("track")
    if uid:
        track = E.TRACKS.get(uid)
        if not track:
            await message.reply(f"{made}، بس زر الأغنية صار قديم؛ اضغط ❤️ مرة ثانية.")
            return
        result = E.fav_add(user.id, track, fav["id"])
        if result == "added":
            done = f"وحفظت فيها: <b>{E.esc(E.short(track.title, 60))}</b> ❤️"
        elif result == "exists":
            done = "والأغنية موجودة فيها من قبل 💡"
        else:
            done = f"بس القائمة وصلت الحد ({E.MAX_FAVORITES})."
        await message.reply(f"{made} {done}", link_preview_options=E.NO_PREVIEW)
        return
    text, markup = E.fav_menu(user.id, E.user_name(user))
    await message.reply(f"{made}\n\n{text}", reply_markup=markup, link_preview_options=E.NO_PREVIEW)


@router.message(MusicCommand(FAV_WORDS, allow_args=False))
async def music_favorites(message: Message):
    if is_private(message):
        await message.reply(FAV_GROUP_ONLY)
        return
    if not await music_allowed(message):
        return
    user = message.from_user
    name = E.user_name(user)
    if not E.fav_lists(user.id):
        # أول مرة: يطلب اسم القائمة وتنشأ
        sent = await message.reply(name_prompt_text(user.id, name), link_preview_options=E.NO_PREVIEW)
        ask_list_name(message.chat.id, user.id, None, getattr(sent, "message_id", None))
        return
    text, markup = E.fav_menu(user.id, name)
    await message.reply(text, reply_markup=markup, link_preview_options=E.NO_PREVIEW)


@router.message(MusicCommand(CONTROL_WORDS, allow_args=False))
async def music_control(message: Message, bot: Bot, music_cmd: str):
    if is_private(message):
        await message.reply("هذا الأمر يشتغل بالقروبات بس.")
        return
    if not await music_allowed(message):
        return
    text, _ = await control_action(
        bot, message.chat.id, message.from_user.id, CONTROL_WORDS[music_cmd], actor=message.from_user
    )
    await message.reply(text, link_preview_options=E.NO_PREVIEW)


def skip_announcement(title: str, user_id: int, name: str) -> str:
    """يظهر للقروب كله مين تخطى الأغنية."""
    return (
        f"⏭ تم تخطي: <b>{E.esc(E.short(title, 60))}</b>\n"
        f"👤 بواسطة: {E.mention(user_id, name)}"
    )


def seek_announcement(action: str, title: str, user_id: int, name: str) -> str:
    """يظهر للقروب كله مين قدّم/أخّر الأغنية."""
    verb = "⏩ تم تقديم" if action == "fwd" else "⏪ تم تأخير"
    return (
        f"{verb} {E.SEEK_STEP} ثواني من الأغنية: <b>{E.esc(E.short(title, 60))}</b>\n"
        f"👤 بواسطة: {E.mention(user_id, name)}"
    )


def control_announcement(action: str, text: str, title: str, user_id: int, name: str) -> str:
    """إعلان للقروب: وش صار بالأغنية ومين سواه (ايقاف/استئناف/ايقاف مؤقت/تكرار …)."""
    lines = [text.rstrip(".")]
    if action in ("pause", "resume", "stop", "replay"):
        lines.append(f"🎵 <b>{E.esc(E.short(title, 60))}</b>")
    lines.append(f"👤 بواسطة: {E.mention(user_id, name)}")
    return "\n".join(lines)


CONTROL_TOASTS = {"skip": "⏭ تم التخطي", "fwd": "⏩ تم التقديم", "back": "⏪ تم التأخير",
                  "pause": "⏸ تم الإيقاف المؤقت", "resume": "▶️ تم الاستئناف", "stop": "⏹ تم الإيقاف",
                  "prev": "⏮ رجعنا للسابقة", "replay": "🔄 من البداية", "loop": "🔁 تم", "shuffle": "🔀 تم الخلط"}


async def control_action(bot: Bot, chat_id: int, user_id: int, action: str, actor=None) -> tuple[str, bool]:
    st = E.STATES.get(chat_id)
    if not st or not st.current:
        return "📭 ما فيه شي يشتغل حالياً.", True
    if not await can_control(bot, chat_id, user_id):
        return "🚫 التحكم للمدير فما فوق وصاحب طلب الأغنية بس.", True
    skipped_title = st.current.title
    try:
        text, alert = await E.control(chat_id, action)
    except Exception as exc:  # noqa: BLE001
        log.exception("music control failed")
        return f"❌ خطأ: {str(exc)[:150]}", True
    if action == "skip" and not alert and actor is not None:
        text = skip_announcement(skipped_title, user_id, E.user_name(actor))
    elif action in ("fwd", "back") and not alert and actor is not None:
        text = seek_announcement(action, skipped_title, user_id, E.user_name(actor))
    elif not alert and actor is not None and "أصلاً" not in text:     # «متوقف أصلاً» ما يحتاج إعلان
        text = control_announcement(action, text, skipped_title, user_id, E.user_name(actor))
    return text, alert


# ═══════════════════════════ الأزرار ═══════════════════════════
async def answer(cq: CallbackQuery, text: str = "", alert: bool = False) -> None:
    try:
        await cq.answer(text[:190] or None, show_alert=alert)
    except TelegramAPIError:
        pass


def _int(value: str, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@router.callback_query(F.data.startswith("mu:"))
async def music_callback(cq: CallbackQuery, bot: Bot):
    parts = (cq.data or "")[3:].split(":")
    kind = parts[0]
    user = cq.from_user
    message = cq.message if isinstance(cq.message, Message) else None
    try:
        if kind == "x":
            await answer(cq)
            if message:
                await E.delete(message.chat.id, message.message_id)
            return

        if not message:
            await answer(cq, "⌛ الرسالة قديمة.", True)
            return
        chat_id = message.chat.id
        private = is_private(message)

        if not private and kind != "x" and not await is_feature_enabled(chat_id, "music_enabled"):
            await answer(cq, "ميزة الموسيقى متوقفة لهذه المجموعة.", True)
            return

        # ── لوحة التحكم
        if kind == "c" and len(parts) == 2:
            if parts[1] == "queue":
                await answer(cq)
                await E.send(chat_id, E.queue_text(E.STATES.get(chat_id)),
                             E.kb([[E.btn("❌ إغلاق", "x", E.STOP)]]), reply_to=message.message_id)
                return
            text, alert = await control_action(bot, chat_id, user.id, parts[1], actor=user)
            if not alert and "بواسطة" in text:
                # إشعار الزر يظهر للضاغط بس، فنعلن بالقروب مين تحكم (تخطي/ايقاف/استئناف/مؤقت/تقديم …)
                await answer(cq, CONTROL_TOASTS.get(parts[1], "✅ تم"))
                await E.send(chat_id, text)
                return
            await answer(cq, text, alert)
            return

        # ── ❤️ إضافة للمفضلة
        if kind == "fv" and len(parts) == 2:
            if private:
                await answer(cq, "❤️ الإضافة للمفضلة تكون من داخل القروب.", True)
                return
            track = E.TRACKS.get(parts[1])
            if not track:
                await answer(cq, "⌛ الزر قديم (البوت أعاد التشغيل). اطلب الأغنية من جديد.", True)
                return
            name = E.user_name(user)
            if not E.fav_lists(user.id):
                # ما عنده قوائم: يطلب اسم أول قائمة ويحفظ الأغنية فيها
                await answer(cq, "✍️ أرسل اسم قائمة المفضلة بالقروب")
                sent = await E.send(chat_id, name_prompt_text(user.id, name, track), reply_to=message.message_id)
                ask_list_name(chat_id, user.id, track.uid, sent.message_id if sent else None)
                return
            await answer(cq)
            text, markup = E.fav_picker(user.id, name, track)
            await E.send(chat_id, text, markup, reply_to=message.message_id)
            return

        # ── ▶️ تشغيل أغنية من رسالة الملف الصوتي
        if kind == "pl" and len(parts) == 2:
            track = E.TRACKS.get(parts[1])
            if not track:
                await answer(cq, "⌛ الزر قديم. اطلب الأغنية من جديد.", True)
                return
            if private:
                await answer(cq, "🎧 التشغيل بالمكالمة يشتغل بالقروبات بس.", True)
                return
            if not E.ENABLED:
                await answer(cq, E.DISABLED_REASON, True)
                return
            await answer(cq, "⏳ جاري التشغيل ...")
            new = track.copy_for(E.user_name(user), user.id)
            status = await E.send(chat_id, "⏳ جاري التجهيز ...", reply_to=message.message_id)
            spawn(E.enqueue(chat_id, new, status))
            return

        # ── المفضلة: القوائم / الحفظ / صفحات / مسح / تشغيل
        # fm:<owner>                     قوائمي
        # fn:<owner>                     إضافة مفضلة جديدة (يطلب الاسم)
        # fs:<owner>:<track>:<list>      حفظ الأغنية في قائمة (من زر ❤️)
        # fw:<owner>:<track>             قائمة جديدة وحفظ الأغنية فيها
        # fo:<owner>:<list>:<page>:<mode> فتح قائمة / صفحة / وضع المسح
        # fx:<owner>:<list>:<i>:<page>   مسح أغنية
        # fq:<owner>:<list>:<i>          تشغيل أغنية
        # fz:<owner>:<list>              تشغيل الكل
        # fr:<owner>:<list>:<0|1>        حذف القائمة (تأكيد / تنفيذ)
        # fl/fd/fp/fa                    أزرار قديمة (قبل القوائم) = أول قائمة
        if kind in ("fm", "fn", "fs", "fw", "fo", "fx", "fq", "fz", "fr", "fl", "fp", "fd", "fa"):
            if private:
                await answer(cq, "❤️ التحكم بالمفضلة يكون من داخل القروب، اكتب مفضلاتي هناك.", True)
                return
            owner = _int(parts[1]) if len(parts) > 1 else 0
            if user.id != owner:
                await answer(cq, "🔒 هذي مفضلات عضو ثاني. اكتب مفضلاتي عشان تشوف مفضلاتك.", True)
                return
            name = E.user_name(user)

            # الأزرار القديمة → أول قائمة
            if kind in ("fl", "fp", "fd", "fa"):
                first = E.fav_lists(owner)
                lid = first[0]["id"] if first else 0
                if kind == "fl":
                    kind, parts = "fo", ["fo", str(owner), str(lid), *(parts[2:4] or ["0", "0"])]
                elif kind == "fd":
                    kind, parts = "fx", ["fx", str(owner), str(lid), *parts[2:4]]
                elif kind == "fp":
                    kind, parts = "fq", ["fq", str(owner), str(lid), *parts[2:3]]
                else:
                    kind, parts = "fz", ["fz", str(owner), str(lid)]

            if kind == "fm":
                text, markup = E.fav_menu(owner, name)
                await E.edit(chat_id, message.message_id, text, markup)
                await answer(cq)
                return

            if kind == "fn":
                if len(E.fav_lists(owner)) >= E.MAX_FAV_LISTS:
                    await answer(cq, f"📦 وصلت الحد ({E.MAX_FAV_LISTS} قائمة).", True)
                    return
                await answer(cq, "✍️ أرسل اسم القائمة")
                await E.edit(chat_id, message.message_id, name_prompt_text(owner, name),
                             E.kb([[E.btn("🔙 رجوع لقوائمي", f"fm:{owner}", E.FAV)]]))
                ask_list_name(chat_id, owner, None, message.message_id)
                return

            if kind in ("fs", "fw"):
                track = E.TRACKS.get(parts[2]) if len(parts) > 2 else None
                if not track:
                    await answer(cq, "⌛ الزر قديم (البوت أعاد التشغيل). اطلب الأغنية من جديد.", True)
                    return
                if kind == "fw":
                    if len(E.fav_lists(owner)) >= E.MAX_FAV_LISTS:
                        await answer(cq, f"📦 وصلت الحد ({E.MAX_FAV_LISTS} قائمة).", True)
                        return
                    await answer(cq, "✍️ أرسل اسم القائمة")
                    await E.edit(chat_id, message.message_id, name_prompt_text(owner, name, track))
                    ask_list_name(chat_id, owner, track.uid, message.message_id)
                    return
                fav = E.fav_get_list(owner, _int(parts[3], -1) if len(parts) > 3 else -1)
                if not fav:
                    await answer(cq, "❔ القائمة مو موجودة.", True)
                    return
                result = E.fav_add(owner, track, fav["id"])
                list_name = E.esc(E.short(fav["name"], 30))
                if result == "added":
                    text = f"❤️ انحفظت في «<b>{list_name}</b>»: {E.esc(E.short(track.title, 60))}"
                elif result == "exists":
                    text = f"💡 موجودة في «<b>{list_name}</b>» من قبل: {E.esc(E.short(track.title, 60))}"
                else:
                    await answer(cq, f"📦 «{fav['name']}» وصلت الحد ({E.MAX_FAVORITES}). امسح بعض الأغاني.", True)
                    return
                await answer(cq, "✅")
                await E.edit(chat_id, message.message_id, text)
                spawn(_delete_later(chat_id, message.message_id, 20))
                return

            lid = _int(parts[2], -1) if len(parts) > 2 else -1
            fav = E.fav_get_list(owner, lid)
            if not fav:
                await answer(cq, "❔ القائمة مو موجودة.", True)
                text, markup = E.fav_menu(owner, name)
                await E.edit(chat_id, message.message_id, text, markup)
                return

            if kind == "fo":
                page = _int(parts[3]) if len(parts) > 3 else 0
                delete_mode = len(parts) > 4 and parts[4] == "1"
                text, markup = E.fav_page(owner, name, page, delete_mode, list_id=lid)
                await E.edit(chat_id, message.message_id, text, markup)
                await answer(cq)
                return

            if kind == "fr":
                if len(parts) > 3 and parts[3] == "1":
                    removed = E.fav_delete_list(owner, lid)
                    await answer(cq, f"🗑 انحذفت قائمة «{removed['name']}»" if removed else "❔ القائمة مو موجودة.")
                    text, markup = E.fav_menu(owner, name)
                else:
                    await answer(cq)
                    text, markup = E.fav_delete_confirm(owner, lid)
                await E.edit(chat_id, message.message_id, text, markup)
                return

            if kind == "fx" and len(parts) > 4:
                removed = E.fav_remove(owner, _int(parts[3], -1), list_id=lid)
                await answer(cq, f"🗑 انمسحت: {E.short(removed['title'], 60)}" if removed
                             else "❔ الأغنية مو موجودة.")
                text, markup = E.fav_page(owner, name, _int(parts[4]),
                                          delete_mode=bool(E.fav_list(owner, lid)), list_id=lid)
                await E.edit(chat_id, message.message_id, text, markup)
                return

            if not E.ENABLED:
                await answer(cq, E.DISABLED_REASON, True)
                return
            items = E.fav_list(owner, lid)
            if kind == "fq" and len(parts) > 3:
                index = _int(parts[3], -1)
                if not 0 <= index < len(items):
                    await answer(cq, "❔ الأغنية مو موجودة، افتح مفضلاتي من جديد.", True)
                    return
                track = E.register(E.Track.from_fav(items[index], name, owner))
                st = E.STATES.get(chat_id)
                busy = bool(st and st.current)
                await answer(cq, f"{'➕ للانتظار' if busy else '▶️ تشغيل'}: {E.short(track.title, 60)}")
                status = await E.send(
                    chat_id, f"⏳ {E.mention(owner, name)} — جاري تجهيز: <b>{E.esc(E.short(track.title, 60))}</b>"
                )
                spawn(E.enqueue(chat_id, track, status))
                return

            if kind == "fz":
                if not items:
                    await answer(cq, "💔 القائمة فاضية.", True)
                    return
                tracks = [E.register(E.Track.from_fav(item, name, owner)) for item in items]
                await answer(cq, f"▶️ تشغيل {len(tracks)} مقطع ...")
                status = await E.send(
                    chat_id, f"⏳ جاري تجهيز {len(tracks)} مقطع من «{E.esc(E.short(fav['name'], 30))}» ..."
                )
                spawn(E.enqueue_many(chat_id, tracks, status))
                return

        # ── نتائج البحث
        if kind == "sn" and len(parts) == 3:
            text, markup = E.search_page(parts[1], _int(parts[2]))
            await E.edit(chat_id, message.message_id, text, markup)
            await answer(cq)
            return

        if kind == "sp" and len(parts) == 3:
            data = E.SEARCHES.get(parts[1])
            index = _int(parts[2], -1)
            if not data or not 0 <= index < len(data["results"]):
                await answer(cq, "⌛ انتهت صلاحية البحث، ابحث من جديد.", True)
                return
            r = data["results"][index]
            # يسأل اللي ضغط: صوت ولا فيديو؟ (الاختيار له هو بس)
            await answer(cq)
            await E.send(
                chat_id,
                f"🎯 <b>{E.esc(E.short(r['title'], 70))}</b>\nتبيه 🎵 صوت ولا 🎬 فيديو؟",
                E.kb([[E.btn("🎵 صوت", f"sa:{parts[1]}:{index}:{user.id}", E.GO),
                       E.btn("🎬 فيديو", f"sv:{parts[1]}:{index}:{user.id}", E.GO)],
                      [E.btn("❌ إغلاق", "x", E.STOP)]]),
                reply_to=message.message_id,
            )
            return

        if kind in ("sa", "sv") and len(parts) == 4:
            if _int(parts[3]) != user.id:
                await answer(cq, "هذا الاختيار مو لك — اضغط النتيجة بنفسك 🌹", True)
                return
            data = E.SEARCHES.get(parts[1])
            index = _int(parts[2], -1)
            if not data or not 0 <= index < len(data["results"]):
                await answer(cq, "⌛ انتهت صلاحية البحث، ابحث من جديد.", True)
                return
            r = data["results"][index]
            track = E.register(E.Track(
                title=r["title"], url=r["url"], duration=r["duration"], performer=r["channel"],
                requester=E.user_name(user), requester_id=user.id,
            ))
            video = kind == "sv"
            if video and track.duration > E.VIDEO_FILE_MAX_SECONDS:
                await answer(cq, "🎬 الفيديو لازم يكون 10 دقايق أو أقل — اختر 🎵 صوت.", True)
                return
            await answer(cq, f"⬇️ {E.short(track.title, 60)}")
            reply_to = getattr(message.reply_to_message, "message_id", None) or message.message_id
            await E.delete(chat_id, message.message_id)
            status = await E.send(chat_id, "⏳ جاري التحميل ...", reply_to=reply_to)
            # الصوت: ملف صوتي وتحته «تشغيل بالمكالمة». الفيديو: ≤10 دقايق و≤50 ميجا.
            deliver = E.deliver_video if video else E.deliver_audio
            spawn(deliver(chat_id, track, reply_to, status, is_private=private))
            return

        await answer(cq)
    except Exception as exc:  # noqa: BLE001
        log.exception("music callback error")
        await answer(cq, f"❌ خطأ: {str(exc)[:150]}", True)
