"""نسخة احتياطية لبيانات المملكة القديمة (gamehub_data/kingdom.sqlite3) — ما تنحذف أبداً.

الخطوات (كلها قراءة من الملف القديم — ما ينكتب فيه ولا ينحذف ولا ينقل):
  1) نسخة خام بالبايت: الملف + ‎-wal‎ (لو موجود) ← backups/kingdom_v1/raw_<الوقت>/
  2) نسخة SQLite كاملة بملف واحد (backup API) من القديم مفتوح «قراءة فقط» ← kingdom_v1_<الوقت>.sqlite3
     (لو ما انفتح قراءة فقط ← من النسخة الخام)
  3) تحقق: integrity_check = ok، وعدد الصفوف بكل جدول = نفس الأصل، و sha256 للملف
  4) سجل JSON جنب النسخة + latest.json ← النسخة المتحقق منها

لو فيه نسخة متحقق منها قبل (والملف موجود وبصمته نفسها) ← ما نسوي نسخة ثانية.
اللعبة الجديدة على ملف ثاني (kingdom_v2.sqlite3) ← الملف القديم يبقى بمكانه كمان.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger("zina.kingdom.backup")

LEGACY_NAME = "kingdom.sqlite3"
_LOCK = threading.Lock()
LAST: dict = {}


def paths(data_dir: Path | None = None) -> tuple[Path, Path]:
    if data_dir is None:
        from zina.kingdom.store import data_dir as _dd

        data_dir = _dd()
    return Path(data_dir) / LEGACY_NAME, Path(data_dir) / "backups" / "kingdom_v1"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def status(data_dir: Path | None = None) -> dict:
    """آخر نسخة متحقق منها (بدون ما نسوي شي)."""
    legacy, folder = paths(data_dir)
    latest = folder / "latest.json"
    if latest.exists():
        try:
            info = json.loads(latest.read_text(encoding="utf-8"))
        except ValueError:
            info = {}
        file = folder / str(info.get("file", ""))
        if info.get("verified") and file.is_file() and _sha256(file) == info.get("sha256"):
            return {**info, "status": "exists", "path": str(file)}
    if not legacy.exists():
        return {"status": "none"}
    return {"status": "missing"}


def run(data_dir: Path | None = None, clock=time.time) -> dict:
    """يسوي النسخة لو ما فيه نسخة متحقق منها. يرجع الحالة: exists | ok | none | failed."""
    global LAST
    with _LOCK:
        current = status(data_dir)
        if current["status"] in ("exists", "none"):
            LAST = current
            return current
        legacy, folder = paths(data_dir)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(clock()))
        result: dict = {"status": "failed", "at": clock(), "source": str(legacy)}
        try:
            folder.mkdir(parents=True, exist_ok=True)
            raw = folder / f"raw_{stamp}"
            raw.mkdir(exist_ok=True)
            for suffix in ("", "-wal"):
                part = Path(str(legacy) + suffix)
                if part.exists():
                    shutil.copy2(part, raw / (LEGACY_NAME + suffix))
            result["raw_sha256"] = {p.name: _sha256(p) for p in sorted(raw.iterdir())}
            target = folder / f"kingdom_v1_{stamp}.sqlite3"
            work = None
            try:
                src = _read_only(legacy)
                src.execute("SELECT 1 FROM sqlite_master").fetchall()
                result["copied_from"] = "legacy_read_only"
            except sqlite3.Error:
                # نسخة شغل مؤقتة من الخام (فتحها ممكن يدمج الـWAL — فالخام نفسه يبقى بالبايت زي الأصل)
                work = folder / f".work_{stamp}"
                shutil.copytree(raw, work, dirs_exist_ok=True)
                src = sqlite3.connect(work / LEGACY_NAME)
                result["copied_from"] = "raw_copy"
            try:
                source_counts = _counts(src)
                dst = sqlite3.connect(target)
                try:
                    src.backup(dst)
                    dst.execute("PRAGMA journal_mode=DELETE")
                    integrity = dst.execute("PRAGMA integrity_check").fetchone()[0]
                    backup_counts = _counts(dst)
                finally:
                    dst.close()
            finally:
                src.close()
                if work is not None:
                    shutil.rmtree(work, ignore_errors=True)
            verified = integrity == "ok" and backup_counts == source_counts
            result.update({
                "status": "ok" if verified else "failed", "verified": verified, "file": target.name,
                "path": str(target), "raw": raw.name, "size": target.stat().st_size, "sha256": _sha256(target),
                "integrity": integrity, "tables": backup_counts, "source_tables": source_counts,
            })
            if not verified:
                result["error"] = "verify_mismatch"
            _write_json(target.with_suffix(".json"), result)
            if verified:
                _write_json(folder / "latest.json", result)
        except Exception as exc:  # noqa: BLE001
            result["error"] = f"{exc.__class__.__name__}: {exc}"[:200]
            log.exception("نسخة المملكة القديمة فشلت")
        LAST = result
        if result["status"] == "ok":
            log.info("نسخة المملكة القديمة: %s (%s جدول)", result["file"], len(result["tables"]))
        return result


def summary_lines(info: dict) -> list[str]:
    """نص للمطوّر (أمر «نسخة المملكة القديمة»)."""
    state = info.get("status")
    if state == "none":
        return ["📦 ما فيه ملف مملكة قديمة على السيرفر — ما يحتاج نسخة."]
    if state in ("ok", "exists"):
        tables = info.get("tables") or {}
        rows = sum(tables.values())
        lines = ["✅ نسخة المملكة القديمة محفوظة ومتحقق منها" + (" (من قبل)" if state == "exists" else " (الحين)"),
                 f"📁 {info.get('file')}",
                 f"📊 {len(tables)} جدول • {rows} صف • {round((info.get('size') or 0) / 1024)} KB",
                 "🔎 الفحص: " + str(info.get("integrity")) + " • عدد الصفوف = الأصل",
                 f"🔐 sha256: {str(info.get('sha256'))[:16]}…"]
        for name in ("zk_kingdoms", "zk_players", "zk_buildings", "zk_units", "zk_battles"):
            if name in tables:
                lines.append(f"  • {name}: {tables[name]}")
        lines.append("الملف القديم نفسه باقي بمكانه وما انلمس.")
        return lines
    return ["❌ نسخة المملكة القديمة ما نجحت — الملف القديم ما انلمس.",
            f"السبب: {info.get('error') or 'غير معروف'}"]
