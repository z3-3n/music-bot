import sqlite3
import unittest
from itertools import pairwise
from types import SimpleNamespace

from zina.command_locks import normalize_command
from zina.community import parse_giveaway_payload
from zina.db import SCHEMA
from zina.extra import AI_TOGGLE_PATTERN
from zina.handlers import (
    FEATURE_PANEL_SETTINGS,
    contains_link,
    settings_keyboard,
    submenu_keyboard,
)
from zina.owner_commands import (
    CLEARABLE_LISTS,
    NORMAL_REPLY_ADD_PATTERN,
    NORMAL_REPLY_DELETE_PATTERN,
    PURGE_PATTERN,
    parse_active_members_limit,
    parse_purge_default_count,
)
from zina.polls import parse_poll_payload, parse_quiz_payload
from zina.reply_templates import markdown_to_html
from zina.roles import (
    ROLE_POWER,
    can_change_group_role,
    can_unlock_command,
    effective_power,
)


class ZinaCoreTests(unittest.TestCase):
    def test_rank_hierarchy(self):
        ranks = ["مطور ثانوي", "مطور", "مالك المجموعة", "اساسي", "مالك اساسي", "مالك", "منشئ", "مدير", "ادمن", "مميز"]
        for higher, lower in pairwise(ranks):
            with self.subTest(higher=higher, lower=lower):
                if (higher, lower) == ("مالك المجموعة", "اساسي"):
                    # Project rule: Basic has the same owner-level power as group owner.
                    self.assertEqual(ROLE_POWER[higher], ROLE_POWER[lower])
                else:
                    self.assertGreater(ROLE_POWER[higher], ROLE_POWER[lower])

    def test_exemption_is_not_a_rank_and_grants_no_power(self):
        self.assertNotIn("استثناء", ROLE_POWER)
        self.assertEqual(effective_power(0, "استثناء"), 0)
        self.assertEqual(effective_power(300, "استثناء"), 300)
        self.assertEqual(effective_power(300, "مدير"), ROLE_POWER["مدير"])

    def test_original_group_creator_can_assign_and_manage_basic_rank(self):
        self.assertTrue(can_change_group_role(800, 0, "اساسي", True, False))
        self.assertTrue(can_change_group_role(800, 800, "مدير", True, True))
        self.assertFalse(can_change_group_role(800, 800, "اساسي", True, True))

    def test_non_creator_cannot_assign_basic_even_with_higher_power(self):
        self.assertFalse(can_change_group_role(1100, 0, "اساسي", False, False))
        self.assertFalse(can_change_group_role(800, 800, "مدير", False, True))

    def test_unlock_requires_locked_role_or_higher(self):
        self.assertTrue(can_unlock_command(ROLE_POWER["مالك المجموعة"], "مالك المجموعة"))
        self.assertTrue(can_unlock_command(ROLE_POWER["مطور"], "مالك اساسي"))
        self.assertFalse(can_unlock_command(ROLE_POWER["مالك اساسي"], "مطور"))
        self.assertFalse(can_unlock_command(ROLE_POWER["مدير"], "مالك المجموعة"))
        self.assertFalse(can_unlock_command(ROLE_POWER["مالك المجموعة"], "unknown-role"))

    def test_ai_toggle_commands(self):
        for command in (
            ".تشغيل الذكاء",
            ".ايقاف الذكاء",
            ".تشغيل الذكاء للكل",
            ".ايقاف الذكاء للكل",
            ".تشغيل الذكاء للجميع",
            ".ايقاف الذكاء للجميع",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(AI_TOGGLE_PATTERN.fullmatch(command))
        self.assertIsNone(AI_TOGGLE_PATTERN.fullmatch("تشغيل الذكاء"))
        self.assertIsNone(AI_TOGGLE_PATTERN.fullmatch(".تشغيل الذكاء لل الكل"))

    def test_active_members_limit_validation(self):
        self.assertEqual(parse_active_members_limit(".ضع عدد المتفاعلين 25"), 25)
        self.assertEqual(parse_active_members_limit(".ضع عدد المتفاعلين 1"), 1)
        self.assertEqual(parse_active_members_limit(".ضع عدد المتفاعلين 100"), 100)
        for value in (0, 101, -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_active_members_limit(f".ضع عدد المتفاعلين {value}")
        with self.assertRaises(ValueError):
            parse_active_members_limit(".ضع عدد المتفاعلين كثير")

    def test_purge_default_count_validation(self):
        self.assertEqual(parse_purge_default_count(".ضع عدد المسح 20"), 20)
        self.assertEqual(parse_purge_default_count(".ضع عدد المسح 1"), 1)
        self.assertEqual(parse_purge_default_count(".ضع عدد المسح 100"), 100)
        for value in (0, 101, -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_purge_default_count(f".ضع عدد المسح {value}")
        with self.assertRaises(ValueError):
            parse_purge_default_count(".ضع عدد المسح كثير")
    def test_owner_reply_and_purge_command_patterns(self):
        import re
        self.assertIsNotNone(re.match(NORMAL_REPLY_ADD_PATTERN, ".اضف رد مرحبا = أهلاً"))
        self.assertIsNotNone(re.match(NORMAL_REPLY_DELETE_PATTERN, ".حذف رد مرحبا"))
        self.assertIsNotNone(re.match(NORMAL_REPLY_DELETE_PATTERN, ".مسح رد مرحبا"))
        self.assertIsNotNone(re.fullmatch(PURGE_PATTERN, ".امسح"))
        self.assertEqual(re.fullmatch(PURGE_PATTERN, ".مسح 25").group(1), "25")
        self.assertIsNone(re.fullmatch(PURGE_PATTERN, ".مسح كثير"))

    def test_command_lock_normalizes_telegram_mentions(self):
        self.assertEqual(normalize_command("/stats@ZeenaBot"), "stats")
        self.assertEqual(normalize_command(".نكتة"), "نكتة")
        self.assertEqual(normalize_command("  /settings@my_bot extra words"), "settings extra words")
        self.assertEqual(normalize_command(".run   --safe"), "run --safe")
        self.assertEqual(normalize_command(""), "")

    def test_link_detection_in_text_and_hidden_entities(self):
        self.assertTrue(contains_link("visit https://example.com"))
        self.assertTrue(contains_link("open this", [SimpleNamespace(type="text_link")]))
        self.assertTrue(contains_link("t.me/example"))
        self.assertTrue(contains_link("telegram.me/example"))
        self.assertFalse(contains_link("رسالة عادية بدون رابط"))

    def test_supported_owner_clear_lists_are_scoped(self):
        self.assertEqual(CLEARABLE_LISTS["الردود"][0], "filters")
        self.assertEqual(CLEARABLE_LISTS["ردود الماركداون"][0], "markdown_replies")
        self.assertEqual(CLEARABLE_LISTS["الصوتيات"][0], "audios")
        self.assertEqual(CLEARABLE_LISTS["عدد المسح"], ("feature_settings", "feature", "purge_default_count"))
        self.assertEqual(CLEARABLE_LISTS["المالكين الأساسيين"], ("roles", "role", "مالك اساسي"))
        self.assertEqual(CLEARABLE_LISTS["المستثنين"], ("exemptions", None, None))
        self.assertEqual(CLEARABLE_LISTS["المنشئين"], ("roles", "role", "منشئ"))
        self.assertEqual(CLEARABLE_LISTS["المطورين"], ("roles", "role", "مطور"))
        self.assertEqual(CLEARABLE_LISTS["المطورين الثانويين"], ("roles", "role", "مطور ثانوي"))

    def test_markdown_to_html_safe_formatting(self):
        rendered = markdown_to_html("**bold** *italic* _under_ `code` [site](https://example.com)")
        self.assertIn("<b>bold</b>", rendered)
        self.assertIn("<i>italic</i>", rendered)
        self.assertIn("<code>code</code>", rendered)
        self.assertIn('<a href="https://example.com">site</a>', rendered)
        linked_query = markdown_to_html("[site](https://example.com?a=1&b=2)")
        self.assertIn('<a href="https://example.com?a=1&amp;b=2">site</a>', linked_query)
        self.assertNotIn("&amp;amp;", linked_query)
        self.assertNotIn("<script>", markdown_to_html("<script>alert(1)</script>"))
        self.assertIn("&lt;script&gt;", markdown_to_html("<script>alert(1)</script>"))

    def test_poll_payload_validation(self):
        question, options = parse_poll_payload("سؤال؟ | نعم | لا")
        self.assertEqual(question, "سؤال؟")
        self.assertEqual(options, ["نعم", "لا"])
        with self.assertRaises(ValueError):
            parse_poll_payload("سؤال؟ | نعم")
        with self.assertRaises(ValueError):
            parse_poll_payload("| نعم | لا")

    def test_giveaway_payload_validation(self):
        self.assertEqual(parse_giveaway_payload("هدية | 30 | 2"), ("هدية", 30, 2))
        with self.assertRaises(ValueError):
            parse_giveaway_payload("هدية | 0 | 2")
        with self.assertRaises(ValueError):
            parse_giveaway_payload("هدية | عشر | 2")

    def test_quiz_payload_validation(self):
        question, options = parse_quiz_payload("عاصمة اليمن؟ | صنعاء | عدن | تعز")
        self.assertEqual(question, "عاصمة اليمن؟")
        self.assertEqual(options, ["صنعاء", "عدن", "تعز"])
        with self.assertRaises(ValueError):
            parse_quiz_payload("سؤال | صحيح")

    def test_settings_categories_are_grouped_and_route_to_real_submenus(self):
        keyboard = settings_keyboard((1, 0, 1))
        category_rows = keyboard.inline_keyboard[:7]
        self.assertTrue(all(len(row) == 2 for row in category_rows))
        self.assertEqual(
            {button.callback_data for row in category_rows for button in row},
            {
                "zina:0:security", "zina:0:moderation", "zina:0:roles", "zina:0:rules",
                "zina:0:responses", "zina:0:welcome", "zina:0:links", "zina:0:ai",
                "zina:0:fun", "zina:0:points", "zina:0:locks", "zina:0:stats",
                "zina:0:features", "zina:0:alerts",
            },
        )

    def test_root_settings_remove_duplicate_quick_switch_rows(self):
        keyboard = settings_keyboard((1, 0, 1), owner_id=55)
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertFalse(any(":toggle:" in callback for callback in callbacks))
        self.assertEqual(len(keyboard.inline_keyboard), 9)      # 7 أقسام + نايا + تحديث
        self.assertIn("zina:55:social", callbacks)

        enabled = submenu_keyboard("welcome", (1, 1, 0), owner_id=55)
        disabled = submenu_keyboard("welcome", (0, 1, 0), owner_id=55)
        self.assertIn("✅ الترحيب: مفعّل", enabled.inline_keyboard[0][0].text)
        self.assertIn("❌ الترحيب: معطّل", disabled.inline_keyboard[0][0].text)

    def test_ai_submenu_shows_state_with_clear_green_and_red_labels(self):
        enabled = submenu_keyboard("ai", (1, 1, 0), ai_enabled=True, owner_id=55)
        disabled = submenu_keyboard("ai", (1, 1, 0), ai_enabled=False, owner_id=55)
        enabled_labels = [button.text for row in enabled.inline_keyboard for button in row]
        disabled_labels = [button.text for row in disabled.inline_keyboard for button in row]
        self.assertIn("✅ الذكاء يعمل", enabled_labels)
        self.assertIn("⛔ إيقاف الذكاء", enabled_labels)
        self.assertIn("▶️ تشغيل الذكاء", disabled_labels)
        self.assertIn("✅ الذكاء متوقف", disabled_labels)

    def test_feature_settings_submenu_lists_every_group_toggle_with_correct_state(self):
        feature_state = {key: default for key, _label, default in FEATURE_PANEL_SETTINGS}
        feature_state["member_replies"] = True
        keyboard = submenu_keyboard("features", (1, 0, 0), feature_state=feature_state, owner_id=55)
        buttons = [button for row in keyboard.inline_keyboard for button in row]
        callbacks = {button.callback_data for button in buttons if button.callback_data}
        self.assertTrue({
            callback
            for key, _label, _default in FEATURE_PANEL_SETTINGS
            for callback in (f"zina:55:feature_set:{key}:0", f"zina:55:feature_set:{key}:1")
        }.issubset(callbacks))
        labels = [button.text for button in buttons]
        self.assertIn("✅ مفعّل ردود الأعضاء", labels)
        self.assertIn("تفعيل التشويش التلقائي", labels)
        self.assertIn("تعطيل الهمس", labels)

    def test_owner_alerts_submenu_shows_current_state(self):
        enabled = submenu_keyboard("alerts", (1, 1, 0), alert_enabled=True)
        disabled = submenu_keyboard("alerts", (1, 1, 0), alert_enabled=False)
        enabled_labels = [button.text for row in enabled.inline_keyboard for button in row]
        disabled_labels = [button.text for row in disabled.inline_keyboard for button in row]
        self.assertIn("✅ تنبيهات المالك: مفعّل · اضغط للتعطيل", enabled_labels)
        self.assertIn("❌ تنبيهات المالك: معطّل · اضغط للتفعيل", disabled_labels)

    def test_database_schema_initializes(self):
        connection = sqlite3.connect(":memory:")
        try:
            connection.executescript(SCHEMA)
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            for table in (
                "groups_cfg", "roles", "warns", "filters", "points", "stats",
                "audit", "votes", "poll_registry", "command_locks", "content_locks", "mute_permission_snapshots", "ai_settings",
                "giveaways", "giveaway_entries", "command_aliases", "word_reactions",
                "special_replies", "markdown_replies", "audios", "feature_settings",
                "points_ledger", "game_sessions", "ai_messages", "member_replies",
                "member_reply_settings", "user_group_directory", "whispers", "xo_games",
            ):
                self.assertIn(table, tables)
            poll_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(poll_registry)")
            }
            self.assertTrue({
                "poll_id", "chat_id", "message_id", "question", "options_json",
                "poll_type", "correct_option_id", "created_by",
            }.issubset(poll_columns))
            directory_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(user_group_directory)")
            }
            self.assertTrue({"chat_id", "user_id", "username", "display_name"}.issubset(directory_columns))
            vote_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(votes)")
            }
            self.assertTrue({"chat_id", "poll_id", "user_id", "option_id"}.issubset(vote_columns))
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
