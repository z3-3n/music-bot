"""تخزين ZEENA PLAY: ملف مستقل gamehub.sqlite3 داخل gamehub_data (مستثنى من git ومن التحديث)،
وجداول gh_* بس (CREATE TABLE IF NOT EXISTS) — ما يلمس قاعدة زينا الأساسية أبداً.

gh_rooms    لقطة كل غرفة (JSON) بعد كل تغيير ← المباراة ترجع حتى لو البوت رستر
gh_matches  سجل المباريات اللي خلصت (p1/p2 = أول مقعدين — نفس جدول المرحلة 1 بدون تغيير)
gh_match_players  (المرحلة 2.1) كل لاعب بكل مباراة ومقعده — للألعاب اللي فيها أكثر من اثنين
"""
from __future__ import annotations

import json
import time

import aiosqlite

from zina.gamehub import tunnel

SCHEMA = """
CREATE TABLE IF NOT EXISTS gh_rooms (
    code    TEXT PRIMARY KEY,
    game    TEXT NOT NULL,
    status  TEXT NOT NULL,
    data    TEXT NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS gh_rooms_status ON gh_rooms(status);
CREATE TABLE IF NOT EXISTS gh_matches (
    code    TEXT PRIMARY KEY,
    game    TEXT NOT NULL,
    p1      INTEGER NOT NULL,
    p2      INTEGER NOT NULL,
    winner  INTEGER,
    reason  TEXT NOT NULL,
    moves   INTEGER NOT NULL,
    started REAL,
    ended   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS gh_matches_p1 ON gh_matches(p1);
CREATE INDEX IF NOT EXISTS gh_matches_p2 ON gh_matches(p2);
CREATE TABLE IF NOT EXISTS gh_match_players (
    code    TEXT NOT NULL,
    user    INTEGER NOT NULL,
    seat    INTEGER NOT NULL,
    PRIMARY KEY (code, user)
);
CREATE INDEX IF NOT EXISTS gh_match_players_user ON gh_match_players(user);
"""
KEEP_FINISHED_SECONDS = 24 * 3600            # لقطات الغرف اللي خلصت تنمسح بعد يوم (السجل يبقى)


def db_path():
    return tunnel.DATA_DIR / "gamehub.sqlite3"


class Store:
    def __init__(self):
        self.db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        if self.db is not None:
            return
        path = db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(path)
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self.db.execute("PRAGMA busy_timeout=5000")
        await self.db.executescript(SCHEMA)
        await self.db.commit()

    async def close(self) -> None:
        db, self.db = self.db, None
        if db is not None:
            await db.close()

    async def save(self, room: dict) -> None:
        await self.db.execute(
            "INSERT INTO gh_rooms(code, game, status, data, updated) VALUES(?,?,?,?,?) "
            "ON CONFLICT(code) DO UPDATE SET status=excluded.status, data=excluded.data, updated=excluded.updated",
            (room["code"], room["game"], room["status"], json.dumps(room, ensure_ascii=False), room["updated"]))
        await self.db.commit()

    async def load_active(self) -> list[dict]:
        async with self.db.execute("SELECT data FROM gh_rooms WHERE status IN ('waiting','playing')") as cur:
            rows = await cur.fetchall()
        rooms = []
        for (data,) in rows:
            try:
                rooms.append(json.loads(data))
            except ValueError:
                continue
        return rooms

    async def record(self, room: dict) -> None:
        """المباراة خلصت ← سطر بالسجل (INSERT OR IGNORE: ما يتكرر حتى لو انحفظت مرتين)."""
        ids = [p["id"] for p in room["players"]]
        p1, p2 = ids[0], ids[1]
        result = room["result"] or {}
        await self.db.execute(
            "INSERT OR IGNORE INTO gh_matches(code, game, p1, p2, winner, reason, moves, started, ended) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (room["code"], room["game"], p1, p2, result.get("winner"), result.get("reason", ""),
             int(room["state"].get("moves", 0)), room.get("started"), room.get("ended") or time.time()))
        await self.db.executemany("INSERT OR IGNORE INTO gh_match_players(code, user, seat) VALUES(?,?,?)",
                                  [(room["code"], uid, seat) for seat, uid in enumerate(ids)])
        await self.db.commit()

    async def stats(self, uid: int) -> dict:
        # مباريات المرحلة 1 (p1/p2 بس) + مباريات 2.1 وطالع (gh_match_players) — UNION يشيل المكرر
        async with self.db.execute(
                "SELECT COUNT(*), COALESCE(SUM(won), 0) FROM ("
                " SELECT code, winner = ? AS won FROM gh_matches WHERE p1 = ? OR p2 = ?"
                " UNION SELECT m.code, m.winner = ? FROM gh_match_players p JOIN gh_matches m ON m.code = p.code"
                " WHERE p.user = ?)", (uid, uid, uid, uid, uid)) as cur:
            played, won = await cur.fetchone()
        return {"played": int(played or 0), "won": int(won or 0)}

    async def cleanup(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        await self.db.execute("DELETE FROM gh_rooms WHERE status IN ('finished','cancelled') AND updated < ?",
                              (now - KEEP_FINISHED_SECONDS,))
        await self.db.commit()
