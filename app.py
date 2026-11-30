#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
بوت ديسكورد موسيقى مطور - Discord Music Bot (Arabic/English)
================================================================
الميزات:
  - تشغيل من يوتيوب (yt-dlp) عبر FFmpeg
  - نظام DJ (تفعيل/تعطيل + رفع/تنزيل ديجي)
  - لوحة تحكم بالأزرار (تشغيل/إيقاف، تقديم/تأخير، تخطي، تكرار، عشوائي، مفضلة، تقييم، توب)
  - مفضلة لكل عضو (favorites.json)
  - إحصائيات عامة (التوب + التقييم) في stats.json مشتركة بين كل السيرفرات
  - بحث وتشغيل (يوت / بحث)
  - حماية المكالمة (شتم + تسجيل دخول/خروج)
  - ذكاء اصطناعي Groq (تخمين أغنية، اقتراحات، فهم السب العامي، تلخيص)
  - لا يوجد أي توكن حقيقي؛ كل المفاتيح من المتغيرات البيئية.

متطلبات التشغيل على الاستضافة:
  PY_FILE = app.py
  REQUIREMENTS_FILE = requirements.txt
  AUTO_UPDATE = 1
  Python 3.13 + ffmpeg مثبت.
"""

import os
import re
import json
import time
import random
import asyncio
import logging
from datetime import timedelta

import discord
from discord.ext import commands
import yt_dlp
from dotenv import load_dotenv

# محاولة استيراد Groq (اختياري - يعمل البوت بدونه)
try:
    from groq import Groq
except Exception:
    Groq = None

# ======================================================================
# الإعدادات / Configuration
# ======================================================================
load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
API_ID = os.getenv("API_ID", "")
API_HASH = os.getenv("API_HASH", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# معرّفات المطورين (comma separated IDs) - يتحكمون دائماً حتى مع تفعيل DJ
DEV_IDS = [int(x) for x in os.getenv("DEV_IDS", "").split(",") if x.strip().isdigit()]

# مفاتيح الملفات
STATS_FILE = "stats.json"
FAV_FILE = "favorites.json"
WORDS_FILE = "words.txt"
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

# خيارات التشغيل الصوتية
BEFORE_OPTS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -ss {ss}"

# تسجيل
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("music-bot")

# عميل Groq
GROQ = Groq(api_key=GROQ_API_KEY) if (GROQ_API_KEY and Groq) else None

# ======================================================================
# الحالة العامة / Global state
# ======================================================================
STATES = {}          # guild_id -> GuildState
CONTROL_VIEWS = {}   # guild_id -> MusicControlView (persistent)
VOICE_JOIN = {}      # (guild_id, user_id) -> join timestamp
MOD_COOLDOWN = {}    # user_id -> last groq-moderation timestamp

yt_ydl = yt_dlp.YoutubeDL({
    "format": "bestaudio/best",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch",
    "source_address": "0.0.0.0",
    "nocheckcertificate": True,
})


class GuildState:
    """حالة التشغيل لكل سيرفر."""
    def __init__(self):
        self.queue = []          # قائمة الأغاني المنتظرة
        self.history = []        # سجل ما تم تشغيله (للتكرار الكل)
        self.current = None      # الأغنية الحالية
        self.voice = None        # voice client
        self.text_channel = None # روم النص لرسائل التشغيل
        self.now_msg = None      # رسالة "قيد التشغيل" الحالية
        self.repeat = 0          # 0=بدون، 1=الكل، 2=واحدة
        self.shuffle = False
        self.paused = False
        self.seek_offset = 0     # موضع التشغيل الحالي (ثانية)
        self.start_time = 0      # وقت بدء المقطع الحالي
        self.volume = 0.8
        self.manual_stop = False # هل التوقف كان يدوياً


def get_state(gid):
    if gid not in STATES:
        STATES[gid] = GuildState()
    return STATES[gid]


# ======================================================================
# أدوات الملفات / Persistence helpers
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
        log.warning("save_json error %s: %s", path, e)


def load_stats():
    return load_json(STATS_FILE, {"songs": {}, "offenses": {}, "server_settings": {}})


def save_stats(d):
    save_json(STATS_FILE, d)


def load_favorites():
    return load_json(FAV_FILE, {})


def save_favorites(d):
    save_json(FAV_FILE, d)


def load_words():
    try:
        with open(WORDS_FILE, "r", encoding="utf-8") as f:
            return [w.strip().lower() for w in f.read().splitlines() if w.strip()]
    except Exception:
        return []


def server_settings(gid):
    s = load_stats()
    ss = s.setdefault("server_settings", {})
    cfg = ss.setdefault(str(gid), {"dj_enabled": False, "djs": []})
    save_stats(s)
    return cfg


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


def song_key(song):
    return song.get("webpage_url") or song.get("url")


def normalize_entry(e):
    return {
        "title": e.get("title", "بدون عنوان"),
        "url": e.get("url") or e.get("webpage_url"),
        "webpage_url": e.get("webpage_url"),
        "thumbnail": e.get("thumbnail"),
        "duration": e.get("duration") or 0,
    }


def get_song(query, limit=1):
    """استخراج معلومات أغنية/بحث من يوتيوب عبر yt-dlp."""
    try:
        q = query if "http" in query else f"ytsearch{limit}:{query}"
        with yt_ydl as ydl:
            info = ydl.extract_info(q, download=False)
        if not info:
            return []
        if "entries" in info:
            entries = [e for e in info["entries"] if e]
            return [normalize_entry(e) for e in entries[:limit]] if limit > 1 else (
                [normalize_entry(entries[0])] if entries else [])
        return [normalize_entry(info)]
    except Exception as e:
        log.warning("get_song error for %r: %s", query, e)
        return []


def current_position(st):
    if st.paused:
        return st.seek_offset
    return st.seek_offset + (time.time() - st.start_time)


URL_RE = re.compile(r"https?://\S+")


def extract_url(text):
    m = URL_RE.search(text or "")
    return m.group(0) if m else None


async def safe_send(channel, *args, **kwargs):
    try:
        if channel:
            return await channel.send(*args, **kwargs)
    except Exception as e:
        log.warning("safe_send error: %s", e)
    return None


# ======================================================================
# Groq / الذكاء الاصطناعي
# ======================================================================
def groq_chat(prompt, system=None, temperature=0.3):
    if not GROQ:
        return None
    try:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        r = GROQ.chat.completions.create(
            model=GROQ_MODEL, messages=messages, temperature=temperature, max_tokens=700)
        return r.choices[0].message.content.strip()
    except Exception as e:
        log.warning("groq_chat error: %s", e)
        return None


# ======================================================================
# YouTube / Lyrics
# ======================================================================
import urllib.request
import urllib.parse


def fetch_lyrics(title):
    try:
        if " - " in title:
            artist, song = title.split(" - ", 1)
        elif " – " in title:
            artist, song = title.split(" – ", 1)
        else:
            artist, song = "", title
        a = urllib.parse.quote(artist.strip())
        s = urllib.parse.quote(song.strip())
        url = f"https://api.lyrics.ovh/v1/{a}/{s}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
        return data.get("lyrics")
    except Exception:
        return None


# ======================================================================
# الصلاحيات / Permissions
# ======================================================================
def is_privileged(gid, user):
    """مالك السيرفر أو مشرف أو مطور."""
    if user.id in DEV_IDS:
        return True
    if getattr(user, "guild_permissions", None) and user.guild_permissions.administrator:
        return True
    if getattr(user, "guild", None) and user.id == user.guild.owner_id:
        return True
    return False


def can_control(gid, user):
    """هل يمكنه التحكم بالتشغيل؟"""
    cfg = server_settings(gid)
    if not cfg.get("dj_enabled", False):
        return True  # وضع DJ معطّل => التحكم مفتوح (المشرفون خصوصاً)
    if user.id in DEV_IDS:
        return True
    if getattr(user, "guild_permissions", None) and (
            user.guild_permissions.administrator or user.guild_permissions.manage_guild):
        return True
    if getattr(user, "guild", None) and user.id == user.guild.owner_id:
        return True
    if str(user.id) in [str(x) for x in cfg.get("djs", [])]:
        return True
    return False


# ======================================================================
# التشغيل / Playback
# ======================================================================
def make_audio(url, ss):
    return discord.PCMVolumeTransformer(
        discord.FFmpegPCMAudio(url, before_options=BEFORE_OPTS.format(ss=int(ss)), options="-vn"))


def _after_play(gid):
    async def runner():
        await on_song_end(gid)
    asyncio.run_coroutine_threadsafe(runner(), bot.loop)


async def ensure_voice(gid, user, text_channel):
    st = get_state(gid)
    st.text_channel = text_channel
    if not (user and getattr(user, "voice", None) and user.voice):
        await safe_send(text_channel, "❌ يجب أن تكون داخل روم صوتي أولاً.")
        return False
    channel = user.voice.channel
    vc = discord.utils.get(bot.voice_clients, guild=user.guild)
    if vc and vc.is_connected():
        st.voice = vc
        if vc.channel != channel:
            await vc.move_to(channel)
    else:
        try:
            st.voice = await channel.connect()
        except Exception as e:
            await safe_send(text_channel, f"❌ تعذر الدخول للروم الصوتي: {e}")
            return False
    return True


async def start_play(gid):
    st = get_state(gid)
    if not st or not st.current or not st.voice:
        return
    song = st.current
    st.seek_offset = 0
    st.start_time = time.time()
    st.paused = False
    try:
        if st.voice.is_playing() or st.voice.is_paused():
            st.voice.stop()
        audio = make_audio(song["url"], 0)
        st.voice.play(audio, after=lambda e: _after_play(gid))
        st.voice.source.volume = st.volume
    except Exception as e:
        await safe_send(st.text_channel, f"❌ خطأ في التشغيل: {e}")
        return
    record_play(song)
    await send_now_playing(gid)


async def seek_to(gid, pos):
    st = get_state(gid)
    if not st.current or not st.voice:
        return
    st.seek_offset = max(0, pos)
    st.start_time = time.time()
    try:
        audio = make_audio(st.current["url"], st.seek_offset)
        st.voice.stop()
        st.voice.play(audio, after=lambda e: _after_play(gid))
        st.voice.source.volume = st.volume
        st.paused = False
    except Exception as e:
        await safe_send(st.text_channel, f"❌ خطأ في التقديم: {e}")


async def play_next(gid):
    st = get_state(gid)
    if st.shuffle and len(st.queue) > 1:
        random.shuffle(st.queue)
    if st.queue:
        song = st.queue.pop(0)
        st.current = song
        st.history.append(song)
        await start_play(gid)
        return
    if st.repeat == 1 and st.history:
        st.queue = list(st.history)
        song = st.queue.pop(0)
        st.current = song
        st.history.append(song)
        await start_play(gid)
        return
    st.current = None
    await safe_send(st.text_channel, "🎵 انتهت قائمة التشغيل.")
    if st.voice and st.voice.is_connected():
        try:
            await st.voice.disconnect()
        except Exception:
            pass


async def on_song_end(gid):
    st = get_state(gid)
    if not st:
        return
    if st.manual_stop:
        st.manual_stop = False
        return
    if st.repeat == 2:  # تكرار أغنية واحدة
        await start_play(gid)
        return
    await play_next(gid)


async def play_request(gid, user, songs, text_channel):
    if not songs:
        return
    if not await ensure_voice(gid, user, text_channel):
        return
    st = get_state(gid)
    st.queue.extend(songs)
    if not st.voice.is_playing() and not st.current:
        song = st.queue.pop(0)
        st.current = song
        st.history.append(song)
        await start_play(gid)
    else:
        names = "\n".join(f"• {s['title']}" for s in songs[:10])
        await safe_send(text_channel, f"➕ تمت الإضافة للقائمة ({len(songs)}):\n{names}")


async def send_now_playing(gid):
    st = get_state(gid)
    if not st.current or not st.text_channel:
        return
    song = st.current
    embed = discord.Embed(title="🎶 قيد التشغيل", description=f"**{song['title']}**",
                          color=discord.Color.blurple())
    if song.get("thumbnail"):
        embed.set_thumbnail(url=song["thumbnail"])
    embed.add_field(name="⏱ المدة", value=fmt_dur(song.get("duration")), inline=True)
    req = st.current.get("requested_by")
    embed.add_field(name="👤 طلبها", value=req or "—", inline=True)
    embed.set_footer(text="استخدم الأزرار للتحكم • البوت الموسيقي")
    view = CONTROL_VIEWS.get(gid)
    try:
        if st.now_msg:
            await st.now_msg.edit(embed=embed, view=view)
        else:
            st.now_msg = await st.text_channel.send(embed=embed, view=view)
    except discord.NotFound:
        st.now_msg = await st.text_channel.send(embed=embed, view=view)
    except Exception as e:
        log.warning("send_now_playing: %s", e)


# ======================================================================
# الإحصائيات / Stats
# ======================================================================
def record_play(song):
    s = load_stats()
    songs = s.setdefault("songs", {})
    k = song_key(song)
    if not k:
        return
    entry = songs.setdefault(k, {"title": song.get("title"), "plays": 0, "ratings": {}})
    entry["title"] = song.get("title")
    entry["plays"] = entry.get("plays", 0) + 1
    save_stats(s)


def record_rating(song, uid, value):
    s = load_stats()
    songs = s.setdefault("songs", {})
    k = song_key(song)
    if not k:
        return
    entry = songs.setdefault(k, {"title": song.get("title"), "plays": 0, "ratings": {}})
    entry["title"] = song.get("title")
    entry.setdefault("ratings", {})[str(uid)] = value
    save_stats(s)


def build_top_data(kind):
    s = load_stats()
    songs = s.get("songs", {})
    out = []
    for k, v in songs.items():
        if kind == "plays":
            val = v.get("plays", 0)
        else:
            val = len(v.get("ratings", {}))
        if val <= 0:
            continue
        out.append((k, v.get("title", "—"), val))
    out.sort(key=lambda x: x[2], reverse=True)
    return out


# ======================================================================
# لوحة التحكم الدائمة / Persistent control view
# ======================================================================
REPEAT_EMOJI = {0: "➡️", 1: "🔁", 2: "🔂"}
REPEAT_LABEL = {0: "بدون تكرار", 1: "تكرار الكل", 2: "تكرار أغنية واحدة"}


class MusicControlView(discord.ui.View):
    def __init__(self, gid):
        super().__init__(timeout=None)
        self.gid = gid

        def B(emoji, cid, handler, row, label=None, disabled=False,
               style=discord.ButtonStyle.secondary):
            b = discord.ui.Button(emoji=emoji, label=label, custom_id=cid, row=row,
                                  disabled=disabled, style=style)
            async def cb(interaction):
                await handler(interaction)
            b.callback = cb
            return b

        self.repeat_btn = B("➡️", f"rp:{gid}", self.on_repeat, 2)
        # الصف الأول: أزرار التحكم
        self.add_item(B("⏯️", f"mp:{gid}", self.on_playpause, 0))
        self.add_item(B("⏩", f"ff:{gid}", self.on_forward, 0))
        self.add_item(B("⏭️", f"sk:{gid}", self.on_skip, 0))
        # الصف الثاني: بقية أزرار التحكم (Discord يسمح بـ5 أزرار كحد أقصى لكل صف)
        self.add_item(B("⏹️", f"st:{gid}", self.on_stop, 1))
        self.add_item(B("⏮️", f"rs:{gid}", self.on_restart, 1))
        self.add_item(B("⏪", f"rw:{gid}", self.on_rewind, 1))
        # الصف الثالث: التكرار ♪ العشوائي
        self.add_item(self.repeat_btn)
        self.add_item(B("♪", f"sep:{gid}", self.on_sep, 2, disabled=True))
        self.add_item(B("🔀", f"sh:{gid}", self.on_shuffle, 2))
        # الصف الرابع: المفضلة والتقييم
        self.add_item(B("💟", f"fv:{gid}", self.on_favview, 3))
        self.add_item(B("❤️", f"fa:{gid}", self.on_favadd, 3))
        self.add_item(B("⭐", f"rt:{gid}", self.on_rate, 3))
        # الصف الخامس: التوب والكلمات (مسموحة للجميع)
        t1 = discord.ui.Button(label="[1] الأكثر تشغيلاً", custom_id=f"t1:{gid}", row=4,
                               style=discord.ButtonStyle.primary)
        t1.callback = lambda i: self.on_top1(i)
        self.add_item(t1)
        t2 = discord.ui.Button(label="[2] الأعلى تقييماً", custom_id=f"t2:{gid}", row=4,
                               style=discord.ButtonStyle.primary)
        t2.callback = lambda i: self.on_top2(i)
        self.add_item(t2)
        ly = discord.ui.Button(label="[3] الكلمات", custom_id=f"ly:{gid}", row=4,
                               style=discord.ButtonStyle.primary)
        ly.callback = lambda i: self.on_lyrics(i)
        self.add_item(ly)

    # ---- أدوات التحقق ----
    async def _guard_control(self, interaction):
        if not can_control(self.gid, interaction.user):
            await interaction.response.send_message(
                "🚫 وضع DJ مفعّل وليس لديك صلاحية التحكم بالأغنية.", ephemeral=True)
            return False
        await interaction.response.defer()
        return True

    # ---- أزرار التحكم ----
    async def on_playpause(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        if not st.voice:
            return
        if st.voice.is_paused():
            st.voice.resume(); st.paused = False
            await interaction.followup.send("▶️ تشغيل", ephemeral=True)
        elif st.voice.is_playing():
            st.voice.pause(); st.paused = True
            await interaction.followup.send("⏸ إيقاف مؤقت", ephemeral=True)
        else:
            await interaction.followup.send("❌ لا يوجد شيء قيد التشغيل", ephemeral=True)

    async def on_forward(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        if not st.current:
            return
        await seek_to(self.gid, current_position(st) + 10)
        await interaction.followup.send("⏩ +10 ثواني", ephemeral=True)

    async def on_rewind(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        if not st.current:
            return
        await seek_to(self.gid, current_position(st) - 10)
        await interaction.followup.send("⏪ -10 ثواني", ephemeral=True)

    async def on_restart(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        if not st.current:
            return
        await seek_to(self.gid, 0)
        await interaction.followup.send("⏮️ من البداية", ephemeral=True)

    async def on_skip(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        st.manual_stop = True
        if st.voice and (st.voice.is_playing() or st.voice.is_paused()):
            st.voice.stop()
        await asyncio.sleep(0.3)
        await play_next(self.gid)
        await interaction.followup.send("⏭️ تم التخطي", ephemeral=True)

    async def on_stop(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        st.manual_stop = True
        st.queue.clear()
        st.history.clear()
        if st.voice and st.voice.is_connected():
            try:
                await st.voice.disconnect()
            except Exception:
                pass
        st.current = None
        st.now_msg = None
        await interaction.followup.send("⏹️ تم الإيقاف والإنهاء", ephemeral=True)

    async def on_repeat(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        st.repeat = (st.repeat + 1) % 3
        self.repeat_btn.emoji = REPEAT_EMOJI[st.repeat]
        try:
            await interaction.response.edit_message(view=self)
        except Exception:
            pass
        await interaction.followup.send(f"🔁 التكرار: {REPEAT_LABEL[st.repeat]}", ephemeral=True)

    async def on_shuffle(self, interaction):
        if not await self._guard_control(interaction):
            return
        st = get_state(self.gid)
        st.shuffle = not st.shuffle
        await interaction.response.send_message(
            f"🔀 التشغيل العشوائي: {'مفعّل ✅' if st.shuffle else 'معطّل ❌'}", ephemeral=True)

    async def on_sep(self, interaction):
        await interaction.response.defer()

    # ---- أزرار عامة (مسموحة للجميع) ----
    async def on_favadd(self, interaction):
        await interaction.response.defer(ephemeral=True)
        st = get_state(self.gid)
        song = st.current
        if not song:
            await interaction.followup.send("❌ لا يوجد شيء قيد التشغيل.", ephemeral=True)
            return
        favs = load_favorites()
        uid = str(interaction.user.id)
        lst = favs.setdefault(uid, [])
        if any(x.get("url") == song.get("url") for x in lst):
            await interaction.followup.send("ℹ️ هذه الأغنية مضافة مسبقاً لمفضلتك.", ephemeral=True)
            return
        lst.append({
            "title": song.get("title"),
            "url": song.get("url"),
            "thumbnail": song.get("thumbnail"),
            "webpage_url": song.get("webpage_url"),
        })
        save_favorites(favs)
        await interaction.followup.send("❤️ تم حفظ الأغنية في مفضلتك.", ephemeral=True)

    async def on_favview(self, interaction):
        view = FavView(interaction.user.id)
        if not load_favorites().get(str(interaction.user.id)):
            await interaction.response.send_message("📂 مفضلتك فارغة. اضغط ❤️ على أغنية لتحفظها.",
                                                   ephemeral=True)
            return
        await interaction.response.send_message("📂 **مفضلاتك:**", view=view, ephemeral=True)

    async def on_rate(self, interaction):
        st = get_state(self.gid)
        song = st.current
        if not song:
            await interaction.response.send_message("❌ لا يوجد شيء قيد التشغيل.", ephemeral=True)
            return
        await interaction.response.send_message("⭐ قيّم الأغنية (1-5):",
                                                view=StarView(self.gid, song_key(song)),
                                                ephemeral=True)

    async def on_top1(self, interaction):
        await interaction.response.defer()
        await send_top(interaction.guild, interaction.channel, "plays")

    async def on_top2(self, interaction):
        await interaction.response.defer()
        await send_top(interaction.guild, interaction.channel, "rating")

    async def on_lyrics(self, interaction):
        await interaction.response.defer(ephemeral=True)
        st = get_state(self.gid)
        song = st.current
        if not song:
            await interaction.followup.send("❌ لا يوجد شيء قيد التشغيل.", ephemeral=True)
            return
        lyrics = fetch_lyrics(song.get("title", ""))
        if lyrics:
            for i in range(0, len(lyrics), 1800):
                await interaction.followup.send(f"📝 **{song.get('title')}**\n```{lyrics[i:i+1800]}```")
        else:
            await interaction.followup.send("❌ لم يتم العثور على كلمات لهذه الأغنية.", ephemeral=True)


# ======================================================================
# عرض التقييم بالنجوم / Star rating view
# ======================================================================
class StarView(discord.ui.View):
    def __init__(self, gid, key):
        super().__init__(timeout=60)
        self.gid = gid
        self.key = key
        for i in range(1, 6):
            b = discord.ui.Button(label="⭐" * i, custom_id=f"star{i}", row=0,
                                  style=discord.ButtonStyle.success)
            val = i

            async def cb(interaction, v=val):
                await self.rate(interaction, v)
            b.callback = cb
            self.add_item(b)

    async def rate(self, interaction, value):
        st = get_state(self.gid)
        song = st.current
        if not song:
            song = {"webpage_url": self.key, "title": self.key, "url": self.key}
        record_rating(song, interaction.user.id, value)
        await interaction.response.send_message(f"⭐ تم تقييم الأغنية: {value}/5", ephemeral=True)


# ======================================================================
# عرض البحث / Search view
# ======================================================================
class SearchView(discord.ui.View):
    def __init__(self, entries, page=0):
        super().__init__(timeout=120)
        self.entries = entries
        self.page = page
        self.render()

    def render(self):
        self.clear_items()
        per = 5
        pages = max(1, (len(self.entries) + per - 1) // per)
        self.page = min(self.page, pages - 1)
        start = self.page * per
        for i, e in enumerate(self.entries[start:start + per]):
            b = discord.ui.Button(label=(e.get("title") or "أغنية")[:80],
                                  custom_id=f"s{start + i}", row=0,
                                  style=discord.ButtonStyle.secondary)
            idx = start + i

            async def cb(interaction, ix=idx):
                await self.play(interaction, ix)
            b.callback = cb
            self.add_item(b)
        if pages > 1:
            prev = discord.ui.Button(emoji="⬅️", custom_id="sprev", row=1)
            nxt = discord.ui.Button(emoji="➡️", custom_id="snext", row=1)
            prev.callback = lambda i: self.nav(i, -1)
            nxt.callback = lambda i: self.nav(i, 1)
            self.add_item(prev)
            self.add_item(nxt)

    async def play(self, interaction, idx):
        await interaction.response.defer()
        e = self.entries[idx]
        e["requested_by"] = interaction.user.mention
        await play_request(interaction.guild.id, interaction.user, [e], interaction.channel)
        await interaction.followup.send(f"▶️ تشغيل: {e.get('title')}", ephemeral=True)

    async def nav(self, interaction, d):
        self.page += d
        self.render()
        await interaction.response.edit_message(view=self)


# ======================================================================
# عرض المفضلة / Favorites view
# ======================================================================
class FavView(discord.ui.View):
    def __init__(self, uid, page=0, delete_mode=False):
        super().__init__(timeout=180)
        self.uid = uid
        self.page = page
        self.delete_mode = delete_mode
        self.render()

    def render(self):
        self.clear_items()
        favs = load_favorites().get(str(self.uid), [])
        per = 5
        pages = max(1, (len(favs) + per - 1) // per)
        self.page = min(self.page, pages - 1)
        start = self.page * per
        for i, s in enumerate(favs[start:start + per]):
            label = (s.get("title") or "أغنية")[:70]
            if self.delete_mode:
                b = discord.ui.Button(label="🗑 " + label, custom_id=f"fd{start + i}", row=0,
                                      style=discord.ButtonStyle.danger)
            else:
                b = discord.ui.Button(label="▶ " + label, custom_id=f"fp{start + i}", row=0,
                                      style=discord.ButtonStyle.secondary)
            idx = start + i

            async def cb(interaction, ix=idx):
                await self.on_song(interaction, ix)
            b.callback = cb
            self.add_item(b)
        if pages > 1:
            prev = discord.ui.Button(emoji="⬅️", custom_id="fprev", row=1)
            nxt = discord.ui.Button(emoji="➡️", custom_id="fnext", row=1)
            prev.callback = lambda i: self.nav(i, -1)
            nxt.callback = lambda i: self.nav(i, 1)
            self.add_item(prev)
            self.add_item(nxt)
        # أزرار الإجراءات
        playall = discord.ui.Button(label="▶️ تشغيل الكل", custom_id="fall", row=2,
                                    style=discord.ButtonStyle.success)
        playall.callback = self.on_play_all
        self.add_item(playall)
        toggle = discord.ui.Button(
            label="🗑 وضع المسح" if not self.delete_mode else "✅ إلغاء المسح",
            custom_id="ftoggle", row=2, style=discord.ButtonStyle.secondary)
        toggle.callback = self.on_toggle
        self.add_item(toggle)
        close = discord.ui.Button(label="إغلاق", custom_id="fclose", row=2,
                                  style=discord.ButtonStyle.danger)
        close.callback = self.on_close
        self.add_item(close)

    async def on_song(self, interaction, idx):
        favs = load_favorites().get(str(self.uid), [])
        if idx >= len(favs):
            return
        if self.delete_mode:
            favs.pop(idx)
            all_favs = load_favorites()
            all_favs[str(self.uid)] = favs
            save_favorites(all_favs)
            new = FavView(self.uid, self.page, self.delete_mode)
            await interaction.response.edit_message(view=new)
            return
        await interaction.response.defer()
        s = favs[idx]
        song = normalize_entry(s)
        song["requested_by"] = interaction.user.mention
        await play_request(interaction.guild.id, interaction.user, [song], interaction.channel)
        await interaction.followup.send(f"▶️ تشغيل من المفضلة: {s.get('title')}", ephemeral=True)

    async def on_play_all(self, interaction):
        favs = load_favorites().get(str(self.uid), [])
        if not favs:
            await interaction.response.send_message("مفضلتك فارغة.", ephemeral=True)
            return
        await interaction.response.defer()
        songs = []
        for s in favs:
            song = normalize_entry(s)
            song["requested_by"] = interaction.user.mention
            songs.append(song)
        await play_request(interaction.guild.id, interaction.user, songs, interaction.channel)
        await interaction.followup.send(f"▶️ تشغيل كل المفضلة ({len(songs)})", ephemeral=True)

    async def on_toggle(self, interaction):
        self.delete_mode = not self.delete_mode
        self.render()
        await interaction.response.edit_message(view=self)

    async def on_close(self, interaction):
        await interaction.response.edit_message(view=None, content="🔒 تم الإغلاق.")

    async def nav(self, interaction, d):
        self.page += d
        self.render()
        await interaction.response.edit_message(view=self)


# ======================================================================
# عرض التوب (الأكثر تشغيلاً / الأعلى تقييماً) / Top view
# ======================================================================
class TopView(discord.ui.View):
    def __init__(self, kind, page=0):
        super().__init__(timeout=120)
        self.kind = kind
        self.page = page
        self.data = build_top_data(kind)
        self.embed = None
        self.render()

    def render(self):
        self.clear_items()
        if not self.data:
            self.embed = discord.Embed(title="📊 الإحصائيات", description="لا توجد بيانات بعد.",
                                       color=discord.Color.gold())
            return
        # القاعدة: 10 أغاني، وإذا كانت العاشرة (الأخيرة) > 50 تظهر 20 مع تالي/سابق
        limit = 20 if (len(self.data) >= 10 and self.data[9][2] > 50) else 10
        total_shown = min(limit, len(self.data))
        pages = max(1, (total_shown + 9) // 10)
        self.page = min(self.page, pages - 1)
        start = self.page * 10
        chunk = self.data[start:start + 10]

        title = "🏆 الأكثر تشغيلاً" if self.kind == "plays" else "⭐ الأعلى تقييماً"
        embed = discord.Embed(title=title, color=discord.Color.gold())
        lines = []
        for i, (k, name, val) in enumerate(chunk, start=start + 1):
            unit = "تشغيل" if self.kind == "plays" else "تقييم"
            lines.append(f"`{i:02d}`. **{name[:60]}** — {val} {unit}")
        embed.description = "\n".join(lines) or "—"
        embed.set_footer(text=f"الصفحة {self.page + 1}/{pages} • إحصائيات عامة لكل السيرفرات")
        self.embed = embed

        if pages > 1:
            prev = discord.ui.Button(emoji="⬅️", custom_id="tprev", row=0)
            nxt = discord.ui.Button(emoji="➡️", custom_id="tnext", row=0)
            prev.callback = lambda i: self.nav(i, -1)
            nxt.callback = lambda i: self.nav(i, 1)
            self.add_item(prev)
            self.add_item(nxt)
        close = discord.ui.Button(label="إغلاق", custom_id="tclose", row=1,
                                  style=discord.ButtonStyle.danger)
        close.callback = self.on_close
        self.add_item(close)

    async def nav(self, interaction, d):
        self.page += d
        self.render()
        await interaction.response.edit_message(embed=self.embed, view=self)

    async def on_close(self, interaction):
        await interaction.response.edit_message(view=None, content="🔒 تم الإغلاق.")


async def send_top(guild, channel, kind):
    view = TopView(kind)
    if not view.data:
        await safe_send(channel, "📊 لا توجد إحصائيات كافية بعد.")
        return
    await channel.send(embed=view.embed, view=view)


# ======================================================================
# حماية المكالمة / Protection
# ======================================================================
LOG_NAMES = {"log", "logs", "bot-log", "سجل", "روم-لوج", "mod-log"}


async def get_log_channel(guild):
    if not guild:
        return None
    for c in guild.text_channels:
        if c.name.lower() in LOG_NAMES:
            return c
    # محاولة إنشاء روم لوگ
    try:
        return await guild.create_text_channel("bot-log")
    except Exception:
        return None


async def log_event(guild, text):
    ch = get_log_channel(guild)
    if ch:
        await safe_send(ch, f"🛡️ {text}")


def inc_offense(gid, uid):
    s = load_stats()
    o = s.setdefault("offenses", {}).setdefault(str(gid), {})
    o[str(uid)] = o.get(str(uid), 0) + 1
    save_stats(s)
    return o[str(uid)]


def reset_offense(gid, uid):
    s = load_stats()
    s.setdefault("offenses", {}).get(str(gid), {}).pop(str(uid), None)
    save_stats(s)


async def punish(guild, author, channel, content):
    cnt = inc_offense(guild.id, author.id)
    mention = author.mention
    if cnt == 1:
        await safe_send(channel, f"⚠️ {mention} **تنبيه أول**: الرجاء الالتزام بأدب الحديث.")
        await log_event(guild, f"تنبيه أول لـ {author} ({author.id}) بسبب: {content[:100]}")
    elif cnt == 2:
        try:
            await author.timeout(discord.utils.utcnow() + timedelta(minutes=10), reason="شتم/كلمة سيئة")
        except Exception as e:
            log.warning("timeout failed: %s", e)
        await safe_send(channel, f"🔇 {mention} **ميوت** (المرة الثانية).")
        await log_event(guild, f"ميوت {author} ({author.id}) 10 دقائق بسبب: {content[:100]}")
    else:
        try:
            await author.kick(reason="شتم متكرر")
        except Exception as e:
            log.warning("kick failed: %s", e)
        reset_offense(guild.id, author.id)
        await safe_send(channel, f"👢 {mention} **طرد** (المرة الثالثة).")
        await log_event(guild, f"طرد {author} ({author.id}) بسبب تكرار الشتم.")


def should_groq_mod(uid):
    now = time.time()
    last = MOD_COOLDOWN.get(uid, 0)
    if now - last < 10:
        return False
    MOD_COOLDOWN[uid] = now
    return True


async def moderate_message(message):
    if message.author.bot:
        return
    text = (message.content or "").lower()
    if not text:
        return
    words = load_words()
    hit = any(w and w in text for w in words)
    if not hit and GROQ and should_groq_mod(message.author.id):
        # فهم السب غير المباشر/العامي عبر Groq
        res = groq_chat(
            "هل تحتوي هذه الرسالة على شتم أو إهانة أو لغة سيئة (حتى لو كانت عامية أو غير مباشرة)؟ "
            "أجب بكلمة واحدة فقط: نعم أو لا.\n" + json.dumps(message.content, ensure_ascii=False))
        if res and res.strip().lower().startswith("نعم"):
            hit = True
    if hit:
        await punish(message.guild, message.author, message.channel, message.content)


# ======================================================================
# البوت / Bot
# ======================================================================
intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)


@bot.event
async def on_ready():
    log.info("تم تسجيل الدخول باسم %s", bot.user)
    for guild in bot.guilds:
        get_state(guild.id)
        if guild.id not in CONTROL_VIEWS:
            v = MusicControlView(guild.id)
            CONTROL_VIEWS[guild.id] = v
            bot.add_view(v)
    # تسجيل أزرار التوب/الكلمات كـ views دائمة لكل سيرفر (تُدار عبر dispatch)
    await bot.change_presence(activity=discord.Game(name="🎵 !مساعدة"))


@bot.event
async def on_message(message):
    if message.author.bot:
        return
    content = message.content.strip()
    low = content.lower()

    # الكشف عن الصراخ (heuristic) وخفض الصوت + تنبيه
    if os.getenv("SHOUT_DETECT", "0") == "1" and content and content.isupper() and len(content) > 15:
        st = get_state(message.guild.id)
        if st.voice and st.voice.source:
            st.voice.source.volume = 0.3
            st.volume = 0.3
        await safe_send(message.channel,
                        f"🔉 {message.author.mention} اترك صوتك أهدأ قليلاً، تم تخفيض الصوت.")

    # البادئات الطبيعية (بدون !)
    if low.startswith(("يوت", "youtube", "yt")):
        await handle_youtube_msg(message, content)
        return
    if low.startswith(("بحث", "search")):
        await handle_search_msg(message, content)
        return
    if low.startswith("توب التقييم"):
        await send_top(message.guild, message.channel, "rating")
        return
    if low.startswith(("توب الاغاني", "توب")):
        await send_top(message.guild, message.channel, "plays")
        return

    # الحماية من الشتم
    await moderate_message(message)
    await bot.process_commands(message)


@bot.event
async def on_voice_state_update(member, before, after):
    if member.bot:
        return
    gid = member.guild.id
    if before.channel is None and after.channel is not None:
        VOICE_JOIN[(gid, member.id)] = time.time()
        await log_event(member.guild, f"🟢 {member} دخل الروم الصوتي **{after.channel.name}**")
    elif before.channel is not None and after.channel is None:
        t = VOICE_JOIN.pop((gid, member.id), None)
        dur = int(time.time() - t) if t else 0
        await log_event(member.guild,
                        f"🔴 {member} غادر **{before.channel.name}** (الجلوس: {fmt_dur(dur)})")
    elif before.channel is not None and after.channel is not None and before.channel != after.channel:
        t = VOICE_JOIN.pop((gid, member.id), None)
        dur = int(time.time() - t) if t else 0
        VOICE_JOIN[(gid, member.id)] = time.time()
        await log_event(member.guild,
                        f"🔁 {member} انتقل من **{before.channel.name}** إلى **{after.channel.name}** "
                        f"(جلوس سابق: {fmt_dur(dur)})")


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("🚫 لا تملك الصلاحيات الكافية.")
    elif isinstance(error, commands.CommandNotFound):
        pass
    else:
        log.warning("command error: %s", error)


# ======================================================================
# معالجات البادئات الطبيعية / Natural handlers
# ======================================================================
async def handle_youtube_msg(message, content):
    q = re.sub(r"^(يوت|youtube|yt)\s*", "", content, flags=re.I).strip()
    if not q:
        await message.reply("✏️ اكتب اسم الأغنية بعد `يوت`.")
        return
    # تخمين الاسم الصحيح عبر Groq إن كان التلميح غامضاً
    if GROQ and (len(q) < 5 or any(w in q for w in ("اغنية", "أغنية", "مقطع", "شي", "مجهول", "زي", "شبه"))):
        g = groq_chat(
            "خمّن اسم الأغنية والمغني الصحيح من هذا التلميح الغامض. "
            "اكتب فقط 'اسم الأغنية - المغني':\n" + q)
        if g:
            q = g
    entries = get_song(q, limit=1)
    if not entries:
        await message.reply("❌ لم أجد نتائج لذلك التلميح.")
        return
    entries[0]["requested_by"] = message.author.mention
    await play_request(message.guild.id, message.author, entries, message.channel)
    await message.reply(f"▶️ تشغيل: **{entries[0]['title']}**")


async def handle_search_msg(message, content):
    q = re.sub(r"^(بحث|search)\s*", "", content, flags=re.I).strip()
    if not q:
        await message.reply("✏️ اكتب كلمة البحث بعد `بحث`.")
        return
    # وصف بدل اسم => Groq يقترح أغاني مشابهة
    if GROQ and len(q.split()) >= 3:
        g = groq_chat(
            f"اقترح 5 أغاني مشابهة لـ: {q}\nاكتب كل اقتراح في سطر بصيغة 'اسم الأغنية - المغني' فقط.")
        if g:
            q = g
    entries = get_song(q, limit=10)
    if not entries:
        await message.reply("❌ لا توجد نتائج.")
        return
    view = SearchView(entries)
    await message.reply("🔎 اختر أغنية:", view=view)


# ======================================================================
# الأوامر / Commands (عربي + إنجليزي)
# ======================================================================
@bot.command(name="play", aliases=["شغل", "تشغيل"])
async def play(ctx, *, query=None):
    ref = ctx.message.reference
    # الرد على رسالة فيها صوت أو رابط
    if ref:
        try:
            m = await ctx.channel.fetch_message(ref.message_id)
        except Exception:
            m = None
        if m:
            for att in m.attachments:
                if att.content_type and att.content_type.startswith("audio"):
                    songs = [{
                        "title": att.filename, "url": att.url, "webpage_url": att.url,
                        "thumbnail": None, "duration": 0, "requested_by": ctx.author.mention}]
                    await play_request(ctx.guild.id, ctx.author, songs, ctx.channel)
                    return
            url = extract_url(m.content)
            if url:
                entries = get_song(url, limit=1)
                if entries:
                    entries[0]["requested_by"] = ctx.author.mention
                    await play_request(ctx.guild.id, ctx.author, entries, ctx.channel)
                    return
    if not query:
        await ctx.send("✏️ اكتب اسم الأغنية أو رد على رسالة فيها صوت واكتب `!شغل`.")
        return
    entries = get_song(query, limit=1)
    if not entries:
        await ctx.send("❌ لم أجد نتائج.")
        return
    entries[0]["requested_by"] = ctx.author.mention
    await play_request(ctx.guild.id, ctx.author, entries, ctx.channel)


@bot.command(name="search", aliases=["بحث"])
async def search(ctx, *, query=None):
    if not query:
        await ctx.send("✏️ اكتب كلمة البحث.")
        return
    entries = get_song(query, limit=10)
    if not entries:
        await ctx.send("❌ لا توجد نتائج.")
        return
    view = SearchView(entries)
    await ctx.send("🔎 اختر أغنية:", view=view)


@bot.command(name="top", aliases=["توب", "توب_الاغاني"])
async def top(ctx):
    await send_top(ctx.guild, ctx.channel, "plays")


@bot.command(name="toprated", aliases=["توب_التقييم", "التقييم"])
async def toprated(ctx):
    await send_top(ctx.guild, ctx.channel, "rating")


@bot.command(name="myfav", aliases=["مفضلاتي", "مفضلتي"])
async def myfav(ctx):
    uid = str(ctx.author.id)
    favs = load_favorites().get(uid, [])
    if not favs:
        await ctx.send("📂 مفضلتك فارغة. اضغط ❤️ على أغنية لتحفظها.")
        return
    await ctx.send("📂 **مفضلاتك:**", view=FavView(uid))


@bot.command(name="dj_on", aliases=["ديجي_تفعيل", "تفعيل_ديجي"])
async def dj_on(ctx):
    if not is_privileged(ctx.guild.id, ctx.author):
        await ctx.send("🚫 هذا الأمر للمالك/المشرف/المطور فقط.")
        return
    cfg = server_settings(ctx.guild.id)
    cfg["dj_enabled"] = True
    _save_cfg(ctx.guild.id, cfg)
    await ctx.send("✅ تم تفعيل وضع DJ. التحكم مقصور على المالك + المطورين + الديجي المرفوعين.")


@bot.command(name="dj_off", aliases=["ديجي_تعطيل", "تعطيل_ديجي"])
async def dj_off(ctx):
    if not is_privileged(ctx.guild.id, ctx.author):
        await ctx.send("🚫 هذا الأمر للمالك/المشرف/المطور فقط.")
        return
    cfg = server_settings(ctx.guild.id)
    cfg["dj_enabled"] = False
    _save_cfg(ctx.guild.id, cfg)
    await ctx.send("❌ تم تعطيل وضع DJ. المشرفون يمكنهم التحكم بحرية.")


@bot.command(name="adddj", aliases=["رفع_ديجي"])
async def adddj(ctx, member: discord.Member):
    if not is_privileged(ctx.guild.id, ctx.author):
        await ctx.send("🚫 هذا الأمر للمالك/المشرف/المطور فقط.")
        return
    cfg = server_settings(ctx.guild.id)
    djs = cfg.setdefault("djs", [])
    if member.id in DEV_IDS or member.id == ctx.guild.owner_id:
        await ctx.send("ℹ️ هذا العضو مطور/مالك أصلاً ويملك صلاحية التحكم.")
        return
    if member.id not in djs:
        djs.append(member.id)
        _save_cfg(ctx.guild.id, cfg)
    await ctx.send(f"🎧 تم رفع {member.mention} كـ DJ.")


@bot.command(name="removedj", aliases=["تنزيل_ديجي"])
async def removedj(ctx, member: discord.Member):
    if not is_privileged(ctx.guild.id, ctx.author):
        await ctx.send("🚫 هذا الأمر للمالك/المشرف/المطور فقط.")
        return
    cfg = server_settings(ctx.guild.id)
    djs = cfg.setdefault("djs", [])
    if member.id in djs:
        djs.remove(member.id)
        _save_cfg(ctx.guild.id, cfg)
    await ctx.send(f"🔻 تم تنزيل {member.mention} من DJ.")


def _save_cfg(gid, cfg):
    s = load_stats()
    s.setdefault("server_settings", {})[str(gid)] = cfg
    save_stats(s)


@bot.command(name="summary", aliases=["تلخيص", "ملخص"])
async def summary(ctx, limit: int = 100):
    if not GROQ:
        await ctx.send("❌ مفتاح GROQ_API_KEY غير مضبوط.")
        return
    msgs = []
    async for m in ctx.channel.history(limit=min(limit, 200), oldest_first=False):
        if m.author.bot:
            continue
        if m.content.strip():
            msgs.append(f"{m.author.display_name}: {m.content}")
    if not msgs:
        await ctx.send("ℹ️ لا يوجد شيء لتلخيصه.")
        return
    text = "\n".join(reversed(msgs[-limit:]))
    res = groq_chat(
        f"لخّص ما حدث في هذه المحادثة/المكالمة بشكل مختصر ومنظم بالعربية:\n{text}",
        system="أنت مساعد يلخص المحادثات والنقاشات.")
    if res:
        await ctx.send(f"📝 **ملخص:**\n{res}")
    else:
        await ctx.send("❌ تعذر التلخيص.")


@bot.command(name="help", aliases=["مساعدة", "اوامر"])
async def help_cmd(ctx):
    embed = discord.Embed(title="🎵 أوامر البوت الموسيقي", color=discord.Color.blurple())
    embed.add_field(name="التشغيل", value=(
        "`!شغل اسم الأغنية` / `!play` — تشغيل\n"
        "`يوت اسم/تلميح` — تشغيل سريع (يستخدم Groq إن لزم)\n"
        "`بحث كلمة` — بحث بأزرار (5 نتائج)\n"
        "الرد على رسالة صوت/رابط + `!شغل`"), inline=False)
    embed.add_field(name="نظام DJ", value=(
        "`!ديجي_تفعيل` / `!ديجي_تعطيل`\n"
        "`!رفع_ديجي @عضو` / `!تنزيل_ديجي @عضو`"), inline=False)
    embed.add_field(name="المفضلة والتوب", value=(
        "`!مفضلاتي` — عرض المفضلة\n"
        "`!توب` — الأكثر تشغيلاً | `!توب_التقييم` — الأعلى تقييماً\n"
        "❤️/💟 مفضلة • ⭐ تقييم • [1][2][3] من لوحة التشغيل"), inline=False)
    embed.add_field(name="الذكاء الاصطناعي", value=(
        "`!تلخيص` — تلخيص المحادثة عبر Groq"), inline=False)
    await ctx.send(embed=embed)


@bot.command(name="leave", aliases=["اخرج", "غادر", "اقلع"])
async def leave(ctx):
    if not can_control(ctx.guild.id, ctx.author):
        await ctx.send("🚫 وضع DJ مفعّل وليس لديك صلاحية.")
        return
    st = get_state(ctx.guild.id)
    st.manual_stop = True
    st.queue.clear()
    st.history.clear()
    if st.voice and st.voice.is_connected():
        await st.voice.disconnect()
    st.current = None
    await ctx.send("👋 وداعاً.")


# ======================================================================
# التشغيل / Run
# ======================================================================
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        log.error("DISCORD_TOKEN غير مضبوط. عيّنه في ملف .env أو متغيرات البيئة.")
    else:
        bot.run(DISCORD_TOKEN)
