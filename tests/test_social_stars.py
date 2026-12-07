"""نايا المرحلة 5: نجوم القروب 🏆 (على التفاعل مو كثرة الرسائل) + تقرير صاحب القروب 📊."""
import asyncio
import itertools
import os
import tempfile
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher, Router
from aiogram.types import Chat, Message, Update, User

import zina.db as zina_db
from zina.social import activity, initiative, report, service, settings, stars, stars_commands
from zina.social import db as sdb
from zina.social.events import core

CHAT = -100444
OWNER, A, B, C, D, NEW = 1, 11, 12, 13, 14, 50
NAYA = 7000
NAMES = {OWNER: "مالك", A: "علي", B: "سارة", C: "منى", D: "خالد", NEW: "جديد", NAYA: "نايا"}
TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
# الثلاثاء 2026-12-01 الساعة 8 المغرب بتوقيت اليمن
NOW = datetime(2026, 12, 1, 17, 0, tzinfo=UTC).timestamp()
DAY = 86400


def person(uid, is_bot=False):
    return SimpleNamespace(id=uid, is_bot=is_bot, first_name=NAMES.get(uid, "عضو"), last_name=None, username=None)


def msg(uid, text="هلا", reply_to=None, joins=None, chat_id=CHAT, reply_bot=False):
    reply = SimpleNamespace(from_user=person(reply_to, reply_bot)) if reply_to is not None else None
    return SimpleNamespace(chat=SimpleNamespace(id=chat_id, type="supergroup"), from_user=person(uid), text=text,
                           caption=None, reply_to_message=reply, new_chat_members=joins)


class FakeBot:
    def __init__(self):
        self.ids = itertools.count(100)
        self.sent = []
        self.blocked = set()

    async def send_message(self, chat_id, text, **_):
        if chat_id in self.blocked:
            raise RuntimeError("Forbidden: bot can't initiate conversation with a user")
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=next(self.ids))

    async def edit_message_text(self, *a, **k):
        return None

    async def get_chat(self, chat_id):
        return SimpleNamespace(title="قروب الشباب")

    def to(self, chat_id):
        return [t for c, t in self.sent if c == chat_id]


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bot = FakeBot()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"), "SOCIAL_TZ_OFFSET": "",
                                    "SOCIAL_HUMAN_DELAY": "0", "SOCIAL_INITIATIVES": ""}),
            patch.object(service, "BOT", self.bot),
            patch.object(service, "READY", False),
            patch.object(core, "comment"),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        self._clear()
        await settings.set_enabled(CHAT, True, OWNER)

    def _clear(self):
        for store in (stars._DAYS, stars._NAMES, stars._CAPS, stars._NEWCOMERS, report._LAST, stars_commands._LAST,
                      initiative._STATE, activity._COUNTS, activity.LAST_HUMAN):
            store.clear()
        stars._WELCOMED.clear()
        settings.ENABLED.clear()

    async def asyncTearDown(self):
        await asyncio.gather(*list(core._BACKGROUND), *list(initiative._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        self._clear()

    def today(self, now=NOW):
        return stars.local_day(now)

    def ram_stars(self, uid, now=NOW):
        return stars._DAYS.get((CHAT, uid, self.today(now)), [0, 0, 0])[2]

    async def balance(self, uid):
        async with zina_db._connect() as conn:
            cur = await conn.execute("SELECT points FROM points WHERE chat_id=0 AND user_id=?", (uid,))
            row = await cur.fetchone()
        return int(row[0]) if row else 0


class TimeTests(unittest.TestCase):
    def test_week_starts_saturday_and_month_bounds(self):
        with patch.dict(os.environ, {"SOCIAL_TZ_OFFSET": ""}):
            day = stars.local_day(NOW)
            self.assertEqual(str(stars.day_date(day)), "2026-12-01")
            self.assertEqual(str(stars.day_date(stars.week_start(day))), "2026-11-28")      # سبت
            self.assertEqual(stars.week_start(stars.week_start(day)), stars.week_start(day))
            first, nxt = stars.month_bounds(day)
            self.assertEqual((str(stars.day_date(first)), str(stars.day_date(nxt))), ("2026-12-01", "2027-01-01"))
            self.assertEqual(stars.period_key("week", stars.week_start(day)), "W2026-11-28")
            self.assertEqual(stars.period_key("month", first), "M2026-12")
            # منتصف الليل بتوقيت اليمن (21:00 UTC) = يوم جديد
            self.assertEqual(stars.local_day(datetime(2026, 12, 1, 21, 0, tzinfo=UTC).timestamp()), day + 1)

    def test_due_periods(self):
        with patch.dict(os.environ, {"SOCIAL_TZ_OFFSET": ""}):
            sat_9am = datetime(2026, 12, 5, 6, 0, tzinfo=UTC).timestamp()
            sat_10am = datetime(2026, 12, 5, 7, 0, tzinfo=UTC).timestamp()
            self.assertNotIn("week", [k for k, *_ in stars.due_periods(sat_9am)])
            due = {k: (s, e) for k, s, e in stars.due_periods(sat_10am)}
            self.assertEqual(str(stars.day_date(due["week"][0])), "2026-11-28")
            self.assertEqual(str(stars.day_date(due["month"][0])), "2026-11-01")
            dec1_9am = datetime(2026, 12, 1, 6, 0, tzinfo=UTC).timestamp()
            self.assertNotIn("month", [k for k, *_ in stars.due_periods(dec1_9am)])
            self.assertIn("week", [k for k, *_ in stars.due_periods(dec1_9am)])           # الثلاثاء: أسبوع 21–28 خلص


class ObserveTests(Base):
    def test_plain_messages_give_no_stars(self):
        for _ in range(50):
            stars.observe(msg(A, "رسالة عادية"), naya_id=NAYA, now=NOW)
        self.assertEqual(stars._DAYS[(CHAT, A, self.today())], [50, 0, 0])

    def test_replies_to_members_with_caps(self):
        for _ in range(5):
            stars.observe(msg(A, "صح كلامك", reply_to=B), naya_id=NAYA, now=NOW)
        self.assertEqual(self.ram_stars(A), 3)                  # نفس الشخص: 3 بس
        for target in (C, D, OWNER, 20, 21, 22, 23, 24):
            stars.observe(msg(A, "هههه", reply_to=target), naya_id=NAYA, now=NOW)
        self.assertEqual(self.ram_stars(A), 10)                 # الحد اليومي
        stars.observe(msg(A, "بكرة", reply_to=25), naya_id=NAYA, now=NOW + DAY)
        self.assertEqual(self.ram_stars(A, NOW + DAY), 1)       # يوم جديد

    def test_no_stars_for_self_bots_naya_commands_or_disabled(self):
        stars.observe(msg(A, "انا", reply_to=A), naya_id=NAYA, now=NOW)
        stars.observe(msg(A, "زينا", reply_to=999, reply_bot=True), naya_id=NAYA, now=NOW)
        stars.observe(msg(A, "نايا", reply_to=NAYA), naya_id=NAYA, now=NOW)
        stars.observe(msg(A, "كتم", reply_to=B), naya_id=NAYA, now=NOW)
        stars.observe(msg(A, "رفع مميز", reply_to=C), naya_id=NAYA, now=NOW)
        stars.observe(msg(NAYA, "هلا", reply_to=B), naya_id=NAYA, now=NOW)
        stars.observe(msg(A, "هلا", reply_to=B, chat_id=-1), naya_id=NAYA, now=NOW)
        self.assertEqual(stars._DAYS[(CHAT, A, self.today())], [5, 2, 0])
        self.assertNotIn((CHAT, NAYA, self.today()), stars._DAYS)

    def test_welcoming_newcomers(self):
        stars.observe(msg(OWNER, joins=[person(NEW), person(888, is_bot=True)]), naya_id=NAYA, now=NOW)
        stars.observe(msg(A, "حياك الله", reply_to=NEW), naya_id=NAYA, now=NOW + 60)
        stars.observe(msg(A, "نورت", reply_to=NEW), naya_id=NAYA, now=NOW + 120)   # الثانية رد عادي
        self.assertEqual(self.ram_stars(A), 3)
        stars.observe(msg(B, "هلا", reply_to=NEW), naya_id=NAYA, now=NOW + 2 * DAY)  # فات يوم ← عادي
        self.assertEqual(self.ram_stars(B, NOW + 2 * DAY), 1)

    def test_first_reply_to_naya_topic_sparks(self):
        st = initiative.state(CHAT)
        for i in range(4):
            st.open_id = 10 + i
            with patch.object(initiative, "_spawn", side_effect=lambda coro: coro.close()):
                initiative.note_human(msg(A, "انا معك"), now=NOW)
        self.assertEqual(self.ram_stars(A), 6)                  # 3 مرات بس باليوم
        st.open_id = 20
        with patch.object(initiative, "_spawn", side_effect=lambda coro: coro.close()):
            initiative.note_human(msg(B, "ايدي"), now=NOW)       # أمر ← ما ياخذ
        self.assertEqual(self.ram_stars(B), 0)


class BoardTests(Base):
    async def seed(self):
        for _ in range(3):
            stars.observe(msg(A, "اي", reply_to=B), naya_id=NAYA, now=NOW)
            stars.observe(msg(A, "اي", reply_to=C), naya_id=NAYA, now=NOW)
        stars.observe(msg(B, "طيب", reply_to=A), naya_id=NAYA, now=NOW)
        await stars.flush()
        stars.observe(msg(C, "صح", reply_to=A), naya_id=NAYA, now=NOW)          # لسا بالرام
        await sdb.execute("INSERT INTO social_event_points(event_id, chat_id, user_id, points, reason, at) "
                          "VALUES(1,?,?,?,?,?)", (CHAT, B, 9, "guess", int(NOW)))

    async def test_totals_mix_db_ram_and_events(self):
        await self.seed()
        start, end = stars.period_range("week", self.today())
        self.assertEqual([(u, s) for u, s, _ in await stars.totals(CHAT, start, end)], [(B, 10), (A, 6), (C, 1)])
        names = {u: n for u, _s, n in await stars.totals(CHAT, start, end)}
        self.assertEqual(names[B], "سارة")

    async def test_board_and_mine(self):
        await self.seed()
        with patch("time.time", return_value=NOW):
            text = await stars.board_text(CHAT, "week", NOW)
            self.assertLess(text.index("سارة"), text.index("علي"))
            self.assertIn("🥇 سارة — 10 ⭐", text)
            self.assertIn("مو من كثرة الرسائل", text)
            self.assertIn("باقي 3 يوم", text)
            await sdb.execute("INSERT INTO social_badges(chat_id, user_id, badge, period, rank, stars, at) "
                              "VALUES(?,?,?,?,?,?,?)", (CHAT, A, stars.WEEK_BADGES[0], "W2026-11-21", 1, 20, 1))
            mine = await stars.mine_text(CHAT, person(A), NOW)
        self.assertIn("الأسبوع: 6 ⭐ (المركز 2 من 3)", mine)
        self.assertIn("🥇 نجم الأسبوع", mine)
        empty = await stars.board_text(-5, "month", NOW)
        self.assertIn("لسا محد", empty)


class AwardTests(Base):
    async def test_award_once_with_badges_and_bank_points(self):
        last_week = stars.week_start(self.today()) - 7
        then = stars.day_epoch(last_week) + 3600 * 12
        for target in (B, C, D, 20, 21, 22):
            stars.observe(msg(A, "اي", reply_to=target), naya_id=NAYA, now=then)
        for target in (A, C, D, 20, 21):
            stars.observe(msg(B, "اي", reply_to=target), naya_id=NAYA, now=then)
        stars.observe(msg(C, "اي", reply_to=A), naya_id=NAYA, now=then)          # نجمة وحدة (أقل من الحد)
        await stars.flush()
        winners = await stars.award(CHAT, "week", last_week, last_week + 7)
        self.assertEqual([(u, s) for u, s, _ in winners], [(A, 6), (B, 5)])
        self.assertEqual((await self.balance(A), await self.balance(B), await self.balance(C)), (100, 60, 0))
        self.assertIn("🥇 نجم الأسبوع: <b>علي</b>", self.bot.to(CHAT)[-1])
        self.assertEqual(await stars.award(CHAT, "week", last_week, last_week + 7), [])      # ما يتكرر
        self.assertEqual(await self.balance(A), 100)
        self.assertEqual(len(self.bot.to(CHAT)), 1)
        badges = await sdb.all_rows("SELECT user_id, badge FROM social_badges WHERE chat_id=? ORDER BY rank", (CHAT,))
        self.assertEqual(badges, [(A, "🥇 نجم الأسبوع"), (B, "🥈 وصيف الأسبوع")])

    async def test_bank_failure_retries_without_double_pay(self):
        last_week = stars.week_start(self.today()) - 7
        then = stars.day_epoch(last_week) + 3600
        for target in (B, C, D, 20, 21):
            stars.observe(msg(A, "اي", reply_to=target), naya_id=NAYA, now=then)
        await stars.flush()
        from zina import bank

        real = bank.apply_points
        with patch.object(bank, "apply_points", new=AsyncMock(side_effect=RuntimeError("locked"))):
            with self.assertRaises(RuntimeError):
                await stars.award(CHAT, "week", last_week, last_week + 7)
        self.assertFalse(await stars.done(CHAT, stars.period_key("week", last_week)))
        with patch.object(bank, "apply_points", new=real):
            await stars.award(CHAT, "week", last_week, last_week + 7)
        self.assertEqual(await self.balance(A), 100)

    async def test_quiet_period_marked_without_announcement(self):
        last_week = stars.week_start(self.today()) - 7
        self.assertEqual(await stars.award(CHAT, "week", last_week, last_week + 7), [])
        self.assertTrue(await stars.done(CHAT, stars.period_key("week", last_week)))
        self.assertEqual(self.bot.sent, [])

    async def test_tick_runs_for_enabled_groups(self):
        with patch.object(stars, "award", new=AsyncMock(return_value=[(A, 9, "علي")])) as award, \
                patch.object(report, "weekly_tick", new=AsyncMock(return_value=0)) as weekly:
            self.assertEqual(await stars.tick(NOW), 2)          # 1 ديسمبر 8 المغرب: أسبوع 21–28 نوفمبر وشهر نوفمبر خلصوا
        self.assertEqual(sorted(c.args[1] for c in award.call_args_list), ["month", "week"])
        weekly.assert_awaited_once()


class ReportTests(Base):
    async def test_collect_compare_and_no_private_text(self):
        hour = int(NOW // 3600)
        await sdb.executemany("INSERT INTO social_activity(chat_id, hour, messages, speakers, replies, joins) "
                              "VALUES(?,?,?,?,?,?)", [(CHAT, hour - 2, 100, 5, 30, 2), (CHAT, hour - 24 * 8, 50, 3, 5, 0)])
        stars.observe(msg(A, "رقمي 777123456 لا تقولوا لأحد", reply_to=B), naya_id=NAYA, now=NOW - 3600)
        stars.observe(msg(B, "تمام", reply_to=A), naya_id=NAYA, now=NOW - 3600)
        await sdb.execute("INSERT INTO social_initiatives(chat_id, topic, category, answered, at) VALUES(?,?,?,?,?)",
                          (CHAT, "t1", "fun", 1, int(NOW - 7200)))
        text = await report.build(CHAT, NOW - 7 * DAY, NOW, "آخر 7 أيام")
        self.assertIn("قروب الشباب", text)
        self.assertIn("💬 الرسائل: 100 (↑ 100%)", text)
        self.assertIn("ردود الأعضاء على بعض: 30 (↑ 500%)", text)
        self.assertIn("أعضاء تكلموا: 2 (جديد)", text)
        self.assertIn("سوالف نايا: 1 (رد عليها الأعضاء: 1)", text)
        self.assertIn("أنشط ساعة: 6م", text)
        self.assertIn("علي (1⭐)", text)
        self.assertNotIn("777123456", text)
        self.assertNotIn(str(A), text.replace("100", ""))

    async def test_weekly_tick_sends_once_to_subscribers(self):
        await report.subscribe(CHAT, OWNER)
        await report.subscribe(CHAT, B)
        self.bot.blocked.add(B)
        self.assertEqual(await report.weekly_tick(CHAT, NOW), 1)
        self.assertIn("تقرير نايا", self.bot.to(OWNER)[-1])
        self.assertEqual(await report.weekly_tick(CHAT, NOW), 0)
        self.assertEqual(len(self.bot.to(OWNER)), 1)
        self.assertTrue(await report.unsubscribe(CHAT, OWNER))
        self.assertFalse(await report.is_subscribed(CHAT, OWNER))

    def test_tips(self):
        base = dict(messages=500, replies=200, topics=4, answered=3, events=2)
        self.assertIn("هادي", report.tip({**base, "messages": 5}))
        self.assertIn("مع أو ضد", report.tip({**base, "replies": 10}))
        self.assertIn("فريق ضد فريق", report.tip({**base, "answered": 0}))
        self.assertIn("فعاليات", report.tip({**base, "events": 0}))


class RouterTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        stars_commands.router._parent_router = None
        self.after = Router(name="zeena_rest")
        self.reached, self.replies = [], []

        @self.after.message()
        async def rest(message: Message):
            self.reached.append(message.text)

        self.dp = Dispatcher()
        self.dp.include_router(stars_commands.router)
        self.dp.include_router(self.after)
        self.tg = Bot(TOKEN)
        self.update_id = 0

    async def asyncTearDown(self):
        await self.tg.session.close()
        stars_commands.router._parent_router = None
        await super().asyncTearDown()

    async def feed(self, text, uid):
        self.update_id += 1
        message = Message(message_id=self.update_id, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup", title="g"),
                          from_user=User(id=uid, is_bot=False, first_name=NAMES.get(uid, "u")), text=text)

        async def reply(_msg, text, **kwargs):
            self.replies.append(text)

        async def can_control(_bot, _chat, user_id):
            return user_id == OWNER

        async def me(_bot):
            return SimpleNamespace(username="z3_3nbot")

        with patch.object(Message, "reply", reply), patch("zina.social.control.can_control", new=can_control), \
                patch.object(Bot, "me", me):
            await self.dp.feed_update(self.tg, Update(update_id=self.update_id, message=message))

    async def test_public_boards_and_mine(self):
        await self.feed("نجوم القروب", A)
        self.assertIn("نجوم القروب — الأسبوع", self.replies[-1])
        await self.feed("نجوم القروب", B)                       # تبريد 30 ثانية
        self.assertEqual(len(self.replies), 1)
        await self.feed("نجوم الشهر", B)
        self.assertIn("الشهر", self.replies[-1])
        await self.feed("نجومي", C)
        self.assertIn("نجومك يا منى", self.replies[-1])
        await self.feed("نجوم القروب حلوة", A)
        self.assertEqual(self.reached, ["نجوم القروب حلوة"])

    async def test_report_opt_in_private_only(self):
        await self.feed("تفعيل تقرير نايا", A)
        self.assertIn("لصاحب القروب", self.replies[-1])
        self.bot.blocked.add(OWNER)
        await self.feed("تفعيل تقرير نايا", OWNER)
        self.assertIn("Start", self.replies[-1])
        self.assertIn("t.me/z3_3nbot", self.replies[-1])
        self.assertFalse(await report.is_subscribed(CHAT, OWNER))
        self.bot.blocked.clear()
        await self.feed("تفعيل تقرير نايا", OWNER)
        self.assertIn("✅ تم", self.replies[-1])
        self.assertTrue(await report.is_subscribed(CHAT, OWNER))
        await self.feed("تقرير نايا", OWNER)
        self.assertIn("بالخاص", self.replies[-1])
        self.assertIn("📊 <b>تقرير نايا", self.bot.to(OWNER)[-1])
        await self.feed("تقرير نايا", OWNER)
        self.assertIn("10 دقايق", self.replies[-1])
        await self.feed("تعطيل تقرير نايا", OWNER)
        self.assertIn("تم إيقاف", self.replies[-1])
        self.assertEqual([t for c, t in self.bot.sent if c == CHAT], [])       # ولا شي بالقروب نفسه

    async def test_ignored_when_naya_disabled(self):
        settings.ENABLED.discard(CHAT)
        await self.feed("نجومي", A)
        await self.feed("تقرير نايا", OWNER)
        self.assertEqual(self.reached, ["نجومي", "تقرير نايا"])


class CommandClashTests(unittest.TestCase):
    def test_new_commands_do_not_clash_with_zeena(self):
        from zina.command_locks import KNOWN_COMMANDS
        from zina.social.commands import SOCIAL_COMMANDS
        from zina.social.events.router import EVENT_COMMANDS

        mine = set(stars_commands.STARS_COMMANDS)
        self.assertFalse(mine & set(KNOWN_COMMANDS))
        self.assertFalse(mine & set(SOCIAL_COMMANDS))
        self.assertFalse(mine & set(EVENT_COMMANDS))


if __name__ == "__main__":
    unittest.main()
