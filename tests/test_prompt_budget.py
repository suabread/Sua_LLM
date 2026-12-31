"""Deterministic prompt-size and tokenizer call-count regression checks."""

import unittest

from local_ai.assistant import automatic_mode, prepare
from local_ai.engine import ModelError


class CountingEngine:
    max_reply = 128

    def __init__(self, budget=100_000):
        self.context = budget + self.max_reply + 32
        self.calls = 0

    @staticmethod
    def size(messages):
        return sum(8 + len(m["content"]) for m in messages)

    async def count(self, messages):
        self.calls += 1
        return self.size(messages)


class PromptBudgetTest(unittest.IsolatedAsyncioTestCase):
    def test_automatic_mode_is_local_and_uses_only_the_last_pair(self):
        for question in ("2026-12-31 행사 안내문을 써 줘", "문장 두 개만 써 줘", "파이썬이란?", "방금 글을 영어로 번역해 줘"):
            self.assertEqual(automatic_mode(question, []), "fast")
        for question in ("귤을 모둠마다 4개씩 주면 총 몇 개야?", "15 × 17", "코드 검토 부탁해", "시간 복잡도를 구해 줘"):
            self.assertEqual(automatic_mode(question, []), "deep")
        pair = [{"content": "학생 수는 24명이야."}, {"content": "알겠어요."}]
        self.assertEqual(automatic_mode("그러면 몇 조야?", pair), "deep")
        self.assertEqual(automatic_mode("그러면 몇 조야?", pair + [{"content": "새 주제"}] * 2), "fast")
        self.assertEqual(automatic_mode("한 줄에 12석으로 바꾸면?", [{"content": "몇 자리야?"}]), "deep")
        self.assertEqual(automatic_mode("제목을 12자로 바꾸면?", []), "fast")

    def setUp(self):
        self.question = "그 일정은 언제야?"
        self.history = [
            dict(role=role, content=str(i) + "가" * (50 * i))
            for i in range(1, 11) for role in ("user", "assistant")
        ]
        self.memories = [dict(content=f"기억 {i}") for i in range(12)]
        self.docs = [dict(name=f"문서 {i}", excerpt=f"일정 {i}") for i in range(4)]

    async def test_every_budget_boundary_matches_linear_eviction_order(self):
        # Reproduce each successive cut of the original linear algorithm.
        history, memories, docs = self.history[:], self.memories[:], self.docs[:]
        previous = None
        for removed in range(27):
            full = CountingEngine()
            expected, _ = await prepare(full, self.question, history, memories, docs)
            self.assertEqual(full.calls, 1)
            size = full.size(expected)
            for budget in {size, previous - 1 if previous else size}:
                with self.subTest(removed=removed, budget=budget):
                    engine = CountingEngine(budget)
                    result = await prepare(engine, self.question, self.history, self.memories, self.docs)
                    self.assertEqual(result, (expected, docs))
                    self.assertLessEqual(engine.calls, 6)
            previous = size
            if history:
                del history[:2]
            elif len(docs) > 1:
                docs.pop()
            elif memories:
                memories.pop()
            elif docs:
                docs.pop()
        self.assertEqual(engine.calls, 6)  # 27 calls before binary search
        self.assertEqual((len(self.history), len(self.memories), len(self.docs)), (20, 12, 4))

    async def test_reject_when_even_empty_history_does_not_fit(self):
        engine = CountingEngine(1)
        with self.assertRaises(ModelError):
            await prepare(engine, self.question, self.history, self.memories, self.docs)
        self.assertLessEqual(engine.calls, 6)

    async def test_follow_up_keeps_complete_pairs_without_old_source_metadata(self):
        history = [
            dict(role="assistant", content="잘린 답변"),
            dict(role="user", content="수정 전 질문"),
            dict(role="user", content="전시 일정 알려 줘."),
            dict(role="assistant", content="주말이에요.", sources=self.docs),
            dict(role="user", content="답변이 없는 질문"),
        ]
        engine = CountingEngine()
        messages, refs = await prepare(engine, self.question, history, [], [])
        self.assertEqual(engine.calls, 1)
        self.assertEqual(refs, [])
        self.assertEqual(messages[1:], [
            dict(role="user", content="전시 일정 알려 줘."),
            dict(role="assistant", content="주말이에요."),
            dict(role="user", content=self.question),
        ])
        self.assertNotIn("문서 0", messages[0]["content"])
