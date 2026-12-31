"""قاعدة مملكة زينا: ملف جديد مستقل gamehub_data/kingdom_v2.sqlite3 (مستثنى من git) — جداول zk2_* بس.

• ملف المملكة القديمة kingdom.sqlite3 ما ينفتح من هنا أبداً (نسخته الاحتياطية في legacy_backup.py).
• ما تلمس قاعدة زينا (البنك/النقاط) ولا gamehub.sqlite3 حق ZEENA PLAY.
• الترقيات مرقّمة (zk2_meta.schema) وكلها CREATE ... IF NOT EXISTS أو ALTER ADD — بدون حذف بيانات أبداً.

جاهزية المراحل الجاية (بدون منطق ناقص الحين):
• zk2_ledger: كل تغيير بأي مورد بسببه ومرجعه — المتجر والمكافآت والتحالفات تكتب فيه بنفس الطريقة.
• zk2_inventory: المقتنيات (سكنات/إطارات/أعلام…) — source+ref فريدة ← نفس المكافأة/الشراء ما ينضاف مرتين؛
  bound=1 (المشترى بالنجوم يبقى لصاحبه) و tradable=0 افتراضياً.
• zk2_payments: مدفوعات نجوم تلجرام — charge_id فريد ← نفس الدفعة ما تنحسب مرتين.

المرحلة 2 (الجيش): zk2_troops (مستوى البحث + العدد الجاهز لكل جندي)، zk2_queue (طابور الثكنة؛ وقت وتكلفة
كل وحدة محفوظة وقت الطلب)، zk2_research (بحث المختبر الشغال — واحد بالكثير)، zk2_presets (تشكيلات محفوظة).

الترقية 4: آلات الحصار تنحفظ بنفس zk2_troops (نوعها غير الجنود) وطابور الورشة zk2_siege_queue (بداية ونهاية
كل آلة محسوبة وقت الطلب)؛ و VIP: zk2_players.vip_until/vip_sub، و zk2_payments.granted (كم ثانية VIP عطت
الدفعة ← الاسترجاع يشيلها بالضبط) و refunded_at.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import aiosqlite

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
CREATE TABLE IF NOT EXISTS zk2_players (
    uid        INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    created    REAL NOT NULL,
    last_seen  REAL NOT NULL,
    banned     INTEGER NOT NULL DEFAULT 0,
    ban_reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS zk2_kingdoms (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    owner    INTEGER NOT NULL UNIQUE,
    name     TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    created  REAL NOT NULL,
    tick     REAL NOT NULL,
    gold     INTEGER NOT NULL,
    elixir   INTEGER NOT NULL,
    gems     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS zk2_buildings (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    kingdom   INTEGER NOT NULL REFERENCES zk2_kingdoms(id),
    kind      TEXT NOT NULL,
    level     INTEGER NOT NULL,
    x         INTEGER NOT NULL,
    y         INTEGER NOT NULL,
    rot       INTEGER NOT NULL DEFAULT 0,
    job       TEXT NOT NULL DEFAULT '',
    job_start REAL NOT NULL DEFAULT 0,
    job_end   REAL NOT NULL DEFAULT 0,
    job_paid  TEXT NOT NULL DEFAULT '{}',
    held      REAL NOT NULL DEFAULT 0,
    since     REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS zk2_buildings_kingdom ON zk2_buildings(kingdom);
CREATE INDEX IF NOT EXISTS zk2_buildings_job ON zk2_buildings(kingdom, job_end);
CREATE TABLE IF NOT EXISTS zk2_ledger (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kingdom INTEGER NOT NULL,
    at      REAL NOT NULL,
    res     TEXT NOT NULL,
    delta   INTEGER NOT NULL,
    balance INTEGER NOT NULL,
    reason  TEXT NOT NULL,
    ref     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS zk2_ledger_kingdom ON zk2_ledger(kingdom, at);
CREATE TABLE IF NOT EXISTS zk2_events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kingdom INTEGER NOT NULL,
    at      REAL NOT NULL,
    kind    TEXT NOT NULL,
    data    TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS zk2_events_kingdom ON zk2_events(kingdom, at);
CREATE TABLE IF NOT EXISTS zk2_requests (
    uid    INTEGER NOT NULL,
    rid    TEXT NOT NULL,
    at     REAL NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY (uid, rid)
);
CREATE INDEX IF NOT EXISTS zk2_requests_at ON zk2_requests(at);
CREATE TABLE IF NOT EXISTS zk2_ops (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     REAL NOT NULL,
    uid    INTEGER NOT NULL,
    action TEXT NOT NULL,
    data   TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS zk2_ops_uid ON zk2_ops(uid, at);
CREATE TABLE IF NOT EXISTS zk2_inventory (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    owner    INTEGER NOT NULL,
    item     TEXT NOT NULL,
    source   TEXT NOT NULL,
    ref      TEXT NOT NULL,
    acquired REAL NOT NULL,
    tradable INTEGER NOT NULL DEFAULT 0,
    bound    INTEGER NOT NULL DEFAULT 1,
    UNIQUE (source, ref)
);
CREATE INDEX IF NOT EXISTS zk2_inventory_owner ON zk2_inventory(owner);
CREATE TABLE IF NOT EXISTS zk2_payments (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    uid       INTEGER NOT NULL,
    charge_id TEXT NOT NULL UNIQUE,
    payload   TEXT NOT NULL,
    stars     INTEGER NOT NULL,
    status    TEXT NOT NULL,
    at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS zk2_payments_uid ON zk2_payments(uid, at);
"""),
    # المرحلة 2 (الجيش) — إضافات بس
    (2, """
ALTER TABLE zk2_kingdoms ADD COLUMN train_since REAL NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS zk2_troops (
    kingdom INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    level   INTEGER NOT NULL DEFAULT 1,
    count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (kingdom, kind)
);
CREATE TABLE IF NOT EXISTS zk2_queue (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kingdom INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    count   INTEGER NOT NULL,
    each    REAL NOT NULL,
    cost    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS zk2_queue_kingdom ON zk2_queue(kingdom, id);
CREATE TABLE IF NOT EXISTS zk2_research (
    kingdom INTEGER PRIMARY KEY,
    kind    TEXT NOT NULL,
    level   INTEGER NOT NULL,
    start   REAL NOT NULL,
    end     REAL NOT NULL,
    paid    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS zk2_presets (
    kingdom INTEGER NOT NULL,
    slot    INTEGER NOT NULL,
    name    TEXT NOT NULL,
    army    TEXT NOT NULL,
    PRIMARY KEY (kingdom, slot)
);
"""),
    # المرحلة 3 (الهجوم والدفاع) — إضافات بس. الممالك الموجودة تاخذ حماية اللاعب الجديد من وقت إنشائها.
    (3, """
ALTER TABLE zk2_kingdoms ADD COLUMN shield_until REAL NOT NULL DEFAULT 0;
ALTER TABLE zk2_kingdoms ADD COLUMN shield_kind TEXT NOT NULL DEFAULT '';
ALTER TABLE zk2_kingdoms ADD COLUMN trophies INTEGER NOT NULL DEFAULT 0;
ALTER TABLE zk2_kingdoms ADD COLUMN busy_until REAL NOT NULL DEFAULT 0;
UPDATE zk2_kingdoms SET shield_until = created + 259200, shield_kind = 'new' WHERE shield_until = 0;
CREATE TABLE IF NOT EXISTS zk2_scouts (
    kingdom  INTEGER PRIMARY KEY,
    target   INTEGER NOT NULL,
    seed     INTEGER NOT NULL,
    name     TEXT NOT NULL,
    castle   INTEGER NOT NULL,
    trophies INTEGER NOT NULL,
    snap     TEXT NOT NULL,
    pool     TEXT NOT NULL,
    expires  REAL NOT NULL,
    created  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS zk2_battles (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    at       REAL NOT NULL,
    attacker INTEGER NOT NULL,
    defender INTEGER NOT NULL,
    a_name   TEXT NOT NULL,
    d_name   TEXT NOT NULL,
    pve      INTEGER NOT NULL DEFAULT 0,
    sim      INTEGER NOT NULL,
    input    TEXT NOT NULL,
    result   TEXT NOT NULL,
    seen     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS zk2_battles_attacker ON zk2_battles(attacker, id);
CREATE INDEX IF NOT EXISTS zk2_battles_defender ON zk2_battles(defender, id);
"""),
    # آلات الحصار + VIP بنجوم تلجرام — إضافات بس (ولا عمود ينحذف)
    (4, """
ALTER TABLE zk2_players ADD COLUMN vip_until REAL NOT NULL DEFAULT 0;
ALTER TABLE zk2_players ADD COLUMN vip_sub TEXT NOT NULL DEFAULT '';
ALTER TABLE zk2_payments ADD COLUMN granted REAL NOT NULL DEFAULT 0;
ALTER TABLE zk2_payments ADD COLUMN refunded_at REAL NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS zk2_siege_queue (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kingdom INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    start   REAL NOT NULL,
    end     REAL NOT NULL,
    cost    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS zk2_siege_queue_kingdom ON zk2_siege_queue(kingdom, id);
"""),
]

_ADD_COLUMN = re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)", re.I)


async def _column_exists(db, statement: str) -> bool:
    match = _ADD_COLUMN.match(statement)
    if not match:
        return False
    async with db.execute(f"PRAGMA table_info({match.group(1)})") as cur:
        return any(row[1] == match.group(2) for row in await cur.fetchall())


def data_dir() -> Path:
    from zina.gamehub import tunnel

    return tunnel.DATA_DIR


def default_path() -> Path:
    return data_dir() / "kingdom_v2.sqlite3"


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
        await db.execute("CREATE TABLE IF NOT EXISTS zk2_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        async with db.execute("SELECT value FROM zk2_meta WHERE key='schema'") as cur:
            row = await cur.fetchone()
        version = int(row[0]) if row else 0
        for number, sql in MIGRATIONS:
            if number <= version:
                continue
            await db.execute("BEGIN IMMEDIATE")
            try:
                for statement in filter(str.strip, sql.split(";")):
                    if await _column_exists(db, statement):
                        continue
                    await db.execute(statement)
                await db.execute("INSERT INTO zk2_meta(key, value) VALUES('schema', ?) "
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
        row = await self.one("SELECT value FROM zk2_meta WHERE key='schema'")
        return int(row[0]) if row else 0

    @staticmethod
    def dumps(data) -> str:
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
