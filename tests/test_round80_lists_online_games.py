"""R80: القوايم واحدة تحت الثانية + ألعاب التحدي ضمن الألعاب + الألعاب الأونلاين بالمتصفح («ارسم وخمن»)."""
import asyncio
import importlib
import itertools
import os
import socket
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp

import zina.db as zina_db
from zina import command_menu as cm
from zina import games, tops, web_server
from zina.online_games import registry as og_registry
from zina.social.events import router as ev_router
from zina.web_games import draw, rooms
from zina.web_games import router as wg_router

og_router = importlib.import_module("zina.online_games.router")
GROUP = -100880
OWNER, A, B = 1, 11, 12


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeWS:
    def __init__(self):
        self.got = []

    async def send_json(self, data):
        self.got.append(data)

    async def close(self):
        return None

    def of(self, kind):
        return [m for m in self.got if m.get("t") == kind]


class FakeBot:
    def __init__(self):
        self.ids = itertools.count(500)
        self.sent, self.edits = [], []

    async def send_message(self, chat_id, text, reply_markup=None, **_):
        self.sent.append(SimpleNamespace(chat_id=chat_id, text=text, markup=reply_markup))
        return SimpleNamespace(message_id=next(self.ids))

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **_):
        self.edits.append(SimpleNamespace(text=text, markup=reply_markup))

    async def get_me(self):
        return SimpleNamespace(username="ZeenaBot")


def one_per_row(markup):
    return all(len(row) == 1 for row in markup.inline_keyboard)


class ListTests(unittest.IsolatedAsyncioTestCase):
    def test_games_list_vertical_with_challenge_games(self):
        text, markup = games.games_list_view()
        for name in games.GAME_PACK:
            self.assertIn(f"\n• <code>{name}</code>", text)
        self.assertNotIn("لغز، رياضيات", text)
        for command in og_registry.COMMAND_OF.values():
            self.assertIn(f"• <code>{command}</code>", text)
        self.assertIn("العاب اونلاين", text)
        self.assertIn("• <code>ارسم وخمن</code>", text)                  # لعبة القروب صارت هنا (مو بالأونلاين)
        self.assertTrue(one_per_row(markup))
        self.assertEqual(len(markup.inline_keyboard), len(og_registry.KINDS) + 1)
        self.assertEqual(markup.inline_keyboard[-1][0].callback_data, "wgm:draw")

    def test_challenge_menu_renamed_and_vertical(self):
        self.assertNotIn("العاب اونلاين", og_registry.MENU_COMMANDS)
        self.assertIn("العاب التحدي", og_registry.MENU_COMMANDS)
        self.assertIn("ألعاب التحدي", og_router.MENU_TEXT)
        self.assertNotIn("أونلاين", og_router.MENU_TEXT)
        self.assertTrue(one_per_row(og_router.menu_markup()))
        self.assertIn("• <code>الجاسوس</code>", og_router.MENU_TEXT)

    def test_events_and_tops_menus(self):
        self.assertTrue(one_per_row(ev_router.menu_markup()))
        self.assertNotIn(" · ", ev_router.MENU_TEXT)
        self.assertIn("• <code>توب البنك</code>", tops.MENU_TEXT)
        self.assertTrue(one_per_row(tops.menu_markup()))

    async def test_commands_guide_one_per_row_and_vertical(self):
        home = await cm.home_markup(7)
        self.assertTrue(one_per_row(home))
        text, markup = await cm.node_view("fun", 7, 0, -100)
        self.assertTrue(all(len(row) == 1 for row in markup.inline_keyboard))
        text, _ = await cm.node_view("g_fun", 7, 0, -100)
        self.assertIn("• <code>نكتة</code>\n• <code>حقيقة</code>", text)
        self.assertEqual(cm.vertical("عنوان: <code>أ</code>، <code>ب</code>."), "عنوان:\n• <code>أ</code>\n• <code>ب</code>")
        self.assertEqual(cm.vertical("الأوامر: واحد، اثنين، ثلاثة، أربعة."), "الأوامر:\n• واحد\n• اثنين\n• ثلاثة\n• أربعة")
        self.assertEqual(cm.vertical("جملة عادية، فيها فاصلة."), "جملة عادية، فيها فاصلة.")
        text, _ = await cm.node_view("g_online", 7, 0, -100)
        self.assertIn("مملكة زينا", text)                               # «العاب اونلاين» = مملكة زينا و ZEENA PLAY
        self.assertNotIn("ارسم وخمن", text)
        text, _ = await cm.node_view("g_games", 7, 0, -100)
        self.assertIn("ارسم وخمن", text)                                # صارت مع ألعاب القروب


class WordTests(unittest.TestCase):
    def test_matching(self):
        self.assertTrue(draw.variants("التفاحة") & draw.variants("تفاحه"))
        self.assertTrue(draw.variants("قوس قزح") & draw.variants("قوسقزح"))
        self.assertTrue(draw.variants("أسد") & draw.variants("اسد"))
        self.assertEqual(draw.distance("تفاحه", "تفاحة".replace("ة", "ه")), 0)
        self.assertEqual(draw.distance("تفاحه", "تفاحا"), 1)
        self.assertGreaterEqual(draw.distance("سياره", "قطار"), 2)
        self.assertGreaterEqual(len(draw.words()), 150)
        self.assertEqual(len(set(draw.words())), len(draw.words()))

    def test_public_base(self):
        with patch.dict(os.environ, {"WEB_PUBLIC_URL": "203.0.113.10:8080/", "SERVER_IP": ""}):
            self.assertEqual(rooms.public_base(), "http://203.0.113.10:8080")
        with patch.dict(os.environ, {"WEB_PUBLIC_URL": "", "SERVER_IP": "45.1.2.3"}), \
                patch.dict(web_server.STATE, {"port": 2676}):
            self.assertEqual(rooms.public_base(), "http://45.1.2.3:2676")
        with patch.dict(os.environ, {"WEB_PUBLIC_URL": "", "SERVER_IP": "0.0.0.0"}), \
                patch.dict(web_server.STATE, {"port": 2676}):
            self.assertEqual(rooms.public_base(), "")


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.p = patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3"))
        self.p.start()
        await zina_db.init_db()
        rooms.reset()
        self.bot = FakeBot()

    async def asyncTearDown(self):
        rooms.reset()
        await asyncio.sleep(0)
        self.p.stop()

    def room(self, n=2, **timing):
        room = draw.DrawGuess(self.bot, GROUP, OWNER, "صاحب")
        room.choose_seconds, room.round_seconds, room.gap_seconds = timing.get("choose", 2), timing.get("round", 5), 0
        rooms.register(room)
        room.card_id = 1
        sockets = {}
        for uid, name in list({OWNER: "صاحب", A: "ސމ︎", B: "سارة"}.items())[:n]:
            room.add_member(uid, name)
            sockets[uid] = FakeWS()
        return room, sockets

    async def connect_all(self, room, sockets):
        for uid, ws in sockets.items():
            await room.connect(room.members[uid], ws)


class DrawFlowTests(Base):
    async def test_full_round_points_and_bank(self):
        room, ws = self.room(2)
        await self.connect_all(room, ws)
        self.assertEqual(await room.start(), "")
        for _ in range(20):
            await asyncio.sleep(0.01)
            if room.stage == "choosing":
                break
        drawer = room.members[room.drawer]
        guesser = next(m for m in room.members.values() if m.id != drawer.id)
        self.assertEqual(len(ws[drawer.id].of("state")[-1]["options"]), 3)
        self.assertEqual(ws[guesser.id].of("state")[-1]["options"], [])          # الكلمات للرسام بس
        word = ws[drawer.id].of("state")[-1]["options"][0]
        await room.on_message(drawer, {"t": "choose", "word": word})
        for _ in range(20):
            await asyncio.sleep(0.01)
            if room.stage == "drawing":
                break
        self.assertEqual(ws[guesser.id].of("state")[-1]["word"], "")             # المخمن ما يشوف الكلمة
        self.assertEqual(ws[drawer.id].of("state")[-1]["word"], word)
        await room.on_message(drawer, {"t": "stroke", "id": 1, "p": [10, 10, 50, 60], "c": "#ff0000", "w": 6})
        await room.on_message(guesser, {"t": "stroke", "id": 2, "p": [1, 1, 2, 2], "c": "#ff0000", "w": 6})
        await room.on_message(drawer, {"t": "stroke", "id": 3, "p": [1, 1, 2], "c": "red", "w": 6})
        self.assertEqual(len(room.strokes), 1)
        self.assertEqual(ws[guesser.id].of("stroke")[-1]["p"], [10, 10, 50, 60])
        self.assertEqual(await room.guess(guesser, "غلط"), "wrong")
        self.assertEqual(ws[drawer.id].of("chat")[-1]["text"], "غلط")
        self.assertEqual(await room.guess(guesser, word), "correct")
        self.assertGreaterEqual(guesser.score, 3)
        self.assertEqual(drawer.score, 2)
        self.assertEqual(await room.guess(guesser, "هلا"), "secret")             # بعد ما عرفها: سر
        room.choose_seconds, room.round_seconds = 0.02, 0.06                     # باقي الأدوار بسرعة
        await asyncio.wait_for(room.task, 10)
        self.assertEqual(room.phase, "over")
        self.assertIn("🥇", room.result_lines[0])
        rows = await zina_db.all_rows("SELECT user_id, delta FROM points_ledger WHERE chat_id=?", (GROUP,))
        self.assertTrue(rows)
        wins = await zina_db.all_rows("SELECT user_id, wins FROM online_game_stats WHERE kind='web_draw'")
        self.assertEqual(len(wins), 2)
        self.assertIn("انتهت اللعبة", self.bot.edits[-1].text)

    async def test_close_guess_private_and_start_rules(self):
        room, ws = self.room(3)
        await room.connect(room.members[OWNER], ws[OWNER])
        self.assertIn("لازم", await room.start())                               # لاعب واحد فاتح
        await room.connect(room.members[A], ws[A])
        await room.on_message(room.members[A], {"t": "start"})
        self.assertIn("بس اللي بدأ", ws[A].of("toast")[-1]["text"])
        room.stage, room.drawer, room.word, room.deadline = "drawing", OWNER, "تفاحة", 0
        self.assertEqual(await room.guess(room.members[A], "تفاحا"), "close")
        self.assertFalse([m for m in ws[OWNER].of("chat") if "تفاحا" in m.get("text", "")])
        room.reveal_letter()
        self.assertEqual(len(room.revealed), 1)

    async def test_late_joiner_gets_turn_and_strokes(self):
        room, ws = self.room(2)
        room.phase = "play"
        room.order, room.turns_total = [OWNER, A], 2
        room.strokes = [{"id": 1, "p": [1, 2, 3, 4], "c": "#000000", "w": 4}]
        room.add_member(B, "سارة")
        self.assertEqual(room.order[-1], B)
        late = FakeWS()
        await room.connect(room.members[B], late)
        self.assertEqual(late.of("strokes")[0]["list"], room.strokes)


class WebTests(Base):
    async def asyncTearDown(self):
        await web_server.stop()
        await super().asyncTearDown()

    async def test_page_and_socket(self):
        port = free_port()
        self.assertTrue(await web_server.start(port))
        room, _ = self.room(2)
        token = room.members[A].token
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/p/{token}") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("ارسم وخمن", await r.text())
            async with session.get(f"http://127.0.0.1:{port}/p/nope") as r:
                self.assertEqual(r.status, 404)
            async with session.ws_connect(f"http://127.0.0.1:{port}/ws/{token}") as sock:
                state = await asyncio.wait_for(sock.receive_json(), 3)
                self.assertEqual(state["t"], "state")
                self.assertEqual(state["me"], A)
                self.assertTrue(room.members[A].online)
                await sock.send_json({"t": "guess", "text": "هلا والله"})
                chat = await asyncio.wait_for(sock.receive_json(), 3)
                self.assertEqual(chat["text"], "هلا والله")
            async with session.ws_connect(f"http://127.0.0.1:{port}/ws/bad") as sock:
                self.assertEqual((await asyncio.wait_for(sock.receive_json(), 3))["t"], "gone")
        await asyncio.sleep(0.05)
        self.assertFalse(room.members[A].online)


def message(text, uid=OWNER, chat_type="supergroup", chat_id=GROUP, bot=None):
    user = SimpleNamespace(id=uid, full_name=f"عضو {uid}", first_name=f"عضو {uid}", is_bot=False)
    return SimpleNamespace(text=text, from_user=user, chat=SimpleNamespace(id=chat_id, type=chat_type),
                           bot=bot, reply=AsyncMock(), answer=AsyncMock(), message_id=9)


class TelegramTests(Base):
    async def test_menu_problem_and_open_room_and_private_link(self):
        with patch.object(wg_router, "_games_on", AsyncMock(return_value=True)), \
                patch.object(rooms, "web_running", return_value=True), \
                patch.dict(os.environ, {"WEB_PUBLIC_URL": "", "SERVER_IP": ""}):
            self.assertIsNone(wg_router._CMD.match(".العاب اونلاين"))       # القائمة صارت لـ online_hub
            msg = message("ارسم وخمن", bot=self.bot)
            await wg_router.web_games_command(msg)
            self.assertIn("WEB_PUBLIC_URL", msg.reply.await_args.args[0])
        with patch.object(wg_router, "_games_on", AsyncMock(return_value=True)), \
                patch.object(rooms, "web_running", return_value=True), \
                patch.dict(os.environ, {"WEB_PUBLIC_URL": "http://203.0.113.10:8080"}):
            msg = message("ارسم وخمن", chat_type="private", chat_id=OWNER, bot=self.bot)
            await wg_router.web_games_command(msg)
            self.assertIn("من القروب", msg.reply.await_args.args[0])
            await wg_router.web_games_command(message("ارسم وخمن", bot=self.bot))
            card = self.bot.sent[-1]
            self.assertIn("ارسم وخمن", card.text)
            self.assertTrue(one_per_row(card.markup))
            join = card.markup.inline_keyboard[0][0].url
            self.assertTrue(join.startswith("https://t.me/ZeenaBot?start=wg_"))
            room = rooms.room_in_chat(GROUP)
            again = message("ارسم وخمن", uid=A, bot=self.bot)
            await wg_router.web_games_command(again)
            self.assertIn("مفتوحة", again.reply.await_args.args[0])            # لعبة وحدة بالقروب
            private = message(f"/start wg_{room.rid}", uid=A, chat_type="private", chat_id=A, bot=self.bot)
            await wg_router.handle_join_start(private, f"wg_{room.rid}")
            markup = private.answer.await_args.kwargs["reply_markup"]
            url = markup.inline_keyboard[0][0].url
            self.assertEqual(url, f"http://203.0.113.10:8080/p/{room.members[A].token}")
            self.assertIn("عضو 11", self.bot.edits[-1].text)                    # البطاقة تحدثت
            gone = message("/start wg_x", uid=A, chat_type="private", chat_id=A, bot=self.bot)
            await wg_router.handle_join_start(gone, "wg_x")
            self.assertIn("خلصت", gone.answer.await_args.args[0])

    async def test_owner_only_buttons(self):
        room, ws = self.room(2)
        q = SimpleNamespace(data=f"wg:{room.rid}:s", from_user=SimpleNamespace(id=A), answer=AsyncMock())
        await wg_router.room_button(q)
        self.assertIn("بس اللي بدأ", q.answer.await_args.args[0])
        q = SimpleNamespace(data=f"wg:{room.rid}:x", from_user=SimpleNamespace(id=OWNER), answer=AsyncMock())
        await wg_router.room_button(q)
        self.assertEqual(room.phase, "over")
        self.assertIn("انلغت", self.bot.edits[-1].text)


if __name__ == "__main__":
    unittest.main()


from aiogram import methods as M  # noqa: E402
from aiogram.types import User  # noqa: E402

from dispatcher_harness import DispatcherHarness  # noqa: E402


class DispatcherTests(DispatcherHarness):
    """الأوامر توصل للراوتر الجديد عبر زينا كاملة (مو يمسكها غيره)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        rooms.reset()

    async def asyncTearDown(self):
        rooms.reset()
        await super().asyncTearDown()

    def sent(self):
        return [c for c in self.calls if isinstance(c, M.SendMessage)]

    async def test_commands_reach_web_games(self):
        ali = User(id=701, is_bot=False, first_name="Ali")
        with patch.object(rooms, "web_running", return_value=True), \
                patch.dict(os.environ, {"WEB_PUBLIC_URL": "http://203.0.113.10:8080"}):
            await self.say(ali, "العاب اونلاين")
            self.assertIn("الألعاب الأونلاين", self.sent()[-1].text)
            self.assertIn("مملكة زينا", self.sent()[-1].text)
            self.assertNotIn("<code>ارسم وخمن</code> —", self.sent()[-1].text)
            await self.say(ali, "ارسم وخمن")
            self.assertIn("ارسم وخمن", self.sent()[-1].text)
            self.assertEqual(len(rooms.ROOMS), 1)
            await self.say(ali, "الالعاب")
            self.assertIn("ألعاب التحدي", self.sent()[-1].text)
