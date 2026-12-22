"""ZEENA PLAY المرحلة 1: محركات الألعاب + الغرف (أدوار/مهلات/انقطاع/رجوع) + WebSocket حقيقي مع initData
+ منع انتحال الهوية والغش + زر /start ورابط الدعوة."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import aiohttp

from zina.gamehub import auth, probe, tunnel
from zina.gamehub.play import links, rooms, web
from zina.gamehub.play import router as play_router
from zina.gamehub.play.games import GAMES, ConnectFour, MoveError, Squares, catalog
from zina.gamehub.play.rooms import AWAY_SECONDS, TURN_SECONDS, WAIT_SECONDS, Hub, PlayError
from zina.gamehub.play.store import Store

TOKEN = "123456:TEST"
A = {"id": 101, "first_name": "علي"}
B = {"id": 202, "first_name": "ⓑⓐⓓⓡ", "last_name": "🔥"}
C = {"id": 303, "first_name": "Spy"}
# لوحة 7×6 مليانة بدون 4 بخط (للتعادل)
DRAW_BOARD = [[1, 2, 2, 2, 1, 2, 1], [2, 1, 1, 2, 1, 2, 1], [2, 1, 2, 2, 1, 1, 1],
              [1, 1, 2, 1, 2, 1, 2], [1, 2, 2, 2, 1, 1, 2], [1, 2, 1, 2, 1, 2, 2]]


def init_data(user, token=TOKEN, age=0, **extra):
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps(user, ensure_ascii=False), **extra}
    fields["hash"] = auth.sign(fields, token)
    return urlencode(fields)


# ═══════════════════════════ المحركات ═══════════════════════════
class ConnectFourTests(unittest.TestCase):
    def setUp(self):
        self.g = ConnectFour()
        self.s = self.g.new()

    def test_board_is_7x6_and_pieces_fall_to_the_bottom(self):
        self.assertEqual((len(self.s["board"]), len(self.s["board"][0])), (6, 7))
        self.g.apply(self.s, 0, {"col": 3})
        self.g.apply(self.s, 1, {"col": 3})
        self.assertEqual(self.s["board"][5][3], 1)
        self.assertEqual(self.s["board"][4][3], 2)
        self.assertEqual(self.s["last"], [4, 3])
        self.assertEqual(self.s["moves"], 2)

    def test_full_column_and_bad_columns_are_rejected(self):
        for i in range(6):
            self.g.apply(self.s, i % 2, {"col": 0})
        with self.assertRaises(MoveError) as ctx:
            self.g.apply(self.s, 0, {"col": 0})
        self.assertEqual(ctx.exception.reason, "col_full")
        for bad in ({"col": 7}, {"col": -1}, {"col": "3"}, {"col": True}, {"col": 2.0}, {}, [3], None):
            with self.assertRaises(MoveError, msg=bad):
                self.g.apply(self.s, 0, bad)

    def test_wins_horizontal_vertical_and_both_diagonals(self):
        def won(cells):
            s = self.g.new()
            for r, c in cells[:-1]:
                s["board"][r][c] = 1
            r, c = cells[-1]
            # آخر قطعة تنزل بالجاذبية: نعبّي تحتها بقطع الخصم
            for rr in range(5, r, -1):
                if s["board"][rr][c] == 0:
                    s["board"][rr][c] = 2
            return self.g.apply(s, 0, {"col": c})

        horizontal = won([(5, 0), (5, 1), (5, 2), (5, 3)])
        self.assertEqual((horizontal.winner, horizontal.line), (0, [[5, 0], [5, 1], [5, 2], [5, 3]]))
        self.assertEqual(won([(5, 6), (4, 6), (3, 6), (2, 6)]).winner, 0)
        self.assertEqual(won([(5, 0), (4, 1), (3, 2), (2, 3)]).winner, 0)
        self.assertEqual(won([(5, 6), (4, 5), (3, 4), (2, 3)]).winner, 0)
        self.assertTrue(won([(5, 6), (4, 5), (3, 4), (2, 3)]).over)

    def test_three_in_a_row_is_not_a_win(self):
        for col in (0, 1, 2):
            out = self.g.apply(self.s, 0, {"col": col})
        self.assertFalse(out.over)

    def test_full_board_without_four_is_a_draw(self):
        self.s["board"] = [row[:] for row in DRAW_BOARD]
        self.s["board"][0][0] = 0
        self.s["moves"] = 41
        out = self.g.apply(self.s, 0, {"col": 0})
        self.assertTrue(out.draw)
        self.assertIsNone(out.winner)


class SquaresTests(unittest.TestCase):
    def setUp(self):
        self.g = Squares()
        self.s = self.g.new()

    def test_grid_is_5x5_boxes_with_60_lines(self):
        self.assertEqual(self.s["size"], 5)
        self.assertEqual(sum(len(r) for r in self.s["h"]) + sum(len(r) for r in self.s["v"]), 60)
        self.assertEqual(len(self.s["boxes"]) * len(self.s["boxes"][0]), 25)

    def test_taken_and_out_of_range_lines_are_rejected(self):
        self.g.apply(self.s, 0, {"k": "h", "r": 0, "c": 0})
        with self.assertRaises(MoveError) as ctx:
            self.g.apply(self.s, 1, {"k": "h", "r": 0, "c": 0})
        self.assertEqual(ctx.exception.reason, "taken")
        for bad in ({"k": "h", "r": 6, "c": 0}, {"k": "h", "r": 0, "c": 5}, {"k": "v", "r": 5, "c": 0},
                    {"k": "v", "r": 0, "c": 6}, {"k": "d", "r": 0, "c": 0}, {"k": "h", "r": "0", "c": 0}, None):
            with self.assertRaises(MoveError, msg=bad):
                self.g.apply(self.s, 0, bad)

    def test_closing_a_box_scores_it_and_gives_another_turn(self):
        self.assertFalse(self.g.apply(self.s, 0, {"k": "h", "r": 0, "c": 0}).again)
        self.assertFalse(self.g.apply(self.s, 1, {"k": "h", "r": 1, "c": 0}).again)
        self.assertFalse(self.g.apply(self.s, 0, {"k": "v", "r": 0, "c": 0}).again)
        out = self.g.apply(self.s, 1, {"k": "v", "r": 0, "c": 1})
        self.assertTrue(out.again)
        self.assertEqual(self.s["boxes"][0][0], 2)
        self.assertEqual(self.s["score"], [0, 1])

    def test_one_line_can_close_two_boxes(self):
        for move in ({"k": "h", "r": 0, "c": 0}, {"k": "h", "r": 1, "c": 0}, {"k": "v", "r": 0, "c": 0},
                     {"k": "h", "r": 0, "c": 1}, {"k": "h", "r": 1, "c": 1}, {"k": "v", "r": 0, "c": 2}):
            self.g.apply(self.s, 1, move)
        out = self.g.apply(self.s, 0, {"k": "v", "r": 0, "c": 1})
        self.assertTrue(out.again)
        self.assertEqual(self.s["score"], [2, 0])

    def test_last_line_ends_the_game_and_most_boxes_wins(self):
        # نعبّي كل الخطوط إلا واحد؛ المقعد 1 ماخذ كل المربعات إلا الأخير
        for kind in ("h", "v"):
            for r, row in enumerate(self.s[kind]):
                for c in range(len(row)):
                    row[c] = 1
        self.s["h"][5][4] = 0
        self.s["boxes"] = [[2] * 5 for _ in range(5)]
        self.s["boxes"][4][4] = 0
        self.s["score"] = [0, 24]
        self.s["moves"] = 59
        out = self.g.apply(self.s, 0, {"k": "h", "r": 5, "c": 4})
        self.assertEqual(self.s["score"], [1, 24])
        self.assertEqual(out.winner, 1)
        self.assertFalse(out.again)

    def test_equal_boxes_is_a_draw(self):
        self.s["moves"] = 59
        self.s["score"] = [12, 12]
        self.s["h"][0][0] = 0
        out = self.g.apply(self.s, 0, {"k": "h", "r": 0, "c": 0})
        self.assertTrue(out.draw)


class CatalogTests(unittest.TestCase):
    def test_available_games_and_soon_games(self):
        items = {i["id"]: i for i in catalog()}
        self.assertEqual({k for k, v in items.items() if v["status"] == "available"}, {"connect4", "squares", "xo"})
        self.assertTrue(any(v["status"] == "soon" for v in items.values()))
        self.assertEqual(set(GAMES), {"connect4", "squares", "xo"})


# ═══════════════════════════ الغرف ═══════════════════════════
class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class HubCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "gamehub_data"
        self.patch = patch.object(tunnel, "DATA_DIR", self.data)
        self.patch.start()
        self.clock = Clock()
        self.hub = Hub(Store(), clock=self.clock)
        self.events = []

        async def listener(room):
            self.events.append((room["code"], room["status"]))

        self.hub.listeners.append(listener)
        await self.hub.start(ticker=False)

    async def asyncTearDown(self):
        await self.hub.stop()
        self.patch.stop()
        self.tmp.cleanup()

    async def started(self, game="connect4", first=0):
        """مباراة بدأت والطرفين فاتحين اللعبة (اتصال WebSocket واحد لكل واحد)."""
        await self.hub.connected(A["id"])
        await self.hub.connected(B["id"])
        room = await self.hub.create(A, game)
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=first):
            await self.hub.join(B, room["code"])
        return room

    def player(self, room, seat):
        return A if room["players"][seat]["id"] == A["id"] else B

    async def play(self, room, seat, move):
        return await self.hub.move(self.player(room, seat), room["code"], move, room["state"]["moves"])


class RoomTests(HubCase):
    async def test_create_and_join_starts_the_match(self):
        room = await self.hub.create(A, "connect4")
        self.assertEqual(room["status"], "waiting")
        self.assertRegex(room["code"], rooms.CODE_RE)
        await self.hub.join(B, room["code"].lower())               # الكود ما يفرق كبير/صغير
        self.assertEqual(room["status"], "playing")
        self.assertEqual([p["id"] for p in room["players"]], [A["id"], B["id"]])
        self.assertEqual(room["players"][1]["name"], "ⓑⓐⓓⓡ 🔥")    # الاسم كامل بالرموز
        self.assertEqual(room["deadline"], self.clock.now + TURN_SECONDS)
        self.assertIn((room["code"], "playing"), self.events)

    async def test_offline_player_gets_a_start_grace_and_a_move_clears_it(self):
        room = await self.hub.create(A, "connect4")
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=0):
            await self.hub.join(B, room["code"])
        self.assertEqual(set(room["away"]), {str(A["id"]), str(B["id"])})
        await self.hub.move(A, room["code"], {"col": 0}, 0)
        self.assertEqual(set(room["away"]), {str(B["id"])})

    async def test_one_active_room_per_player_and_no_third_player(self):
        room = await self.hub.create(A, "squares")
        with self.assertRaisesRegex(PlayError, "busy"):
            await self.hub.create(A, "connect4")
        self.assertIs(await self.hub.join(A, room["code"]), room)  # صاحب الغرفة يرجع لها عادي
        await self.hub.join(B, room["code"])
        with self.assertRaisesRegex(PlayError, "full"):
            await self.hub.join(C, room["code"])
        with self.assertRaisesRegex(PlayError, "busy"):
            other = await self.hub.create(C, "connect4")
            await self.hub.join(B, other["code"])

    async def test_bad_codes_and_games(self):
        for code in ("", "ABC", "AAAAAA", "../../x", None, "A" * 99):
            with self.assertRaisesRegex(PlayError, "no_room"):
                await self.hub.join(C, code)
        with self.assertRaisesRegex(PlayError, "bad_game"):
            await self.hub.create(C, "chess")

    async def test_only_the_player_whose_turn_it_is_can_move(self):
        room = await self.started(first=0)
        with self.assertRaisesRegex(PlayError, "not_your_turn"):
            await self.hub.move(B, room["code"], {"col": 0}, 0)
        with self.assertRaisesRegex(PlayError, "not_player"):
            await self.hub.move(C, room["code"], {"col": 0}, 0)
        await self.hub.move(A, room["code"], {"col": 0}, 0)
        self.assertEqual(room["turn"], 1)
        with self.assertRaisesRegex(PlayError, "not_your_turn"):
            await self.hub.move(A, room["code"], {"col": 0}, 1)

    async def test_duplicate_or_stale_moves_are_rejected(self):
        room = await self.started(first=0)
        await self.hub.move(A, room["code"], {"col": 0}, 0)
        await self.hub.move(B, room["code"], {"col": 1}, 1)
        for n in (0, 1, 3, "2", True, None):
            with self.assertRaisesRegex(PlayError, "stale"):
                await self.hub.move(A, room["code"], {"col": 2}, n)
        self.assertEqual(room["state"]["moves"], 2)

    async def test_invalid_move_does_not_change_the_state(self):
        room = await self.started(first=0)
        before = json.dumps(room["state"])
        with self.assertRaisesRegex(PlayError, "bad_col"):
            await self.hub.move(A, room["code"], {"col": 99}, 0)
        self.assertEqual(json.dumps(room["state"]), before)
        self.assertEqual(room["turn"], 0)

    async def test_connect4_win_is_recorded_and_frees_the_players(self):
        room = await self.started(first=0)
        for _ in range(3):
            await self.play(room, 0, {"col": 0})
            await self.play(room, 1, {"col": 1})
        await self.play(room, 0, {"col": 0})
        self.assertEqual(room["status"], "finished")
        self.assertEqual(room["result"]["winner"], A["id"])
        self.assertEqual(room["result"]["reason"], "win")
        self.assertEqual(len(room["result"]["line"]), 4)
        self.assertEqual(await self.hub.store.stats(A["id"]), {"played": 1, "won": 1})
        self.assertEqual(await self.hub.store.stats(B["id"]), {"played": 1, "won": 0})
        self.assertIs(self.hub.current(A["id"]), room)              # النتيجة تبقى تطلع له
        await self.hub.create(A, "squares")                          # ويقدر يبدأ غرفة جديدة

    async def test_squares_closing_a_box_keeps_the_turn(self):
        room = await self.started("squares", first=0)
        await self.play(room, 0, {"k": "h", "r": 0, "c": 0})
        await self.play(room, 1, {"k": "h", "r": 1, "c": 0})
        await self.play(room, 0, {"k": "v", "r": 0, "c": 0})
        await self.play(room, 1, {"k": "v", "r": 0, "c": 1})          # B قفل المربع
        self.assertEqual(room["turn"], 1)
        self.assertEqual(room["state"]["score"], [0, 1])
        await self.play(room, 1, {"k": "h", "r": 5, "c": 4})
        self.assertEqual(room["turn"], 0)

    async def test_turn_timeout_after_90_seconds_forfeits(self):
        room = await self.started(first=0)
        self.clock.now += TURN_SECONDS - 1
        await self.hub.tick()
        self.assertEqual(room["status"], "playing")
        self.clock.now += 1
        await self.hub.tick()
        self.assertEqual(room["status"], "finished")
        self.assertEqual(room["result"], {"winner": B["id"], "reason": "timeout", "line": []})

    async def test_each_move_resets_the_turn_timer(self):
        room = await self.started(first=0)
        self.clock.now += 80
        await self.hub.move(A, room["code"], {"col": 0}, 0)
        self.clock.now += 80
        await self.hub.tick()
        self.assertEqual(room["status"], "playing")

    async def test_disconnect_gives_60_seconds_then_counts_as_abandon(self):
        room = await self.started(first=0)
        await self.hub.disconnected(B["id"])
        self.assertEqual(room["away"], {str(B["id"]): self.clock.now + AWAY_SECONDS})
        self.assertEqual(self.hub.view(room, A["id"])["players"][1]["away"], AWAY_SECONDS)
        await self.hub.move(A, room["code"], {"col": 0}, 0)          # الدور صار على B (60 أقل من 90)
        self.clock.now += AWAY_SECONDS
        await self.hub.tick()
        self.assertEqual(room["result"]["reason"], "abandon")
        self.assertEqual(room["result"]["winner"], A["id"])

    async def test_reconnect_within_the_grace_keeps_the_match(self):
        room = await self.started(first=0)
        await self.hub.disconnected(B["id"])
        self.clock.now += AWAY_SECONDS - 5
        await self.hub.connected(B["id"])
        self.clock.now += 10
        await self.hub.tick()
        self.assertEqual(room["status"], "playing")
        self.assertEqual(room["away"], {})
        self.assertIs(self.hub.current(B["id"]), room)

    async def test_second_connection_closing_does_not_mark_away(self):
        room = await self.started()
        await self.hub.connected(A["id"])
        await self.hub.disconnected(A["id"])
        self.assertNotIn(str(A["id"]), room["away"])

    async def test_opponent_offline_at_start_gets_a_grace_and_a_notification(self):
        notified = []

        async def on_started(room, offline):
            notified.append(offline)

        self.hub.on_started = on_started
        room = await self.hub.create(A, "connect4")
        await self.hub.connected(B["id"])                           # B فاتح اللعبة، A سكّرها بعد الدعوة
        await self.hub.join(B, room["code"])
        self.assertEqual(notified, [[A["id"]]])
        self.assertEqual(room["away"], {str(A["id"]): self.clock.now + rooms.START_GRACE_SECONDS})

    async def test_leave_cancels_waiting_and_resigns_playing(self):
        room = await self.hub.create(A, "connect4")
        await self.hub.leave(A)
        self.assertEqual(room["status"], "cancelled")
        self.assertNotIn(A["id"], self.hub.active)
        room = await self.started()
        await self.hub.leave(B)
        self.assertEqual(room["result"]["winner"], A["id"])
        self.assertEqual(room["result"]["reason"], "resign")
        self.assertIsNone(await self.hub.leave(C))

    async def test_waiting_room_expires_after_30_minutes(self):
        room = await self.hub.create(A, "squares")
        self.clock.now += WAIT_SECONDS + 1
        await self.hub.tick()
        self.assertEqual(room["status"], "cancelled")
        self.assertEqual(room["result"]["reason"], "expired")
        self.clock.now += rooms.RECENT_SECONDS + 1
        await self.hub.tick()
        self.assertNotIn(room["code"], self.hub.rooms)               # ما تتراكم بالذاكرة

    async def test_rooms_limit_protects_a_small_server(self):
        with patch.object(rooms, "MAX_ACTIVE_ROOMS", 1):
            await self.hub.create(A, "connect4")
            with self.assertRaisesRegex(PlayError, "server_full"):
                await self.hub.create(B, "connect4")

    async def test_match_survives_a_bot_restart(self):
        room = await self.started(first=0)
        await self.hub.move(A, room["code"], {"col": 3}, 0)
        code = room["code"]
        await self.hub.stop()
        self.hub = Hub(Store(), clock=self.clock)
        await self.hub.start(ticker=False)
        again = self.hub.rooms[code]
        self.assertEqual(again["state"]["board"][5][3], 1)
        self.assertEqual(again["turn"], 1)
        self.assertEqual(set(again["away"]), {str(A["id"]), str(B["id"])})   # مهلة يرجعون فيها
        await self.hub.connected(B["id"])
        await self.hub.move(B, code, {"col": 3}, 1)
        with self.assertRaisesRegex(PlayError, "busy"):
            await self.hub.create(A, "squares")

    async def test_view_hides_nothing_secret_and_shows_the_seat(self):
        room = await self.started(first=1)
        view = self.hub.view(room, B["id"])
        self.assertEqual(view["seat"], 1)
        self.assertEqual(view["turn"], 1)
        self.assertEqual(view["left"], TURN_SECONDS)
        self.assertIsNone(self.hub.view(room, C["id"])["seat"])
        json.dumps(view)


# ═══════════════════════════ WebSocket حقيقي ═══════════════════════════
class WsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        data = Path(self.tmp.name) / "gamehub_data"
        self.patches = [patch.object(tunnel, "DATA_DIR", data), patch.object(tunnel, "STATE_FILE", data / "s.json"),
                        patch("zina.config.BOT_TOKEN", TOKEN), patch.dict(links.BOT, {"username": "z3_3nbot"})]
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

    async def login(self, user, **extra):
        ws = await self.session.ws_connect(self.base + "/zp/play/ws")
        self.sockets.append(ws)
        await ws.send_json({"t": "hello", "initData": init_data(user, **extra)})
        welcome = await self.recv(ws)
        self.assertEqual(welcome["t"], "welcome")
        return ws, welcome

    async def recv(self, ws, kind=None):
        while True:
            msg = await asyncio.wait_for(ws.receive_json(), 5)
            if kind is None or msg["t"] == kind:
                return msg

    async def test_page_and_static_files_with_security_headers(self):
        async with self.session.get(self.base + "/zp/play/") as r:
            self.assertEqual(r.status, 200)
            body = await r.text()
            self.assertIn('dir="rtl"', body)
            self.assertIn("telegram-web-app.js", body)
            self.assertNotIn("<script>", body)                      # ما فيه سكربت داخلي (CSP)
            self.assertIn("script-src 'self' https://telegram.org", r.headers["Content-Security-Policy"])
        async with self.session.get(self.base + "/zp/play/s/app.js") as r:
            self.assertEqual(r.status, 200)
            self.assertIn("javascript", r.headers["Content-Type"])
        for bad in ("/zp/play/s/index.html", "/zp/play/s/..%2Frooms.py", "/zp/play/s/x.js"):
            async with self.session.get(self.base + bad) as r:
                self.assertEqual(r.status, 404, bad)
        async with self.session.get(self.base + "/zp/") as r:          # المرحلة 0 باقية
            self.assertEqual(r.status, 200)

    async def test_forged_init_data_is_rejected(self):
        for raw in (init_data(A, token="999:WRONG"), init_data(A, age=2 * 86400), "user=%7B%22id%22%3A1%7D", ""):
            ws = await self.session.ws_connect(self.base + "/zp/play/ws")
            await ws.send_json({"t": "hello", "initData": raw})
            msg = await self.recv(ws)
            self.assertEqual(msg["t"], "error")
            self.assertIn(msg["reason"], ("auth", "auth_expired"))
            await ws.receive()
            self.assertEqual(ws.close_code, 4001)

    async def test_first_message_must_be_hello(self):
        ws = await self.session.ws_connect(self.base + "/zp/play/ws")
        await ws.send_json({"t": "create", "game": "connect4", "user": A})
        await ws.receive()
        self.assertEqual(ws.close_code, 4000)

    async def test_full_connect4_match_over_websocket(self):
        a, wa = await self.login(A)
        b, _ = await self.login(B, start_param="r_AAAAAA")
        self.assertEqual(wa["me"]["id"], A["id"])
        self.assertEqual(wa["bot"], "z3_3nbot")
        self.assertEqual({g["id"] for g in wa["games"] if g["status"] == "available"}, {"connect4", "squares", "xo"})
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=0):
            await a.send_json({"t": "create", "game": "connect4"})
            code = (await self.recv(a, "room"))["room"]["code"]
            await b.send_json({"t": "join", "code": code})
            ra = (await self.recv(a, "room"))["room"]
            rb = (await self.recv(b, "room"))["room"]
        self.assertEqual((ra["status"], ra["seat"], rb["seat"], ra["turn"]), ("playing", 0, 1, 0))
        n = 0
        for i in range(7):
            ws, col = (a, 0) if i % 2 == 0 else (b, 1)
            await ws.send_json({"t": "move", "code": code, "move": {"col": col}, "n": n})
            n += 1
            last_a = (await self.recv(a, "room"))["room"]
            last_b = (await self.recv(b, "room"))["room"]
            self.assertEqual(last_a["state"], last_b["state"])           # الطرفين يشوفون نفس اللوحة
        self.assertEqual(last_a["status"], "finished")
        self.assertEqual(last_a["result"]["winner"], A["id"])
        a2, w2 = await self.login(A)                                      # فتح من جديد ← النتيجة والإحصائيات
        self.assertEqual(w2["stats"], {"played": 1, "won": 1})
        self.assertEqual(w2["room"]["status"], "finished")

    async def test_identity_comes_only_from_init_data(self):
        """C يحاول يلعب بدال A: يرسل id حق A ويرسل حركة بغرفتهم — كله مرفوض."""
        a, _ = await self.login(A)
        b, _ = await self.login(B)
        c, _ = await self.login(C)
        with patch("zina.gamehub.play.rooms.secrets.randbelow", return_value=0):
            await a.send_json({"t": "create", "game": "squares"})
            code = (await self.recv(a, "room"))["room"]["code"]
            await b.send_json({"t": "join", "code": code})
            await self.recv(a, "room")
        await c.send_json({"t": "move", "code": code, "move": {"k": "h", "r": 0, "c": 0}, "n": 0,
                           "user": A, "id": A["id"], "seat": 0})
        self.assertEqual(await self.recv(c, "error"), {"t": "error", "reason": "not_player"})
        await c.send_json({"t": "join", "code": code})
        self.assertEqual((await self.recv(c, "error"))["reason"], "full")
        await b.send_json({"t": "move", "code": code, "move": {"k": "h", "r": 0, "c": 0}, "n": 0, "seat": 0})
        self.assertEqual((await self.recv(b, "error"))["reason"], "not_your_turn")
        await a.send_json({"t": "move", "code": code, "move": {"k": "h", "r": 0, "c": 0}, "n": 0})
        room = (await self.recv(a, "room"))["room"]
        self.assertEqual(room["state"]["h"][0][0], 1)
        self.assertEqual(room["turn"], 1)

    async def test_reconnect_returns_to_the_room(self):
        a, _ = await self.login(A)
        b, _ = await self.login(B)
        await a.send_json({"t": "create", "game": "connect4"})
        code = (await self.recv(a, "room"))["room"]["code"]
        await b.send_json({"t": "join", "code": code})
        await self.recv(a, "room")
        await b.close()
        away = (await self.recv(a, "room"))["room"]
        self.assertIsNotNone(away["players"][1]["away"])                  # A يشوف «يرجع خلال…»
        b2, welcome = await self.login(B)
        self.assertEqual(welcome["room"]["code"], code)
        self.assertEqual(welcome["room"]["status"], "playing")
        back = (await self.recv(a, "room"))["room"]
        self.assertIsNone(back["players"][1]["away"])
        self.assertTrue(back["players"][1]["online"])

    async def test_new_window_replaces_the_old_connection(self):
        old, _ = await self.login(A)
        await self.login(A)
        msg = await old.receive()
        # المتصفح ياخذ كود أول إطار إغلاق (4002) ← الواجهة تقول «فتحت اللعبة من مكان ثاني» وما تعيد الاتصال
        self.assertEqual((msg.type, msg.data, msg.extra), (aiohttp.WSMsgType.CLOSE, 4002, "replaced"))

    async def test_oversized_and_flooding_messages_are_cut(self):
        a, _ = await self.login(A)
        await a.send_str("x" * (web.WS_MAX_MSG + 10))
        await a.receive()
        self.assertTrue(a.closed)
        b, _ = await self.login(B)
        for _ in range(web.WS_RATE_PER_SEC + 5):
            await b.send_json({"t": "ping"})
        closed = False
        for _ in range(web.WS_RATE_PER_SEC + 6):
            msg = await b.receive()
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING):
                closed = True
                break
        self.assertTrue(closed)
        self.assertEqual(b.close_code, 4008)

    async def test_join_guessing_is_rate_limited(self):
        c, _ = await self.login(C)
        self.enterContext(patch.object(web, "WS_RATE_PER_SEC", 100))
        reasons = []
        for _ in range(web.ACTIONS_PER_MIN + 2):
            await c.send_json({"t": "join", "code": "ZZZZZZ"})
            reasons.append((await self.recv(c, "error"))["reason"])
        self.assertEqual(reasons[0], "no_room")
        self.assertEqual(reasons[-1], "rate")

    async def test_bad_messages_get_an_error_not_a_crash(self):
        a, _ = await self.login(A)
        for raw in ("not json", "[1,2]", json.dumps({"t": "hack"}), json.dumps({"t": "move", "code": "ABCDEF"})):
            await a.send_str(raw)
            self.assertEqual((await self.recv(a))["t"], "error")
        await a.send_json({"t": "ping"})
        self.assertEqual((await self.recv(a))["t"], "pong")

    async def test_server_stop_stops_the_hub_and_restart_restores(self):
        a, _ = await self.login(A)
        await a.send_json({"t": "create", "game": "squares"})
        code = (await self.recv(a, "room"))["room"]["code"]
        await probe.stop_server()
        self.assertFalse(rooms.HUB.running)
        await probe.start_server(self.port)
        self.assertTrue(rooms.HUB.running)
        self.assertIn(code, rooms.HUB.rooms)


# ═══════════════════════════ تلجرام: الزر ورابط الدعوة ═══════════════════════════
class TelegramSideTests(HubCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.hub_patch = patch.object(play_router, "HUB", self.hub)
        self.hub_patch.start()

    async def asyncTearDown(self):
        self.hub_patch.stop()
        await super().asyncTearDown()

    def message(self, uid=C["id"]):
        return SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=uid))

    def test_no_button_and_no_url_while_the_server_is_down(self):
        with patch.object(probe, "SERVER", {"runner": None}):
            self.assertEqual(links.public_url(), "")
            self.assertIsNone(play_router.play_button())

    def test_button_opens_the_mini_app_on_the_tailscale_url(self):
        with patch.object(links, "public_url", return_value="https://zeena-play.tailc4a3dc.ts.net"):
            button = play_router.play_button()
        self.assertEqual(button.text, "🎮 ألعاب أونلاين")
        self.assertEqual(button.web_app.url, "https://zeena-play.tailc4a3dc.ts.net/zp/play/")
        self.assertEqual(links.invite_link("ABCDEF"), "")
        with patch.dict(links.BOT, {"username": "z3_3nbot"}):
            self.assertEqual(links.invite_link("ABCDEF"), "https://t.me/z3_3nbot?start=zp_ABCDEF")

    async def test_invite_link_opens_the_room(self):
        room = await self.hub.create(A, "connect4")
        msg = self.message()
        with patch.object(links, "public_url", return_value="https://zeena-play.tailc4a3dc.ts.net"):
            await play_router.handle_join_start(msg, "zp_" + room["code"])
        text = msg.answer.await_args.args[0]
        self.assertIn(room["code"], text)
        self.assertIn("علي", text)
        button = msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.web_app.url, f"https://zeena-play.tailc4a3dc.ts.net/zp/play/?r={room['code']}")

    async def test_invite_link_escapes_names_and_handles_finished_full_and_down(self):
        room = await self.hub.create({"id": 9, "first_name": "<b>x</b>"}, "squares")
        msg = self.message()
        with patch.object(links, "public_url", return_value="https://h.ts.net"):
            await play_router.handle_join_start(msg, "zp_" + room["code"])
            self.assertIn("&lt;b&gt;x&lt;/b&gt;", msg.answer.await_args.args[0])
            await self.hub.join(B, room["code"])
            await play_router.handle_join_start(msg, "zp_" + room["code"])
            self.assertIn("ما فيها مكان", msg.answer.await_args.args[0])
            await play_router.handle_join_start(msg, "zp_ZZZZZZ")
            self.assertIn("خلصت", msg.answer.await_args.args[0])
            await play_router.handle_join_start(msg, "zp_<script>")
            self.assertIn("غير صحيح", msg.answer.await_args.args[0])
        with patch.object(links, "public_url", return_value=""):
            await play_router.handle_join_start(msg, "zp_" + room["code"])
            self.assertEqual(msg.answer.await_args.args[0], play_router.DOWN_TEXT)

    async def test_notify_started_sends_a_return_button(self):
        bot = SimpleNamespace(send_message=AsyncMock())
        room = await self.hub.create(A, "connect4")
        await self.hub.join(B, room["code"])
        with patch.dict(links.BOT, {"bot": bot}), patch.object(links, "public_url", return_value="https://h.ts.net"):
            await play_router.notify_started(room, [A["id"]])
        uid, text = bot.send_message.await_args.args
        self.assertEqual(uid, A["id"])
        self.assertIn("ⓑⓐⓓⓡ 🔥", text)
        self.assertIn("?r=" + room["code"], bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url)


from dispatcher_harness import DispatcherHarness  # noqa: E402
from aiogram.methods import SendMessage  # noqa: E402
from aiogram.types import Chat, Message, Update, User  # noqa: E402


class StartIntegrationTests(DispatcherHarness):
    async def start(self, text="/start"):
        user = User(id=77, is_bot=False, first_name="Tester")
        message = Message(message_id=1, date=0, chat=Chat(id=77, type="private"), from_user=user, text=text)
        self.calls.clear()
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return [c for c in self.calls if isinstance(c, SendMessage)]

    async def test_start_shows_the_games_button_third_only_when_running(self):
        sent = await self.start()
        buttons = [b for row in sent[-1].reply_markup.inline_keyboard for b in row]
        self.assertEqual(len(buttons), 2)                              # السيرفر واقف ← نفس الرسالة القديمة
        hub = SimpleNamespace(running=True)
        with patch.object(links, "public_url", return_value="https://zeena-play.tailc4a3dc.ts.net"), \
                patch.object(play_router, "HUB", hub):
            sent = await self.start()
        rows = sent[-1].reply_markup.inline_keyboard
        self.assertEqual(rows[0][0].callback_data, "cmdmenu:home")
        self.assertIn("startgroup=true", rows[1][0].url)
        self.assertEqual(rows[2][0].text, "🎮 ألعاب أونلاين")
        self.assertEqual(rows[2][0].web_app.url, "https://zeena-play.tailc4a3dc.ts.net/zp/play/")

    async def test_invite_deep_link_reaches_zeena_play(self):
        with patch.object(play_router, "handle_join_start", AsyncMock()) as handler:
            await self.start("/start zp_ABCDEF")
        handler.assert_awaited_once()
        self.assertEqual(handler.await_args.args[1], "zp_ABCDEF")

    async def test_other_deep_links_are_untouched(self):
        with patch.object(play_router, "handle_join_start", AsyncMock()) as handler:
            await self.start("/start hk_123")
            await self.start("/start")
        handler.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
