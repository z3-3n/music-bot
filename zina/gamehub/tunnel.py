"""تشغيل الأنفاق المجانية كعمليات فرعية تحت البوت (بدون root، بدون خدمات مدفوعة، بدون حساب Cloudflare).

• Cloudflare Quick Tunnel: `cloudflared tunnel --url http://127.0.0.1:PORT` ← رابط trycloudflare.com (يتغير مع كل تشغيل للنفق).
• Tailscale Funnel: `tailscaled --tun=userspace-networking` + `tailscale funnel` ← رابط ts.net ثابت (حالة الجهاز تنحفظ بالقرص).

البرامج تنزل أول مرة من مصادرها الرسمية (GitHub حق Cloudflare، و pkgs.tailscale.com) لمجلد gamehub_data/bin.
مخرجات العمليات تروح لملفات سجل (مو pipe) — عشان لو البوت سوا ريستارت بـ os.execv، النفق يكمل شغال وما يموت.
"""
from __future__ import annotations

import asyncio
import hashlib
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

# ─── نسخ مثبّتة + بصمات SHA256 (ما ننزل «آخر نسخة» أبداً — أي ملف بصمته غلط ينرفض وينحذف قبل التشغيل) ───
# cloudflared 2026.12.2: البصمات من GitHub (حقل digest للملف) وتطابق قائمة SHA256 بملاحظات الإصدار الرسمية.
CLOUDFLARED_VERSION = "2026.12.2"
CLOUDFLARED_URL = "https://github.com/cloudflare/cloudflared/releases/download/{version}/cloudflared-linux-{arch}"
CLOUDFLARED_SHA256 = {
    "amd64": "758796d8fdea3c095a6899865e50a7a80b99d12d63a6e0e881ac14dcb1da51c2",
    "arm64": "4dcab96c353485a9b7f3919c2762f2875560553469460c821a696b6f16e2d947",
    "arm": "e175a36a85d351d0eb2078bd1f7b7b1ce65330644ab85ce30849244f4eb60010",
    "386": "ebd67ce26bd6853563b4c1d54ab08f9a48dae125a5de07fd3274c9e1dccc85a2",
}
# Tailscale 1.106.6 (النسخة الثابتة stable للـ tgz): البصمات من ملفات ‎.sha256‎ الرسمية بـ pkgs.tailscale.com.
TAILSCALE_VERSION = "1.106.6"
TAILSCALE_PKG = "https://pkgs.tailscale.com/stable/tailscale_{version}_{arch}.tgz"
TAILSCALE_SHA256 = {
    "amd64": "c5913f5e0ffe507759df6bdc318c6668b808dd798dd48ccdb085403c3b702eb7",
    "arm64": "76acc25127c51ea02241030e996e986144d8b9e1097140bba84bd37853ed0c28",
    "arm": "ea9d0c86cc5018233ad4a0669e0ddda5de9b38c97d86782ff59cbfee04d620fc",
    "386": "5d720941e1c418a5514bb1a135171de4abb7816c56ef4b36daa6cc74853e3b54",
}
MANIFEST_FILE = "manifest.json"          # بصمة كل برنامج بعد التحقق — أي تغيير بالملف بعدين يخليه ينعاد تحميله
MAX_DOWNLOAD = 250 * 1024 * 1024
TS_KEY_RE = re.compile(r"tskey-[A-Za-z0-9_-]+")
BOT_TOKEN_RE = re.compile(r"(?<![0-9])\d{6,12}:[A-Za-z0-9_-]{30,}")     # شكل توكن بوت تلجرام (احتياط)

QUICK_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
TS_LOGIN_RE = re.compile(r"https://login\.tailscale\.com/\S+")
# حالات tailscaled «المستقرة»: Running = جاهز، والباقي يبي تدخّل منك — غيرها (NoState/Starting) يعني لسا يقوم
TS_SETTLED = ("Running", "NeedsLogin", "NeedsMachineAuth", "Stopped")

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
def redact(text: str) -> str:
    """نشيل أي مفتاح Tailscale (tskey-…) أو توكن بوت من أي نص قبل ما يطلع لسجل أو رسالة."""
    return BOT_TOKEN_RE.sub("***:***", TS_KEY_RE.sub("tskey-***", text or ""))


def tail(path: Path, lines: int = 8) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return redact("\n".join(text.strip().splitlines()[-lines:])[-900:])


LOG_SCAN_BYTES = 2 * 1024 * 1024


def log_text(path: Path, max_bytes: int = LOG_SCAN_BYTES) -> str:
    """نص السجل كامل للبحث الداخلي فقط (رابط، حالة، خطأ) — مو للعرض.

    tail() تقص لآخر 900 حرف عشان رسائل تيليجرام، وهذا كان يضيّع رابط trycloudflare
    لأن cloudflared يطبعه بدري وبعده أسطر طويلة. هنا نقرأ الملف كله (بحد أقصى
    max_bytes: أوله وآخره لو كبر)، ونمرره على redact() احتياطاً.
    """
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(0)
            if size <= max_bytes:
                raw = fh.read()
            else:
                half = max_bytes // 2
                head = fh.read(half)
                fh.seek(size - half)
                raw = head + b"\n" + fh.read()
    except OSError:
        return ""
    return redact(raw.decode("utf-8", errors="replace"))


def child_env(**extra: str) -> dict[str, str]:
    """بيئة نظيفة للعمليات الفرعية: بدون BOT_TOKEN ولا TS_AUTHKEY ولا مفاتيح الذكاء ولا أي سر من ‎.env‎."""
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR")
           if os.environ.get(k)}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["HOME"] = str(DATA_DIR)
    env.update(extra)
    return env


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest() -> dict:
    try:
        data = json.loads((BIN_DIR / MANIFEST_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def record_binary(path: Path, version: str) -> None:
    data = _manifest()
    data[path.name] = {"sha256": sha256_file(path), "version": version}
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    (BIN_DIR / MANIFEST_FILE).write_text(json.dumps(data, indent=1), encoding="utf-8")


async def binary_trusted_async(path: Path, version: str) -> bool:
    """نفس binary_trusted بس الحساب بخيط ثاني — 40MB SHA256 ما يوقف حلقة البوت (الموسيقى والأوامر)."""
    return await asyncio.to_thread(binary_trusted, path, version)


async def record_binary_async(path: Path, version: str) -> None:
    await asyncio.to_thread(record_binary, path, version)


def binary_trusted(path: Path, version: str) -> bool:
    """البرنامج موجود، ونسخته هي المثبّتة، وبصمته نفس اللي سجلناها بعد التحقق (ما تغيّر)."""
    entry = _manifest().get(path.name) or {}
    if not path.exists() or entry.get("version") != version:
        return False
    try:
        return entry.get("sha256") == sha256_file(path)
    except OSError:
        return False


async def run_cmd(args: list[str], timeout: float = 30, env: dict | None = None) -> tuple[int, str]:
    env = child_env() if env is None else env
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
    return proc.returncode or 0, redact((out or b"").decode("utf-8", errors="replace"))


async def download(url: str, dest: Path, *, sha256: str, timeout: float = 600) -> int:
    """ينزل لملف مؤقت، ويحسب SHA256 أثناء التحميل، وما ينقل الملف لمكانه إلا إذا البصمة مطابقة."""
    import aiohttp

    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise TunnelError("ما فيه بصمة SHA256 معروفة لهذا الملف — رفضنا التحميل")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    size = 0
    digest = hashlib.sha256()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.get(url, allow_redirects=True) as resp:
                if resp.status != 200:
                    raise TunnelError(f"تحميل {url} رجع HTTP {resp.status}")
                with tmp.open("wb") as fh:
                    async for chunk in resp.content.iter_chunked(256 * 1024):
                        size += len(chunk)
                        if size > MAX_DOWNLOAD:
                            raise TunnelError("الملف أكبر من المتوقع — وقفنا التحميل")
                        digest.update(chunk)
                        fh.write(chunk)
        actual = digest.hexdigest()
        if actual != sha256:
            raise TunnelError(f"بصمة الملف غلط ({actual[:16]}… بدل {sha256[:16]}…) — انحذف وما انشغّل")
        tmp.replace(dest)
        return size
    finally:
        tmp.unlink(missing_ok=True)


CHILDREN: dict[int, subprocess.Popen] = {}       # نحتفظ فيها عشان نحصدها (بدون zombie/تحذيرات)


def _reap_finished() -> None:
    for pid, proc in list(CHILDREN.items()):
        if proc.poll() is not None:
            CHILDREN.pop(pid, None)


def _proc_name(pid: int) -> str:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(errors="replace")
    except OSError:
        return ""
    return stat[stat.find("(") + 1: stat.rfind(")")] if "(" in stat else ""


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
        # zombie (بعد os.execv ما عندنا Popen لها) — نحصده بس لو اسمه اسم برنامجنا، عشان ما نسرق حالة
        # خروج عملية ثانية للبوت (مثلاً ffmpeg حق الموسيقى) لو رقمها انعاد استخدامه
        if _proc_name(pid) == needle[:15]:
            try:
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
    """يشغّل برنامج بالخلفية. البيئة دايماً نظيفة (child_env) — الأسرار ما تنتقل للعمليات الفرعية."""
    env = child_env() if env is None else env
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
    rc, out = await run_cmd([str(path), *args], timeout=20, env=child_env())
    return rc == 0, out.strip().splitlines()[0][:120] if out.strip() else f"rc={rc}"


def _extract_tailscale(archive: Path) -> set[str]:
    found: set[str] = set()
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            base = member.name.rsplit("/", 1)[-1]
            if member.isfile() and base in ("tailscale", "tailscaled"):
                src = tar.extractfile(member)
                if src is None:
                    continue
                target = BIN_DIR / base                  # بالاسم بس — ما نستخدم أي مسار من داخل الأرشيف
                target.unlink(missing_ok=True)
                target.write_bytes(src.read())
                target.chmod(0o755)
                found.add(base)
    return found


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
        if await binary_trusted_async(self.bin, CLOUDFLARED_VERSION):
            ok, version = await binary_works(self.bin)
            if ok:
                return version
        arch = sysinfo.arch()
        if arch not in CLOUDFLARED_SHA256:
            raise TunnelError(f"ما فيه نسخة cloudflared موثقة لمعالج {arch}")
        if notify:
            await notify(f"⬇️ تحميل cloudflared {CLOUDFLARED_VERSION} من GitHub الرسمي (حوالي 40MB) + التحقق من بصمته...")
        self.bin.unlink(missing_ok=True)
        size = await download(CLOUDFLARED_URL.format(version=CLOUDFLARED_VERSION, arch=arch), self.bin,
                              sha256=CLOUDFLARED_SHA256[arch])
        self.bin.chmod(0o755)
        ok, version = await binary_works(self.bin)
        if not ok:
            raise TunnelError(f"cloudflared نزل ({size // 1024 // 1024}MB) بس ما اشتغل: {version}")
        await record_binary_async(self.bin, CLOUDFLARED_VERSION)
        return version

    def protocol(self) -> str:
        found = re.findall(r"protocol=(\w+)", log_text(self.log))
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
        env = child_env(HOME=str(home))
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
                match = QUICK_URL_RE.search(log_text(self.log))   # الملف كامل: الرابط يطلع بدري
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

    @property
    def temp_key(self) -> Path:
        return DATA_DIR / ".ts-authkey"

    def auth_key_file(self) -> Path | None:
        """مفتاح الربط (اختياري): TS_AUTHKEY_FILE (ملف عندك) أو TS_AUTHKEY ← ملف مؤقت صلاحيته 600 وينحذف بعد الدخول."""
        given = (os.getenv("TS_AUTHKEY_FILE") or "").strip()
        if given:
            path = Path(given)
            if not path.is_file():
                raise TunnelError("TS_AUTHKEY_FILE يشير لملف مو موجود")
            return path
        key = (os.getenv("TS_AUTHKEY") or "").strip()
        if not key:
            return None
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.temp_key.unlink(missing_ok=True)
        fd = os.open(self.temp_key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(key)
        return self.temp_key

    def drop_temp_key(self) -> None:
        self.temp_key.unlink(missing_ok=True)

    async def ensure(self, notify: Notify | None = None) -> str:
        if await self.trusted():
            ok, version = await binary_works(self.tailscale, ("version",))
            ok2, _ = await binary_works(self.tailscaled, ("--version",))
            if ok and ok2:
                return version
        arch = sysinfo.arch()
        if arch not in TAILSCALE_SHA256:
            raise TunnelError(f"ما فيه نسخة Tailscale موثقة لمعالج {arch}")
        if notify:
            await notify(f"⬇️ تحميل Tailscale {TAILSCALE_VERSION} من الموقع الرسمي (حوالي 30MB) + التحقق من بصمته...")
        archive = DATA_DIR / f"tailscale_{TAILSCALE_VERSION}_{arch}.tgz"
        await download(TAILSCALE_PKG.format(version=TAILSCALE_VERSION, arch=arch), archive,
                       sha256=TAILSCALE_SHA256[arch])
        try:
            found = await asyncio.to_thread(_extract_tailscale, archive)     # فك 30MB بخيط ثاني
            if found != {"tailscale", "tailscaled"}:
                raise TunnelError("الأرشيف ما فيه tailscale و tailscaled")
        finally:
            archive.unlink(missing_ok=True)
        ok, version = await binary_works(self.tailscale, ("version",))
        ok2, version2 = await binary_works(self.tailscaled, ("--version",))
        if not (ok and ok2):
            raise TunnelError(f"Tailscale نزل بس ما اشتغل: {version} / {version2}")
        await record_binary_async(self.tailscale, TAILSCALE_VERSION)
        await record_binary_async(self.tailscaled, TAILSCALE_VERSION)
        return version

    async def trusted(self) -> bool:
        return (await binary_trusted_async(self.tailscale, TAILSCALE_VERSION)
                and await binary_trusted_async(self.tailscaled, TAILSCALE_VERSION))

    async def status(self) -> dict:
        rc, out = await run_cmd(self.cli("status", "--json"), timeout=15, env=child_env())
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

    async def wait_running(self, timeout: float = 60) -> dict:
        """بعد تشغيل tailscaled من جديد (ريستارت لوحة الاستضافة يقتل كل العمليات) الحالة تمر ثواني بـ
        NoState/Starting قبل Running — ننتظرها بدل ما نحسبها فشل. حالات تبي تدخّل منك (تسجيل دخول/موافقة/down) نرجعها فوراً."""
        deadline = time.monotonic() + timeout
        while True:
            st = await self.status()
            if st.get("BackendState") in TS_SETTLED or time.monotonic() >= deadline:
                return st
            await asyncio.sleep(1)

    async def login(self, on_url: Notify, *, timeout: float = 600) -> dict:
        st = await self.status()
        if st.get("BackendState") == "Running":
            return st
        args = self.cli("up", f"--hostname={self.hostname}", "--accept-dns=false")
        key_file = self.auth_key_file()
        if key_file is not None:
            args.append(f"--auth-key=file:{key_file}")       # المفتاح نفسه ما يظهر بسطر الأوامر ولا /proc
        up_pid = spawn(args, self.up_log)
        sent: set[str] = set()
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(2)
                st = await self.status()
                if st.get("BackendState") == "Running":
                    return st
                urls = [u for u in (st.get("AuthURL") or "", *TS_LOGIN_RE.findall(log_text(self.up_log))) if u]
                for url in urls:
                    if url not in sent:
                        sent.add(url)
                        await on_url(url)
                if not pid_alive(up_pid, "tailscale") and "error" in log_text(self.up_log).lower():
                    raise TunnelError("تسجيل الدخول فشل:\n" + tail(self.up_log))
        finally:
            await kill_pid(up_pid, "tailscale", grace=2)
            self.drop_temp_key()
        raise TunnelError("ما تم تسجيل الدخول خلال 10 دقايق")

    async def funnel(self, port: int, on_url: Notify, *, timeout: float = 600) -> str:
        await run_cmd(self.cli("funnel", "reset"), timeout=20, env=child_env())
        attempts = (["funnel", "--bg", "--yes", f"http://127.0.0.1:{port}"],
                    ["funnel", "--bg", f"http://127.0.0.1:{port}"])
        for args in attempts:
            pid = spawn(self.cli(*args), self.funnel_log)
            sent: set[str] = set()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                await asyncio.sleep(1)
                text = log_text(self.funnel_log)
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
            text = log_text(self.funnel_log)
            if "flag provided but not defined" in text and "-yes" in text:
                continue                                         # نسخة قديمة ما تعرف --yes
            break
        st = await self.status()
        dns = ((st.get("Self") or {}).get("DNSName") or "").rstrip(".")
        if not dns:
            raise TunnelError("ما لقينا اسم الجهاز (DNSName):\n" + tail(self.funnel_log))
        rc, out = await run_cmd(self.cli("funnel", "status"), timeout=15, env=child_env())
        if dns not in out and "Funnel on" not in out and "Available on the internet" not in log_text(self.funnel_log):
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
            await run_cmd(self.cli("funnel", "reset"), timeout=15, env=child_env())
        await self.stop_daemon()
        self.drop_temp_key()                # احتياط: لو بقى ملف مفتاح من تسجيل دخول انقطع
