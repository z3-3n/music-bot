"""فعاليات نايا (المرحلة 4): مع أو ضد، فريق ضد فريق، خمن المشهور، من معنا، ملك الضحك، نبض القروب."""
import asyncio
import itertools
import os
import tempfile
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher, Router
from aiogram.types import CallbackQuery, Chat, Message, MessageEntity, Update, User

import zina.db as zina_db
from zina.social import activity, control, initiative, service, settings
from zina.social import db as sdb
from zina.social import events
from zina.social.events import core, debate, guess, jokes, pulse, teams, whois
from zina.social.events import router as ev_router

CHAT = -100999
ADMIN, A, B, C = 1, 11, 12, 13
TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
SALAH = {"name": "محمد صلاح", "aliases": ["محمد صلاح", "صلاح"], "hints": ["h1", "h2", "h3", "h4"]}


NAMES = {ADMIN: "مشرف", A: "علي", B: "سارة", C: "منى", 99: "زائر"}


def user(uid, name=None):
    return SimpleNamespace(id=uid, is_bot=False, first_name=name or NAMES[uid], last_name=None, username=None)


def tg_msg(text, uid, *, message_id=None, reply_to_id=None, entities=None):
    return SimpleNamespace(text=text, from_user=user(uid), message_id=message_id or uid * 10,
                           entities=entities, reply_to_message=SimpleNamespace(message_id=reply_to_id) if reply_to_id else None,
                           chat=SimpleNamespace(id=CHAT, type="supergroup"))


class FakeBot:
    def __init__(self):
        self.ids = itertools.count(100)
        self.sent, self.edits = [], []

    async def send_message(self, chat_id, text, reply_markup=None, reply_parameters=None, **_):
        message_id = next(self.ids)
        self.sent.append(SimpleNamespace(id=message_id, text=text, markup=reply_markup,
                                         reply_to=getattr(reply_parameters, "message_id", None)))
        return SimpleNamespace(message_id=message_id)

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **_):
        self.edits.append(SimpleNamespace(id=message_id, text=text, markup=reply_markup))

    def texts(self):
        return [m.text for m in self.sent]


class Clock:
    """core.sleep المزيّف: كل انتظار يوقف لين الاختبار يقول step()."""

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
            patch.object(service, "READY", False),          # نايا ساكتة (بدون ذكاء) إلا لو الاختبار يبيها
            patch.object(core, "sleep", self.clock),
            patch.object(core, "EDIT_GAP", 0),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        self._clear()
        await settings.set_enabled(CHAT, True, ADMIN)

    def _clear(self):
        core.cancel_all()
        for store in (core.ACTIVE, initiative._STATE, initiative._EVENT_END, activity.LAST_HUMAN, activity._COUNTS,
                      events._LAST_AUTO, events._LAST_KIND, pulse._LAST, debate._USED, guess._USED):
            store.clear()
        initiative._RUNNING.clear()
        settings.ENABLED.clear()

    async def asyncTearDown(self):
        core.cancel_all()
        await asyncio.gather(*list(core._BACKGROUND), *list(initiative._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        self._clear()

    async def finished(self, ev):
        await asyncio.wait_for(asyncio.gather(ev.task, return_exceptions=True), 2)
        await asyncio.gather(*list(core._BACKGROUND), return_exceptions=True)

    async def events_rows(self):
        return await sdb.all_rows("SELECT kind, started_by, participants, detail FROM social_events WHERE chat_id=?",
                                  (CHAT,))

    async def points(self):
        rows = await sdb.all_rows("SELECT user_id, points FROM social_event_points WHERE chat_id=?", (CHAT,))
        return dict(rows)


class DataTests(unittest.TestCase):
    def test_debates_are_many_and_unique(self):
        items = debate.statements()
        self.assertGreaterEqual(len(items), 40)
        self.assertEqual(len(items), len(set(items)))

    def test_celebrities_have_four_hints_and_aliases(self):
        people = guess.people()
        self.assertGreaterEqual(len(people), 30)
        self.assertEqual(len({p["name"] for p in people}), len(people))
        for person in people:
            self.assertEqual(len(person["hints"]), 4, person["name"])
            self.assertTrue(guess.matches(person["name"], person), person["name"])   # اسمه الكامل ينقبل
            # التلميحات ما تفضح الاسم إلا آخر وحدة ممكن
            for hint in person["hints"][:2]:
                self.assertFalse(guess.matches(hint, person) and len(hint.split()) <= 8, (person["name"], hint))

    def test_no_repeat_until_pool_runs_out(self):
        seen = [debate.pick(CHAT) for _ in range(20)]
        self.assertEqual(len(seen), len(set(seen)))
        debate._USED.clear()


class GuessMatchTests(unittest.TestCase):
    def test_spelling_variants_and_short_answers(self):
        bard = {"aliases": ["البردوني", "عبدالله البردوني"]}
        umm = {"aliases": ["ام كلثوم", "الست"]}
        self.assertTrue(guess.matches("بردوني", bard))
        self.assertTrue(guess.matches("البَرَدُّوني؟", bard))
        self.assertTrue(guess.matches("أم كلثوم", umm))
        self.assertTrue(guess.matches("هو صلاح!", SALAH))
        self.assertFalse(guess.matches("صلاحية الجوال خلصت", SALAH))
        self.assertFalse(guess.matches("والله ما ادري يمكن واحد ثاني غير صلاح يا جماعة الخير", SALAH))  # سالفة طويلة


class DebateTests(Base):
    async def test_vote_change_results_and_record(self):
        ev = await debate.start(CHAT, ADMIN, statement="الشاي أحسن من القهوة")
        self.assertIs(core.running(CHAT), ev)
        self.assertIn("الشاي أحسن من القهوة", self.bot.sent[0].text)
        self.assertIn("صوتك", debate.vote(ev, user(A, "علي"), "pro"))
        debate.vote(ev, user(B, "سارة"), "pro")
        debate.vote(ev, user(C, "منى"), "pro")
        self.assertIn("تغيّر", debate.vote(ev, user(C, "منى"), "con"))
        self.assertIn("محسوب", debate.vote(ev, user(C, "منى"), "con"))
        await asyncio.sleep(0.01)
        self.assertIn("مع · 2", str(self.bot.edits[-1].markup))       # العداد يتحدث
        self.assertEqual(await self.clock.step(), debate.SECONDS)
        await self.finished(ev)
        result = self.bot.texts()[-1]
        self.assertIn("الأغلبية مع", result)
        self.assertIn("علي، سارة", result)
        self.assertIn("منى", result)
        self.assertIsNone(core.running(CHAT))
        self.assertEqual((await self.events_rows())[0][:3], ("debate", ADMIN, 3))
        self.assertIn(CHAT, initiative._EVENT_END)                     # نايا تنتظر بعد الفعالية

    async def test_nobody_voted(self):
        ev = await debate.start(CHAT, ADMIN)
        await self.clock.step()
        await self.finished(ev)
        self.assertIn("محد صوّت", self.bot.texts()[-1])

    async def test_card_fails_no_event(self):
        with patch.object(service, "BOT", None):
            self.assertIsNone(await debate.start(CHAT, ADMIN))
        self.assertIsNone(core.running(CHAT))


class GuessTests(Base):
    async def test_points_depend_on_hint(self):
        ev = await guess.start(CHAT, ADMIN, person=SALAH)
        self.assertIn("h1", self.bot.sent[0].text)
        await self.clock.step()                                        # التلميح الثاني
        self.assertIn("h2", self.bot.texts()[-1])
        self.assertTrue(await guess.answer(ev, tg_msg("صلاح", A)))
        self.assertFalse(await guess.answer(ev, tg_msg("صلاح", B)))     # الثاني متأخر
        await self.finished(ev)
        self.assertIn("+3", self.bot.texts()[-1])
        self.assertEqual(await self.points(), {A: 3})
        self.assertIsNone(core.running(CHAT))

    async def test_nobody_knows_reveals_name(self):
        ev = await guess.start(CHAT, ADMIN, person=SALAH)
        for _ in range(4):
            await self.clock.step()
        await self.finished(ev)
        self.assertIn("محمد صلاح", self.bot.texts()[-1])
        self.assertEqual([t for t in self.bot.texts() if "التلميح" in t][-1].count("4/4"), 1)
        self.assertEqual(await self.points(), {})


class JokesTests(Base):
    async def test_filters_bullying(self):
        self.assertIn("سب", jokes.problem(tg_msg("انت يا حمار نكتتك بايخة", A)))
        self.assertIn("منشن", jokes.problem(tg_msg("نكتة عن @someone الخبل", A)))
        self.assertIn("منشن", jokes.problem(tg_msg("شوفوا ذي النكتة", A, entities=[MessageEntity(type="url", offset=0, length=3)])))
        self.assertIn("سب", jokes.problem(tg_msg("يا سمين نكتتك أثقل منك", A)))
        self.assertIn("قصيرة", jokes.problem(tg_msg("ههه", A)))
        self.assertEqual(jokes.problem(tg_msg("نكتة بايخة بس اسمعوها: الدب دخل المطعم", A)), "")
        self.assertEqual(jokes.problem(tg_msg("مرة واحد صنعاني راح يشتري قات لقى المقوات مسكر", A)), "")

    async def test_collect_vote_crown(self):
        ev = await jokes.start(CHAT, ADMIN)
        card = ev.card_id
        await jokes.submit(ev, tg_msg("نكتة أولى طويلة شوية عن القات", A, reply_to_id=card))
        await jokes.submit(ev, tg_msg("نكتة ثانية عن العزومة اليمنية", A, reply_to_id=card))   # وحدة بس
        self.assertIn("وحدة بس", self.bot.texts()[-1])
        await jokes.submit(ev, tg_msg("يا غبي هذي نكتة عنك", B, reply_to_id=card))
        self.assertIn("ما تنقبل", self.bot.texts()[-1])
        await jokes.submit(ev, tg_msg("نكتة سارة عن الشاي بالحليب والكعك", B, reply_to_id=card))
        self.assertEqual(len(ev.data["entries"]), 2)
        await self.clock.step()                                        # خلص الاستقبال ← التصويت
        self.assertEqual(ev.stage, "vote")
        self.assertNotEqual(ev.card_id, card)
        self.assertIn("ما تصوّت لنكتتك", jokes.vote(ev, user(A), 0))
        self.assertIn("✅", jokes.vote(ev, user(A), 1))
        jokes.vote(ev, user(C), 1)
        await self.clock.step()
        await self.finished(ev)
        self.assertIn("ملك الضحك: سارة", self.bot.texts()[-1])
        self.assertEqual(await self.points(), {A: 1, B: 5})

    async def test_too_few_entries(self):
        ev = await jokes.start(CHAT, ADMIN)
        await self.clock.step()
        await self.finished(ev)
        self.assertIn("أقل من اثنين", self.bot.texts()[-1])


class TeamsTests(Base):
    async def test_balanced_join_answers_and_winner(self):
        ev = await teams.start(CHAT, ADMIN)
        for uid in (A, B, C):
            teams.join(ev, user(uid))
        self.assertIn("أنت بفريق", teams.join(ev, user(A)))
        sides = [p["team"] for p in ev.data["players"].values()]
        self.assertEqual(sorted(sides), ["blue", "red", "red"])
        await self.clock.step()                                        # خلص الانضمام ← سؤال 1
        self.assertEqual(ev.stage, "play")
        q = ev.data["q"]
        wrong = (q["correct"] + 1) % 4
        self.assertEqual(await teams.answer(ev, user(B), 1, wrong), "غلط ❌")
        self.assertIn("غلط", await teams.answer(ev, user(B), 1, q["correct"]))      # مقفول
        self.assertIn("مو لاعب", await teams.answer(ev, user(99), 1, q["correct"]))
        self.assertIn("صح", await teams.answer(ev, user(A), 1, q["correct"]))
        self.assertIn("انتهى", await teams.answer(ev, user(C), 1, q["correct"]))
        for _ in range(teams.ROUNDS * 2):
            await self.clock.step()
        await self.finished(ev)
        self.assertIn("فاز فريق 🔴 الأحمر", self.bot.texts()[-1])
        self.assertIn("نجم المباراة", self.bot.texts()[-1])
        self.assertEqual(await self.points(), {A: 5, C: 3})

    async def test_needs_two_teams(self):
        ev = await teams.start(CHAT, ADMIN)
        teams.join(ev, user(A))
        await self.clock.step()
        await self.finished(ev)
        self.assertIn("ما اكتمل العدد", self.bot.texts()[-1])


class WhoisTests(Base):
    async def test_roll_call(self):
        ev = await whois.start(CHAT, ADMIN)
        self.assertEqual(whois.here(ev, user(A, "علي")), "حياك 🙋")
        self.assertIn("من قبل", whois.here(ev, user(A, "علي")))
        whois.here(ev, user(B, "سارة"))
        await asyncio.sleep(0.01)
        self.assertIn("سارة", self.bot.edits[-1].text)
        await self.clock.step()
        await self.finished(ev)
        self.assertEqual((await self.events_rows())[0][:3], ("whois", ADMIN, 2))


class PulseTests(Base):
    async def test_numbers_and_tip(self):
        now = datetime(2026, 12, 1, 17, 30, tzinfo=UTC).timestamp()
        hour = int(now // 3600)
        activity._COUNTS[(CHAT, hour)] = [30, 6, 1]
        activity._COUNTS[(CHAT, hour - 30)] = [20, 0, 0]
        activity.LAST_HUMAN[CHAT] = now - 600
        data = await pulse.stats(CHAT, now)
        self.assertEqual((data["messages"], data["replies"], data["joins"], data["before"]), (30, 6, 1, 20))
        text = pulse.render(data)
        self.assertIn("↑ 50%", text)
        self.assertIn("قبل 10 دقيقة", text)
        self.assertIn("8م", text)                                       # 17 UTC = 8 مساءً يمن
        self.assertTrue(pulse.allowed(CHAT, 1000))
        self.assertFalse(pulse.allowed(CHAT, 1030))


class InitiativeTests(Base):
    def decide(self, now):
        group = settings.GroupSettings(CHAT, True, "medium")
        with patch.object(service, "READY", True):
            return initiative.decide(CHAT, group, now, ai_left=400, ai_limit=400,
                                     rng=SimpleNamespace(uniform=lambda a, b: b))

    async def test_no_topic_during_event_and_wait_after(self):
        now = 10_000_000.0
        activity.LAST_HUMAN[CHAT] = now - 3600
        ev = await whois.start(CHAT, ADMIN)
        self.assertEqual(self.decide(now), "event")
        core.cancel(CHAT)
        await asyncio.gather(ev.task, return_exceptions=True)
        initiative.note_event_end(CHAT, now)
        self.assertEqual(self.decide(now + 60), "waiting")
        self.assertEqual(self.decide(now + 10 * 60), "go")

    async def test_dead_group_gets_an_event_instead_of_topic(self):
        st = initiative.state(CHAT)
        st.unanswered, st.open_id = 1, 5                               # سالفتين ورا بعض محد رد
        activity.LAST_HUMAN[CHAT] = 1.0
        with patch.object(service, "READY", True), \
                patch.object(initiative, "run", new=AsyncMock()) as topic_run, \
                patch.object(core, "comment"):
            self.assertEqual(await initiative.tick(), 1)
            await asyncio.gather(*list(initiative._BACKGROUND), return_exceptions=True)
            topic_run.assert_not_called()
            self.assertIsNotNone(core.running(CHAT))
            self.assertEqual(core.running(CHAT).started_by, 0)
            self.assertIn(core.running(CHAT).kind, events.AUTO_KINDS)
            self.assertEqual((st.unanswered, st.open_id), (0, 0))
        core.cancel(CHAT)
        # بعدها بساعة: القروب لسا ميت بس ما صار ساعتين ← سالفة عادية
        self.assertFalse(await events.auto_due(CHAT, 3))

    async def test_auto_kind_never_twice_in_a_row(self):
        events._LAST_KIND[CHAT] = debate.KIND
        for _ in range(10):
            self.assertNotEqual(events.auto_kind(CHAT), debate.KIND)

    async def test_disable_cancels_event(self):
        await whois.start(CHAT, ADMIN)
        with patch.object(control, "_spawn", side_effect=lambda coro: coro.close()):
            await control.disable(CHAT, ADMIN)
        self.assertIsNone(core.running(CHAT))


class RouterTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        ev_router.router._parent_router = None
        self.after = Router(name="zeena_rest")
        self.reached, self.replies, self.answers = [], [], []

        @self.after.message()
        async def rest(message: Message):
            self.reached.append(message.text)

        self.dp = Dispatcher()
        self.dp.include_router(ev_router.router)
        self.dp.include_router(self.after)
        self.tg = Bot(TOKEN)
        self.update_id = 0

    async def asyncTearDown(self):
        await self.tg.session.close()
        ev_router.router._parent_router = None
        await super().asyncTearDown()

    def message(self, text, uid, reply_to_id=None):
        reply = None
        if reply_to_id:
            reply = Message(message_id=reply_to_id, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                            from_user=User(id=777, is_bot=True, first_name="زينا"), text="x")
        return Message(message_id=500 + self.update_id, date=datetime.now(UTC),
                       chat=Chat(id=CHAT, type="supergroup", title="g"),
                       from_user=User(id=uid, is_bot=False, first_name=f"u{uid}"), text=text, reply_to_message=reply)

    async def feed(self, *, message=None, callback=None):
        self.update_id += 1

        async def reply(_msg, text, **kwargs):
            self.replies.append(text)

        async def answer(_cb, text=None, **kwargs):
            self.answers.append(text)

        async def can_start(_bot, _chat, user_id):
            return user_id == ADMIN

        with patch.object(Message, "reply", reply), patch.object(CallbackQuery, "answer", answer), \
                patch.object(core, "can_start", new=can_start), patch.object(core, "comment"):
            await self.dp.feed_update(self.tg, Update(update_id=self.update_id, message=message, callback_query=callback))
        await asyncio.sleep(0.01)

    def callback(self, data, uid, message_id):
        msg = Message(message_id=message_id, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                      from_user=User(id=777, is_bot=True, first_name="زينا"), text="card")
        return CallbackQuery(id=str(self.update_id), from_user=User(id=uid, is_bot=False, first_name=f"u{uid}"),
                             chat_instance="x", data=data, message=msg)

    async def test_commands_permissions_and_passthrough(self):
        await self.feed(message=self.message("مع او ضد", A))
        self.assertIn("الأدمن", self.replies[-1])
        self.assertIsNone(core.running(CHAT))
        await self.feed(message=self.message(".خمن المشهور", ADMIN))     # زينا يضيف نقطة لأن «خمن» أمر عنده
        self.assertEqual(core.running(CHAT).kind, "guess")
        await self.feed(message=self.message("مع أو ضد؟", ADMIN))
        self.assertIn("فيه فعالية شغالة", self.replies[-1])
        await self.feed(message=self.message("إنهاء الفعالية", ADMIN))
        self.assertIsNone(core.running(CHAT))
        self.assertIn("تم إنهاء", self.replies[-1])
        for text in ("خمن", "من معنا الليلة يلعب", "فعاليات القروب حلوة", "نبض"):
            await self.feed(message=self.message(text, A))
        self.assertEqual(self.reached, ["خمن", "من معنا الليلة يلعب", "فعاليات القروب حلوة", "نبض"])

    async def test_ignored_when_naya_disabled(self):
        settings.ENABLED.discard(CHAT)
        await self.feed(message=self.message("ملك الضحك", ADMIN))
        await self.feed(message=self.message("فعاليات", ADMIN))
        self.assertEqual(self.reached, ["ملك الضحك", "فعاليات"])
        self.assertEqual(self.replies, [])

    async def test_menu_and_buttons(self):
        await self.feed(message=self.message("فعاليات", A))
        self.assertIn("فعاليات القروب", self.replies[-1])
        await self.feed(callback=self.callback("nev:go:debate", A, 1))
        self.assertIn("الأدمن", self.answers[-1])
        await self.feed(callback=self.callback("nev:go:debate", ADMIN, 1))
        ev = core.running(CHAT)
        self.assertEqual(ev.kind, "debate")
        await self.feed(callback=self.callback("nev:deb:con", B, ev.card_id))
        self.assertIn("ضد", self.answers[-1])
        self.assertEqual(ev.data["votes"], {B: "con"})
        await self.feed(callback=self.callback("nev:deb:pro", C, 12345))   # بطاقة قديمة
        self.assertIn("خلصت", self.answers[-1])
        await self.feed(callback=self.callback("nev:pulse", A, 1))
        self.assertIn("نبض القروب", self.bot.texts()[-1])

    async def test_guess_answer_is_caught_and_still_reaches_zeena(self):
        ev = await guess.start(CHAT, ADMIN, person=SALAH)
        await self.feed(message=self.message("صلاحيات المشرفين", A))
        await self.feed(message=self.message("صلاح", B))
        await asyncio.gather(*list(core._BACKGROUND), return_exceptions=True)
        self.assertEqual(ev.stage, "won")
        self.assertIn("✅ صح", self.bot.texts()[-1])
        self.assertEqual(self.reached, ["صلاحيات المشرفين", "صلاح"])   # الحماية والإحصائيات تكمل

    async def test_joke_reply_is_collected_and_still_reaches_zeena(self):
        ev = await jokes.start(CHAT, ADMIN)
        await self.feed(message=self.message("نكتة حلوة عن الزحمة في باب اليمن", A, reply_to_id=ev.card_id))
        await self.feed(message=self.message("نكتة بدون رد على البطاقة", B))
        await asyncio.gather(*[t for t in core._BACKGROUND if t is not ev.task], return_exceptions=True)
        self.assertEqual([e["user_id"] for e in ev.data["entries"]], [A])
        self.assertEqual(len(self.reached), 2)


class NayaCommentTests(Base):
    async def test_comment_only_when_ready_and_ai_ok(self):
        self.assertFalse(await core.naya_says(CHAT, "x"))              # حسابها مو شغال
        with patch.object(service, "READY", True), \
                patch("zina.social.ai.chat", new=AsyncMock(return_value="يلا وريني مين الذيب فيكم 🌚")), \
                patch.object(service, "send", new=AsyncMock(return_value=9)) as send, \
                patch.object(service, "typing", new=AsyncMock()):
            self.assertTrue(await core.naya_says(CHAT, "x", reply_to=4))
        self.assertEqual(send.call_args.kwargs["reply_to"], 4)


if __name__ == "__main__":
    unittest.main()
