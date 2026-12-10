"""نايا (زينا الاجتماعية) — المرحلة الأولى: الأساس واللوحة والحساب."""
import os
import tempfile
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram import Bot, Dispatcher, Router
from aiogram.types import Chat, Message, Update, User

import zina.db as zina_db
from zina.social import (activity, addressing, commands, config, context, control, middleware, panel, service,
                         settings, style, talk)
from zina.social import db as sdb

CHAT = -100777
OTHER_CHAT = -100888
NAYA = 7000
OWNER = 55
MEMBER = 66
TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"


class SocialBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            patch.object(zina_db, "DB_PATH", os.path.join(self.tmp, "z.sqlite3")),
            patch.dict(os.environ, {"SOCIAL_DB_PATH": os.path.join(self.tmp, "social.sqlite3")}),
        ]
        for p in self.patches:
            p.start()
        await zina_db.init_db()
        settings.ENABLED.clear()
        settings._LOADED["done"] = False
        activity._COUNTS.clear()
        activity._SPEAKERS.clear()
        for store in (talk._LAST_USER, talk._HOURLY, talk._LAST_FALLBACK, style._FLIRT_LOG, context._BUFFERS):
            store.clear()
        talk._BUSY.clear()
        service._SENT_TIMES.clear()
        service._LAST_IN_CHAT.clear()
        service.PAUSED_UNTIL = 0.0
        self.svc = [
            patch.object(service, "READY", True),
            patch.object(service, "ME_ID", NAYA),
            patch.object(service, "USERNAME", "naya_zeena"),
        ]
        for p in self.svc:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.svc):
            p.stop()
        for p in reversed(self.patches):
            p.stop()
        settings.ENABLED.clear()
        settings._LOADED["done"] = False
        for task in list(control._BACKGROUND):
            task.cancel()


def msg(text="", user_id=MEMBER, chat_id=CHAT, *, reply_to_user=None, is_bot=False, joins=None, entities=None):
    reply = None
    if reply_to_user is not None:
        reply = SimpleNamespace(from_user=SimpleNamespace(id=reply_to_user, is_bot=reply_to_user == 999))
    return SimpleNamespace(
        text=text, chat=SimpleNamespace(id=chat_id, type="supergroup"),
        from_user=SimpleNamespace(id=user_id, is_bot=is_bot), reply_to_message=reply,
        new_chat_members=joins, entities=entities, message_id=42,
    )


class SettingsAndActivityTests(SocialBase):
    async def test_settings_are_per_group_persistent_and_audited(self):
        self.assertFalse((await settings.get(CHAT)).enabled)
        await settings.set_enabled(CHAT, True, OWNER)
        await settings.set_level(CHAT, "active", OWNER)
        self.assertTrue(settings.is_enabled_cached(CHAT))
        self.assertFalse(settings.is_enabled_cached(OTHER_CHAT))
        group = await settings.get(CHAT)
        self.assertEqual((group.enabled, group.activity_level, group.level_label), (True, "active", "نشيط"))
        self.assertFalse((await settings.get(OTHER_CHAT)).enabled)
        settings.ENABLED.clear()                      # «إعادة تشغيل»
        await settings.load()
        self.assertEqual(settings.ENABLED, {CHAT})
        with self.assertRaises(ValueError):
            await settings.set_level(CHAT, "crazy", OWNER)
        rows = await sdb.all_rows("SELECT action FROM social_audit WHERE chat_id=? ORDER BY id", (CHAT,))
        self.assertEqual([r[0] for r in rows], ["enable", "level:active"])

    async def test_social_db_is_a_separate_file(self):
        await settings.set_enabled(CHAT, True, OWNER)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "social.sqlite3")))
        tables = {r[0] for r in await zina_db.all_rows("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertFalse(any(name.startswith("social_") for name in tables))

    async def test_activity_counts_numbers_only_for_enabled_groups(self):
        await settings.set_enabled(CHAT, True, OWNER)
        now = 3600 * 1000 + 10
        activity.observe(msg("هلا", 1), naya_id=NAYA, now=now)
        activity.observe(msg("كيفكم", 2), naya_id=NAYA, now=now)
        activity.observe(msg("تمام", 1, reply_to_user=2), naya_id=NAYA, now=now)      # رد بين أعضاء
        activity.observe(msg("ابو", 3, reply_to_user=999), naya_id=NAYA, now=now)    # رد على بوت: مو تفاعل أعضاء
        activity.observe(msg("انا البوت", 9, is_bot=True), naya_id=NAYA, now=now)
        activity.observe(msg("انا نايا", NAYA), naya_id=NAYA, now=now)
        activity.observe(msg(joins=[SimpleNamespace(is_bot=False), SimpleNamespace(is_bot=True)]),
                         naya_id=NAYA, now=now)
        activity.observe(msg("قروب ثاني", 1, chat_id=OTHER_CHAT), naya_id=NAYA, now=now)
        self.assertEqual(await activity.flush(now=now), 1)
        activity.observe(msg("مرة ثانية", 4), naya_id=NAYA, now=now + 60)
        await activity.flush(now=now + 60)
        row = await sdb.one("SELECT messages,speakers,replies,joins FROM social_activity WHERE chat_id=?", (CHAT,))
        self.assertEqual(tuple(row), (5, 4, 1, 1))
        self.assertIsNone(await sdb.one("SELECT 1 FROM social_activity WHERE chat_id=?", (OTHER_CHAT,)))
        columns = {r[1] for r in await sdb.all_rows("PRAGMA table_info(social_activity)")}
        self.assertFalse({"text", "content", "message"} & columns)     # ما نحفظ نص الرسائل

    async def test_middleware_hides_naya_messages_from_zeena(self):
        await settings.set_enabled(CHAT, True, OWNER)
        handler = AsyncMock(return_value="handled")
        mw = middleware.SocialObserverMiddleware()
        naya_message = Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                               from_user=User(id=NAYA, is_bot=False, first_name="نايا"), text="سلام")
        member_message = Message(message_id=2, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                                 from_user=User(id=MEMBER, is_bot=False, first_name="عضو"), text="سلام")
        self.assertIsNone(await mw(handler, naya_message, {}))
        handler.assert_not_awaited()
        self.assertEqual(await mw(handler, member_message, {}), "handled")
        self.assertEqual(sum(c[0] for c in activity._COUNTS.values()), 1)

    async def test_middleware_never_blocks_when_naya_is_not_configured(self):
        handler = AsyncMock(return_value="ok")
        with patch.object(service, "ME_ID", 0):
            message = Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                              from_user=User(id=0, is_bot=False, first_name="x"), text="سلام")
            self.assertEqual(await middleware.SocialObserverMiddleware()(handler, message, {}), "ok")


class AddressingTests(SocialBase):
    def test_name_prefix(self):
        for text in ("نايا", "نايا كيفك", "يا نايا!", "نايا، وش رايك", "يانايا"):
            self.assertTrue(addressing.starts_with_name(text), text)
        for text in ("نايات", "قالت نايا", "زينا كيفك"):
            self.assertFalse(addressing.starts_with_name(text), text)

    async def test_addressed_rules(self):
        await settings.set_enabled(CHAT, True, OWNER)
        self.assertTrue(await addressing.is_addressed(msg("نايا وش السالفة")))
        self.assertTrue(await addressing.is_addressed(msg("هلا @Naya_Zeena")))
        self.assertTrue(await addressing.is_addressed(msg("ههههه صح", reply_to_user=NAYA)))
        # أوامر الرد تبقى لزينا
        for text in ("ايدي", "كتم", "رفع مميز", ".طرد", "/id"):
            self.assertFalse(await addressing.is_addressed(msg(text, reply_to_user=NAYA)), text)
        await zina_db.execute(
            "INSERT INTO command_aliases(chat_id,alias,command,created_by) VALUES(?,?,?,?)", (CHAT, "اكتمه", "كتم", 1))
        self.assertFalse(await addressing.is_addressed(msg("اكتمه", reply_to_user=NAYA)))
        self.assertFalse(await addressing.is_addressed(msg("كلام عادي")))
        self.assertFalse(await addressing.is_addressed(msg("نايا", NAYA)))                  # نفسها
        self.assertFalse(await addressing.is_addressed(msg("نايا هلا", chat_id=OTHER_CHAT)))  # قروب مو مفعّل
        with patch.object(service, "READY", False):
            self.assertFalse(await addressing.is_addressed(msg("نايا هلا")))


def _tg_message(text, user_id, *, reply_to=None):
    reply = None
    if reply_to is not None:
        reply = Message(message_id=5, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup"),
                        from_user=User(id=reply_to, is_bot=False, first_name="r"), text="x")
    return Message(message_id=9, date=datetime.now(UTC), chat=Chat(id=CHAT, type="supergroup", title="g"),
                   from_user=User(id=user_id, is_bot=False, first_name="u"), text=text, reply_to_message=reply)


class RouterTests(SocialBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        commands.router._parent_router = None
        self.after = Router(name="zeena_rest")
        self.reached = []

        @self.after.message()
        async def rest(message: Message):
            self.reached.append(message.text)

        self.dp = Dispatcher()
        self.dp.include_router(commands.router)
        self.dp.include_router(self.after)
        self.bot = Bot(TOKEN)
        self.replies = []
        self.update_id = 0

    async def asyncTearDown(self):
        await self.bot.session.close()
        commands.router._parent_router = None
        await super().asyncTearDown()

    async def feed(self, message, status="member"):
        self.update_id += 1

        async def reply(self_msg, text, **kwargs):
            self.replies.append(text)

        async def answer(self_msg, text, **kwargs):
            self.replies.append(text)

        async def member_status(_bot, _chat, user_id):
            return "creator" if user_id == OWNER else status

        with (
            patch.object(Message, "reply", reply), patch.object(Message, "answer", answer),
            patch("zina.roles._get_member_status", new=member_status),
        ):
            await self.dp.feed_update(self.bot, Update(update_id=self.update_id, message=message))

    async def test_existing_messages_and_commands_still_reach_zeena(self):
        await settings.set_enabled(CHAT, True, OWNER)
        for text in ("ايدي", "شغل فيروز", "زينا السلام عليكم", "نايات حلوة", "شغل اغنية نايا", "تفعيل الترحيب"):
            await self.feed(_tg_message(text, MEMBER))
        await self.feed(_tg_message("كتم", OWNER, reply_to=NAYA))     # أمر بالرد على رسالة نايا
        self.assertEqual(self.reached, ["ايدي", "شغل فيروز", "زينا السلام عليكم", "نايات حلوة",
                                        "شغل اغنية نايا", "تفعيل الترحيب", "كتم"])

    async def test_when_naya_is_disabled_everything_goes_to_zeena(self):
        await self.feed(_tg_message("نايا هلا", MEMBER))
        await self.feed(_tg_message("هلا", MEMBER, reply_to=NAYA))
        self.assertEqual(self.reached, ["نايا هلا", "هلا"])

    async def test_enable_disable_permissions_and_status(self):
        with patch.object(control, "_spawn", side_effect=lambda coro: coro.close()) as spawn:
            await self.feed(_tg_message("تفعيل نايا", MEMBER))
            self.assertIn("لصاحب القروب والأساسي", self.replies[-1])
            self.assertFalse(settings.is_enabled_cached(CHAT))
            await self.feed(_tg_message("تفعيل نايا", OWNER))
            self.assertIn("تم تفعيل نايا", self.replies[-1])
            self.assertTrue((await settings.get(CHAT)).enabled)
            await self.feed(_tg_message("حالة نايا", MEMBER))
            self.assertIn("✅ مفعّلة", self.replies[-1])
            await self.feed(_tg_message("تعطيل زينا الاجتماعية", OWNER))
            self.assertIn("تم تعطيل نايا", self.replies[-1])
            self.assertFalse(settings.is_enabled_cached(CHAT))
            self.assertEqual(spawn.call_count, 2)           # دخول + توديع
        self.assertEqual(self.reached, [])

    async def test_enable_without_account_explains_why(self):
        with patch.object(service, "READY", False), patch.object(service, "REASON", "ناقص في ملف .env: SOCIAL_SESSION_STRING"):
            await self.feed(_tg_message("تفعيل نايا", OWNER))
        self.assertIn("SOCIAL_SESSION_STRING", self.replies[-1])
        self.assertTrue(settings.is_enabled_cached(CHAT))

    async def test_addressed_message_goes_to_naya_ai_in_background(self):
        await settings.set_enabled(CHAT, True, OWNER)
        with patch.object(talk, "spawn_reply") as spawn:
            await self.feed(_tg_message("نايا كيفك", MEMBER))
            await self.feed(_tg_message("ههههه صح", MEMBER, reply_to=NAYA))
        self.assertEqual([c.args[0].text for c in spawn.call_args_list], ["نايا كيفك", "ههههه صح"])
        self.assertEqual(self.reached, [])

    def test_social_commands_are_known_and_do_not_clash(self):
        from zina.command_locks import KNOWN_COMMANDS
        from zina.group_controls import CONTENT_CONTROL_COMMANDS, TEXT_CONTROLS
        from zina.music import MUSIC_BARE_COMMANDS

        self.assertTrue(set(commands.SOCIAL_COMMANDS) <= set(KNOWN_COMMANDS))
        self.assertFalse(set(commands.SOCIAL_COMMANDS) & (set(TEXT_CONTROLS) | set(CONTENT_CONTROL_COMMANDS)))
        self.assertFalse(set(commands.SOCIAL_COMMANDS) & set(MUSIC_BARE_COMMANDS))


class PanelTests(SocialBase):
    def query(self, user_id=OWNER):
        message = SimpleNamespace(chat=SimpleNamespace(id=CHAT), edit_text=AsyncMock(), answer=AsyncMock())
        return SimpleNamespace(message=message, from_user=SimpleNamespace(id=user_id), bot=SimpleNamespace(),
                               answer=AsyncMock())

    async def press(self, action, user_id=OWNER, power=800):
        q = self.query(user_id)
        with (
            patch("zina.roles.power", new=AsyncMock(return_value=power)),
            patch.object(control, "_spawn", side_effect=lambda coro: coro.close()),
        ):
            await panel.handle_panel(q, action)
        return q

    async def test_panel_buttons_are_owner_bound_and_work(self):
        q = await self.press("social")
        markup = q.message.edit_text.await_args.kwargs["reply_markup"]
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertTrue(all(c.startswith(f"zina:{OWNER}:") for c in callbacks))
        self.assertIn(f"zina:{OWNER}:refresh", callbacks)
        self.assertIn("❌ نايا: معطّلة · اضغط للتفعيل", markup.inline_keyboard[0][0].text)
        self.assertIn("✅ متوسط", [b.text for b in markup.inline_keyboard[2]])
        self.assertIn("🟢 متصل", q.message.edit_text.await_args.args[0])

        q = await self.press("social:on")
        self.assertTrue(settings.is_enabled_cached(CHAT))
        markup = q.message.edit_text.await_args.kwargs["reply_markup"]
        self.assertIn("✅ نايا: مفعّلة · اضغط للتعطيل", markup.inline_keyboard[0][0].text)
        self.assertIn("تم تفعيل", q.message.answer.await_args.args[0])

        q = await self.press("social:level:quiet")
        self.assertEqual((await settings.get(CHAT)).activity_level, "quiet")
        self.assertIn("✅ هادئ", [b.text for b in q.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[2]])

        q = await self.press("social:level_info")
        self.assertIn("هادئ", q.answer.await_args.args[0])

        q = await self.press("social:off")
        self.assertFalse(settings.is_enabled_cached(CHAT))

        q = await self.press("social:level:crazy")
        self.assertIn("غير صالح", q.answer.await_args.args[0])
        q = await self.press("social:nope")
        self.assertIn("غير معروف", q.answer.await_args.args[0])

    async def test_panel_needs_owner_or_basic(self):
        q = await self.press("social:on", user_id=MEMBER, power=300)
        self.assertIn("لصاحب القروب والأساسي", q.answer.await_args.args[0])
        self.assertFalse(settings.is_enabled_cached(CHAT))


class ServiceTests(SocialBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.client = MagicMock()
        self.client.send_message = AsyncMock(return_value=SimpleNamespace(id=77))
        self.client.join_chat = AsyncMock()
        self.client.resolve_peer = AsyncMock()
        self.client.leave_chat = AsyncMock()
        self.bot = MagicMock()
        for name in ("get_chat_member", "unban_chat_member", "get_chat", "export_chat_invite_link",
                     "approve_chat_join_request", "promote_chat_member", "set_chat_administrator_custom_title"):
            setattr(self.bot, name, AsyncMock())
        self.more = [patch.object(service, "CLIENT", self.client), patch.object(service, "BOT", self.bot),
                     patch("zina.social.service.asyncio.sleep", new=AsyncMock())]
        for p in self.more:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.more):
            p.stop()
        await super().asyncTearDown()

    async def test_send_respects_limits(self):
        self.assertEqual(await service.send(CHAT, "هلا"), 77)
        self.client.send_message.assert_awaited_with(CHAT, "هلا", reply_to_message_id=None)
        await service.send(CHAT, "ثانية")
        service.asyncio.sleep.assert_awaited()                     # انتظرت بين الرسالتين بنفس القروب
        service._SENT_TIMES.extend([service.time.monotonic()] * config.MAX_MESSAGES_PER_MINUTE)
        self.assertIsNone(await service.send(OTHER_CHAT, "كثير"))   # حد الدقيقة لكل القروبات
        with patch.object(service, "READY", False):
            self.assertIsNone(await service.send(CHAT, "x"))
        self.assertIsNone(await service.send(CHAT, "   "))

    async def test_flood_wait_short_retry_long_pause(self):
        from pyrogram.errors import FloodWait

        self.client.send_message = AsyncMock(side_effect=[FloodWait(value=5), SimpleNamespace(id=1)])
        self.assertEqual(await service.send(CHAT, "هلا"), 1)
        self.client.send_message = AsyncMock(side_effect=FloodWait(value=600))
        self.assertIsNone(await service.send(OTHER_CHAT, "هلا"))
        self.assertGreater(service.PAUSED_UNTIL, service.time.monotonic())
        self.assertIsNone(await service.send(CHAT, "بعدها"))         # موقوفة مؤقتاً

    async def test_ensure_member_joins_and_promotes_with_minimum_rights(self):
        self.bot.get_chat_member.return_value = SimpleNamespace(status="left")
        self.bot.get_chat.return_value = SimpleNamespace(username="mygroup", invite_link=None)
        self.assertEqual(await service.ensure_member(CHAT), [])
        self.client.join_chat.assert_awaited_once_with("mygroup")
        self.bot.promote_chat_member.assert_awaited_once_with(CHAT, NAYA, can_manage_chat=True)
        self.assertIn(CHAT, service.MEMBER_READY)

    async def test_ensure_member_private_group_join_request_and_no_promote_right(self):
        from aiogram.exceptions import TelegramBadRequest
        from pyrogram.errors import InviteRequestSent

        self.bot.get_chat_member.return_value = SimpleNamespace(status="kicked")
        self.bot.get_chat.return_value = SimpleNamespace(username=None, invite_link=None)
        self.bot.export_chat_invite_link.return_value = "https://t.me/+abc"
        self.client.join_chat.side_effect = InviteRequestSent()
        self.bot.promote_chat_member.side_effect = TelegramBadRequest(method=MagicMock(), message="no rights")
        notes = await service.ensure_member(CHAT)
        self.bot.unban_chat_member.assert_awaited_once()
        self.bot.approve_chat_join_request.assert_awaited_once_with(CHAT, NAYA)
        self.assertTrue(any("إضافة مشرفين" in note for note in notes))

    async def test_ensure_member_skips_promote_when_already_admin(self):
        self.bot.get_chat_member.return_value = SimpleNamespace(status="administrator")
        await service.ensure_member(CHAT)
        self.client.join_chat.assert_not_awaited()
        self.bot.promote_chat_member.assert_not_awaited()

    async def test_start_reports_missing_settings_and_kill_switch(self):
        with patch.object(service, "READY", False), patch.dict(os.environ, {"SOCIAL_SESSION_STRING": ""}):
            self.assertFalse(await service.start(self.bot))
            self.assertIn("SOCIAL_SESSION_STRING", service.REASON)
        with patch.object(service, "READY", False), patch.dict(os.environ, {"SOCIAL_DISABLED": "1"}):
            self.assertFalse(await service.start(self.bot))
            self.assertIn("SOCIAL_DISABLED", service.REASON)

    async def test_broken_session_gives_clear_reason_without_opening_it(self):
        env = {"SOCIAL_SESSION_STRING": _real_session()[:280], "SESSION_STRING": "MUSIC", "API_ID": "1",
               "API_HASH": "h", "SOCIAL_DISABLED": "", "SOCIAL_SESSION_FILE": "/nonexistent/naya.txt"}
        with patch.object(service, "READY", False), patch.dict(os.environ, env), \
                patch("pyrogram.Client") as client_cls:
            self.assertFalse(await service.start(self.bot))
        client_cls.assert_not_called()
        self.assertIn("280 حرف والمفروض 362", service.REASON)

    async def test_refuses_music_assistant_session_without_opening_it(self):
        env = {"SOCIAL_SESSION_STRING": _real_session(), "SESSION_STRING": _real_session(), "API_ID": "1", "API_HASH": "h",
               "SOCIAL_DISABLED": ""}
        with patch.object(service, "READY", False), patch.dict(os.environ, env), \
                patch("pyrogram.Client") as client_cls:
            self.assertFalse(await service.start(self.bot))
        client_cls.assert_not_called()
        self.assertIn("مساعد الموسيقى", service.REASON)

    async def test_refuses_when_logged_in_account_is_the_assistant(self):
        env = {"SOCIAL_SESSION_STRING": _real_session(), "SESSION_STRING": "MUSIC", "API_ID": "1", "API_HASH": "h",
               "SOCIAL_DISABLED": ""}
        fake = MagicMock()
        fake.start = AsyncMock()
        fake.stop = AsyncMock()
        fake.get_me = AsyncMock(return_value=SimpleNamespace(id=6718096038, username="p5_9p"))
        with patch.object(service, "READY", False), patch.dict(os.environ, env), \
                patch("pyrogram.Client", return_value=fake):
            self.assertFalse(await service.start(self.bot))
            self.assertFalse(service.READY)
            self.assertIsNone(service.CLIENT)
        fake.stop.assert_awaited_once()
        self.assertIn("مساعد الموسيقى", service.REASON)

    async def test_starts_with_a_new_account(self):
        env = {"SOCIAL_SESSION_STRING": _real_session(), "SESSION_STRING": "MUSIC", "API_ID": "1", "API_HASH": "h",
               "SOCIAL_DISABLED": ""}
        fake = MagicMock()
        fake.start = AsyncMock()
        fake.get_me = AsyncMock(return_value=SimpleNamespace(id=8123, username="naya"))
        with patch.object(service, "READY", False), patch.object(service, "ME_ID", 0), \
                patch.dict(os.environ, env), patch("pyrogram.Client", return_value=fake) as client_cls:
            self.assertTrue(await service.start(self.bot))
            self.assertEqual(service.ME_ID, 8123)
            self.assertTrue(service.READY)
        self.assertFalse(client_cls.call_args.kwargs["no_updates"])     # المكالمات تحتاج التحديثات
        self.assertEqual(client_cls.call_args.kwargs["session_string"], _real_session())
        service.READY, service.CLIENT = False, None
        with patch.object(service, "ME_ID", 0), patch.dict(os.environ, {**env, "SOCIAL_VOICE_CALLS": "0"}), \
                patch("pyrogram.Client", return_value=fake) as client_cls:
            self.assertTrue(await service.start(self.bot))
        self.assertTrue(client_cls.call_args.kwargs["no_updates"])      # بدون مكالمات: بدون تحديثات (أخف)
        service.READY, service.CLIENT = False, None

    async def test_join_and_introduce_says_it_is_ai(self):
        self.bot.get_chat_member.return_value = SimpleNamespace(status="administrator")
        self.bot.send_message = AsyncMock()
        await control._join_and_introduce(self.bot, CHAT)
        text = self.client.send_message.await_args.args[1]
        self.assertIn("ذكاء اصطناعي", text)
        self.assertIn("مش إنسانة", text)
        self.bot.send_message.assert_not_awaited()


def _real_session():
    import base64
    import struct

    packed = struct.pack(">BI?256sQ?", 2, 12345, False, b"k" * 256, 8123, False)
    return base64.urlsafe_b64encode(packed).decode().rstrip("=")


class SessionCleaningTests(unittest.TestCase):
    def test_valid_session_length_and_common_paste_mistakes_are_fixed(self):
        good = _real_session()
        self.assertEqual(len(good), 362)
        self.assertEqual(config.session_problem(good), "")
        for pasted in (f"SOCIAL_SESSION_STRING={good}", f'"{good}"', f" {good[:100]}\n{good[100:]} ",
                       f"SOCIAL_SESSION_STRING=SOCIAL_SESSION_STRING={good}", f"“{good}”"):
            self.assertEqual(config.clean_session(pasted), good)

    def test_broken_sessions_explain_the_problem_in_arabic(self):
        good = _real_session()
        self.assertIn("ناقصة", config.session_problem(good[:300]))
        self.assertIn("300", config.session_problem(good[:300]))
        self.assertIn("زايدة", config.session_problem(good + "abc"))
        self.assertIn("Telethon", config.session_problem("1" + "A" * 352))
        self.assertIn("حروف غلط", config.session_problem("!" * 362))

    def test_session_file_is_used_when_env_is_missing_or_broken(self):
        good = _real_session()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "naya_session.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"SOCIAL_SESSION_STRING={good}\n")
            with patch.dict(os.environ, {"SOCIAL_SESSION_FILE": path, "SOCIAL_SESSION_STRING": ""}):
                self.assertEqual(config.session_string(), good)
            with patch.dict(os.environ, {"SOCIAL_SESSION_FILE": path, "SOCIAL_SESSION_STRING": good[:200]}):
                self.assertEqual(config.session_string(), good)
            with patch.dict(os.environ, {"SOCIAL_SESSION_FILE": os.path.join(folder, "none.txt"),
                                         "SOCIAL_SESSION_STRING": good[:200]}):
                self.assertEqual(config.session_string(), good[:200])

    def test_session_file_is_gitignored(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        self.assertIn("naya_session.txt", (root / ".gitignore").read_text(encoding="utf-8"))
        with patch.dict(os.environ, {"SOCIAL_SESSION_FILE": ""}):
            self.assertEqual(config.session_file(), str(root / "naya_session.txt"))     # جنب main.py


class StyleExamplesTests(unittest.TestCase):
    def test_style_examples_file_is_valid(self):
        import json
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "zina" / "social" / "data" / "style_examples.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(data["examples"]), {"joking", "confident", "boundaries", "warm"})
        self.assertEqual(sum(len(v) for v in data["examples"].values()), 30)
        laughing = ("😂", "🤣", "😆", "هههه")
        self.assertFalse(any(mark in line for line in data["examples"]["boundaries"] for mark in laughing))


if __name__ == "__main__":
    unittest.main()
