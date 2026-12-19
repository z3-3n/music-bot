"""معلومات السيرفر الفعلية (قراءة بس): الرام والمعالج وحدود الحاوية (cgroup) والصلاحيات والاتصال."""
from __future__ import annotations

import asyncio
import os
import platform
import shutil
import sys
import time
from pathlib import Path

ARCH_NAMES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64",
              "armv7l": "arm", "armv6l": "arm", "i686": "386", "i386": "386"}

# أهداف الاتصال اللي يحتاجها كل نفق (TCP). 7844 = منفذ أنفاق Cloudflare
CONNECT_TARGETS = (
    ("Cloudflare (نفق 7844)", "region1.v2.argotunnel.com", 7844),
    ("Cloudflare (نفق 7844 احتياطي)", "region2.v2.argotunnel.com", 7844),
    ("Cloudflare (طلب الرابط)", "api.trycloudflare.com", 443),
    ("Tailscale (التحكم)", "controlplane.tailscale.com", 443),
    ("Tailscale (الدخول)", "login.tailscale.com", 443),
    ("Tailscale (التحميل)", "pkgs.tailscale.com", 443),
    ("Tailscale (الريلاي DERP)", "derp1.tailscale.com", 443),
    ("GitHub (تحميل cloudflared)", "github.com", 443),
)


def arch() -> str:
    return ARCH_NAMES.get(platform.machine().lower(), platform.machine().lower() or "?")


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except (OSError, ValueError):
        return ""


def _int(text: str) -> int | None:
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def meminfo() -> dict[str, int]:
    """من /proc/meminfo بالبايت (رام الجهاز كامل — مو حد الحاوية)."""
    out: dict[str, int] = {}
    for line in _read("/proc/meminfo").splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out[name] = int(parts[0]) * 1024
    return out


def cgroup_memory() -> dict[str, int | None]:
    """حد الرام الحقيقي للحاوية (Pterodactyl يحطه هنا) + المستخدم الحين."""
    limit = _read("/sys/fs/cgroup/memory.max")                     # cgroup v2
    if limit:
        return {"limit": None if limit == "max" else _int(limit),
                "used": _int(_read("/sys/fs/cgroup/memory.current")), "version": 2}
    limit = _read("/sys/fs/cgroup/memory/memory.limit_in_bytes")   # cgroup v1
    if limit:
        value = _int(limit)
        if value is not None and value >= 1 << 60:                 # «بدون حد» بـ v1 رقم ضخم
            value = None
        return {"limit": value, "used": _int(_read("/sys/fs/cgroup/memory/memory.usage_in_bytes")), "version": 1}
    return {"limit": None, "used": None, "version": 0}


def cgroup_cpu_cores() -> float | None:
    """كم نواة مسموحة للحاوية فعلياً (حد الـCPU)، None = بدون حد."""
    raw = _read("/sys/fs/cgroup/cpu.max")
    if raw:
        quota, _, period = raw.partition(" ")
        if quota != "max" and _int(quota) and _int(period):
            return round(int(quota) / int(period), 2)
        return None
    quota, period = _int(_read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")), _int(_read("/sys/fs/cgroup/cpu/cpu.cfs_period_us"))
    if quota and quota > 0 and period:
        return round(quota / period, 2)
    return None


def capabilities() -> str:
    for line in _read("/proc/self/status").splitlines():
        if line.startswith("CapEff:"):
            return line.split(":", 1)[1].strip()
    return ""


def can_exec(directory: Path) -> tuple[bool, str]:
    """هل نقدر نشغّل برامج من مجلد البيانات؟ (بعض الاستضافات تمنع التشغيل noexec)."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        script = directory / ".exec_check.sh"
        script.write_text("#!/bin/sh\necho ok\n")
        script.chmod(0o755)
        import subprocess

        env = {"PATH": os.environ.get("PATH") or "/usr/bin:/bin"}       # بدون BOT_TOKEN ولا أي سر
        out = subprocess.run([str(script)], capture_output=True, text=True, timeout=10, env=env,
                             stdin=subprocess.DEVNULL)
        script.unlink(missing_ok=True)
        return out.stdout.strip() == "ok", (out.stderr or "").strip()[:120]
    except Exception as exc:  # noqa: BLE001
        return False, f"{exc.__class__.__name__}: {exc}"[:120]


# ─────────────── استهلاك العمليات (من /proc) ───────────────
CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def rss_bytes(pid: int) -> int | None:
    for line in _read(f"/proc/{pid}/status").splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            return int(parts[1]) * 1024 if len(parts) > 1 and parts[1].isdigit() else None
    return None


def cpu_ticks(pid: int) -> int | None:
    raw = _read(f"/proc/{pid}/stat")
    if not raw or ")" not in raw:
        return None
    fields = raw.rsplit(")", 1)[1].split()
    try:
        return int(fields[11]) + int(fields[12])      # utime + stime (الحقول 14 و15 بالترقيم الأصلي)
    except (IndexError, ValueError):
        return None


def process_age_seconds(pid: int) -> float | None:
    """كم صار للعملية شغالة — يثبت إن النفق عاش بعد ريستارت البوت."""
    raw = _read(f"/proc/{pid}/stat")
    uptime = _read("/proc/uptime").split()
    if not raw or ")" not in raw or not uptime:
        return None
    try:
        start_ticks = int(raw.rsplit(")", 1)[1].split()[19])
        return max(0.0, float(uptime[0]) - start_ticks / CLK_TCK)
    except (IndexError, ValueError):
        return None


class CpuSampler:
    """نسبة المعالج لعمليات معينة خلال فترة (100% = نواة وحدة كاملة)."""

    def __init__(self, pids: dict[str, int]):
        self.pids = {name: pid for name, pid in pids.items() if pid}
        self.start_ticks = {name: cpu_ticks(pid) for name, pid in self.pids.items()}
        self.start = time.monotonic()
        self.peak_rss: dict[str, int] = {}
        self.sample_rss()

    def sample_rss(self) -> None:
        for name, pid in self.pids.items():
            value = rss_bytes(pid)
            if value is not None:
                self.peak_rss[name] = max(self.peak_rss.get(name, 0), value)

    def result(self) -> dict[str, dict]:
        self.sample_rss()
        elapsed = max(time.monotonic() - self.start, 0.001)
        out = {}
        for name, pid in self.pids.items():
            before, after = self.start_ticks.get(name), cpu_ticks(pid)
            cpu = None if before is None or after is None else round((after - before) / CLK_TCK / elapsed * 100, 2)
            out[name] = {"cpu_percent": cpu, "rss_mb": _mb(rss_bytes(pid)), "peak_rss_mb": _mb(self.peak_rss.get(name)),
                         "seconds": round(elapsed, 1)}
        return out


def _mb(value: int | None) -> float | None:
    return None if value is None else round(value / 1024 / 1024, 1)


# ─────────────── الاتصال ───────────────
async def tcp_check(host: str, port: int, timeout: float = 6.0) -> dict:
    started = time.monotonic()
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "ms": round((time.monotonic() - started) * 1000)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"[:120] or exc.__class__.__name__}


async def connectivity() -> list[dict]:
    results = await asyncio.gather(*(tcp_check(host, port) for _label, host, port in CONNECT_TARGETS))
    return [{"label": label, "target": f"{host}:{port}", **res}
            for (label, host, port), res in zip(CONNECT_TARGETS, results)]


def snapshot(data_dir: Path) -> dict:
    mem, cg = meminfo(), cgroup_memory()
    disk = shutil.disk_usage(str(data_dir if data_dir.exists() else Path.cwd()))
    exec_ok, exec_err = can_exec(data_dir / "bin")
    uid = os.getuid() if hasattr(os, "getuid") else -1
    return {
        "arch": arch(), "machine": platform.machine(), "kernel": platform.release(),
        "python": sys.version.split()[0], "uid": uid, "root": uid == 0, "cap_eff": capabilities(),
        "tun_device": os.path.exists("/dev/net/tun"),
        "cpu_count": os.cpu_count(), "cpu_limit_cores": cgroup_cpu_cores(),
        "loadavg": _read("/proc/loadavg").split()[:3],
        "host_ram_mb": _mb(mem.get("MemTotal")), "host_ram_available_mb": _mb(mem.get("MemAvailable")),
        "container_ram_limit_mb": _mb(cg["limit"]), "container_ram_used_mb": _mb(cg["used"]), "cgroup": cg["version"],
        "bot_rss_mb": _mb(rss_bytes(os.getpid())),
        "disk_free_mb": _mb(disk.free), "disk_total_mb": _mb(disk.total),
        "exec_ok": exec_ok, "exec_error": exec_err,
    }
