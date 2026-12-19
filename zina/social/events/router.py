"""أوامر وأزرار الفعاليات. ما يمسك إلا أوامر الفعاليات بالضبط (مطابقة كاملة) وأزرار nev:،
وفي وقت الفعالية: الإجابة الصح في «خمن المشهور» و«اكتشف الأغنية» والنكت اللي ترد على بطاقة «ملك الضحك» —
وحتى هذي تكمل بعدها لزينا عادي (الحماية والإحصائيات ما تتأثر).
كل شي هنا يشتغل بس بالقروبات اللي نايا مفعّلة فيها.
"""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from zina.social import settings
from zina.social.events import core, debate, forbidden, guess, jokes, pulse, song, teams, truefalse, whois
from zina.social.events.textquiz import QUIZZES, lyric, movie, proverb, quote

log = logging.getLogger("zina.social.events")
router = Router(name="zeena_social_events")

START_COMMANDS = {
    "مع او ضد": debate.KIND, "مع أو ضد": debate.KIND,
    "فريق ضد فريق": teams.KIND,
    "خمن المشهور": guess.KIND,
    # R71: «اكتشف الشخصية المشهورة» + «اكتشف الأغنية» (بالهاء والتاء)
    **{f"{verb} {what}": guess.KIND for verb in ("اكتشف", "اكتشفي", "خمن")
       for what in ("الشخصية المشهورة", "الشخصيه المشهوره", "الشخصية", "الشخصيه", "الشخصية المشهوره",
                    "الشخصيه المشهورة", "المشهور")},
    **{f"{verb} {what}": song.KIND for verb in ("اكتشف", "اكتشفي")       # «خمن الاغنية» = لعبة زينا بالإيموجي
       for what in ("الاغنية", "الأغنية", "الاغنيه", "الأغنيه", "الاغنيه المشهوره")},
    # R72: ألعاب نايا الست
    "اكمل المثل": proverb.KIND, "أكمل المثل": proverb.KIND, "كمل المثل": proverb.KIND,
    "من القائل": quote.KIND, "مين القائل": quote.KIND, "من قائلها": quote.KIND,
    "اكتشف المسلسل": movie.KIND, "اكتشف الفيلم": movie.KIND, "اكتشف المسلسل او الفيلم": movie.KIND,
    "اكتشف المسلسل/الفيلم": movie.KIND, "اكتشف الفلم": movie.KIND,
    "اكمل الاغنية": lyric.KIND, "أكمل الأغنية": lyric.KIND, "اكمل الاغنيه": lyric.KIND, "أكمل الاغنية": lyric.KIND,
    "كمل الاغنية": lyric.KIND, "كمل الاغنيه": lyric.KIND,
    "الكلمة الممنوعة": forbidden.KIND, "الكلمه الممنوعه": forbidden.KIND, "الكلمة الممنوعه": forbidden.KIND,
    "صح ولا خطأ": truefalse.KIND, "صح ولا خطا": truefalse.KIND, "صح او خطأ": truefalse.KIND, "صح او خطا": truefalse.KIND,
    "صح ام خطأ": truefalse.KIND,
    "من معنا": whois.KIND,
    "ملك الضحك": jokes.KIND,
}
# R79: اختصارات: «اكمل» ← أكمل المثل، «كمل» ← أكمل الأغنية. كلمات عادية بالسوالف، فما نرد إلا إذا بدأت فعلاً
# (عضو عادي/فيه فعالية/الألعاب مطفية ← سكوت وتكمل الرسالة لزينا ونايا عادي). «/كمل» و«.كمل» = استئناف الموسيقى.
SHORTCUTS = {"اكمل": proverb.KIND, "أكمل": proverb.KIND, "إكمل": proverb.KIND, "كمل": lyric.KIND}
MENU_COMMANDS = ("فعاليات", "الفعاليات", "فعاليات نايا")
STOP_COMMANDS = ("انهاء الفعالية", "إنهاء الفعالية", "الغاء الفعالية", "إلغاء الفعالية")
PULSE_COMMANDS = ("نبض القروب",)
EVENT_COMMANDS = (*START_COMMANDS, *SHORTCUTS, *MENU_COMMANDS, *STOP_COMMANDS, *PULSE_COMMANDS)
DENIED = "🤏 الفعاليات يبدأها الأدمن وفوق"
GAMES_OFF = "🎮 ألعاب نايا معطّلة بهالقروب — المدير يفعّلها بـ«تفعيل العاب نايا»"


async def games_on(chat_id: int) -> bool:
    """R75: مفتاح «ألعاب نايا» بميزات المجموعة (مفعّل افتراضياً)."""
    from zina.group_controls import is_feature_enabled

    try:
        return await is_feature_enabled(chat_id, "naya_games")
    except Exception:  # noqa: BLE001
        log.exception("naya_games flag")
        return True


def clean(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip(".").rstrip("؟?!").split())


def _group_on(message: Message) -> bool:
    return message.chat.type in {"group", "supergroup"} and settings.is_enabled_cached(message.chat.id)


class EventCommand(BaseFilter):
    def __init__(self, commands):
        self.commands = {clean(c) for c in commands}

    async def __call__(self, message: Message) -> bool:
        return bool(message.text) and _group_on(message) and clean(message.text) in self.commands


class Shortcut(BaseFilter):
    """«اكمل»/«كمل» لحالها بالضبط (بدون / أو . عشان «/كمل» حق الموسيقى)."""

    async def __call__(self, message: Message) -> bool:
        text = (message.text or "").strip().rstrip("؟?!")
        return bool(text) and text in SHORTCUTS and _group_on(message)


class GuessAnswer(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        ev = core.running(message.chat.id)
        if ev is None or ev.kind != guess.KIND or ev.stage != "open" or not message.text:
            return False
        if message.from_user is None or message.from_user.is_bot:
            return False
        from zina.profanity import find_insult

        return guess.matches(message.text, ev.data["person"]) and not find_insult(message.text)


class SongAnswer(BaseFilter):
    """R71 «اكتشف الأغنية»: اسم الأغنية صح (يفوز) أو المغني بس (تلميح مرة وحدة)."""

    async def __call__(self, message: Message):
        ev = core.running(message.chat.id)
        if ev is None or ev.kind != song.KIND or ev.stage != "open" or not message.text:
            return False
        if message.from_user is None or message.from_user.is_bot:
            return False
        from zina.profanity import find_insult

        if find_insult(message.text):
            return False
        if song.matches(message.text, ev.data["song"]):
            return {"song_result": "win"}
        if song.artist_only(message.text, ev.data["song"]):
            return {"song_result": "artist"}
        return False


class QuizAnswer(BaseFilter):
    """R72: الجواب الصح في أكمل المثل / من القائل / اكتشف المسلسل / أكمل الأغنية."""

    async def __call__(self, message: Message) -> bool:
        ev = core.running(message.chat.id)
        if ev is None or ev.kind not in QUIZZES or ev.stage != "open" or not message.text:
            return False
        if message.from_user is None or message.from_user.is_bot:
            return False
        from zina.profanity import find_insult

        return QUIZZES[ev.kind].matches(message.text, ev.data["item"]) and not find_insult(message.text)


class ForbiddenWatch(BaseFilter):
    """R72 «الكلمة الممنوعة»: كل رسالة وقت اللعبة (وتكمل لزينا عادي)."""

    async def __call__(self, message: Message) -> bool:
        ev = core.running(message.chat.id)
        return bool(ev is not None and ev.kind == forbidden.KIND and ev.stage == "open" and message.text
                    and message.from_user is not None and not message.from_user.is_bot)


class JokeEntry(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        ev = core.running(message.chat.id)
        reply = message.reply_to_message
        return bool(ev is not None and ev.kind == jokes.KIND and ev.stage == "collect" and message.text
                    and reply is not None and reply.message_id == ev.card_id
                    and message.from_user is not None and not message.from_user.is_bot)


def menu_markup():
    rows = [[core.button(debate.TITLE, "nev:go:debate"), core.button(teams.TITLE, "nev:go:teams")],
            [core.button(guess.TITLE, "nev:go:guess"), core.button(whois.TITLE, "nev:go:whois")],
            [core.button(jokes.TITLE, "nev:go:jokes"), core.button(song.TITLE, "nev:go:song")],
            [core.button(proverb.TITLE, "nev:go:proverb"), core.button(quote.TITLE, "nev:go:quote")],
            [core.button(movie.TITLE, "nev:go:movie"), core.button(lyric.TITLE, "nev:go:lyric")],
            [core.button(forbidden.TITLE, "nev:go:forbid"), core.button(truefalse.TITLE, "nev:go:tf")],
            [core.button("نبض القروب ❤️", "nev:pulse")]]
    return core.markup(rows)


MENU_TEXT = (
    "🎉 <b>فعاليات القروب</b>\nاختار فعالية (للأدمن وفوق) — أو اكتب اسمها:\n\n"
    "⚖️ «مع أو ضد» — عبارة وتصويت ونقاش\n"
    "⚔️ «فريق ضد فريق» — فريقين و5 أسئلة\n"
    "🎭 «اكتشف الشخصية المشهورة» — تلميحات وأسرع واحد يعرف\n"
    "🎵 «اكتشف الأغنية» — بداية أغنية وأسرع واحد يعرف اسمها\n"
    "📜 «أكمل المثل» · 🖋️ «من القائل» · 🎬 «اكتشف المسلسل» · 🎤 «أكمل الأغنية»\n"
    "⚡ اختصار: «اكمل» = أكمل المثل · «كمل» = أكمل الأغنية\n"
    "🚫 «الكلمة الممنوعة» — اللي يقولها يطلع · ✅❌ «صح ولا خطأ» — 5 جولات بأزرار\n"
    "👀 «من معنا» — مين موجود ونتعرف\n"
    "😂 «ملك الضحك» — نكت وتصويت\n"
    "❤️ «نبض القروب» — حالة القروب (للكل)\n"
    "🏆 «نجوم القروب» · «نجوم الشهر» · «نجومي» — نقاط الفعاليات تنحسب فيها\n\n"
    "<i>لإيقاف فعالية شغالة: «إنهاء الفعالية»</i>"
)


async def _busy_text(chat_id: int) -> str:
    ev = core.running(chat_id)
    from zina.social import events

    title = getattr(events.KINDS.get(ev.kind), "TITLE", "فعالية") if ev else "فعالية"
    return f"فيه فعالية شغالة دحين ({title}) — خلّصوها أو «إنهاء الفعالية»"


async def _start(bot, chat_id: int, user_id: int, kind: str) -> str:
    """يرجّع رسالة للي طلب (فاضي = بدأت)."""
    from zina.social import events

    if not await games_on(chat_id):
        return GAMES_OFF
    if not await core.can_start(bot, chat_id, user_id):
        return DENIED
    if core.running(chat_id):
        return await _busy_text(chat_id)
    if kind == song.KIND:                                   # تحميل المقطع ياخذ ثواني ← بالخلفية
        if chat_id in song._BUSY:
            return "🎵 لحظة، المقطع يتجهز…"
        core.spawn(events.start(kind, chat_id, user_id))
        return ""
    ev = await events.start(kind, chat_id, user_id)
    return "" if ev is not None else "ما قدرت أنزل الفعالية 😑 جرب بعد شوي"


@router.message(EventCommand(START_COMMANDS))
async def start_command(message: Message):
    kind = START_COMMANDS[clean(message.text)]
    problem = await _start(message.bot, message.chat.id, message.from_user.id if message.from_user else 0, kind)
    if problem:
        await message.reply(problem)


@router.message(Shortcut())
async def shortcut_command(message: Message):
    chat_id = message.chat.id
    user_id = message.from_user.id if message.from_user else 0
    if not await games_on(chat_id) or core.running(chat_id) or not await core.can_start(message.bot, chat_id, user_id):
        raise SkipHandler                                   # كلمة عادية ← لزينا/نايا
    kind = SHORTCUTS[(message.text or "").strip().rstrip("؟?!")]
    problem = await _start(message.bot, chat_id, user_id, kind)
    if problem:
        await message.reply(problem)


@router.message(EventCommand(MENU_COMMANDS))
async def menu_command(message: Message):
    if not await games_on(message.chat.id):
        await message.reply(GAMES_OFF)
        return
    await message.reply(MENU_TEXT, reply_markup=menu_markup())


@router.message(EventCommand(STOP_COMMANDS))
async def stop_command(message: Message):
    if not message.from_user or not await core.can_start(message.bot, message.chat.id, message.from_user.id):
        await message.reply(DENIED)
        return
    ev = core.running(message.chat.id)
    if ev is None or not core.cancel(message.chat.id):
        await message.reply("ما فيه فعالية شغالة 🥱")
        return
    await core.edit(ev, "🛑 انلغت الفعالية.")
    await message.reply("🛑 تم إنهاء الفعالية.")


@router.message(EventCommand(PULSE_COMMANDS))
async def pulse_command(message: Message):
    if pulse.allowed(message.chat.id):
        await message.reply(pulse.render(await pulse.stats(message.chat.id)))


@router.message(GuessAnswer())
async def guess_answer(message: Message):
    ev = core.running(message.chat.id)
    if ev is not None:
        core.spawn(guess.answer(ev, message))
    raise SkipHandler


@router.message(SongAnswer())
async def song_answer(message: Message, song_result: str):
    ev = core.running(message.chat.id)
    if ev is not None:
        core.spawn(song.answer(ev, message) if song_result == "win" else song.artist_hint(ev, message))
    raise SkipHandler


@router.message(QuizAnswer())
async def quiz_answer(message: Message):
    ev = core.running(message.chat.id)
    if ev is not None and ev.kind in QUIZZES:
        core.spawn(QUIZZES[ev.kind].answer(ev, message))
    raise SkipHandler


@router.message(ForbiddenWatch())
async def forbidden_watch(message: Message):
    ev = core.running(message.chat.id)
    if ev is not None:
        core.spawn(forbidden.observe(ev, message))
    raise SkipHandler


@router.message(JokeEntry())
async def joke_entry(message: Message):
    ev = core.running(message.chat.id)
    if ev is not None:
        core.spawn(jokes.submit(ev, message))
    raise SkipHandler


# ---------------------------------------------------------------- الأزرار
def _same_card(ev: core.Event | None, callback: CallbackQuery, kind: str, stage: str) -> bool:
    return bool(ev is not None and ev.kind == kind and ev.stage == stage and callback.message is not None
                and callback.message.message_id == ev.card_id)


@router.callback_query(F.data.startswith("nev:"))
async def event_button(callback: CallbackQuery):
    if callback.message is None or callback.message.chat.type not in {"group", "supergroup"}:
        await callback.answer()
        return
    chat_id = callback.message.chat.id
    user = callback.from_user
    parts = (callback.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    ev = core.running(chat_id)
    try:
        if action == "go" and len(parts) == 3:
            if not settings.is_enabled_cached(chat_id):
                await callback.answer("نايا مو مفعّلة بهذا القروب", show_alert=True)
                return
            problem = await _start(callback.bot, chat_id, user.id, parts[2])
            await callback.answer(problem or "يلا 🎉", show_alert=bool(problem))
            return
        if action == "pulse":
            if not pulse.allowed(chat_id):
                await callback.answer("شوي شوي 😅 جرب بعد دقيقة")
                return
            await callback.answer()
            await core.send(chat_id, pulse.render(await pulse.stats(chat_id)))
            return
        if action == "deb" and len(parts) == 3 and parts[2] in {"pro", "con"} \
                and _same_card(ev, callback, debate.KIND, "open"):
            await callback.answer(debate.vote(ev, user, parts[2]))
            return
        if action == "who" and _same_card(ev, callback, whois.KIND, "open"):
            await callback.answer(whois.here(ev, user))
            return
        if action == "tm" and ev is not None and ev.kind == teams.KIND:
            if len(parts) == 3 and parts[2] == "join" and _same_card(ev, callback, teams.KIND, "join"):
                await callback.answer(teams.join(ev, user))
                return
            if len(parts) == 5 and parts[2] == "a" and parts[3].isdigit() and parts[4].isdigit():
                await callback.answer(await teams.answer(ev, user, int(parts[3]), int(parts[4])))
                return
        if action == "tf" and len(parts) == 4 and parts[2].isdigit() and parts[3] in {"t", "f"} \
                and ev is not None and ev.kind == truefalse.KIND and callback.message.message_id == ev.card_id:
            await callback.answer(truefalse.vote(ev, user, int(parts[2]), parts[3]))
            return
        if action == "jok" and len(parts) == 3 and parts[2].isdigit() and _same_card(ev, callback, jokes.KIND, "vote"):
            await callback.answer(jokes.vote(ev, user, int(parts[2])))
            return
        await callback.answer("الفعالية هذي خلصت ⌛")
    except Exception:  # noqa: BLE001
        log.exception("🎉 زر فعالية فشل")
        try:
            await callback.answer()
        except Exception:  # noqa: BLE001
            pass
