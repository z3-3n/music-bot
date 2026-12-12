"""نايا تشغّل القروب النايم: لو سكت دقيقتين تفتح سالفة، ولو ما أحد رد تكرر — طول اليوم.

ولو يسولفون 3 أو أقل، كل دقيقتين تنادي بالمنشن ناس تعرفهم وساكتين."""
import asyncio
import os
import random
import tempfile
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import zina.db as zina_db
from zina.ai_pool import AIUnavailable
from zina.social import activity, ai, context, db as sdb, initiative, panel, service, settings

CHAT = -100555
# 17:00 UTC = 8 مساءً بتوقيت اليمن (من الأوقات الافتراضية)
NOW = datetime(2026, 12, 1, 17, 0, tzinfo=UTC).timestamp()


def _group(level="medium"):
    return settings.GroupSettings(CHAT, True, level)


def _msg(user_id=11, chat_id=CHAT, is_bot=False):
    return SimpleNamespace(chat=SimpleNamespace(id=chat_id, type="supergroup"),
                           from_user=SimpleNamespace(id=user_id, is_bot=is_bot, first_name="علي"),
                           text="هلا", new_chat_members=None, reply_to_message=None)


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_file = os.path.join(self.tmp, "s.sqlite3")
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": self.db_file, "SOCIAL_HUMAN_DELAY": "0",
                                    "SOCIAL_TZ_OFFSET": "", "SOCIAL_INITIATIVES": ""}),
            patch.object(service, "READY", True),
            patch.object(service, "send", new=AsyncMock(return_value=77)),
            patch.object(service, "typing", new=AsyncMock()),
        ]
        for p in self.patches:
            p.start()
        self.send = service.send
        await zina_db.init_db()
        self._clear()
        settings.ENABLED.add(CHAT)
        await settings.set_enabled(CHAT, True, 1)

    def _clear(self):
        for store in (initiative._STATE, activity.LAST_HUMAN, activity._HOURS_CACHE, activity._COUNTS,
                      activity._SPEAKERS, activity._RECENT, context._BUFFERS, initiative._CALLED):
            store.clear()
        initiative._RUNNING.clear()
        settings.ENABLED.clear()

    async def asyncTearDown(self):
        await asyncio.gather(*list(initiative._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        self._clear()

    def decide(self, group=None, now=NOW, **kw):
        args = dict(ai_left=400, ai_limit=400, rng=SimpleNamespace(uniform=lambda a, b: b))   # أطول مدة بالمستوى
        args.update(kw)
        return initiative.decide(CHAT, group or _group(), now, **args)


class ActiveHoursTests(Base):
    def test_defaults_until_enough_data(self):
        hour = int(NOW // 3600)
        hours, learned = activity.learn_hours([(hour, 500), (hour - 24, 500)])   # يومين بس
        self.assertFalse(learned)
        self.assertEqual(hours, activity.DEFAULT_HOURS)

    def test_learns_evening_group(self):
        # قروب يسولف من 8 المغرب لين 12 بالليل (يمن) = 17..20 UTC، لخمسة أيام، ورسالة يتيمة الصبح
        base = int(NOW // 3600) - 17
        rows = [(base - 24 * d + h, 30) for d in range(5) for h in (17, 18, 19, 20)]
        rows.append((base + 6, 1))
        hours, learned = activity.learn_hours(rows)
        self.assertTrue(learned)
        self.assertEqual(hours, frozenset({20, 21, 22, 23}))
        self.assertEqual(activity.hours_label(hours), "8م–12ص")

    def test_labels(self):
        self.assertEqual(activity.hours_label(activity.DEFAULT_HOURS), "10ص–1ص")
        self.assertEqual(activity.hours_label({22, 23, 0, 1, 9, 10}), "9ص–11ص، 10م–2ص")
        self.assertEqual(activity.hours_label(set(range(24))), "طول اليوم")

    async def test_active_hours_reads_db_and_caches(self):
        base = int(NOW // 3600)
        await sdb.executemany("INSERT INTO social_activity(chat_id, hour, messages) VALUES(?,?,?)",
                              [(CHAT, base - 24 * d, 50) for d in range(4)])
        hours, learned = await activity.active_hours(CHAT, NOW)
        self.assertTrue(learned)
        self.assertEqual(hours, frozenset({activity.local_hour(NOW)}))
        await sdb.execute("DELETE FROM social_activity")
        self.assertEqual((await activity.active_hours(CHAT, NOW + 60))[0], hours)       # من الكاش

    def test_observe_tracks_last_human_only(self):
        activity.observe(_msg(user_id=5), now=NOW)
        self.assertEqual(activity.last_human(CHAT), NOW)
        activity.observe(_msg(user_id=6, is_bot=True), now=NOW + 50)
        activity.observe(_msg(user_id=9000), naya_id=9000, now=NOW + 60)
        self.assertEqual(activity.last_human(CHAT), NOW)


class DecideTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        activity.LAST_HUMAN[CHAT] = NOW - 3 * 3600              # القروب نايم من 3 ساعات

    def test_dead_group_gets_woken_any_hour(self):
        for hour in range(24):                                  # طول اليوم — بدون أوقات محددة
            initiative._STATE.clear()
            self.assertEqual(self.decide(now=NOW + hour * 3600), "go", hour)

    def test_speaks_after_two_minutes_of_silence(self):
        for level in ("active", "medium", "quiet"):
            self.assertEqual(initiative.silence_range(level), (120, 120))      # «تحكي كل دقيقتين»
            high = 2
            initiative._STATE.clear()
            activity.LAST_HUMAN[CHAT] = NOW - high * 60 + 30
            self.assertEqual(self.decide(_group(level)), "chatting", level)        # لسا ما كملت المدة
            activity.LAST_HUMAN[CHAT] = NOW - high * 60
            self.assertEqual(self.decide(_group(level)), "go", level)

    def test_target_is_two_minutes_and_renewed(self):
        rng = random.Random(4)
        activity.LAST_HUMAN[CHAT] = NOW - 60
        for _ in range(5):
            initiative.decide(CHAT, _group(), NOW, ai_left=400, ai_limit=400, rng=rng)
            st = initiative.state(CHAT)
            self.assertEqual(st.target, 120)
            initiative.note_human(_msg(), now=NOW)                                  # أحد كتب ← مدة جديدة
            self.assertEqual(st.target, 0.0)

    def test_unanswered_repeats_without_backoff_or_stopping(self):
        st = initiative.state(CHAT)
        st.last_at, st.open_id, st.unanswered = NOW - 90, 9, 5                     # 6 سوالف ورا بعض بدون رد
        self.assertEqual(self.decide(), "waiting")                                 # دقيقة ونص من آخر سالفة
        self.assertEqual(self.decide(now=NOW + 30), "go")                          # دقيقتين ← تكرر

    def test_reasons(self):
        with patch.dict(os.environ, {"SOCIAL_INITIATIVES": "0"}):
            self.assertEqual(self.decide(), "off")
        with patch.object(service, "READY", False):
            self.assertEqual(self.decide(), "not_ready")
        self.assertEqual(self.decide(ai_left=50), "ai_reserve")                    # ذكاء الردود أهم
        activity.LAST_HUMAN[CHAT] = NOW - 60
        self.assertEqual(self.decide(), "chatting")                                # يسولفون ← ما تقاطع

    def test_after_restart_waits_like_someone_just_spoke(self):
        activity.LAST_HUMAN.clear()
        with patch.dict(activity.STARTED, {"at": NOW - 60}):
            self.assertEqual(self.decide(), "chatting")
        with patch.dict(activity.STARTED, {"at": NOW - 10 * 60}):
            self.assertEqual(self.decide(), "go")

    def test_new_day_resets_count(self):
        st = initiative.state(CHAT)
        st.day, st.today = "2026-11-30", 150
        self.assertEqual(self.decide(), "go")                                      # ما فيه حد يومي
        self.assertEqual(st.today, 0)


class TopicTests(Base):
    def test_topics_file_is_valid(self):
        topics = initiative.topics()
        self.assertGreaterEqual(len(topics), 40)
        self.assertEqual(len({t["id"] for t in topics}), len(topics))
        for topic in topics:
            self.assertIn(topic.get("when", "any"), {"any", "morning", "evening", "night"})
            self.assertTrue(topic["cat"])

    def test_no_repeat_no_same_category_and_time_of_day(self):
        rng = random.Random(3)
        st = initiative.state(CHAT)
        seen, cats = set(), []
        for _ in range(25):
            topic = initiative.pick_topic(CHAT, NOW, rng)           # 8 مساءً ← ما فيه مواضيع الصبح
            self.assertNotIn(topic["id"], seen)
            self.assertNotEqual(topic.get("when"), "morning")
            self.assertNotIn(topic["cat"], cats[-2:])
            seen.add(topic["id"])
            cats.append(topic["cat"])
            st.used[topic["id"]] = NOW
            st.recent_cats = cats[-2:]

    def test_reuses_oldest_when_exhausted(self):
        st = initiative.state(CHAT)
        for i, topic in enumerate(initiative.topics()):
            st.used[topic["id"]] = NOW - i
        self.assertIsNotNone(initiative.pick_topic(CHAT, NOW, random.Random(1)))

    def test_prompt_uses_idea_and_context(self):
        context.add(CHAT, 11, "سارة", "شفتوا المباراة؟", now=NOW - 7200)
        activity.LAST_HUMAN[CHAT] = NOW - 7200
        topic = {"id": "x", "cat": "أكل", "idea": "أكلة يمنية يحبها الكل"}
        messages = initiative.build_messages(CHAT, topic, NOW)
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        user = messages[1]["content"]
        for part in ("أكلة يمنية يحبها الكل", "سارة", "شفتوا المباراة", "ساعتين", "المغرب"):
            self.assertIn(part, user)


class RunTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        activity.LAST_HUMAN[CHAT] = NOW - 3 * 3600

    async def test_sends_records_and_learns(self):
        with patch.object(ai, "chat", new=AsyncMock(return_value="مين فيكم يعرف يطبخ صدق؟ 😂")):
            self.assertTrue(await initiative.run(CHAT, _group(), NOW))
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.args, (CHAT, "مين فيكم يعرف يطبخ صدق؟ 😂"))
        self.assertNotIn("reply_to", self.send.await_args.kwargs)      # سالفة جديدة، مش رد على أحد
        st = initiative.state(CHAT)
        self.assertEqual((st.today, st.target), (1, 0.0))
        self.assertTrue(st.open_id)
        rows = await sdb.all_rows("SELECT topic, message_id, answered FROM social_initiatives")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:], (77, 0))
        initiative.note_human(_msg(), now=st.last_at + 120)            # أحد رد
        await asyncio.gather(*list(initiative._BACKGROUND))
        self.assertEqual((await sdb.one("SELECT answered FROM social_initiatives"))[0], 1)
        self.assertEqual(st.open_id, 0)

    async def test_keeps_trying_with_new_topic_and_different_style(self):
        chat = AsyncMock(side_effect=["سالفة وحدة؟", "سالفة ثانية؟", "سالفة ثالثة؟"])
        with patch.object(ai, "chat", new=chat):
            for step in range(3):
                self.assertTrue(await initiative.run(CHAT, _group(), NOW + step * 9 * 60))
        st = initiative.state(CHAT)
        self.assertEqual((st.today, st.unanswered), (3, 2))
        self.assertEqual(len(st.used), 3)                                          # كل مرة موضوع جديد
        first, last = chat.await_args_list[0].args[0][1]["content"], chat.await_args_list[2].args[0][1]["content"]
        self.assertNotIn("أسلوب مختلف", first)
        self.assertIn("أسلوب مختلف", last)                                         # ما رد أحد ← تغيّر أسلوبها
        self.assertEqual(self.decide(now=NOW + 18 * 60 + 10 * 60), "go")            # وتكمل

    async def test_ai_down_retries_soon(self):
        with patch.object(ai, "chat", new=AsyncMock(side_effect=AIUnavailable("x"))):
            self.assertFalse(await initiative.run(CHAT, _group(), NOW))
        self.send.assert_not_awaited()
        self.assertEqual(self.decide(), "retry_later")
        self.assertEqual(self.decide(now=NOW + initiative.AI_FAIL_RETRY + 1), "go")
        self.assertLessEqual(initiative.AI_FAIL_RETRY, 5 * 60)

    async def test_someone_spoke_while_typing_aborts(self):
        async def chatty_sleep(_seconds):
            activity.LAST_HUMAN[CHAT] = NOW + 5

        with patch.dict(os.environ, {"SOCIAL_HUMAN_DELAY": "1"}), patch.object(initiative, "_sleep", new=chatty_sleep), \
                patch.object(ai, "chat", new=AsyncMock(return_value="ايش رأيكم بالشاي؟")):
            self.assertFalse(await initiative.run(CHAT, _group(), NOW))
        self.send.assert_not_awaited()
        service.typing.assert_awaited()

    async def test_survives_restart(self):
        with patch.object(ai, "chat", new=AsyncMock(return_value="مين صاحي؟")):
            await initiative.run(CHAT, _group(), NOW)
        topic = next(iter(initiative.state(CHAT).used))
        initiative._STATE.clear()
        st = await initiative.load(CHAT, NOW + 60)
        self.assertEqual(st.today, 1)
        self.assertIn(topic, st.used)
        self.assertTrue(st.open_id)
        self.assertEqual(self.decide(now=NOW + 60), "waiting")

    async def test_tick_starts_only_in_quiet_groups(self):
        await settings.set_enabled(-100777, True, 1)
        activity.LAST_HUMAN[-100777] = NOW - 60                      # ذا القروب يسولف
        with patch.object(ai, "chat", new=AsyncMock(return_value="سؤال للكل: ايش هوايتكم؟")):
            started = await initiative.tick(NOW)
            await asyncio.gather(*list(initiative._BACKGROUND))
        self.assertEqual(started, 1)
        self.assertEqual(self.send.await_args.args[0], CHAT)
        self.assertIn(self.send.await_args.args[1], initiative.PINGS)       # أول شي «وين الناس؟» وأخواتها
        line = await initiative.status_line(CHAT, _group(), NOW)
        self.assertIn("لو سكت كل دقيقتين", line)
        self.assertIn("تنادي الساكتين", line)
        self.assertIn("اليوم فتحت 0", line)


class PanelTests(Base):
    async def test_no_separate_button_it_runs_with_naya(self):
        group = await settings.get(CHAT)
        texts = [b.text for row in panel.panel_markup(group, 42).inline_keyboard for b in row]
        datas = [b.callback_data for row in panel.panel_markup(group, 42).inline_keyboard for b in row]
        self.assertFalse(any("سوالف لحالها" in t for t in texts))
        self.assertFalse(any(":init:" in d for d in datas))
        query = SimpleNamespace(
            message=SimpleNamespace(chat=SimpleNamespace(id=CHAT), edit_text=AsyncMock(), answer=AsyncMock()),
            from_user=SimpleNamespace(id=42), answer=AsyncMock(), bot=MagicMock())
        with patch.object(panel.control, "can_control", new=AsyncMock(return_value=True)):
            await panel.handle_panel(query, "social")
        text = query.message.edit_text.await_args.args[0]
        self.assertIn("تشغيل القروب: لو سكت", text)
        self.assertNotIn("أوقات نشاط", text)

    async def test_old_initiatives_off_flag_is_ignored(self):
        await sdb.execute("UPDATE social_groups SET initiatives=0 WHERE chat_id=?", (CHAT,))
        activity.LAST_HUMAN[CHAT] = NOW - 3600
        group = (await settings.enabled_groups())[0]
        self.assertEqual(initiative.decide(CHAT, group, NOW, ai_left=400, ai_limit=400), "go")


if __name__ == "__main__":
    unittest.main()


class CallQuietTests(Base):
    """القروب يسولف بس 1–3 أشخاص ← كل دقيقتين تنادي ناس تعرفهم وساكتين."""

    def _talk(self, *users, at=NOW - 30):
        for uid in users:
            activity.observe(_msg(user_id=uid), now=at)

    async def _known(self, *people, day_offset=0):
        from zina.social import stars

        day = stars.local_day(NOW) - day_offset
        await sdb.executemany(
            "INSERT INTO social_member_days(chat_id, user_id, day, msgs, replies, stars, name) VALUES(?,?,?,?,?,?,?)",
            [(CHAT, uid, day, 5, 0, 0, name) for uid, name in people])

    def test_recent_speakers_window(self):
        self._talk(1, 2, at=NOW - 30)
        self._talk(3, at=NOW - 20 * 60)
        self.assertEqual(activity.recent_speakers(CHAT, 600, NOW), {1, 2})

    def test_decide_call_when_few_talk(self):
        self._talk(1, 2)
        self.assertEqual(self.decide(), "call")
        initiative.state(CHAT).last_call = NOW - 60                                # نادت قبل دقيقة
        self.assertEqual(self.decide(), "chatting")
        initiative.state(CHAT).last_call = NOW - 120
        self.assertEqual(self.decide(), "call")

    def test_no_call_when_many_talk(self):
        self._talk(1, 2, 3, 4)
        self.assertEqual(self.decide(), "chatting")                                # القروب حي ← ما تقاطع

    def test_no_call_when_paused_or_ai_reserve(self):
        self._talk(1, 2)
        self.assertEqual(self.decide(ai_left=50), "chatting")
        with patch.object(initiative, "ACTIVATION_OFF", {CHAT}):
            self.assertEqual(self.decide(), "paused")                               # «تعطيل تنشيط القروب»

    async def test_silent_people_excludes_talkers_and_recently_called(self):
        self._talk(1, 2)
        await self._known((1, "علي"), (2, "منى"), (3, "سامي"), (4, "ريم"), (5, "خالد"))
        await self._known((6, "قديم"), day_offset=40)                             # آخر مرة كتب قبل 40 يوم
        initiative._CALLED[(CHAT, 5)] = NOW - 600                                  # نادته قبل 10 دقايق
        people = await initiative.silent_people(CHAT, NOW, rng=random.Random(1))
        ids = {p[0] for p in people}
        self.assertEqual(len(people), 2)
        self.assertTrue(ids <= {3, 4})

    async def test_usernames_from_zeena_directory(self):
        await zina_db.execute("INSERT INTO user_group_directory(chat_id,user_id,username,display_name) "
                              "VALUES(?,?,?,?)", (CHAT, 3, "sami_1", "سامي"))
        self.assertEqual(await initiative._usernames(CHAT, [3, 4]), {3: "sami_1"})

    def test_tag_people(self):
        people = [(3, "سامي", "sami_1"), (4, "ريم", ""), (5, "خالد", "kh_5")]
        text = initiative.tag_people("سامي وش رأيك؟ وريم بعد يا ريم", people)
        self.assertTrue(text.startswith("[سامي](tg://user?id=3) وش رأيك؟"))           # الاسم رابط — مش يوزر
        self.assertIn("يا [ريم](tg://user?id=4)", text)
        self.assertTrue(text.endswith("[خالد](tg://user?id=5)"))                     # ما انذكر ← بالآخر
        self.assertNotIn("@", text)

    async def test_run_call_sends_mentions(self):
        self._talk(1, 2)
        context.add(CHAT, 1, "علي", "منو يتابع الدوري؟")
        await self._known((1, "علي"), (3, "سامي"))
        await zina_db.execute("INSERT INTO user_group_directory(chat_id,user_id,username,display_name) "
                              "VALUES(?,?,?,?)", (CHAT, 3, "sami_1", "سامي"))
        with patch.object(ai, "chat", new=AsyncMock(return_value="سامي انت مدريدي صح؟ قول رأيك")) as chat:
            ok = await initiative.run_call(CHAT, NOW)
        self.assertTrue(ok)
        prompt = chat.await_args.args[0][1]["content"]
        self.assertIn("سامي", prompt)
        args, kwargs = self.send.await_args
        self.assertEqual(args[1], "[سامي](tg://user?id=3) انت مدريدي صح؟ قول رأيك")
        self.assertEqual(kwargs["context_text"], "سامي انت مدريدي صح؟ قول رأيك")
        self.assertIn((CHAT, 3), initiative._CALLED)
        self.assertEqual(initiative.state(CHAT).today, 0)                           # ما تنحسب سالفة

    async def test_run_call_nobody_known(self):
        self._talk(1, 2)
        await self._known((1, "علي"), (2, "منى"))                                   # كلهم يسولفون
        with patch.object(ai, "chat", new=AsyncMock()) as chat:
            self.assertFalse(await initiative.run_call(CHAT, NOW))
        chat.assert_not_awaited()
        self.send.assert_not_awaited()

    async def test_tick_spawns_call(self):
        self._talk(1, 2)
        await self._known((3, "سامي"))
        with patch.object(ai, "chat", new=AsyncMock(return_value="سامي وينك من السالفة؟")):
            started = await initiative.tick(NOW)
            await asyncio.gather(*list(initiative._BACKGROUND))
        self.assertEqual(started, 1)
        self.assertIn("tg://user?id=3", self.send.await_args.args[1])
        self.assertEqual(await initiative.tick(NOW + 30), 0)                         # قبل دقيقتين ما تعيد


class PingCycleTests(Base):
    """وهو ساكت: 9 رسايل قصيرة («وين الناس؟»...) والعاشرة سالفة أو سؤال لشخص باسمه."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        activity.LAST_HUMAN[CHAT] = NOW - 3 * 3600

    async def _tick(self, now, reply="سؤال للكل: ايش أحلى أكلة؟"):
        with patch.object(ai, "chat", new=AsyncMock(return_value=reply)) as chat:
            started = await initiative.tick(now)
            await asyncio.gather(*list(initiative._BACKGROUND))
        return started, chat

    async def test_nine_short_pings_then_tenth_uses_ai(self):
        sent = []
        now = NOW
        for i in range(9):
            started, chat = await self._tick(now)
            self.assertEqual(started, 1, i)
            chat.assert_not_awaited()                                  # بدون ذكاء
            sent.append(self.send.await_args.args[1])
            self.assertIn(sent[-1], initiative.PINGS)
            self.assertEqual(await initiative.tick(now + 30), 0)        # كل دقيقتين بس
            now += 120
        self.assertEqual(len(set(sent)), 9)                             # ما تتكرر
        with patch.object(initiative.random, "random", return_value=0.9):  # العاشرة ← سالفة
            started, chat = await self._tick(now)
        chat.assert_awaited()
        self.assertEqual(self.send.await_args.args[1], "سؤال للكل: ايش أحلى أكلة؟")
        st = initiative.state(CHAT)
        self.assertEqual((st.pings, st.today), (0, 1))                  # الدورة تبدأ من جديد
        await self._tick(now + 150)                                       # الفحص الجاي (كل 30 ثانية)
        self.assertIn(self.send.await_args.args[1], initiative.PINGS)

    async def test_tenth_asks_a_known_member_by_name_link(self):
        from zina.social import stars

        await sdb.executemany(
            "INSERT INTO social_member_days(chat_id, user_id, day, msgs, replies, stars, name) VALUES(?,?,?,?,?,?,?)",
            [(CHAT, 3, stars.local_day(NOW), 5, 0, 0, "سامي")])
        initiative.state(CHAT).pings = initiative.PINGS_BEFORE_TOPIC
        with patch.object(initiative.random, "random", return_value=0.1):
            _started, chat = await self._tick(NOW, reply="سامي ايش سويت اليوم؟")
        self.assertIn("سامي", chat.await_args.args[0][1]["content"])
        self.assertEqual(self.send.await_args.args[1], "[سامي](tg://user?id=3) ايش سويت اليوم؟")
        self.assertEqual(initiative.state(CHAT).pings, 0)

    async def test_tenth_falls_back_to_topic_when_nobody_known(self):
        initiative.state(CHAT).pings = initiative.PINGS_BEFORE_TOPIC
        with patch.object(initiative.random, "random", return_value=0.1):
            await self._tick(NOW)
        self.assertEqual(self.send.await_args.args[1], "سؤال للكل: ايش أحلى أكلة؟")
        self.assertEqual(initiative.state(CHAT).today, 1)

    async def test_ping_cancelled_if_someone_talks_while_typing(self):
        async def someone_writes(*_a, **_k):
            activity.LAST_HUMAN[CHAT] = NOW + 1

        with patch.object(service, "typing", new=AsyncMock(side_effect=someone_writes)):
            self.assertFalse(await initiative.run_ping(CHAT, NOW))
        self.send.assert_not_awaited()
