"""ألعاب الأزرار الجديدة: الكنز، رتب الارقام، الذاكرة، وين المختلف، اللون، البطاطا."""
import time
import unittest
from unittest.mock import patch

from aiogram import methods as M

import test_round66_online_games as base
from test_round66_online_games import ALI, OMAR, SARA
from dispatcher_harness import GROUP
from zina.db import one
from zina.online_games import core
from zina.online_games.arcade import (COLORS, LOOKALIKES, ColorRush, HotPotato, Memory, OddOne, OrderRace,
                                      Treasure)
from zina.online_games.grid import CELLS


def keyboard(call):
    return [[b.text for b in row] for row in call.reply_markup.inline_keyboard]


def no_shuffle():
    return patch("zina.online_games.arcade.random.shuffle", side_effect=lambda x: None)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(ArcadeTests(name) for name in sorted(vars(ArcadeTests)) if name.startswith("test_"))


class ArcadeTests(base.OnlineGamesTests):
    async def start(self, command, *users, opt=None):
        game, mid = await self.open(users[0], command)
        for user in users[1:]:
            await self.press(user, f"og:{game.gid}:j", mid)
        if opt:
            await self.press(users[0], f"og:{game.gid}:{opt}", mid)
        with no_shuffle():
            await self.press(users[0], f"og:{game.gid}:s", mid)
        self.assertEqual(game.phase, "play")
        return game

    def mid(self, game):
        return game.views[0][1]

    # ─────────── الأوامر ───────────
    async def test_commands_and_old_quiz_names_untouched(self):
        for command, cls in (("الكنز", Treasure), ("رتب الارقام", OrderRace), ("رتب الأرقام", OrderRace),
                             ("الذاكرة", Memory), ("الذاكره", Memory), ("وين المختلف", OddOne),
                             ("اللون", ColorRush), ("البطاطا", HotPotato), ("البطاطا الحارة", HotPotato)):
            game, _mid = await self.open(ALI, command)
            self.assertIsInstance(game, cls, command)
            core.reset()
        from zina.online_games.registry import COMMANDS
        self.assertNotIn("الأسرع", COMMANDS)          # ألعاب الأسئلة القديمة بأسمائها
        self.assertNotIn("المختلف", COMMANDS)

    async def test_listed_in_menu_guide_and_locks(self):
        from zina.command_locks import KNOWN_COMMANDS
        from zina.command_menu import NODES
        from zina.online_games.registry import ALL_COMMANDS, COMMAND_OF
        from zina.online_games.router import challenge_lines

        joined = "\n".join(challenge_lines())
        guide = NODES["g_games"].text
        for kind in ("treasure", "order", "memory", "odd", "color", "potato"):
            self.assertIn(COMMAND_OF[kind], joined)
            self.assertIn(COMMAND_OF[kind], guide)
        self.assertEqual(set(ALL_COMMANDS) - set(KNOWN_COMMANDS), set())

    # ─────────── 🎁 الكنز ───────────
    def test_treasure_heat(self):
        self.assertEqual(Treasure.heat(9, 0)[0], "🟩")       # قطري جنبه ← أخضر
        self.assertEqual(Treasure.heat(2, 0)[0], "🟨")
        self.assertEqual(Treasure.heat(3, 0)[0], "🟧")
        self.assertEqual(Treasure.heat(63, 0)[0], "🟥")      # بعيد ← أحمر

    async def test_treasure_turns_hints_and_win(self):
        game = await self.start("الكنز", ALI, SARA)
        game.treasure = 0
        self.assertEqual(game.current.id, ALI.id)
        await self.press(SARA, f"og:{game.gid}:c:9", self.mid(game))
        self.assertIn("مو دورك", self.alerts()[-1])
        old = self.mid(game)
        await self.press(ALI, f"og:{game.gid}:c:9", old)
        self.assertIn(old, [c.message_id for c in self.calls if isinstance(c, M.DeleteMessage)])   # انعادت آخر الشات
        self.assertEqual(keyboard(self.sent()[-1])[1][1], "🟩")
        self.assertIn("الكنز جنبه", self.sent()[-1].text)
        self.assertEqual(game.current.id, SARA.id)
        await self.press(SARA, f"og:{game.gid}:c:9", self.mid(game))
        self.assertIn("مفتوح", self.alerts()[-1])
        await self.press(SARA, f"og:{game.gid}:c:0", self.mid(game))
        self.assertEqual(game.phase, "over")
        self.assertIn(f"tg://user?id={SARA.id}", game.result)
        self.assertIn("لقى الكنز", self.sent()[-1].text)
        self.assertEqual(await one("SELECT wins FROM online_game_stats WHERE user_id=? AND kind='treasure'",
                                   (SARA.id,)), (1,))

    async def test_treasure_always_ends_by_timeouts(self):
        game = await self.start("الكنز", ALI, SARA, OMAR)
        for _ in range(CELLS + 1):
            if game.phase == "over":
                break
            await core.sweep(time.monotonic() + Treasure.TURN + 1)
        self.assertEqual(game.phase, "over")
        self.assertIn("لقى الكنز", game.result)

    # ─────────── 🔢 رتب الارقام ───────────
    async def test_order_race_progress_per_player_and_round(self):
        game = await self.start("رتب الارقام", ALI, SARA)
        self.assertEqual(game.total, 3)
        self.assertEqual(sorted(map(int, game.board)), list(range(1, 17)))
        self.assertTrue(all(len(row) == 4 for row in game.buttons()))
        cell = {int(v): i for i, v in enumerate(game.board)}
        await self.press(ALI, f"og:{game.gid}:c:1.{cell[2]}", self.mid(game))
        self.assertIn("الجاي لك 1", self.alerts()[-1])
        for n in range(1, 16):
            await self.press(ALI, f"og:{game.gid}:c:1.{cell[n]}", self.mid(game))
        await self.press(SARA, f"og:{game.gid}:c:1.{cell[1]}", self.mid(game))   # تقدم سارة لحالها
        self.assertEqual(game.progress[SARA.id], 2)
        before = len(self.sent())
        await self.press(ALI, f"og:{game.gid}:c:1.{cell[16]}", self.mid(game))
        self.assertEqual((game.round, game.player(ALI.id).score), (2, 1))
        self.assertIn("خلّص الأرقام", self.sent()[before].text)
        self.assertEqual(game.progress, {})                     # جولة جديدة من الصفر

    async def test_order_three_rounds_each_reposted(self):
        game, mid = await self.open(ALI, "رتب الارقام")
        lobby = keyboard(self.sent()[-1])
        self.assertFalse(any("جولة" in t for row in lobby for t in row))    # بدون اختيار
        self.assertIn("3 جولات", self.sent()[-1].text)
        await self.press(SARA, f"og:{game.gid}:j", mid)
        await self.press(ALI, f"og:{game.gid}:n:7", mid)
        await self.press(ALI, f"og:{game.gid}:s", mid)
        self.assertEqual(game.total, 3)
        for round_no in (1, 2, 3):
            old = self.mid(game)
            before = len(self.sent())
            cell = {int(v): i for i, v in enumerate(game.board)}
            for n in range(1, 17):
                await self.press(SARA, f"og:{game.gid}:c:{round_no}.{cell[n]}", old)
            self.assertIn(old, [c.message_id for c in self.calls if isinstance(c, M.DeleteMessage)])
            new = self.sent()[before:]
            self.assertEqual(len(new), 2)                       # الفايز لحاله ← وبعدها اللوحة/النتيجة تحت
            if round_no < 3:
                self.assertIn(f"الجولة {round_no + 1}/3", new[1].text)
                self.assertIsNotNone(new[1].reply_markup)
        self.assertEqual(game.phase, "over")
        self.assertIn("خلصت الجولات (3)", game.result)

    # ─────────── 🧠 الذاكرة ───────────
    async def test_memory_pairs_and_turns(self):
        game = await self.start("الذاكرة", ALI, SARA)
        game.cards = [str(i // 2) for i in range(20)]            # 0,0,1,1,…
        game.SHOW = 0
        self.assertEqual(len(game.buttons()), 4)
        self.assertTrue(all(t == "❔" for row in game.buttons() for t in (b.text for b in row)))
        await self.press(ALI, f"og:{game.gid}:c:0", self.mid(game))
        await self.press(ALI, f"og:{game.gid}:c:0", self.mid(game))
        self.assertIn("مقلوبة", self.alerts()[-1])
        first = self.mid(game)
        sent_before = len(self.sent())
        await self.press(ALI, f"og:{game.gid}:c:1", self.mid(game))        # زوج ← نقطة ويكمل
        self.assertEqual((game.player(ALI.id).score, game.current.id), (1, ALI.id))
        self.assertEqual((self.mid(game), len(self.sent())), (first, sent_before))   # نفس اللاعب ← نفس الرسالة
        await self.press(ALI, f"og:{game.gid}:c:2", self.mid(game))
        await self.press(ALI, f"og:{game.gid}:c:4", self.mid(game))        # غلط ← تنقلب والدور لسارة
        self.assertEqual(game.flipped, [])
        self.assertEqual(game.current.id, SARA.id)
        self.assertIn(first, [c.message_id for c in self.calls if isinstance(c, M.DeleteMessage)])  # القديمة انمسحت
        self.assertEqual(len(self.sent()), sent_before + 1)                  # وانرسلت من جديد تحت
        self.assertNotEqual(self.mid(game), first)
        self.assertIn(f"الدور على <a href=\"tg://user?id={SARA.id}\"", self.sent()[-1].text)
        self.assertEqual(keyboard(self.sent()[-1])[0][:3], ["0", "0", "❔"])
        for a in range(2, 20, 2):
            await self.press(SARA, f"og:{game.gid}:c:{a}", self.mid(game))
            await self.press(SARA, f"og:{game.gid}:c:{a + 1}", self.mid(game))
        self.assertEqual(game.phase, "over")
        self.assertIn(f"tg://user?id={SARA.id}", game.result)
        self.assertIn("انكشفت كل البطاقات", game.result)

    async def test_memory_idle_ends(self):
        game = await self.start("الذاكرة", ALI, SARA)
        for _ in range(4):
            await core.sweep(time.monotonic() + Memory.TURN + 1)
        self.assertEqual(game.phase, "over")
        self.assertIn("محد يلعب", game.result)

    def test_memory_deck(self):
        game = Memory(self.bot, core.Player(ALI.id, "Ali", GROUP.id))
        game.setup()
        self.assertEqual(len(game.cards), 20)
        self.assertTrue(all(game.cards.count(c) == 2 for c in game.cards))

    # ─────────── 🎯 وين المختلف / ⚡ اللون ───────────
    async def test_odd_one_board_and_points(self):
        game = await self.start("وين المختلف", ALI, SARA)
        self.assertEqual(len(game.board), 36)
        self.assertEqual(game.board.count(game.board[game.target]), 1)
        self.assertEqual(len(set(game.board)), 2)
        await self.press(SARA, f"og:{game.gid}:c:1.{(game.target + 1) % 36}", self.mid(game))
        self.assertIn("مو المختلف", self.alerts()[-1])
        odd = game.board[game.target]
        await self.press(SARA, f"og:{game.gid}:c:1.{game.target}", self.mid(game))
        self.assertEqual(game.player(SARA.id).score, 1)
        self.assertIn(f"لقى المختلف {odd}", self.sent()[-2].text)
        self.assertEqual(game.round, 2)

    async def test_color_and_odd_rounds_seven_to_ten(self):
        for command in ("اللون", "وين المختلف"):
            game, mid = await self.open(ALI, command)
            self.assertIn(["✅ 7 جولة", "8 جولة", "9 جولة", "10 جولة"], keyboard(self.sent()[-1]))
            self.assertEqual(game.total, 7)
            await self.press(ALI, f"og:{game.gid}:n:20", mid)
            self.assertEqual(game.total, 7)
            await self.press(ALI, f"og:{game.gid}:n:10", mid)
            self.assertEqual(game.total, 10)
            core.reset()

    def test_lookalikes_single_codepoints(self):
        for pair in LOOKALIKES:
            self.assertEqual(len(pair), 2, pair)
            self.assertNotEqual(pair[0], pair[1])

    async def test_color_board_and_word(self):
        game = await self.start("اللون", ALI, SARA)
        face = dict(COLORS)[game.color]
        self.assertEqual(game.board.count(face), 1)
        self.assertEqual(game.board[game.target], face)
        self.assertIn(f"الأسرع يضغط اللون: <b>{game.color}</b>", self.edits(GROUP.id)[-1].text)
        await self.press(ALI, f"og:{game.gid}:c:1.{(game.target + 1) % 36}", self.mid(game))
        self.assertIn(f"مو {game.color}", self.alerts()[-1])
        game.total = 1
        await self.press(ALI, f"og:{game.gid}:c:1.{game.target}", self.mid(game))
        self.assertEqual(game.phase, "over")
        self.assertIn(f"tg://user?id={ALI.id}", game.result)

    async def test_color_timeout(self):
        game = await self.start("اللون", ALI, SARA)
        color = game.color
        await core.sweep(time.monotonic() + ColorRush.ROUND_TIME + 1)
        self.assertIn(f"محد ضغط {color}", self.sent()[-2].text)

    # ─────────── 🥔 البطاطا ───────────
    async def test_potato_needs_three_pass_and_explode(self):
        game, mid = await self.open(ALI, "البطاطا")
        await self.press(SARA, f"og:{game.gid}:j", mid)
        await self.press(ALI, f"og:{game.gid}:s", mid)
        self.assertEqual(game.phase, "lobby")
        await self.press(OMAR, f"og:{game.gid}:j", mid)
        with patch("zina.online_games.arcade.random.choice", side_effect=lambda seq: seq[0]):
            await self.press(ALI, f"og:{game.gid}:s", mid)
        self.assertEqual(game.holder.id, ALI.id)
        self.assertTrue(HotPotato.FUSE[0] <= game.deadline - time.monotonic() <= HotPotato.FUSE[1])
        board = keyboard(self.edits(GROUP.id)[-1])
        self.assertEqual(board[0], ["🥔 ← Sara", "🥔 ← Omar"])
        await self.press(SARA, f"og:{game.gid}:p:{OMAR.id}", mid)
        self.assertIn("مو عندك", self.alerts()[-1])
        await self.press(ALI, f"og:{game.gid}:p:{SARA.id}", mid)
        self.assertEqual(game.holder.id, SARA.id)
        self.assertIn("البطاطا عند", self.edits(GROUP.id)[-1].text)
        with patch("zina.online_games.arcade.random.choice", side_effect=lambda seq: seq[0]):
            await core.sweep(time.monotonic() + HotPotato.FUSE[1] + 1)   # انفجرت بيد سارة
        self.assertFalse(game.player(SARA.id).alive)
        self.assertIn("انفجرت بيد", self.sent()[-2].text)
        self.assertEqual(game.holder.id, ALI.id)
        await core.sweep(time.monotonic() + HotPotato.FUSE[1] + 1)      # بيد علي ← عمر يفوز
        self.assertEqual(game.phase, "over")
        self.assertIn(f"tg://user?id={OMAR.id}", game.result)

    async def test_potato_holder_leaves(self):
        game = await self.start("البطاطا", ALI, SARA, OMAR)
        holder = game.holder
        user = {u.id: u for u in (ALI, SARA, OMAR)}[holder.id]
        await self.press(user, f"og:{game.gid}:x", self.mid(game))
        self.assertEqual(game.phase, "play")
        self.assertNotEqual(game.holder.id, holder.id)
        self.assertTrue(game.holder.alive)

    def test_callback_sizes(self):
        self.assertLessEqual(len("og:999999:p:9999999999".encode()), 64)
        self.assertLessEqual(len("og:999999:c:7.35".encode()), 64)


if __name__ == "__main__":
    unittest.main()
