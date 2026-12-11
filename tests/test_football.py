"""⚽ نتائج الكرة: قراءة المصدر، متابعة المباراة (بداية/هدف/استراحة/نهاية)، التأكيد قبل الإرسال، والأوامر."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from zina import football
from zina.command_locks import KNOWN_COMMANDS
from zina.football_names import arabic_team

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)


def _event(eid="1", state="in", status="STATUS_FIRST_HALF", home=("368", "Everton", "0"),
           away=("370", "Fulham", "0"), clock="10'", period=1, completed=False, details=(), start=NOW):
    def side(kind, data):
        return {"id": data[0], "homeAway": kind, "score": data[2],
                "team": {"id": data[0], "displayName": data[1], "shortDisplayName": data[1]}}
    return {"id": eid, "date": start.strftime("%Y-%m-%dT%H:%MZ"), "competitions": [{
        "date": start.strftime("%Y-%m-%dT%H:%MZ"),
        "status": {"displayClock": clock, "period": period,
                   "type": {"name": status, "state": state, "completed": completed}},
        "competitors": [side("home", home), side("away", away)],
        "details": list(details)}]}


def _goal(team, minute, player, **flags):
    return {"type": {"text": "Goal"}, "clock": {"displayValue": minute}, "team": {"id": team},
            "scoringPlay": True, "shootout": False, "athletesInvolved": [{"displayName": player}], **flags}


def _match(**kwargs):
    return football.parse_scoreboard({"events": [_event(**kwargs)]}, "eng.1")[0]


class ParseTests(unittest.TestCase):
    def test_reads_teams_scores_status_and_scorers_in_arabic(self):
        m = _match(home=("368", "Everton", "1"), details=[_goal("368", "19'", "Thierno Barry"),
                                                          {"scoringPlay": False, "yellowCard": True}])
        self.assertEqual((m.home, m.away, m.score, m.state), ("إيفرتون", "فولهام", (1, 0), "in"))
        self.assertEqual(len(m.goals), 1)
        self.assertEqual(m.goals[0].player, "Thierno Barry")
        self.assertEqual(m.key, "eng.1:1")

    def test_real_espn_shape_everton_liverpool(self):
        """مقتطف حقيقي من ESPN (29-11-2026): هدف عكسي ينحسب للفريق المستفيد (team.id) واللاعب من الخصم."""
        real = {"events": [{"id": "401879229", "date": "2026-11-29T12:00Z", "competitions": [{
            "date": "2026-11-29T12:00Z",
            "status": {"clock": 5400.0, "displayClock": "90'+4'", "period": 2, "type": {
                "id": "28", "name": "STATUS_FULL_TIME", "state": "post", "completed": True, "shortDetail": "FT"}},
            "competitors": [
                {"id": "368", "homeAway": "home", "winner": False, "score": "1",
                 "team": {"id": "368", "abbreviation": "EVE", "displayName": "Everton", "shortDisplayName": "Everton"}},
                {"id": "364", "homeAway": "away", "winner": False, "score": "1",
                 "team": {"id": "364", "abbreviation": "LIV", "displayName": "Liverpool",
                          "shortDisplayName": "Liverpool"}}],
            "details": [
                {"type": {"id": "70", "text": "Goal"}, "clock": {"value": 276.0, "displayValue": "5'"},
                 "team": {"id": "364"}, "scoreValue": 1, "scoringPlay": True, "penaltyKick": False,
                 "ownGoal": False, "shootout": False,
                 "athletesInvolved": [{"id": "257206", "displayName": "Dominik Szoboszlai", "team": {"id": "364"}}]},
                {"type": {"id": "97", "text": "Own Goal"}, "clock": {"value": 1461.0, "displayValue": "25'"},
                 "team": {"id": "368"}, "scoreValue": 1, "scoringPlay": True, "penaltyKick": False,
                 "ownGoal": True, "shootout": False,
                 "athletesInvolved": [{"id": "281119", "displayName": "Jeremie Frimpong", "team": {"id": "364"}}]},
                {"type": {"id": "94", "text": "Yellow Card"}, "clock": {"displayValue": "70'"},
                 "team": {"id": "368"}, "scoringPlay": False, "yellowCard": True,
                 "athletesInvolved": [{"displayName": "Jack Grealish"}]}]}]}]}
        m = football.parse_scoreboard(real, "eng.1")[0]
        self.assertEqual((m.home, m.away, m.score, m.state, m.completed), ("إيفرتون", "ليفربول", (1, 1), "post", True))
        self.assertEqual([(g.team_id, g.player, g.own_goal) for g in m.goals],
                         [("364", "Dominik Szoboszlai", False), ("368", "Jeremie Frimpong", True)])
        football.TRACKS.clear()
        football.TRACKS[m.key] = football.Track(score=(0, 0), started=True, half_time=True, finished=False)
        lines = football.track(m)
        football.TRACKS.clear()
        self.assertIn("هدف لـإيفرتون", lines[0])
        self.assertIn("Jeremie Frimpong (هدف عكسي) — 25'", lines[0])
        self.assertIn("هدف لـليفربول", lines[1])
        self.assertIn("Dominik Szoboszlai — 5'", lines[1])
        self.assertIn("🏁", lines[2])
        self.assertIn("إيفرتون <b>1 - 1</b> ليفربول", lines[2])

    def test_bad_or_partial_data_is_not_trusted(self):
        self.assertIsNone(football.parse_scoreboard({"oops": 1}, "eng.1"))
        self.assertIsNone(football.parse_scoreboard(None, "eng.1"))
        broken = _event(home=("368", "Everton", ""))           # نتيجة فاضية وهي شغالة
        self.assertEqual(football.parse_scoreboard({"events": [broken, {"id": "x"}]}, "eng.1"), [])

    def test_arabic_names_ignore_hyphens_and_unknown_stays_english(self):
        self.assertEqual(arabic_team({"displayName": "Al-Gharafa"}), "الغرافة")
        self.assertEqual(arabic_team({"displayName": "Al Hilal"}), "الهلال")
        self.assertEqual(arabic_team({"displayName": "Some FC"}), "Some FC")


class TrackTests(unittest.TestCase):
    def setUp(self):
        football.TRACKS.clear()

    def test_first_sight_sends_nothing_even_mid_match(self):
        self.assertEqual(football.track(_match(home=("368", "Everton", "2"))), [])
        self.assertEqual(football.track(_match(home=("368", "Everton", "2"))), [])

    def test_full_match_flow(self):
        self.assertEqual(football.track(_match(state="pre", status="STATUS_SCHEDULED")), [])
        start = football.track(_match())
        self.assertEqual(len(start), 1)
        self.assertIn("بدأت المباراة", start[0])
        goal = dict(home=("368", "Everton", "1"), details=[_goal("368", "19'", "Thierno Barry")])
        self.assertEqual(football.track(_match(**goal)), [])                  # أول مرة: ننتظر التأكيد
        lines = football.track(_match(**goal))
        self.assertEqual(len(lines), 1)
        self.assertIn("هدف لـإيفرتون", lines[0])
        self.assertIn("1 - 0", lines[0])
        self.assertIn("Thierno Barry", lines[0])
        self.assertIn("19'", lines[0])
        half = football.track(_match(status="STATUS_HALFTIME", home=("368", "Everton", "1"), details=goal["details"]))
        self.assertEqual(len(half), 1)
        self.assertIn("نهاية الشوط الأول", half[0])
        self.assertEqual(football.track(_match(status="STATUS_SECOND_HALF", period=2, home=("368", "Everton", "1"),
                                               details=goal["details"])), [])
        details = [*goal["details"], _goal("370", "82'", "Kenny Tete")]
        end = football.track(_match(state="post", status="STATUS_FULL_TIME", completed=True, period=2,
                                    home=("368", "Everton", "1"), away=("370", "Fulham", "1"), details=details))
        self.assertEqual(len(end), 2)                                         # هدف آخر لحظة + النهاية على طول
        self.assertIn("هدف لـفولهام", end[0])
        self.assertIn("Kenny Tete", end[0])
        self.assertIn("انتهت المباراة", end[1])
        self.assertIn("1 - 1", end[1])
        self.assertIn("Thierno Barry", end[1])
        self.assertEqual(football.track(_match(state="post", status="STATUS_FULL_TIME", completed=True,
                                               home=("368", "Everton", "1"), away=("370", "Fulham", "1"))), [])

    def test_one_off_glitch_is_not_sent(self):
        football.track(_match())
        self.assertEqual(football.track(_match(home=("368", "Everton", "1"))), [])   # غلطة مؤقتة
        self.assertEqual(football.track(_match()), [])                               # رجعت 0-0
        self.assertEqual(football.track(_match()), [])

    def test_disallowed_goal_is_corrected(self):
        football.track(_match())
        for _ in range(2):
            football.track(_match(home=("368", "Everton", "1")))
        football.track(_match())
        lines = football.track(_match())
        self.assertEqual(len(lines), 1)
        self.assertIn("إلغاء هدف", lines[0])
        self.assertIn("0 - 0", lines[0])

    def test_two_quick_goals_both_sent_in_order(self):
        football.track(_match())
        score = dict(home=("368", "Everton", "2"),
                     details=[_goal("368", "10'", "A Player"), _goal("368", "12'", "B Player", penaltyKick=True)])
        football.track(_match(**score))
        lines = football.track(_match(**score))
        self.assertEqual(len(lines), 2)
        self.assertIn("1 - 0", lines[0])
        self.assertIn("A Player", lines[0])
        self.assertIn("2 - 0", lines[1])
        self.assertIn("ضربة جزاء", lines[1])

    def test_postponed_is_not_called_finished(self):
        football.track(_match(state="pre", status="STATUS_SCHEDULED"))
        lines = football.track(_match(state="post", status="STATUS_POSTPONED", completed=False))
        self.assertEqual(len(lines), 1)
        self.assertIn("تأجلت", lines[0])
        self.assertNotIn("انتهت", lines[0])


class ScheduleTests(unittest.TestCase):
    def test_polls_fast_only_when_live_or_close(self):
        live = _match()
        later = _match(state="pre", status="STATUS_SCHEDULED", start=NOW + timedelta(hours=2))
        soon = _match(state="pre", status="STATUS_SCHEDULED", start=NOW + timedelta(minutes=5))
        self.assertEqual(football.next_interval([live, later], NOW), football.LIVE_EVERY)
        self.assertEqual(football.next_interval([soon], NOW), football.LIVE_EVERY)
        self.assertEqual(football.next_interval([later], NOW), football.IDLE_EVERY)
        in_20 = _match(state="pre", status="STATUS_SCHEDULED", start=NOW + timedelta(minutes=20))
        self.assertAlmostEqual(football.next_interval([in_20], NOW), 5 * 60)
        self.assertEqual(football.next_interval([], NOW), football.IDLE_EVERY)


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        football.TRACKS.clear()
        football.NEXT_CHECK.clear()
        football.SETTINGS.clear()
        football.SETTINGS.update({-1: ("eng.1", "ksa.1"), -2: ("ksa.1",)})
        self.bot = SimpleNamespace(send_message=AsyncMock())
        self.patches = [patch.object(football, "reload_settings", new=AsyncMock())]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        football.SETTINGS.clear()
        football.NEXT_CHECK.clear()
        football.TRACKS.clear()

    async def _cycle(self, boards, at):
        async def fetch(slug, now=None):
            return boards.get(slug)
        with patch.object(football, "fetch_league", new=fetch):
            await football.run_once(self.bot, now_mono=at)

    async def test_each_group_gets_one_message_with_only_its_leagues(self):
        def board(slug, score):
            return football.parse_scoreboard({"events": [_event(home=("1", "Al Hilal", score),
                                                                away=("2", "Al Nassr", "0"))]}, slug)
        await self._cycle({"eng.1": board("eng.1", "0"), "ksa.1": board("ksa.1", "0")}, 0)
        self.bot.send_message.assert_not_awaited()                       # أول نظرة: بدون إرسال
        for at in (100, 200):
            await self._cycle({"eng.1": board("eng.1", "1"), "ksa.1": board("ksa.1", "1")}, at)
        sent = {call.args[0]: call.args[1] for call in self.bot.send_message.await_args_list}
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertIn("الدوري الإنجليزي", sent[-1])
        self.assertIn("الدوري السعودي", sent[-1])
        self.assertIn("هدف لـالهلال", sent[-1])
        self.assertNotIn("الدوري الإنجليزي", sent[-2])                  # القروب الثاني يتابع السعودي بس
        self.assertIn("الدوري السعودي", sent[-2])

    async def test_source_failure_changes_nothing_and_retries_later(self):
        await self._cycle({}, 0)
        self.bot.send_message.assert_not_awaited()
        self.assertEqual(football.NEXT_CHECK["eng.1"], football.FAIL_RETRY)
        await self._cycle({}, 10)                                        # مو وقته
        self.assertEqual(football.NEXT_CHECK["eng.1"], football.FAIL_RETRY)

    async def test_bot_removed_from_group_stops_results_there(self):
        from aiogram.exceptions import TelegramForbiddenError

        self.bot.send_message.side_effect = TelegramForbiddenError(method=None, message="kicked")
        with patch.object(football, "save_settings", new=AsyncMock()) as save:
            await football._send(self.bot, -2, "x")
        save.assert_awaited_once_with(-2, False, ("ksa.1",), None)


def _msg(text, chat_type="supergroup"):
    return SimpleNamespace(text=text, chat=SimpleNamespace(id=-100, type=chat_type),
                           from_user=SimpleNamespace(id=5), bot=object(), reply=AsyncMock())


class CommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        football.SETTINGS.clear()
        football._TODAY_LAST.clear()
        self.off = patch.object(football, "disabled_commands", new=AsyncMock(return_value=set()))
        self.off.start()

    async def asyncTearDown(self):
        self.off.stop()

    def test_commands_are_known_and_match_with_dispatch_dot(self):
        for command in football.FOOTBALL_COMMANDS:
            self.assertIn(command, KNOWN_COMMANDS)
        for text in ("تفعيل نتائج الكرة", ".تعطيل نتائج الكرة", ".اضف دوري الاسباني", "حذف دوري روشن",
                     "مباريات اليوم", ".دوريات الكرة", "تفعيل نتايج الكرة"):
            self.assertTrue(football._is_football(text), text)
        for text in ("تفعيل الردود", "الكرة حلوة", "حذف رد", "اضف دوريات"):
            self.assertFalse(football._is_football(text), text)

    def test_league_names(self):
        self.assertEqual(football.find_league("الانجليزي"), "eng.1")
        self.assertEqual(football.find_league("الدوري الإنجليزي"), "eng.1")
        self.assertEqual(football.find_league("دوري روشن"), "ksa.1")
        self.assertEqual(football.find_league("أبطال آسيا"), "afc.champions")
        self.assertEqual(football.find_league("كأس العالم"), "fifa.world")
        self.assertIsNone(football.find_league("دوري الحارة"))
        self.assertTrue(set(football.DEFAULT_LEAGUES) <= set(football.LEAGUES))

    async def test_enable_disable_for_main_owner_only_without_buttons(self):
        with patch.object(football, "power", new=AsyncMock(return_value=500)), \
                patch.object(football, "get_settings", new=AsyncMock(return_value=(False, football.DEFAULT_LEAGUES))), \
                patch.object(football, "save_settings", new=AsyncMock()) as save:
            message = _msg(".تفعيل نتائج الكرة")
            await football.football_command(message)
        save.assert_not_awaited()
        self.assertIn("للمالك الأساسي", message.reply.await_args.args[0])
        with patch.object(football, "power", new=AsyncMock(return_value=600)), \
                patch.object(football, "get_settings", new=AsyncMock(return_value=(False, football.DEFAULT_LEAGUES))), \
                patch.object(football, "save_settings", new=AsyncMock()) as save:
            message = _msg(".تفعيل نتائج الكرة")
            await football.football_command(message)
            save.assert_awaited_once_with(-100, True, football.DEFAULT_LEAGUES, 5)
            self.assertIn("تم تفعيل نتائج الكرة", message.reply.await_args.args[0])
            self.assertNotIn("reply_markup", message.reply.await_args.kwargs)
            message = _msg("تعطيل نتائج الكرة")
            await football.football_command(message)
            self.assertEqual(save.await_args.args[:3], (-100, False, football.DEFAULT_LEAGUES))

    async def test_add_and_remove_league(self):
        with patch.object(football, "power", new=AsyncMock(return_value=800)), \
                patch.object(football, "get_settings", new=AsyncMock(return_value=(True, ("eng.1",)))), \
                patch.object(football, "save_settings", new=AsyncMock()) as save:
            await football.football_command(_msg(".اضف دوري الاسباني"))
            self.assertEqual(save.await_args.args[2], ("eng.1", "esp.1"))
            await football.football_command(_msg("حذف دوري الانجليزي"))
            self.assertEqual(save.await_args.args[2], ())
            message = _msg("اضف دوري الحارة")
            await football.football_command(message)
            self.assertIn("ما عرفت الدوري", message.reply.await_args.args[0])

    async def test_league_list_and_today_open_for_everyone(self):
        with patch.object(football, "power", new=AsyncMock(return_value=0)) as power, \
                patch.object(football, "get_settings", new=AsyncMock(return_value=(True, ("ksa.1",)))):
            message = _msg("دوريات الكرة")
            await football.football_command(message)
            self.assertIn("✅ الدوري السعودي", message.reply.await_args.args[0])
            board = football.parse_scoreboard({"events": [
                _event(home=("1", "Al Hilal", "1"), away=("2", "Al Nassr", "0"), clock="55'"),
                _event(eid="2", state="pre", status="STATUS_SCHEDULED", start=datetime.now(timezone.utc)),
            ]}, "ksa.1")
            with patch.object(football, "fetch_league", new=AsyncMock(return_value=board)):
                football.LATEST.pop("ksa.1", None)
                football.LATEST["ksa.1"] = (football.time.monotonic(), board)
                message = _msg("مباريات اليوم")
                await football.football_command(message)
            power.assert_not_awaited()
        text = message.reply.await_args.args[0]
        self.assertIn("الهلال <b>1 - 0</b> النصر", text)
        self.assertIn("55'", text)
        self.assertIn("🕒", text)
        football.LATEST.pop("ksa.1", None)

    async def test_private_chat_refused(self):
        message = _msg("تفعيل نتائج الكرة", chat_type="private")
        await football.football_command(message)
        self.assertIn("داخل المجموعات", message.reply.await_args.args[0])


# ── مقتطفات حقيقية من ESPN summary (10-12-2026، الدوري السعودي) ──
def _summary(state="in", status="STATUS_SECOND_HALF", clock="67'", home_score="1", away_score="0", events=None):
    def stats(values):
        names = ("foulsCommitted", "yellowCards", "redCards", "offsides", "wonCorners", "saves", "possessionPct",
                 "totalShots", "shotsOnTarget", "penaltyKickGoals", "penaltyKickShots", "totalPasses")
        return [{"name": n, "displayValue": v} for n, v in zip(names, values)]
    return {
        "header": {"competitions": [{
            "status": {"displayClock": clock, "type": {"name": status, "state": state, "completed": state == "post",
                                                       "shortDetail": clock}},
            "competitors": [
                {"id": "21833", "homeAway": "home", "score": home_score, "team": {"id": "21833", "displayName": "Al Hilal"}},
                {"id": "21965", "homeAway": "away", "score": away_score, "team": {"id": "21965", "displayName": "Al Nassr"}}]}]},
        "boxscore": {"teams": [
            {"homeAway": "away", "team": {"displayName": "Al Nassr"},
             "statistics": stats(("15", "1", "1", "2", "7", "4", "32.2", "6", "1", "0", "1", "211"))},
            {"homeAway": "home", "team": {"displayName": "Al Hilal"},
             "statistics": stats(("7", "2", "0", "1", "11", "1", "67.8", "21", "4", "1", "1", "458"))}]},
        "keyEvents": events if events is not None else [
            {"type": {"id": "94", "text": "Yellow Card", "type": "yellow-card"}, "clock": {"displayValue": "27'"},
             "scoringPlay": False, "team": {"id": "21965", "displayName": "Al Nassr"},
             "participants": [{"athlete": {"displayName": "Victor Lekhal"}}], "shootout": False},
            {"type": {"id": "70", "text": "Goal", "type": "goal"}, "clock": {"displayValue": "36'"},
             "scoringPlay": True, "team": {"id": "21833", "displayName": "Al Hilal"},
             "participants": [{"athlete": {"displayName": "Alexandre Mendy"}},
                              {"athlete": {"displayName": "Ruben Neves"}}], "shootout": False},
            {"type": {"id": "76", "text": "Substitution", "type": "substitution"}, "clock": {"displayValue": "38'"},
             "scoringPlay": False, "team": {"id": "21833", "displayName": "Al Hilal"},
             "participants": [{"athlete": {"displayName": "Feras Al Ghamdi"}},
                              {"athlete": {"displayName": "Mateo Borrell"}}], "shootout": False},
            {"type": {"id": "93", "text": "Red Card", "type": "red-card"}, "clock": {"displayValue": "45'+1'"},
             "scoringPlay": False, "team": {"id": "21965", "displayName": "Al Nassr"},
             "participants": [{"athlete": {"displayName": "Victor Lekhal"}}], "shootout": False},
            {"type": {"id": "113", "text": "Penalty - Missed", "type": "penalty---missed"},
             "clock": {"displayValue": "60'"}, "scoringPlay": False, "team": {"id": "21965"},
             "participants": [{"athlete": {"displayName": "Cristiano Ronaldo"}}], "shootout": False},
            {"type": {"id": "1", "text": "Kickoff", "type": "kickoff"}, "clock": {"displayValue": "0'"}},
        ]}


class MatchDetailsTests(unittest.TestCase):
    def test_score_clock_stats_and_key_events_in_arabic(self):
        text = football.details_text(_summary(), "ksa.1")
        self.assertIn("الهلال <b>1 - 0</b> النصر", text)
        self.assertIn("🔴 مباشر 67'", text)
        self.assertIn("الدوري السعودي", text)
        self.assertIn("الاستحواذ: <b>68%</b> - <b>32%</b>", text)          # بترتيب صاحب الأرض - الضيف
        self.assertIn("الركنيات: <b>11</b> - <b>7</b>", text)
        self.assertIn("التسديدات: <b>21</b> - <b>6</b>", text)
        self.assertIn("على المرمى: <b>4</b> - <b>1</b>", text)
        self.assertIn("الأخطاء: <b>7</b> - <b>15</b>", text)
        self.assertIn("ضربات الجزاء (سجّل/نفّذ): <b>1/1</b> - <b>0/1</b>", text)
        self.assertIn("🟨 بطاقة صفراء: Victor Lekhal (النصر)", text)
        self.assertIn("⚽ <b>هدف</b>: Alexandre Mendy (الهلال) — 🅰️ Ruben Neves", text)
        self.assertIn("🔄 تبديل (الهلال): ⬆️ Feras Al Ghamdi ⬇️ Mateo Borrell", text)
        self.assertIn("🟥 <b>بطاقة حمراء</b>: Victor Lekhal (النصر)", text)
        self.assertIn("❌ <b>ضربة جزاء ضايعة</b>: Cristiano Ronaldo (النصر)", text)
        self.assertNotIn("Kickoff", text)
        self.assertLess(text.index("27'"), text.index("45'+1'"))         # بالترتيب

    def test_halftime_finished_and_shootout(self):
        self.assertIn("⏸ استراحة", football.details_text(_summary(status="STATUS_HALFTIME"), "ksa.1"))
        data = _summary(state="post", status="STATUS_FINAL_PEN", events=[
            {"type": {"text": "Penalty - Scored", "type": "penalty---scored"}, "scoringPlay": True, "shootout": True,
             "team": {"id": "21833"}, "participants": [{"athlete": {"displayName": "Malcom"}}]},
            {"type": {"text": "Penalty - Missed", "type": "penalty---missed"}, "scoringPlay": False, "shootout": True,
             "team": {"id": "21965"}, "participants": [{"athlete": {"displayName": "Talisca"}}]}])
        comp = data["header"]["competitions"][0]
        comp["competitors"][0]["shootoutScore"], comp["competitors"][1]["shootoutScore"] = 4, 3
        text = football.details_text(data, "ksa.1")
        self.assertIn("✅ انتهت", text)
        self.assertIn("ركلات الترجيح: <b>4 - 3</b>", text)
        self.assertIn("✅ Malcom (الهلال)", text)
        self.assertIn("❌ Talisca (النصر)", text)

    def test_other_event_kinds(self):
        teams = {"1": "الهلال"}
        line = football.event_line({"type": {"text": "Own Goal", "type": "own-goal"}, "scoringPlay": True,
                                    "clock": {"displayValue": "12'"}, "team": {"id": "1"},
                                    "participants": [{"athlete": {"displayName": "X"}}]}, teams)
        self.assertIn("هدف عكسي", line)
        line = football.event_line({"type": {"text": "Penalty - Scored", "type": "penalty---scored"},
                                    "scoringPlay": True, "team": {"id": "1"}, "participants": []}, teams)
        self.assertIn("(ضربة جزاء)", line)
        line = football.event_line({"type": {"text": "Penalty - Saved", "type": "penalty---saved"},
                                    "team": {"id": "1"}, "participants": [{"athlete": {"displayName": "Y"}}]}, teams)
        self.assertIn("صدّها الحارس", line)
        self.assertIn("الفار", football.event_line({"type": {"text": "VAR - Goal Review", "type": "var"}}, teams))
        self.assertIn("طرد (إنذار ثاني)", football.event_line({"type": {"text": "Yellow Red Card"}}, teams))

    def test_long_match_keeps_newest_events_under_limit(self):
        many = [{"type": {"text": "Substitution", "type": "substitution"}, "clock": {"displayValue": f"{i}'"},
                 "team": {"id": "21833"}, "participants": [{"athlete": {"displayName": "Player " + "x" * 80}}]}
                for i in range(90)]
        text = football.details_text(_summary(events=many), "ksa.1")
        self.assertLessEqual(len(text), football.MAX_MESSAGE)
        self.assertIn("<code>89'</code>", text)
        self.assertIn("…", text)

    def test_find_team_by_arabic_or_english_name(self):
        board = football.parse_scoreboard({"events": [
            _event(home=("1", "Al Hilal", "1"), away=("2", "Al Nassr", "0")),
            _event(eid="2", home=("3", "Real Madrid", "0"), away=("4", "Getafe", "0")),
            _event(eid="3", home=("5", "Sevilla", "0"), away=("6", "Atletico Madrid", "0"))]}, "ksa.1")
        by = {"ksa.1": board}
        for query in ("الهلال", "هلال", "الهلال السعودي", "hilal", "النصر"):
            self.assertEqual([m.key for m in football.find_matches(by, ("ksa.1",), query)], ["ksa.1:1"], query)
        self.assertEqual(len(football.find_matches(by, ("ksa.1",), "مدريد")), 2)
        self.assertEqual(football.find_matches(by, ("ksa.1",), "برشلونة"), [])
        self.assertEqual(football.find_matches(by, ("eng.1",), "الهلال"), [])        # مو من دوريات القروب


class MatchCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        football._MATCH_LAST.clear()
        football._REFRESH_LAST.clear()
        football._NOTICE_LAST.clear()
        football.SUMMARIES.clear()
        football._OFF.clear()
        now = datetime.now(timezone.utc)
        # الجاية لازم تكون «اليوم» بتوقيت اليمن — بعد 19:00 UTC ساعتين زيادة تطيح باليوم الثاني
        local = now.astimezone(football.YEMEN)
        day_end = local.replace(hour=23, minute=59, second=0, microsecond=0).astimezone(timezone.utc)
        upcoming = max(now + timedelta(seconds=30), min(now + timedelta(hours=2), day_end))
        self.board = football.parse_scoreboard({"events": [
            _event(home=("21833", "Al Hilal", "1"), away=("21965", "Al Nassr", "0"), clock="67'", start=now),
            _event(eid="2", state="post", status="STATUS_FULL_TIME", completed=True, start=now,
                   home=("5", "Al Ittihad", "2"), away=("6", "Al Ahli", "2")),
            _event(eid="3", state="pre", status="STATUS_SCHEDULED", start=upcoming,
                   home=("7", "Al Shabab", "0"), away=("8", "Al Fateh", "0"))]}, "ksa.1")
        self.patches = [
            patch.object(football, "power", new=AsyncMock(return_value=0)),
            patch.object(football, "get_settings", new=AsyncMock(return_value=(False, ("ksa.1",)))),
            patch.object(football, "_day_matches", new=AsyncMock(return_value=({"ksa.1": self.board}, set()))),
            patch.object(football, "disabled_commands", new=AsyncMock(return_value=set())),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()

    def test_commands_are_known(self):
        for text in ("احداث المباراة", ".احداث المباراة الهلال", "أحداث المباراة النصر", "تفاصيل المباراة الهلال",
                     "احصائيات المباراة الهلال", "تعطيل مباريات اليوم", ".تفعيل احداث المباراة", "تعطيل دوريات الكرة"):
            self.assertTrue(football._is_football(text), text)
        for command in (*football.MATCH_PREFIXES, *football.TOGGLE_ON, *football.TOGGLE_OFF):
            self.assertIn(command, KNOWN_COMMANDS)
        self.assertFalse(football._is_football("احداثيات"))

    async def test_team_name_brings_live_details_for_everyone_with_refresh_button(self):
        with patch.object(football, "fetch_summary", new=AsyncMock(return_value=_summary())) as fetch:
            message = _msg("احداث المباراة الهلال")
            await football.football_command(message)
        fetch.assert_awaited_once_with("ksa.1", "1")
        text = message.reply.await_args.args[0]
        self.assertIn("الاستحواذ", text)
        self.assertIn("أبرز الأحداث", text)
        button = message.reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual((button.text, button.callback_data), ("🔄 تحديث", "fbm:ksa.1:1"))
        football.power.assert_not_awaited()

    async def test_no_team_lists_live_then_finished_matches(self):
        message = _msg("احداث المباراة")
        await football.football_command(message)
        rows = message.reply.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([r[0].callback_data for r in rows], ["fbm:ksa.1:1", "fbm:ksa.1:2"])   # الجاية ما تنعرض
        self.assertTrue(rows[0][0].text.startswith("🔴 الهلال 1-0 النصر"))

    async def test_upcoming_and_unknown_team(self):
        message = _msg("احداث المباراة الشباب")
        await football.football_command(message)
        self.assertIn("تبدأ الساعة", message.reply.await_args.args[0])
        message = _msg("احداث المباراة برشلونة")
        await football.football_command(message)
        self.assertIn("ما لقيت مباراة", message.reply.await_args.args[0])

    async def test_refresh_button_edits_and_respects_gap(self):
        message = SimpleNamespace(chat=SimpleNamespace(id=-100), message_id=9, edit_text=AsyncMock())
        query = SimpleNamespace(data="fbm:ksa.1:1", message=message, answer=AsyncMock())
        with patch.object(football, "fetch_summary", new=AsyncMock(return_value=_summary())):
            await football.match_callback(query)
            self.assertIn("الهلال <b>1 - 0</b> النصر", message.edit_text.await_args.args[0])
            self.assertIn("تم التحديث", query.answer.await_args.args[0])
            await football.match_callback(query)
        self.assertEqual(message.edit_text.await_count, 1)
        self.assertIn("لحظات", query.answer.await_args.args[0])
        bad = SimpleNamespace(data="fbm:evil:1", message=message, answer=AsyncMock())
        await football.match_callback(bad)
        self.assertEqual(message.edit_text.await_count, 1)


class CommandToggleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile
        from pathlib import Path

        from zina import db
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(db, "DB_PATH", str(Path(self.tmp.name) / "t.db"))
        self.db_patch.start()
        await football.init_football_db()
        football._OFF.clear()
        football._NOTICE_LAST.clear()
        football._TODAY_LAST.clear()
        football._MATCH_LAST.clear()

    async def asyncTearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()
        football._OFF.clear()

    async def test_each_command_has_its_own_toggle_for_main_owner(self):
        with patch.object(football, "power", new=AsyncMock(return_value=500)):
            message = _msg("تعطيل مباريات اليوم")
            await football.football_command(message)
        self.assertIn("للمالك الأساسي", message.reply.await_args.args[0])
        self.assertEqual(await football.disabled_commands(-100), set())
        with patch.object(football, "power", new=AsyncMock(return_value=600)):
            for text, reply in (("تعطيل مباريات اليوم", "⛔ تم تعطيل مباريات اليوم"),
                                ("تعطيل احداث المباريات", "⛔ تم تعطيل احداث المباراة"),
                                ("تعطيل دوريات الكرة", "⛔ تم تعطيل دوريات الكرة")):
                message = _msg(text)
                await football.football_command(message)
                self.assertEqual(message.reply.await_args.args[0], reply)
                self.assertNotIn("reply_markup", message.reply.await_args.kwargs)
        football._OFF.clear()                                             # من القاعدة مو من الكاش
        self.assertEqual(await football.disabled_commands(-100), {"today", "match", "leagues"})
        self.assertEqual(await football.disabled_commands(-200), set())  # كل قروب لحاله

        with patch.object(football, "power", new=AsyncMock(return_value=900)), \
                patch.object(football, "_today", new=AsyncMock()) as today, \
                patch.object(football, "_match_command", new=AsyncMock()) as match:
            message = _msg("مباريات اليوم")
            await football.football_command(message)
            self.assertIn("⚠️ أمر «مباريات اليوم» معطّل", message.reply.await_args.args[0])
            message = _msg("نتائج الكرة")                                  # نفس الأمر: التنبيه ما يتكرر
            await football.football_command(message)
            message.reply.assert_not_awaited()
            await football.football_command(_msg("احداث المباراة الهلال"))
            today.assert_not_awaited()
            match.assert_not_awaited()

        with patch.object(football, "power", new=AsyncMock(return_value=600)):
            message = _msg("تفعيل مباريات اليوم")
            await football.football_command(message)
        self.assertEqual(message.reply.await_args.args[0], "✅ تم تفعيل مباريات اليوم")
        self.assertEqual(await football.disabled_commands(-100), {"match", "leagues"})

    async def test_disabled_match_command_blocks_refresh_button(self):
        await football.set_command(-100, "match", False, 1)
        message = SimpleNamespace(chat=SimpleNamespace(id=-100), message_id=9, edit_text=AsyncMock())
        query = SimpleNamespace(data="fbm:ksa.1:1", message=message, answer=AsyncMock())
        await football.match_callback(query)
        message.edit_text.assert_not_awaited()
        self.assertIn("معطّل", query.answer.await_args.args[0])


if __name__ == "__main__":
    unittest.main()


class SourceAgentTests(unittest.IsolatedAsyncioTestCase):
    """ESPN صار يرفض User-Agent فيه اسم بوت (403) — «المصدر ما رد الحين» كل مرة."""

    async def asyncSetUp(self):
        football._CLIENT.clear()
        football._UA["i"] = 0
        self.seen = []

    async def asyncTearDown(self):
        client = football._CLIENT.pop("c", None)
        if client is not None:
            await client.aclose()
        football._UA["i"] = 0

    def _install(self, handler):
        import httpx

        def factory(**kwargs):
            return real(transport=httpx.MockTransport(handler), **kwargs)
        real = httpx.AsyncClient
        return patch.object(football.httpx, "AsyncClient", side_effect=factory)

    async def test_no_bot_name_in_user_agent(self):
        import httpx

        def handler(request):
            self.seen.append(request.headers.get("user-agent", ""))
            return httpx.Response(200, json={"events": []})
        with self._install(handler):
            self.assertEqual(await football.fetch_league("eng.1", remember=False), [])
        self.assertNotIn("bot", self.seen[0].lower())
        self.assertIn("Chrome", self.seen[0])

    async def test_403_switches_agent_once_and_retries(self):
        import asyncio

        import httpx

        def handler(request):
            agent = request.headers.get("user-agent", "")
            self.seen.append(agent)
            return httpx.Response(403, text="Access Denied") if "Chrome" in agent else \
                httpx.Response(200, json={"events": []})
        with self._install(handler):
            results = await asyncio.gather(*(football.fetch_league(s, remember=False)
                                             for s in ("eng.1", "esp.1", "ita.1", "ger.1")))
        self.assertEqual(results, [[], [], [], []])                     # كلهم جابوا بعد التبديل
        self.assertEqual(football._UA["i"], 1)                         # بدّل مرة وحدة بس
