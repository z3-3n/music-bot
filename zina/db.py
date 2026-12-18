import os
from contextlib import asynccontextmanager

import aiosqlite

from zina.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups_cfg(
 chat_id INTEGER PRIMARY KEY, welcome INTEGER DEFAULT 1, antiflood INTEGER DEFAULT 1,
 anti_links INTEGER DEFAULT 0, rules TEXT DEFAULT 'لا توجد قوانين مضافة بعد.'
);
CREATE TABLE IF NOT EXISTS roles(chat_id INTEGER, user_id INTEGER, role TEXT, PRIMARY KEY(chat_id,user_id));
CREATE TABLE IF NOT EXISTS extra_roles(chat_id INTEGER, user_id INTEGER, role TEXT, PRIMARY KEY(chat_id,user_id,role));
CREATE TABLE IF NOT EXISTS lookalike_file_ids(image_key TEXT PRIMARY KEY, file_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS group_bot_owner(chat_id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, set_by INTEGER, set_at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS warns(chat_id INTEGER, user_id INTEGER, count INTEGER DEFAULT 0, PRIMARY KEY(chat_id,user_id));
CREATE TABLE IF NOT EXISTS mute_permission_snapshots(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 permissions_json TEXT NOT NULL,
 until_date REAL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS filters(
 chat_id INTEGER, keyword TEXT, answer TEXT,
 content_type TEXT NOT NULL DEFAULT 'text', media_file_id TEXT,
 caption TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(chat_id,keyword)
);
CREATE TABLE IF NOT EXISTS points(chat_id INTEGER, user_id INTEGER, points INTEGER DEFAULT 0, PRIMARY KEY(chat_id,user_id));
CREATE INDEX IF NOT EXISTS idx_points_global_rank ON points(chat_id,points DESC,user_id);
CREATE TABLE IF NOT EXISTS app_migrations(
 name TEXT PRIMARY KEY,
 applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS profile_likes(
 target_user_id INTEGER NOT NULL,
 liker_user_id INTEGER NOT NULL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(target_user_id,liker_user_id)
);
CREATE INDEX IF NOT EXISTS idx_profile_likes_target ON profile_likes(target_user_id);
CREATE TABLE IF NOT EXISTS like_balance(user_id INTEGER PRIMARY KEY, bonus INTEGER NOT NULL DEFAULT 0, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS zeena_blocked_chats(chat_id INTEGER PRIMARY KEY, username TEXT, title TEXT, by_user INTEGER, at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS zeena_watched_chats(chat_id INTEGER PRIMARY KEY, title TEXT, by_user INTEGER, at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS bot_chat_status(chat_id INTEGER PRIMARY KEY, title TEXT, kind TEXT, status TEXT DEFAULT 'member', updated_at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS bot_private_blocks(user_id INTEGER PRIMARY KEY, at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS online_game_stats(user_id INTEGER, kind TEXT, plays INTEGER DEFAULT 0, wins INTEGER DEFAULT 0, PRIMARY KEY(user_id, kind));
CREATE TABLE IF NOT EXISTS usage_stats(kind TEXT, chat_id INTEGER, count INTEGER DEFAULT 0, last_at DATETIME DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind, chat_id));
CREATE TABLE IF NOT EXISTS zeena_blocked_refs(ref TEXT PRIMARY KEY, title TEXT, by_user INTEGER, at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS zeena_ignored_users(user_id INTEGER PRIMARY KEY, name TEXT, by_user INTEGER, at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS stats(chat_id INTEGER, user_id INTEGER, messages INTEGER DEFAULT 0, photos INTEGER NOT NULL DEFAULT 0, comments INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(chat_id,user_id));
CREATE TABLE IF NOT EXISTS group_bans(chat_id INTEGER, user_id INTEGER, name TEXT, username TEXT, actor INTEGER, created_at DATETIME DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(chat_id,user_id));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, actor INTEGER, action TEXT, target INTEGER, created_at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS votes(chat_id INTEGER, poll_id TEXT, user_id INTEGER, option_id INTEGER, PRIMARY KEY(chat_id,poll_id,user_id));
CREATE TABLE IF NOT EXISTS poll_registry(\n poll_id TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,\n question TEXT NOT NULL, options_json TEXT NOT NULL, poll_type TEXT NOT NULL,\n correct_option_id INTEGER, created_by INTEGER, created_at DATETIME DEFAULT CURRENT_TIMESTAMP\n);
CREATE TABLE IF NOT EXISTS command_locks(chat_id INTEGER, command TEXT, min_role TEXT NOT NULL, updated_by INTEGER, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(chat_id,command));
CREATE TABLE IF NOT EXISTS content_locks(
 chat_id INTEGER NOT NULL,
 content_type TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 0,
 updated_by INTEGER,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,content_type)
);
CREATE TABLE IF NOT EXISTS protection_prefs(
 chat_id INTEGER PRIMARY KEY,
 punishment TEXT NOT NULL DEFAULT 'restrict' CHECK(punishment IN ('restrict','kick')),
 updated_by INTEGER,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ai_settings(chat_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS ai_messages(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('user','assistant')),
 content TEXT NOT NULL,
 created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_messages_owner_time
 ON ai_messages(chat_id,user_id,created_at,id);
CREATE TABLE IF NOT EXISTS ai_chat_messages(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('user','assistant')),
 content TEXT NOT NULL,
 created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_chat_messages_owner_time
 ON ai_chat_messages(chat_id,user_id,created_at,id);
CREATE TABLE IF NOT EXISTS member_replies(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 keyword TEXT NOT NULL,
 content_type TEXT NOT NULL,
 content TEXT NOT NULL,
 caption TEXT NOT NULL DEFAULT '',
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS member_reply_settings(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1,
 with_photo INTEGER NOT NULL DEFAULT 1,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE INDEX IF NOT EXISTS idx_member_replies_keyword
 ON member_replies(chat_id,keyword);
CREATE TABLE IF NOT EXISTS whispers(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 group_id INTEGER NOT NULL,
 group_name TEXT NOT NULL DEFAULT '',
 sender_id INTEGER NOT NULL,
 recipient_id INTEGER NOT NULL,
 sender_name TEXT NOT NULL,
 sender_username TEXT,
 recipient_name TEXT NOT NULL,
 recipient_username TEXT,
 state TEXT NOT NULL,
 content_type TEXT,
 text_content TEXT NOT NULL DEFAULT '',
 media_file_id TEXT,
 caption TEXT NOT NULL DEFAULT '',
 entities_json TEXT NOT NULL DEFAULT '[]',
 pending_content_type TEXT,
 pending_text TEXT NOT NULL DEFAULT '',
 pending_media_file_id TEXT,
 pending_caption TEXT NOT NULL DEFAULT '',
 pending_entities_json TEXT NOT NULL DEFAULT '[]',
 notification_message_id INTEGER,
 group_notification_message_id INTEGER,
 group_warning_sent INTEGER NOT NULL DEFAULT 0,
 private_started_at REAL,
 read_message_id INTEGER,
 sent_at REAL,
 read_at REAL,
 expires_at REAL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_whispers_sender_state
 ON whispers(sender_id,state,id DESC);
CREATE INDEX IF NOT EXISTS idx_whispers_recipient_state
 ON whispers(recipient_id,state,id DESC);
CREATE TABLE IF NOT EXISTS random_whisper_cards(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 requester_id INTEGER NOT NULL,
 text_content TEXT NOT NULL,
 expires_at REAL NOT NULL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_random_whisper_cards_expiry
 ON random_whisper_cards(expires_at);
CREATE TABLE IF NOT EXISTS whisper_trail(
 whisper_id INTEGER NOT NULL,
 message_id INTEGER NOT NULL,
 PRIMARY KEY(whisper_id,message_id)
);
CREATE TABLE IF NOT EXISTS whisper_input_sessions(
 user_id INTEGER PRIMARY KEY,
 whisper_id INTEGER NOT NULL,
 created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS whisper_rate_settings(
 chat_id INTEGER PRIMARY KEY,
 per_minute INTEGER NOT NULL,
 updated_by INTEGER,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS whisper_public(
 whisper_id INTEGER PRIMARY KEY,
 max_viewers INTEGER,
 chosen INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS whisper_public_views(
 whisper_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 created_at REAL NOT NULL,
 PRIMARY KEY(whisper_id,user_id)
);
CREATE TABLE IF NOT EXISTS whisper_rate_exempt(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 user_name TEXT,
 added_by INTEGER,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS giveaways(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 created_by INTEGER NOT NULL,
 prize TEXT NOT NULL,
 winners_count INTEGER NOT NULL DEFAULT 1,
 ends_at REAL NOT NULL,
 status TEXT NOT NULL DEFAULT 'active',
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS command_aliases(
 chat_id INTEGER NOT NULL, alias TEXT NOT NULL, command TEXT NOT NULL, created_by INTEGER,
 PRIMARY KEY(chat_id,alias)
);
CREATE TABLE IF NOT EXISTS word_reactions(
 chat_id INTEGER NOT NULL, keyword TEXT NOT NULL, emoji TEXT NOT NULL, created_by INTEGER,
 PRIMARY KEY(chat_id,keyword)
);
CREATE TABLE IF NOT EXISTS giveaway_entries(
 giveaway_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 joined_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(giveaway_id,user_id)
);
CREATE TABLE IF NOT EXISTS audios(
 chat_id INTEGER NOT NULL,
 name TEXT NOT NULL,
 file_id TEXT NOT NULL,
 added_by INTEGER NOT NULL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,name)
);
CREATE TABLE IF NOT EXISTS banned_words(
 chat_id INTEGER NOT NULL,
 word TEXT NOT NULL,
 added_by INTEGER,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,word)
);
CREATE TABLE IF NOT EXISTS exemptions(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 granted_by INTEGER,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS special_replies(
 chat_id INTEGER NOT NULL,
 keyword TEXT NOT NULL,
 answer TEXT NOT NULL,
 created_by INTEGER NOT NULL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 responses_per_trigger INTEGER NOT NULL DEFAULT 1,
 PRIMARY KEY(chat_id,keyword)
);
CREATE TABLE IF NOT EXISTS markdown_replies(
 chat_id INTEGER NOT NULL,
 keyword TEXT NOT NULL,
 answer TEXT NOT NULL,
 created_by INTEGER NOT NULL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,keyword)
);
CREATE TABLE IF NOT EXISTS feature_settings(
 chat_id INTEGER NOT NULL,
 feature TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1,
 updated_by INTEGER,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,feature)
);
CREATE TABLE IF NOT EXISTS contact_additions(
 chat_id INTEGER NOT NULL,
 added_user_id INTEGER NOT NULL,
 added_by INTEGER NOT NULL,
 added_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,added_user_id)
);
CREATE INDEX IF NOT EXISTS idx_contact_additions_actor ON contact_additions(chat_id,added_by);
CREATE TABLE IF NOT EXISTS bot_subscribers(
 user_id INTEGER PRIMARY KEY,
 username TEXT,
 display_name TEXT,
 started_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS user_group_directory(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 username TEXT,
 display_name TEXT,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE INDEX IF NOT EXISTS idx_user_group_username ON user_group_directory(chat_id,username);
CREATE INDEX IF NOT EXISTS idx_user_group_user_updated ON user_group_directory(user_id,updated_at DESC);
CREATE TABLE IF NOT EXISTS points_ledger(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 delta INTEGER NOT NULL,
 reason TEXT NOT NULL,
 tx_key TEXT NOT NULL UNIQUE,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_points_ledger_user ON points_ledger(chat_id,user_id,id DESC);
CREATE TABLE IF NOT EXISTS developer_alert_destinations(
 scope TEXT NOT NULL CHECK(scope IN ('group','developers')),
 source_chat_id INTEGER NOT NULL,
 target_chat_id INTEGER NOT NULL,
 target_title TEXT NOT NULL,
 target_username TEXT,
 PRIMARY KEY(scope,source_chat_id)
);
CREATE TABLE IF NOT EXISTS global_sanctions(
 user_id INTEGER NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('ban','mute')),
 by_user INTEGER,
 at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(user_id,kind)
);
CREATE TABLE IF NOT EXISTS group_daily_reports(
 chat_id INTEGER NOT NULL,
 day INTEGER NOT NULL,
 PRIMARY KEY(chat_id,day)
);
CREATE TABLE IF NOT EXISTS group_alert_settings(
 chat_id INTEGER PRIMARY KEY,
 enabled INTEGER NOT NULL DEFAULT 1,
 updated_by INTEGER,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS developer_team(
 user_id INTEGER PRIMARY KEY,
 role TEXT NOT NULL,
 assigned_by INTEGER NOT NULL,
 assigned_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_developer_team_role ON developer_team(role);
CREATE TABLE IF NOT EXISTS developer_audit(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor INTEGER NOT NULL,
 target INTEGER NOT NULL,
 action TEXT NOT NULL,
 old_role TEXT,
 new_role TEXT,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_developer_audit_target ON developer_audit(target,id DESC);
CREATE TABLE IF NOT EXISTS game_sessions(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 game_name TEXT NOT NULL,
 question TEXT NOT NULL,
 answer TEXT NOT NULL,
 created_by INTEGER NOT NULL,
 winner_id INTEGER,
 reward INTEGER NOT NULL DEFAULT 5,
 status TEXT NOT NULL DEFAULT 'active',
 expires_at REAL NOT NULL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 completed_at DATETIME,
 options_json TEXT NOT NULL DEFAULT '[]',
 message_id INTEGER
);
-- أكثر من سؤال بنفس القروب بنفس الوقت (كل واحد يطلب سؤاله): القيد القديم «سؤال واحد للقروب»
-- ينشال في init_db (OBSOLETE_INDEXES)
CREATE INDEX IF NOT EXISTS idx_game_sessions_chat_status
 ON game_sessions(chat_id,status,expires_at);
CREATE TABLE IF NOT EXISTS ai_quiz_sessions(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 message_id INTEGER,
 created_by INTEGER NOT NULL,
 question TEXT,
 options_json TEXT,
 correct_option_id INTEGER,
 status TEXT NOT NULL DEFAULT 'generating'
   CHECK(status IN ('generating','active','completed','expired','failed','cancelled')),
 winner_id INTEGER,
 created_at REAL NOT NULL,
 expires_at REAL NOT NULL,
 completed_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_ai_quiz_per_group
 ON ai_quiz_sessions(chat_id) WHERE status IN ('generating','active');
CREATE INDEX IF NOT EXISTS idx_ai_quiz_sessions_expiry
 ON ai_quiz_sessions(status,expires_at);
CREATE TABLE IF NOT EXISTS ai_quiz_answers(
 quiz_id INTEGER NOT NULL REFERENCES ai_quiz_sessions(id) ON DELETE CASCADE,
 user_id INTEGER NOT NULL,
 option_id INTEGER NOT NULL,
 is_correct INTEGER NOT NULL,
 answered_at REAL NOT NULL,
 PRIMARY KEY(quiz_id,user_id)
);
CREATE TABLE IF NOT EXISTS xo_games(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 message_id INTEGER NOT NULL DEFAULT 0,
 board TEXT NOT NULL DEFAULT '---------',
 status TEXT NOT NULL DEFAULT 'waiting' CHECK(status IN ('waiting','active','finished','cancelled')),
 player_x INTEGER,
 player_o INTEGER,
 turn_user_id INTEGER,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 rows INTEGER NOT NULL DEFAULT 3,
 cols INTEGER NOT NULL DEFAULT 3,
 name_x TEXT,
 name_o TEXT,
 created_by INTEGER
);
-- أكثر من لعبة XO بنفس القروب بنفس الوقت: القيد القديم «لعبة وحدة للقروب» ينشال في init_db
CREATE INDEX IF NOT EXISTS idx_xo_games_chat_status ON xo_games(chat_id,status);
CREATE TABLE IF NOT EXISTS member_gender(
 user_id INTEGER PRIMARY KEY,
 gender TEXT NOT NULL CHECK(gender IN ('m','f')),
 updated_at REAL NOT NULL
);
"""

_ENSURED_GROUPS: set[tuple[str, int]] = set()
# قيود قديمة انشالت (فهارس بس — ما تمس أي بيانات): سؤال واحد/لعبة XO وحدة لكل قروب
OBSOLETE_INDEXES = ("idx_one_active_game_per_group", "idx_one_open_xo_game_per_group")


@asynccontextmanager
async def _connect():
    db = await aiosqlite.connect(DB_PATH, timeout=5)
    try:
        await db.execute("PRAGMA busy_timeout=5000")
        if DB_PATH != ":memory:":
            await db.execute("PRAGMA synchronous=NORMAL")
        yield db
    finally:
        await db.close()


async def init_db():
    # Persistent-volume mount points may not exist until the service starts.
    # Create the parent directory before SQLite attempts to open the database.
    if DB_PATH != ":memory:":
        parent = os.path.dirname(os.path.abspath(DB_PATH))
        os.makedirs(parent, exist_ok=True)
    async with _connect() as db:
        if DB_PATH != ":memory:":
            await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA)
        # Additive migrations keep existing SQLite volumes compatible.
        migrations = {
            "whispers": {
                "group_name": "TEXT NOT NULL DEFAULT ''",
                "entities_json": "TEXT NOT NULL DEFAULT '[]'",
                "pending_entities_json": "TEXT NOT NULL DEFAULT '[]'",
                "group_notification_message_id": "INTEGER",
                "group_warning_sent": "INTEGER NOT NULL DEFAULT 0",
                "private_started_at": "REAL",
                "locked": "INTEGER NOT NULL DEFAULT 0",
            },
            "filters": {
                "content_type": "TEXT NOT NULL DEFAULT 'text'",
                "media_file_id": "TEXT",
                "caption": "TEXT NOT NULL DEFAULT ''",
            },
            "special_replies": {
                "responses_per_trigger": "INTEGER NOT NULL DEFAULT 1",
            },
            "member_replies": {
                "special": "INTEGER NOT NULL DEFAULT 0",          # «اضف ردي مميز»: كلمته تشتغل حتى داخل جملة
            },
            "stats": {
                "photos": "INTEGER NOT NULL DEFAULT 0",
                "comments": "INTEGER NOT NULL DEFAULT 0",
            },
            "user_group_directory": {
                "display_name": "TEXT",
            },
            "game_sessions": {
                "options_json": "TEXT NOT NULL DEFAULT '[]'",
                "message_id": "INTEGER",
            },
            "xo_games": {
                "rows": "INTEGER NOT NULL DEFAULT 3",
                "cols": "INTEGER NOT NULL DEFAULT 3",
                "name_x": "TEXT",
                "name_o": "TEXT",
                "created_by": "INTEGER",
            },
        }
        for table, columns in migrations.items():
            cursor = await db.execute(f"PRAGMA table_info({table})")
            existing = {row[1] for row in await cursor.fetchall()}
            for column, definition in columns.items():
                if column not in existing:
                    await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        migration = await db.execute(
            "SELECT 1 FROM app_migrations WHERE name='global_points_v1'"
        )
        if not await migration.fetchone():
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                "CREATE TEMP TABLE IF NOT EXISTS _global_points_migration("
                "user_id INTEGER PRIMARY KEY,points INTEGER NOT NULL)"
            )
            await db.execute("DELETE FROM _global_points_migration")
            await db.execute(
                "INSERT INTO _global_points_migration(user_id,points) "
                "SELECT user_id,COALESCE(SUM(points),0) FROM points GROUP BY user_id"
            )
            await db.execute("DELETE FROM points")
            await db.execute(
                "INSERT INTO points(chat_id,user_id,points) "
                "SELECT 0,user_id,points FROM _global_points_migration"
            )
            await db.execute("DROP TABLE _global_points_migration")
            await db.execute("INSERT INTO app_migrations(name) VALUES('global_points_v1')")
        migration = await db.execute(
            "SELECT 1 FROM app_migrations WHERE name='exemptions_v1'"
        )
        if not await migration.fetchone():
            # «استثناء» used to be stored as a (super-powered) rank. Move it to
            # the exemptions table so it no longer grants any authority.
            await db.execute(
                "INSERT OR IGNORE INTO exemptions(chat_id,user_id) "
                "SELECT chat_id,user_id FROM roles WHERE role='استثناء'"
            )
            await db.execute("DELETE FROM roles WHERE role='استثناء'")
            await db.execute(
                "UPDATE command_locks SET min_role='مميز' WHERE min_role='استثناء'"
            )
            await db.execute("INSERT INTO app_migrations(name) VALUES('exemptions_v1')")
        migration = await db.execute(
            "SELECT 1 FROM app_migrations WHERE name='group_replies_off_v1'"
        )
        if not await migration.fetchone():
            # المرحلة 1 (منع الإزعاج): الردود العامة تنقفل بكل القروبات مرة وحدة؛
            # المالك يقدر يرجعها لقروبه بـ «تفعيل الردود العامة».
            await db.execute("DELETE FROM feature_settings WHERE feature='group_replies'")
            await db.execute("INSERT INTO app_migrations(name) VALUES('group_replies_off_v1')")
        await db.execute("DELETE FROM ai_messages WHERE created_at < (strftime('%s','now') - 604800)")
        await db.commit()
    # اتصال جديد بدون أوامر مفتوحة (DROP ما يمشي وفيه استعلام شغال على نفس الاتصال)
    async with aiosqlite.connect(DB_PATH, timeout=5) as db:
        await db.execute("PRAGMA busy_timeout=5000")
        for index in OBSOLETE_INDEXES:
            await (await db.execute(f"DROP INDEX IF EXISTS {index}")).close()
        await db.commit()

async def execute(query, args=()):
    async with _connect() as db:
        cur = await db.execute(query, args)
        await db.commit()
        return cur

async def one(query, args=()):
    async with _connect() as db:
        cur = await db.execute(query, args)
        return await cur.fetchone()

async def all_rows(query, args=()):
    async with _connect() as db:
        cur = await db.execute(query, args)
        return await cur.fetchall()

async def record_group_message(
    chat_id: int,
    user_id: int,
    username: str | None,
    display_name: str,
    *,
    photo: bool = False,
    comment: bool = False,
):
    """Persist member recency and optional media counters with one SQLite transaction."""
    async with _connect() as db:
        await db.execute(
            "INSERT INTO user_group_directory(chat_id,user_id,username,display_name) "
            "VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET "
            "username=excluded.username,display_name=excluded.display_name,updated_at=CURRENT_TIMESTAMP",
            (chat_id, user_id, username, display_name),
        )
        if photo:
            await db.execute(
                "INSERT INTO stats(chat_id,user_id,photos) VALUES(?,?,1) "
                "ON CONFLICT(chat_id,user_id) DO UPDATE SET photos=photos+1",
                (chat_id, user_id),
            )
        if comment:
            await db.execute(
                "INSERT INTO stats(chat_id,user_id,comments) VALUES(?,?,1) "
                "ON CONFLICT(chat_id,user_id) DO UPDATE SET comments=comments+1",
                (chat_id, user_id),
            )
        await db.commit()


async def ensure_group(chat_id):
    key = (DB_PATH, int(chat_id))
    if key in _ENSURED_GROUPS:
        return
    await execute("INSERT OR IGNORE INTO groups_cfg(chat_id) VALUES(?)", (chat_id,))
    _ENSURED_GROUPS.add(key)
