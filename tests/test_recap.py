"""A recap quotes what the user wrote, and never resolves a conflict by recency alone."""

from copy import deepcopy
import unittest

from local_ai.recap import recap, relevant_recap


def pair(text, answer="네.", tag="local:fast"):
    return [dict(role="user", content=text), dict(role="assistant", content=answer, model_tag=tag)]


def history(*texts):
    return [message for text in texts for message in pair(text)]


class RecapTest(unittest.TestCase):
    def test_withdrawn_conditions_keep_the_source_and_can_be_replaced(self):
        initial = "오색 모임 장소는 별관이고 정원은 90명이야."
        for change in ("오색 모임 장소는 미정이야.", "장소가 취소됐어.", "장소는 아직 미확정입니다.",
                       "오색 모임 장소 보류", "장소를 철회했어."):
            with self.subTest(change=change):
                messages = history(initial, change)
                place, capacity = recap(messages)
                self.assertEqual((place["field"], place["status"]), ("장소", "withdrawn"))
                self.assertEqual(place["entries"], [dict(index=2, excerpt=change),
                                                    dict(index=0, excerpt="오색 모임 장소는 별관")])
                self.assertEqual(capacity["status"], "current")
                self.assertEqual(relevant_recap("오색 모임 장소는 어디야?", [place, capacity]), [place])
                latest, _ = recap(messages + pair("장소를 체육관으로 변경했어."))
                self.assertEqual(latest["status"], "updated")
                self.assertEqual([e["index"] for e in latest["entries"]], [4, 2])
        for change in ("장소를 취소할까?", "장소 취소하지 마.", "오색 모임 장소 취소 내역 알려 줘.",
                       "다른 모임 장소는 취소됐어.", "오색 모임 장소는 취소가 아니야."):
            self.assertEqual(recap(history(initial, change)), recap(history(initial)))

    def test_requests_hypotheses_and_invalid_times_are_not_conditions(self):
        for text in ("장소는 강당이 아닙니다.", "장소를 결정해줘.", "장소는 광장일 수도 있어.",
                     "장소는 강당이니", "장소는 강당이면 좋겠어.", "장소 변경 가능해.",
                     "장소는 변경 예정이야.", "장소 후보는 별관이야.", "장소는 취소할까.",
                     "시간은 25:70이야.", "시작 시각은 오후 19시야.", "날짜는 4월 31일이야."):
            with self.subTest(text=text):
                self.assertEqual(recap(history("봄맞이 행사 " + text)), [])

    def test_explicit_event_cancellation_does_not_withdraw_other_topics(self):
        messages = history("별빛회의 장소는 영빈관이고 시간은 14:30이야.", "별빛 공연 장소는 극장이야.",
                           "별빛회의 시간은 오후 2시 반이야.")
        items = recap(messages)
        self.assertEqual(items[0]["topic"], "별빛회의")
        self.assertEqual(items[0]["status"], "current")
        self.assertEqual(recap(messages + pair("별빛회의가 취소될 수도 있어.")), items)
        self.assertEqual(recap(messages + pair("별빛 공연은 취소됐어.", tag="openai:test")), items)
        items = recap(messages + pair("별빛회의가 취소됐어."))
        meeting = relevant_recap("별빛회의 조건 정리해 줘.", items)
        self.assertEqual({item["field"] for item in meeting}, {"장소", "시간"})
        for item in meeting:
            self.assertEqual(item["status"], "withdrawn")
            self.assertEqual(item["entries"][0]["index"], 6)
        self.assertEqual(relevant_recap("별빛 공연 장소는?", items)[0]["status"], "current")
        items = recap(history("봄맞 장소는 강당.", "봄맞이 장소는 별관.", "봄맞이 취소됐어."))
        self.assertEqual([(i["topic"], i["status"]) for i in items], [("봄맞이", "withdrawn"), ("봄맞", "current")])
        items = recap(history("독서회 장소는 도서관."))
        self.assertEqual(relevant_recap("독서회는 장소가 어디야?", items), items)

    def test_chain_of_changes_and_ignored_turns(self):
        messages = history("신입생 회의 정원은 45명이야.", "정원을 30명으로 줄였어.", "정원을 25명으로 조정했어.")
        item, = recap(messages)
        self.assertEqual(item["status"], "updated")
        self.assertEqual([e["index"] for e in item["entries"]], [4, 2])
        self.assertEqual(recap(messages + pair("근데 저녁은 뭐 먹을까?") + pair("정원은 미정이야.")), [item])

    def test_explicit_field_wins_over_general_question_words(self):
        items = recap(history("책방 모임 날짜는 목요일, 시간은 오후 3시, 인원은 10명, 정원은 20명."))
        self.assertEqual([x["field"] for x in relevant_recap("책방 모임 시간은 언제야?", items)], ["시간"])
        self.assertEqual([x["field"] for x in relevant_recap("책방 모임 정원은 몇 명이야?", items)], ["정원"])

    def test_conflict_requires_explicit_correction_or_confirmation(self):
        messages = history("소나무 회의 정원은 36명이야.", "소나무 회의 정원은 28명이야.")
        saved = deepcopy(messages)
        items = recap(messages)
        self.assertEqual(items, [dict(topic="소나무 회의", field="정원", status="conflict", entries=[
            dict(index=2, excerpt=messages[2]["content"]), dict(index=0, excerpt=messages[0]["content"])])])
        self.assertEqual(messages, saved)
        for extra in ("정원을 28명으로 확정했어.", "소나무 회의 정원은 15명으로 변경했어.", "정정: 정원은 20명이야."):
            with self.subTest(extra=extra):
                item, = recap(messages + pair(extra))
                self.assertEqual(item["status"], "updated")
                self.assertEqual(item["entries"][0], dict(index=4, excerpt=extra))
                self.assertEqual(len(item["entries"]), 2)

    def test_implicit_subject_in_consecutive_changes_and_multiple_fields(self):
        messages = history("소나무 회의 장소는 강당이고 정원은 100명이야.",
                           "정원을 20명으로 변경했어.", "정원을 15명으로 정정해 줘.", "장소를 구청으로 바꿨어.")
        items = recap(messages)
        self.assertEqual([x["field"] for x in items], ["장소", "정원"])
        self.assertEqual([x["status"] for x in items], ["updated"] * 2)
        self.assertEqual([[e["index"] for e in x["entries"]] for x in items], [[6, 0], [4, 2]])
        for item in items:
            for e in item["entries"]:
                self.assertIn(e["excerpt"], messages[e["index"]]["content"])
        self.assertEqual(relevant_recap("소나무 회의 최종 장소와 정원 알려줘.", items), items)
        self.assertEqual(relevant_recap("소나무 회의 위치는 어디야?", items), items[:1])

    def test_duplicates_and_equivalent_numeric_values_are_not_changes(self):
        messages = history("기린 축제 예산은 50만 원, 정원은 1,200명이야.",
                           "기린 축제 예산은 500,000원입니다.", "기린 축제 정원은 1200 명.")
        items = recap(messages)
        self.assertEqual([x["status"] for x in items], ["current"] * 2)
        self.assertEqual([x["entries"][0]["index"] for x in items], [4, 2])
        self.assertEqual([len(x["entries"]) for x in items], [1, 1])

    def test_date_time_and_mixed_topic_sentences(self):
        messages = history("산들 학교 공연 신청일은 8월 23일로 정했어. 오름 학교 공연 신청일은 9월 7일입니다.",
                           "별빛 축제 일정은 금요일, 시작 시간은 오후 3시 반, 장소는 노을 광장이야.")
        items = recap(messages)
        self.assertEqual(len(items), 5)
        self.assertEqual([x["topic"] for x in relevant_recap("산들 학교 공연 신청일은?", items)], ["산들 학교 공연"])
        self.assertEqual([x["field"] for x in relevant_recap("별빛 축제 시작 시각은?", items)], ["시간"])
        self.assertEqual(relevant_recap("별빛 축제 조건을 정리해 줘.", items), items[:3])

    def test_different_topics_and_product_codes_do_not_cross(self):
        messages = history("햇빛 회의 장소는 도서관이야.", "햇빛 공연 장소는 대강당이야.",
                           "제품 XT-11 수량은 45개야.", "제품 XT-110 수량은 48개야.")
        items = recap(messages)
        self.assertEqual(len(items), 4)
        self.assertEqual(relevant_recap("햇빛 회의 장소가 어디였지?", items), items[-1:])
        self.assertEqual(relevant_recap("ＸＴ-１１ 수량 알려줘.", items), items[1:2])
        for query in ("햇빛 장소는?", "햇빛 워크숍 장소는?", "다른 회의 장소는?", "제품 XT-1 수량은?",
                      "햇빛 회의 예산이 얼마야?", "어디였지?", "회의 장소를 추천해 줘."):
            with self.subTest(query=query):
                self.assertEqual(relevant_recap(query, items), [])

    def test_unrelated_or_ineligible_pairs_break_the_implicit_topic(self):
        first = pair("기린 행사 정원은 35명이야.")
        for gap in (pair("쉬었다 올게."), pair("기린 행사 정원은 777명이야.", tag="openai:test"),
                    pair("기린 행사 정원은 777명이야.", "[응답 실패]"), pair("잘린 질문")[:1],
                    pair("기린 행사 정원은 777명이야.", "[응답 중지]"), pair("[작업] 기린 행사 정원은 777명.")):
            with self.subTest(gap=gap):
                self.assertEqual(recap(first + gap + pair("정원을 12명으로 변경했어.")), recap(first))

    def test_reject_requests_negation_hypotheses_and_generated_facts(self):
        for utterance in ("장소는 강당이야.", "소나무 회의 장소는 강당이야?", "소나무 회의 장소 변경 내역 알려 줘.",
                          "소나무 회의 장소는 미정이야.", "소나무 회의 장소는 강당이 아니야.",
                          "소나무 회의 장소는 어디였지", "소나무 회의 장소는 강당으로 바꿀까",
                          "만약 소나무 회의 정원이 80명이면", "소나무 회의 예산은 15만원일 수도 있어.",
                          "소나무 회의 장소는 강당 또는 도서관", "```\n소나무 회의 장소는 강당이야.\n```",
                          "소나무 회의 장소는 " + "가" * 500, "소나무 회의 장소는 강당. 변경하지 마."):
            with self.subTest(utterance=utterance):
                self.assertEqual(recap(pair(utterance, "소나무 회의 장소는 도서관.")), [])
        self.assertEqual(recap(pair("어디야?", "소나무 회의 장소는 강당.")), [])

    def test_bounded_output_order_and_original_offsets(self):
        messages = pair("남은 질문")[:1] + history(*(f"제{i}회 축제 정원은 {i}명이야." for i in range(1, 20)))
        items = recap(messages)
        self.assertEqual(len(items), 12)
        self.assertEqual([item["entries"][0]["index"] for item in items], list(range(37, 13, -2)))
        self.assertEqual(len(relevant_recap("제19회 축제 정원은?", items)), 1)
