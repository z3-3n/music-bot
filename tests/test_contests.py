import unittest

from zina.contests import (map_numeric_answer, normalize_question,
                           can_start_contest_power, can_stop_contest_power)
from zina.roles import BASIC_POWER, ROLE_POWER
from zina.contests import _session_keyboard, can_transition_contest, CONTEST_START_PATTERN


class ContestAnswerMappingTests(unittest.TestCase):
    def test_number_maps_to_shuffled_original_index(self):
        order = [2, 0, 3, 1]
        self.assertEqual(map_numeric_answer(1, order), 2)
        self.assertEqual(map_numeric_answer(2, order), 0)
        self.assertEqual(map_numeric_answer(3, order), 3)
        self.assertEqual(map_numeric_answer(4, order), 1)

    def test_invalid_number_is_rejected(self):
        order = [2, 0, 3, 1]
        self.assertIsNone(map_numeric_answer(0, order))
        self.assertIsNone(map_numeric_answer(5, order))

    def test_invalid_order_is_rejected(self):
        self.assertIsNone(map_numeric_answer(1, [0, 1, 2]))
        self.assertIsNone(map_numeric_answer(1, [0, 1, 2, 4]))

    def test_question_normalization_ignores_case_and_spacing(self):
        self.assertEqual(normalize_question("  كم   عدد الكواكب؟ "), normalize_question("كم عدد الكواكب؟"))
        self.assertNotEqual(normalize_question("سؤال أول"), normalize_question("سؤال ثان"))


    def test_active_and_paused_keyboards_keep_finish_control(self):
        for status in ("active", "paused"):
            keyboard = _session_keyboard(42, status)
            callbacks = [
                button.callback_data
                for row in keyboard.inline_keyboard
                for button in row
            ]
            self.assertIn("ct:finish:42", callbacks)
        self.assertIn("ct:resume:42", [
            button.callback_data
            for row in _session_keyboard(42, "paused").inline_keyboard
            for button in row
        ])

class ContestStateTransitionTests(unittest.TestCase):
    def test_only_active_sessions_can_pause(self):
        self.assertTrue(can_transition_contest("active", "pause"))
        self.assertFalse(can_transition_contest("paused", "pause"))
        self.assertFalse(can_transition_contest("finished", "pause"))

    def test_only_paused_sessions_can_resume(self):
        self.assertTrue(can_transition_contest("paused", "resume"))
        self.assertFalse(can_transition_contest("active", "resume"))
        self.assertFalse(can_transition_contest("finished", "resume"))

    def test_finish_is_allowed_once_for_live_session_states(self):
        for status in ("active", "paused", "awaiting_more"):
            self.assertTrue(can_transition_contest(status, "finish"))
        self.assertFalse(can_transition_contest("finished", "finish"))

    def test_private_contest_deep_link_pattern_matches_start_payload(self):
        self.assertRegex("/start contest_manual_-100123", CONTEST_START_PATTERN)
        self.assertRegex("/start contest_ai_-100123", CONTEST_START_PATTERN)
        self.assertNotRegex("/start help", CONTEST_START_PATTERN)


class ContestPermissionTests(unittest.TestCase):
    def test_start_requires_basic_owner_or_higher(self):
        self.assertFalse(can_start_contest_power(ROLE_POWER["مالك"]))
        self.assertTrue(can_start_contest_power(ROLE_POWER["مالك اساسي"]))
        self.assertTrue(can_start_contest_power(ROLE_POWER["مطور"]))

    def test_stop_allows_group_owner_and_basic_or_higher(self):
        self.assertFalse(can_stop_contest_power(ROLE_POWER["منشئ"]))
        self.assertTrue(can_stop_contest_power(ROLE_POWER["مالك المجموعة"]))
        self.assertTrue(can_stop_contest_power(BASIC_POWER))
        self.assertTrue(can_stop_contest_power(ROLE_POWER["مطور"]))


if __name__ == "__main__":
    unittest.main()
