"""Pure retrieval tests. All turns are synthetic and in memory."""

from copy import deepcopy
import unicodedata
import unittest

from local_ai.history import completed_pair, select_history


def pair(text, answer="확인했습니다.", tag="local:fast"):
    return [dict(role="user", content=text), dict(role="assistant", content=answer, model_tag=tag)]


def old(*turns):
    return [msg for t in turns for msg in pair(t)] + pair("산책 준비 팁 부탁해.") * 10


class HistorySelectionTest(unittest.TestCase):
    def test_original_index_only_before_recent_window(self):
        history = old("청록팀의 배포일은 4월 7일이야.")
        question = "청록팀 배포일이 언제였지?"
        self.assertEqual(select_history(question, history[:-1]), [])
        self.assertEqual(select_history(question, history), [dict(index=0, excerpt=history[0]["content"])])
        history.insert(0, dict(role="user", content="답하지 않은 청록팀 질문"))
        history[2].pop("model_tag")
        original = deepcopy(history)
        self.assertEqual(select_history(question, history), [dict(index=1, excerpt=history[1]["content"])])
        self.assertEqual(history, original)

    def test_only_local_successful_question_text(self):
        legacy = pair("바다숲 지원금은 10만원이야.")
        legacy[1].pop("model_tag")
        self.assertIs(completed_pair(*legacy), True)
        for values in (pair("[작업] 바다숲"), pair("바다숲", "[작업 결과] 완료"),
                       pair("바다숲", "일부 [응답 중지]"), pair("바다숲", "[응답 실패]"),
                       pair("바다숲", "긴 답변 [답변 길이 제한에 도달했습니다.]"),
                       pair("바다숲", " "), pair("  "), pair("바다숲", tag="openai:example"),
                       pair("바다숲", tag="anthropic:example"), pair("바다숲", tag="gemini:example"),
                       pair("바다숲", tag="unknown"), legacy[::-1]):
            with self.subTest(values=values):
                self.assertIs(completed_pair(*values), False)
                self.assertEqual(select_history("바다숲", values + old()), [])
        unrelated = pair("국립공원", "바다숲 지원금은 5억입니다.")
        unrelated[1]["sources"] = [{"excerpt": "바다숲"}]
        self.assertEqual(select_history("바다숲", unrelated + old()), [])

    def test_korean_and_english_identifiers_are_atomic(self):
        history = old("The XT-1200 delivery window is Friday.",
                      "The XT-120 delivery window is Monday.", "The XT-121 delivery window is Tuesday.")
        self.assertEqual(select_history("What was the ＸＴ-１２０ delivery window?", history)[0]["index"], 2)
        self.assertEqual(select_history("XT-12 배송 일정 알려 줘.", history), [])
        self.assertEqual(select_history("XT-1200의 배송일은?", history)[0]["index"], 0)

    def test_window_edges_cannot_create_shorter_identifiers(self):
        # The first window ends at 500, the second begins at 400.
        for offset, code in ((494, "XT-1200"), (494, "ＸＴ-１２００"), (399, "AXT-120"),
                             (397, "AA-XT-120"), (494, "XT-120.1")):
            with self.subTest(offset=offset, code=code):
                text = "x" * (offset - 1) + " " + code + " 배송은 금요일이야. " + "x" * 600
                self.assertEqual(select_history("XT-120 배송 일정 알려 줘.", old(text)), [])
                hit = select_history(code + " 배송 일정 알려 줘.", old(text))[0]
                self.assertIn(code, hit["excerpt"])
                self.assertIn(hit["excerpt"], text)
                self.assertLessEqual(len(hit["excerpt"]), 500)

    def test_same_subject_latest_fact_and_recent_correction(self):
        history = old("모래빛 회의 정원은 30명이야.", "모래빛 회의 정원은 45명으로 변경했어.")
        self.assertEqual([r["index"] for r in select_history("모래빛 회의 정원 알려 줘.", history)], [2])
        history[-2:] = pair("모래빛 정원은 60명으로 정정할게.")
        self.assertEqual(select_history("모래빛 회의 정원 알려 줘.", history), [])

    def test_newer_budget_does_not_hide_a_different_fact(self):
        history = old("모래빛 회의 장소는 해오름홀.", "모래빛 회의 예산은 8만원으로 변경했어.")
        self.assertEqual([r["index"] for r in select_history("모래빛 회의 장소 알려 줘.", history)], [0])
        self.assertCountEqual([r["index"] for r in select_history("모래빛 장소와 예산 알려 줘.", history)], [0, 2])

    def test_immediate_correction_with_omitted_subject_stays_in_scope(self):
        history = old("소나무 회의 정원은 36명입니다.", "정원을 10명으로 변경했어.")
        self.assertEqual([r["index"] for r in select_history("소나무 회의 정원은?", history)], [2])
        self.assertEqual(select_history("다른팀 회의 정원은?", history), [])
        self.assertEqual(select_history("소나무 회의 정원은?", history[:-2]), [])
        history[1]["model_tag"] = "gemini:example"
        self.assertEqual(select_history("소나무 회의 정원은?", history), [])

    def test_consecutive_corrections_keep_the_latest_value_and_stop_at_a_break(self):
        question = "소나무 회의 정원은?"
        fact = "소나무 회의 정원은 36명이야."
        history = old(fact, "정원을 20명으로 변경했어.", "정원을 15명으로 변경했어.")
        self.assertEqual(select_history(question, history), [dict(index=4, excerpt=history[4]["content"])])
        self.assertEqual(select_history(question, history[:-2]), [])
        for other in (pair("산책 준비 팁 부탁해."), pair("다른팀 정원은 5명이야."),
                      pair("정원을 20명으로 변경했어.", tag="openai:example"),
                      pair("정원을 20명으로 변경했어.", answer="[응답 중지]")):
            separated = pair(fact) + other + old("정원을 15명으로 변경했어.")
            self.assertEqual(select_history(question, separated), [dict(index=0, excerpt=fact)])

    def test_multi_field_question_keeps_updates_and_the_remaining_fact(self):
        question = "소나무 회의 장소와 정원은?"
        fact = "소나무 회의 장소는 강당이고 정원은 100명이야."
        for correction in ("소나무 회의 정원은 15명으로 변경했어.", "정원을 15명으로 변경했어."):
            with self.subTest(correction=correction):
                history = old(fact, correction)
                self.assertCountEqual([r["index"] for r in select_history(question, history)], [0, 2])
                self.assertEqual([r["index"] for r in select_history(question, history[:-2])], [0])
                for venue in ("소나무 장소는 구청으로 변경했어.", "장소를 구청으로 변경했어."):
                    history = old(fact, correction, venue)
                    self.assertCountEqual([r["index"] for r in select_history(question, history)], [2, 4])
                    self.assertEqual([r["index"] for r in select_history("소나무 회의 장소는?", history)], [4])
                    self.assertEqual(select_history(question, history[:-4]), [])

    def test_question_repeated_later_does_not_replace_actual_information(self):
        history = old("소나무 회의 정원은 36명입니다.", "소나무 회의 정원이 몇 명이지?")
        self.assertEqual([r["index"] for r in select_history("소나무 회의 정원은?", history)], [0])

    def test_request_without_question_mark_does_not_override_a_fact(self):
        history = old("소나무 회의 정원은 36명입니다.", "소나무 회의 정원 변경 내역 알려 줘.")
        for messages in (history, history[:-2]):
            found = select_history("소나무 회의 정원은?", messages)
            self.assertEqual([r["index"] for r in found], [0])

    def test_no_recall_for_unrelated_questions_and_bare_numbers(self):
        history = old("연두팀 프로젝트 신청일은 10월 10일입니다.", "내가 좋아하는 색은 초록색이야.")
        for query in ("  ", "10", "아까 뭐라고 했지?", "다시 알려 줘.", "다른팀 프로젝트 일정 알려 줘.",
                      "What did I say?", "나래팀 신청일이 언제였지?"):
            with self.subTest(query=query):
                self.assertEqual(select_history(query, history), [])
        self.assertEqual(select_history("노을팀 축제 장소 알려 줘.", old("한빛팀 축제 장소는 서울이야.")), [])

    def test_number_tie_break_and_multiple_subjects(self):
        history = old("벽화 행사 참가자 150명은 공원에서 모여.", "벽화 행사 참가자 160명은 광장에서 모여.")
        self.assertEqual(select_history("벽화 행사 참가자 150명은 어디서 모여?", history)[0]["index"], 0)
        history = old("AA-90은 2대", "BB-90은 3대", "CC-90은 4대", "DD-90은 5대", "DD-90은 5대")
        found = select_history("AA-90 BB-90 CC-90 DD-90 수량이 얼마지?", history)
        self.assertEqual([r["index"] for r in found], [8, 4, 2])

    def test_long_text_returns_an_original_contiguous_window(self):
        mark = unicodedata.normalize("NFD", "마루터기")
        fact = mark + " 출발 시각은 09:45입니다."
        for size in (0, 488, 1600, 3912):
            text = "x" * size + " " + fact + " " + "x" * (3950 - size)
            excerpt = select_history("마루터기 출발 시각은?", old(text))[0]["excerpt"]
            self.assertLessEqual(len(excerpt), 500)
            self.assertIn(excerpt, text)
            self.assertIn(fact, excerpt)
