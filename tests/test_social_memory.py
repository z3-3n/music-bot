"""نايا: ذاكرة المحادثة لكل عضو (أسبوع)، الأسماء بحروف عادية، المواقف، واللهجة."""
import os
import random
import tempfile
import time
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import zina.db as zina_db
from zina.social import context, db as sdb, memory, names, service, settings, style, talk

CHAT = -100321
OTHER = -100999
NAYA = 7000


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "s.sqlite3"), "SOCIAL_HUMAN_DELAY": "0"}),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        names._CACHE.clear()
        names._LOADED["done"] = False
        for store in (talk._LAST_USER, talk._HOURLY, talk._LAST_FALLBACK, style._FLIRT_LOG, context._BUFFERS):
            store.clear()
        talk._BUSY.clear()
        settings.ENABLED.clear()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()
        names._CACHE.clear()


class NameTests(Base):
    def test_decorated_names_become_plain(self):
        cases = {
            "𝓐𝓱𝓶𝓮𝓭": "Ahmed", "꧁ع ـلـي꧂": "علي", "ᴀʟɪ": "Ali", "ʚسارةɞ": "سارة", "محمّدٌ": "محمد",
            "ابو فهد 🇾🇪": "ابو فهد", "𝐒𝐚𝐫𝐚 ✨": "Sara", "ع ل ي": "علي", "★彡 نـورة 彡★": "نورة",
            "Ali.Ahmed": "Ali Ahmed", "ＡＨＭＥＤ": "Ahmed",
        }
        for raw, plain in cases.items():
            self.assertEqual(names.plain_name(raw), plain, raw)
        for empty in ("︎︎", "🔥🔥", "ـــــ", "...", "", None, "12345"):
            self.assertEqual(names.plain_name(empty), "", repr(empty))

    def test_extract_self_declared_name(self):
        cases = {
            "اسمي محمد": "محمد", "نايا انا اسمي سارة": "سارة", "نادوني ابو علي يا جماعة": "ابو علي",
            "انا اسمي هو خالد.": "خالد", "سموني بـ فهد": "فهد", "اسمي بشير": "بشير", "اسمي 𝓐𝓱𝓶𝓮𝓭": "Ahmed",
        }
        for text, name in cases.items():
            self.assertEqual(names.extract_name(text), name, text)
        for text in ("اسمي مو مكتوب", "ليش اسمي كذا", "قريت اسمي في القائمة", "هلا والله", "اسمي 🔥"):
            self.assertEqual(names.extract_name(text), "", text)

    async def test_learned_name_is_permanent_and_preferred(self):
        user = SimpleNamespace(id=5, is_bot=False, first_name="︎︎")
        self.assertEqual(names.display(user), "")
        message = SimpleNamespace(text="يا جماعة اسمي ريم نادوني كذا", from_user=user)
        self.assertEqual(await names.learn_from_message(message), "ريم")
        self.assertEqual(names.display(user), "ريم")
        names._CACHE.clear()                                   # «إعادة تشغيل»
        names._LOADED["done"] = False
        await names.load()
        self.assertEqual(names.display(user), "ريم")
        decorated = SimpleNamespace(id=6, is_bot=False, first_name="꧁ع ـلـي꧂")
        self.assertEqual(context.clean_name(decorated), "علي")
        self.assertEqual(context.clean_name(SimpleNamespace(id=7, first_name="🔥")), context.NO_NAME)

    async def test_middleware_learns_names_in_enabled_groups(self):
        from aiogram.types import Chat, Message, User

        from zina.social import middleware

        settings.ENABLED.add(CHAT)
        message = Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                          from_user=User(id=44, is_bot=False, first_name="🌚🌚"), text="انا اسمي سلمى")
        with patch.object(service, "ME_ID", NAYA):
            await middleware.SocialObserverMiddleware()(AsyncMock(), message, {})
        self.assertEqual(names.known(44), "سلمى")
        self.assertEqual(context.recent(CHAT)[-1].name, "سلمى")


class MemoryTests(Base):
    async def test_history_per_user_per_group_capped_and_weekly(self):
        now = time.time()
        for i in range(20):
            await memory.add_exchange(CHAT, 1, f"سؤال {i}", f"جواب {i}", now=now - 100 + i)
        await memory.add_exchange(CHAT, 2, "عضو ثاني", "رد", now=now)
        await memory.add_exchange(OTHER, 1, "قروب ثاني", "رد", now=now)
        history = await memory.history(CHAT, 1, now=now)
        self.assertEqual(len(history), memory.MAX_TURNS)
        self.assertEqual(history[-1][:2], ("naya", "جواب 19"))
        self.assertEqual(history[0][0], "user")
        self.assertEqual([h[1] for h in await memory.history(OTHER, 1, now=now)], ["قروب ثاني", "رد"])
        later = now + memory.KEEP_SECONDS + 10
        self.assertEqual(await memory.history(CHAT, 1, now=later), [])
        await memory.prune(now=later)
        self.assertIsNone(await sdb.one("SELECT 1 FROM social_dialogue"))

    async def test_private_data_not_stored(self):
        await memory.add_exchange(CHAT, 1, "رقمي 777123456 و https://x.com", "تمام")
        stored = (await memory.history(CHAT, 1))[0][1]
        self.assertNotIn("777123456", stored)
        self.assertNotIn("x.com", stored)

    async def test_moods_dedupe_and_forget(self):
        now = time.time()
        self.assertTrue(await memory.record_mood(CHAT, 9, "فهد", "كثّر الغزل", now=now))
        self.assertFalse(await memory.record_mood(CHAT, 9, "فهد", "كثّر الغزل", now=now + 60))
        self.assertTrue(await memory.record_mood(CHAT, 9, "فهد", "كثّر الغزل", now=now + memory.MOOD_GAP_SECONDS + 1))
        rows = await memory.recent_moods(CHAT, now=now + memory.MOOD_GAP_SECONDS + 2)
        self.assertEqual(rows[0][1:3], ("فهد", "كثّر الغزل"))
        await memory.forget_chat(CHAT)
        self.assertEqual(await memory.recent_moods(CHAT), [])

    def test_ago(self):
        self.assertEqual(memory.ago(60), "قبل شوية")
        self.assertEqual(memory.ago(2 * 3600), "قبل ساعتين")
        self.assertEqual(memory.ago(26 * 3600), "أمس")
        self.assertEqual(memory.ago(3 * 86400), "قبل 3 أيام")

    async def test_storage_stays_small_for_500_members(self):
        now = int(time.time())
        rows = []
        for user in range(500):
            for turn in range(memory.MAX_TURNS):
                rows.append((CHAT, user, "user" if turn % 2 == 0 else "naya", "ك" * 120, now))
        await sdb.executemany("INSERT INTO social_dialogue(chat_id, user_id, role, text, at) VALUES(?,?,?,?,?)", rows)
        await sdb.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size_mb = os.path.getsize(os.path.join(self.tmp, "s.sqlite3")) / 1024 / 1024
        self.assertLess(size_mb, 12)          # 500 عضو كلهم كلموها 12 مرة ≈ بضع ميقات بس (على القرص مو الرام)
        started = time.perf_counter()
        await memory.history(CHAT, 250)
        self.assertLess(time.perf_counter() - started, 0.2)      # مفهرس: سريع حتى مع 12 ألف سطر


def _msg(text, user_id=1, first_name="علي", message_id=9):
    return SimpleNamespace(text=text, message_id=message_id, chat=SimpleNamespace(id=CHAT, type="supergroup"),
                           from_user=SimpleNamespace(id=user_id, is_bot=False, first_name=first_name))


class TalkMemoryTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await settings.set_enabled(CHAT, True, 1)
        self.more = [patch.object(service, "READY", True), patch.object(service, "ME_ID", NAYA),
                     patch.object(service, "typing", new=AsyncMock()),
                     patch.object(service, "send", new=AsyncMock(return_value=77))]
        for p in self.more:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.more):
            p.stop()
        await super().asyncTearDown()

    async def test_remembers_previous_conversation_as_turns(self):
        with patch.object(talk.ai, "chat", new=AsyncMock(return_value="القهوة أحسن")):
            await talk.reply(_msg("نايا قهوة ولا شاهي؟"))
        talk._LAST_USER.clear()
        context._BUFFERS.clear()                               # حتى بعد إعادة التشغيل (الرام فاضي)
        with patch.object(talk.ai, "chat", new=AsyncMock(return_value="قلت لك القهوة")) as chat:
            await talk.reply(_msg("نايا ليش؟", message_id=10))
        messages = chat.await_args.args[0]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "user"])
        self.assertEqual(messages[1]["content"], "نايا قهوة ولا شاهي؟")
        self.assertEqual(messages[2]["content"], "القهوة أحسن")
        self.assertIn("سوالفك السابقة", messages[0]["content"])

    async def test_memory_is_per_user(self):
        await memory.add_exchange(CHAT, 1, "سر علي", "تمام")
        with patch.object(talk.ai, "chat", new=AsyncMock(return_value="هلا")) as chat:
            await talk.reply(_msg("نايا هلا", user_id=2, first_name="سارة"))
        self.assertNotIn("سر علي", str(chat.await_args.args[0]))

    async def test_name_not_at_start_and_decorated_name_never_copied(self):
        user_name = "꧁ع ـلـي꧂"
        with patch.object(talk.ai, "chat", new=AsyncMock(return_value="يا علي، وش السالفة الحين؟")) as chat:
            await talk.reply(_msg("نايا هلا", first_name=user_name))
        self.assertEqual(service.send.await_args.args[1], "ايش السالفة دحين؟")
        prompt = str(chat.await_args.args[0])
        self.assertNotIn(user_name, prompt)
        self.assertIn("«علي»", prompt)

    async def test_who_annoyed_her_is_remembered_for_others(self):
        with patch.object(talk.ai, "chat", new=AsyncMock(return_value="ردك عيب")):
            await talk.reply(_msg("نايا اسكتي يا غبية", user_id=9, first_name="𝓕𝓪𝓱𝓭"))
        talk._LAST_USER.clear()
        with patch.object(talk.ai, "chat", new=AsyncMock(return_value="Fahd")) as chat:
            await talk.reply(_msg("نايا مين نرفزك؟", user_id=3, first_name="ريم"))
        system = chat.await_args.args[0][0]["content"]
        self.assertIn("Fahd نرفزك قبل شوية: غلط عليها وكلمها بكلام جارح", system)

    async def test_short_message_asks_for_short_reply_and_present_people(self):
        context.add(CHAT, 5, "سارة", "الجو حلو اليوم", message_id=3)
        with patch.object(talk.ai, "chat", new=AsyncMock(return_value="صح")) as chat, \
                patch("random.random", return_value=0.0):
            await talk.reply(_msg("نايا هههه"))
        last = chat.await_args.args[0][-1]["content"]
        self.assertIn("قصير جداً", last)
        self.assertIn("الحاضرين بالسالفة: سارة", last)


class DialectTests(unittest.TestCase):
    def test_dialect_and_rude(self):
        self.assertEqual(style.to_dialect("لماذا تقول هذا الآن؟ وش فيك"), "ليش تقول ذا دحين؟ ايش فيك")
        self.assertEqual(style.to_dialect("الوشاح والآنسة"), "الوشاح والآنسة")
        self.assertTrue(style.is_rude("انقلعي"))
        self.assertFalse(style.is_rude("كيفك اليوم"))
        style._FLIRT_LOG.clear()
        self.assertEqual(style.detect_tone(CHAT, 1, "اسكتي يا غبية"), "rude")
        self.assertIn("rude", style.TONE_HINTS)

    def test_length_hint_only_for_short_non_questions(self):
        rng = random.Random(0)
        self.assertEqual(style.length_hint("ايش رايك بالموضوع ذا؟", rng), "")
        self.assertEqual(style.length_hint("ك" * 80, rng), "")
        always = SimpleNamespace(random=lambda: 0.0)
        self.assertIn("قصير", style.length_hint("هههه صح", always))


class ForgetCommandTests(Base):
    async def test_forget_command_wipes_group_memory_only(self):
        from zina.social import commands

        await memory.add_exchange(CHAT, 1, "x", "y")
        await memory.add_exchange(OTHER, 1, "x", "y")
        await names.remember(1, "علي")
        message = SimpleNamespace(chat=SimpleNamespace(id=CHAT, type="supergroup"), reply=AsyncMock(),
                                  from_user=SimpleNamespace(id=1), bot=SimpleNamespace())
        with patch.object(commands, "_allowed", new=AsyncMock(return_value=True)):
            await commands.forget_command(message)
        self.assertEqual(await memory.history(CHAT, 1), [])
        self.assertEqual(len(await memory.history(OTHER, 1)), 2)
        self.assertEqual(names.known(1), "علي")
        self.assertIn("تم مسح ذاكرة", message.reply.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
