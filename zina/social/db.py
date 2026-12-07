"""قاعدة بيانات نايا: ملف مستقل (social.sqlite3) — ما نلمس zina.sqlite3 أبداً.

كل جدول مربوط برقم القروب، فمعلومات قروب ما تختلط بقروب ثاني.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import aiosqlite

from zina.social import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_groups(
  chat_id INTEGER PRIMARY KEY,
  enabled INTEGER NOT NULL DEFAULT 0,
  activity_level TEXT NOT NULL DEFAULT 'medium',
  updated_by INTEGER,
  updated_at INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE TABLE IF NOT EXISTS social_activity(
  chat_id INTEGER NOT NULL,
  hour INTEGER NOT NULL,              -- رقم الساعة (الوقت بالثواني ÷ 3600)
  messages INTEGER NOT NULL DEFAULT 0,
  speakers INTEGER NOT NULL DEFAULT 0,
  replies INTEGER NOT NULL DEFAULT 0, -- ردود الأعضاء على بعض (مقياس التفاعل الحقيقي)
  joins INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(chat_id, hour)
);
CREATE TABLE IF NOT EXISTS social_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  actor INTEGER,
  action TEXT NOT NULL,
  created_at INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE INDEX IF NOT EXISTS idx_social_audit_chat ON social_audit(chat_id, id);
-- أسماء الأعضاء بحروف عادية (اللي قالوها بأنفسهم «اسمي ...») — دائمة
CREATE TABLE IF NOT EXISTS social_people(
  user_id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'self',
  updated_at INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);
-- ذاكرة محادثة نايا مع كل عضو بكل قروب (أسبوع، وآخر 12 تبادل بس)
CREATE TABLE IF NOT EXISTS social_dialogue(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  role TEXT NOT NULL,                 -- user / naya
  text TEXT NOT NULL,
  at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_dialogue_user ON social_dialogue(chat_id, user_id, id);
CREATE INDEX IF NOT EXISTS idx_social_dialogue_at ON social_dialogue(at);
-- مواقف نايا مع الأعضاء (مين نرفزها وليش) — أسبوع
CREATE TABLE IF NOT EXISTS social_mood(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL,
  at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_mood_chat ON social_mood(chat_id, at);
-- السوالف اللي فتحتها نايا لحالها (عشان ما تكرر، وتعرف وش ينجح بكل قروب) — 30 يوم
CREATE TABLE IF NOT EXISTS social_initiatives(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  topic TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT '',
  message_id INTEGER,
  answered INTEGER NOT NULL DEFAULT 0,
  at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_initiatives_chat ON social_initiatives(chat_id, at);
-- ذاكرة القروب الطويلة: ملخص دوري قصير (سوالف، نكت، جو القروب) — بدون نص رسائل الأعضاء
CREATE TABLE IF NOT EXISTS social_group_memory(
  chat_id INTEGER PRIMARY KEY,
  summary TEXT NOT NULL DEFAULT '',
  lines INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL DEFAULT 0
);
-- فعاليات القروب (مع أو ضد، فريق ضد فريق، خمن المشهور، من معنا، ملك الضحك) — النتيجة بس
CREATE TABLE IF NOT EXISTS social_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  started_by INTEGER NOT NULL DEFAULT 0,   -- 0 = نايا بدأتها لحالها
  started_at INTEGER NOT NULL,
  ended_at INTEGER NOT NULL,
  participants INTEGER NOT NULL DEFAULT 0,
  detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_social_events_chat ON social_events(chat_id, started_at);
-- نقاط الفعاليات لكل عضو (تتحول لنجوم في «نجوم القروب» بالمرحلة 5)
CREATE TABLE IF NOT EXISTS social_event_points(
  event_id INTEGER NOT NULL,
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  points INTEGER NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_event_points_chat ON social_event_points(chat_id, at);
-- «نجوم القروب»: لكل عضو باليوم (أرقام بس): رسائل، ردود على أعضاء، نجوم التفاعل — 100 يوم
CREATE TABLE IF NOT EXISTS social_member_days(
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  day INTEGER NOT NULL,                    -- رقم اليوم بتوقيت القروب
  msgs INTEGER NOT NULL DEFAULT 0,
  replies INTEGER NOT NULL DEFAULT 0,
  stars INTEGER NOT NULL DEFAULT 0,
  name TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(chat_id, user_id, day)
);
CREATE INDEX IF NOT EXISTS idx_social_member_days_day ON social_member_days(chat_id, day);
-- أوسمة نجوم الأسبوع/الشهر (دائمة)
CREATE TABLE IF NOT EXISTS social_badges(
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  badge TEXT NOT NULL,
  period TEXT NOT NULL,
  rank INTEGER NOT NULL,
  stars INTEGER NOT NULL DEFAULT 0,
  at INTEGER NOT NULL,
  UNIQUE(chat_id, period, rank)
);
CREATE INDEX IF NOT EXISTS idx_social_badges_user ON social_badges(chat_id, user_id);
-- الفترات اللي انعلنت (نجوم الأسبوع/الشهر، والتقارير) عشان ما تتكرر بعد إعادة التشغيل
CREATE TABLE IF NOT EXISTS social_awards(
  chat_id INTEGER NOT NULL,
  period TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  at INTEGER NOT NULL,
  PRIMARY KEY(chat_id, period)
);
-- اللي طلبوا تقرير القروب بالخاص (بطلبهم بس)
CREATE TABLE IF NOT EXISTS social_report_subs(
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY(chat_id, user_id)
);
-- إعدادات صغيرة لكل قروب (مثل: «نايا غادري» مفتوح للأعضاء)
CREATE TABLE IF NOT EXISTS social_chat_flags(
  chat_id INTEGER NOT NULL,
  flag TEXT NOT NULL,
  value INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(chat_id, flag)
);
"""

# أعمدة جديدة لجداول موجودة (إضافة بس — ما نغير ولا نحذف شي)
COLUMNS = (
    ("social_groups", "initiatives", "INTEGER NOT NULL DEFAULT 1"),   # ما عاد يُستخدم (تشغيل القروب دايم مع نايا)
    ("social_groups", "memory", "INTEGER NOT NULL DEFAULT 1"),
)


async def _add_columns(conn) -> None:
    for table, column, kind in COLUMNS:
        cur = await conn.execute(f"PRAGMA table_info({table})")
        if column not in {row[1] for row in await cur.fetchall()}:
            await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

_READY: set[str] = set()
_INIT_LOCK = asyncio.Lock()


@asynccontextmanager
async def connect():
    path = config.db_path()
    if path not in _READY:
        async with _INIT_LOCK:
            if path not in _READY:
                async with aiosqlite.connect(path, timeout=5) as conn:
                    await conn.execute("PRAGMA journal_mode=WAL")
                    await conn.executescript(SCHEMA)
                    await _add_columns(conn)
                    await conn.commit()
                _READY.add(path)
    async with aiosqlite.connect(path, timeout=5) as conn:
        yield conn


async def execute(query: str, args=()) -> None:
    async with connect() as conn:
        await conn.execute(query, args)
        await conn.commit()


async def executemany(query: str, rows) -> None:
    async with connect() as conn:
        await conn.executemany(query, rows)
        await conn.commit()


async def one(query: str, args=()):
    async with connect() as conn:
        cur = await conn.execute(query, args)
        return await cur.fetchone()


async def all_rows(query: str, args=()):
    async with connect() as conn:
        cur = await conn.execute(query, args)
        return await cur.fetchall()


async def init() -> None:
    async with connect():
        pass
