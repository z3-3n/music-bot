"""لوحة الأوامر الجديدة: ملوّنة، 7 أقسام بالرتب + ميزات زينا + زر المطور، وكل أمر داخل قسمه."""
import datetime
import re
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import methods as M
from aiogram.types import CallbackQuery, Message, Update, User

from dispatcher_harness import GROUP, OWNER_ID, DispatcherHarness
from zina import command_menu as cm
from zina.command_locks import CONTENT_LOCK_TYPES, KNOWN_COMMANDS

OWNER = User(id=OWNER_ID, is_bot=False, first_name="Owner")


def _buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


class MenuStructureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cm._REPORT_URL = None

    async def test_home_order_colors_and_long_buttons(self):
        markup = await cm.home_markup(7)
        rows = markup.inline_keyboard
        texts = [b.text for b in _buttons(markup)]
        self.assertEqual(texts[:7], ["🛡 1. أوامر الحماية", "👮 2. أوامر الادمنية", "🧑‍💼 3. أوامر المدراء",
                                     "👑 4. أوامر المالكين", "🏰 5. أوامر المالك الأساسي",
                                     "🎮 6. أوامر التسلية والألعاب", "🧑‍💻 7. أوامر Dev"])
        self.assertTrue(all(b.style == "primary" for b in _buttons(markup)[:7]))
        self.assertEqual([len(r) for r in rows[-2:]], [1, 1])                  # الزرين الطويلة تحت
        self.assertEqual((rows[-2][0].text, rows[-2][0].style), ("✨ ميزات بوت زينا ✨", "success"))
        self.assertEqual(rows[-1][0].text, cm.REPORT_LABEL)
        self.assertEqual(rows[-1][0].style, "danger")
        self.assertEqual(len(_buttons(markup)), 9)                           # بدون زحمة

    async def test_style_is_sent_to_telegram(self):
        from aiogram.client.session.aiohttp import AiohttpSession
        from aiogram import Bot

        bot = Bot("1:a")
        form = AiohttpSession().build_form_data(bot, M.SendMessage(chat_id=1, text="x",
                                                                   reply_markup=await cm.home_markup(7)))
        payload = dict((f[0]["name"], f[2]) for f in form._fields)["reply_markup"]
        self.assertIn('"style": "primary"', payload)
        self.assertIn('"style": "success"', payload)
        self.assertIn('"style": "danger"', payload)
        await bot.session.close()

    async def test_report_button_opens_developer_private(self):
        with patch("zina.developer_profile.shown_developer", new=AsyncMock(return_value=(9, "zeena_dev", "Dev"))):
            markup = await cm.home_markup(7, bot=object())
        self.assertEqual(markup.inline_keyboard[-1][0].url, "https://t.me/zeena_dev")

    def test_tree_is_consistent(self):
        for key, node in cm.NODES.items():
            for child in node.children:
                self.assertIn(child, cm.NODES, f"{key} → {child}")
            self.assertLess(len(node.text), 4000, key)
        self.assertEqual(cm.NODES["feat"].children[:2], ("f_contests", "naya"))
        self.assertIn("g_question", cm.NODES["feat"].children)          # لعبة السؤال بالقسمين
        self.assertIn("g_question", cm.NODES["fun"].children)
        self.assertEqual(cm.NODES["naya"].children, ("n_about", "n_cmds", "n_call", "n_panel", "n_status"))
        self.assertEqual(cm.NODES["wh"].children,
                         ("w_confirm", "w_edit", "w_lock", "w_delete", "w_all", "w_user"))

    def test_every_known_command_is_in_the_menu(self):
        def norm(value):
            return value.replace("أ", "ا").replace("إ", "ا").replace("ة", "ه")

        blob = norm(" ".join(node.text for node in cm.NODES.values()))
        locks = {f"{a} {label}" for a in ("قفل", "فتح") for _k, label in CONTENT_LOCK_TYPES}
        synonyms = re.compile(r"^(?:تفعيل|تعطيل|تشغيل|ايقاف|إيقاف) |نايا |نايا$|زينا الاجتماعية|نتايج|"
                              r"مباريات$|^قائمة الالعاب|^قائمة الألعاب|مفضلتي|امسح|احداث مباراة|أحداث|"
                              r"^(?:اضافة|إضافة) دوري$| مباراة$")
        missing = [c for c in KNOWN_COMMANDS if c not in locks and not synonyms.search(c) and norm(c) not in blob]
        self.assertEqual(missing, [])

    async def test_sections_have_children_actions_and_back(self):
        text, markup = await cm.node_view("own", 7, 0, -100)
        callbacks = [b.callback_data for b in _buttons(markup)]
        self.assertIn("cmdmenu:7:n:o_ban:0:own", callbacks)
        self.assertIn("cmdmenu:7:home", callbacks)
        text, markup = await cm.node_view("o_ban", 7, 0, -100, "own")
        self.assertIn("حظر", text)
        self.assertIn("cmdmenu:7:n:own", [b.callback_data for b in _buttons(markup)])
        _text, markup = await cm.node_view("p_locks", 7, 0, -100)
        self.assertIn(("🔐 أزرار قفل وفتح المحتوى", "zina:7:content_locks", "success"),   # أقفال المحتوى (مو قفل الأوامر)
                      [(b.text, b.callback_data, b.style) for b in _buttons(markup)])
        _text, markup = await cm.node_view("prot", 7, 0, -100)
        callbacks = [b.callback_data for b in _buttons(markup)]
        for child in ("p_locks", "p_guard", "m_toggles", "p_cmdlock", "p_words", "p_clean", "p_alerts"):
            self.assertIn(f"cmdmenu:7:n:{child}:0:prot", callbacks)              # كل الحماية بزر الحماية
        _text, markup = await cm.node_view("m_toggles", 7, 0, -100, "prot")
        self.assertIn("zina:7:features", [b.callback_data for b in _buttons(markup)])
        _text, markup = await cm.node_view("f_contests", 7, 0, -100)
        self.assertIn("comp:owner:7:home", [b.callback_data for b in _buttons(markup)])

    async def test_shared_question_node_returns_to_where_it_was_opened(self):
        _t, from_fun = await cm.node_view("g_question", 7, 0, -100, "fun")
        _t, from_feat = await cm.node_view("g_question", 7, 0, -100, "feat")
        self.assertIn("cmdmenu:7:n:fun", [b.callback_data for b in _buttons(from_fun)])
        self.assertIn("cmdmenu:7:n:feat", [b.callback_data for b in _buttons(from_feat)])

    async def test_features_are_grouped_by_category(self):
        picked = ["g_whisper", "m_whisper", "g_music", "p_locks", "g_games", "g_service"]
        with patch.object(cm, "hidden_builtin", new=AsyncMock(return_value=set())), \
                patch.object(cm, "featured_nodes", new=AsyncMock(return_value=picked)):
            _t, markup = await cm.node_view("feat", 7, 0, -100)
            top = [(b.text, b.callback_data) for b in _buttons(markup)]
            self.assertEqual([t for t, _c in top[:5]], ["🌸 نايا", "💌 الهمسات", "🎵 الموسيقى والتحميل والبث",
                                                        "🎮 الألعاب والمسابقات", "💬 الردود"])
            self.assertIn(("🤖 الذكاء الاصطناعي", "cmdmenu:7:n:f_ai:0:feat"), top)   # قسم بميزة وحدة يفتحها مباشرة
            self.assertFalse([t for t, _c in top if t in (cm.NODES["w_lock"].label, cm.NODES["f_video"].label)])
            groups = dict(await cm.feature_categories())
            self.assertEqual(groups["fc_wh"], ["g_whisper", "m_whisper", "w_confirm", "w_edit", "w_lock", "w_delete",
                                               "w_all", "w_user"])                   # كل الهمسات بزر الهمسات
            self.assertEqual(groups["fc_naya"], ["n_about", "n_cmds", "n_call", "n_panel", "n_status"])
            self.assertEqual(groups["fc_music"], ["g_music", "f_music_panel", "f_favs", "f_vstream", "f_video"])
            self.assertIn("p_locks", groups["fc_admin"])
            self.assertIn("g_games", groups["fc_games"])
            _t, markup = await cm.node_view("fc_wh", 7, 0, -100, "feat")
            callbacks = [b.callback_data for b in _buttons(markup)]
            self.assertIn("cmdmenu:7:n:w_lock:0:fc_wh", callbacks)
            self.assertIn("cmdmenu:7:n:feat", callbacks)                               # رجوع للأقسام
            _t, markup = await cm.node_view("w_lock", 7, 0, -100, "fc_wh")
            self.assertIn("cmdmenu:7:n:fc_wh", [b.callback_data for b in _buttons(markup)])
            _t, markup = await cm.node_view("n_panel", 7, 0, -100, "fc_naya")
            self.assertIn("zina:7:social", [b.callback_data for b in _buttons(markup)])  # لوحة نايا تشتغل من القسم

    def test_every_pickable_feature_has_a_category(self):
        for key in cm.pickable_nodes() + list(cm.NODES["feat"].children):
            node = cm.NODES[key]
            for item in (node.children if node.children and not node.pickable else (key,)):
                self.assertIn(item, cm.CATEGORY_OF, item)
        for cat, _label, _intro, keys in cm.FEATURE_CATEGORIES:
            self.assertTrue(all(k in cm.NODES for k in keys), cat)
            self.assertLessEqual(len(f"cmdmenu:6453478028:n:{max(keys, key=len)}:0:{cat}".encode()), 64)

    async def test_music_panel_preview_buttons_do_nothing(self):
        _t, markup = await cm.node_view("f_music_panel", 7, 0, -100)
        preview = [b for b in _buttons(markup) if b.text in {"⏭ تخطي", "❤️ مفضلة", "⏸ ايقاف مؤقت"}]
        self.assertEqual(len(preview), 3)
        self.assertTrue(all(b.callback_data == "cmdmenu:7:noop" for b in preview))

    async def test_naya_panel_button_only_inside_groups(self):
        _t, in_group = await cm.node_view("n_panel", 7, 0, -100)
        _t, private = await cm.node_view("n_panel", 7, 0, None)
        self.assertIn("zina:7:social", [b.callback_data for b in _buttons(in_group)])
        self.assertNotIn("zina:7:social", [b.callback_data for b in _buttons(private)])


class MenuFlowTests(DispatcherHarness):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        cm._REPORT_URL = None
        self.patches.append(patch.object(cm, "OWNER_IDS", {OWNER_ID}))
        self.patches[-1].start()

    async def press(self, user, data):
        self.calls.clear()
        msg = Message(message_id=1, date=datetime.datetime.now(), chat=GROUP, text="menu")
        query = CallbackQuery(id=str(next(self.ids)), from_user=user, chat_instance="ci", message=msg, data=data)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.ids), callback_query=query))
        return self.calls

    def last_markup(self):
        sent = [c for c in self.calls if isinstance(c, (M.SendMessage, M.EditMessageText))]
        return sent[-1]

    def alerts(self):
        return [c.text for c in self.calls if isinstance(c, M.AnswerCallbackQuery) and c.text]

    async def test_commands_word_opens_colored_home(self):
        member = self.member()
        await self.say(member, "الاوامر")
        sent = self.last_markup()
        self.assertIn("دليل أوامر زينا", sent.text)
        self.assertEqual(_buttons(sent.reply_markup)[0].callback_data, f"cmdmenu:{member.id}:n:prot")

    async def test_dev_button_alerts_non_developers(self):
        member = self.member()
        await self.press(member, f"cmdmenu:{member.id}:n:dev")
        self.assertEqual(self.alerts(), ["هذا الزر خاص بالمطورين فقط."])
        self.assertFalse([c for c in self.calls if isinstance(c, M.EditMessageText)])
        await self.press(OWNER, f"cmdmenu:{OWNER_ID}:n:dev")
        self.assertIn("أوامر Dev", self.last_markup().text)

    async def test_dev_button_opens_for_members_raised_as_developer(self):
        from zina.db import execute

        dev, second = self.member(), self.member()
        await execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (GROUP.id, dev.id, "مطور"))
        await execute("INSERT INTO roles(chat_id,user_id,role) VALUES(?,?,?)", (-100999, second.id, "مطور ثانوي"))
        for user in (dev, second):                       # «رفع مطور» بأي قروب يفتح زر Dev
            await self.press(user, f"cmdmenu:{user.id}:n:dev")
            self.assertEqual(self.alerts(), [])
            self.assertIn("أوامر Dev", self.last_markup().text)
            await self.press(user, f"cmdmenu:{user.id}:n:d_panel")
            self.assertIn("لوحة المطورين", self.last_markup().text)
        team = self.member()
        await execute("INSERT INTO developer_team(user_id,role,assigned_by) VALUES(?,?,?)", (team.id, "مطور", OWNER_ID))
        self.assertTrue(await cm.is_developer(team.id))
        self.assertFalse(await cm.is_developer(self.member().id))

    async def test_buttons_belong_to_menu_owner_and_old_start_button_works(self):
        member = self.member()
        await self.press(member, f"cmdmenu:{OWNER_ID}:n:prot")
        self.assertEqual(self.alerts(), ["هذه الأزرار تخص صاحب الأمر الذي فتح القائمة."])
        await self.press(member, "cmdmenu:home")                            # زر /start القديم
        self.assertIn("دليل أوامر زينا", self.last_markup().text)
        await self.press(member, f"cmdmenu:{member.id}:section:bans")        # رسالة قديمة
        self.assertIn("الحظر", self.last_markup().text)

    async def test_naya_status_button_shows_live_status(self):
        with patch("zina.social.commands.status_text", new=AsyncMock(return_value="🌸 نايا: ✅ مفعّلة")):
            await self.press(OWNER, f"cmdmenu:{OWNER_ID}:n:n_status:0:naya")
        self.assertIn("✅ مفعّلة", self.last_markup().text)

    async def test_owner_picks_features_and_they_show_in_features_button(self):
        await self.say(OWNER, "اختيار ميزات زينا")
        sent = self.last_markup()
        self.assertIn("اختيار ميزات زينا", sent.text)
        first = _buttons(sent.reply_markup)[0]
        self.assertTrue(first.text.startswith("⬜"))
        await self.press(OWNER, first.callback_data)
        self.assertIn("✅ انضاف لميزات زينا", [c.text for c in self.calls if isinstance(c, M.AnswerCallbackQuery)])
        key = first.callback_data.split(":")[3]
        await self.press(OWNER, f"cmdmenu:{OWNER_ID}:n:feat")
        category = cm.CATEGORY_OF.get(key, cm.OTHER_CATEGORY)                    # تروح لقسمها
        self.assertIn(cm.NODES[category].label, [b.text for b in _buttons(self.last_markup().reply_markup)])
        await self.press(OWNER, f"cmdmenu:{OWNER_ID}:n:{category}:0:feat")
        self.assertIn(cm.NODES[key].label, [b.text for b in _buttons(self.last_markup().reply_markup)])
        member = self.member()
        await self.say(member, "اختيار ميزات زينا")
        self.assertEqual(self.replies(), ["⛔ «اختيار ميزات زينا» لمطور البوت الأساسي بس."])
        await self.press(member, f"cmdmenu:{member.id}:pt:{key}:0")
        self.assertEqual(self.alerts(), ["لمطور البوت الأساسي بس."])


if __name__ == "__main__":
    unittest.main()
