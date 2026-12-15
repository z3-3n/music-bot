"""لعبة «احكام»: بدء ← زر «ادخل اللعبة» ← Start بالخاص ← «فلان دخل في اللعبة» ← «نعم» ← اختيار شخصين."""
import re
import unittest

from aiogram import methods as M
from aiogram.types import User

from dispatcher_harness import GROUP, DispatcherHarness
from zina import judgment_game


class JudgmentGameTests(DispatcherHarness):
    async def asyncSetUp(self):
        judgment_game.GAMES.clear()
        await super().asyncSetUp()

    def group_texts(self):
        return [c.text for c in self.calls if isinstance(c, M.SendMessage) and c.chat_id == GROUP.id]

    def join_link(self):
        sent = [c for c in self.calls if isinstance(c, M.SendMessage) and c.reply_markup][-1]
        button = sent.reply_markup.inline_keyboard[0][0]
        self.assertEqual(button.text, "🎮 ادخل اللعبة")
        return button.url

    async def test_full_game(self):
        starter = User(id=61, is_bot=False, first_name="Sara")
        a = User(id=62, is_bot=False, first_name="Ali")
        b = User(id=63, is_bot=False, first_name="Huda")

        self.calls.clear()
        await self.say(starter, "احكام")
        self.assertTrue(self.group_texts()[0].startswith("⚖️ <b>تم بدأ لعبة احكام</b>"))
        url = self.join_link()
        self.assertRegex(url, r"^https://t\.me/z3_3nbot\?start=hk_[0-9a-f]+$")
        payload = url.split("start=")[1]

        # «نعم» قبل ما يدخل شخصين
        self.calls.clear()
        await self.say(starter, "نعم")
        self.assertIn("لازم يدخل شخصين", self.group_texts()[0])

        # عضو ثاني يكتب «نعم» — ما ينمسك
        self.calls.clear()
        await self.say(a, "نعم")
        self.assertFalse([t for t in self.group_texts() if "تم اختيار" in t or "لازم يدخل" in t])

        for user in (a, b):
            self.calls.clear()
            await self.say_private(user, f"/start {payload}")
            self.assertIn(f'🎮 <a href="tg://user?id={user.id}">{user.first_name}</a> دخل في اللعبة', self.group_texts())
            self.assertTrue([c for c in self.calls if isinstance(c, M.EditMessageText)])
        self.calls.clear()
        await self.say_private(a, f"/start {payload}")
        self.assertIn("انت داخل اللعبة من قبل ✅ ارجع للقروب.", [c.text for c in self.calls if isinstance(c, M.SendMessage)])

        self.calls.clear()
        await self.say(starter, "نعم")
        text = [t for t in self.group_texts() if "تم اختيار" in t][0]
        found = re.findall(r'tg://user\?id=(\d+)">(\w+)</a>', text)
        self.assertEqual({int(i) for i, _ in found}, {62, 63})
        self.assertRegex(text, r"^⚖️ تم اختيار <a .+</a> ليتم الحكم عليه من قبل <a .+</a>$")
        self.assertNotIn("@", text)

        self.calls.clear()
        await self.say(starter, "انهاء احكام")
        self.assertIn("🏁 انتهت لعبة احكام (1 جولة).", self.group_texts())
        self.calls.clear()
        await self.say(starter, "نعم")
        self.assertFalse([t for t in self.group_texts() if "تم اختيار" in t])

    async def test_several_games_in_one_group(self):
        s1 = User(id=71, is_bot=False, first_name="One")
        s2 = User(id=72, is_bot=False, first_name="Two")
        await self.say(s1, "احكام")
        await self.say(s2, "أحكام")
        self.assertEqual(len(judgment_game.GAMES), 2)
        await self.say(s1, "احكام")   # نفس الشخص ← لعبته الجديدة تحل محل القديمة
        self.assertEqual(len(judgment_game.GAMES), 2)
        self.assertFalse([t for t in self.replies() if "شغال" in t])

    async def test_ended_link(self):
        self.calls.clear()
        await self.say_private(User(id=73, is_bot=False, first_name="X"), "/start hk_deadbeef")
        self.assertIn("انتهت", " ".join(c.text for c in self.calls if isinstance(c, M.SendMessage)))


if __name__ == "__main__":
    unittest.main()


class JudgmentEndTests(DispatcherHarness):
    async def asyncSetUp(self):
        judgment_game.GAMES.clear()
        await super().asyncSetUp()

    async def test_only_the_starter_ends_the_game_even_against_the_group_owner(self):
        from dispatcher_harness import OWNER_ID

        starter = User(id=81, is_bot=False, first_name="Member")              # عضو عادي
        owner = User(id=OWNER_ID, is_bot=False, first_name="Owner")            # مالك القروب
        await self.say(starter, "احكام")
        self.calls.clear()
        await self.say(owner, "انهاء احكام")
        self.assertIn("اللعبة ينهيها اللي بدأها بس.", self.replies())
        self.assertEqual(len(judgment_game.GAMES), 1)
        self.calls.clear()
        await self.say(starter, "انهاء احكام")
        self.assertIn("🏁 انتهت لعبة احكام (0 جولة).", self.replies())
        self.assertEqual(len(judgment_game.GAMES), 0)
