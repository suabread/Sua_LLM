"""Whole-request parsing and independent checks for Korean word problems."""

import unittest
from unittest.mock import patch

from local_ai.multistep import solve


class MultistepTest(unittest.TestCase):
    def check_answer(self, question, expected, unit):
        answer = solve(question)
        display = f"{expected:,}" if isinstance(expected, int) else expected
        self.assertIsNotNone(answer, question)
        self.assertTrue(answer.startswith(f"**{display}{unit}**"), answer)
        self.assertIn("검산", answer)
        for suffix in (" 숫자만.", " 숫자만 알려 주세요.", " 숫자만 답해 줘"):
            self.assertEqual(solve(question + suffix), str(expected), question)
        return answer

    def test_minimum_bus_count(self):
        answer = self.check_answer("학생 128명과 교사 5명이 45인승 버스를 타려면 최소 몇 대가 필요해?", 3, "대")
        self.assertIn("한 대에 45명", answer)
        self.assertIn("128 + 5 = 133", answer)
        self.assertIn("90 < 133 ≤ 135", answer)
        self.check_answer("직원 32명을 한 대에 32명씩 태우면 버스가 몇 대 필요할까?", 1, "대")
        self.check_answer("버스 한 대에 32명씩 탈 수 있어. 65명이 모두 타려면 최소 몇 대가 필요해?", 3, "대")
        self.check_answer("1,200명이 30인승 버스로 이동하면 몇 대가 필요해요?", 40, "대")
        small = self.check_answer("어린이 10명과 어른 3명이 20인승 버스를 타면 최소 몇 대야?", 1, "대")
        self.assertNotIn("더 필요", small)

    def test_box_capacity_is_distinct_from_remainder(self):
        self.check_answer("사과 123개를 한 상자에 8개씩 담으면 최소 몇 상자가 필요해?", 16, "상자")
        self.check_answer("사과 123개를 8개씩 상자에 담으면 몇 개 남아?", 3, "개")
        self.check_answer("책 32권을 8권씩 상자에 담으면 상자가 몇 개 필요해?", 4, "상자")
        self.check_answer("연필 32자루를 상자당 8자루씩 담으면 몇 자루가 남을까?", 0, "자루")
        self.check_answer("사과 7개를 상자에 8개씩 담으면 몇 상자가 필요해?", 1, "상자")

    def test_round_up_and_remainder_at_each_side_of_a_multiple(self):
        for size in (1, 2, 7, 20, 1203):
            for factor in (1, 3, 100):
                for offset in (-1, 0, 1):
                    n = size * factor + offset
                    if n:
                        q = f"{n}개를 상자에 {size}개씩 담으면 "
                        self.assertEqual(solve(q + "몇 상자가 필요해? 숫자만."), str(-(-n // size)))
                        self.assertEqual(solve(q + "몇 개 남아? 숫자만."), str(n % size))

    def test_price_quantity_discount_shipping_and_balance(self):
        self.check_answer("1,200원짜리 노트 3권과 700원짜리 펜 2자루를 사면 총 얼마야?", 5000, "원")
        self.check_answer("상품 48,000원을 15% 할인받고 배송비 3,000원을 더하면 총 얼마야?", 43800, "원")
        self.check_answer("예산 50,000원으로 12,000원짜리 책 3권을 사고 배송비 3,000원을 내면 얼마가 남아?",
                          11000, "원")
        answer = self.check_answer("예산 20,000원으로 한 개에 2,300원인 사과 3개와 개당 1,800원인 배 2개를 사고 "
                                   "전체 금액에서 10% 할인받고 배송비 3,000원을 더하면 잔액은 얼마야?", 7550, "원")
        self.assertIn("2300 × 3 + 1800 × 2 = 10500", answer)
        self.assertIn("10500 − 1050 = 9450", answer)
        self.assertIn("9450 + 3000 = 12450", answer)
        self.assertIn("20000 − 12450 = 7550", answer)
        self.assertIn("12450 − 3000 + 1050 = 10500", answer)

    def test_zero_and_decimal_discount(self):
        self.check_answer("800원짜리 3개를 12.5% 할인받으면 최종 금액은?", 2100, "원")
        self.check_answer("상품 8,200원을 100% 할인받고 배송비 2500원을 추가하면 결제액은 얼마야?", 2500, "원")
        self.check_answer("예산 4500원으로 1500원짜리 3개를 사면 얼마 남아?", 0, "원")

    def test_weighted_mean(self):
        self.check_answer("중간고사 80점(40%), 기말고사 95점(60%)의 가중 평균은 몇 점이야?", 89, "점")
        self.check_answer("과제 87점 15%, 출석 100점 25%, 기말 78점 60%면 최종 점수는?", "84.85", "점")
        self.check_answer("83점 33%와 83점 67%의 가중평균은?", 83, "점")
        self.check_answer("중간 73.5점(37.5%), 기말 92점(62.5%)의 가중평균은?", "85.0625", "점")
        self.check_answer("과제 0.01점 33.33%, 퀴즈 0.02점 33.33%, 기말 0점 33.34%의 가중평균은?",
                          "0.009999", "점")

    def test_weighted_check_uses_the_displayed_value(self):
        with patch("local_ai.multistep.evaluate", return_value="89.01"):
            self.assertIsNone(solve("중간 80점(40%), 기말 95점(60%)의 최종 점수는?"))

    def test_unhandled_ambiguous_or_invalid_inputs(self):
        for question in (
            "125명이 0인승 버스를 타면 최소 몇 대가 필요해?", "0명이 45인승 버스를 타면 몇 대가 필요해?",
            "5명이 3인승 버스와 4인승 버스를 타려면 최소 몇 대 필요해?", "101명을 버스에 태우면 몇 대 필요해?",
            "50명이 25인승 버스를 타면 몇 대가 필요해? 운전자는 빼 줘.", "학생 1 5명이 5인승 버스를 타면 몇 대야?",
            "21개를 한 상자에 2권씩 담으면 몇 상자가 필요해?", "10개를 2개씩 담으면 몇 병이 남아?",
            "12개를 0개씩 담으면 몇 개가 남아?", "10개를 상자에 3개씩 담으면 몇 상자가 필요하고 몇 개 남아?",
            "예산 3000원으로 2500원짜리 2개를 사면 얼마 남아?", "한 권에 1200원인 사과 4개를 사면 총 얼마야?",
            "1500원짜리 2개와 배송비는 얼마야?", "1500원짜리 2개와 총 얼마야?", "1,00원짜리 2개는 얼마야?",
            "1000원짜리 0개를 구매하면 총 얼마야?", "가격을 1,200원에서 3% 올리면?",
            "999원짜리 2개를 10% 할인받으면 얼마야?", "1500원짜리 2개를 101% 할인받으면 총 얼마야?",
            "100원짜리 2개를 사고 배송비 100원을 더하면 총 얼마야? 숫자만 주지 말고 설명도 해 줘.",
            "사과 3개와 배 2개를 사면 얼마야?", "2000원짜리 2개를 사면 얼마야? 왜 그런지 검토해 줘.",
            "70점(30%), 90점(60%)의 가중평균은?", "70점(60%), 90점(60%)의 가중평균은?",
            "70점(33.33%), 90점(66.66%)의 가중평균은?", "70점(30.001%), 90점(69.999%)의 가중평균은?",
            "75점(50%), 55점(50%)의 가중평균은? 만점 기준으로 환산해 줘.",
            "70점(30%, 90점(70%)의 가중평균은?", "50점 70%, 100점 30%면 최종 점수는? 소수점 둘째 자리까지",
            "1000원짜리 4개를 사면 총 얼마야?\n숫자만", "3" * 321 + "명과 2명이 20인승 버스를 타면 몇 대야?",
        ):
            with self.subTest(question=question):
                self.assertIsNone(solve(question))
