"""Exact calculations, rejected input and work limits for the local calculator."""

from fractions import Fraction
import unittest

from local_ai.arithmetic import evaluate


class ArithmeticTest(unittest.TestCase):
    def check_cases(self, cases):
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(evaluate(expression), expected)

    def decline(self, *expressions):
        for expression in expressions:
            with self.subTest(expression=expression):
                self.assertIsNone(evaluate(expression))

    def test_precedence_associativity_and_signs(self):
        self.check_cases({
            "1 + 2 * 3 - 4 / 2": "5",
            "8 / 4 / 2": "1",
            "10-5-3": "2",
            "-(2 + 3) * (-4 + 1)": "15",
            "2 - -3 * +4": "14",
            "1 / (2 / (3 + 4))": "3.5",
            "1/2-10": "-9.5",
            "-1 / -2 + .5": "1",
        })

    def test_width_and_grouping(self):
        self.check_cases({
            " 1,234,567.89\t+ 0.11 ": "1234568",
            "１，２３４．５＋（７×２）÷２": "1241.5",
            "　（５－３）＊４／２　": "4",
            "−3×(−2−4)": "18",
            "12÷12÷12": "1/12",
        })

    def test_exact_result_no_rounding_or_exponents(self):
        self.check_cases({
            "0.10 + 0.20": "0.3",
            "0.001 * 0.00002": "0.00000002",
            "3.0 / -40": "-0.075",
            "0.1 / 0.3": "1/3",
            "19 / -6 + 0.5": "-8/3",
            "1 / 3 * 3 - 1": "0",
            "9,007,199,254,740,993 + 2": "9007199254740995",
            "1 / 1,099,511,627,776": "0.0000000000009094947017729282379150390625",
        })
        for d in range(1, 100):
            with self.subTest(d=d):
                result = evaluate(f"17 / {d}")
                self.assertEqual(Fraction(result), Fraction(17, d))

    def test_dates_phones_and_non_arithmetic(self):
        self.decline(
            "2026-12-31", "2027/1/1", "2026-10", "27-01-01", "31/12/2026", "2027−01−01", "010−0000−0000",
            "２０２７－０１－０１", "010-0000-0000", "02-000-0000", "(02) 000-0000",
            "+82-10-0000-0000", "010-00000000", "1588-0000",
            "", " ", "10", "-2", "(-42)", "1,234.5", "12시 5분", "1+2원", "10% 할인",
            "2+3은 얼마야?", "2+3=5", "2²+1", "⅓+2", "3x4", "5**2", "5//2",
            "x + 1", "1e6 + 2", "abs(-1)", "1+2 # memo", "print(123)", "3 + 1\n4 + 5",
        )

    def test_incomplete_and_invalid_expressions(self):
        self.decline(
            ".", "-", "1+", "1+-", "1---2", "*/1", "(", "()", "(1+2", "1+2)",
            "1(2+3)", "(2+3)(4-1)", "2 + 3 4", "1,+2", "1,20+3", "12,3456+7",
            "1234,567+1", "0.1,234+1", "1.2.3+4", "1.+2", "1 / 0", "5/(1-1)", "0÷(-0.0)",
        )

    def test_bounds_include_intermediate_values(self):
        literal = "9" * 24
        self.check_cases({
            " " * 253 + "1+2": "3",
            literal + "+1": "1" + "0" * 24,
            "(" * 12 + "2+3" + ")" * 12: "5",
            "1+" * 32 + "1": "33",
        })
        self.decline(
            " " * 254 + "1+2", literal + "0+1", "(" * 13 + "2+3" + ")" * 13,
            "1+" * 33 + "1", (literal + "*") * 4 + "0", "1" + ("/" + literal) * 4,
            "1" + ("/" + str(2**60)) * 3,
        )
