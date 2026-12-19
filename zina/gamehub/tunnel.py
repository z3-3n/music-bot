"""تشغيل الأنفاق المجانية كعمليات فرعية تحت البوت (بدون root، بدون خدمات مدفوعة، بدون حساب Cloudflare).

• Cloudflare Quick Tunnel: `cloudflared tunnel --url http://127.0.0.1:PORT` ← رابط trycloudflare.com (يتغير مع كل تشغيل للنفق).
• Tailscale Funnel: `tailscaled --tun=userspace-networking` + `tailscale funnel` ← رابط ts.net ثابت (حالة الجهاز تنحفظ بالقرص).

البرامج تنزل أول مرة من مصادرها الرسمية (GitHub حق Cloudflare، و pkgs.tailscale.com) لمجلد gamehub_data/bin.
مخرجات العمليات تروح لملفات سجل (مو pipe) — عشان لو البوت سوا ريستارت بـ os.execv، النفق يكمل شغال وما يموت.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import subprocess
import tarfile
import time
from pathlib import Path
from typing import Awaitable, Callable

from zina.gamehub import sysinfo

log = logging.getLogger("zina.gamehub.tunnel")

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "gamehub_data"
BIN_DIR = DATA_DIR / "bin"
STATE_FILE = DATA_DIR / "tunnel_state.json"

CLOUDFLARED_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{arch}"
TAILSCALE_INDEX = "https://pkgs.tailscale.com/stable/?mode=json"
TAILSCALE_PKG = "https://pkgs.tailscale.com/stable/{name}"
MAX_DOWNLOAD = 250 * 1024 * 1024

QUICK_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
TS_LOGIN_RE = re.compile(r"https://login\.tailscale\.com/\S+")

Notify = Callable[[str], Awaitable[None]]


class TunnelError(RuntimeError):
    pass


# ─────────────── الحالة على القرص ───────────────
def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE_FILE)


def update_state(key: str, **values) -> dict:
    state = load_state()
    entry = state.get(key) if isinstance(state.get(key), dict) else {}
    entry.update(values)
    state[key] = entry
    save_state(state)
    return state


# ─────────────── أدوات ───────────────
def tail(path: Path, lines: int = 8) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.strip().splitlines()[-lines:])[-900:]


async def run_cmd(args: list[str], timeout: float = 30, env: dict | None = None) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL, env=env)
    except OSError as exc:
        return 127, f"{exc.__class__.__name__}: {exc}"
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "timeout"
    return proc.returncode or 0, (out or b"").decode("utf-8", errors="replace")


async def download(url: str, dest: Path, *, timeout: float = 600) -> int:
    import aiohttp

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    size = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
        async with session.get(url, allow_redirects=True) as resp:
            if resp.status != 200:
                raise TunnelError(f"تحميل {url} رجع HTTP {resp.status}")
            with tmp.open("wb") as fh:
                async for chunk in resp.content.iter_chunked(256 * 1024):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD:
                        raise TunnelError("الملف أكبر من المتوقع — وقفنا التحميل")
                    fh.write(chunk)
    tmp.replace(dest)
    return size


CHILDREN: dict[int, subprocess.Popen] = {}       # نحتفظ فيها عشان نحصدها (بدون zombie/تحذيرات)


def _reap_finished() -> None:
    for pid, proc in list(CHILDREN.items()):
        if proc.poll() is not None:
            CHILDREN.pop(pid, None)


def pid_alive(pid: int | None, needle: str) -> bool:
    """العملية حية وفعلاً هي برنامجنا (مو رقم انعاد استخدامه)."""
    if not pid:
        return False
    proc = CHILDREN.get(pid)
    if proc is not None and proc.poll() is not None:
        CHILDREN.pop(pid, None)
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return False
    if not cmd.strip():
        try:                                            # zombie (بعد os.execv ما عندنا Popen لها)
            os.waitpid(pid, os.WNOHANG)
        except (ChildProcessError, OSError):
            pass
        return False
    return needle in cmd


async def kill_pid(pid: int | None, needle: str, grace: float = 6.0) -> None:
    proc = CHILDREN.get(pid) if pid else None
    if proc is not None:                                 # عمليتنا من هالتشغيل
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if proc.poll() is not None:
                break
            try:
                proc.send_signal(sig)
            except OSError:
                break
            deadline = time.monotonic() + grace
            while proc.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
        CHILDREN.pop(pid, None)
        return
    if not pid_alive(pid, needle):                        # عملية متبنّاة (عاشت بعد ريستارت البوت)
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, OSError):
            break
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            if not pid_alive(pid, needle):
                return
            await asyncio.sleep(0.2)


def spawn(args: list[str], log_path: Path, env: dict | None = None) -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _reap_finished()
    with log_path.open("w", encoding="utf-8") as fh:
        proc = subprocess.Popen(args, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=str(DATA_DIR), env=env, start_new_session=True)
    CHILDREN[proc.pid] = proc
    return proc.pid


async def binary_works(path: Path, args: tuple[str, ...] = ("--version",)) -> tuple[bool, str]:
    if not path.exists():
        return False, "مو موجود"
    rc, out = await run_cmd([str(path), *args], timeout=20)
    return rc == 0, out.strip().splitlines()[0][:120] if out.strip() else f"rc={rc}"


# ═══════════════════════════ Cloudflare Quick Tunnel ═══════════════════════════
class CloudflareQuick:
    key = "cloudflare"
    needle = "cloudflared"

    def __init__(self):
        self.bin = BIN_DIR / "cloudflared"
        self.log = DATA_DIR / "cloudflared.log"
        self.pid: int | None = None
        self.url = ""

    async def ensure(self, notify: Notify | None = None) -> str:
        ok, version = await binary_works(self.bin)
        if ok:
            return version
        if notify:
            await notify("⬇️ تحميل cloudflared من GitHub الرسمي (حوالي 40MB)...")
        size = await download(CLOUDFLARED_URL.format(arch=sysinfo.arch()), self.bin)
        self.bin.chmod(0o755)
        ok, version = await binary_works(self.bin)
        if not ok:
            raise TunnelError(f"cloudflared نزل ({size // 1024 // 1024}MB) بس ما اشتغل: {version}")
        return version

    def protocol(self) -> str:
        found = re.findall(r"protocol=(\w+)", tail(self.log, 200))
        return found[-1] if found else ""

    def connections(self) -> int:
        try:
            return self.log.read_text(errors="replace").count("Registered tunnel connection")
        except OSError:
            return 0

    def adopt(self) -> bool:
        entry = load_state().get(self.key) or {}
        if pid_alive(entry.get("pid"), self.needle):
            self.pid, self.url = entry["pid"], entry.get("url", "")
            return True
        return False

    async def start(self, port: int, *, timeout: float = 90) -> str:
        await self.stop()
        home = DATA_DIR / "cfhome"            # HOME خاص: لو فيه ~/.cloudflared/config.yml قديم يخرب النفق السريع
        home.mkdir(parents=True, exist_ok=True)
        env = {**os.environ, "HOME": str(home)}
        args = [str(self.bin), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}",
                "--metrics", "127.0.0.1:0"]
        self.pid = spawn(args, self.log, env)
        started = time.time()
        deadline = time.monotonic() + timeout
        url = ""
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            if not pid_alive(self.pid, self.needle):
                raise TunnelError("cloudflared وقف:\n" + tail(self.log))
            if not url:
                match = QUICK_URL_RE.search(tail(self.log, 400))
                url = match.group(0) if match else ""
            if url and self.connections():
                self.url = url
                update_state(self.key, pid=self.pid, url=url, port=port, started=started)
                return url
        await self.stop()
        raise TunnelError(("ما وصلنا رابط" if not url else "الرابط طلع بس ما انربط النفق") + ":\n" + tail(self.log))

    async def stop(self) -> None:
        pid = self.pid or (load_state().get(self.key) or {}).get("pid")
        await kill_pid(pid, self.needle)
        self.pid = None
        update_state(self.key, pid=None)


# ═══════════════════════════ Tailscale Funnel ═══════════════════════════
class Tailscale:
    key = "tailscale"
    needle = "tailscaled"

    def __init__(self, hostname: str | None = None):
        self.tailscale = BIN_DIR / "tailscale"
        self.tailscaled = BIN_DIR / "tailscaled"
        self.state_dir = DATA_DIR / "ts-state"
        self.socket = DATA_DIR / "tailscaled.sock"
        self.log = DATA_DIR / "tailscaled.log"
        self.up_log = DATA_DIR / "tailscale-up.log"
        self.funnel_log = DATA_DIR / "tailscale-funnel.log"
        self.hostname = hostname or os.getenv("ZP_TS_HOSTNAME", "zeena-play").strip() or "zeena-play"
        self.pid: int | None = None
        self.url = ""

    def cli(self, *args: str) -> list[str]:
        return [str(self.tailscale), f"--socket={self.socket}", *args]

    async def ensure(self, notify: Notify | None = None) -> str:
        ok, version = await binary_works(self.tailscale, ("version",))
        ok2, _ = await binary_works(self.tailscaled, ("--version",))
        if ok and ok2:
            return version
        import aiohttp

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.get(TAILSCALE_INDEX) as resp:
                if resp.status != 200:
                    raise TunnelError(f"قائمة Tailscale رجعت HTTP {resp.status}")
                index = await resp.json(content_type=None)
        name = (index.get("Tarballs") or {}).get(sysinfo.arch())
        if not name:
            raise TunnelError(f"ما فيه نسخة Tailscale لمعالج {sysinfo.arch()}")
        if notify:
            await notify(f"⬇️ تحميل Tailscale {index.get('TarballsVersion', '')} من الموقع الرسمي (حوالي 30MB)...")
        archive = DATA_DIR / name
        await download(TAILSCALE_PKG.format(name=name), archive)
        with tarfile.open(archive) as tar:
            for member in tar.getmembers():
                base = member.name.rsplit("/", 1)[-1]
                if member.isfile() and base in ("tailscale", "tailscaled"):
                    src = tar.extractfile(member)
                    if src is None:
                        continue
                    target = BIN_DIR / base
                    target.write_bytes(src.read())
                    target.chmod(0o755)
        archive.unlink(missing_ok=True)
        ok, version = await binary_works(self.tailscale, ("version",))
        ok2, version2 = await binary_works(self.tailscaled, ("--version",))
        if not (ok and ok2):
            raise TunnelError(f"Tailscale نزل بس ما اشتغل: {version} / {version2}")
        return version

    async def status(self) -> dict:
        rc, out = await run_cmd(self.cli("status", "--json"), timeout=15)
        try:
            data = json.loads(out[out.index("{"):]) if "{" in out else {}
        except ValueError:
            data = {}
        if not data:
            data = {"BackendState": "", "_error": out.strip()[-300:], "_rc": rc}
        return data

    def adopt(self) -> bool:
        entry = load_state().get(self.key) or {}
        if pid_alive(entry.get("pid"), self.needle):
            self.pid, self.url = entry["pid"], entry.get("url", "")
            return True
        return False

    async def start_daemon(self, *, timeout: float = 30) -> None:
        if self.adopt():
            st = await self.status()
            if st.get("BackendState"):
                return
            await self.stop_daemon()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.socket.unlink()
        except OSError:
            pass
        args = [str(self.tailscaled), "--tun=userspace-networking", f"--statedir={self.state_dir}",
                f"--socket={self.socket}", "--port=0"]
        self.pid = spawn(args, self.log)
        update_state(self.key, pid=self.pid, daemon_started=time.time())
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            if not pid_alive(self.pid, self.needle):
                raise TunnelError("tailscaled وقف (ممكن الاستضافة تمنعه):\n" + tail(self.log))
            if (await self.status()).get("BackendState"):
                return
        raise TunnelError("tailscaled ما رد خلال 30 ثانية:\n" + tail(self.log))

    async def login(self, on_url: Notify, *, timeout: float = 600) -> dict:
        st = await self.status()
        if st.get("BackendState") == "Running":
            return st
        args = self.cli("up", f"--hostname={self.hostname}", "--accept-dns=false")
        key = (os.getenv("TS_AUTHKEY") or "").strip()
        if key:
            args.append(f"--auth-key={key}")
        up_pid = spawn(args, self.up_log)
        sent: set[str] = set()
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(2)
                st = await self.status()
                if st.get("BackendState") == "Running":
                    return st
                urls = [u for u in (st.get("AuthURL") or "", *TS_LOGIN_RE.findall(tail(self.up_log, 50))) if u]
                for url in urls:
                    if url not in sent:
                        sent.add(url)
                        await on_url(url)
                if not pid_alive(up_pid, "tailscale") and "error" in tail(self.up_log).lower():
                    raise TunnelError("تسجيل الدخول فشل:\n" + tail(self.up_log))
        finally:
            await kill_pid(up_pid, "tailscale", grace=2)
        raise TunnelError("ما تم تسجيل الدخول خلال 10 دقايق")

    async def funnel(self, port: int, on_url: Notify, *, timeout: float = 600) -> str:
        await run_cmd(self.cli("funnel", "reset"), timeout=20)
        attempts = (["funnel", "--bg", "--yes", f"http://127.0.0.1:{port}"],
                    ["funnel", "--bg", f"http://127.0.0.1:{port}"])
        for args in attempts:
            pid = spawn(self.cli(*args), self.funnel_log)
            sent: set[str] = set()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                await asyncio.sleep(1)
                text = tail(self.funnel_log, 60)
                for url in TS_LOGIN_RE.findall(text):
                    if url not in sent:
                        sent.add(url)
                        await on_url(url)
                if pid_alive(pid, "tailscale"):
                    continue
                break
            else:
                await kill_pid(pid, "tailscale", grace=2)
                raise TunnelError("تفعيل Funnel ما خلص خلال 10 دقايق:\n" + tail(self.funnel_log))
            text = tail(self.funnel_log, 60)
            if "flag provided but not defined" in text and "-yes" in text:
                continue                                         # نسخة قديمة ما تعرف --yes
            break
        st = await self.status()
        dns = ((st.get("Self") or {}).get("DNSName") or "").rstrip(".")
        if not dns:
            raise TunnelError("ما لقينا اسم الجهاز (DNSName):\n" + tail(self.funnel_log))
        rc, out = await run_cmd(self.cli("funnel", "status"), timeout=15)
        if dns not in out and "Funnel on" not in out and "Available on the internet" not in tail(self.funnel_log, 60):
            raise TunnelError("Funnel ما اشتغل:\n" + (tail(self.funnel_log) or out[-600:]))
        self.url = f"https://{dns}"
        update_state(self.key, pid=self.pid, url=self.url, port=port, key_expiry=(st.get("Self") or {}).get("KeyExpiry"))
        return self.url

    async def stop_daemon(self) -> None:
        pid = self.pid or (load_state().get(self.key) or {}).get("pid")
        await kill_pid(pid, self.needle)
        self.pid = None
        update_state(self.key, pid=None)

    async def stop(self, *, reset_funnel: bool = True) -> None:
        if reset_funnel and pid_alive(self.pid or (load_state().get(self.key) or {}).get("pid"), self.needle):
            await run_cmd(self.cli("funnel", "reset"), timeout=15)
        await self.stop_daemon()
