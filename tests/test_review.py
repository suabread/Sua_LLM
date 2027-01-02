"""Review and conversation summaries using isolated storage and two fake model passes."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.review import inspect_answer
from local_ai.store import Store

if __package__:
    from .test_app import FakeEngine
else:
    from test_app import FakeEngine


class AnswerCheckTest(unittest.TestCase):
    def test_check_labelled_amounts_and_do_not_confuse_negation_with_a_bullet(self):
        answer = """- 상품 합계: 12,000 × 3 = 36,000원
- 배송비 포함: 36,000 + 3,000 = 39,000원
- 잔액 · `50,000 − 39,000 = 10,000`원
-5 + 2 = -3
- 5 + 2 = -3
결과가 2 + 5 = 9인가요?
12 / 3 = 4%"""
        self.assertEqual(inspect_answer(answer, 0), dict(
            equations=4, corrections=["50,000 − 39,000 = 11000"], invalid_sources=[]))

    def test_exact_arithmetic_and_citations_ignore_code_and_links(self):
        answer = """1 ÷ 3 = 2/6
**(10 - 2) × 125 = 1,000**
$0.1 + 0.2 = 0.3$
6 × 7 = 41
1 / 0 = 0
a = 1
2027-01-02 = 2024
[1] [2] [5] [0] [5] [8](page) `data[9]`
```python
2 + 2 = 7
print(arr[6])
```"""
        self.assertEqual(inspect_answer(answer, 2), dict(
            equations=4, corrections=["6 × 7 = 42"], invalid_sources=[0, 5]))
        self.assertEqual(inspect_answer(answer, 0)["invalid_sources"], [])

    def test_report_size_is_bounded(self):
        result = inspect_answer("2 + 3 = 4\n" * 25 + " ".join(f"[{i}]" for i in range(40)), 1)
        self.assertEqual(result["equations"], 12)
        self.assertLessEqual(len(result["corrections"]), 12)
        self.assertLessEqual(len(result["invalid_sources"]), 12)


class ReviewTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(root / "review.sqlite")
        self.engine, self.deep = FakeEngine(), FakeEngine()
        self.engine.deep_ready = True
        self.engine.for_mode = Mock(return_value=self.deep)
        self.deep.tokens = ["내부 초안 <|im_start|>\n", "3 × 7 = 19"]
        self.engine.tokens = ["3 × 7", " = 21"]
        app = create_app(self.store, self.engine, provider_keys={"openai": "test-only"})
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1/api/"))

    def ask(self, message, mode="review", **extra):
        r = self.client.post("chat", json=dict(message=message, mode=mode, **extra))
        self.assertEqual(r.status_code, 200, r.text[:300])
        return [json.loads(line) for line in r.iter_lines()]

    def seed(self, *facts):
        cid = self.store.create_chat("여름 회의")["id"]
        for fact in (*facts, *["가벼운 인사"] * 10):
            self.store.add_message(cid, "user", fact)
            self.store.add_message(cid, "assistant", "네.", model_tag="local:fast")
        return cid

    def test_only_final_answer_is_streamed_tagged_and_stored(self):
        question = "3 × 7"
        events = self.ask(question)
        self.engine.for_mode.assert_called_once_with("deep")
        self.assertEqual([e["phase"] for e in events if e["type"] == "phase"], ["draft", "review"])
        start = next(e for e in events if e["type"] == "start")
        self.assertEqual(start["model_tag"], "local:review")
        self.assertNotIn("내부 초안", str(events))
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "token"), "3 × 7 = 21")
        self.assertEqual(events[-1]["review"], dict(equations=1, corrections=[], invalid_sources=[]))
        self.assertEqual(self.deep.messages[-1], dict(role="user", content=question))
        self.assertEqual(self.engine.messages[:-2], self.deep.messages)
        self.assertIn("내부 초안", self.engine.messages[-2]["content"])
        self.assertNotIn("<|im_start|>", str(self.engine.messages))
        self.assertIn("3 × 7 = 21", self.engine.messages[-1]["content"])
        saved = self.store.chat(start["chat_id"])["messages"]
        self.assertEqual([m["content"] for m in saved], [question, "3 × 7 = 21"])
        self.assertEqual(saved[1]["model_tag"], "local:review")

    def test_word_problem_uses_an_independent_check_without_replacing_explicit_review(self):
        self.deep.tokens = ["네 대가 필요합니다."]
        self.engine.tokens = ["3대"]
        question = "학생 128명과 교사 5명이 45인승 버스를 타려면 최소 몇 대가 필요해?"
        events = self.ask(question)
        self.assertIn("90 < 133 ≤ 135", self.engine.messages[-1]["content"])
        self.assertEqual(events[-1]["type"], "done")
        events = self.ask(question, mode="auto")
        self.assertEqual(events[0]["model_tag"], "local:calc")
        self.assertIn("검산", events[1]["text"])
        self.assertNotIn("review", events[-1])
        project = self.store.create_project("연습", "영어로 답해 줘.", [])
        self.ask(question, project_id=project["id"])
        self.assertNotIn("90 < 133", self.engine.messages[-1]["content"])

    def test_withdrawn_value_stays_out_of_automatic_recall(self):
        cid = self.seed("모래성 행사 장소는 체육관이야.", "장소가 취소됐어.")
        answer = self.ask("모래성 행사 장소는 어디야?", mode="fast", chat_id=cid)
        self.assertEqual([e["index"] for e in answer[-1]["earlier"]], [2])
        self.assertIn("철회됨", str(self.engine.messages))
        self.assertNotIn("체육관", str(self.engine.messages))

    def test_request_for_conditions_includes_different_fields_in_same_chat(self):
        cid = self.seed("모래성 행사 장소는 달빛홀.", "모래성 행사 정원은 5명.", "모래성 행사 예산은 3만원.")
        done = self.ask("모래성 행사 조건을 정리해 줘.", mode="fast", chat_id=cid)[-1]
        self.assertEqual({e["index"] for e in done["earlier"]}, {0, 2, 4})

    def test_selected_document_preserved_in_both_passes_and_final_report_recomputed(self):
        cid = self.seed("소나무 회의 정원은 36명이야.", "소나무 회의 정원은 28명이야.")
        self.store.update_context(cid, project_id=None, count=24, revision=0, automatic=True, pins=[0])
        self.store.add_memory("소나무 회의 정원은 41명이야.")
        doc = self.store.add_document("공지", "소나무 회의 정원은 10명.")
        self.deep.tokens = ["참고 [3]"]
        self.engine.tokens = ["참고 [1] [7]\n5 + 5 = 9"]
        with patch("local_ai.app.recap", side_effect=AssertionError):
            events = self.ask("소나무 회의 정원은?", chat_id=cid, document_ids=[doc["id"]])
        for messages in (self.deep.messages, self.engine.messages):
            self.assertIn("10명", messages[0]["content"])
            for old in ("36명", "28명", "41명"):
                self.assertNotIn(old, str(messages))
        self.assertIn("3", self.engine.messages[-1]["content"])
        self.assertEqual(events[-1]["review"], dict(equations=1, corrections=["5 + 5 = 10"], invalid_sources=[7]))
        self.assertTrue({"earlier", "recalled", "conflicts"}.isdisjoint(events[-1]))
        self.assertEqual(self.store.chat(cid)["messages"][-1]["sources"][0]["id"], doc["id"])

    def test_unsupported_or_remote_review_rejected_before_any_generation(self):
        body = dict(mode="review", message="확인")
        remote = dict(provider="openai", model="gpt-test", confirmed=True)
        with patch("local_ai.app.stream_cloud") as stream:
            self.assertEqual(self.client.post("chat", json=dict(body, remote=remote)).status_code, 422)
            stream.assert_not_called()
        self.engine.deep_ready = False
        self.assertEqual(self.client.post("chat", json=body).status_code, 422)
        self.engine.for_mode.assert_not_called()
        self.assertEqual(self.store.chats(), [])

    def test_remote_and_calculator_never_receive_summary_or_private_draft(self):
        cid = self.seed("소나무 회의 정원은 36명이야.", "소나무 회의 정원은 28명이야.")
        question = "소나무 회의 정원은?"
        sent = []

        async def remote(provider, model, key, messages):
            sent.extend(messages)
            yield "확인 필요"

        with patch("local_ai.app.stream_cloud", remote), patch("local_ai.app.recap", side_effect=AssertionError):
            external = self.ask(question, mode="fast", chat_id=cid, remote=dict(
                provider="openai", model="gpt-test", confirmed=True))
            calculation = self.ask("3 × 7", mode="auto", chat_id=cid)
        self.assertEqual(sent, [dict(role="user", content=question)])
        self.assertEqual(calculation[0]["model_tag"], "local:calc")
        for events in (external, calculation):
            self.assertEqual(events[-1]["type"], "done")
            self.assertTrue({"conflicts", "review", "earlier"}.isdisjoint(events[-1]))
        self.engine.for_mode.assert_not_called()

    def test_insufficient_second_pass_space_preserves_existing_history(self):
        cid = self.seed("소나무 회의 장소는 도서관이야.")
        before = self.store.chat(cid)
        self.engine.context = 128
        with self.assertLogs("uvicorn.error", level="WARNING"):
            events = self.ask("소나무 회의 장소는?", chat_id=cid)
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("공간", events[-1]["detail"])
        self.assertNotIn("내부 초안", str(events))
        self.assertFalse(hasattr(self.engine, "messages"))
        self.assertEqual(self.store.chat(cid), before)

    def test_invalid_draft_or_first_answer_does_not_create_a_chat(self):
        invalid = (" ", "가" * 64001, "잘못\x00", "잘못\ud800")
        for stage, values in (("draft", (*invalid, "[답변 길이 제한에 도달했습니다.]")), ("review", invalid)):
            for value in values:
                with self.subTest(stage=stage, size=len(value)):
                    self.deep.tokens = [value] if stage == "draft" else ["내부 초안"]
                    self.engine.tokens = [value] if stage == "review" else ["검토됨"]
                    with self.assertLogs("uvicorn.error", level="WARNING"):
                        events = self.ask("확인")
                    self.assertEqual(events[-1]["type"], "error")
                    self.assertTrue(all(e["type"] in ("phase", "error") for e in events))
                    self.assertNotIn("내부 초안", str(events))
                    self.assertEqual(self.store.chats(), [])

    def test_invalid_following_chunk_preserves_valid_partial_answer(self):
        for good, bad in (("일부", "잘못\x00"), ("가" * 64000, "한도 초과")):
            with self.subTest(size=len(good)):
                self.engine.tokens = [good, bad]
                with self.assertLogs("uvicorn.error", level="WARNING"):
                    events = self.ask("답변 도중 중단")
                self.assertEqual(events[-1]["type"], "error")
                self.assertNotIn(bad, "".join(e.get("text", "") for e in events))
                start = next(e for e in events if e["type"] == "start")
                stored = self.store.chat(start["chat_id"])["messages"]
                self.assertEqual([m["role"] for m in stored], ["user", "assistant"])
                self.assertTrue(stored[1]["content"].startswith(good[:2]))
                self.assertTrue(stored[1]["content"].endswith("[응답 실패]"))
                self.assertLessEqual(len(stored[1]["content"]), 64000)

    def test_recap_and_conflict_references_remain_local_and_respect_opt_out(self):
        cid = self.seed("소나무 회의 정원은 36명이야.", "소나무 회의 정원은 28명이야.")
        self.seed("소나무 회의 정원은 99명이야.")
        path = "chats/" + cid + "/recap"
        snapshot = self.client.get(path).json()
        self.assertEqual(snapshot["messages"], self.store.chat(cid)["messages"])
        conflict, = snapshot["recap"]
        self.assertEqual(conflict["status"], "conflict")
        self.assertEqual([e["index"] for e in conflict["entries"]], [2, 0])
        question = "소나무 회의 정원은?"
        done = self.ask(question, mode="fast", chat_id=cid)[-1]
        self.assertEqual(done["conflicts"], [conflict])
        self.assertEqual({e["index"] for e in done["earlier"]}, {0, 2})
        prompt = self.engine.messages[0]["content"]
        for phrase in ("36명", "28명", "확인 필요"):
            self.assertIn(phrase, prompt)
        self.assertNotIn("99명", prompt)
        self.store.update_context(cid, project_id=None, count=26, revision=0, automatic=False, pins=[])
        with patch("local_ai.app.recap", side_effect=AssertionError):
            done = self.ask(question, mode="fast", chat_id=cid)[-1]
        self.assertEqual(done["type"], "done")
        self.assertNotIn("conflicts", done)
        self.assertNotIn("earlier", done)
        self.assertNotIn("36명", str(self.engine.messages))
        self.assertEqual(self.client.get(path).json()["recap"], [conflict])

    def test_explicit_update_overrides_dispute_without_requesting_confirmation(self):
        cid = self.seed("소나무 회의 정원은 36명이야.", "소나무 회의 정원은 28명이야.",
                        "정원을 17명으로 확정했어.")
        item, = self.client.get(f"chats/{cid}/recap").json()["recap"]
        self.assertEqual(item["status"], "updated")
        done = self.ask("소나무 회의 정원은?", chat_id=cid)[-1]
        self.assertEqual(done["type"], "done")
        self.assertNotIn("conflicts", done)
        self.assertEqual(done["earlier"][0]["index"], 4)
        for messages in (self.deep.messages, self.engine.messages):
            self.assertIn("17명", messages[0]["content"])
