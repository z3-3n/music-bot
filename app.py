#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
بوت تلجرام موسيقي مطور (Pyrogram + PyTgCalls + yt-dlp)
================================================================
الميزات:
  - تشغيل من يوتيوب (yt-dlp) داخل المكالمة الصوتية عبر PyTgCalls (GroupCallFactory).
  - أزرار تحت رسالة التشغيل: تشغيل/إيقاف مؤقت، تخطي، إيقاف، إعادة، +10، -10،
    تكرار (3 حالات)، عشوائي، قائمة الانتظار، ومفضلة ❤️.
  - مفضلة لكل عضو في favorites.json.
  - تشغيل بالرد على رسالة صوت/أغنية.
  - بحث: "يوت + تلميح" (مع تخمين Groq) و"بحث + كلمة" (5 أزرار).
  - حماية المجموعات من الشتم (تنبيه/ميوت/طرد + تسجيل).
  - لا يوجد أي توكن حقيقي؛ كل المفاتيح من متغيرات البيئة فقط.

متغيرات البيئة المطلوبة:
  BOT_TOKEN, API_ID, API_HASH, GROQ_API_KEY, SESSION_STRING
  (LOG_CHAT_ID اختياري لتسجيل المخالفات)
"""

import os
import re
import json
import time
import random
import asyncio
import subprocess
import tempfile
import logging
from datetime import datetime, timedelta

from pyrogram import Client, filters
from pyrogram.types import (
    InlineKeyboardButton as IB,
    InlineKeyboardMarkup as IKM,
    ChatPermissions,
)
import yt_dlp
from dotenv import load_dotenv

try:
    from pytgcalls import GroupCallFactory
except Exception as e:  # pragma: no cover
    logging.warning("تعذر استيراد pytgcalls: %s", e)
    GroupCallFactory = None

try:
    from pytgcalls import idle
except Exception:  # pragma: no cover
    async def idle():
        while True:
            await asyncio.sleep(3600)

# محاولة استيراد Groq (اختياري)
try:
    from groq import Groq
except Exception:
    Groq = None

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tg-music-bot")

# ======================================================================
# الإعدادات / Config
# ======================================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
SESSION_STRING = os.getenv("SESSION_STRING", "")
LOG_CHAT_ID = os.getenv("LOG_CHAT_ID", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

FAV_FILE = "favorites.json"
WORDS_FILE = "words.txt"

GROQ = Groq(api_key=GROQ_API_KEY) if (GROQ_API_KEY and Groq) else None

YDL = yt_dlp.YoutubeDL({
    "format": "bestaudio/best",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch",
    "source_address": "0.0.0.0",
    "nocheckcertificate": True,
})

# ======================================================================
# الحالة العامة / State
# ======================================================================
CHATS = {}          # chat_id -> state dict
SEARCH_CACHE = {}   # chat_id -> list[entries]
SEARCH_PAGE = {}    # chat_id -> page
FAV_PAGE = {}       # uid -> page
FAV_MODE = {}       # uid -> delete_mode bool
OFFENSE = {}        # (chat_id, uid) -> count

REPEAT_LABEL = {0: "بدون تكرار", 1: "تكرار الكل", 2: "تكرار أغنية واحدة"}


def new_state():
    return {
        "queue": [], "history": [], "current": None,
        "repeat": 0, "shuffle": False, "paused": False,
        "offset": 0, "msg": None, "chat_id": None,
        "playing_file": None, "call": None,
    }


def run_sync(func, *args):
    return asyncio.get_event_loop().run_in_executor(None, func, *args)


# ======================================================================
# أدوات الملفات / Persistence
# ======================================================================
def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("save_json %s: %s", path, e)


def load_favs():
    return load_json(FAV_FILE, {})


def save_favs(d):
    save_json(FAV_FILE, d)


def add_fav(uid, song):
    d = load_favs()
    uid = str(uid)
    lst = d.setdefault(uid, [])
    fid = max([x.get("id", 0) for x in lst], default=0) + 1
    lst.append({
        "id": fid,
        "title": song.get("title"),
        "url": song.get("url"),
        "src": song.get("src"),
        "kind": song.get("kind", "yt"),
        "duration": song.get("duration", 0),
        "performer": song.get("performer"),
    })
    save_favs(d)


def load_words():
    try:
        with open(WORDS_FILE, "r", encoding="utf-8") as f:
            return [w.strip().lower() for w in f.read().splitlines() if w.strip()]
    except Exception:
        return []


# ======================================================================
# أدوات عامة / Utilities
# ======================================================================
def fmt_dur(seconds):
    seconds = int(seconds or 0)
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def mention_of(user):
    return f"[{user.first_name or 'عضو'}](tg://user?id={user.id})"


URL_RE = re.compile(r"https?://\S+")


def extract_url(text):
    m = URL_RE.search(text or "")
    return m.group(0) if m else None


def song_of(entry, src=None):
    return {
        "title": entry.get("title", "بدون عنوان"),
        "url": entry.get("url") or entry.get("webpage_url"),
        "webpage_url": entry.get("webpage_url"),
        "duration": entry.get("duration") or 0,
        "performer": entry.get("uploader") or entry.get("artist") or "",
        "requester": "—",
        "kind": "yt",
        "src": src or entry.get("webpage_url") or entry.get("url"),
    }


def get_song(query, limit=1):
    try:
        q = query if "http" in query else f"ytsearch{limit}:{query}"
        with YDL as ydl:
            info = ydl.extract_info(q, download=False)
        if not info:
            return []
        if "entries" in info:
            entries = [e for e in info["entries"] if e]
            if limit > 1:
                return [song_of(e, query) for e in entries[:limit]]
            return [song_of(entries[0], query)] if entries else []
        return [song_of(info, query)]
    except Exception as e:
        log.warning("get_song %r: %s", query, e)
        return []


def groq_chat(prompt, system=None):
    if not GROQ:
        return None
    try:
        msgs = []
        if system:
            msgs.append({"role": "system", "content": system})
        msgs.append({"role": "user", "content": prompt})
        r = GROQ.chat.completions.create(
            model=GROQ_MODEL, messages=msgs, temperature=0.3, max_tokens=400)
        return r.choices[0].message.content.strip()
    except Exception as e:
        log.warning("groq_chat: %s", e)
        return None


# ======================================================================
# تجهيز الملفات الصوتية (تنزيل + تحويل إلى mp3 موحّد) / Audio prep
# ======================================================================
def _ffmpeg_normalize(src, dst):
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", src, "-vn", "-ar", "48000", "-ac", "2",
             "-b:a", "192k", dst],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180, check=True)
        return True
    except Exception as e:
        log.warning("ffmpeg normalize %s: %s", src, e)
        return False


def download_yt(src):
    """تنزيل أغنية يوتيوب وتحويلها إلى mp3."""
    d = tempfile.mkdtemp(prefix="tgm_")
    out = os.path.join(d, "a.%(ext)s")
    try:
        with yt_dlp.YoutubeDL({
            "format": "bestaudio/best", "outtmpl": out, "noplaylist": True,
            "quiet": True, "no_warnings": True, "nocheckcertificate": True,
        }) as ydl:
            ydl.extract_info(src, download=True)
    except Exception as e:
        log.warning("yt-dlp download %r: %s", src, e)
        return None
    files = [os.path.join(d, f) for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))]
    if not files:
        return None
    raw = files[0]
    mp3 = os.path.join(d, "out.mp3")
    if _ffmpeg_normalize(raw, mp3):
        return mp3
    return raw


def make_seeked(base, offset):
    d = os.path.dirname(base) or tempfile.gettempdir()
    dst = os.path.join(d, f"seek_{int(offset)}_{int(time.time())}.mp3")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(int(offset)), "-i", base, "-vn",
             "-acodec", "copy", dst],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180, check=True)
        return dst
    except Exception as e:
        log.warning("seek %s: %s", base, e)
        return base


async def prepare_file(song, offset=0):
    src = song.get("src")
    if not src:
        return None
    base = song.get("_base_path")
    if not base or not os.path.exists(base):
        if song.get("kind") == "local":
            d = tempfile.mkdtemp(prefix="tgm_")
            mp3 = os.path.join(d, "out.mp3")
            base = await run_sync(_ffmpeg_normalize, src, mp3) and mp3 or src
        else:
            base = await run_sync(download_yt, src)
        if base:
            song["_base_path"] = base
    if not base or not os.path.exists(base):
        return None
    if offset and offset > 0:
        return await run_sync(make_seeked, base, offset)
    return base


# ======================================================================
# العملاء / Clients
# ======================================================================
bot = Client("tg_music_bot", bot_token=BOT_TOKEN)
user = Client("tg_music_user", api_id=API_ID, api_hash=API_HASH,
              session_string=SESSION_STRING)
factory = GroupCallFactory(user) if GroupCallFactory else None


def ensure_call(cid):
    st = CHATS.setdefault(cid, new_state())
    if st.get("call") is None:
        gc = factory.get_file_group_call(play_on_repeat=False)

        @gc.on_playout_ended
        async def _ended(group_call, filename):
            s = CHATS.get(cid)
            if not s:
                return
            # تجاهل حدث الانتهاء الناتج عن تبديل يدوي/تقديم
            if filename and s.get("playing_file") and filename != s["playing_file"]:
                return
            asyncio.run_coroutine_threadsafe(play_next(cid), bot.loop)

        st["call"] = gc
    return st["call"]


# ======================================================================
# البث الصوتي / Streaming
# ======================================================================
async def start_play(cid, song, offset=0):
    gc = ensure_call(cid)
    path = await prepare_file(song, offset)
    if not path:
        await bot.send_message(cid, "❌ تعذر تجهيز الأغنية للتشغيل.")
        return False
    st = CHATS[cid]
    st["playing_file"] = path
    try:
        gc.input_filename = path
        if not gc.is_connected:
            await gc.start(cid)
        return True
    except Exception as e:
        log.warning("start_play: %s", e)
        await bot.send_message(cid, f"❌ لا يمكن الانضمام للمكالمة الصوتية: {e}")
        return False


async def queue_and_play(cid, songs, message):
    st = CHATS.setdefault(cid, new_state())
    st["chat_id"] = cid
    if not songs:
        return
    if st["current"] is None:
        st["current"] = songs[0]
        st["history"].append(songs[0])
        st["offset"] = 0
        ok = await start_play(cid, st["current"], 0)
        if ok:
            await update_now(cid)
        else:
            st["current"] = None
    else:
        st["queue"].extend(songs)
        names = "\n".join(s["title"] for s in songs)
        await message.reply(f"➕ أُضيفت للقائمة:\n{names}")


async def play_next(cid, manual=False):
    st = CHATS.get(cid)
    if not st:
        return
    if st["repeat"] == 2 and st["current"]:
        st["offset"] = 0
        await start_play(cid, st["current"], 0)
        await update_now(cid)
        return
    if st["shuffle"] and len(st["queue"]) > 1:
        random.shuffle(st["queue"])
    if st["queue"]:
        st["current"] = st["queue"].pop(0)
        st["history"].append(st["current"])
        st["offset"] = 0
        await start_play(cid, st["current"], 0)
        await update_now(cid)
    elif st["repeat"] == 1 and st["history"]:
        st["queue"] = list(st["history"])
        st["current"] = st["queue"].pop(0)
        st["history"].append(st["current"])
        st["offset"] = 0
        await start_play(cid, st["current"], 0)
        await update_now(cid)
    else:
        try:
            await st["call"].stop()
        except Exception:
            pass
        await bot.send_message(cid, "🎵 انتهت القائمة.")
        st["current"] = None
        st["queue"] = []
        st["history"] = []
        st["playing_file"] = None
        st["msg"] = None


# ======================================================================
# الرسائل والأزرار / Messages & keyboards
# ======================================================================
def now_text(st):
    s = st["current"]
    if not s:
        return "🎵 لا يوجد شيء قيد التشغيل."
    return (
        f"🎶 **قيد التشغيل**\n\n"
        f"**الأغنية:** {s['title']}\n"
        f"**المدة:** {fmt_dur(s['duration'])}\n"
        f"**الطلب من:** {s.get('requester','—')}\n"
        f"**التكرار:** {REPEAT_LABEL[st['repeat']]}\n"
        f"**العشوائي:** {'مفعّل ✅' if st['shuffle'] else 'معطّل ❌'}"
    )


def now_keyboard(cid, st):
    paused = st.get("paused")
    pp = "▶️ تشغيل" if paused else "⏸ إيقاف مؤقت"
    rep = {0: "🔁 تكرار", 1: "🔁 الكل", 2: "🔂 واحدة"}[st["repeat"]]
    shf = "🔀 عشوائي ✅" if st["shuffle"] else "🔀 عشوائي"
    return IKM([
        [IB(f"⏯ {pp}", f"pp:{cid}"), IB("⏭ تخطي", f"skip:{cid}"),
         IB("⏹ إيقاف", f"stop:{cid}"), IB(rep, f"repeat:{cid}")],
        [IB("⏪ -10", f"rew:{cid}"), IB("🔄 إعادة", f"restart:{cid}"),
         IB("⏩ +10", f"fwd:{cid}"), IB(shf, f"shuffle:{cid}")],
        [IB("📃 القائمة", f"queue:{cid}"), IB("❤️ مفضلة", f"love:{cid}")],
    ])


async def update_now(cid):
    st = CHATS.get(cid)
    if not st or not st["current"]:
        return
    text = now_text(st)
    kb = now_keyboard(cid, st)
    if st.get("msg"):
        try:
            await st["msg"].edit(text, reply_markup=kb)
            return
        except Exception:
            pass
    st["msg"] = await bot.send_message(cid, text, reply_markup=kb)


def search_keyboard(cid, page):
    entries = SEARCH_CACHE.get(cid, [])
    per = 5
    pages = max(1, (len(entries) + per - 1) // per)
    page = min(page, pages - 1)
    start = page * per
    rows = []
    for i, e in enumerate(entries[start:start + per]):
        rows.append([IB(e["title"][:50], f"s:{cid}:{start + i}")])
    nav = []
    if pages > 1:
        nav.append(IB("➡️ التالي", f"sn:{cid}"))
        nav.append(IB("⬅️ السابق", f"sp:{cid}"))
    return IKM(rows + [nav])


def fav_keyboard(uid, page, delete_mode):
    favs = load_favs().get(str(uid), [])
    per = 5
    pages = max(1, (len(favs) + per - 1) // per)
    page = min(page, pages - 1)
    start = page * per
    rows = []
    for s in favs[start:start + per]:
        label = ("🗑 " + (s["title"] or "")[:40]) if delete_mode else ("▶ " + (s["title"] or "")[:40])
        rows.append([IB(label, f"f:{uid}:{s['id']}")])
    nav = []
    if pages > 1:
        nav.append(IB("➡️ التالي", f"fn:{uid}"))
        nav.append(IB("⬅️ السابق", f"fp:{uid}"))
    nav.append(IB("▶️ تشغيل الكل", f"fa:{uid}"))
    nav.append(IB("🗑 وضع المسح" if not delete_mode else "✅ إلغاء المسح", f"fd:{uid}"))
    return IKM(rows + [nav])


# ======================================================================
# أوامر التشغيل / Commands
# ======================================================================
@bot.on_message(filters.command(["play", "شغل", "yout", "يوت"]) & filters.group)
async def cmd_play(client, message):
    cmd = (message.command[0] if message.command else "").lower()
    parts = message.text.split(None, 1)
    query = parts[1] if len(parts) > 1 else ""

    if message.reply_to_message:
        r = message.reply_to_message
        if r.audio or r.voice or (r.document and r.document.mime_type
                                  and "audio" in r.document.mime_type):
            path = await r.download()
            song = {
                "title": (r.audio.title if r.audio else
                          (r.document.file_name if r.document else "صوت")),
                "url": path, "duration": (r.audio.duration if r.audio else 0),
                "performer": "", "requester": mention_of(message.from_user),
                "kind": "local", "src": path,
            }
            await queue_and_play(message.chat.id, [song], message)
            return
        url = extract_url(r.text or "")
        if url:
            songs = get_song(url, 1)
            if songs:
                songs[0]["requester"] = mention_of(message.from_user)
                await queue_and_play(message.chat.id, songs, message)
                return

    if not query:
        await message.reply("✏️ اكتب اسم الأغنية أو رد على رسالة صوت واكتب /شغل")
        return

    if cmd in ("يوت", "yout"):
        await do_youtube(query, message)
        return

    songs = get_song(query, 1)
    if not songs:
        await message.reply("❌ لم أجد نتائج.")
        return
    songs[0]["requester"] = mention_of(message.from_user)
    await queue_and_play(message.chat.id, songs, message)


async def do_youtube(query, message):
    q = query
    if GROQ and (len(q) < 5 or any(w in q for w in
            ("اغنية", "أغنية", "مقطع", "شي", "مجهول", "زي", "شبه"))):
        g = groq_chat(
            f"خمّن اسم الأغنية والمغني الصحيح من هذا التلميح الغامض. "
            f"اكتب فقط 'اسم الأغنية - المغني':\n{q}")
        if g:
            q = g
    songs = get_song(q, 1)
    if not songs:
        await message.reply("❌ لم أجد نتائج لذلك التلميح.")
        return
    songs[0]["requester"] = mention_of(message.from_user)
    await queue_and_play(message.chat.id, songs, message)
    await message.reply(f"▶️ تشغيل: {songs[0]['title']}")


@bot.on_message(filters.command(["search", "بحث"]) & filters.group)
async def cmd_search(client, message):
    parts = message.text.split(None, 1)
    query = parts[1] if len(parts) > 1 else ""
    if not query:
        await message.reply("✏️ اكتب كلمة البحث بعد /بحث")
        return
    if GROQ and len(query.split()) >= 3:
        g = groq_chat(
            f"اقترح 5 أغاني مشابهة لـ: {query}\nاكتب كل اقتراح في سطر بصيغة 'اسم - مغني'")
        if g:
            query = g
    entries = get_song(query, limit=10)
    if not entries:
        await message.reply("❌ لا توجد نتائج.")
        return
    SEARCH_CACHE[message.chat.id] = entries
    SEARCH_PAGE[message.chat.id] = 0
    await message.reply("🔎 اختر أغنية:", reply_markup=search_keyboard(message.chat.id, 0))


@bot.on_message(filters.command(["queue", "قائمة"]) & filters.group)
async def cmd_queue(client, message):
    st = CHATS.get(message.chat.id)
    if not st or not st["current"]:
        await message.reply("📭 القائمة فارغة.")
        return
    lines = [f"🎧 **الآن:** {st['current']['title']}"]
    for i, s in enumerate(st["queue"], 1):
        lines.append(f"{i}. {s['title']}")
    await message.reply("\n".join(lines))


@bot.on_message(filters.command(["favs", "مفضلاتي"]) & filters.group)
async def cmd_fav(client, message):
    uid = message.from_user.id
    favs = load_favs().get(str(uid), [])
    if not favs:
        await message.reply("📂 مفضلتك فارغة. اضغط ❤️ تحت الأغنية لحفظها.")
        return
    await message.reply("📂 **مفضلاتك:**",
                        reply_markup=fav_keyboard(uid, FAV_PAGE.get(uid, 0),
                                                 FAV_MODE.get(uid, False)))


@bot.on_message(filters.command("start") & filters.private)
async def cmd_start(client, message):
    await message.reply("🎵 بوت الموسيقى يعمل. أضفني إلى مجموعة وشغّل أغنية!")


@bot.on_message(filters.group & filters.regex(r"^(يوت|بحث)\b"))
async def bare_text(client, message):
    text = message.text.strip()
    if text.lower().startswith("يوت"):
        q = re.sub(r"^يوت\s*", "", text, flags=re.I).strip()
        if q:
            await do_youtube(q, message)
    elif text.lower().startswith("بحث"):
        q = re.sub(r"^بحث\s*", "", text, flags=re.I).strip()
        if q:
            entries = get_song(q, limit=10)
            if entries:
                SEARCH_CACHE[message.chat.id] = entries
                SEARCH_PAGE[message.chat.id] = 0
                await message.reply("🔎 اختر أغنية:",
                                    reply_markup=search_keyboard(message.chat.id, 0))


# ======================================================================
# الحماية / Protection
# ======================================================================
def get_log_chat():
    if LOG_CHAT_ID and LOG_CHAT_ID.lstrip("-").isdigit():
        return int(LOG_CHAT_ID)
    return None


async def punish(message):
    cid = message.chat.id
    uid = message.from_user.id
    OFFENSE[(cid, uid)] = OFFENSE.get((cid, uid), 0) + 1
    cnt = OFFENSE[(cid, uid)]
    name = mention_of(message.from_user)
    if cnt == 1:
        await message.reply(f"⚠️ {name} **تنبيه أول**: الرجاء الالتزام بأدب الحديث.")
    elif cnt == 2:
        try:
            until = datetime.now() + timedelta(minutes=10)
            await bot.restrict_chat_member(cid, uid, ChatPermissions(), until_date=until)
            await message.reply(f"🔇 {name} **ميوت** (المرة الثانية).")
        except Exception as e:
            log.warning("mute failed: %s", e)
    else:
        try:
            await bot.ban_chat_member(cid, uid)
            await bot.unban_chat_member(cid, uid)
            await message.reply(f"👢 {name} **طرد** (المرة الثالثة).")
        except Exception as e:
            log.warning("kick failed: %s", e)
        OFFENSE[(cid, uid)] = 0

    logc = get_log_chat()
    if logc:
        try:
            await bot.send_message(logc,
                f"🛡️ مخالفة في {cid} بواسطة {name}:\n{message.text[:100]}")
        except Exception:
            pass


@bot.on_message(filters.group & filters.text)
async def watch(client, message):
    if not message.text or message.text.startswith("/"):
        return
    text = message.text.lower()
    if any(w and w in text for w in load_words()):
        await punish(message)


# ======================================================================
# أزرار التحكم / Callback queries
# ======================================================================
@bot.on_callback_query()
async def cb_handler(client, query):
    data = query.data or ""
    try:
        if data.startswith("sn:") or data.startswith("sp:"):
            await search_nav(query, data)
        elif data.startswith("s:"):
            await search_play(query, data)
        elif data.startswith("fn:") or data.startswith("fp:") or \
                data.startswith("fa:") or data.startswith("fd:"):
            await fav_nav(query, data)
        elif data.startswith("f:"):
            _, uid, fid = data.split(":")
            await fav_play(int(uid), int(fid), query)
        else:
            await control_cb(query, data)
    except Exception as e:
        log.warning("cb error: %s", e)
        try:
            await query.answer("حدث خطأ.", show_alert=True)
        except Exception:
            pass


async def search_play(query, data):
    _, cid, idx = data.split(":")
    cid = int(cid)
    idx = int(idx)
    entries = SEARCH_CACHE.get(cid, [])
    if idx >= len(entries):
        return await query.answer("غير موجود", show_alert=True)
    song = entries[idx]
    song["requester"] = mention_of(query.from_user)
    await queue_and_play(cid, [song], query.message)
    try:
        await query.message.edit(f"▶️ تشغيل: {song['title']}")
    except Exception:
        pass
    await query.answer()


async def search_nav(query, data):
    cid = int(data.split(":")[1])
    if data.startswith("sp:"):
        SEARCH_PAGE[cid] = max(0, SEARCH_PAGE.get(cid, 0) - 1)
    else:
        SEARCH_PAGE[cid] = SEARCH_PAGE.get(cid, 0) + 1
    await query.message.edit(reply_markup=search_keyboard(cid, SEARCH_PAGE[cid]))
    await query.answer()


async def fav_play(uid, fid, query):
    favs = load_favs().get(str(uid), [])
    f = [x for x in favs if x["id"] == fid]
    if not f:
        return await query.answer("غير موجود", show_alert=True)
    if FAV_MODE.get(uid):
        new = [x for x in favs if x["id"] != fid]
        d = load_favs()
        d[str(uid)] = new
        save_favs(d)
        await query.message.edit(
            reply_markup=fav_keyboard(uid, FAV_PAGE.get(uid, 0), True))
        return await query.answer("🗑 تم الحذف")
    song = dict(f[0])
    song["requester"] = mention_of(query.from_user)
    await queue_and_play(query.message.chat.id, [song], query.message)
    await query.answer("▶️ تشغيل من المفضلة")


async def fav_nav(query, data):
    prefix = data.split(":")[0]
    uid = int(data.split(":")[1])
    if prefix == "fp":
        FAV_PAGE[uid] = max(0, FAV_PAGE.get(uid, 0) - 1)
    elif prefix == "fn":
        FAV_PAGE[uid] = FAV_PAGE.get(uid, 0) + 1
    elif prefix == "fd":
        FAV_MODE[uid] = not FAV_MODE.get(uid, False)
    elif prefix == "fa":
        favs = load_favs().get(str(uid), [])
        if not favs:
            return await query.answer("فارغة", show_alert=True)
        songs = [{**f, "requester": mention_of(query.from_user)} for f in favs]
        await queue_and_play(query.message.chat.id, songs, query.message)
        return await query.answer("▶️ تشغيل الكل")
    await query.message.edit(
        reply_markup=fav_keyboard(uid, FAV_PAGE.get(uid, 0), FAV_MODE.get(uid, False)))
    await query.answer()


async def control_cb(query, data):
    if ":" not in data:
        return
    action, cid = data.split(":", 1)
    cid = int(cid)
    st = CHATS.get(cid)
    gc = st.get("call") if st else None

    if action == "pp":
        if st and gc:
            if st["paused"]:
                gc.resume_playout()
                st["paused"] = False
            else:
                gc.pause_playout()
                st["paused"] = True
            await update_now(cid)
        await query.answer()
    elif action == "skip":
        await play_next(cid, manual=True)
        await query.answer("⏭ تخطي")
    elif action == "stop":
        if gc:
            try:
                await gc.stop()
            except Exception:
                pass
        if st:
            st["queue"] = []
            st["history"] = []
            st["current"] = None
            st["playing_file"] = None
            st["msg"] = None
        await query.answer("⏹ تم الإيقاف")
    elif action == "restart":
        if st and st["current"] and gc:
            st["offset"] = 0
            path = await prepare_file(st["current"], 0)
            if path:
                st["playing_file"] = path
                gc.input_filename = path
            await update_now(cid)
        await query.answer("🔄 إعادة")
    elif action == "fwd":
        if st and st["current"] and gc:
            st["offset"] = st["offset"] + 10
            path = await prepare_file(st["current"], st["offset"])
            if path:
                st["playing_file"] = path
                gc.input_filename = path
            await update_now(cid)
        await query.answer("⏩ +10")
    elif action == "rew":
        if st and st["current"] and gc:
            st["offset"] = max(0, st["offset"] - 10)
            path = await prepare_file(st["current"], st["offset"])
            if path:
                st["playing_file"] = path
                gc.input_filename = path
            await update_now(cid)
        await query.answer("⏪ -10")
    elif action == "repeat":
        if st:
            st["repeat"] = (st["repeat"] + 1) % 3
            await update_now(cid)
        await query.answer("🔁 " + REPEAT_LABEL[st["repeat"] if st else 0])
    elif action == "shuffle":
        if st:
            st["shuffle"] = not st["shuffle"]
            await update_now(cid)
        await query.answer("🔀 " + ("مفعّل" if (st and st["shuffle"]) else "معطّل"))
    elif action == "queue":
        if not st or not st["current"]:
            return await query.answer("القائمة فارغة.", show_alert=True)
        lines = [f"🎧 الآن: {st['current']['title']}"]
        for i, s in enumerate(st["queue"], 1):
            lines.append(f"{i}. {s['title']}")
        await query.answer("\n".join(lines), show_alert=True)
    elif action == "love":
        if not st or not st["current"]:
            return await query.answer("❌ لا يوجد شيء قيد التشغيل", show_alert=True)
        add_fav(query.from_user.id, st["current"])
        await query.answer("❤️ تم الحفظ في مفضلتك")


# ======================================================================
# التشغيل / Run
# ======================================================================
async def main():
    await user.start()
    await bot.start()
    log.info("تم تشغيل بوت الموسيقى")
    await idle()


if __name__ == "__main__":
    if not BOT_TOKEN or not API_ID or not API_HASH or not SESSION_STRING:
        log.error("يرجى تعيين BOT_TOKEN و API_ID و API_HASH و SESSION_STRING في متغيرات البيئة.")
    else:
        asyncio.run(main())
