import unittest

from zina.polls import (
    can_close_poll,
    format_poll_results,
    parse_poll_payload,
    parse_quiz_payload,
)
from zina.roles import ROLE_POWER


class PollPayloadTests(unittest.TestCase):
    def test_regular_poll_accepts_two_options(self):
        self.assertEqual(
            parse_poll_payload("أفضل لون؟ | أسود | أزرق"),
            ("أفضل لون؟", ["أسود", "أزرق"]),
        )

    def test_regular_poll_accepts_numbered_newline_options(self):
        self.assertEqual(
            parse_poll_payload("أفضل لون؟\n1. أسود\n2. أزرق"),
            ("أفضل لون؟", ["أسود", "أزرق"]),
        )

    def test_quiz_accepts_numbered_newline_options(self):
        self.assertEqual(
            parse_quiz_payload("عاصمة اليمن؟\n١- صنعاء\n٢- عدن\n٣- تعز"),
            ("عاصمة اليمن؟", ["صنعاء", "عدن", "تعز"]),
        )

    def test_quiz_accepts_two_options(self):
        self.assertEqual(
            parse_quiz_payload("هل صنعاء عاصمة اليمن؟ | نعم | لا"),
            ("هل صنعاء عاصمة اليمن؟", ["نعم", "لا"]),
        )

    def test_quiz_accepts_correct_answer_and_two_distractors(self):
        self.assertEqual(
            parse_quiz_payload("عاصمة اليمن؟ | صنعاء | عدن | تعز"),
            ("عاصمة اليمن؟", ["صنعاء", "عدن", "تعز"]),
        )

    def test_duplicate_options_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("اختر | نعم | نعم")

    def test_blank_option_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("اختر | نعم | ")

    def test_too_many_options_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("اختر | " + " | ".join(str(i) for i in range(11)))

    def test_long_question_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("س" * 301 + " | نعم | لا")

    def test_poll_creator_can_close_own_poll(self):
        self.assertTrue(can_close_poll(123, 123, 0))

    def test_manager_can_close_any_poll(self):
        self.assertTrue(can_close_poll(456, 123, ROLE_POWER["مدير"]))

    def test_regular_member_cannot_close_another_users_poll(self):
        self.assertFalse(can_close_poll(456, 123, ROLE_POWER["مميز"]))

    def test_poll_without_creator_requires_manager(self):
        self.assertFalse(can_close_poll(456, None, ROLE_POWER["ادمن"]))


    def test_poll_rejects_option_over_telegram_limit(self):
        with self.assertRaises(ValueError):
            parse_poll_payload("اختر | " + ("خ" * 101) + " | لا")

    def test_quiz_rejects_empty_question(self):
        with self.assertRaises(ValueError):
            parse_quiz_payload(" | نعم | لا")

    def test_poll_result_counts_are_rendered_for_every_option(self):
        result = format_poll_results(
            "السؤال", ["الأول", "الثاني", "الثالث"], "regular", None,
            {0: 3, 2: 1}, 4
        )
        self.assertIn("1. الأول — 3 صوت", result)
        self.assertIn("2. الثاني — 0 صوت", result)
        self.assertIn("3. الثالث — 1 صوت", result)
        self.assertIn("إجمالي المصوتين المسجلين: 4", result)
        self.assertNotIn("|", result)

    def test_poll_results_escape_user_supplied_html(self):
        result = format_poll_results(
            "<b>سؤال</b>", ["<script>", "نعم"], "quiz", 1, {0: 2, 1: 3}, 5
        )
        self.assertIn("&lt;b&gt;سؤال&lt;/b&gt;", result)
        self.assertIn("&lt;script&gt;", result)
        self.assertNotIn("<script>", result)
        self.assertIn("2. نعم ✅", result)


if __name__ == "__main__":
    unittest.main()
