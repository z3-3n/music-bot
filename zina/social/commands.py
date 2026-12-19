"""أوامر نايا + استقبال الكلام الموجّه لها.

هذا الراوتر أول واحد بالترتيب (عشان ترد بسرعة)، لكنه ما يمسك إلا:
- أوامر نايا نفسها (تفعيل/تعطيل/لوحة/حالة نايا)، و
- الكلام الموجّه لها (يبدأ باسمها، أو منشن لها، أو رد على رسالتها وما هو أمر).
أي رسالة ثانية تكمل لأوامر زينا والموسيقى مثل ما كانت بالضبط.
"""
from __future__ import annotations

import html
import logging
import re
import time

from aiogram import Router
from aiogram.filters import BaseFilter
from aiogram.types import Message

from zina.config import OWNER_IDS

from zina.social import (addressing, ai, config, context, control, group_memory, initiative, memory, panel, service,
                         settings, talk, voice, voice_call)

router = Router(name="zeena_social")
log = logging.getLogger("zina.social")

ENABLE_COMMANDS = ("تفعيل نايا", "تفعيل زينا الاجتماعية")
DISABLE_COMMANDS = ("تعطيل نايا", "تعطيل زينا الاجتماعية")
PANEL_COMMANDS = ("لوحة نايا", "اعدادات نايا", "إعدادات نايا")
STATUS_COMMANDS = ("حالة نايا",)
FORGET_COMMANDS = ("حذف ذاكرة نايا", "مسح ذاكرة نايا")
SHOW_MEMORY_COMMANDS = ("ذاكرة نايا", "وش تتذكر نايا")
LEAVE_GROUP_COMMANDS = ("نايا غادري", "غادري نايا", "نايا غادري القروب", "نايا اطلعي من القروب")
LEAVE_OPEN_COMMANDS = ("فتح نايا غادري",)
LEAVE_CLOSE_COMMANDS = ("قفل نايا غادري",)
RESTART_COMMANDS = ("نايا ريستارت", "ريستارت نايا", "نايا رستارت")
# السوالف اللي تفتحها لحالها + الفعاليات التلقائية (نايا تظل ترد وتسولف)
ACTIVATION_OFF_COMMANDS = ("تعطيل تنشيط القروب", "ايقاف تنشيط القروب", "إيقاف تنشيط القروب")
ACTIVATION_ON_COMMANDS = ("تفعيل تنشيط القروب", "تشغيل تنشيط القروب")
# وين ترد على الكلام اللي لها بالمكالمة (تسمع بالصوت بكل الحالات)
CALL_REPLY_VOICE_COMMANDS = ("نايا ردي صوت", "نايا ردي بالصوت", "نايا ردي بصوتك",
                             "نايا احكي صوت", "نايا احكي بالصوت", "نايا احكي بصوتك")
CALL_REPLY_CHAT_COMMANDS = ("نايا ردي كتابة", "نايا ردي كتابه", "نايا ردي بالكتابة", "نايا ردي بالكتابه",
                            "نايا ردي بالمحادثة", "نايا ردي بالمحادثه", "نايا ردي محادثة")
CALL_REPLY_CALL_CHAT_COMMANDS = ("نايا ردي كول", "نايا ردي بالكول")
CALL_REPLY_COMMANDS = (*CALL_REPLY_VOICE_COMMANDS, *CALL_REPLY_CHAT_COMMANDS, *CALL_REPLY_CALL_CHAT_COMMANDS)
SOCIAL_COMMANDS = (*ENABLE_COMMANDS, *DISABLE_COMMANDS, *PANEL_COMMANDS, *STATUS_COMMANDS, *FORGET_COMMANDS,
                   *SHOW_MEMORY_COMMANDS, *LEAVE_GROUP_COMMANDS, *LEAVE_OPEN_COMMANDS, *LEAVE_CLOSE_COMMANDS,
                   *RESTART_COMMANDS, *CALL_REPLY_COMMANDS, *ACTIVATION_OFF_COMMANDS, *ACTIVATION_ON_COMMANDS)


def _clean(text: str | None) -> str:
    return " ".join((text or "").strip().lstrip(".").split())


class SocialCommand(BaseFilter):
    def __init__(self, commands):
        self.commands = {_clean(c) for c in commands}

    async def __call__(self, message: Message) -> bool:
        return bool(message.text) and message.chat.type in {"group", "supergroup"} \
            and _clean(message.text) in self.commands


class AddressedToNaya(BaseFilter):
    async def __call__(self, message: Message):
        action = await addressing.direct_action(message)
        return {"naya_action": action} if action else False


async def _allowed(message: Message) -> bool:
    if message.from_user and await control.can_control(message.bot, message.chat.id, message.from_user.id):
        return True
    await message.reply(panel.DENIED.format(name=config.name()))
    return False


@router.message(SocialCommand(ENABLE_COMMANDS))
async def enable_command(message: Message):
    if await _allowed(message):
        await message.reply(await control.enable(message.bot, message.chat.id, message.from_user.id))


@router.message(SocialCommand(DISABLE_COMMANDS))
async def disable_command(message: Message):
    if await _allowed(message):
        await message.reply(await control.disable(message.chat.id, message.from_user.id))


@router.message(SocialCommand(LEAVE_GROUP_COMMANDS))
async def leave_group_command(message: Message):
    """«نايا غادري»: تطلع من القروب (وتتعطل فيه). للأساسي وفوق وصاحب القروب — أو الكل لو انفتح."""
    if not message.from_user:
        return
    if not await control.may_leave_group(message.bot, message.chat.id, message.from_user.id):
        await message.reply(f"«{config.name()} غادري» للأساسي وفوق بس 😌 (صاحب القروب يقدر يفتحه للأعضاء: "
                            f"«فتح {config.name()} غادري»)")
        return
    await message.reply(await control.disable(message.chat.id, message.from_user.id))


@router.message(SocialCommand((*LEAVE_OPEN_COMMANDS, *LEAVE_CLOSE_COMMANDS)))
async def leave_lock_command(message: Message):
    """صاحب القروب (والأساسي وفوق) يفتح/يقفل «نايا غادري» للأعضاء. مقفول افتراضياً."""
    if not await _allowed(message):
        return
    opened = _clean(message.text) in {_clean(c) for c in LEAVE_OPEN_COMMANDS}
    await control.set_leave_open(message.chat.id, opened)
    name = config.name()
    await message.reply(f"🔓 تم فتح {name} غادري" if opened else f"🔒 تم قفل {name} غادري")


@router.message(SocialCommand(RESTART_COMMANDS))
async def restart_command(message: Message):
    """«نايا ريستارت»: لو علّقت أو سكتت — ترجع تشتغل بدون ما تطلع من المكالمة ولا تنسى ذاكرتها."""
    from zina.roles import ROLE_POWER, power

    if not message.from_user or not settings.is_enabled_cached(message.chat.id):
        return
    if await power(message.bot, message.chat.id, message.from_user.id) < ROLE_POWER["مالك اساسي"]:
        await message.reply(f"«{config.name()} ريستارت» للمالك الأساسي وفوق 😌")
        return
    text = await voice_call.restart_chat(message.chat.id)
    if not await service.send(message.chat.id, text, reply_to=message.message_id):
        await message.reply(f"⚠️ {config.name()} ما ردت — حسابها: {html.escape(service.REASON)}")


def call_reply_mode_of(text: str | None) -> str | None:
    """«نايا ردي كتابة» ← "chat" … None لو مو من هالأوامر."""
    clean = _clean(text)
    for commands, mode in ((CALL_REPLY_VOICE_COMMANDS, voice_call.REPLY_VOICE),
                           (CALL_REPLY_CHAT_COMMANDS, voice_call.REPLY_CHAT),
                           (CALL_REPLY_CALL_CHAT_COMMANDS, voice_call.REPLY_CALL_CHAT)):
        if clean in {_clean(c) for c in commands}:
            return mode
    return None


async def _delete_command(message: Message) -> bool:
    """يحذف رسالة الأمر قبل التنفيذ (عشان الأعضاء ما يشوفون الأمر). زينا يحذف، ولو ما قدر نايا تحذف."""
    try:
        await message.delete()
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("zeena could not delete command: %s", exc)
    try:
        if service.READY and service.CLIENT is not None:
            await service.CLIENT.delete_messages(message.chat.id, message.message_id)
            return True
    except Exception as exc:  # noqa: BLE001
        log.debug("naya could not delete command: %s", exc)
    log.info("🌸 ما قدرنا نحذف أمر «%s ردي» في %s (ناقص صلاحية حذف الرسائل)", config.name(), message.chat.id)
    return False


@router.message(SocialCommand(CALL_REPLY_COMMANDS))
async def call_reply_command(message: Message):
    """«نايا ردي صوت/كتابة/كول»: وين ترد على الكلام اللي لها بالمكالمة. للمالك الأساسي وفوق.
    رسالة الأمر تنحذف أول (قبل التنفيذ)، وما ترد بأي شي بعدها — لا تأكيد ولا رفض (الطريقة تبان بـ«حالة نايا»)."""
    from zina.roles import ROLE_POWER, power

    if not message.from_user or not settings.is_enabled_cached(message.chat.id):
        return
    mode = call_reply_mode_of(message.text)
    if mode is None:
        return
    await _delete_command(message)
    if await power(message.bot, message.chat.id, message.from_user.id) < ROLE_POWER["مالك اساسي"]:
        log.info("🎙 «نايا ردي» في %s من %s — مو مالك أساسي، تجاهلناه بصمت", message.chat.id, message.from_user.id)
        return
    await voice_call.set_reply_mode(message.chat.id, mode)
    log.info("🎙 طريقة رد نايا بالمكالمة في %s صارت: %s", message.chat.id, voice_call.REPLY_LABELS[mode])


@router.message(SocialCommand((*ACTIVATION_OFF_COMMANDS, *ACTIVATION_ON_COMMANDS)))
async def activation_command(message: Message):
    """«تعطيل/تفعيل تنشيط القروب»: توقف/ترجع السوالف اللي تفتحها لحالها والفعاليات التلقائية. نايا تظل تسولف."""
    if not await _allowed(message):
        return
    on = _clean(message.text) in {_clean(c) for c in ACTIVATION_ON_COMMANDS}
    from zina.social import initiative

    await initiative.set_activation(message.chat.id, on)
    await message.reply("✅ تم تفعيل تنشيط القروب" if on else "⛔ تم تعطيل تنشيط القروب")


@router.message(SocialCommand(PANEL_COMMANDS))
async def panel_command(message: Message):
    if await _allowed(message):
        await panel.show(message, message.chat.id, message.from_user.id, edit=False)


@router.message(SocialCommand(FORGET_COMMANDS))
async def forget_command(message: Message):
    """يمسح ذاكرة نايا لهذا القروب (محادثاتها ومواقفها وملخص القروب). الأسماء اللي قالها الأعضاء تبقى."""
    if await _allowed(message):
        await wipe_memory(message.chat.id)
        await message.reply(f"🧹 تم مسح ذاكرة {config.name()} لهذا القروب (سوالفها ومواقفها وملخص القروب).")


async def wipe_memory(chat_id: int) -> None:
    await memory.forget_chat(chat_id)
    await group_memory.forget(chat_id)
    context.forget(chat_id)


@router.message(SocialCommand(SHOW_MEMORY_COMMANDS))
async def show_memory_command(message: Message):
    """يعرض لصاحب القروب وش تتذكر نايا عن القروب (شفافية)."""
    if await _allowed(message):
        await message.reply(await memory_report(message.chat.id))


async def memory_report(chat_id: int) -> str:
    name = config.name()
    if not settings.memory_on_cached(chat_id):
        return f"🧠 ذاكرة {name} موقفة بهذا القروب (ما تجمع ولا تتذكر شي). تشغلونها من «لوحة نايا»."
    summary, _updated = await group_memory.get(chat_id)
    people = await memory.people_count(chat_id)
    lines = [f"🧠 <b>وش تتذكر {name} عن القروب</b>",
             f"• سوالفها مع {people} عضو (آخر أسبوع)",
             f"• {group_memory.status_text(chat_id)}"]
    if summary:
        lines.append("\n" + html.escape(summary))
    else:
        lines.append(f"\nالملخص يتسوى لحاله بعد ما يسولف القروب شوية (كل {group_memory.SUMMARY_EVERY // 3600} "
                     "ساعات بالكثير).")
    lines.append("\n<i>للمسح: «حذف ذاكرة نايا» — وللإيقاف: «لوحة نايا».</i>")
    return "\n".join(lines)


PROBE_COMMANDS = ("فحص الذكاء", "فحص نفيديا", "فحص nvidia")


class _ProbeCommand(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return bool(message.text) and message.from_user is not None \
            and _clean(message.text).casefold() in {c.casefold() for c in PROBE_COMMANDS}


@router.message(_ProbeCommand())
async def probe_command(message: Message):
    """للمطور الأساسي (بالخاص أو القروب): يتأكد إن مفاتيح الذكاء شغالة — NVIDIA أول."""
    if message.from_user.id not in OWNER_IDS:
        await message.reply("هذا الأمر للمطور الأساسي بس.")
        return
    wait = await message.reply("🔎 جاري فحص مفاتيح الذكاء والصوت ... (ممكن ياخذ دقيقة)")
    try:
        lines = await ai.probe()
    except Exception as exc:  # noqa: BLE001
        log.exception("فحص الذكاء")
        lines = [f"❌ صار خطأ بالفحص: {exc.__class__.__name__}"]
    try:
        from zina.social import tts

        lines += ["", *await tts.probe_voice()]
    except Exception as exc:  # noqa: BLE001
        log.exception("فحص الصوت")
        lines += ["", f"❌ صار خطأ بفحص الصوت: {exc.__class__.__name__}"]
    text = "🧠 <b>فحص ذكاء نايا</b>\n" + "\n".join(html.escape(line) for line in lines)
    if ai.pool().nvidia_leads_calls():
        text += "\n\n🎙 مخ المكالمة: NVIDIA أول ← Gemini\n🎤 البصمات والكتابة: Gemini أول"
    try:
        await wait.edit_text(text)
    except Exception:  # noqa: BLE001
        await message.reply(text)


@router.message(SocialCommand(STATUS_COMMANDS))
async def status_command(message: Message):
    await message.reply(await status_text(message.chat.id))


async def status_text(chat_id: int) -> str:
    """نص «حالة نايا» (يستخدمه الأمر وزر «📊 حالة نايا» بلوحة الأوامر)."""
    group = await settings.get(chat_id)
    name = config.name()
    extra = ""
    if group.enabled:
        try:
            lines = [await initiative.status_line(chat_id, group), await panel.memory_line(chat_id, group)]
            extra = "\n" + html.escape("\n".join(lines)).replace("• ", "")
        except Exception:  # noqa: BLE001
            extra = ""
    return (
        f"🌸 {name}: {'✅ مفعّلة' if group.enabled else '❌ معطّلة'} بهذا القروب\n"
        f"حسابها: {html.escape(service.status_line())}\n"
        f"ذكاؤها: {html.escape(ai.status_line())}{extra}"
        f"\n{html.escape(_voice_status())}"
        f"\n{html.escape(await _call_status(chat_id))}"
    )


async def _call_status(chat_id: int) -> str:
    """سطر المكالمة لهالقروب: وين ترد + مراقبة السب + هل هي داخل الحين."""
    try:
        mode = await voice_call.reply_mode(chat_id)
        guard = "✅ مفعّلة" if voice_call.guard_on(chat_id) else "❌ موقفة"
        inside = "داخل المكالمة الحين" if chat_id in voice_call.SESSIONS else "مو بالمكالمة الحين"
        return f"📞 بالمكالمة: ترد {voice_call.REPLY_LABELS[mode]} · مراقبة السب {guard} · {inside}"
    except Exception:  # noqa: BLE001
        return "📞 المكالمة: غير معروف"


def _voice_status() -> str:
    try:
        return "🎙 " + voice.status_line()
    except Exception:  # noqa: BLE001
        return "🎙 الصوت: غير معروف"


# ═══════════ «صوت+ الكلام»: تقول نفس الكلام بصوتها حرفياً (بدون ذكاء وبدون تغيير) ═══════════
# «صوت+ ...» (بدون اسمها لازم +) — أو «نايا صوت ...» (مع اسمها، + اختياري). «نايا صوتك حلو» مو أمر.
_SAY = re.compile(r"^\.?\s*(?:(?:يا\s*)?نايا\s*[،,:]?\s*صوت(?:\s*\+|(?=[\s،,:]|$))|صوت\s*\+)[\s،,:]*(.*)$",
                  re.DOTALL)
SAY_GAP_SECONDS = 15.0                 # نفس العضو: مرة كل 15 ثانية
_SAY_LAST: dict[tuple[int, int], float] = {}


def say_text(text: str | None) -> str | None:
    """«صوت+ هلا والله» / «نايا صوت هلا والله» ← «هلا والله». None لو مو هالأمر."""
    match = _SAY.match((text or "").strip())
    return " ".join(match.group(1).split()) if match else None


def say_limit() -> int:
    from zina.social import tts

    return tts.GROQ_MAX_CHARS * tts.GROQ_MAX_PARTS     # أطول كلام ينقال كامل (حتى لو الصوت الاحتياطي اشتغل)


class SayCommand(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return (message.chat.type in {"group", "supergroup"} and say_text(message.text) is not None
                and settings.is_enabled_cached(message.chat.id) and voice.enabled())


@router.message(SayCommand())
async def say_command(message: Message):
    """«صوت+ الكلام» (أو «نايا صوت+ الكلام»، أو «صوت+» بالرد على رسالة): بصمة بصوتها تقول الكلام نفسه
    بالضبط — بدون ذكاء ولا رفض.
    الشي الوحيد اللي ما تقوله: السب."""
    from zina.music.call_chat_guard import contains_insult
    from zina.social import tts

    chat_id, user_id = message.chat.id, getattr(message.from_user, "id", 0)
    text = say_text(message.text) or ""
    reply = getattr(message, "reply_to_message", None)
    if not text and reply is not None:                       # «صوت+» بالرد على رسالة ← تقول الرسالة نفسها
        text = " ".join((getattr(reply, "text", None) or getattr(reply, "caption", None) or "").split())
    spoken = tts.speakable(text)
    if not spoken:
        await service.send(chat_id, "اكتب الكلام بعد «نايا صوت» أو «صوت+» 🙄 مثل: نايا صوت هلا والله بالجميع", reply_to=message.message_id)
        return
    if len(spoken) > say_limit():
        await service.send(chat_id, f"طويل مرة 🥱 بالكثير {say_limit()} حرف.", reply_to=message.message_id)
        return
    if contains_insult(text):
        await service.send(chat_id, "ما أقول سب بصوتي 😒", reply_to=message.message_id)
        return
    now = time.monotonic()
    if now - _SAY_LAST.get((chat_id, user_id), float("-inf")) < SAY_GAP_SECONDS:
        return
    _SAY_LAST[(chat_id, user_id)] = now
    await service.typing(chat_id, "record")                     # «نايا تسجل صوت...»
    sent = await voice.send_voice_reply(chat_id, spoken, reply_to=message.message_id, calm=True)  # هادي وبالهداوة
    if not sent:
        await service.send(chat_id, tts.quota_message() or "ما قدرت أسجل الحين 😑 جرب بعد شوي.",
                           reply_to=message.message_id)


@router.message(AddressedToNaya())
async def addressed(message: Message, naya_action: str = "reply"):
    """الكلام الموجّه لنايا: ترد بالذكاء بالخلفية (وزينا ما يرد عليه).

    المرحلة 6: «نايا تعالي المكالمة / اطلعي من المكالمة» ← أوامر المكالمة،
    و«نايا قولي بصوتك ...» ← ترد ببصمة بدل الكتابة.
    R70: سالفة شغالة ومش واضح يكلمها ← «تكلمني؟/من قصدك؟»، و«ايوه» تكمل، و«لا» ← «اهااا طيب/طيب».
    """
    if naya_action != "reply":
        from zina.social import conversation

        await conversation.act(message, naya_action)
        return
    if voice.enabled():
        try:
            if await voice_call.handle_command(message):
                return
        except Exception:  # noqa: BLE001
            log.exception("🎙 أمر مكالمة نايا فشل")
        if voice.wants_voice(message.text):
            talk.spawn_reply(message, voice="note")
            return
    talk.spawn_reply(message)
