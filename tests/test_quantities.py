"""Fixed examples for localized clock arithmetic and unit conversions."""

import unittest

from local_ai.calculation import calculate
from scripts.evaluate_quantities import QUANTITY_CASES


class QuantityTest(unittest.TestCase):
    def test_numeric_cases(self):
        for question, expected in QUANTITY_CASES:
            with self.subTest(question=question):
                self.assertEqual(calculate(question + " 숫자만 알려 줘.", []), expected)

    def test_units_and_conversion_labels(self):
        for question, expected in (
            ("2.375 킬로미터를 미터로 바꿔 줘.", "2375 미터"),
            ("0.002톤을 그램으로 환산해 주세요.", "2000 그램"),
            ("1.125리터를 mL로 변환하면?", "1125 mL"),
            ("1일은 몇 시간?", "24 시간"),
            ("1분은 몇 시간이야?", "1/60 시간"),
            ("0.01 ms는 몇 초인가요?", "0.00001 초"),
            ("0.0000000000000000000025km는 몇 mm야?", "0.0000000000000025 mm"),
        ):
            with self.subTest(question=question):
                answer = calculate(question, [])
                self.assertTrue(answer.startswith(f"**{expected}**"))
                self.assertIn(f"= {expected}", answer)

    def test_noon_midnight_and_day_labels(self):
        for question, expected in (
            ("오전 9시 40분부터 95분 후는 몇 시야?", "11:15"),
            ("오전 12시에서 7분 전은?", "전날 23:53"),
            ("오후 12시 반부터 90분 전은?", "11:00"),
            ("오후 11시 반에서 30분 뒤면 몇 시인가요?", "다음 날 00:00"),
            ("정오에서 2시간 5분 전", "09:55"),
            ("자정부터 1440분 후", "다음 날 00:00"),
            ("13시 5분에서 30분 전은?", "12:35"),
            ("23:50에서 35분 뒤는?", "다음 날 00:25"),
        ):
            with self.subTest(question=question):
                answer = calculate(question, [])
                self.assertTrue(answer.startswith(f"**{expected}**"))
                self.assertIn(f"분 = {expected}", answer)
        self.assertEqual(calculate("23:50에서 35분 뒤는? 숫자만 주세요.", []), "0025")

    def test_elapsed_in_specific_units_and_combined(self):
        self.assertIn("**2시간 14분**", calculate("23:51부터 다음 날 02:05까지 몇 시간 몇 분이야?", []))
        self.assertIn("**1시간 0분**", calculate("정오부터 오후 1시까지 얼마나 걸려?", []))
        self.assertIn("**0.75시간**", calculate("12:15부터 13:00까지 몇 시간이야?", []))
        self.assertEqual(calculate("09:58부터 10:01까지 몇 초야? 숫자만.", []), "180")
        self.assertEqual(calculate("자정부터 다음날 자정까지 몇 분이야? 숫자만.", []), "1440")

    def test_reject_invalid_or_ambiguous_requests(self):
        for question in (
            "오전 13시부터 1시간 후", "25:00에서 20분 전", "03:600분 후", "03:07:03에서 1시간 전",
            "오후 1시 90분부터 30분 후", "오전 6시부터 1시간 75분 후", "정오에서 1441분 뒤",
            "9시 20분부터 5분 전", "23:10부터 01:00까지 몇 분이야?", "12:15부터 12:15까지 몇 시간?",
            "23:50부터 다음 날 00:10까지 얼마나 걸려? 숫자만.", "3월 3일 오전 9시부터 15분 뒤는?",
            "오후 3시부터 10분 뒤에 알려 줘", "KST 13:00에서 2시간 전", "자정부터 3시간 후를 UTC로",
            "1kg은 몇 m야?", "1 m는 몇 분?", "1mL는 몇 그램이야?", "1 달은 몇 시간이야?",
            "3 ML는 몇 L야?", "1 Mg은 몇 mg이야?", "1,23m는 몇 cm?", "1..2m는 몇 cm?",
            "1.2km는 몇 m인지 설명해 줘", "9876543210123456789012345m는 몇 cm야?",
        ):
            with self.subTest(question=question):
                self.assertIsNone(calculate(question, []))

    def test_replacements_depend_on_same_kind_of_completed_turn(self):
        def pair(prompt, tag="local:calc"):
            return [{"role": "user", "content": prompt},
                    {"role": "assistant", "model_tag": tag, "content": "생성된 수치 12345"}]

        start = pair("오전 9시 40분부터 95분 후는 몇 시야? HHMM 숫자만.")
        adjust = "그럼 시작 시간을 오후 10시로 바꾸면?"
        self.assertIn("23:35", calculate(adjust, start))
        self.assertIn("10:35", calculate("시작 시각을 09:00로 바꾸면?", start + pair(adjust)))
        size = pair("0.035km는 몇 m이야?")
        self.assertEqual(calculate("그럼 cm로 바꾸면? 숫자만.", size), "3500")
        self.assertIn("35000 mm", calculate("그럼 mm로는?", size + pair("그럼 cm로 바꾸면?")))
        self.assertIsNone(calculate("그럼 g으로 바꾸면?", size))
        self.assertIsNone(calculate(adjust, start + size))
        self.assertIsNone(calculate(adjust, start + pair("정오 40분 뒤는?", "local:fast")))
        self.assertIsNone(calculate("그럼 cm로 바꾸면?", size + pair("그럼 m로는?") * 10))
