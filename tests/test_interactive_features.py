import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import db, handlers, member_replies, owner_commands, whispers


class InteractiveReplyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "reply.sqlite3"))
        self.db_patch.start()
        await db.init_db()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()
        owner_commands.pending_normal_replies.clear()
        owner_commands.pending_special_replies.clear()
        member_replies.pending_replies.clear()

    @staticmethod
    def message(text, *, user_id=11, chat_id=-100123, **kwargs):
        base = {
            "text": text, "caption": None, "photo": None, "video": None, "video_note": None, "animation": None,
            "document": None, "audio": None, "voice": None, "sticker": None,
            "chat": SimpleNamespace(id=chat_id, type="supergroup", title="مجموعة الاختبار", username=None),
            "from_user": SimpleNamespace(id=user_id, is_bot=False, full_name="مستخدم الاختبار", username="tester"),
            "reply_to_message": None, "bot": SimpleNamespace(), "reply": AsyncMock(), "answer": AsyncMock(),
        }
        base.update(kwargs)
        return SimpleNamespace(**base)

    async def test_default_word_reactions_seed_the_requested_group_triggers(self):
        from zina.handlers import DEFAULT_WORD_REACTIONS, _word_reactions_for_chat

        with patch.dict(handlers._word_reaction_cache, {}, clear=True):
            rows = await _word_reactions_for_chat(-100123)
        saved = dict(rows)
        for keyword, emoji in DEFAULT_WORD_REACTIONS:
            self.assertEqual(saved[keyword], emoji)
        self.assertEqual(
            await db.one("SELECT COUNT(*) FROM word_reactions WHERE chat_id=?", (-100123,)),
            (len(DEFAULT_WORD_REACTIONS),),
        )

    async def test_additive_migrations_upgrade_existing_reply_and_whisper_tables(self):
        old_path = Path(self.tmp.name) / "legacy.sqlite3"
        connection = sqlite3.connect(old_path)
        connection.executescript("""
            CREATE TABLE whispers(
                id INTEGER PRIMARY KEY,group_id INTEGER,sender_id INTEGER,recipient_id INTEGER,
                sender_name TEXT,sender_username TEXT,recipient_name TEXT,recipient_username TEXT,
                state TEXT,content_type TEXT,text_content TEXT,media_file_id TEXT,caption TEXT,
                pending_content_type TEXT,pending_text TEXT,pending_media_file_id TEXT,pending_caption TEXT,
                notification_message_id INTEGER,read_message_id INTEGER,sent_at REAL,read_at REAL,
                expires_at REAL,created_at TEXT,updated_at TEXT
            );
            CREATE TABLE filters(chat_id INTEGER,keyword TEXT,answer TEXT,PRIMARY KEY(chat_id,keyword));
            CREATE TABLE special_replies(
                chat_id INTEGER,keyword TEXT,answer TEXT,created_by INTEGER,
                created_at TEXT,PRIMARY KEY(chat_id,keyword)
            );
            CREATE TABLE stats(chat_id INTEGER,user_id INTEGER,messages INTEGER DEFAULT 0,PRIMARY KEY(chat_id,user_id));
            CREATE TABLE game_sessions(
                id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,game_name TEXT,question TEXT,
                answer TEXT,created_by INTEGER,winner_id INTEGER,reward INTEGER,status TEXT,
                expires_at REAL,created_at TEXT,completed_at TEXT
            );
            INSERT INTO stats(chat_id,user_id,messages) VALUES(-100,11,9);
            INSERT INTO whispers(id,group_id,sender_id,recipient_id,state) VALUES(1,-100,11,22,'sent');
        """)
        connection.commit()
        connection.close()
        with patch.object(db, "DB_PATH", str(old_path)):
            await db.init_db()
            whisper_columns = {row[1] for row in await db.all_rows("PRAGMA table_info(whispers)")}
            filter_columns = {row[1] for row in await db.all_rows("PRAGMA table_info(filters)")}
            special_columns = {row[1] for row in await db.all_rows("PRAGMA table_info(special_replies)")}
            stats_columns = {row[1] for row in await db.all_rows("PRAGMA table_info(stats)")}
            game_columns = {row[1] for row in await db.all_rows("PRAGMA table_info(game_sessions)")}
            self.assertTrue({"options_json", "message_id"}.issubset(game_columns))
            self.assertTrue({"group_name", "entities_json", "pending_entities_json"}.issubset(whisper_columns))
            self.assertTrue({"content_type", "media_file_id", "caption"}.issubset(filter_columns))
            self.assertIn("responses_per_trigger", special_columns)
            self.assertTrue({"photos", "comments"}.issubset(stats_columns))
            self.assertEqual(await db.one("SELECT messages,photos,comments FROM stats WHERE chat_id=-100 AND user_id=11"), (9, 0, 0))
            self.assertEqual((await db.one("SELECT state FROM whispers WHERE id=1"))[0], "sent")

    async def test_normal_reply_addition_prompts_for_key_then_accepts_media(self):
        start = self.message(".اضف رد")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)):
            await owner_commands.add_normal_reply(start)
            keyword = self.message("تحية")
            await owner_commands.continue_normal_reply(keyword)
            media = self.message(
                None, document=SimpleNamespace(file_id="doc-id", mime_type="application/pdf"),
                caption="ملف الرد",
            )
            await owner_commands.continue_normal_reply(media)
        record = await db.one(
            "SELECT answer,content_type,media_file_id,caption FROM filters WHERE chat_id=? AND keyword=?",
            (-100123, "تحية"),
        )
        self.assertEqual(record, ("", "document", "doc-id", "ملف الرد"))
        start.reply.assert_awaited_once()
        self.assertIn("اسم الرد", start.reply.await_args.args[0])

    async def test_special_reply_add_command_pattern_accepts_plain_and_dotted_commands(self):
        self.assertRegex(".اضف رد مميز تحية", owner_commands.SPECIAL_REPLY_ADD_PATTERN)
        self.assertRegex("اضف رد مميز", owner_commands.SPECIAL_REPLY_ADD_PATTERN)

    async def test_general_reply_commands_start_the_existing_add_flows(self):
        normal = self.message("اضف رد عام")
        special = self.message("اضف رد مميز عام")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)), \
                patch.object(owner_commands, "power", new=AsyncMock(return_value=600)):
            await owner_commands.add_normal_reply(normal)
            await owner_commands.add_special_reply(special)
        self.assertEqual(owner_commands.pending_normal_replies[(-100123, 11)]["stage"], "keyword")
        self.assertEqual(owner_commands.pending_special_replies[(-100123, 11)]["stage"], "keyword")
        owner_commands.pending_normal_replies.clear()
        owner_commands.pending_special_replies.clear()

    async def test_general_normal_and_special_reply_commands_strip_the_scope_word(self):
        normal = self.message("اضف رد عام سلام = أهلاً")
        special = self.message("اضف رد مميز عام تحية = مرحباً")
        # A group owner (not a developer) keeps the old behaviour: saved for the group.
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)), \
                patch.object(owner_commands, "power", new=AsyncMock(return_value=600)):
            await owner_commands.add_normal_reply(normal)
            await owner_commands.add_special_reply(special)

        self.assertEqual(
            await db.one("SELECT keyword,answer FROM filters WHERE chat_id=?", (-100123,)),
            ("سلام", "أهلاً"),
        )
        self.assertEqual(
            await db.one("SELECT keyword,answer FROM special_replies WHERE chat_id=?", (-100123,)),
            ("تحية", "مرحباً"),
        )

    async def test_developer_general_replies_are_stored_for_all_groups_and_match_everywhere(self):
        normal = self.message("اضف رد عام سلام = أهلاً عام")
        special = self.message("اضف رد مميز عام تحية = مرحباً عام")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)), \
                patch.object(owner_commands, "power", new=AsyncMock(return_value=900)):
            await owner_commands.add_normal_reply(normal)
            await owner_commands.add_special_reply(special)
        self.assertEqual(await db.one("SELECT keyword,answer FROM filters WHERE chat_id=0"), ("سلام", "أهلاً عام"))
        self.assertEqual(
            await db.one("SELECT keyword,answer FROM special_replies WHERE chat_id=0"), ("تحية", "مرحباً عام")
        )
        self.assertEqual(await db.one("SELECT COUNT(*) FROM filters WHERE chat_id=-100123"), (0,))
        self.assertIn("كل المجموعات", normal.reply.await_args.args[0])
        # Saved-trigger detection sees the global replies in any other group.
        self.assertTrue(await handlers._is_saved_reply_trigger(-100999, "سلام"))
        self.assertTrue(await handlers._is_saved_reply_trigger(-100999, "يا تحية الصباح"))
        listed, _ = await owner_commands._reply_list_page(-100999, "special", 0, 11)
        self.assertIn("🌐", listed)
        self.assertIn("تحية", listed)

    async def test_general_special_reply_wizard_saves_under_global_scope(self):
        start = self.message("اضف رد مميز عام")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)), \
                patch.object(owner_commands, "power", new=AsyncMock(return_value=1000)):
            await owner_commands.add_special_reply(start)
            await owner_commands.continue_special_reply(self.message("هلا"))
            await owner_commands.continue_special_reply(self.message("هلا والله"))
            query = SimpleNamespace(
                data="sr:done:-100123:11", from_user=SimpleNamespace(id=11),
                message=SimpleNamespace(chat=SimpleNamespace(id=-100123), edit_text=AsyncMock(), answer=AsyncMock()),
                bot=SimpleNamespace(), answer=AsyncMock(),
            )
            await owner_commands.special_reply_flow_callback(query)
            query.data = "sr:count:-100123:11:1"
            await owner_commands.special_reply_flow_callback(query)
        self.assertEqual(await db.one("SELECT keyword FROM special_replies WHERE chat_id=0"), ("هلا",))
        self.assertEqual(await db.one("SELECT COUNT(*) FROM special_replies WHERE chat_id=-100123"), (0,))

    async def test_group_reply_wins_over_global_and_dev_can_delete_global(self):
        await db.execute("INSERT INTO filters(chat_id,keyword,answer) VALUES(0,'سلام','عام')")
        await db.execute("INSERT INTO filters(chat_id,keyword,answer) VALUES(-100123,'سلام','محلي')")
        row = await db.one(
            "SELECT answer FROM filters WHERE chat_id IN (?,0) AND keyword=? ORDER BY chat_id=0 LIMIT 1",
            (-100123, "سلام"),
        )
        self.assertEqual(row, ("محلي",))
        delete = self.message("حذف رد عام سلام")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)), \
                patch.object(owner_commands, "power", new=AsyncMock(return_value=900)):
            await owner_commands.delete_normal_reply(delete)
        self.assertEqual(await db.one("SELECT COUNT(*) FROM filters WHERE chat_id=0"), (0,))
        self.assertEqual(await db.one("SELECT COUNT(*) FROM filters WHERE chat_id=-100123"), (1,))

    async def test_delete_custom_alias_accepts_delete_and_clear_forms(self):
        await db.execute(
            "INSERT INTO command_aliases(chat_id,alias,command,created_by) VALUES(?,?,?,?)",
            (-100123, "اختصار", "الأوامر", 11),
        )
        message = self.message("حذف امر اختصار")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)):
            await owner_commands.delete_custom_alias(message)
        self.assertEqual(await db.one("SELECT COUNT(*) FROM command_aliases WHERE chat_id=?", (-100123,)), (0,))
        self.assertIn("حذف الاختصار", message.reply.await_args.args[0])

    async def test_markdown_reply_add_and_list_accept_plain_commands(self):
        command = self.message("اضف رد ماركداون ترحيب = **أهلاً**")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)):
            await owner_commands.add_markdown_reply(command)
        self.assertEqual(
            await db.one(
                "SELECT keyword,answer FROM markdown_replies WHERE chat_id=?",
                (-100123,),
            ),
            ("ترحيب", "**أهلاً**"),
        )
        self.assertEqual(await db.one("SELECT COUNT(*) FROM filters WHERE chat_id=?", (-100123,)), (0,))
        self.assertRegex("اضف رد ماركداون ترحيب = **أهلاً**", owner_commands.MARKDOWN_REPLY_ADD_PATTERN)
        self.assertRegex("مسح رد ماركداون ترحيب", owner_commands.MARKDOWN_REPLY_DELETE_PATTERN)
        self.assertNotRegex("اضف رد ماركداون ترحيب = **أهلاً**", owner_commands.NORMAL_REPLY_ADD_PATTERN)
        listed, _keyboard = await owner_commands._reply_list_page(-100123, "markdown", 0, 11)
        self.assertIn("ترحيب", listed)
        self.assertIn("**أهلاً**", listed)

        delete = self.message("مسح رد ماركداون ترحيب")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)):
            await owner_commands.delete_markdown_reply(delete)
        self.assertEqual(await db.one("SELECT COUNT(*) FROM markdown_replies WHERE chat_id=?", (-100123,)), (0,))

    async def test_special_replies_keep_up_to_ten_and_offer_per_message_count(self):
        command = self.message(".اضف رد مميز تحية")
        with patch.object(owner_commands, "require_owner_basic", new=AsyncMock(return_value=True)):
            await owner_commands.add_special_reply(command)
            content = self.message("أهلاً وسهلاً")
            await owner_commands.continue_special_reply(content)
        state = owner_commands.pending_special_replies[(-100123, 11)]
        self.assertEqual(len(state["items"]), 1)
        self.assertEqual(
            [b.text for row in content.reply.await_args.kwargs["reply_markup"].inline_keyboard for b in row],
            ["🟢 إضافة رد", "🔴 تم"],
        )
        query = SimpleNamespace(
            data="sr:done:-100123:11", from_user=SimpleNamespace(id=11),
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-100123), edit_text=AsyncMock(), answer=AsyncMock(),
            ),
            bot=SimpleNamespace(), answer=AsyncMock(),
        )
        with patch.object(owner_commands, "power", new=AsyncMock(return_value=1000)):
            await owner_commands.special_reply_flow_callback(query)
            query.data = "sr:count:-100123:11:1"
            await owner_commands.special_reply_flow_callback(query)
        answer, count = await db.one(
            "SELECT answer,responses_per_trigger FROM special_replies WHERE chat_id=? AND keyword=?",
            (-100123, "تحية"),
        )
        decoded = json.loads(answer)
        self.assertEqual(len(decoded["__zeena_special_v1"]), 1)
        self.assertEqual(count, 1)
        self.assertNotIn((-100123, 11), owner_commands.pending_special_replies)

    async def test_add_my_reply_without_quoted_message_creates_profile_card_and_key(self):
        command = self.message("اضف ردي")
        with patch.object(member_replies, "_member_replies_enabled", new=AsyncMock(return_value=True)):
            await member_replies.add_member_reply(command)
        self.assertIn("كلمة الرد", command.reply.await_args.args[0])
        keyword_message = self.message("من أنا؟")
        await member_replies.save_member_reply_keyword(keyword_message)
        row = await db.one(
            "SELECT keyword,content_type,content,caption FROM member_replies WHERE chat_id=? AND user_id=?",
            (-100123, 11),
        )
        self.assertEqual(row[:2], ("من أنا؟", "profile"))
        self.assertEqual(row[2], "11")
        self.assertEqual(json.loads(row[3]), {"name": "مستخدم الاختبار", "username": "tester"})

    async def test_help_opens_the_paginated_commands_menu(self):
        message = SimpleNamespace(answer=AsyncMock())
        await handlers.help_command(message)
        message.answer.assert_awaited_once()
        text = message.answer.await_args.args[0]
        self.assertIn("دليل أوامر زينا", text)
        keyboard = message.answer.await_args.kwargs["reply_markup"]
        callbacks = {
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        }
        self.assertIn("cmdmenu:0:n:prot", callbacks)
        self.assertIn("cmdmenu:0:n:feat", callbacks)
        self.assertIn("cmdmenu:0:n:dev", callbacks)        # يظهر للكل، والضغط لغير المطورين يعطي تنبيه

    async def test_whisper_uses_same_configured_groq_client_as_general_ai(self):
        from zina import extra

        self.assertIs(whispers._AI, extra._ai)
        self.assertEqual(whispers._AI_MODEL, extra._ai_model)

    async def test_random_whisper_works_with_a_local_fallback_when_groq_is_not_configured(self):
        message = self.message("اهمسلي")
        with (
            patch.object(whispers, "_AI", None),
            patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_ai_enabled_for_whispers", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_rate_allowed", new=AsyncMock(return_value=True)),
        ):
            await whispers.send_random_whisper(message)
        message.reply.assert_awaited_once()
        message.answer.assert_not_awaited()
        button = message.reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        card_id = int(button.callback_data.rsplit(":", 1)[1])
        row = await db.one(
            "SELECT requester_id,text_content FROM random_whisper_cards WHERE id=?",
            (card_id,),
        )
        self.assertEqual(row[0], message.from_user.id)
        self.assertIn(row[1], whispers._RANDOM_WHISPER_FALLBACKS)

    async def test_random_whisper_respects_ai_toggle_before_using_rate_limit(self):
        message = self.message("اهمسلي")
        with (
            patch.object(whispers, "_AI", object()),
            patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_ai_enabled_for_whispers", new=AsyncMock(return_value=False)),
            patch.object(whispers, "_rate_allowed", new=AsyncMock()) as rate_allowed,
        ):
            await whispers.send_random_whisper(message)
        self.assertIn("متوقف", message.answer.await_args.args[0])
        rate_allowed.assert_not_awaited()

    async def test_random_whisper_falls_back_to_a_sanaani_card_when_groq_fails(self):
        ai = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(
                create=AsyncMock(side_effect=RuntimeError("temporary Groq failure"))
            ))
        )
        message = self.message("اهمسلي")
        with (
            patch.object(whispers, "_AI", ai),
            patch.object(whispers, "_ai_enabled_for_whispers", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_rate_allowed", new=AsyncMock(return_value=True)),
        ):
            await whispers.send_random_whisper(message)

        self.assertIn("همستك السرية جاهزة", message.reply.await_args.args[0])
        button = message.reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.text, "👁️ رؤية الهمسة")
        card_id = int(button.callback_data.rsplit(":", 1)[1])
        row = await db.one(
            "SELECT requester_id,text_content FROM random_whisper_cards WHERE id=?",
            (card_id,),
        )
        self.assertEqual(row[0], 11)
        self.assertIn(row[1], whispers._RANDOM_WHISPER_FALLBACKS)

    async def test_random_whisper_is_ai_generated_and_hidden_in_a_requester_only_alert(self):
        ai = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=AsyncMock(return_value=SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="يا زين ضحكتك، عاد قلبي من شافها قال ذلحين بنسكن صنعاء!"))]
                    ))
                )
            )
        )
        message = self.message("اهمسلي", bot=SimpleNamespace(send_message=AsyncMock()))
        with (
            patch.object(whispers, "_AI", ai),
            patch.object(whispers, "_ai_enabled_for_whispers", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_whispers_enabled", new=AsyncMock(return_value=True)),
            patch.object(whispers, "_rate_allowed", new=AsyncMock(return_value=True)),
        ):
            await whispers.send_random_whisper(message)

        ai.chat.completions.create.assert_awaited_once()
        message.bot.send_message.assert_not_awaited()
        reply = message.reply.await_args
        self.assertIn("همستك السرية جاهزة", reply.args[0])
        button = reply.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.text, "👁️ رؤية الهمسة")
        card_id = int(button.callback_data.split(":")[-1])
        row = await db.one(
            "SELECT chat_id,requester_id,text_content FROM random_whisper_cards WHERE id=?",
            (card_id,),
        )
        self.assertEqual(row, (-100123, 11, "يا زين ضحكتك، عاد قلبي من شافها قال ذلحين بنسكن صنعاء!"))

        owner_query = SimpleNamespace(
            data=button.callback_data,
            message=SimpleNamespace(chat=SimpleNamespace(id=-100123, type="supergroup")),
            from_user=SimpleNamespace(id=11),
            answer=AsyncMock(),
        )
        await whispers.whisper_callback(owner_query)
        owner_query.answer.assert_awaited_once_with(
            "يا زين ضحكتك، عاد قلبي من شافها قال ذلحين بنسكن صنعاء!",
            show_alert=True,
        )

        other_query = SimpleNamespace(
            data=button.callback_data,
            message=SimpleNamespace(chat=SimpleNamespace(id=-100123, type="supergroup")),
            from_user=SimpleNamespace(id=22),
            answer=AsyncMock(),
        )
        await whispers.whisper_callback(other_query)
        other_query.answer.assert_awaited_once_with("هذه الهمسة لصاحب الطلب فقط 🤫", show_alert=True)

    async def test_settings_keyboard_buttons_are_owner_scoped(self):
        keyboard = member_replies._personal_reply_keyboard(-100123, 11, enabled=True, with_photo=False)
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertEqual(callbacks, ["mr:-100123:11:enabled:0", "mr:-100123:11:photo:1"])


if __name__ == "__main__":
    unittest.main()
