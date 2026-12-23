"""ألعاب لوحة 8×8 داخل القروب: «الغام» و«المشابه»."""
import time
import unittest
from unittest.mock import patch

from aiogram import methods as M

import test_round66_online_games as base
from test_round66_online_games import ALI, OMAR, SARA
from dispatcher_harness import GROUP
from zina.db import one
from zina.online_games import core
from zina.online_games.grid import CELLS, EMOJI_POOL, SIZE, Match, Mines


def no_shuffle():
    return patch("zina.online_games.grid.random.shuffle", side_effect=lambda x: None)


def keyboard(call):
    return [[b.text for b in row] for row in call.reply_markup.inline_keyboard]


def deleted_ids(calls):
    return [c.message_id for c in calls if isinstance(c, M.DeleteMessage)]


def load_tests(loader, tests, pattern):
    """نشغّل اختبارات هالملف بس (بدون ما تتكرر اختبارات الكلاس الأساسي اللي نورث منه الأدوات)."""
    return unittest.TestSuite(GridGamesTests(name) for name in sorted(vars(GridGamesTests))
                              if name.startswith("test_"))


class GridGamesTests(base.OnlineGamesTests):
    # ─────────── 💣 الغام ───────────
    async def start_mines(self, *users):
        game, mid = await self.open(users[0], "الغام")
        self.assertIsInstance(game, Mines)
        for user in users[1:]:
            await self.press(user, f"og:{game.gid}:j", mid)
        with no_shuffle():
            await self.press(users[0], f"og:{game.gid}:s", mid)
        game.mines = {0, 1, 2}
        return game, mid

    async def test_mines_board_turns_and_hidden_mine(self):
        game, mid = await self.start_mines(ALI, SARA, OMAR)
        board = keyboard(self.edits(GROUP.id)[-1])
        self.assertEqual(len(board), SIZE + 1)                       # 8 صفوف + الانسحاب
        self.assertTrue(all(len(row) == SIZE and set(row) == {"⬜"} for row in board[:SIZE]))
        self.assertEqual(game.current.id, ALI.id)
        await self.press(SARA, f"og:{game.gid}:c:10", mid)
        self.assertIn("مو دورك", self.alerts()[-1])
        before = len(self.sent())
        await self.press(ALI, f"og:{game.gid}:c:10", mid)           # سليم ← 🟩
        self.assertEqual(deleted_ids(self.calls)[-1], mid)           # اللوحة القديمة انحذفت
        new = self.sent()[before:]
        self.assertEqual(len(new), 1)                                # وانرسلت من جديد آخر الشات
        board = keyboard(new[0])
        self.assertEqual(board[1][2], "🟩")
        self.assertEqual(len(game.views), 1)
        self.assertNotEqual(game.views[0][1], mid)                   # اللوحة الجديدة صارت هي المعتمدة
        mid = game.views[0][1]
        self.assertEqual(game.current.id, SARA.id)
        await self.press(SARA, f"og:{game.gid}:c:10", mid)
        self.assertIn("مفتوح", self.alerts()[-1])
        await self.press(SARA, f"og:{game.gid}:c:0", mid)           # لغم ← تطلع، والمكان يبقى ⬜
        self.assertFalse(game.player(SARA.id).alive)
        text = self.sent()[-1].text
        board = keyboard(self.sent()[-1])
        self.assertEqual(board[0][0], "⬜")
        self.assertNotIn("💣", "".join("".join(r) for r in board))
        self.assertEqual(text.count("💣"), 1)                        # بس بعنوان اللعبة
        self.assertIn("داس على لغم", text)
        self.assertEqual(game.current.id, OMAR.id)                   # سارة ينتخطى دورها
        await self.press(SARA, f"og:{game.gid}:c:20", mid)
        self.assertIn("مو باللعبة", self.alerts()[-1])
        await self.press(OMAR, f"og:{game.gid}:c:20", mid)
        self.assertEqual(game.current.id, ALI.id)
        await self.press(ALI, f"og:{game.gid}:c:0", mid)            # نفس اللغم اللي انداس ما زال لغم
        self.assertEqual(game.phase, "over")
        self.assertIn("tg://user?id=603", game.result)
        final = self.sent()[-1]                                      # النتيجة رسالة جديدة آخر الشات
        self.assertEqual(final.text.count("💣"), 1 + 3)              # بعد النهاية بس تنكشف الألغام الثلاثة
        self.assertIsNone(final.reply_markup)
        self.assertIn("الفايز", final.text)
        self.assertEqual(await one("SELECT wins FROM online_game_stats WHERE user_id=? AND kind='mines'",
                                   (OMAR.id,)), (1,))

    async def test_mines_timeout_and_leave(self):
        game, mid = await self.start_mines(ALI, SARA, OMAR)
        with patch("zina.online_games.grid.random.choice", return_value=30):
            await core.sweep(time.monotonic() + Mines.TURN + 1)        # علي تأخر ← مربع عشوائي سليم
        self.assertIn(30, game.safe)
        self.assertIn("تأخر", game.log[-1])
        self.assertEqual(game.current.id, SARA.id)
        await self.press(SARA, f"og:{game.gid}:x", mid)             # صاحبة الدور انسحبت
        self.assertEqual(game.current.id, OMAR.id)
        await self.press(OMAR, f"og:{game.gid}:x", mid)
        self.assertEqual(game.phase, "over")
        self.assertIn("tg://user?id=601", game.result)

    async def test_mines_always_ends_and_random_setup(self):
        game = Mines(self.bot, core.Player(ALI.id, "Ali", GROUP.id))
        game.players += [core.Player(SARA.id, "Sara", GROUP.id), core.Player(OMAR.id, "Omar", GROUP.id)]
        game.setup()
        self.assertEqual(len(game.mines), 13)                         # خُمس اللوحة (الافتراضي)
        self.assertTrue(all(0 <= m < CELLS for m in game.mines))
        game.views = []
        for _ in range(CELLS * 3):                                   # الكل يتأخر لين تنتهي
            if game.phase == "over":
                break
            await game.on_timeout()
        self.assertEqual(game.phase, "over")
        self.assertEqual(len(game.alive), 1)

    async def test_mines_count_choice(self):
        game, mid = await self.open(ALI, "الغام")
        self.assertIn(["✅ 💣 13 (الخُمس)", "💣 16 (الربع)"], keyboard(self.sent()[-1]))
        await self.press(SARA, f"og:{game.gid}:j", mid)
        await self.press(SARA, f"og:{game.gid}:m:16", mid)
        self.assertIn("بس اللي بدأ", self.alerts()[-1])
        await self.press(ALI, f"og:{game.gid}:m:3", mid)              # رقم مو من الخيارات
        self.assertEqual(game.mine_count, 13)
        await self.press(ALI, f"og:{game.gid}:m:16", mid)
        self.assertIn("16 لغم", self.edits(GROUP.id)[-1].text)
        await self.press(ALI, f"og:{game.gid}:s", mid)
        self.assertEqual(len(game.mines), 16)

    async def test_mines_aliases(self):
        for command in ("ألغام", "الالغام"):
            game, _mid = await self.open(ALI, command)
            self.assertEqual(game.kind, "mines")
            core.reset()

    # ─────────── 👀 المشابه ───────────
    async def start_match(self, rounds=None):
        game, mid = await self.open(ALI, "المشابه")
        self.assertIsInstance(game, Match)
        await self.press(SARA, f"og:{game.gid}:j", mid)
        if rounds:
            await self.press(ALI, f"og:{game.gid}:n:{rounds}", mid)
        await self.press(ALI, f"og:{game.gid}:s", mid)
        return game

    def cell(self, game, ok=True):
        return game.target if ok else (game.target + 1) % CELLS

    async def test_match_needs_two_and_rounds_choice(self):
        game, mid = await self.open(ALI, "المشابه")
        lobby = keyboard(self.sent()[-1])
        self.assertIn(["✅ 10 جولة", "15 جولة", "20 جولة"], lobby)
        await self.press(ALI, f"og:{game.gid}:s", mid)
        self.assertEqual(game.phase, "lobby")                        # يحتاج لاعبين اثنين
        await self.press(SARA, f"og:{game.gid}:j", mid)
        await self.press(SARA, f"og:{game.gid}:n:20", mid)
        self.assertIn("بس اللي بدأ", self.alerts()[-1])
        await self.press(ALI, f"og:{game.gid}:n:99", mid)
        self.assertEqual(game.total, 10)
        await self.press(ALI, f"og:{game.gid}:n:15", mid)
        self.assertEqual(game.total, 15)
        self.assertIn("✅ 15 جولة", keyboard(self.edits(GROUP.id)[-1])[1])
        await self.press(ALI, f"og:{game.gid}:s", mid)
        self.assertEqual(game.phase, "play")
        self.assertEqual(len(game.board), CELLS)
        self.assertEqual(len(set(game.board)), CELLS)                # المشابه موجود مرة وحدة بس
        text = self.edits(GROUP.id)[-1].text                         # أول لوحة = تعديل رسالة الانتظار
        self.assertIn(f"الأسرع يختار المشابه لـ {game.board[game.target]}", text)
        self.assertIn("الجولة 1/15", text)

    async def test_match_round_delete_and_repost(self):
        game = await self.start_match()
        _chat, mid = game.views[0]
        for n in range(3):                                           # يقدر يحاول كم مرة يبي
            await self.press(SARA, f"og:{game.gid}:c:1.{(game.target + 1 + n) % CELLS}", mid)
            self.assertIn("غلط", self.alerts()[-1])
        self.assertEqual(game.round, 1)
        await self.press(SARA, f"og:{game.gid}:c:1.{game.target}", mid)   # بعد الغلط لقته ← نقطة
        self.assertEqual(game.player(SARA.id).score, 1)
        mid = game.views[0][1]
        before = len(self.sent())
        target = game.board[game.target]
        await self.press(ALI, f"og:{game.gid}:c:2.{game.target}", mid)
        self.assertEqual(game.player(ALI.id).score, 1)
        self.assertEqual(game.round, 3)
        deleted = [c for c in self.calls if isinstance(c, M.DeleteMessage)]
        self.assertEqual((deleted[-1].chat_id, deleted[-1].message_id), (GROUP.id, mid))
        new = self.sent()[before:]
        self.assertEqual(len(new), 2)                                # اسم الفايز لحاله ← وبعدها اللوحة
        self.assertIn(f"tg://user?id={ALI.id}", new[0].text)
        self.assertIn(f"اختار المشابه {target}", new[0].text)
        self.assertIsNone(new[0].reply_markup)
        self.assertNotIn("الجولة", new[0].text)
        self.assertNotIn("اختار المشابه", new[1].text)               # اللوحة ما فيها سطر الفايز
        self.assertIn("الجولة 3/10", new[1].text)
        self.assertIsNotNone(new[1].reply_markup)
        self.assertNotEqual(game.views[0][1], mid)                   # اللوحة الجديدة صارت هي المعتمدة
        await self.press(SARA, f"og:{game.gid}:c:1.{game.target}", mid)   # ضغط على لوحة قديمة
        self.assertIn("خلصت", self.alerts()[-1])
        self.assertEqual(game.player(SARA.id).score, 1)               # ما زادت

    async def test_match_full_game_winner_and_points(self):
        game = await self.start_match()
        for n in range(10):
            user = ALI if n < 6 else SARA
            await self.press(user, f"og:{game.gid}:c:{game.round}.{game.target}", game.views[0][1])
        self.assertEqual(game.phase, "over")
        self.assertEqual((game.player(ALI.id).score, game.player(SARA.id).score), (6, 4))
        self.assertIn(f"tg://user?id={ALI.id}", game.result)
        final = self.sent()[-1]
        self.assertIn("خلصت الجولات (10)", final.text)
        self.assertIsNone(final.reply_markup)
        self.assertIn("اختار المشابه", self.sent()[-2].text)         # آخر فايز بجولة ← رسالة لحالها قبل النتيجة
        self.assertEqual(await one("SELECT wins FROM online_game_stats WHERE user_id=? AND kind='match'",
                                   (ALI.id,)), (1,))

    async def test_match_timeout_and_idle(self):
        game = await self.start_match()
        await core.sweep(time.monotonic() + Match.ROUND_TIME + 1)    # محد لقاه ← لوحة جديدة بدون نقطة
        self.assertEqual(game.round, 2)
        self.assertIn("محد لقى المشابه", self.sent()[-2].text)
        for _ in range(Match.MAX_IDLE - 1):                          # محد يلعب ← تقف
            await core.sweep(time.monotonic() + Match.ROUND_TIME + 1)
        self.assertEqual(game.phase, "over")
        self.assertIn("محد يلعب", self.sent()[-2].text)
        self.assertIn("محد جمع نقاط", self.sent()[-1].text)
        self.assertIn("محد جمع نقاط", game.result)

    async def test_match_tie_both_win(self):
        game = await self.start_match()
        game.total = 2
        await self.press(ALI, f"og:{game.gid}:c:1.{game.target}", game.views[0][1])
        await self.press(SARA, f"og:{game.gid}:c:2.{game.target}", game.views[0][1])
        self.assertEqual(game.phase, "over")
        self.assertIn("تعادل", game.result)
        self.assertIn(f"tg://user?id={ALI.id}", game.result)
        self.assertIn(f"tg://user?id={SARA.id}", game.result)

    def test_emoji_pool_and_callback_size(self):
        self.assertGreaterEqual(len(EMOJI_POOL), CELLS)
        self.assertEqual(len(set(EMOJI_POOL)), len(EMOJI_POOL))
        self.assertTrue(all(len(e) == 1 for e in EMOJI_POOL))
        self.assertLessEqual(len("og:999999:c:20.63".encode()), 64)

    async def test_listed_in_challenge_menu_and_guide(self):
        from zina.online_games.router import challenge_lines

        joined = "\n".join(challenge_lines())
        self.assertIn("الغام", joined)
        self.assertIn("المشابه", joined)
