import os, html, random, asyncio, logging, re, time
from datetime import datetime, timedelta, timezone
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, PollAnswer, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from groq import AsyncGroq
from zina.db import execute, one, all_rows, ensure_group
from zina.config import OWNER_IDS
from zina.roles import power, BASIC_POWER, GLOBAL_DEVELOPER_POWER
from zina.command_locks import CommandLockMiddleware

router = Router()
router.message.middleware(CommandLockMiddleware())
AI_TOGGLE_PATTERN = re.compile(r"^\.(تشغيل الذكاء|ايقاف الذكاء)( لل[كک]ل| للجميع)?$")
_ai_key = os.getenv("GROQ_API_KEY", "").strip()
_ai = AsyncGroq(api_key=_ai_key) if _ai_key else None
_ai_model = os.getenv("AI_MODEL", "openai/gpt-oss-20b")
_games = {}


def parse_poll_payload(payload: str):
    parts = [part.strip() for part in payload.split("|")]
    if len(parts) < 3 or not parts[0]:
        raise ValueError("أدخل السؤال وخيارين على الأقل.")
    options = [option for option in parts[1:11] if option]
    if not 2 <= len(options) <= 10:
        raise ValueError("يجب إدخال خيارين على الأقل، وبحد أقصى 10 خيارات غير فارغة.")
    return parts[0], options

def admin(m):
    return m.from_user and m.from_user.id in OWNER_IDS

async def can_admin(m):
    # رتبة المدير وما فوقها تستطيع فتح لوحة التحكم، مثل بقية أوامر الإدارة.
    return bool(m.from_user and (m.from_user.id in OWNER_IDS or await power(m.bot,m.chat.id,m.from_user.id) >= 300))

@router.message(Command("panel"))
async def panel(m: Message):
    if m.chat.type == "private":
        await m.answer("لوحة زينا النصية: أضفني إلى مجموعة ثم استخدم /settings.")
        return
    if not await can_admin(m):
        await m.answer("لوحة التحكم للمخولين فقط.")
        return
    cfg = await one("SELECT welcome,antiflood,anti_links FROM groups_cfg WHERE chat_id=?", (m.chat.id,))
    await m.answer("🖤 <b>لوحة زينا</b>\n"
      f"الترحيب: {'🟢' if cfg and cfg[0] else '🔴'}\n"
      f"مكافحة الإغراق: {'🟢' if cfg and cfg[1] else '🔴'}\n"
      f"منع الروابط: {'🟢' if cfg and cfg[2] else '🔴'}\n"
      "استخدم /settings لعرض إعدادات المجموعة.")

@router.message(Command("stats"))
async def stats(m: Message):
    if m.chat.type == "private":
        await m.answer("هذا الأمر يعمل داخل المجموعات.")
        return
    row = await one("SELECT COUNT(*), COALESCE(SUM(messages),0) FROM stats WHERE chat_id=?", (m.chat.id,))
    points = await one("SELECT COALESCE(SUM(points),0) FROM points WHERE chat_id=?", (m.chat.id,))
    await m.answer(f"📊 <b>إحصائيات المجموعة</b>\nالأعضاء المتفاعلون: {row[0]}\nالرسائل المسجلة: {row[1]}\nالنقاط الممنوحة: {points[0]}")

@router.message(F.text.regexp(AI_TOGGLE_PATTERN))
async def ai_toggle(m: Message):
    command = m.text.strip()
    enabled = int(command.startswith(".تشغيل"))
    is_global = bool(re.search(r" لل[كک]ل$| للجميع$", command))
    user_power = await power(m.bot, m.chat.id, m.from_user.id) if m.from_user else 0
    if is_global:
        if user_power < GLOBAL_DEVELOPER_POWER:
            await m.reply("تشغيل الذكاء لجميع المجموعات للمطورين فقط.")
            return
    elif user_power < BASIC_POWER:
        await m.reply("تشغيل الذكاء لهذه المجموعة لمالك المجموعة والأساسي وما فوق.")
        return
    target_chat = 0 if is_global else m.chat.id
    if is_global:
        await execute("DELETE FROM ai_settings WHERE chat_id != 0")
    await execute(
        "INSERT INTO ai_settings(chat_id,enabled) VALUES(?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET enabled=excluded.enabled",
        (target_chat, enabled),
    )
    scope = "جميع المجموعات" if is_global else "هذه المجموعة"
    await m.reply(f"تم {'تشغيل' if enabled else 'إيقاف'} الذكاء الاصطناعي في {scope}.")


@router.message(F.text.startswith(".سؤال "))
async def ai_question(m: Message):
    if not m.from_user or m.from_user.is_bot:
        return
    if not _ai:
        await m.reply("الذكاء الاصطناعي غير مربوط بعد. أضف GROQ_API_KEY في متغيرات السيرفر.")
        return
    group_setting = await one("SELECT enabled FROM ai_settings WHERE chat_id=?", (m.chat.id,))
    global_setting = await one("SELECT enabled FROM ai_settings WHERE chat_id=0")
    ai_enabled = group_setting[0] if group_setting else (global_setting[0] if global_setting else 1)
    if not ai_enabled:
        await m.reply("الذكاء متوقف حالياً.")
        return
    prompt=m.text[7:].strip()
    if not prompt: return
    try:
        res=await _ai.chat.completions.create(model=_ai_model, messages=[
          {"role":"system","content":"أنت زينا، مساعد عربي ودود باللهجة اليمنية الخفيفة. أجب بدقة وباختصار ولا تخترع معلومات."},
          {"role":"user","content":prompt}], max_tokens=500, temperature=0.6)
        await m.reply(html.escape(res.choices[0].message.content or "لم أتمكن من صياغة رد."))
    except Exception:
        logging.exception("AI request failed")
        await m.reply("تعذر الاتصال بخدمة الذكاء حالياً.")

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


@router.message(F.text == ".لغز")
async def riddle(m: Message):
    riddles=[("ما الشيء الذي كلما أخذت منه كبر؟","الحفرة"),("له أوراق وليس نباتاً، وله جلد وليس حيواناً؟","الكتاب"),("ما الذي يمشي بلا أرجل؟","الوقت")]
    q,a=random.choice(riddles)
    _games[m.chat.id]=(a, m.from_user.id, time.monotonic() + 180)
    await m.reply("🧩 "+q+"\nأرسل إجابتك!")
    
@router.message(F.text == ".نقاطي")
async def mypoints(m: Message):
    if m.chat.type=="private": return
    row=await one("SELECT points FROM points WHERE chat_id=? AND user_id=?", (m.chat.id,m.from_user.id))
    await m.reply(f"⭐ رصيد نقاطك: {row[0] if row else 0}")

@router.message(F.text == ".سمعتي")
async def reputation(m: Message):
    if m.chat.type=="private": return
    row=await one("SELECT points FROM points WHERE chat_id=? AND user_id=?", (m.chat.id,m.from_user.id))
    await m.reply(f"🌟 سمعتك وتفاعلك: {row[0] if row else 0} نقطة")

@router.message(F.text == ".المتصدرين")
async def leaderboard(m: Message):
    if m.chat.type=="private": return
    rows=await all_rows("SELECT user_id,points FROM points WHERE chat_id=? ORDER BY points DESC LIMIT 10",(m.chat.id,))
    if not rows:
        await m.reply("لا توجد نقاط مسجلة بعد."); return
    await m.reply("🏆 <b>لوحة المتصدرين</b>\n"+"\n".join(f"{i}. <code>{u}</code> — {p}" for i,(u,p) in enumerate(rows,1)))

@router.message(F.text.startswith(".تصويت "))
async def poll(m: Message):
    if m.chat.type=="private":
        await m.reply("التصويت متاح داخل المجموعة."); return
    try:
        question, options = parse_poll_payload(m.text[8:])
    except ValueError as error:
        await m.reply(f"{error}\nالصيغة: .تصويت السؤال | خيار 1 | خيار 2")
        return
    await m.bot.send_poll(m.chat.id, question, options, is_anonymous=False)

@router.message(F.text, lambda m: m.chat.id in _games and not (m.text or "").strip().startswith((".", "/")))
async def game_answer(m: Message):
    game = _games.get(m.chat.id)
    if not game or not m.from_user or m.from_user.is_bot:
        return
    await execute(
        "INSERT INTO stats(chat_id,user_id,messages) VALUES(?,?,1) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET messages=messages+1",
        (m.chat.id, m.from_user.id),
    )
    await execute(
        "INSERT INTO points(chat_id,user_id,points) VALUES(?,?,1) "
        "ON CONFLICT(chat_id,user_id) DO UPDATE SET points=points+1",
        (m.chat.id, m.from_user.id),
    )
    answer, asker_id, expires_at = game
    if time.monotonic() >= expires_at:
        _games.pop(m.chat.id, None)
        await m.reply("انتهى وقت اللغز. أرسل .لغز لبدء لغز جديد.")
        return
    if m.from_user.id == asker_id:
        await m.reply("خلّ شخصاً آخر يجاوب 😄")
        return
    if (m.text or "").strip().casefold() == answer.casefold():
        _games.pop(m.chat.id, None)
        await execute(
            "INSERT INTO points(chat_id,user_id,points) VALUES(?,?,5) "
            "ON CONFLICT(chat_id,user_id) DO UPDATE SET points=points+5",
            (m.chat.id, m.from_user.id),
        )
        await m.reply("🎉 إجابة صحيحة! حصلت على 5 نقاط.")
    else:
        await m.reply("ليست الإجابة الصحيحة، حاول مرة أخرى.")

@router.message(F.text.startswith(".موسيقى "))
async def music(m: Message):
    query=m.text[8:].strip()
    if not query: return
    await m.reply("🎵 للبحث عن المقطع: "+html.escape(query)+"\nتشغيل الصوت مباشرة داخل مكالمة المجموعة غير مدعوم عبر Telegram Bot API؛ يحتاج خادماً صوتياً منفصلاً وحساباً/مكتبة MTProto.")
