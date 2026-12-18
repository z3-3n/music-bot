import asyncio
import html
import logging
import os
import random
import re
import time

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.types import Message

from zina.ai_memory import (
    CONCISE_MAX_TOKENS,
    DETAILED_MAX_TOKENS,
    limit_concise_answer,
    requests_detailed_answer,
)
from zina.ai_memory import MAX_HISTORY_MESSAGES as AI_HISTORY_LIMIT
from zina.ai_memory import WEEK_SECONDS as AI_MEMORY_SECONDS
from zina.ai_memory import build_messages as _ai_messages
from zina.db import _connect, all_rows, execute, one
from zina.gender import gender_note
from zina.group_controls import is_feature_enabled
from zina.member_names import linked_member_names
from zina import ai_pool
from zina.roles import BASIC_POWER, GLOBAL_DEVELOPER_POWER, power

router = Router()
logger = logging.getLogger(__name__)
AI_TOGGLE_PATTERN = re.compile(
    r"^\.(تشغيل الذكاء(?: الاصطناعي)?|(?:إيقاف|ايقاف) الذكاء(?: الاصطناعي)?)( لل[كک]ل| للجميع)?$"
)
# كل مفاتيح Groq + النماذج الاحتياطية (zina/ai_pool.py). تفكير «low» = رد أسرع.
_ai = ai_pool.client(timeout=20.0, reasoning="low")
_ai_model = os.getenv("AI_MODEL", "openai/gpt-oss-20b")

@router.message(F.text.regexp(AI_TOGGLE_PATTERN))
async def ai_toggle(m: Message):
    command = m.text.strip()
    enabled = int(command.startswith(".تشغيل"))
    is_global = bool(re.search(r" لل[كک]ل$| للجميع$", command))
    if m.chat.type == "private" and not is_global:
        await m.reply("إعداد الذكاء لهذه المجموعة متاح من داخل المجموعة.")
        return
    user_power = await power(m.bot, m.chat.id, m.from_user.id) if m.from_user else 0
    if is_global:
        if user_power < GLOBAL_DEVELOPER_POWER:
            await m.reply("تشغيل الذكاء لجميع المجموعات للمطورين فقط.")
            return
    elif user_power < BASIC_POWER:
        await m.reply("تشغيل الذكاء لهذه المجموعة لمالك المجموعة والأساسي وما فوق.")
        return
    target_chat = 0 if is_global else m.chat.id
    await execute(
        "INSERT INTO ai_settings(chat_id,enabled) VALUES(?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled",
        (target_chat, enabled),
    )
    scope = "جميع المجموعات" if is_global else "هذه المجموعة"
    await m.reply(f"تم {'تشغيل' if enabled else 'إيقاف'} الذكاء الاصطناعي في {scope}.")


AI_QUESTION_PATTERN = re.compile(r"^\.?سؤال(?:\+|\s+)\s*(.+)$", re.DOTALL)
ZINA_CALL_PATTERN = re.compile(r"(?<!\w)(?:يا\s+)?زينا(?!\w)")
AFFECTION_TRIGGER_PATTERN = re.compile(r"(?:تحب(?:يني|ني)|احبك|أحبك|تشتاقي|تغاري)", re.IGNORECASE)
COMPANION_MEMORY_SECONDS = 24 * 60 * 60
COMPANION_HISTORY_MESSAGES = 16
_companion_locks: dict[tuple[int, int], asyncio.Lock] = {}


async def _ai_is_enabled(chat_id: int) -> bool:
    row = await one(
        "SELECT enabled FROM ai_settings WHERE chat_id IN (?,0) "
        "ORDER BY CASE WHEN chat_id=? THEN 0 ELSE 1 END LIMIT 1",
        (chat_id, chat_id),
    )
    return bool(row[0]) if row else True


async def _ai_history(chat_id: int, user_id: int):
    cutoff = time.time() - AI_MEMORY_SECONDS
    async with _connect() as db:
        await db.execute(
            "DELETE FROM ai_messages WHERE chat_id=? AND user_id=? AND created_at<?",
            (chat_id, user_id, cutoff),
        )
        await db.commit()
        cursor = await db.execute(
            "SELECT role,content FROM ai_messages WHERE chat_id=? AND user_id=? "
            "AND created_at>=? ORDER BY id DESC LIMIT ?",
            (chat_id, user_id, cutoff, AI_HISTORY_LIMIT),
        )
        rows = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT content FROM ai_messages WHERE chat_id=? AND user_id=? "
            "AND role='user' AND created_at>=? ORDER BY id ASC LIMIT 1",
            (chat_id, user_id, cutoff),
        )
        first = await cursor.fetchone()
    history = [{"role": role, "content": content} for role, content in reversed(rows)]
    return history, (first[0] if first else None)


async def _save_ai_turn(chat_id: int, user_id: int, prompt: str, answer: str):
    now = time.time()
    async with _connect() as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.executemany(
            "INSERT INTO ai_messages(chat_id,user_id,role,content,created_at) VALUES(?,?,?,?,?)",
            [
                (chat_id, user_id, "user", prompt, now),
                (chat_id, user_id, "assistant", answer, now + 0.000001),
            ],
        )
        await db.commit()


async def _answer_with_ai(m: Message, prompt: str):
    if not m.from_user or m.from_user.is_bot:
        return
    if not _ai:
        await m.reply("الذكاء الاصطناعي غير مربوط بعد. أضف GROQ_API_KEY في متغيرات السيرفر.")
        return
    if not await _ai_is_enabled(m.chat.id):
        await m.reply("الذكاء متوقف حالياً.")
        return
    history, first_question = await _ai_history(m.chat.id, m.from_user.id)
    detailed = requests_detailed_answer(prompt)
    try:
        ai_messages = _ai_messages(history, first_question, prompt)
        note = await gender_note(m.from_user)
        if note:
            ai_messages.insert(1, {"role": "system", "content": note})
        res = await _ai.chat.completions.create(
            model=_ai_model,
            messages=ai_messages,
            max_tokens=DETAILED_MAX_TOKENS if detailed else CONCISE_MAX_TOKENS,
            temperature=0.55,
        )
        answer = (res.choices[0].message.content or "لم أتمكن من صياغة رد.").strip()
        if not detailed:
            answer = limit_concise_answer(answer)
        await _save_ai_turn(m.chat.id, m.from_user.id, prompt, answer)
        await m.reply(html.escape(answer[:3900]))
    except Exception:
        logger.exception("AI conversation request failed")
        await m.reply("تعذر الاتصال بخدمة الذكاء حالياً. حاول مرة أخرى بعد قليل.")


@router.message(F.text.regexp(AI_QUESTION_PATTERN))
async def ai_question(m: Message):
    match = AI_QUESTION_PATTERN.fullmatch(m.text.strip())
    prompt = match.group(1).strip() if match else ""
    if prompt:
        await _answer_with_ai(m, prompt)


async def _companion_history(chat_id: int, user_id: int):
    cutoff = time.time() - COMPANION_MEMORY_SECONDS
    await execute(
        "DELETE FROM ai_chat_messages WHERE chat_id=? AND user_id=? AND created_at<?",
        (chat_id, user_id, cutoff),
    )
    rows = await all_rows(
        "SELECT role,content FROM ai_chat_messages WHERE chat_id=? AND user_id=? "
        "AND created_at>=? ORDER BY id DESC LIMIT ?",
        (chat_id, user_id, cutoff, COMPANION_HISTORY_MESSAGES),
    )
    return [{"role": role, "content": content} for role, content in reversed(rows)]


async def _save_companion_turn(chat_id: int, user_id: int, prompt: str, answer: str):
    now = time.time()
    async with _connect() as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "INSERT INTO ai_chat_messages(chat_id,user_id,role,content,created_at) "
            "VALUES(?,?,'user',?,?)",
            (chat_id, user_id, prompt, now),
        )
        await db.execute(
            "INSERT INTO ai_chat_messages(chat_id,user_id,role,content,created_at) "
            "VALUES(?,?,'assistant',?,?)",
            (chat_id, user_id, answer, now + 0.000001),
        )
        await db.commit()


def _is_reply_to_zeena(message: Message) -> bool:
    reply = message.reply_to_message
    return bool(
        reply
        and reply.from_user
        and reply.from_user.is_bot
        and reply.from_user.id == message.bot.id
    )


class AICompanionFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if (
            not message.from_user
            or message.from_user.is_bot
            or not message.text
            or message.chat.type not in {"private", "group", "supergroup", "channel"}
        ):
            return False
        text = message.text.strip()
        if text.startswith((".", "/", "!")):
            return False
        if not (ZINA_CALL_PATTERN.search(text) or _is_reply_to_zeena(message)):
            return False
        # المرحلة 1: بالقروبات الردود الثابتة تتبع «الردود العامة» (مقفلة افتراضياً)
        if message.chat.type != "private" and not await is_feature_enabled(message.chat.id, "group_replies"):
            return False
        # زينا ما يسولف بالذكاء: يرد بس بالردود الثابتة (السوالف للشخصية «نايا»).
        from zina.fixed_replies import is_name_only, match_index

        return match_index(text) is not None or is_name_only(text)


async def _answer_companion_ai(message: Message, prompt: str, *, announce_disabled=False):
    if not message.from_user or message.from_user.is_bot:
        return
    if not _ai:
        logger.warning("AI reply skipped: GROQ_API_KEY is not configured")
        if announce_disabled:
            await message.reply("الذكاء الاصطناعي غير مربوط بعد. أضف GROQ_API_KEY في متغيرات الاستضافة.")
        return
    if not await _ai_is_enabled(message.chat.id):
        if announce_disabled:
            await message.reply("الذكاء الاصطناعي متوقف في هذه المجموعة حالياً.")
        return

    key = (message.chat.id, message.from_user.id)
    lock = _companion_locks.setdefault(key, asyncio.Lock())
    async with lock:
        history = await _companion_history(*key)
        if AFFECTION_TRIGGER_PATTERN.search(prompt):
            style = random.choice((
                "ردّي بحنان ودلال لطيف وعبارات صنعانية ودودة.",
                "ردّي بزبج/قصف صنعاني خفيف ومضحك من دون تجريح أو إهانة.",
            ))
        else:
            style = "اختاري النبرة المناسبة لموضوع الرسالة؛ كوني ودودة، خفيفة الظل، ومفيدة عند السؤال."
        system = (
            "أنت زينا، شخصية بوت مؤنثة تتحدث مع أعضاء المجموعة بالعربية باللهجة الصنعانية اليمنية. "
            "استخدمي صيغة المؤنث عندما تتكلمين عن نفسك، واجعلي الرد طبيعياً ومفيداً ومختصراً جداً. "
            "أجيبي على الكلام العام والأسئلة اليومية مثل كيف الحال وكيف تم إنجاز العمل، ولا تتجاهلي الرسالة لمجرد أنها ليست سؤالاً رسمياً. "
            "اجعلي كل رد سطرين كحد أقصى، وتجنبي المقدمات والتكرار. "
            "واكبي سياق هذا العضو فقط ولا تخلطيه مع سياق أعضاء آخرين. "
            "أنت بوت ولست إنسانة حقيقية؛ لا تدّعي حياة أو مشاعر بشرية حقيقية. "
            "لا تستخدمي محتوى جنسياً أو شتائم جارحة أو تنمراً. " + style
        )
        note = await gender_note(message.from_user)
        if note:
            system += " " + note
        messages = [
            {"role": "system", "content": system},
            *history,
            {"role": "user", "content": prompt.strip()[:3000]},
        ]
        try:
            response = await _ai.chat.completions.create(
                model=_ai_model,
                messages=messages,
                max_tokens=CONCISE_MAX_TOKENS,
                temperature=0.8,
            )
            answer = (response.choices[0].message.content or "").strip()
            if not answer:
                if announce_disabled:
                    await message.reply("عاد ما عرفت ايش أقول 😅 جرب كلام ثاني.")
                return
            answer = limit_concise_answer(answer, max_lines=2)
            await _save_companion_turn(*key, prompt.strip()[:3000], answer)
            await message.reply(html.escape(answer[:3500]))
        except Exception:
            logger.exception("General AI reply failed for chat %s and user %s", *key)
            if announce_disabled:
                await message.reply("ما قدرت أرد عليك بالذكاء الآن، جرب بعد شوي.")


async def _send_fixed_reply(message: Message, text: str) -> bool:
    from zina.fixed_replies import pick_reply

    answer = pick_reply(message.chat.id, message.from_user.id, text)
    if not answer:
        return False
    await message.reply(answer)
    return True


async def answer_general_ai(message: Message, prompt: str):
    """«الردود العامة»: ردود ثابتة إذا بداية الرسالة سلام/صباح الخير...؛ بدون ذكاء.

    (الاسم القديم باقي لأن الراوتر العام يناديه. سؤال+ والألعاب لها طريقها الخاص.)
    """
    if (
        message.chat.type not in {"group", "supergroup", "channel"}
        or not message.from_user
        or message.from_user.is_bot
        or not prompt.strip()
        or prompt.lstrip().startswith((".", "/", "!"))
        or not await is_feature_enabled(message.chat.id, "group_replies")
    ):
        return
    await _send_fixed_reply(message, prompt)


@router.message(AICompanionFilter())
async def ai_companion_reply(message: Message):
    """«زينا + سلام» أو الرد على رسالة زينا: رد ثابت فقط."""
    await _send_fixed_reply(message, message.text.strip())


class AIFollowupFilter(BaseFilter):
    async def __call__(self, m: Message) -> bool:
        if not m.from_user or m.from_user.is_bot or not m.text:
            return False
        text = m.text.strip()
        if text.startswith((".", "/", "!", "سؤال+", "سؤال ")):
            return False
        # متابعة «سؤال+» بس لما يرد العضو على جواب ذكاء من زينا نفسه.
        # (قبل: أي رسالة فيها «؟» أو تبدأ بـ«ايش/كيف...» خلال أسبوع كانت تروح للذكاء — وزينا ما يسولف بالذكاء.)
        is_reply_to_zeena = bool(
            m.reply_to_message
            and m.reply_to_message.from_user
            and m.reply_to_message.from_user.is_bot
            and m.reply_to_message.from_user.id == m.bot.id
        )
        replied = ((m.reply_to_message.text or "").strip() if is_reply_to_zeena else "")
        if not replied:
            return False
        exists = await one(
            "SELECT 1 FROM ai_messages WHERE chat_id=? AND user_id=? AND role='assistant' AND created_at>=? "
            "AND substr(content,1,3900)=? LIMIT 1",
            (m.chat.id, m.from_user.id, time.time() - AI_MEMORY_SECONDS, replied[:3900]),
        )
        return bool(exists)


@router.message(AIFollowupFilter())
async def ai_conversation_followup(m: Message):
    await _answer_with_ai(m, m.text.strip())

@router.message(F.text == ".نكتة")
async def joke(m: Message):
    jokes = [
        "واحد اشترى ساعة ذكية… صارت هي تسأله: وينك؟ تأخرت!",
        "واحد كسول راح يشتري سرير… قال للبائع: وصّله وأنا نايم.",
        "مدرس سأل طالب: أين تقع الصين؟ قال: في الكتاب يا أستاذ.",
        "واحد فتح كتاب تطوير الذات… نام من كثرة التطوير.",
        "واحد سأل صاحبه: كيف ذاكرتك؟ قال: ممتازة… بس نسيت وين حطيتها.",
        "كمبيوتر دخل اختبار… طلع عنده ذاكرة قوية بس تركيزه معلّق.",
        "واحد قال لصاحبه: أنا سريع في الحساب… قال له: كم 7×8؟ قال: بسرعة ولا بدقة؟",
        "واحد اشترى قاموس… قال للبائع: فيه كلمات تشجيعية؟",
        "طالب قال للمدرس: ذاكرت الدرس مرتين… مرة في المنام ومرة وأنا أحاول أنام.",
        "واحد قرر ينظم وقته… ضاع الوقت وهو ينظم."
    ]
    await m.reply(random.choice(jokes))


@router.message(F.text == ".حقيقة")
async def fact(m: Message):
    facts = [
        "الأخطبوط لديه ثلاثة قلوب.",
        "ضوء الشمس يصل إلى الأرض في نحو 8 دقائق و20 ثانية.",
        "يملك الزرافة سبع فقرات في رقبتها، مثل الإنسان.",
        "قلب الحوت الأزرق من أكبر القلوب في عالم الحيوان.",
        "النحل يتواصل مع أفراد خليته بحركات تشبه الرقص.",
        "كوكب الزهرة يدور حول نفسه في اتجاه معاكس لمعظم الكواكب.",
        "الأخطبوط يستطيع تغيير لون جلده للمساعدة على التمويه.",
        "الماء يتمدد عندما يتجمد، لذلك تقل كثافته ويطفو الجليد.",
        "يوجد في جسم الإنسان عظام أكثر عند الولادة مقارنة بمرحلة البلوغ.",
        "اللغة العربية تُكتب من اليمين إلى اليسار."
    ]
    await m.reply("💡 " + random.choice(facts))


@router.message(F.text == ".تحدي")
async def challenge(m: Message):
    prompts = [
        "اذكر ثلاثة أشياء تبدأ بحرف الميم خلال 15 ثانية!",
        "اكتب اسم مدينة من خمسة أحرف!",
        "اذكر ثلاث فواكه دون تكرار!",
        "اكتب خمس كلمات تبدأ بالحرف نفسه خلال 20 ثانية!",
        "اذكر أربعة حيوانات تعيش في الماء!",
        "اكتب جملة مفيدة تحتوي على ثلاث كلمات تبدأ بحرف الباء!",
        "اذكر ثلاثة أشياء نستخدمها يومياً ولا تعمل بالكهرباء!",
        "كوّن كلمة من الحروف: س، ي، ا، ر، ة!",
        "اذكر عاصمتين عربيتين خلال 15 ثانية!",
        "اكتب ضد كلمة (هادئ) ومرادف كلمة (سعيد)!"
    ]
    await m.reply("🎯 تحدي زينا\n" + random.choice(prompts))


@router.message(F.text == ".نقاطي")
async def mypoints(m: Message):
    if m.chat.type == "private" or not m.from_user:
        return
    row=await one("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (m.from_user.id,))
    await m.reply(f"⭐ رصيد نقاطك العالمي: {row[0] if row else 0}")

@router.message(F.text == ".سمعتي")
async def reputation(m: Message):
    if m.chat.type == "private" or not m.from_user:
        return
    row=await one("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (m.from_user.id,))
    await m.reply(f"🌟 سمعتك وتفاعلك العالمي: {row[0] if row else 0} نقطة")

@router.message(F.text == ".المتصدرين")
async def leaderboard(m: Message):
    if m.chat.type == "private":
        return
    rows=await all_rows("SELECT user_id,points FROM points WHERE chat_id=0 ORDER BY points DESC,user_id LIMIT 10")
    if not rows:
        await m.reply("لا توجد نقاط مسجلة بعد.")
        return
    names = await linked_member_names([user_id for user_id, _points in rows])
    await m.reply("🏆 <b>المتصدرون عالمياً</b>\n"+"\n".join(f"{i}. {names[u]} — {p}" for i,(u,p) in enumerate(rows,1)))

# أمر «موسيقى» صار في zina/music (تشغيل حقيقي بالمكالمات الصوتية).
