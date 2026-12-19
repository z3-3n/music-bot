"""R80 الألعاب الأونلاين بالمتصفح — الأساس المشترك (الغرف، الروابط الشخصية، النقاط، بطاقة القروب).

الطريقة:
1) أحد يختار اللعبة بالقروب ← بطاقة فيها «🎮 ادخل اللعبة» (رابط t.me/<البوت>?start=wg_<الغرفة>).
2) يضغطه ← خاص البوت ← زينا ترسل له رابطه الشخصي (http://<السيرفر>:<المنفذ>/p/<توكن>).
3) يفتحه بالمتصفح ← WebSocket على نفس المنفذ ← يلعب مع الباقين على الهواء.
الغرف بالذاكرة بس (لو البوت رستر تنتهي). الرابط الشخصي = هوية اللاعب (ما يحتاج تسجيل دخول).
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import secrets
import time

log = logging.getLogger("zina.web_games")

ROOMS: dict[str, "Room"] = {}
TOKENS: dict[str, tuple[str, int]] = {}           # توكن ← (الغرفة، العضو)
LOBBY_TTL = 600.0                                 # غرفة ما بدأت ← تنلغى بعد 10 دقايق
OVER_KEEP = 600.0                                 # بعد النهاية الصفحة تعرض النتيجة 10 دقايق
JOIN_PREFIX = "wg_"
MEDALS = ("🥇", "🥈", "🥉")
_SWEEPER: dict = {"task": None}


def public_base() -> str:
    """رابط صفحة زينا من برا: WEB_PUBLIC_URL، وإلا http://SERVER_IP:المنفذ (Pterodactyl يحط SERVER_IP)."""
    url = (os.getenv("WEB_PUBLIC_URL") or "").strip().rstrip("/")
    if url:
        return url if "://" in url else f"http://{url}"
    from zina import web_server

    port = web_server.STATE.get("port") or web_server.configured_port()
    ip = (os.getenv("SERVER_IP") or "").strip()
    if port and ip and ip not in {"0.0.0.0", "127.0.0.1", "localhost", "::"}:
        return f"http://{ip}:{port}"
    return ""


def web_running() -> bool:
    from zina import web_server

    return bool(web_server.STATE.get("port"))


def member_link(uid: int, name: str) -> str:
    return f'<a href="tg://user?id={int(uid)}">{html.escape(name or "لاعب")}</a>'


class Member:
    def __init__(self, uid: int, name: str):
        self.id = uid
        self.name = (name or "لاعب")[:40]
        self.token = secrets.token_urlsafe(18)
        self.score = 0
        self.sockets: set = set()
        self.joined = time.monotonic()
        self.data: dict = {}

    @property
    def online(self) -> bool:
        return bool(self.sockets)

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "score": self.score, "online": self.online}


class Room:
    kind = ""
    title = ""
    emoji = "🎮"
    rules = ""
    min_players = 2
    max_players = 12
    places = (10, 6, 3)                              # نقاط البنك للأول والثاني والثالث (لو نقاطهم > 0)

    def __init__(self, bot, chat_id: int, owner_id: int, owner_name: str):
        self.bot = bot
        self.rid = secrets.token_hex(4)
        while self.rid in ROOMS:
            self.rid = secrets.token_hex(4)
        self.chat_id = chat_id
        self.owner_id = owner_id
        self.members: dict[int, Member] = {}
        self.phase = "lobby"                          # lobby / play / over
        self.card_id: int | None = None
        self.created = time.monotonic()
        self.ended_at: float | None = None
        self.task: asyncio.Task | None = None
        self.bot_username = ""
        self.result_lines: list[str] = []
        self.add_member(owner_id, owner_name)

    # ─────────── الأعضاء والرسائل ───────────
    def add_member(self, uid: int, name: str) -> Member | None:
        if uid in self.members:
            return self.members[uid]
        if len(self.members) >= self.max_players or self.phase == "over":
            return None
        member = Member(uid, name)
        self.members[uid] = member
        TOKENS[member.token] = (self.rid, uid)
        self.on_member_added(member)
        return member

    def on_member_added(self, member: Member) -> None:
        """للعبة: لاعب دخل (حتى وسط اللعب)."""

    @property
    def online(self) -> list[Member]:
        return [m for m in self.members.values() if m.online]

    async def send(self, member: Member, payload: dict) -> None:
        for ws in list(member.sockets):
            try:
                await ws.send_json(payload)
            except Exception:  # noqa: BLE001 — صفحة انقفلت
                member.sockets.discard(ws)

    async def broadcast(self, payload: dict, only=None, skip: int | None = None) -> None:
        for member in list(self.members.values()):
            if member.id == skip or (only is not None and member.id not in only):
                continue
            await self.send(member, payload)

    async def push_state(self) -> None:
        for member in list(self.members.values()):
            if member.online:
                await self.send(member, self.state_for(member))

    def state_for(self, member: Member) -> dict:
        return {"t": "state", "game": self.kind, "title": self.title, "phase": self.phase, "me": member.id,
                "owner": member.id == self.owner_id, "players": self.players_public(),
                "result": self.result_lines if self.phase == "over" else []}

    def players_public(self) -> list[dict]:
        return [m.public() for m in self.members.values()]

    async def connect(self, member: Member, ws) -> None:
        member.sockets.add(ws)
        await self.push_state()
        await self.on_connect(member)

    async def disconnect(self, member: Member, ws) -> None:
        member.sockets.discard(ws)
        if self.phase != "over":
            await self.push_state()

    async def on_connect(self, member: Member) -> None:
        """للعبة: يرسل للصفحة اللي انفتحت اللي فاتها (مثل الرسمة)."""

    async def on_message(self, member: Member, data: dict) -> None:
        """للعبة: رسالة من الصفحة."""

    # ─────────── المراحل ───────────
    def can_start(self) -> str:
        if self.phase != "lobby":
            return "اللعبة بدأت 🙂"
        if len(self.online) < self.min_players:
            return f"لازم {self.min_players} لاعبين على الأقل فاتحين صفحة اللعبة"
        return ""

    async def start(self) -> str:
        problem = self.can_start()
        if problem:
            return problem
        self.phase = "play"
        self.task = asyncio.create_task(self._run_safe(), name=f"web-game-{self.rid}")
        await self.refresh_card()
        return ""

    async def _run_safe(self) -> None:
        try:
            await self.run()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("🌐 لعبة %s طاحت", self.rid)
        if self.phase != "over":
            await self.finish()

    async def run(self) -> None:
        """للعبة: سير اللعبة كامل (جولات، مؤقتات)."""

    def ranking(self) -> list[Member]:
        return sorted(self.members.values(), key=lambda m: (-m.score, m.joined))

    async def finish(self, line: str = "") -> None:
        if self.phase == "over":
            return
        self.phase = "over"
        self.ended_at = time.monotonic()
        ranked = self.ranking()
        lines, rewards = [], {}
        for index, member in enumerate(ranked):
            badge = MEDALS[index] if index < len(MEDALS) else f"{index + 1}."
            bonus = self.places[index] if index < len(self.places) and member.score > 0 else 0
            if bonus:
                rewards[member.id] = bonus
            lines.append(f"{badge} {member.name} — {member.score}" + (f" (+{bonus} بالبنك)" if bonus else ""))
        self.result_lines = ([line] if line else []) + lines
        await self.push_state()
        await self.refresh_card()
        try:
            await record(self, rewards)
        except Exception:  # noqa: BLE001
            log.exception("🌐 حفظ نتيجة %s", self.rid)

    async def cancel(self, line: str = "❌ انلغت اللعبة.") -> None:
        if self.task and not self.task.done():
            self.task.cancel()
        self.phase = "over"
        self.ended_at = time.monotonic()
        self.result_lines = [line]
        await self.push_state()
        await self.refresh_card(cancelled=line)

    def close(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
        for member in self.members.values():
            TOKENS.pop(member.token, None)
            for ws in list(member.sockets):
                asyncio.ensure_future(_close_ws(ws))
        ROOMS.pop(self.rid, None)

    # ─────────── بطاقة القروب ───────────
    def join_url(self) -> str:
        return f"https://t.me/{self.bot_username}?start={JOIN_PREFIX}{self.rid}" if self.bot_username else ""

    def card(self, cancelled: str = ""):
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        head = f"{self.emoji} <b>{self.title}</b> — لعبة أونلاين بالمتصفح 🌐"
        if cancelled:
            return f"{head}\n\n{cancelled}", None
        if self.phase == "over":
            body = "\n".join(html.escape(line) for line in self.result_lines)
            return f"{head}\n\n🏁 <b>انتهت اللعبة!</b>\n\n{body}", None
        names = "\n".join(f"• {member_link(m.id, m.name)}" for m in self.members.values())
        lines = [head, self.rules, "", f"👥 اللاعبين ({len(self.members)}/{self.max_players}):", names, ""]
        rows = []
        url = self.join_url()
        if self.phase == "lobby":
            lines += ["1️⃣ اضغط «🎮 ادخل اللعبة» ← زينا ترسل لك رابطك بالخاص.",
                      "2️⃣ افتح الرابط بالمتصفح.",
                      f"3️⃣ اللي بدأ اللعبة يضغط «▶️ ابدأ» (يحتاج {self.min_players} فاتحين الصفحة وفوق)."]
            if url:
                rows.append([InlineKeyboardButton(text="🎮 ادخل اللعبة", url=url)])
            rows.append([InlineKeyboardButton(text="▶️ ابدأ", callback_data=f"wg:{self.rid}:s")])
            rows.append([InlineKeyboardButton(text="❌ إلغاء", callback_data=f"wg:{self.rid}:x")])
        else:
            lines += self.progress_lines()
            if url:
                rows.append([InlineKeyboardButton(text="🎮 ادخل / ارجع للعبة", url=url)])
        return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

    def progress_lines(self) -> list[str]:
        return ["🎮 اللعبة شغالة الحين!"]

    async def refresh_card(self, cancelled: str = "") -> None:
        if not self.card_id or self.bot is None:
            return
        text, markup = self.card(cancelled)
        try:
            await self.bot.edit_message_text(text, chat_id=self.chat_id, message_id=self.card_id,
                                             reply_markup=markup, disable_web_page_preview=True)
        except Exception as exc:  # noqa: BLE001
            if "not modified" not in str(exc).lower():
                log.debug("🌐 تحديث بطاقة %s: %s", self.rid, exc)


async def _close_ws(ws) -> None:
    try:
        await ws.close()
    except Exception:  # noqa: BLE001
        pass


def by_token(token: str) -> tuple[Room, Member] | None:
    found = TOKENS.get(token or "")
    if not found:
        return None
    room = ROOMS.get(found[0])
    member = room.members.get(found[1]) if room else None
    return (room, member) if room and member else None


def room_in_chat(chat_id: int) -> Room | None:
    return next((r for r in ROOMS.values() if r.chat_id == chat_id and r.phase != "over"), None)


def register(room: Room) -> Room:
    ROOMS[room.rid] = room
    ensure_sweeper()
    return room


async def record(room: Room, rewards: dict[int, int]) -> None:
    """الفوز ينحسب في «توب الألعاب»، ونقاط البنك للأوائل."""
    from zina.bank import apply_points
    from zina.db import execute

    winner = room.ranking()[0].id if room.members and room.ranking()[0].score > 0 else None
    for member in room.members.values():
        await execute(
            "INSERT INTO online_game_stats(user_id,kind,plays,wins) VALUES(?,?,1,?) "
            "ON CONFLICT(user_id,kind) DO UPDATE SET plays=plays+1, wins=wins+excluded.wins",
            (member.id, f"web_{room.kind}", 1 if member.id == winner else 0),
        )
    for uid, points in rewards.items():
        await apply_points(room.chat_id, uid, points, f"لعبة {room.title} (أونلاين)", f"wg:{room.rid}:{uid}")


# ─────────── التنظيف ───────────
async def sweep(now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    for room in list(ROOMS.values()):
        try:
            if room.phase == "lobby" and now - room.created > LOBBY_TTL:
                await room.cancel("⌛ انلغت — ما بدأت خلال 10 دقايق.")
            elif room.phase == "over" and room.ended_at is not None and now - room.ended_at > OVER_KEEP:
                room.close()
        except Exception:  # noqa: BLE001
            log.exception("🌐 تنظيف %s", room.rid)


async def _sweeper_loop() -> None:
    while ROOMS:
        await asyncio.sleep(15)
        await sweep()
    _SWEEPER["task"] = None


def ensure_sweeper() -> None:
    task = _SWEEPER.get("task")
    if task is not None and not task.done():
        return
    try:
        _SWEEPER["task"] = asyncio.get_running_loop().create_task(_sweeper_loop())
    except RuntimeError:
        _SWEEPER["task"] = None


def reset() -> None:
    """للاختبارات."""
    for room in list(ROOMS.values()):
        if room.task and not room.task.done():
            room.task.cancel()
    ROOMS.clear()
    TOKENS.clear()
    task = _SWEEPER.get("task")
    if task is not None and not task.done():
        task.cancel()
    _SWEEPER["task"] = None
