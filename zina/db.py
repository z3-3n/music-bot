import os
import aiosqlite
from zina.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups_cfg(
 chat_id INTEGER PRIMARY KEY, welcome INTEGER DEFAULT 1, antiflood INTEGER DEFAULT 1,
 anti_links INTEGER DEFAULT 0, rules TEXT DEFAULT 'لا توجد قوانين مضافة بعد.'
);
CREATE TABLE IF NOT EXISTS roles(chat_id INTEGER, user_id INTEGER, role TEXT, PRIMARY KEY(chat_id,user_id));
CREATE TABLE IF NOT EXISTS warns(chat_id INTEGER, user_id INTEGER, count INTEGER DEFAULT 0, PRIMARY KEY(chat_id,user_id));
CREATE TABLE IF NOT EXISTS mute_permission_snapshots(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 permissions_json TEXT NOT NULL,
 until_date REAL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS filters(chat_id INTEGER, keyword TEXT, answer TEXT, PRIMARY KEY(chat_id,keyword));
CREATE TABLE IF NOT EXISTS points(chat_id INTEGER, user_id INTEGER, points INTEGER DEFAULT 0, PRIMARY KEY(chat_id,user_id));
CREATE TABLE IF NOT EXISTS stats(chat_id INTEGER, user_id INTEGER, messages INTEGER DEFAULT 0, PRIMARY KEY(chat_id,user_id));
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
CREATE INDEX IF NOT EXISTS idx_member_replies_keyword
 ON member_replies(chat_id,keyword);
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
CREATE TABLE IF NOT EXISTS special_replies(
 chat_id INTEGER NOT NULL,
 keyword TEXT NOT NULL,
 answer TEXT NOT NULL,
 created_by INTEGER NOT NULL,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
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
CREATE TABLE IF NOT EXISTS user_group_directory(
 chat_id INTEGER NOT NULL,
 user_id INTEGER NOT NULL,
 username TEXT,
 updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat_id,user_id)
);
CREATE INDEX IF NOT EXISTS idx_user_group_username ON user_group_directory(chat_id,username);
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
 completed_at DATETIME
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_game_per_group
 ON game_sessions(chat_id) WHERE status='active';
CREATE INDEX IF NOT EXISTS idx_game_sessions_chat_status
 ON game_sessions(chat_id,status,expires_at);
CREATE TABLE IF NOT EXISTS xo_games(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL,
 message_id INTEGER NOT NULL DEFAULT 0,
 board TEXT NOT NULL DEFAULT '---------',
 status TEXT NOT NULL DEFAULT 'waiting' CHECK(status IN ('waiting','active','finished','cancelled')),
 player_x INTEGER,
 player_o INTEGER,
 turn_user_id INTEGER,
 created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_open_xo_game_per_group
 ON xo_games(chat_id) WHERE status IN ('waiting','active');
"""

async def init_db():
    # Persistent-volume mount points may not exist until the service starts.
    # Create the parent directory before SQLite attempts to open the database.
    if DB_PATH != ":memory:":
        parent = os.path.dirname(os.path.abspath(DB_PATH))
        os.makedirs(parent, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.execute("DELETE FROM ai_messages WHERE created_at < (strftime('%s','now') - 604800)")
        await db.commit()

async def execute(query, args=()):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(query, args)
        await db.commit()
        return cur

async def one(query, args=()):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(query, args)
        return await cur.fetchone()

async def all_rows(query, args=()):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(query, args)
        return await cur.fetchall()

async def ensure_group(chat_id):
    await execute("INSERT OR IGNORE INTO groups_cfg(chat_id) VALUES(?)", (chat_id,))
