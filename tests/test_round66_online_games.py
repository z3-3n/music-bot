"""R66: الألعاب الأونلاين — فردية، زوجية، جماعية، من القروب أو «🔎 دور لي خصم» من أي قروب."""
import datetime
import random
import time
from unittest.mock import patch

from aiogram import methods as M
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from dispatcher_harness import BOT_USER, GROUP, DispatcherHarness
from zina.db import one
from zina.online_games import core
from zina.online_games.duel import COLS, ROWS, c4_ai, c4_drop, c4_wins
from zina.online_games.party import last_letter
from zina.online_games.solo import WORDS, score_guess

GROUP2 = Chat(id=-100991, type="supergroup", title="قروب ثاني")
ALI = User(id=601, is_bot=False, first_name="Ali")
SARA = User(id=602, is_bot=False, first_name="Sara")
OMAR = User(id=603, is_bot=False, first_name="Omar")


class OnlineGamesTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        core.reset()

    async def asyncTearDown(self):
        core.reset()
        await super().asyncTearDown()

    async def say_in(self, chat, user, text):
        message = Message(message_id=next(self.ids), date=datetime.datetime.now(), chat=chat,
                          from_user=user, text=text)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), message=message))
        return message

    async def press(self, user, data, message_id, chat=GROUP):
        msg = Message(message_id=message_id, date=datetime.datetime.now(), chat=chat, from_user=BOT_USER, text="x")
        query = CallbackQuery(id=str(next(self.ids)), from_user=user, chat_instance="ci", data=data, message=msg)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), callback_query=query))

    def alerts(self):
        return [c.text for c in self.calls if isinstance(c, M.AnswerCallbackQuery)]

    def sent(self):
        return [c for c in self.calls if isinstance(c, M.SendMessage)]

    def edits(self, chat_id=None):
        return [c for c in self.calls if isinstance(c, M.EditMessageText)
                and (chat_id is None or c.chat_id == chat_id)]

    def newest_game(self):
        return max(core.GAMES.values(), key=lambda g: g.gid)

    async def open(self, user, command, chat=GROUP):
        await self.say_in(chat, user, command)
        game = self.newest_game()
        return game, game.views[-1][1]

    # ─────────── القائمة والإعدادات ───────────
    async def test_menu_lists_all_games(self):
        await self.say(ALI, "العاب التحدي")                                 # R80: صارت «ألعاب التحدي»
        menu = self.sent()[-1]
        self.assertIn("ألعاب التحدي", menu.text)
        datas = [b.callback_data for row in menu.reply_markup.inline_keyboard for b in row]
        self.assertEqual(datas, ["ogm:guess", "ogm:word", "ogm:rps", "ogm:c4", "ogm:quiz",
                                 "ogm:spy", "ogm:rr", "ogm:chain", "ogm:mines", "ogm:match",
                                 "ogm:treasure", "ogm:order", "ogm:memory", "ogm:odd", "ogm:color", "ogm:potato"])
        await self.press(ALI, "ogm:c4", 1)
        self.assertEqual(self.newest_game().kind, "c4")

    async def test_games_disabled_in_group(self):
        from zina.group_controls import set_feature_enabled

        await set_feature_enabled(GROUP.id, "games_enabled", False)
        await self.say(ALI, "حجرة ورقة مقص")
        self.assertIn("الألعاب متوقفة", self.replies()[-1])
        self.assertFalse(core.GAMES)

    # ─────────── فردية ───────────
    async def test_guess_number_win_gives_points(self):
        game, _mid = await self.open(ALI, "خمن الرقم")
        self.assertEqual(game.phase, "play")
        game.secret = 42
        await self.say(ALI, "50")
        self.assertIn("🔽 أصغر من 50", self.replies()[-1])
        await self.say(SARA, "42")                       # مو لعبتها ← ما تنحسب
        self.assertEqual(game.tries, [50])
        await self.say(ALI, "٤٢")                        # أرقام عربية
        self.assertIn("🎉 صح عليك", self.replies()[-1])
        self.assertNotIn(game.gid, core.GAMES)
        self.assertEqual(await one("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (ALI.id,)), (3 + 5,))
        self.assertEqual(await one("SELECT plays,wins FROM online_game_stats WHERE user_id=?", (ALI.id,)), (1, 1))

    async def test_secret_word(self):
        game, _mid = await self.open(ALI, "كلمة السر")
        game.answer = "مدرسه"
        await self.say(ALI, "سيارة")
        self.assertIn("🟨⬛⬛🟨🟩", self.replies()[-1])
        await self.say(ALI, "مدرسة")
        self.assertIn("🎉 صح عليك", self.replies()[-1])
        self.assertTrue(all(len(w) == 5 for w in WORDS) and len(WORDS) > 50)

    def test_score_guess_counts_duplicates(self):
        self.assertEqual(score_guess("ااببج", "ابجدا"), "🟩🟨🟨⬛🟨")
        self.assertEqual(score_guess("سسسسس", "سلامه"), "🟩⬛⬛⬛⬛")

    # ─────────── زوجية + البحث بين القروبات ───────────
    async def test_search_matches_players_from_two_groups(self):
        game_a, mid_a = await self.open(ALI, "حجرة ورقة مقص")
        await self.press(ALI, f"og:{game_a.gid}:f", mid_a)
        self.assertTrue(game_a.public)
        self.assertIn("جاري البحث", self.edits(GROUP.id)[-1].text)
        game_b, mid_b = await self.open(SARA, "حجرة ورقة مقص", chat=GROUP2)
        await self.press(SARA, f"og:{game_b.gid}:f", mid_b, chat=GROUP2)
        self.assertIn("🎉 لقينا لك خصم!", self.alerts()[-1])
        self.assertNotIn(game_b.gid, core.GAMES)
        self.assertEqual(game_a.phase, "play")
        self.assertEqual(game_a.views, [(GROUP.id, mid_a), (GROUP2.id, mid_b)])
        self.assertIn("🌐 لعبة بين أكثر من قروب", self.edits(GROUP2.id)[-1].text)
        for _round in range(2):
            await self.press(ALI, f"og:{game_a.gid}:c:r", mid_a)
            self.assertIn("اخترت ✊ حجرة", self.alerts()[-1])
            await self.press(SARA, f"og:{game_a.gid}:c:s", mid_b, chat=GROUP2)
        self.assertEqual(game_a.phase, "over")
        for chat_id in (GROUP.id, GROUP2.id):
            self.assertIn("🏆 الفايز", self.edits(chat_id)[-1].text)
            self.assertIn('tg://user?id=601">Ali', self.edits(chat_id)[-1].text)
        # الفايز ياخذ نقاطه بقروبه، والخسران ينحسب له لعب بس
        self.assertEqual(await one("SELECT wins FROM online_game_stats WHERE user_id=?", (SARA.id,)), (0,))

    async def test_outsider_cannot_play_and_pick_twice(self):
        game, mid = await self.open(ALI, "حجرة ورقة مقص")
        await self.press(SARA, f"og:{game.gid}:j", mid)
        self.assertEqual(game.phase, "play")
        await self.press(OMAR, f"og:{game.gid}:c:r", mid)
        self.assertIn("أنت مو باللعبة", self.alerts()[-1])
        await self.press(ALI, f"og:{game.gid}:c:r", mid)
        await self.press(ALI, f"og:{game.gid}:c:p", mid)
        self.assertIn("اخترت خلاص", self.alerts()[-1])

    async def test_rps_vs_bot(self):
        game, mid = await self.open(ALI, "حجرة ورقة مقص")
        await self.press(ALI, f"og:{game.gid}:b", mid)
        self.assertEqual([p.id for p in game.players], [ALI.id, core.BOT_ID])
        with patch("zina.online_games.duel.random.choice", return_value="s"):
            await self.press(ALI, f"og:{game.gid}:c:r", mid)
            await self.press(ALI, f"og:{game.gid}:c:r", mid)
        self.assertEqual(game.phase, "over")
        self.assertIn("🏆 الفايز", game.result)

    async def test_connect_four_turns_and_win(self):
        game, mid = await self.open(ALI, "اربعة بخط")
        with patch("zina.online_games.duel.random.shuffle", side_effect=lambda x: None):
            await self.press(SARA, f"og:{game.gid}:j", mid)
        self.assertEqual(game.players[0].id, ALI.id)
        await self.press(SARA, f"og:{game.gid}:m:0", mid)
        self.assertIn("مو دورك", self.alerts()[-1])
        for _ in range(3):
            await self.press(ALI, f"og:{game.gid}:m:3", mid)
            await self.press(SARA, f"og:{game.gid}:m:4", mid)
        await self.press(ALI, f"og:{game.gid}:m:3", mid)
        self.assertEqual(game.phase, "over")
        self.assertIn("صفّ أربعة", game.result)
        self.assertIn('tg://user?id=601', game.result)

    def test_connect_four_ai(self):
        board = [[0] * COLS for _ in range(ROWS)]
        for _ in range(3):
            c4_drop(board, 2, 2)
        self.assertEqual(c4_ai(board, 2), 2)                  # يفوز
        board = [[0] * COLS for _ in range(ROWS)]
        for col in (0, 1, 2):
            c4_drop(board, col, 1)
        self.assertEqual(c4_ai(board, 2), 3)                  # يسد
        diag = [[0] * COLS for _ in range(ROWS)]
        for i in range(4):
            diag[ROWS - 1 - i][i] = 1
        self.assertTrue(c4_wins(diag, 1))

    async def test_quiz_duel(self):
        game, mid = await self.open(ALI, "تحدي اسئلة")
        await self.press(SARA, f"og:{game.gid}:j", mid)
        for _ in range(game.QUESTIONS):
            right = game.questions[game.index][2]
            await self.press(SARA, f"og:{game.gid}:a:{(right + 1) % 4}", mid)
            await self.press(ALI, f"og:{game.gid}:a:{right}", mid)
        self.assertEqual(game.phase, "over")
        self.assertEqual(game.player(ALI.id).score, 10)
        self.assertIn('tg://user?id=601', game.result)

    # ─────────── جماعية ───────────
    async def test_spy_full_round(self):
        game, mid = await self.open(ALI, "الجاسوس")
        await self.press(SARA, f"og:{game.gid}:j", mid)
        await self.press(ALI, f"og:{game.gid}:s", mid)
        self.assertIn("تحتاج 3", self.alerts()[-1])
        await self.press(OMAR, f"og:{game.gid}:j", mid)
        await self.press(SARA, f"og:{game.gid}:s", mid)
        self.assertIn("بس اللي بدأ", self.alerts()[-1])
        with patch("zina.online_games.party.random.shuffle", side_effect=lambda x: None):
            await self.press(ALI, f"og:{game.gid}:s", mid)
        game.spy, game.word = OMAR.id, "المطار"
        await self.press(OMAR, f"og:{game.gid}:w", mid)
        self.assertIn("أنت الجاسوس", self.alerts()[-1])
        await self.press(SARA, f"og:{game.gid}:w", mid)
        self.assertIn("المطار", self.alerts()[-1])
        users = {ALI.id: ALI, SARA.id: SARA, OMAR.id: OMAR}
        await self.say(SARA, "مو دوري")                  # مو دورها ← ما تنحسب
        self.assertEqual(game.hints, [])
        for _ in range(game.HINT_ROUNDS * 3):
            await self.say(users[game.current.id], "فيه ناس كثير")
        self.assertEqual(game.stage, "vote")
        self.assertIn("صوّتوا", self.replies()[-1])
        await self.press(ALI, f"og:{game.gid}:v:{ALI.id}", mid)
        self.assertIn("على نفسك", self.alerts()[-1])
        for voter in (ALI, SARA):
            await self.press(voter, f"og:{game.gid}:v:{OMAR.id}", mid)
        await self.press(OMAR, f"og:{game.gid}:v:{ALI.id}", mid)
        self.assertEqual(game.phase, "over")
        self.assertIn("انكشف الجاسوس", game.result)
        self.assertEqual(await one("SELECT wins FROM online_game_stats WHERE user_id=?", (SARA.id,)), (1,))
        self.assertEqual(await one("SELECT wins FROM online_game_stats WHERE user_id=?", (OMAR.id,)), (0,))

    async def test_roulette(self):
        game, mid = await self.open(ALI, "روليت الاقصاء")
        await self.press(SARA, f"og:{game.gid}:j", mid)
        with patch("zina.online_games.party.random.shuffle", side_effect=lambda x: None):
            await self.press(ALI, f"og:{game.gid}:s", mid)
        game.bullet = 2
        await self.press(SARA, f"og:{game.gid}:p", mid)
        self.assertIn("مو دورك", self.alerts()[-1])
        await self.press(ALI, f"og:{game.gid}:p", mid)       # كليك
        self.assertEqual(game.phase, "play")
        await self.press(SARA, f"og:{game.gid}:p", mid)      # بوم
        self.assertEqual(game.phase, "over")
        self.assertIn('tg://user?id=601', game.result)

    async def test_word_chain_and_timeout(self):
        game, mid = await self.open(ALI, "سلسلة الكلمات")
        await self.press(SARA, f"og:{game.gid}:j", mid)
        with patch("zina.online_games.party.random.shuffle", side_effect=lambda x: None):
            await self.press(ALI, f"og:{game.gid}:s", mid)
        game.letter = "س"
        await self.say(ALI, "بيت")
        self.assertIn("لازم تبدأ بحرف «س»", self.replies()[-1])
        await self.say(ALI, "سمكة")
        self.assertEqual(game.letter, "ه")
        self.assertIn("الدور على", self.replies()[-1])
        self.assertEqual(game.current.id, SARA.id)
        await core.sweep(time.monotonic() + 31)           # سارة تأخرت
        self.assertEqual(game.phase, "over")
        self.assertIn("تأخر وطلع", game.result)
        self.assertEqual(last_letter("سماء"), "ا")

    # ─────────── المهلة والإلغاء ───────────
    async def test_lobby_expires_and_owner_cancel(self):
        game, mid = await self.open(ALI, "الجاسوس")
        await core.sweep(time.monotonic() + core.LOBBY_TTL + 1)
        self.assertNotIn(game.gid, core.GAMES)
        self.assertIn("انلغت اللعبة", self.edits(GROUP.id)[-1].text)
        game, mid = await self.open(ALI, "روليت الاقصاء")
        await self.press(SARA, f"og:{game.gid}:x", mid)
        self.assertIn(game.gid, core.GAMES)
        await self.press(ALI, f"og:{game.gid}:x", mid)
        self.assertNotIn(game.gid, core.GAMES)

    async def test_normal_chat_not_swallowed(self):
        game, _mid = await self.open(ALI, "خمن الرقم")
        await self.say(SARA, "الاوامر")
        self.assertTrue(any("الأوامر" in t or "أوامر" in t for t in self.replies()[-2:]))
        self.assertEqual(game.tries, [])

    async def test_games_top(self):
        game, _mid = await self.open(ALI, "خمن الرقم")
        game.secret = 7
        await self.say(ALI, "7")
        from zina.tops import section_text

        text = await section_text("games")
        self.assertIn("🎮 توب الألعاب", text)
        self.assertIn("1 فوز", text)

    def test_random_is_seedable(self):
        random.seed(1)
        self.assertTrue(core.normalize_ar("أإآة") == "اااه")

    async def test_word_chain_relays_between_groups(self):
        game_a, mid_a = await self.open(ALI, "سلسلة الكلمات")
        await self.press(ALI, f"og:{game_a.gid}:f", mid_a)
        game_b, mid_b = await self.open(SARA, "سلسلة الكلمات", chat=GROUP2)
        await self.press(SARA, f"og:{game_b.gid}:f", mid_b, chat=GROUP2)
        self.assertEqual(len(game_a.players), 2)
        with patch("zina.online_games.party.random.shuffle", side_effect=lambda x: None):
            await self.press(ALI, f"og:{game_a.gid}:s", mid_a)
        game_a.letter = "ب"
        self.calls.clear()
        await self.say_in(GROUP2, SARA, "بيت")               # مو دورها
        await self.say(ALI, "بيت")
        sent = {c.chat_id: c.text for c in self.sent()}
        self.assertIn("بيت", sent[GROUP2.id])                # وصلت للقروب الثاني
        self.assertTrue(sent[GROUP.id].startswith("✅ ✍️ الدور على"))   # بقروبه ما تتكرر
        await self.say_in(GROUP2, SARA, "تفاح")
        self.assertEqual(game_a.chain, ["بيت", "تفاح"])
