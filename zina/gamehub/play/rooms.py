"""مدير غرف ZEENA PLAY: إنشاء / انضمام / حركات / مهلة الدور / الانقطاع والرجوع / نهاية المباراة.

المرحلة 2.1: الغرفة تشيل من 2 إلى max_players حق اللعبة (المقعد 0 = صاحب الغرفة):
• لعبة لاعبين اثنين ← تبدأ أول ما يدخل الثاني (نفس المرحلة 1 بالضبط).
• لعبة أكثر ← غرفة انتظار؛ تبدأ لما تمتلي أو لما صاحب الغرفة يضغط «ابدأ» (والعدد ≥ min_players).
• لاعب يطلع من مباراة فيها أكثر من اثنين (خلص وقته / ما رجع / انسحب) ← يطلع هو بس وتكمل للباقين،
  ولما يبقى واحد بس ← هو الفايز. باثنين: اللي يطلع يخسر والثاني يفوز (مثل قبل).

كل شي هنا يصير بالسيرفر — الهوية (uid) تجي من initData اللي تحقق منها web.py، والمتصفح ما يقرر شي:
• غرفة وحدة شغالة لكل لاعب (انتظار أو لعب) — ما ينفع يدخل مباراتين.
• الحركة تنقبل بس من صاحب الدور، وبرقم الحركة الصحيح (n) ← ما ينفع تكرار ولا حركة قديمة.
• مهلة الدور 90 ثانية ← اللي ما لعب يخسر. انقطع النت ← 60 ثانية يرجع فيها وإلا يخسر بالانسحاب.
• كل تغيير ينحفظ (gh_rooms) ← لو البوت رستر وسط مباراة ترجع، واللاعبين ياخذون مهلة يرجعون فيها.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import re
import secrets
import time
from typing import Awaitable, Callable

from zina.gamehub.play.games import AWAY_SECONDS, GAMES, TURN_SECONDS, MoveError
from zina.gamehub.play.store import Store

log = logging.getLogger("zina.gamehub.play")

# TURN_SECONDS (90) و AWAY_SECONDS (60) من games/base.py — نفسها بالشرح وبالمؤقت
START_GRACE_SECONDS = 120          # الخصم دخل وصاحب الغرفة مو فاتح اللعبة / بعد ريستارت البوت
WAIT_SECONDS = 30 * 60             # غرفة تنتظر خصم ← تنلغي بعد 30 دقيقة
RECENT_SECONDS = 10 * 60           # المباراة اللي خلصت تبقى تطلع للاعبيها 10 دقايق
MAX_ACTIVE_ROOMS = 300             # حد الذاكرة على استضافة محدودة
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # بدون O/0/I/1 (تتلخبط)
CODE_LEN = 6
CODE_RE = re.compile(rf"[{CODE_ALPHABET}]{{{CODE_LEN}}}")
ACTIVE = ("waiting", "playing")


class PlayError(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


Listener = Callable[[dict], Awaitable[None]]


def clean_name(user: dict) -> str:
    name = " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip()
    name = "".join(ch for ch in name if ch.isprintable())[:32].strip()
    return name or f"لاعب {str(user.get('id', ''))[-4:]}"


def norm_code(code) -> str:
    return str(code or "").strip().upper()[:16]


class Hub:
    def __init__(self, store: Store | None = None, clock: Callable[[], float] = time.time):
        self.store = store or Store()
        self.clock = clock
        self.rooms: dict[str, dict] = {}
        self.active: dict[int, str] = {}             # لاعب ← غرفته الشغالة
        self.recent: dict[int, tuple[str, float]] = {}   # لاعب ← آخر مباراة خلصت له
        self.online: dict[int, int] = {}             # لاعب ← عدد اتصالاته المفتوحة
        self.lock = asyncio.Lock()
        self.listeners: list[Listener] = []
        self.on_started: Callable[[dict, list[int]], Awaitable[None]] | None = None
        self.task: asyncio.Task | None = None
        self.running = False

    # ─── التشغيل والإيقاف (مع سيرفر النفق) ───
    async def start(self, *, ticker: bool = True) -> None:
        if self.running:
            return
        self.lock = asyncio.Lock()                    # مربوط بالـ event loop الحالي (البوت بعد os.execv = loop جديد)
        await self.store.open()
        await self.store.cleanup(self.clock())
        now = self.clock()
        for room in await self.store.load_active():
            game = GAMES.get(room.get("game"))
            if game is None or not 1 <= len(room.get("players") or []) <= game.max_players:
                continue
            room.setdefault("out", [])                # غرف انحفظت قبل المرحلة 2.1
            if room["status"] == "playing":           # رجعنا بعد ريستارت: كل لاعب ياخذ مهلة يرجع فيها
                room["away"] = {str(p["id"]): now + START_GRACE_SECONDS
                                for i, p in enumerate(room["players"]) if i not in room["out"]}
                room["deadline"] = now + TURN_SECONDS
            self.rooms[room["code"]] = room
            for i, player in enumerate(room["players"]):
                if i not in room["out"]:
                    self.active[player["id"]] = room["code"]
        self.running = True
        if ticker:
            self.task = asyncio.create_task(self._ticker(), name="gamehub-play-ticker")

    async def stop(self) -> None:
        self.running = False
        task, self.task = self.task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.store.close()
        self.rooms.clear()
        self.active.clear()
        self.recent.clear()
        self.online.clear()

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception("ZEENA PLAY: مؤقت الغرف")

    # ─── أدوات ───
    def _new_code(self) -> str:
        while True:
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
            if code not in self.rooms:
                return code

    @staticmethod
    def seat_of(room: dict, uid: int) -> int | None:
        for i, player in enumerate(room["players"]):
            if player["id"] == uid:
                return i
        return None

    def current(self, uid: int) -> dict | None:
        code = self.active.get(uid)
        if code is None:
            recent = self.recent.get(uid)
            code = recent[0] if recent else None
        return self.rooms.get(code) if code else None

    async def _publish(self, *rooms: dict) -> None:
        for room in rooms:
            for listener in list(self.listeners):
                try:
                    await listener(room)
                except Exception:  # noqa: BLE001
                    log.exception("ZEENA PLAY: إرسال تحديث الغرفة")

    async def _finish(self, room: dict, winner_seat: int | None, reason: str, line: list | None = None) -> None:
        """نهاية المباراة. winner_seat = None ← تعادل (أو ما بقى أحد)."""
        now = self.clock()
        winner = room["players"][winner_seat]["id"] if winner_seat is not None else None
        room.update(status="finished", ended=now, updated=now, deadline=None, away={},
                    result={"winner": winner, "reason": reason, "line": line or []})
        for player in room["players"]:
            self.active.pop(player["id"], None)
            self.recent[player["id"]] = (room["code"], now)
        await self.store.save(room)
        await self.store.record(room)

    async def _cancel(self, room: dict, reason: str) -> None:
        now = self.clock()
        room.update(status="cancelled", updated=now, ended=now, deadline=None,
                    result={"winner": None, "reason": reason, "line": []})
        for player in room["players"]:
            if self.active.get(player["id"]) == room["code"]:
                self.active.pop(player["id"], None)
        await self.store.save(room)

    # ─── المقاعد ───
    @staticmethod
    def alive(room: dict) -> list[int]:
        """المقاعد اللي باقية باللعب (ما طلعت)."""
        out = room.get("out") or []
        return [i for i in range(len(room["players"])) if i not in out]

    def _next(self, room: dict, seat: int) -> int:
        n = len(room["players"])
        for step in range(1, n + 1):
            nxt = (seat + step) % n
            if nxt not in room["out"]:
                return nxt
        return seat

    async def _drop(self, room: dict, seat: int, reason: str) -> None:
        """لاعب طلع (خلص وقته / ما رجع / انسحب). باثنين ← الثاني يفوز. بأكثر ← يطلع هو وتكمل."""
        rest = [i for i in self.alive(room) if i != seat]
        if len(rest) <= 1:
            await self._finish(room, rest[0] if rest else None, reason)
            return
        now = self.clock()
        uid = room["players"][seat]["id"]
        room["out"].append(seat)
        room["away"].pop(str(uid), None)
        GAMES[room["game"]].skip(room["state"], seat)
        if self.active.get(uid) == room["code"]:
            self.active.pop(uid, None)
        self.recent[uid] = (room["code"], now)
        if room["turn"] == seat:
            room["turn"] = self._next(room, seat)
            room["deadline"] = now + TURN_SECONDS
        room["updated"] = now
        await self.store.save(room)

    def _begin(self, room: dict, now: float) -> list[int]:
        """تبدأ المباراة: حالة اللعبة + قرعة مين يبدأ + مهلة للي مو فاتحين اللعبة. ترجع اللي لازم ننبههم."""
        game = GAMES[room["game"]]
        n = len(room["players"])
        room.update(status="playing", state=game.start(n), turn=secrets.randbelow(n),
                    started=now, updated=now, deadline=now + TURN_SECONDS, away={}, out=[])
        offline = []
        for player in room["players"]:
            if not self.online.get(player["id"]):
                offline.append(player["id"])
                room["away"][str(player["id"])] = now + START_GRACE_SECONDS
        return offline

    async def _notify(self, room: dict, offline: list[int]) -> None:
        if offline and self.on_started is not None:
            try:
                await self.on_started(room, offline)
            except Exception:  # noqa: BLE001
                log.exception("ZEENA PLAY: تنبيه بداية المباراة")

    # ─── أوامر اللاعبين ───
    async def create(self, user: dict, game: str) -> dict:
        uid = user["id"]
        async with self.lock:
            if game not in GAMES:
                raise PlayError("bad_game")
            if uid in self.active:
                raise PlayError("busy")
            if sum(1 for r in self.rooms.values() if r["status"] in ACTIVE) >= MAX_ACTIVE_ROOMS:
                raise PlayError("server_full")
            now = self.clock()
            room = {"code": self._new_code(), "game": game, "status": "waiting",
                    "players": [{"id": uid, "name": clean_name(user)}], "state": None, "turn": 0,
                    "deadline": None, "away": {}, "out": [], "result": None,
                    "created": now, "updated": now, "started": None, "ended": None}
            self.rooms[room["code"]] = room
            self.active[uid] = room["code"]
            self.recent.pop(uid, None)
            await self.store.save(room)
        await self._publish(room)
        return room

    async def join(self, user: dict, code) -> dict:
        uid, code = user["id"], norm_code(code)
        offline: list[int] = []
        async with self.lock:
            if not CODE_RE.fullmatch(code):
                raise PlayError("no_room")
            room = self.rooms.get(code)
            if room is None:
                raise PlayError("no_room")
            rejoin = self.seat_of(room, uid) is not None    # صاحب الغرفة / لاعب فيها يرجع لها
            if not rejoin:
                game = GAMES[room["game"]]
                if room["status"] != "waiting" or len(room["players"]) >= game.max_players:
                    raise PlayError("full" if room["status"] == "playing" else "finished")
                if uid in self.active:
                    raise PlayError("busy")
                now = self.clock()
                room["players"].append({"id": uid, "name": clean_name(user)})
                room["updated"] = now
                self.active[uid] = code
                self.recent.pop(uid, None)
                if len(room["players"]) >= game.max_players:      # امتلت ← تبدأ (لعبة الاثنين: على طول)
                    offline = self._begin(room, now)
                await self.store.save(room)
        await self._publish(room)
        await self._notify(room, offline)
        return room

    async def begin(self, user: dict, code) -> dict:
        """صاحب الغرفة يبدأ لعبة جماعية قبل ما تمتلي (لازم العدد ≥ min_players)."""
        uid, code = user["id"], norm_code(code)
        async with self.lock:
            room = self.rooms.get(code)
            if room is None:
                raise PlayError("no_room")
            seat = self.seat_of(room, uid)
            if seat is None:
                raise PlayError("not_player")
            if seat != 0:
                raise PlayError("not_host")
            if room["status"] != "waiting":
                raise PlayError("not_waiting")
            if len(room["players"]) < GAMES[room["game"]].min_players:
                raise PlayError("need_players")
            offline = self._begin(room, self.clock())
            await self.store.save(room)
        await self._publish(room)
        await self._notify(room, offline)
        return room

    async def move(self, user: dict, code, move, n) -> dict:
        uid, code = user["id"], norm_code(code)
        async with self.lock:
            room = self.rooms.get(code)
            if room is None:
                raise PlayError("no_room")
            seat = self.seat_of(room, uid)
            if seat is None:
                raise PlayError("not_player")
            if room["status"] != "playing":
                raise PlayError("not_playing")
            if seat in room["out"]:
                raise PlayError("out")
            if isinstance(n, bool) or not isinstance(n, int) or n != room["state"]["moves"]:
                raise PlayError("stale")              # حركة مكررة/قديمة (ضغطتين أو رسالة متأخرة)
            if room["turn"] != seat:
                raise PlayError("not_your_turn")
            state = copy.deepcopy(room["state"])      # الحركة المرفوضة ما تخرب الحالة
            try:
                outcome = GAMES[room["game"]].apply(state, seat, move)
            except MoveError as exc:
                raise PlayError(exc.reason) from exc
            now = self.clock()
            room.update(state=state, updated=now)
            room["away"].pop(str(uid), None)            # لعب = موجود
            if outcome.over:
                await self._finish(room, outcome.winner, "draw" if outcome.draw else "win", outcome.line)
            else:
                if not outcome.again:
                    room["turn"] = self._next(room, seat)
                room["deadline"] = now + TURN_SECONDS
                await self.store.save(room)
        await self._publish(room)
        return room

    async def leave(self, user: dict) -> dict | None:
        """بالانتظار: صاحب الغرفة = إلغاء، غيره = يطلع من الغرفة بس. باللعب = انسحاب."""
        uid = user["id"]
        async with self.lock:
            room = self.rooms.get(self.active.get(uid, ""))
            if room is None:
                return None
            seat = self.seat_of(room, uid)
            if room["status"] == "waiting" and seat == 0:
                await self._cancel(room, "cancelled")
            elif room["status"] == "waiting":
                room["players"].pop(seat)
                room["updated"] = self.clock()
                self.active.pop(uid, None)
                await self.store.save(room)
            else:
                await self._drop(room, seat, "resign")
        await self._publish(room)
        return room

    # ─── الاتصال ───
    async def connected(self, uid: int) -> None:
        self.online[uid] = self.online.get(uid, 0) + 1
        room = self.rooms.get(self.active.get(uid, ""))
        if room is not None:
            room["away"].pop(str(uid), None)           # رجع خلال المهلة ← ما يخسر
            await self._publish(room)                  # والخصم يشوفه «متصل»

    async def disconnected(self, uid: int) -> None:
        left = self.online.get(uid, 1) - 1
        if left > 0:
            self.online[uid] = left
            return
        self.online.pop(uid, None)
        room = self.rooms.get(self.active.get(uid, ""))
        if room is not None and room["status"] == "playing":
            room["away"][str(uid)] = self.clock() + AWAY_SECONDS
            await self._publish(room)

    # ─── المؤقت (كل ثانية) ───
    async def tick(self) -> None:
        changed = []
        async with self.lock:
            now = self.clock()
            for room in list(self.rooms.values()):
                if room["status"] == "waiting" and now - room["created"] > WAIT_SECONDS:
                    await self._cancel(room, "expired")
                    changed.append(room)
                elif room["status"] == "playing":
                    gone = next((uid for uid, at in room["away"].items() if now >= at), None)
                    if gone is not None:
                        await self._drop(room, self.seat_of(room, int(gone)), "abandon")
                        changed.append(room)
                    elif room["deadline"] and now >= room["deadline"]:
                        await self._drop(room, room["turn"], "timeout")
                        changed.append(room)
            for code, room in list(self.rooms.items()):
                if room["status"] not in ACTIVE and now - room["updated"] > RECENT_SECONDS:
                    del self.rooms[code]
            for uid, (code, at) in list(self.recent.items()):
                if now - at > RECENT_SECONDS or code not in self.rooms:
                    del self.recent[uid]
        await self._publish(*changed)

    # ─── اللي يشوفه كل لاعب ───
    def view(self, room: dict, uid: int) -> dict:
        now = self.clock()
        game = GAMES[room["game"]]
        out = room.get("out") or []
        seat = self.seat_of(room, uid)
        players = []
        for i, player in enumerate(room["players"]):
            away_at = room["away"].get(str(player["id"]))
            players.append({"id": player["id"], "name": player["name"],
                            "online": bool(self.online.get(player["id"])),
                            "away": max(0, int(away_at - now)) if away_at else None, "out": i in out})
        return {"code": room["code"], "game": room["game"], "title": game.title, "emoji": game.emoji,
                "status": room["status"], "players": players, "seat": seat,
                "min": game.min_players, "max": game.max_players,
                "turn": room["turn"], "left": max(0, int(room["deadline"] - now)) if room["deadline"] else None,
                "state": game.view(room["state"], seat), "result": room["result"]}


HUB = Hub()
