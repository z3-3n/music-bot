"""نايا: تفتح سالفة لحالها لما يهدأ القروب، تعرف متى تسكت، وتتعلم أوقات نشاط القروب."""
import asyncio
import os
import random
import sqlite3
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


def _group(level="medium", on=True):
    return settings.GroupSettings(CHAT, True, level, on)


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
                      activity._SPEAKERS, context._BUFFERS):
            store.clear()
        initiative._RUNNING.clear()
        settings.ENABLED.clear()

    async def asyncTearDown(self):
        await asyncio.gather(*list(initiative._BACKGROUND), return_exceptions=True)
        for p in reversed(self.patches):
            p.stop()
        self._clear()

    def decide(self, group=None, now=NOW, **kw):
        args = dict(hours=activity.DEFAULT_HOURS, ai_left=400, ai_limit=400, naya_last_at=0.0,
                    rng=SimpleNamespace(random=lambda: 0.0))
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
        activity.LAST_HUMAN[CHAT] = NOW - 3 * 3600              # القروب هادي من 3 ساعات

    def test_go_when_quiet_in_active_hour(self):
        self.assertEqual(self.decide(), "go")

    def test_reasons_to_stay_silent(self):
        self.assertEqual(self.decide(_group(on=False)), "off")
        with patch.dict(os.environ, {"SOCIAL_INITIATIVES": "0"}):
            self.assertEqual(self.decide(), "off")
        with patch.object(service, "READY", False):
            self.assertEqual(self.decide(), "not_ready")
        self.assertEqual(self.decide(hours=frozenset({3})), "sleep_hours")              # القروب نايم دحين
        self.assertEqual(self.decide(ai_left=50), "ai_reserve")                           # ذكاء الردود أهم
        self.assertEqual(self.decide(naya_last_at=NOW - 600), "last_is_naya")
        self.assertEqual(self.decide(rng=SimpleNamespace(random=lambda: 0.9)), "waiting")

    def test_silent_while_members_chat(self):
        activity.LAST_HUMAN[CHAT] = NOW - 10 * 60
        self.assertEqual(self.decide(), "chatting")
        self.assertEqual(self.decide(_group("active")), "chatting")
        activity.LAST_HUMAN[CHAT] = NOW - 30 * 60
        self.assertEqual(self.decide(_group("active")), "go")                             # نشيط: بعد 25 دقيقة
        self.assertEqual(self.decide(_group("medium")), "chatting")                        # متوسط: 40
        self.assertEqual(self.decide(_group("quiet")), "chatting")                         # هادئ: ساعة

    def test_after_restart_waits_like_someone_just_spoke(self):
        activity.LAST_HUMAN.clear()
        with patch.dict(activity.STARTED, {"at": NOW - 60}):
            self.assertEqual(self.decide(), "chatting")

    def test_daily_caps(self):
        for level, cap in (("quiet", 3), ("medium", 6), ("active", 10)):
            initiative._STATE.clear()
            st = initiative.state(CHAT)
            st.day, st.today = initiative._day(NOW), cap
            self.assertEqual(self.decide(_group(level)), "daily_cap", level)
            st.today = cap - 1
            self.assertEqual(self.decide(_group(level)), "go", level)

    def test_cooldown_and_backoff(self):
        st = initiative.state(CHAT)
        st.last_at, st.gap, st.open_id = NOW - 20 * 60, 60 * 60, 0
        self.assertEqual(self.decide(), "cooldown")
        st.last_at = NOW - 61 * 60
        self.assertEqual(self.decide(), "go")                         # فات الفاصل وتفاعلوا قبل
        st.open_id = 5                                                # بس ما أحد كتب بعدها ← الفاصل ضعف
        self.assertEqual(self.decide(), "cooldown")
        st.last_at = NOW - 121 * 60
        self.assertEqual(self.decide(), "go")
        st.unanswered = 1                                             # ثاني وحدة بدون رد ← تسكت تماماً
        self.assertEqual(self.decide(), "backed_off")
        initiative.note_human(_msg(), now=NOW)                        # أحد تكلم ← رجعت
        self.assertEqual((st.unanswered, st.open_id), (0, 0))

    def test_new_day_resets_count(self):
        st = initiative.state(CHAT)
        st.day, st.today = "2026-11-30", 6
        self.assertEqual(self.decide(), "go")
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
        self.assertEqual(st.today, 1)
        self.assertTrue(st.open_id)
        self.assertGreaterEqual(st.gap, 60 * 60)
        rows = await sdb.all_rows("SELECT topic, message_id, answered FROM social_initiatives")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:], (77, 0))
        initiative.note_human(_msg(), now=st.last_at + 120)            # أحد رد خلال دقيقتين
        await asyncio.gather(*list(initiative._BACKGROUND))
        self.assertEqual((await sdb.one("SELECT answered FROM social_initiatives"))[0], 1)
        self.assertEqual(st.open_id, 0)

    async def test_late_reply_resets_backoff_but_not_success(self):
        with patch.object(ai, "chat", new=AsyncMock(return_value="ايش أحلى مكان زرتوه؟")):
            await initiative.run(CHAT, _group(), NOW)
        st = initiative.state(CHAT)
        initiative.note_human(_msg(), now=st.last_at + 2 * 3600)
        await asyncio.gather(*list(initiative._BACKGROUND))
        self.assertEqual((await sdb.one("SELECT answered FROM social_initiatives"))[0], 0)
        self.assertEqual((st.open_id, st.unanswered), (0, 0))

    async def test_second_unanswered_counts(self):
        with patch.object(ai, "chat", new=AsyncMock(side_effect=["سالفة وحدة؟", "سالفة ثانية؟"])):
            await initiative.run(CHAT, _group(), NOW)
            await initiative.run(CHAT, _group(), NOW + 3 * 3600)
        st = initiative.state(CHAT)
        self.assertEqual(st.unanswered, 1)
        self.assertEqual(initiative.unanswered_now(st, NOW + 4 * 3600), 2)

    async def test_ai_down_waits_and_sends_nothing(self):
        with patch.object(ai, "chat", new=AsyncMock(side_effect=AIUnavailable("x"))):
            self.assertFalse(await initiative.run(CHAT, _group(), NOW))
        self.send.assert_not_awaited()
        self.assertEqual(self.decide(), "cooldown")
        self.assertEqual(self.decide(now=NOW + initiative.AI_FAIL_RETRY + 1), "go")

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
        self.assertEqual(self.decide(now=NOW + 60), "cooldown")

    async def test_tick_starts_only_in_quiet_groups(self):
        await settings.set_enabled(-100777, True, 1)
        activity.LAST_HUMAN[-100777] = NOW - 60                      # ذا القروب يسولف
        with patch.object(ai, "chat", new=AsyncMock(return_value="سؤال للكل: ايش هوايتكم؟")), \
                patch.object(initiative.random, "random", return_value=0.0):
            started = await initiative.tick(NOW)
            await asyncio.gather(*list(initiative._BACKGROUND))
        self.assertEqual(started, 1)
        self.assertEqual(self.send.await_args.args[0], CHAT)
        line = await initiative.status_line(CHAT, _group(), NOW)
        self.assertIn("اليوم 1 من 6", line)
        self.assertIn("10ص–1ص", line)


class SettingsAndPanelTests(Base):
    async def test_old_db_gets_column_with_default_on(self):
        old = os.path.join(self.tmp, "old.sqlite3")
        with sqlite3.connect(old) as conn:
            conn.execute("CREATE TABLE social_groups(chat_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, "
                         "activity_level TEXT NOT NULL DEFAULT 'medium', updated_by INTEGER, "
                         "updated_at INTEGER NOT NULL DEFAULT 0)")
            conn.execute("INSERT INTO social_groups(chat_id, enabled) VALUES(?, 1)", (CHAT,))
        with patch.dict(os.environ, {"SOCIAL_DB_PATH": old}):
            group = await settings.get(CHAT)
            self.assertTrue(group.enabled)
            self.assertTrue(group.initiatives)                       # القروبات القديمة: شغالة افتراضياً
            await settings.set_initiatives(CHAT, False, 1)
            self.assertFalse((await settings.get(CHAT)).initiatives)
            self.assertEqual([g.chat_id for g in await settings.enabled_groups()], [CHAT])

    async def test_panel_toggle(self):
        group = await settings.get(CHAT)
        markup = panel.panel_markup(group, 42)
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn("zina:42:social:init:off", datas)
        query = SimpleNamespace(
            message=SimpleNamespace(chat=SimpleNamespace(id=CHAT), edit_text=AsyncMock(), answer=AsyncMock()),
            from_user=SimpleNamespace(id=42), answer=AsyncMock(), bot=MagicMock())
        with patch.object(panel.control, "can_control", new=AsyncMock(return_value=True)):
            await panel.handle_panel(query, "social:init:off")
        self.assertFalse((await settings.get(CHAT)).initiatives)
        text = query.message.edit_text.await_args.args[0]
        self.assertIn("تفتح سوالف لحالها: ❌", text)
        self.assertIn("أوقات نشاط القروب", text)
        labels = [b.text for row in query.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
                  for b in row]
        self.assertIn("❌ تفتح سوالف لحالها · اضغط للتشغيل", labels)


if __name__ == "__main__":
    unittest.main()
