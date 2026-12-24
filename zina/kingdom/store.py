"""قاعدة ZEENA KINGDOM: ملف مستقل kingdom.sqlite3 داخل gamehub_data (مستثنى من git) — جداول zk_* بس.

ما تلمس قاعدة زينا (البنك/النقاط) ولا gamehub.sqlite3 حق ZEENA PLAY.
الترقيات مرقّمة (zk_meta.schema) وكلها CREATE ... IF NOT EXISTS أو ALTER ADD — بدون حذف بيانات أبداً.
"""
from __future__ import annotations

import json
from pathlib import Path

import aiosqlite

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
CREATE TABLE IF NOT EXISTS zk_worlds (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL,
    seed    INTEGER NOT NULL,
    width   INTEGER NOT NULL,
    height  INTEGER NOT NULL,
    created REAL NOT NULL,
    status  TEXT NOT NULL DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS zk_players (
    uid       INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    created   REAL NOT NULL,
    last_seen REAL NOT NULL,
    banned    INTEGER NOT NULL DEFAULT 0,
    ban_reason TEXT NOT NULL DEFAULT '',
    seen      TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS zk_kingdoms (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    world    INTEGER NOT NULL,
    owner    INTEGER NOT NULL,
    name     TEXT NOT NULL,
    name_key TEXT NOT NULL,
    emblem   TEXT NOT NULL,
    color    TEXT NOT NULL,
    faction  TEXT NOT NULL,
    x        INTEGER NOT NULL,
    y        INTEGER NOT NULL,
    level    INTEGER NOT NULL DEFAULT 1,
    created  REAL NOT NULL,
    tick     REAL NOT NULL,
    protect_until REAL NOT NULL,
    gold REAL NOT NULL, wood REAL NOT NULL, stone REAL NOT NULL,
    food REAL NOT NULL, iron REAL NOT NULL, gems REAL NOT NULL,
    UNIQUE (world, owner),
    UNIQUE (world, name_key),
    UNIQUE (world, x, y)
);
CREATE INDEX IF NOT EXISTS zk_kingdoms_faction ON zk_kingdoms(world, faction);
CREATE TABLE IF NOT EXISTS zk_buildings (
    kingdom INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    level   INTEGER NOT NULL,
    PRIMARY KEY (kingdom, kind)
);
CREATE TABLE IF NOT EXISTS zk_units (
    kingdom INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    count   INTEGER NOT NULL,
    PRIMARY KEY (kingdom, kind)
);
CREATE TABLE IF NOT EXISTS zk_events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kingdom INTEGER NOT NULL,
    at      REAL NOT NULL,
    kind    TEXT NOT NULL,
    data    TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS zk_events_kingdom ON zk_events(kingdom, at);
CREATE TABLE IF NOT EXISTS zk_requests (
    uid    INTEGER NOT NULL,
    rid    TEXT NOT NULL,
    at     REAL NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY (uid, rid)
);
CREATE INDEX IF NOT EXISTS zk_requests_at ON zk_requests(at);
CREATE TABLE IF NOT EXISTS zk_ops (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     REAL NOT NULL,
    uid    INTEGER NOT NULL,
    action TEXT NOT NULL,
    data   TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS zk_ops_uid ON zk_ops(uid, at);
"""),
    # المرحلة 2: طابور تطوير المباني (كل مبنى تطوير واحد بنفس الوقت؛ عدد الخانات من القلعة)
    (2, """
CREATE TABLE IF NOT EXISTS zk_builds (
    kingdom INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    target  INTEGER NOT NULL,
    started REAL NOT NULL,
    finish  REAL NOT NULL,
    paid    TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (kingdom, kind)
);
CREATE INDEX IF NOT EXISTS zk_builds_finish ON zk_builds(kingdom, finish);
"""),
]


def default_path() -> Path:
    from zina.gamehub import tunnel

    return tunnel.DATA_DIR / "kingdom.sqlite3"


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path
        self.db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        if self.db is not None:
            return
        path = Path(self.path or default_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        db = await aiosqlite.connect(path, isolation_level=None)        # المعاملات نفتحها بنفسنا
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA busy_timeout=5000")
        await db.execute("PRAGMA foreign_keys=ON")
        await db.execute("CREATE TABLE IF NOT EXISTS zk_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        async with db.execute("SELECT value FROM zk_meta WHERE key='schema'") as cur:
            row = await cur.fetchone()
        version = int(row[0]) if row else 0
        for number, sql in MIGRATIONS:
            if number <= version:
                continue
            await db.execute("BEGIN IMMEDIATE")
            try:
                for statement in filter(str.strip, sql.split(";")):
                    await db.execute(statement)
                await db.execute("INSERT INTO zk_meta(key, value) VALUES('schema', ?) "
                                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(number),))
                await db.execute("COMMIT")
            except BaseException:
                await db.execute("ROLLBACK")
                await db.close()
                raise
        self.db = db

    async def close(self) -> None:
        db, self.db = self.db, None
        if db is not None:
            await db.close()

    # ─── أدوات ───
    async def one(self, sql: str, args=()) -> tuple | None:
        async with self.db.execute(sql, args) as cur:
            return await cur.fetchone()

    async def all(self, sql: str, args=()) -> list[tuple]:
        async with self.db.execute(sql, args) as cur:
            return list(await cur.fetchall())

    async def run(self, sql: str, args=()) -> int:
        cur = await self.db.execute(sql, args)
        try:
            return cur.lastrowid
        finally:
            await cur.close()

    async def schema_version(self) -> int:
        row = await self.one("SELECT value FROM zk_meta WHERE key='schema'")
        return int(row[0]) if row else 0

    @staticmethod
    def dumps(data) -> str:
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
