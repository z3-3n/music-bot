"""ZEENA KINGDOM v2 — نسخة المملكة القديمة (الشرط 1): نسخة كاملة متحقق منها قبل أي شي، والملف القديم ما ينلمس
أبداً (لا ينحذف ولا ينكتب فيه ولا ينقل)، واللعبة الجديدة على ملف ثاني."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from zina.kingdom import legacy_backup as LB
from zina.kingdom.service import Service
from zina.kingdom.store import Store


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_legacy(folder: Path, wal: bool = False) -> Path:
    """ملف مملكة قديم شبيه بالحقيقي (جداول zk_*)."""
    path = folder / "kingdom.sqlite3"
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.executescript("""
        CREATE TABLE zk_kingdoms (id INTEGER PRIMARY KEY, owner INTEGER, name TEXT, gold INTEGER);
        CREATE TABLE zk_players (uid INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE zk_buildings (id INTEGER PRIMARY KEY, kingdom INTEGER, kind TEXT, level INTEGER);
    """)
    conn.executemany("INSERT INTO zk_kingdoms(owner, name, gold) VALUES(?,?,?)",
                     [(i, f"مملكة {i}", i * 100) for i in range(1, 41)])
    conn.executemany("INSERT INTO zk_players(uid, name) VALUES(?,?)", [(i, f"لاعب {i}") for i in range(1, 41)])
    conn.executemany("INSERT INTO zk_buildings(kingdom, kind, level) VALUES(?,?,?)",
                     [(i % 40 + 1, "mine", i % 5 + 1) for i in range(300)])
    conn.commit()
    if wal:
        conn.execute("INSERT INTO zk_players(uid, name) VALUES(999, 'بالـWAL بس')")
        conn.commit()
        return path, conn                       # (نخلي الاتصال مفتوح ← البيانات الأخيرة بملف -wal)
    conn.close()
    return path


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_legacy_file_means_nothing_to_do(self):
        info = LB.run(self.dir)
        self.assertEqual(info["status"], "none")
        self.assertFalse((self.dir / "backups").exists())
        self.assertIn("ما فيه ملف", LB.summary_lines(info)[0])

    def test_full_verified_copy_and_original_untouched(self):
        legacy = make_legacy(self.dir)
        before = (sha(legacy), legacy.stat().st_mtime_ns, legacy.stat().st_size)
        info = LB.run(self.dir, clock=lambda: 1_800_000_000)
        self.assertEqual(info["status"], "ok", info)
        self.assertTrue(info["verified"])
        self.assertEqual(info["integrity"], "ok")
        self.assertEqual(info["tables"], {"zk_buildings": 300, "zk_kingdoms": 40, "zk_players": 40})
        self.assertEqual(info["tables"], info["source_tables"])
        self.assertEqual(info["copied_from"], "legacy_read_only")
        # الأصل نفسه: نفس البصمة والوقت والحجم
        self.assertEqual((sha(legacy), legacy.stat().st_mtime_ns, legacy.stat().st_size), before)
        # النسخة ملف SQLite مستقل فيه نفس البيانات بالضبط
        folder = self.dir / "backups" / "kingdom_v1"
        copy = folder / info["file"]
        self.assertEqual(sha(copy), info["sha256"])
        with sqlite3.connect(copy) as conn:
            self.assertEqual(conn.execute("SELECT name, gold FROM zk_kingdoms WHERE id=7").fetchone(), ("مملكة 7", 700))
        # النسخة الخام بالبايت = الأصل
        raw = folder / info["raw"] / "kingdom.sqlite3"
        self.assertEqual(sha(raw), before[0])
        self.assertEqual(info["raw_sha256"], {"kingdom.sqlite3": before[0]})
        latest = json.loads((folder / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["file"], info["file"])
        lines = LB.summary_lines(info)
        self.assertIn("✅", lines[0])
        self.assertTrue(any("380 صف" in line for line in lines))
        self.assertIn("ما انلمس", lines[-1])

    def test_second_run_reuses_the_verified_copy(self):
        make_legacy(self.dir)
        first = LB.run(self.dir, clock=lambda: 1_800_000_000)
        second = LB.run(self.dir, clock=lambda: 1_800_000_999)
        self.assertEqual(second["status"], "exists")
        self.assertEqual(second["file"], first["file"])
        self.assertEqual(len(list((self.dir / "backups" / "kingdom_v1").glob("kingdom_v1_*.sqlite3"))), 1)

    def test_tampered_backup_is_redone_not_trusted(self):
        make_legacy(self.dir)
        first = LB.run(self.dir, clock=lambda: 1_800_000_000)
        copy = self.dir / "backups" / "kingdom_v1" / first["file"]
        copy.write_bytes(copy.read_bytes()[:-10] + b"0123456789")       # النسخة تغيّرت
        self.assertEqual(LB.status(self.dir)["status"], "missing")
        again = LB.run(self.dir, clock=lambda: 1_800_000_500)
        self.assertEqual(again["status"], "ok")
        self.assertNotEqual(again["file"], first["file"])
        self.assertTrue(copy.exists())                                   # (ولا شي ينحذف — حتى القديمة)

    def test_wal_data_is_included(self):
        legacy, conn = make_legacy(self.dir, wal=True)
        try:
            self.assertTrue(Path(str(legacy) + "-wal").exists())
            info = LB.run(self.dir, clock=lambda: 1_800_000_000)
            self.assertEqual(info["status"], "ok", info)
            self.assertEqual(info["tables"]["zk_players"], 41)
            raw = self.dir / "backups" / "kingdom_v1" / info["raw"]
            self.assertTrue((raw / "kingdom.sqlite3-wal").exists())
        finally:
            conn.close()

    def test_unreadable_legacy_falls_back_without_changing_the_raw_copy(self):
        legacy = make_legacy(self.dir)
        real = LB._read_only

        def broken(path):
            raise sqlite3.OperationalError("unable to open (read-only)")
        with patch.object(LB, "_read_only", broken):
            info = LB.run(self.dir, clock=lambda: 1_800_000_000)
        self.assertEqual(info["status"], "ok", info)
        self.assertEqual(info["copied_from"], "raw_copy")
        folder = self.dir / "backups" / "kingdom_v1"
        self.assertEqual(sha(folder / info["raw"] / "kingdom.sqlite3"), sha(legacy))
        self.assertEqual([p.name for p in folder.iterdir() if p.name.startswith(".work_")], [])
        self.assertIs(LB._read_only, real)

    def test_verify_mismatch_is_reported_and_not_marked_latest(self):
        make_legacy(self.dir)
        calls = {"n": 0}
        real = LB._counts

        def drifting(conn):
            calls["n"] += 1
            counts = real(conn)
            if calls["n"] == 2:                     # عدد صفوف النسخة ≠ الأصل
                counts["zk_players"] -= 1
            return counts
        with patch.object(LB, "_counts", drifting):
            info = LB.run(self.dir, clock=lambda: 1_800_000_000)
        self.assertEqual((info["status"], info["error"]), ("failed", "verify_mismatch"))
        self.assertFalse((self.dir / "backups" / "kingdom_v1" / "latest.json").exists())
        self.assertIn("❌", LB.summary_lines(info)[0])
        self.assertIn("ما انلمس", LB.summary_lines(info)[0])

    def test_corrupt_legacy_fails_safely(self):
        legacy = self.dir / "kingdom.sqlite3"
        legacy.write_bytes(b"not a database at all" * 100)
        before = sha(legacy)
        info = LB.run(self.dir, clock=lambda: 1_800_000_000)
        self.assertEqual(info["status"], "failed")
        self.assertEqual(sha(legacy), before)
        self.assertFalse((self.dir / "backups" / "kingdom_v1" / "latest.json").exists())


class ServiceBackupTests(unittest.IsolatedAsyncioTestCase):
    async def test_game_opens_runs_backup_first_and_never_opens_the_old_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            legacy = make_legacy(folder)
            before = sha(legacy)
            svc = Service(Store(folder / "kingdom_v2.sqlite3"), legacy_dir=folder)
            await svc.open()
            try:
                self.assertEqual(LB.status(folder)["status"], "exists")
                await svc.create({"id": 5, "first_name": "x"}, {"rid": "backup-test-01", "name": "مملكة جديدة"})
            finally:
                await svc.close()
            self.assertEqual(sha(legacy), before)
            with sqlite3.connect(legacy) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertFalse(any(t.startswith("zk2_") for t in tables))
            self.assertTrue((folder / "kingdom_v2.sqlite3").exists())

    async def test_backup_failure_does_not_stop_the_new_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            svc = Service(Store(folder / "kingdom_v2.sqlite3"), legacy_dir=folder)
            with patch.object(LB, "run", side_effect=OSError("disk")):
                info = await svc.ensure_backup()
                await svc.open()
            try:
                self.assertEqual(info["status"], "failed")
                self.assertTrue(svc.ready)
            finally:
                await svc.close()


class OwnerCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_backup_command_is_owner_only_and_private(self):
        from unittest.mock import AsyncMock, MagicMock

        from zina.kingdom import router as R

        def msg(uid, chat="private"):
            m = MagicMock()
            m.from_user.id = uid
            m.chat.type = chat
            m.reply = AsyncMock()
            m.answer = AsyncMock()
            return m
        from zina.kingdom.service import KINGDOM

        with tempfile.TemporaryDirectory() as tmp, patch("zina.config.OWNER_IDS", {1}), \
                patch.object(KINGDOM, "legacy_dir", Path(tmp)):
            make_legacy(Path(tmp))
            stranger = msg(2)
            await R.backup_status(stranger)
            self.assertIn("لمطور", stranger.reply.call_args.args[0])
            group = msg(1, "supergroup")
            await R.backup_status(group)
            self.assertIn("بخاص", group.reply.call_args.args[0])
            owner = msg(1)
            await R.backup_status(owner)
            self.assertIn("✅ نسخة المملكة القديمة محفوظة", owner.answer.call_args.args[0])
        for cmd in R.BACKUP_COMMANDS:
            self.assertTrue(R._is_backup_command(cmd))
        self.assertFalse(R._is_backup_command("المملكة"))
        await asyncio.sleep(0)


if __name__ == "__main__":
    unittest.main()
