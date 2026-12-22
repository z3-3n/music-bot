"""ZEENA PLAY المرحلة 2.1: عقد الألعاب لعدة لاعبين + «❔ شرح اللعبة» + XO،
مع التأكد إن كونكت فور وسكوير ما تغيّر فيها شي، وإن بيانات المرحلة 1 المحفوظة تشتغل."""
import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import aiohttp

from zina.gamehub import auth, probe, tunnel
from zina.gamehub.play import links
from zina.gamehub.play import router as play_router
from zina.gamehub.play.games import (AWAY_SECONDS, GAMES, SOON, TURN_SECONDS, ConnectFour, Game, MoveError,
                                     Outcome, Squares, XO, catalog)
from zina.gamehub.play.games.base import _int, players_text
from zina.gamehub.play.rooms import Hub, PlayError
from zina.gamehub.play.store import Store, db_path

TOKEN = "123456:TEST"
A = {"id": 101, "first_name": "علي"}
B = {"id": 202, "first_name": "بدر"}
C = {"id": 303, "first_name": "سارة"}
D = {"id": 404, "first_name": "دانة"}
E = {"id": 505, "first_name": "زياد"}


class Race(Game):
    """لعبة تجريبية لـ 2-4 لاعبين (للاختبارات بس): كل حركة +1، أول واحد يوصل 3 يفوز."""
    id = "race"
    title = "سباق"
    emoji = "🏁"
    blurb = "تجريبية"
    min_players = 2
    max_players = 4
    rules = {"goal": "توصل 3 أول", "how": ["اضغط"], "win": "أول واحد يوصل 3"}

    def start(self, players):
        return {"moves": 0, "score": [0] * players, "skipped": [], "secret": list(range(players))}

    def apply(self, state, seat, move):
        if move != {"add": 1}:
            raise MoveError("bad_move")
        state["moves"] += 1
        state["score"][seat] += 1
        return Outcome(winner=seat) if state["score"][seat] >= 3 else Outcome()

    def view(self, state, seat):                      # معلومة مخفية: كل واحد يشوف رقمه السري بس
        if state is None:
            return None
        shown = dict(state)
        shown["secret"] = [v if i == seat else None for i, v in enumerate(state["secret"])]
        return shown

    def skip(self, state, seat):
        state["skipped"].append(seat)


# ═══════════════════════════ XO ═══════════════════════════
class XOTests(unittest.TestCase):
    def setUp(self):
        self.g = XO()
        self.s = self.g.new()

    def play(self, *moves):
        out = None
        for i, (r, c) in enumerate(moves):
            out = self.g.apply(self.s, i % 2, {"r": r, "c": c})
        return out

    def test_empty_3x3_board(self):
        self.assertEqual(self.s["board"], [[0, 0, 0]] * 3)
        self.assertEqual((self.s["moves"], self.s["x"]), (0, None))

    def test_first_mover_is_x_even_if_seat_1_starts(self):
        self.g.apply(self.s, 1, {"r": 1, "c": 1})
        self.assertEqual(self.s["x"], 1)
        self.g.apply(self.s, 0, {"r": 0, "c": 0})
        self.assertEqual(self.s["x"], 1)
        self.assertEqual(self.s["board"][1][1], 2)
        self.assertEqual(self.s["last"], [0, 0])

    def test_rows_columns_and_diagonals_win(self):
        cases = {
            "row": ([(0, 0), (1, 0), (0, 1), (1, 1), (0, 2)], [[0, 0], [0, 1], [0, 2]]),
            "col": ([(0, 2), (0, 0), (1, 2), (1, 0), (2, 2)], [[0, 2], [1, 2], [2, 2]]),
            "diag": ([(0, 0), (0, 1), (1, 1), (0, 2), (2, 2)], [[0, 0], [1, 1], [2, 2]]),
            "anti": ([(0, 2), (0, 0), (1, 1), (0, 1), (2, 0)], [[0, 2], [1, 1], [2, 0]]),
        }
        for name, (moves, line) in cases.items():
            self.s = self.g.new()
            out = self.play(*moves)
            self.assertEqual((out.winner, out.line), (0, line), name)
            self.assertTrue(out.over)

    def test_second_player_can_win(self):
        out = self.play((0, 0), (1, 0), (0, 1), (1, 1), (2, 2), (1, 2))
        self.assertEqual(out.winner, 1)

    def test_full_board_without_line_is_a_draw(self):
        # X O X / X O O / O X X
        out = self.play((0, 0), (0, 1), (0, 2), (1, 1), (1, 0), (1, 2), (2, 1), (2, 0), (2, 2))
        self.assertTrue(out.draw)
        self.assertIsNone(out.winner)

    def test_win_on_the_last_cell_is_a_win_not_a_draw(self):
        # X O X / O O X / O X X ← X يكمل العمود الثالث بالخانة التاسعة
        out = self.play((0, 0), (0, 1), (0, 2), (1, 1), (2, 1), (1, 0), (1, 2), (2, 0), (2, 2))
        self.assertEqual(out.winner, 0)
        self.assertFalse(out.draw)
        self.assertEqual(out.line, [[0, 2], [1, 2], [2, 2]])

    def test_taken_and_bad_cells_are_rejected_without_changes(self):
        self.g.apply(self.s, 0, {"r": 0, "c": 0})
        with self.assertRaises(MoveError) as ctx:
            self.g.apply(self.s, 1, {"r": 0, "c": 0})
        self.assertEqual(ctx.exception.reason, "taken")
        for bad in ({"r": 3, "c": 0}, {"r": 0, "c": -1}, {"r": "1", "c": 1}, {"r": True, "c": 1},
                    {"r": 1.0, "c": 1}, {"r": 1}, {}, None, [1, 1], "a1"):
            with self.assertRaises(MoveError, msg=bad):
                self.g.apply(self.s, 1, bad)
        self.assertEqual(self.s["moves"], 1)


# ═══════════════════════════ العقد والشرح ═══════════════════════════
class ContractAndRulesTests(unittest.TestCase):
    def test_every_available_game_has_a_complete_arabic_explanation(self):
        for game in GAMES.values():
            rules = game.explain()
            for key in ("goal", "how", "win", "players", "round"):
                self.assertTrue(rules.get(key), (game.id, key))
            self.assertIsInstance(rules["how"], list)
            self.assertIn(str(TURN_SECONDS), rules["round"])
            self.assertIn(str(AWAY_SECONDS), rules["round"])
            self.assertEqual(rules["players"], "لاعبين اثنين")
            self.assertRegex(rules["goal"], r"[\u0600-\u06FF]")       # عربي
            self.assertTrue(rules.get("example"), game.id)

    def test_rules_describe_the_real_rules(self):
        self.assertIn("7 أعمدة × 6 صفوف", " ".join(GAMES["connect4"].rules["how"]))
        self.assertIn("4", GAMES["connect4"].rules["win"])
        squares = " ".join(GAMES["squares"].rules["how"])
        self.assertIn("25 مربع", squares)
        self.assertIn("تلعب مرة ثانية", squares)
        self.assertIn("تعادل", GAMES["squares"].rules["draw"])
        self.assertIn("3", GAMES["xo"].rules["win"])

    def test_catalog_has_players_count_and_rules_and_soon_games_have_none(self):
        items = {i["id"]: i for i in catalog()}
        for gid in GAMES:
            self.assertEqual((items[gid]["min"], items[gid]["max"]), (2, 2))
            self.assertIn("rules", items[gid])
        for gid, _title, _emoji in SOON:
            self.assertEqual(items[gid]["status"], "soon")
            self.assertNotIn("rules", items[gid])
        json.dumps(catalog(), ensure_ascii=False)

    def test_players_text(self):
        self.assertEqual(players_text(2, 2), "لاعبين اثنين")
        self.assertEqual(players_text(3, 3), "3 لاعبين")
        self.assertEqual(players_text(2, 8), "من 2 إلى 8 لاعبين")
        self.assertEqual(Race().explain()["players"], "من 2 إلى 4 لاعبين")

    def test_connect4_and_squares_are_unchanged(self):
        """نفس حالة البداية ونفس النتائج حق المرحلة 1 (start = new لألعاب الاثنين)."""
        c4, sq = ConnectFour(), Squares()
        self.assertEqual(c4.start(2), c4.new())
        self.assertEqual(sq.start(2), sq.new())
        self.assertEqual((c4.ROWS, c4.COLS, sq.SIZE), (6, 7, 5))
        state = c4.new()
        for col in (0, 1, 0, 1, 0, 1):
            c4.apply(state, 0 if col == 0 else 1, {"col": col})
        self.assertEqual(c4.apply(state, 0, {"col": 0}).winner, 0)
        state = sq.new()
        for move in ({"k": "h", "r": 0, "c": 0}, {"k": "h", "r": 1, "c": 0}, {"k": "v", "r": 0, "c": 0}):
            self.assertFalse(sq.apply(state, 0, move).again)
        self.assertTrue(sq.apply(state, 1, {"k": "v", "r": 0, "c": 1}).again)
        self.assertEqual(c4.view(state, 0), state)                     # ما فيها معلومات مخفية

    def test_base_helpers(self):
        with self.assertRaises(NotImplementedError):
            Game().start(2)
        with self.assertRaises(MoveError):
            _int(None, 0, 1, "x")
        self.assertIsNone(Game().skip({}, 0))


# ═══════════════════════════ الغرف لعدة لاعبين ═══════════════════════════
class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class MultiRoomTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(tunnel, "DATA_DIR", Path(self.tmp.name) / "gamehub_data"),
                        patch.dict(GAMES, {"race": Race()})]
        for p in self.patches:
            p.start()
        self.clock = Clock()
        self.hub = Hub(Store(), clock=self.clock)
        await self.hub.start(ticker=False)
        for user in (A, B, C, D, E):
            await self.hub.connected(user["id"])

    async def asyncTearDown(self):
        await self.hub.stop()
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    async def lobby(self, *users):
        room = await self.hub.create(A, "race")
        for user in users:
            await self.hub.join(user, room["code"])
        return room

    async def go(self, room, first=0):
        """صاحب الغرفة يضغط «ابدأ» — والقرعة تطلع first."""
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=first):
            await self.hub.begin(A, room["code"])

    def user(self, room, seat):
        uid = room["players"][seat]["id"]
        return next(u for u in (A, B, C, D, E) if u["id"] == uid)

    async def play(self, room, seat):
        return await self.hub.move(self.user(room, seat), room["code"], {"add": 1}, room["state"]["moves"])

    async def test_group_room_waits_until_full_then_starts_by_itself(self):
        room = await self.lobby(B, C)
        self.assertEqual(room["status"], "waiting")
        self.assertEqual(len(room["players"]), 3)
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=2):
            await self.hub.join(D, room["code"])
        self.assertEqual(room["status"], "playing")
        self.assertEqual(room["state"]["score"], [0, 0, 0, 0])
        self.assertEqual(room["turn"], 2)
        with self.assertRaisesRegex(PlayError, "full"):
            await self.hub.join(E, room["code"])

    async def test_only_the_host_starts_and_only_with_enough_players(self):
        room = await self.hub.create(A, "race")
        with self.assertRaisesRegex(PlayError, "need_players"):
            await self.hub.begin(A, room["code"])
        await self.hub.join(B, room["code"])
        with self.assertRaisesRegex(PlayError, "not_host"):
            await self.hub.begin(B, room["code"])
        with self.assertRaisesRegex(PlayError, "not_player"):
            await self.hub.begin(C, room["code"])
        with self.assertRaisesRegex(PlayError, "no_room"):
            await self.hub.begin(A, "ZZZZZZ")
        await self.hub.begin(A, room["code"])
        self.assertEqual(room["status"], "playing")
        self.assertEqual(len(room["state"]["score"]), 2)
        with self.assertRaisesRegex(PlayError, "not_waiting"):
            await self.hub.begin(A, room["code"])

    async def test_turns_rotate_over_all_players(self):
        room = await self.lobby(B, C)
        await self.go(room, first=0)
        order = []
        for _ in range(6):
            order.append(room["turn"])
            await self.play(room, room["turn"])
        self.assertEqual(order[:3], sorted(order[:3]))
        self.assertEqual(order[:3], order[3:])
        with self.assertRaisesRegex(PlayError, "not_your_turn"):
            await self.play(room, (room["turn"] + 1) % 3)

    async def test_waiting_room_leave_rules(self):
        room = await self.lobby(B, C)
        await self.hub.leave(B)                                       # لاعب عادي يطلع ← الغرفة باقية
        self.assertEqual([p["id"] for p in room["players"]], [A["id"], C["id"]])
        self.assertEqual(room["status"], "waiting")
        self.assertNotIn(B["id"], self.hub.active)
        await self.hub.create(B, "xo")                                 # وصار حر
        await self.hub.leave(A)                                       # صاحب الغرفة يطلع ← تنلغي للكل
        self.assertEqual(room["status"], "cancelled")
        self.assertNotIn(C["id"], self.hub.active)

    async def test_timeout_drops_one_player_and_the_match_continues(self):
        room = await self.lobby(B, C)
        await self.go(room, first=1)
        self.assertEqual(room["turn"], 1)
        self.clock.now += TURN_SECONDS
        await self.hub.tick()
        self.assertEqual(room["status"], "playing")
        self.assertEqual(room["out"], [1])
        self.assertEqual(room["state"]["skipped"], [1])               # اللعبة انبلغت
        self.assertEqual(room["turn"], 2)
        self.assertEqual(room["deadline"], self.clock.now + TURN_SECONDS)
        self.assertNotIn(B["id"], self.hub.active)
        self.assertIs(self.hub.current(B["id"]), room)                 # يقدر يتابع
        with self.assertRaisesRegex(PlayError, "out"):
            await self.hub.move(B, room["code"], {"add": 1}, room["state"]["moves"])
        view = self.hub.view(room, A["id"])
        self.assertEqual([p["out"] for p in view["players"]], [False, True, False])
        await self.play(room, 2)
        self.assertEqual(room["turn"], 0)                             # يتخطى المقعد اللي طلع
        await self.play(room, 0)
        self.assertEqual(room["turn"], 2)

    async def test_last_player_standing_wins(self):
        room = await self.lobby(B, C)
        await self.go(room, first=0)
        await self.hub.leave(A)                                       # انسحاب: يطلع ويكملون
        self.assertEqual(room["status"], "playing")
        self.assertEqual(room["turn"], 1)
        await self.hub.disconnected(C["id"])                          # سارة انقطعت وما رجعت
        self.clock.now += AWAY_SECONDS
        await self.hub.tick()
        self.assertEqual(room["status"], "finished")
        self.assertEqual(room["result"]["winner"], B["id"])
        self.assertEqual(room["result"]["reason"], "abandon")

    async def test_game_win_with_three_players_is_recorded_for_everyone(self):
        room = await self.lobby(B, C)
        await self.go(room, first=0)
        for _ in range(3):
            for seat in range(3):
                if room["status"] == "playing":
                    await self.play(room, seat)
        self.assertEqual(room["result"]["winner"], A["id"])
        for user, won in ((A, 1), (B, 0), (C, 0)):
            self.assertEqual(await self.hub.store.stats(user["id"]), {"played": 1, "won": won})
        with sqlite3.connect(db_path()) as db:
            rows = db.execute("SELECT user, seat FROM gh_match_players WHERE code=? ORDER BY seat",
                              (room["code"],)).fetchall()
        self.assertEqual(rows, [(A["id"], 0), (B["id"], 1), (C["id"], 2)])

    async def test_hidden_information_is_per_player(self):
        room = await self.lobby(B, C)
        await self.hub.begin(A, room["code"])
        self.assertEqual(self.hub.view(room, B["id"])["state"]["secret"], [None, 1, None])
        self.assertEqual(self.hub.view(room, E["id"])["state"]["secret"], [None, None, None])
        self.assertEqual(room["state"]["secret"], [0, 1, 2])          # الأصل ما تغيّر

    async def test_view_has_min_max_and_two_player_rooms_still_start_immediately(self):
        room = await self.lobby(B)
        view = self.hub.view(room, A["id"])
        self.assertEqual((view["min"], view["max"], view["status"]), (2, 4, "waiting"))
        xo = await self.hub.create(C, "xo")
        await self.hub.join(D, xo["code"])
        self.assertEqual(xo["status"], "playing")
        self.assertEqual(self.hub.view(xo, C["id"])["max"], 2)

    async def test_group_match_survives_a_restart_with_out_players(self):
        room = await self.lobby(B, C)
        await self.go(room, first=0)
        await self.hub.leave(A)
        code = room["code"]
        await self.hub.stop()
        self.hub = Hub(Store(), clock=self.clock)
        await self.hub.start(ticker=False)
        again = self.hub.rooms[code]
        self.assertEqual(again["out"], [0])
        self.assertEqual(set(again["away"]), {str(B["id"]), str(C["id"])})   # اللي طلع ما ياخذ مهلة
        self.assertNotIn(A["id"], self.hub.active)
        self.assertEqual(self.hub.active[B["id"]], code)


# ═══════════════════════════ XO بالغرف + توافق بيانات المرحلة 1 ═══════════════════════════
class XORoomAndCompatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(tunnel, "DATA_DIR", Path(self.tmp.name) / "gamehub_data")
        self.patch.start()
        self.clock = Clock()
        self.hub = Hub(Store(), clock=self.clock)

    async def asyncTearDown(self):
        await self.hub.stop()
        self.patch.stop()
        self.tmp.cleanup()

    async def test_full_xo_match_and_timeout(self):
        await self.hub.start(ticker=False)
        room = await self.hub.create(A, "xo")
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=1):
            await self.hub.join(B, room["code"])
        self.assertEqual(room["turn"], 1)
        moves = [(B, 1, 1), (A, 0, 0), (B, 0, 2), (A, 2, 0), (B, 1, 0), (A, 1, 2), (B, 2, 1), (A, 0, 1)]
        for user, r, c in moves:
            await self.hub.move(user, room["code"], {"r": r, "c": c}, room["state"]["moves"])
        self.assertEqual(room["state"]["x"], 1)                         # بدر بدأ ← هو X
        await self.hub.move(B, room["code"], {"r": 2, "c": 2}, 8)
        self.assertEqual(room["result"]["reason"], "draw")
        other = await self.hub.create(C, "xo")
        await self.hub.join(D, other["code"])
        self.clock.now += TURN_SECONDS
        await self.hub.tick()
        self.assertEqual(other["result"]["reason"], "timeout")

    async def test_phase1_room_snapshot_and_stats_still_load(self):
        """غرفة وسجل انحفظوا بالمرحلة 1 (بدون out وبدون gh_match_players) ← يشتغلون عادي."""
        path = db_path()
        path.parent.mkdir(parents=True)
        old_room = {"code": "OLDABC", "game": "connect4", "status": "playing",
                    "players": [{"id": A["id"], "name": "علي"}, {"id": B["id"], "name": "بدر"}],
                    "state": ConnectFour().new(), "turn": 0, "deadline": 1.0, "away": {}, "result": None,
                    "created": 1.0, "updated": 1.0, "started": 1.0, "ended": None}
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE gh_rooms (code TEXT PRIMARY KEY, game TEXT NOT NULL, status TEXT NOT NULL,
                                       data TEXT NOT NULL, updated REAL NOT NULL);
                CREATE TABLE gh_matches (code TEXT PRIMARY KEY, game TEXT NOT NULL, p1 INTEGER NOT NULL,
                    p2 INTEGER NOT NULL, winner INTEGER, reason TEXT NOT NULL, moves INTEGER NOT NULL,
                    started REAL, ended REAL NOT NULL);""")
            db.execute("INSERT INTO gh_rooms VALUES(?,?,?,?,?)",
                       ("OLDABC", "connect4", "playing", json.dumps(old_room), time.time()))
            db.execute("INSERT INTO gh_matches VALUES('OLD111','squares',?,?,?,'win',60,1,2)",
                       (A["id"], B["id"], A["id"]))
        await self.hub.start(ticker=False)
        room = self.hub.rooms["OLDABC"]
        self.assertEqual(room["out"], [])
        self.assertEqual(await self.hub.store.stats(A["id"]), {"played": 1, "won": 1})
        await self.hub.connected(A["id"])
        await self.hub.move(A, "OLDABC", {"col": 3}, 0)
        self.assertEqual(room["turn"], 1)
        for _ in range(3):
            await self.hub.move(B, "OLDABC", {"col": 0}, room["state"]["moves"])
            await self.hub.move(A, "OLDABC", {"col": 3}, room["state"]["moves"])
        self.assertEqual(room["result"]["winner"], A["id"])
        self.assertEqual(await self.hub.store.stats(A["id"]), {"played": 2, "won": 2})   # بدون تكرار
        self.assertEqual(await self.hub.store.stats(B["id"]), {"played": 2, "won": 0})


# ═══════════════════════════ WebSocket: «ابدأ» وXO ═══════════════════════════
def init_data(user):
    fields = {"auth_date": str(int(time.time())), "user": json.dumps(user, ensure_ascii=False)}
    fields["hash"] = auth.sign(fields, TOKEN)
    return urlencode(fields)


class WsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        data = Path(self.tmp.name) / "gamehub_data"
        self.patches = [patch.object(tunnel, "DATA_DIR", data), patch.object(tunnel, "STATE_FILE", data / "s.json"),
                        patch("zina.config.BOT_TOKEN", TOKEN), patch.dict(GAMES, {"race": Race()})]
        for p in self.patches:
            p.start()
        probe.reset_limits()
        self.port = await probe.start_server()
        self.base = f"http://127.0.0.1:{self.port}"
        self.session = aiohttp.ClientSession()
        self.sockets = []

    async def asyncTearDown(self):
        for ws in self.sockets:
            await ws.close()
        await self.session.close()
        await probe.stop_server()
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    async def login(self, user):
        ws = await self.session.ws_connect(self.base + "/zp/play/ws")
        self.sockets.append(ws)
        await ws.send_json({"t": "hello", "initData": init_data(user)})
        welcome = await self.recv(ws)
        self.assertEqual(welcome["t"], "welcome")
        return ws, welcome

    async def recv(self, ws, kind=None):
        while True:
            msg = await asyncio.wait_for(ws.receive_json(), 5)
            if kind is None or msg["t"] == kind:
                return msg

    async def playing(self, ws):
        while True:
            room = (await self.recv(ws, "room"))["room"]
            if room["status"] == "playing":
                return room

    async def test_welcome_catalog_carries_rules(self):
        _, welcome = await self.login(A)
        games = {g["id"]: g for g in welcome["games"]}
        self.assertIn("goal", games["xo"]["rules"])
        self.assertIn("round", games["xo"]["rules"])
        self.assertEqual(games["race"]["max"], 4)

    async def test_group_lobby_start_over_websocket(self):
        a, _ = await self.login(A)
        b, _ = await self.login(B)
        c, _ = await self.login(C)
        await a.send_json({"t": "create", "game": "race"})
        code = (await self.recv(a, "room"))["room"]["code"]
        await b.send_json({"t": "join", "code": code})
        await self.recv(a, "room")
        await b.send_json({"t": "start", "code": code})
        self.assertEqual((await self.recv(b, "error"))["reason"], "not_host")
        await c.send_json({"t": "join", "code": code})
        lobby = (await self.recv(a, "room"))["room"]
        self.assertEqual((lobby["status"], len(lobby["players"]), lobby["min"], lobby["max"]), ("waiting", 3, 2, 4))
        await a.send_json({"t": "start", "code": code})
        views = [await self.playing(ws) for ws in (a, b, c)]
        self.assertEqual([v["seat"] for v in views], [0, 1, 2])
        self.assertEqual(views[1]["state"]["secret"], [None, 1, None])  # كل واحد يشوف حقه بس

    async def test_xo_over_websocket(self):
        a, _ = await self.login(A)
        b, _ = await self.login(B)
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=0):
            await a.send_json({"t": "create", "game": "xo"})
            code = (await self.recv(a, "room"))["room"]["code"]
            await b.send_json({"t": "join", "code": code})
            await self.recv(a, "room")
            await self.recv(b, "room")
        n = 0
        for ws, (r, c) in ((a, (0, 0)), (b, (1, 0)), (a, (0, 1)), (b, (1, 1)), (a, (0, 2))):
            await ws.send_json({"t": "move", "code": code, "move": {"r": r, "c": c}, "n": n})
            n += 1
            last = (await self.recv(a, "room"))["room"]
            await self.recv(b, "room")
        self.assertEqual(last["status"], "finished")
        self.assertEqual(last["result"]["winner"], A["id"])
        self.assertEqual(last["result"]["line"], [[0, 0], [0, 1], [0, 2]])
        await b.send_json({"t": "move", "code": code, "move": {"r": 2, "c": 2}, "n": n})
        self.assertEqual((await self.recv(b, "error"))["reason"], "not_playing")


class NotifyTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_notification_lists_the_other_players(self):
        bot = SimpleNamespace(send_message=AsyncMock())
        room = {"code": "ABCDEF", "game": "connect4",
                "players": [{"id": 1, "name": "علي"}, {"id": 2, "name": "<بدر>"}, {"id": 3, "name": "سارة"}]}
        with patch.dict(links.BOT, {"bot": bot}), patch.object(links, "public_url", return_value="https://h.ts.net"):
            await play_router.notify_started(room, [1])
        text = bot.send_message.await_args.args[1]
        self.assertIn("&lt;بدر&gt;، سارة", text)


if __name__ == "__main__":
    unittest.main()
