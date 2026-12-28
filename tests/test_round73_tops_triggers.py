"""R73 (المرحلة 6): كل توب بأمر لحاله · «ههه» مو ضحك داخل كلمة · «وو» = واوين بالضبط."""
import unittest

from aiogram import methods as M
from dispatcher_harness import DispatcherHarness

from zina import handlers, tops
from zina.command_locks import KNOWN_COMMANDS
from zina.social import style


class TopParseTests(unittest.TestCase):
    def test_each_top_has_its_own_command(self):
        for key, command in tops.MAIN_COMMANDS.items():
            self.assertEqual(tops.parse_top(command), (True, key), command)
            self.assertIn(command, KNOWN_COMMANDS)
            self.assertIn(command, tops.MENU_TEXT)
        for text, key in (("زينا توب الاعجابات", "likes"), ("توب الاعجابات!", "likes"), ("توب الاعجابات.", "likes"),
                          ("يا زينا توب البنك", "bank"), ("توب المفضله", "fav"), ("توب الاغاني", "plays"),
                          ("توب الفائزين", "games"), ("توب الرسائل", "active"), ("توب لايكات", "likes")):
            self.assertEqual(tops.parse_top(text), (True, key), text)
        self.assertEqual(tops.parse_top("توب"), (True, None))
        self.assertEqual(tops.parse_top("توب شي ثاني"), (False, None))
        self.assertEqual(tops.parse_top("زينا حلوة"), (False, None))


class TriggerTests(unittest.TestCase):
    def match(self, keyword, text):
        return handlers._reaction_word_match(handlers._normalize_word_reaction_text(keyword),
                                             handlers._normalize_word_reaction_text(text))

    def test_wo_exactly_two(self):
        for text in ("وو", "وو ياشيخ", "هلا وو", "وو!"):
            self.assertTrue(self.match("وو", text), text)
        for text in ("و", "انا و انت", "ووو", "وووووو", "ووووووياشيخ", "ووين"):
            self.assertFalse(self.match("وو", text), text)

    def test_laugh_whole_word_only(self):
        for text in ("هه", "هههه", "ههههههههه", "ههههه😂", "صح ههههه", "هههه؟"):
            self.assertTrue(self.match("هه", text), text)
            self.assertTrue(self.match("ههههه", text), text)
        for text in ("هههاي", "ههههاي شباب", "ه", "اهههه", "وجهه", "هههههيه"):
            self.assertFalse(self.match("هه", text), text)

    def test_only_laughs_stretch(self):
        """R90 (طلب المطور): نفس الحروف بالضبط — «اسودد» ما يتفاعل. الضحك بس يتمدد."""
        self.assertTrue(self.match("متت", "متتتتت"))
        self.assertFalse(self.match("اسود", "اسوود"))
        self.assertFalse(self.match("اسود", "اسودد"))

    def test_naya_does_not_see_laugh_inside_a_word(self):
        self.assertTrue(style._LAUGH_TEXT.search("ههههه صح"))
        self.assertFalse(style._LAUGH_TEXT.search("هههاي"))
        self.assertFalse(style._LAUGH_TEXT.search("ههههاي شباب"))


class DispatchTests(DispatcherHarness):
    async def reaction(self, text):
        self.calls.clear()
        await self.say(self.member(), text)
        return [c.reaction[0].emoji for c in self.calls if isinstance(c, M.SetMessageReaction)]

    async def test_reactions(self):
        self.assertEqual(await self.reaction("وو"), ["🤣"])
        self.assertEqual(await self.reaction("انا و انت"), [])
        self.assertEqual(await self.reaction("وووو"), [])
        self.assertEqual(await self.reaction("هههاي"), [])
        self.assertEqual(await self.reaction("ههههه😂"), ["🤣"])

    async def test_top_commands(self):
        for text, title in (("توب الاعجابات", "توب إعجابات"), ("زينا توب البنك", "أصحاب النقاط"),
                            ("توب المتفاعلين.", "المتفاعلين")):
            self.calls.clear()
            await self.say(self.member(), text)
            self.assertTrue(any(title in r for r in self.replies()), (text, self.replies()))


if __name__ == "__main__":
    unittest.main()
