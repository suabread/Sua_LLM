"""Deterministic prompt-size and tokenizer call-count regression checks."""

import unittest

from local_ai.assistant import automatic_mode, prepare, prepare_context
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

    async def test_short_pinned_pair_can_fit_when_standalone_quote_would_overflow(self):
        history = [dict(role=role, content=content)
                   for q in ("앞선 대화" * 500, "소나무 정원은 15명.", "짧은 내용")
                   for role, content in (("user", q), ("assistant", "네"))]
        expected, _ = await prepare(CountingEngine(), self.question, history[2:], [], [])
        budget = CountingEngine.size(expected)
        result = await prepare_context(CountingEngine(budget), self.question, history, [], [],
                                       context={"pins": [2]})
        self.assertEqual(result, (expected, [], [], []))
        with self.assertRaisesRegex(ModelError, "고정"):
            await prepare_context(CountingEngine(budget - 1), self.question, history, [], [],
                                  context={"pins": [2]})

    async def test_budget_keeps_mandatory_pin_before_automatic_matches(self):
        history = [dict(role=role, content=content)
                   for q in ["늘 존댓말로 써 줘.", "소나무 회의 장소는 별관이야."] + ["인사"] * 10
                   for role, content in (("user", q), ("assistant", "네"))]
        question = "소나무 회의 장소는?"
        full = await prepare_context(CountingEngine(), question, history, [], [], context={"pins": [0]})
        self.assertEqual([item["index"] for item in full[3]], [0, 2])
        pinned = await prepare_context(CountingEngine(), question, history, [], [],
                                       context={"pins": [0], "automatic": False})
        budget = CountingEngine.size([pinned[0][0], pinned[0][-1]])
        result = await prepare_context(CountingEngine(budget), question, history, [], [], context={"pins": [0]})
        self.assertEqual(result[3], [dict(index=0, excerpt=history[0]["content"], pinned=True)])
        self.assertEqual(len(result[0]), 2)
        self.assertNotIn("별관", result[0][0]["content"])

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
