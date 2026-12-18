"""R72: ألعاب نايا الست — أكمل المثل، من القائل، اكتشف المسلسل، أكمل الأغنية، الكلمة الممنوعة، صح ولا خطأ."""
import asyncio
import itertools
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import zina.db as zina_db
from zina.social import initiative, service, settings
from zina.social import db as sdb
from zina.social import events
from zina.social.events import core, forbidden, song, textquiz, truefalse
from zina.social.events import router as ev_router

CHAT = -100877
ADMIN, A, B = 1, 11, 12
PROVERB = {"prompt": "الصديق وقت", "reveal": "الضيق", "answers": ["الضيق"]}


def user(uid):
    return SimpleNamespace(id=uid, is_bot=False, first_name={ADMIN: "مشرف", A: "علي", B: "سارة"}[uid],
                           last_name=None, username=None)


def msg(text, uid, message_id=None):
    return SimpleNamespace(text=text, from_user=user(uid), message_id=message_id or uid * 10, entities=None,
                           reply_to_message=None, chat=SimpleNamespace(id=CHAT, type="supergroup"))


class FakeBot:
    def __init__(self):
        self.ids = itertools.count(100)
        self.sent, self.voices, self.edits, self.deleted = [], [], [], []

    async def send_message(self, chat_id, text, reply_markup=None, reply_parameters=None, **_):
        message_id = next(self.ids)
        self.sent.append(SimpleNamespace(id=message_id, text=text, reply_to=getattr(reply_parameters, "message_id", None)))
        return SimpleNamespace(message_id=message_id)

    async def send_voice(self, chat_id, voice, caption=None, duration=None, **_):
        message_id = next(self.ids)
        self.voices.append(SimpleNamespace(id=message_id, data=voice.data, caption=caption, duration=duration))
        return SimpleNamespace(message_id=message_id)

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **_):
        self.edits.append(text)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)

    def texts(self):
        return [m.text for m in self.sent]


class Clock:
    def __init__(self):
        self.waiting = asyncio.Queue()

    async def __call__(self, seconds):
        future = asyncio.get_running_loop().create_future()
        await self.waiting.put((seconds, future))
        await future

    async def step(self):
        seconds, future = await asyncio.wait_for(self.waiting.get(), 2)
        future.set_result(None)
        for _ in range(5):
            await asyncio.sleep(0)
        return seconds


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bot = FakeBot()
        self.clock = Clock()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"), "SOCIAL_HUMAN_DELAY": "0",
                                    "SOCIAL_INITIATIVES": ""}),
            patch.object(service, "BOT", self.bot),
            patch.object(service, "READY", False),
            patch.object(core, "sleep", self.clock),
            patch.object(core, "comment"),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        core.cancel_all()
        core.ACTIVE.clear()
        for quiz in textquiz.QUIZZES.values():
            quiz.used.clear()
        await settings.set_enabled(CHAT, True, ADMIN)

    async def asyncTearDown(self):
        core.cancel_all()
        await asyncio.gather(*list(core._BACKGROUND), *list(initiative._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()

    async def points(self):
        return await sdb.all_rows("SELECT user_id, points, reason FROM social_event_points WHERE chat_id=?", (CHAT,))



class DataTests(unittest.TestCase):
    def test_data(self):
        d = textquiz.data()
        for kind, minimum in (("proverb", 25), ("quote", 20), ("movie", 25), ("lyric", 15)):
            items = textquiz.QUIZZES[kind].items()
            self.assertGreaterEqual(len(items), minimum, kind)
            self.assertEqual(len({i["prompt"] for i in items}), len(items), kind)
        self.assertGreaterEqual(len(truefalse.facts()), 25)
        self.assertGreaterEqual(len(forbidden.words()), 10)
        self.assertTrue(any(f["answer"] for f in d["true_false"]) and any(not f["answer"] for f in d["true_false"]))

    def test_matching(self):
        self.assertTrue(textquiz.proverb.matches("الضيق", PROVERB))
        self.assertTrue(textquiz.proverb.matches("وقت الضيق!", PROVERB))
        self.assertFalse(textquiz.proverb.matches("ضايق", PROVERB))
        lyric = {"prompt": "x", "reveal": "مرة", "answers": ["مرة", "مره"]}
        self.assertTrue(textquiz.lyric.matches("مره", lyric))
        self.assertFalse(textquiz.lyric.matches("قلت لك مرة وحدة بس خلاص", lyric))     # طويلة
        self.assertTrue(textquiz.quote.matches("المتنبي", {"prompt": "x", "reveal": "المتنبي", "answers": ["المتنبي"]}))

    def test_forbidden_word_check(self):
        self.assertTrue(forbidden.says("والله ما ادري", "والله"))
        self.assertTrue(forbidden.says("طيب طيب", "طيب"))
        self.assertTrue(forbidden.says("وطيب بعدين", "طيب"))
        self.assertFalse(forbidden.says("طيبين انتم", "طيب"))
        self.assertFalse(forbidden.says("الطيبة", "طيب"))


class QuizFlowTests(Base):
    async def test_hints_points_and_reveal(self):
        ev = await textquiz.proverb.start(CHAT, ADMIN, item=PROVERB)
        self.assertIn("أكمل المثل", self.bot.texts()[0])
        self.assertIn("الصديق وقت", self.bot.texts()[0])
        await self.clock.step()
        self.assertIn("«ا»", self.bot.texts()[-1])
        await self.clock.step()
        await asyncio.wait_for(asyncio.gather(ev.task, return_exceptions=True), 2)
        self.assertIn("الضيق", self.bot.texts()[-1])
        self.assertIsNone(core.running(CHAT))

    async def test_win(self):
        ev = await events.start("quote", CHAT, ADMIN)
        item = ev.data["item"]
        self.assertTrue(await textquiz.quote.answer(ev, msg(item["answers"][0], A)))
        self.assertIn("+3", self.bot.texts()[-1])
        self.assertEqual(await self.points(), [(A, 3, "quote")])

    async def test_filter_and_every_kind_starts(self):
        for kind in ("proverb", "quote", "movie", "lyric", "forbid", "tf"):
            ev = await events.start(kind, CHAT, ADMIN)
            self.assertIsNotNone(ev, kind)
            core.cancel(CHAT)
        ev = await textquiz.proverb.start(CHAT, ADMIN, item=PROVERB)
        self.assertTrue(await ev_router.QuizAnswer()(msg("الضيق", A)))
        self.assertFalse(await ev_router.QuizAnswer()(msg("ما ادري", A)))


class ForbiddenFlowTests(Base):
    async def test_out_and_winners(self):
        ev = await forbidden.start(CHAT, ADMIN, word="والله")
        self.assertIn("«والله»", self.bot.texts()[0])
        for text in ("هلا", "كيفكم", "تمام"):
            await forbidden.observe(ev, msg(text, A))
        for text in ("هلا", "والله تعبت"):
            await forbidden.observe(ev, msg(text, B))
        await forbidden.observe(ev, msg("والله", B))                      # تنبيه مرة وحدة بس
        self.assertEqual(sum("طلع من اللعبة" in t for t in self.bot.texts()), 1)
        self.assertIn("سارة", self.bot.texts()[-1])
        self.assertEqual(forbidden.winners(ev), [A])
        await self.clock.step()
        self.assertIn("باقي", self.bot.texts()[-1])
        await self.clock.step()
        await asyncio.wait_for(asyncio.gather(ev.task, return_exceptions=True), 2)
        self.assertIn("صمدوا: علي", self.bot.texts()[-1])
        self.assertIn("طلعوا: سارة", self.bot.texts()[-1])
        self.assertEqual(await self.points(), [(A, forbidden.WIN_POINTS, "forbid")])


class TrueFalseFlowTests(Base):
    async def test_rounds_votes_and_board(self):
        facts = [{"text": "الشمس نجم", "answer": True}, {"text": "القمر يضيء بنفسه", "answer": False}]
        ev = await truefalse.start(CHAT, ADMIN, chosen=facts)
        self.assertIn("الجولة 1/2", self.bot.texts()[0])
        self.assertEqual(truefalse.vote(ev, user(A), 0, "t"), "✅ صوتك: صح")
        self.assertEqual(truefalse.vote(ev, user(A), 0, "f"), "صوتك محسوب 👍")
        truefalse.vote(ev, user(B), 0, "f")
        self.assertIn("خلصت", truefalse.vote(ev, user(B), 1, "f"))        # جولة ثانية لسا ما بدأت
        await self.clock.step()
        self.assertIn("جابها 1 من 2", self.bot.edits[-1])
        self.assertIn("الجولة 2/2", self.bot.texts()[-1])
        truefalse.vote(ev, user(A), 1, "f")
        truefalse.vote(ev, user(B), 1, "f")
        await self.clock.step()
        await asyncio.wait_for(asyncio.gather(ev.task, return_exceptions=True), 2)
        self.assertIn("1. علي — 2", self.bot.texts()[-1])
        self.assertEqual(sorted(await self.points()), [(A, 2, "tf"), (B, 1, "tf")])


class CommandTests(unittest.TestCase):
    def test_names_and_menu(self):
        for text, kind in (("اكمل المثل", "proverb"), ("من القائل؟", "quote"), ("اكتشف المسلسل", "movie"),
                           ("اكتشف الفيلم", "movie"), ("أكمل الأغنية", "lyric"), ("اكمل الاغنيه", "lyric"),
                           ("الكلمة الممنوعة", "forbid"), ("الكلمه الممنوعه", "forbid"), ("صح ولا خطأ", "tf"),
                           ("صح او خطا", "tf")):
            self.assertEqual(ev_router.START_COMMANDS[ev_router.clean(text)], kind, text)
        buttons = [b.callback_data for row in ev_router.menu_markup().inline_keyboard for b in row]
        for kind in ("proverb", "quote", "movie", "lyric", "forbid", "tf"):
            self.assertIn(f"nev:go:{kind}", buttons)
        self.assertTrue(all(len(b.encode()) <= 64 for b in buttons))


if __name__ == "__main__":
    unittest.main()
