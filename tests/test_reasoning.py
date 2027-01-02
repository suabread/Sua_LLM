"""Local routing, grounded arithmetic and transparency of prompt selection."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.assistant import automatic_mode
from local_ai.calculation import calculate
from local_ai.store import Store
from scripts.evaluate_arithmetic import CASES

if __package__:
    from .test_app import FakeEngine
else:
    from test_app import FakeEngine


class CalculationTest(unittest.TestCase):
    def test_numeric_answers_for_reference_questions(self):
        for question, expected in CASES:
            with self.subTest(question=question):
                self.assertEqual(calculate(question + " 숫자만 알려 줘.", []), expected)
        self.assertEqual(calculate("120에서 15% 감소하면 얼마야? 숫자만", []), "102")
        self.assertEqual(calculate("1 ÷ 3은 얼마인가요? 숫자만 주세요.", []), "1/3")
        self.assertIn("7", calculate("2 + 5 = ?", []))
        self.assertIn("12,345원", calculate("123,450원의 10%는 얼마야?", []))

    def test_every_word_has_to_be_understood(self):
        for question in ("가격을 800원에서 5% 인상해도 될까?", "2027-1", "2027/1", "2027-01-01",
                         "2 + 3! 숫자만", "2 + 3이 왜 5야?", "2 + 3\n4 + 5", "4 / 0", "15% 할인",
                         "10% 할인하면?", "3000원에서 120% 할인", "1,2원에서 20% 인상", "1.2.3 + 3",
                         "간단히 설명해 줘 2 + 3", "4*5=19", "2 + 3달러", "수식 8-1을 번역해 줘"):
            with self.subTest(question=question):
                self.assertIsNone(calculate(question, []))

    def test_deep_when_constraints_interact(self):
        for q in ("조건을 모두 만족하는 조합을 찾아 줘.", "회의 시간이 겹치지 않게 배정해.",
                  "주장에 대한 반례가 있는지 확인해 줘.", "최소 비용으로 배분해 줘."):
            self.assertEqual(automatic_mode(q, []), "deep")
        for q in ("일정 알려 줘", "영어로 '조건'은 뭐야?", "반례의 뜻은?", "약속을 2027-02-01에 잡았어."):
            self.assertEqual(automatic_mode(q, []), "fast")

    def test_follow_code_state_or_multiple_logical_constraints(self):
        for q in ("이 파이썬 코드의 출력은? print([3, 4][-1])", "실행 결과는? console.log(3 + '5')",
                  "상자 세 개를 역순으로 놓으면 가운데에는 무엇이 있을까?", "이틀 뒤가 토요일이면 오늘은?"):
            self.assertEqual(automatic_mode(q, []), "deep")
        for q in ("파이썬은 무슨 언어야?", "사진을 출력하는 방법 알려 줘.", "회의 순서를 안내하는 글을 써 줘."):
            self.assertEqual(automatic_mode(q, []), "fast")


class LocalRoutingTest(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.engine.deep_ready = True
        self.engine.for_mode = lambda mode: self.engine
        self.store = Store(Path(self.enterContext(TemporaryDirectory())) / "routing.sqlite")
        app = create_app(self.store, self.engine, provider_keys={})
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1/api/"))

    def ask(self, question, mode="auto", **data):
        response = self.client.post("chat", json=dict(message=question, mode=mode, **data))
        response.raise_for_status()
        events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(events[-1]["type"], "done")
        self.latest = events[-1]
        self.text = "".join(e["text"] for e in events if e["type"] == "token")
        self.cid = events[0]["chat_id"]
        return events[0]["model_tag"]

    def test_repeated_changes_use_original_amount_without_model_or_storage_lookup(self):
        with patch.object(self.engine, "ensure", side_effect=AssertionError), \
             patch.object(self.store, "memories", side_effect=AssertionError), \
             patch.object(self.store, "documents", side_effect=AssertionError):
            self.assertEqual(self.ask("10,000원에서 10% 할인하면 얼마야?"), "local:calc")
            self.assertIn("9,000원", self.text)
            for rate, expected in [(15, "8500"), (25, "7500")]:
                self.assertEqual(self.ask(f"그럼 할인율을 {rate}%로 바꾸면? 숫자만", chat_id=self.cid), "local:calc")
                self.assertEqual(self.text, expected)
        self.assertEqual(self.store.chat(self.cid)["messages"][-1]["model_tag"], "local:calc")
        self.assertNotEqual(self.ask("인상률을 12%로 바꾸면?", chat_id=self.cid), "local:calc")
        self.assertNotEqual(self.ask("할인율을 10%로 바꾸면?", chat_id=self.cid), "local:calc")

    def test_explicit_modes_project_and_selected_documents_stay_with_model(self):
        self.assertEqual(self.ask("2 + 5", mode="fast"), "local:fast")
        self.assertEqual(self.text, "".join(self.engine.tokens))
        self.assertEqual(self.ask("2 + 5", mode="deep"), "local:deep")
        self.assertIn("각 제약", self.engine.messages[0]["content"])
        doc = self.store.add_document("수학", "두 수를 더합니다.")
        project = self.store.create_project("연습", "영어로 대답해", [])
        self.store.add_memory("존댓말 선호")
        for extra in (dict(document_ids=[doc["id"]]), dict(project_id=project["id"])):
            self.assertEqual(self.ask("2 + 5", **extra), "local:deep")
            self.assertNotIn("recalled", self.latest)
            self.assertNotIn("존댓말 선호", self.engine.messages[0]["content"])

    def test_output_hint_requires_a_trailing_request_and_does_not_hide_sources(self):
        for q in ("배정한 순서대로 이름만 적어 줘.", "명단을 JSON만 출력해 주세요.", "합은? 숫자만."):
            self.ask(q, mode="deep")
            self.assertIn("최종 응답에는", self.engine.messages[0]["content"])
            self.ask(q, mode="fast")
            self.assertNotIn("최종 응답에는", self.engine.messages[0]["content"])
        for q in ("숫자만 알려 주지 말고 풀이도 보여 줘.", "이름만으로는 알 수 있을까?"):
            self.ask(q, mode="deep")
            self.assertNotIn("최종 응답에는", self.engine.messages[0]["content"])
        doc = self.store.add_document("회의", "정원은 60명입니다.")
        self.ask("정원은? 숫자만 알려 줘.", mode="deep", document_ids=[doc["id"]])
        self.assertNotIn("최종 응답에는", self.engine.messages[0]["content"])
        self.assertIn("발췌문만", self.engine.messages[0]["content"])

    def test_recall_matches_budget_and_does_not_copy_facts_into_chat(self):
        self.store.add_memory("내 별명은 구름이다.")
        self.store.add_memory("나는 재즈를 좋아한다.")
        self.ask("내 별명이 뭐야?")
        self.assertEqual(len(self.latest["recalled"]), 1)
        self.assertNotIn("재즈", self.engine.messages[0]["content"])
        size = sum(len(m["content"]) for m in self.engine.messages)
        self.engine.context = size + 32 + self.engine.max_reply
        self.store.add_memory("존댓말 선호")
        self.ask("내 별명이 뭐야?")
        self.assertEqual(len(self.latest["recalled"]), 1)
        self.assertIn("구름", self.latest["recalled"][0]["content"])
        self.assertNotIn("존댓말 선호", self.engine.messages[0]["content"])
        self.assertNotIn("구름", str(self.store.chat(self.cid)))
        self.store.save_settings(dict(self.store.settings(), use_memories=False))
        self.ask("내 별명이 뭐야?")
        self.assertNotIn("recalled", self.latest)
        self.assertNotIn("구름", self.engine.messages[0]["content"])
