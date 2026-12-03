"""أوامر وأزرار الموسيقى داخل زينا (aiogram Router).

الصلاحيات:
- التشغيل والبحث والمفضلة: للجميع.
- التخطي/الإيقاف/التحكم: للمدير فما فوق (رتب زينا أو مشرفين تلجرام) أو صاحب طلب الأغنية الحالية.
- كل شي بالقروب يخضع لمفتاح «تشغيل/إيقاف الموسيقى» (music_enabled).
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from zina.command_locks import COMMAND_SOURCE_TEXT_KEY, KNOWN_COMMANDS
from zina.group_controls import is_feature_enabled
from zina.music import engine as E
from zina.roles import ROLE_POWER, power

log = logging.getLogger("zina.music")
router = Router(name="music")

PREFIXES = ("/", "!", ".")
CONTROL_MIN_ROLE = "مدير"

PLAY_WORDS = {"play", "p", "شغل", "تشغيل", "موسيقى"}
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
    "تخطي", "ايقاف", "القائمة", "الانتظار", "اوامر الموسيقى", "أوامر الموسيقى", "السابق",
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
• <code>القائمة</code> — قائمة الانتظار
• <code>تخطي</code> • <code>السابق</code> • <code>ايقاف</code> • <code>/مؤقت</code> • <code>/كمل</code> • <code>/تكرار</code> • <code>/عشوائي</code>
• أو استخدم أزرار لوحة التشغيل

<b>🔎 البحث:</b>
• <code>يوت</code> + اسم أو تلميح — بحث ذكي ويرسل لك الأغنية كملف
• <code>بحث</code> + كلمة — 5 نتائج بأزرار مع التالي/السابق

<b>❤️ المفضلة (داخل القروب):</b>
• زر ❤️ مفضلة تحت أي أغنية يحفظها لك أنت بس
• <code>مفضلاتي</code> — أغانيك بأزرار، اضغط أي أغنية تنضاف لقائمة الانتظار
• تحت القائمة: التالي/السابق • 🗑 مسح اغنية • ▶️ تشغيل الكل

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


_BACKGROUND: set[asyncio.Task] = set()


# ═══════════════════════════ الأوامر ═══════════════════════════
@router.message(MusicCommand(HELP_WORDS | {"موسيقى"}, allow_args=False))
async def music_help(message: Message, music_cmd: str):
    await message.reply(HELP_TEXT, link_preview_options=E.NO_PREVIEW)


@router.message(MusicCommand(PLAY_WORDS))
async def music_play(message: Message, music_args: str, music_bare: bool):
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
    status = await message.reply("🔎 جاري البحث ...")
    spawn(_play_flow(message, track, query, status))


async def _play_flow(message: Message, track, query: str, status: Message) -> None:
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
    "• زر ❤️ مفضلة تحت الأغنية يحفظها لك\n"
    "• اكتب <code>مفضلاتي</code> بالقروب تطلع لك أغانيك بأزرار\n"
    "• تضغط أي أغنية تنضاف لقائمة الانتظار، وتحت القائمة زر ▶️ تشغيل الكل"
)


@router.message(MusicCommand(FAV_WORDS, allow_args=False))
async def music_favorites(message: Message):
    if is_private(message):
        await message.reply(FAV_GROUP_ONLY)
        return
    if not await music_allowed(message):
        return
    user = message.from_user
    text, markup = E.fav_page(user.id, E.user_name(user), 0)
    await message.reply(text, reply_markup=markup, link_preview_options=E.NO_PREVIEW)


@router.message(MusicCommand(CONTROL_WORDS, allow_args=False))
async def music_control(message: Message, bot: Bot, music_cmd: str):
    if is_private(message):
        await message.reply("هذا الأمر يشتغل بالقروبات بس.")
        return
    if not await music_allowed(message):
        return
    text, _ = await control_action(bot, message.chat.id, message.from_user.id, CONTROL_WORDS[music_cmd])
    await message.reply(text)


async def control_action(bot: Bot, chat_id: int, user_id: int, action: str) -> tuple[str, bool]:
    st = E.STATES.get(chat_id)
    if not st or not st.current:
        return "📭 ما فيه شي يشتغل حالياً.", True
    if not await can_control(bot, chat_id, user_id):
        return "🚫 التحكم للمدير فما فوق وصاحب طلب الأغنية بس.", True
    try:
        return await E.control(chat_id, action)
    except Exception as exc:  # noqa: BLE001
        log.exception("music control failed")
        return f"❌ خطأ: {str(exc)[:150]}", True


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
                             E.kb([[E.btn("❌ إغلاق", "x")]]), reply_to=message.message_id)
                return
            text, alert = await control_action(bot, chat_id, user.id, parts[1])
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
            result = E.fav_add(user.id, track)
            if result == "added":
                await answer(cq, f"❤️ انحفظت بمفضلتك: {E.short(track.title, 60)}")
            elif result == "exists":
                await answer(cq, "💡 هذي الأغنية موجودة بمفضلتك من قبل.")
            else:
                await answer(cq, f"📦 وصلت الحد الأقصى ({E.MAX_FAVORITES}). امسح بعض الأغاني.", True)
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

        # ── المفضلة: صفحات / مسح / تشغيل
        if kind in ("fl", "fp", "fd", "fa"):
            if private:
                await answer(cq, "❤️ التحكم بالمفضلة يكون من داخل القروب، اكتب مفضلاتي هناك.", True)
                return
            owner = _int(parts[1]) if len(parts) > 1 else 0
            if user.id != owner:
                await answer(cq, "🔒 هذي مفضلات عضو ثاني. اكتب مفضلاتي عشان تشوف مفضلاتك.", True)
                return
            name = E.user_name(user)

            if kind == "fl":
                page = _int(parts[2]) if len(parts) > 2 else 0
                delete_mode = len(parts) > 3 and parts[3] == "1"
                text, markup = E.fav_page(owner, name, page, delete_mode)
                await E.edit(chat_id, message.message_id, text, markup)
                await answer(cq)
                return

            if kind == "fd" and len(parts) > 3:
                removed = E.fav_remove(owner, _int(parts[2], -1))
                await answer(cq, f"🗑 انمسحت: {E.short(removed['title'], 60)}" if removed
                             else "❔ الأغنية مو موجودة.")
                text, markup = E.fav_page(owner, name, _int(parts[3]), delete_mode=bool(E.fav_list(owner)))
                await E.edit(chat_id, message.message_id, text, markup)
                return

            if not E.ENABLED:
                await answer(cq, E.DISABLED_REASON, True)
                return
            items = E.fav_list(owner)
            if kind == "fp" and len(parts) > 2:
                index = _int(parts[2], -1)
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

            if kind == "fa":
                if not items:
                    await answer(cq, "💔 مفضلتك فاضية.", True)
                    return
                tracks = [E.register(E.Track.from_fav(item, name, owner)) for item in items]
                await answer(cq, f"▶️ تشغيل {len(tracks)} أغنية ...")
                status = await E.send(chat_id, f"⏳ جاري تجهيز {len(tracks)} أغنية من مفضلتك ...")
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
            track = E.register(E.Track(
                title=r["title"], url=r["url"], duration=r["duration"], performer=r["channel"],
                requester=E.user_name(user), requester_id=user.id,
            ))
            await answer(cq, f"▶️ {E.short(track.title, 60)}")
            status = await E.send(chat_id, "⏳ جاري التجهيز ...", reply_to=message.message_id)
            if private or not E.ENABLED:
                # بدون حساب المساعد: نرسل الأغنية كملف بدل التشغيل بالمكالمة
                spawn(E.deliver_audio(chat_id, track, message.message_id, status, is_private=private))
            else:
                spawn(E.enqueue(chat_id, track, status))
            return

        await answer(cq)
    except Exception as exc:  # noqa: BLE001
        log.exception("music callback error")
        await answer(cq, f"❌ خطأ: {str(exc)[:150]}", True)
