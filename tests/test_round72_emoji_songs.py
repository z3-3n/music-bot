"""R72: «خمن الأغنية بالإيموجي 🎶» — لعبة زينا (مالها دخل بنايا)."""
import unittest

from dispatcher_harness import DispatcherHarness

from zina import emoji_songs, games


class PackTests(unittest.TestCase):
    def test_pack(self):
        pack = emoji_songs.game_pack()
        self.assertGreaterEqual(len(pack), 50)
        self.assertEqual(len({q for q, _ in pack}), len(pack))
        self.assertIs(games.GAME_PACK["أغاني"], games.GAME_PACK["أغاني"])
        self.assertEqual(len(games.GAME_PACK["أغاني"]), len(pack))
        for question, answer in pack:
            self.assertIn("🎤 المغني:", question)
            self.assertTrue(answer)

    def test_answers_accept_spelling_variants(self):
        answers = dict((q.split("\n")[0].split(": ", 1)[1], a) for q, a in emoji_songs.game_pack())
        self.assertTrue(games.is_correct_answer("قارئه الفنجان", answers["🔮☕"]))
        self.assertTrue(games.is_correct_answer("قارئة الفنجان", answers["🔮☕"]))
        self.assertTrue(games.is_correct_answer("اماكن", answers["🗺️📍🏘️"]))
        self.assertTrue(games.is_correct_answer("الاماكن", answers["🗺️📍🏘️"]))
        self.assertTrue(games.is_correct_answer("hello", answers["👋"]))
        self.assertFalse(games.is_correct_answer("محمد عبده", answers["🗺️📍🏘️"]))

    def test_aliases(self):
        for name in ("خمن الاغنية", "خمن الأغنية", "خمن الاغنيه", "اغاني ايموجي", "اغنية ايموجي", "اغاني"):
            self.assertEqual(games.GAME_ALIASES[name], "أغاني", name)


class FlowTests(DispatcherHarness):
    async def test_start_and_win(self):
        player = self.member()
        await self.say(player, "خمن الاغنيه")
        prompt = self.replies()[-1]
        self.assertIn("لعبة أغاني", prompt)
        self.assertIn("خمن الأغنية من الإيموجي", prompt)
        emojis = prompt.split("من الإيموجي: ", 1)[1].split("\n", 1)[0]
        answer = next(a for q, a in emoji_songs.game_pack() if f": {emojis}\n" in q).split("|")[0]
        self.calls.clear()
        await self.say(player, answer)
        self.assertIn("إجابة صحيحة", self.replies()[-1])

    async def test_normal_chat_is_not_a_game(self):
        await self.say(self.member(), "اغاني حلوة اليوم")
        self.assertFalse(any("لعبة أغاني" in text for text in self.replies()))


if __name__ == "__main__":
    unittest.main()
