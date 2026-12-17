"""نايا المرحلة 3: ذاكرة القروب الطويلة (ملخص دوري)، زر الذاكرة، المسح، والعرض."""
import os
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import zina.db as zina_db
from zina.ai_pool import AIUnavailable
from zina.social import (ai, commands, context, db as sdb, group_memory, memory, panel, persona, service, settings,
                         style, talk)

CHAT = -100888
NOW = 1_800_000_000.0


def _msg(text, user_id=66, message_id=9):
    return SimpleNamespace(text=text, message_id=message_id, chat=SimpleNamespace(id=CHAT, type="supergroup"),
                           from_user=SimpleNamespace(id=user_id, is_bot=False, first_name="علي", full_name="علي"),
                           reply=AsyncMock(), bot=MagicMock())


def _fill(count, now=NOW):
    for i in range(count):
        group_memory.observe(CHAT, "سارة" if i % 2 else "علي", f"سالفة رقم {i} عن الكورة", now=now - 60 + i * 0.1)


def _clear():
    for store in (group_memory._PENDING, group_memory._SUMMARY, context._BUFFERS, talk._LAST_USER, talk._HOURLY,
                  talk._LAST_FALLBACK, talk._QUEUE, style._FLIRT_LOG):
        store.clear()
    for store in (group_memory._LOADED, group_memory._RUNNING, talk._BUSY, settings.ENABLED, settings.MEMORY_OFF):
        store.clear()


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"), "SOCIAL_HUMAN_DELAY": "0"}),
            patch.object(service, "READY", True),
            patch.object(service, "send", new=AsyncMock(return_value=55)),
            patch.object(service, "typing", new=AsyncMock()),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        _clear()
        await settings.set_enabled(CHAT, True, 1)

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        _clear()


class CollectTests(Base):
    def test_collects_in_ram_with_caps(self):
        _fill(group_memory.MAX_PENDING + 20)
        lines = group_memory.pending_lines(CHAT, NOW)
        self.assertEqual(len(lines), group_memory.MAX_PENDING)
        self.assertTrue(lines[-1].startswith("سارة: "))
        self.assertEqual(group_memory.pending_lines(CHAT, NOW + group_memory.PENDING_MAX_AGE + 100), [])

    def test_context_feeds_it_cleaned(self):
        context.add(CHAT, 5, "علي", "رقمي 777123456 وهذا الرابط https://x.com/a", now=NOW)
        context.add_naya(CHAT, "ههه صح")
        lines = group_memory.pending_lines(CHAT, time.time())
        self.assertIn("علي: رقمي [رقم] وهذا الرابط [رابط]", lines)
        self.assertIn("نايا: ههه صح", lines)

    async def test_nothing_collected_when_memory_off(self):
        await settings.set_memory(CHAT, False, 1)
        context.add(CHAT, 5, "علي", "هلا", now=NOW)
        self.assertEqual(group_memory.pending_lines(CHAT, NOW), [])

    def test_scrub(self):
        raw = ("**سوالف تتكرر:**\nالكورة والأهلي\n- علي رقمه 0555123456 وايميله a@b.com\n"
               "- سارة @sara_y تحب t.me/abc الطبخ\n" + "- نقطة طويلة\n" * 100)
        out = group_memory.scrub(raw)
        self.assertTrue(out.startswith("سوالف تتكرر:\n- الكورة والأهلي"))
        for bad in ("0555", "a@b.com", "@sara", "t.me", "**"):
            self.assertNotIn(bad, out)
        self.assertLessEqual(len(out), group_memory.MAX_SUMMARY)

    def test_due_rules(self):
        _fill(group_memory.MIN_LINES - 1)
        self.assertFalse(group_memory.due(CHAT, NOW, 0))
        _fill(1)
        self.assertTrue(group_memory.due(CHAT, NOW, 0))                                     # أول ملخص
        self.assertFalse(group_memory.due(CHAT, NOW, int(NOW - 6 * 3600)))                 # كل 12 ساعة
        _fill(group_memory.MAX_PENDING)
        self.assertTrue(group_memory.due(CHAT, NOW, int(NOW - 3 * 3600 - 10)))             # امتلأ: بدري
        self.assertFalse(group_memory.due(CHAT, NOW, int(NOW - 3600)))                     # بس مو قبل 3 ساعات

    def test_light_on_ai(self):
        self.assertLessEqual(group_memory.MAX_INPUT_CHARS, 3000)
        self.assertLessEqual(group_memory.MAX_SUMMARY, 400)
        self.assertGreaterEqual(group_memory.SUMMARY_EVERY, 12 * 3600)


class SummarizeTests(Base):
    async def test_summarize_merges_saves_and_survives_restart(self):
        await sdb.execute("INSERT INTO social_group_memory(chat_id, summary, updated_at) VALUES(?,?,?)",
                          (CHAT, "- القروب يحب الشاي", 1))
        _fill(40)
        chat = AsyncMock(return_value="سوالف تتكرر:\n- الكورة\nنكت وكلمات خاصة بالقروب:\n- «يا خبير»")
        with patch.object(ai, "chat", new=chat):
            self.assertTrue(await group_memory.summarize(CHAT, NOW))
        sent = chat.await_args.args[0]
        self.assertIn("القروب يحب الشاي", sent[1]["content"])                                  # الملخص القديم
        self.assertIn("سالفة رقم 39 عن الكورة", sent[1]["content"])                           # والجديد
        self.assertIn("الصحة", sent[0]["content"])                                            # قواعد الخصوصية
        self.assertEqual(chat.await_args.kwargs["temperature"], 0.3)
        self.assertEqual(group_memory.pending_lines(CHAT, NOW), [])                           # انلخصت ← تنشال
        group_memory._SUMMARY.clear()
        group_memory._LOADED.clear()                                                          # كأنه إعادة تشغيل
        summary, updated = await group_memory.get(CHAT)
        self.assertIn("«يا خبير»", summary)
        self.assertEqual(updated, int(NOW))

    def test_prompt_size_is_capped_keeping_newest(self):
        lines = [f"علي: {'ك' * 200} {i}" for i in range(200)]
        content = group_memory.build_messages("", lines)[1]["content"]
        self.assertLess(len(content), group_memory.MAX_INPUT_CHARS + 200)
        self.assertIn(" 199", content)
        self.assertNotIn(" 5\n", content)

    async def test_ai_down_keeps_lines(self):
        _fill(40)
        with patch.object(ai, "chat", new=AsyncMock(side_effect=AIUnavailable("x"))):
            self.assertFalse(await group_memory.summarize(CHAT, NOW))
        self.assertEqual(len(group_memory.pending_lines(CHAT, NOW)), 40)

    async def test_tick_respects_reserve_and_settings(self):
        _fill(40)
        with patch.object(ai, "chat", new=AsyncMock(return_value="- سوالف")) as chat:
            with patch.object(ai, "budget_left", return_value=10), patch.object(ai, "daily_limit", return_value=400):
                self.assertEqual(await group_memory.tick(NOW), 0)                              # الذكاء للردود
            with patch.object(ai, "budget_left", return_value=400), patch.object(ai, "daily_limit", return_value=400):
                self.assertEqual(await group_memory.tick(NOW), 1)
                _fill(40)
                settings.MEMORY_OFF.add(CHAT)
                self.assertEqual(await group_memory.tick(NOW + 7 * 3600), 0)
                self.assertNotIn(CHAT, group_memory._PENDING)
        self.assertEqual(chat.await_count, 1)


class UsageTests(Base):
    async def test_summary_reaches_reply_prompt(self):
        await sdb.execute("INSERT INTO social_group_memory(chat_id, summary, updated_at) VALUES(?,?,?)",
                          (CHAT, "- علي ما يحب يخسر بالبلوت", 1))
        await memory.add_exchange(CHAT, 66, "نايا هلا", "هلا بك")
        messages = await talk.build_messages(_msg("نايا وش رأيك؟"), "normal")
        self.assertIn("ما يحب يخسر بالبلوت", messages[0]["content"])
        self.assertEqual(messages[1]["content"], "نايا هلا")                                    # سوالفها مع العضو

    async def test_memory_off_uses_and_saves_nothing(self):
        await sdb.execute("INSERT INTO social_group_memory(chat_id, summary, updated_at) VALUES(?,?,?)",
                          (CHAT, "- سر القروب", 1))
        await memory.add_exchange(CHAT, 66, "نايا هلا", "هلا بك")
        await settings.set_memory(CHAT, False, 1)
        messages = await talk.build_messages(_msg("نايا وش رأيك؟"), "normal")
        self.assertNotIn("سر القروب", messages[0]["content"])
        self.assertEqual(len(messages), 2)                                                     # بدون سوالف قديمة
        with patch.object(ai, "chat", new=AsyncMock(return_value="ماشي")):
            self.assertTrue(await talk.reply(_msg("نايا كيفك", message_id=10)))
        self.assertEqual(len(await memory.history(CHAT, 66)), 2)                               # ما زاد شي

    def test_persona_block_only_when_given(self):
        self.assertNotIn("ذاكرتك عن ذا القروب", persona.system_prompt("normal"))
        self.assertIn("ذاكرتك عن ذا القروب", persona.system_prompt("normal", group_memory="- شي"))

    async def test_initiative_prompt_gets_summary(self):
        from zina.social import initiative

        topic = {"id": "x", "cat": "أكل", "idea": "أكلة"}
        messages = initiative.build_messages(CHAT, topic, NOW, "- نكتة الملوخية")
        self.assertIn("نكتة الملوخية", messages[0]["content"])


class ControlTests(Base):
    async def test_settings_migration_and_cache(self):
        old = os.path.join(self.tmp, "old.sqlite3")
        with sqlite3.connect(old) as conn:
            conn.execute("CREATE TABLE social_groups(chat_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, "
                         "activity_level TEXT NOT NULL DEFAULT 'medium', updated_by INTEGER, "
                         "updated_at INTEGER NOT NULL DEFAULT 0)")
            conn.execute("INSERT INTO social_groups(chat_id, enabled) VALUES(?, 1)", (CHAT,))
        with patch.dict(os.environ, {"SOCIAL_DB_PATH": old}):
            self.assertTrue((await settings.get(CHAT)).memory)                                 # افتراضي: تتذكر
            await settings.set_memory(CHAT, False, 1)
            settings.MEMORY_OFF.clear()
            await settings.load()
            self.assertFalse(settings.memory_on_cached(CHAT))
            self.assertFalse((await settings.enabled_groups())[0].memory)

    def _query(self):
        return SimpleNamespace(
            message=SimpleNamespace(chat=SimpleNamespace(id=CHAT), edit_text=AsyncMock(), answer=AsyncMock()),
            from_user=SimpleNamespace(id=42), answer=AsyncMock(), bot=MagicMock())

    async def test_panel_toggle_show_and_wipe(self):
        await sdb.execute("INSERT INTO social_group_memory(chat_id, summary, updated_at) VALUES(?,?,?)",
                          (CHAT, "- القروب يحب الشاي", int(time.time()) - 7200))
        await memory.add_exchange(CHAT, 66, "هلا", "هلا بك")
        datas = [b.callback_data for row in panel.panel_markup(await settings.get(CHAT), 42).inline_keyboard
                 for b in row]
        for action in ("social:mem:off", "social:mem:show", "social:mem:ask"):
            self.assertIn(f"zina:42:{action}", datas)
        with patch.object(panel.control, "can_control", new=AsyncMock(return_value=True)):
            q = self._query()
            await panel.handle_panel(q, "social:mem:show")
            report = q.message.answer.await_args.args[0]
            self.assertIn("القروب يحب الشاي", report)
            self.assertIn("مع 1 عضو", report)
            self.assertIn("قبل ساعتين", report)

            q = self._query()
            await panel.handle_panel(q, "social:mem:ask")                                      # تأكيد أول
            labels = [b.text for row in q.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
                      for b in row]
            self.assertIn("🧹 ايوه امسح", labels)
            summary, updated = await group_memory.get(CHAT)
            self.assertEqual(summary, "- القروب يحب الشاي")
            self.assertLessEqual(abs(updated - (int(time.time()) - 7200)), 2)   # (الثانية ممكن تتغير بالنص)

            await panel.handle_panel(self._query(), "social:mem:wipe")
            self.assertEqual(await sdb.one("SELECT COUNT(*) FROM social_group_memory"), (0,))
            self.assertEqual(await memory.history(CHAT, 66), [])

            q = self._query()
            _fill(5)
            await panel.handle_panel(q, "social:mem:off")
            self.assertFalse(settings.memory_on_cached(CHAT))
            self.assertNotIn(CHAT, group_memory._PENDING)
            self.assertIn("الذاكرة: ❌ موقفة", q.message.edit_text.await_args.args[0])

    async def test_commands(self):
        self.assertTrue(set(commands.SHOW_MEMORY_COMMANDS) <= set(commands.SOCIAL_COMMANDS))
        from zina.command_locks import KNOWN_COMMANDS

        self.assertTrue(set(commands.SOCIAL_COMMANDS) <= set(KNOWN_COMMANDS))
        await sdb.execute("INSERT INTO social_group_memory(chat_id, summary, updated_at) VALUES(?,?,?)",
                          (CHAT, "- <b>شاي</b>", 1))
        message = _msg("ذاكرة نايا")
        with patch.object(commands.control, "can_control", new=AsyncMock(return_value=True)):
            await commands.show_memory_command(message)
            self.assertIn("&lt;b&gt;شاي", message.reply.await_args.args[0])                   # نص آمن
            await commands.forget_command(message)
        self.assertEqual(await group_memory.get(CHAT), ("", 0))
        settings.MEMORY_OFF.add(CHAT)
        self.assertIn("موقفة", await commands.memory_report(CHAT))


if __name__ == "__main__":
    unittest.main()
