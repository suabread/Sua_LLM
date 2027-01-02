"""Check the reproducible evaluation harness without weights, accounts or user data."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from local_ai.engine import Engine
from scripts.evaluate_suite import SeededEngine, compare, evaluate, read_baseline, select_cases
from scripts.suite_cases import CASES, Case

if __package__:
    from .test_app import FakeEngine
else:
    from test_app import FakeEngine


class SuiteTest(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.console = self.enterContext(redirect_stdout(io.StringIO()))

    def test_fixed_distinct_prompts_and_stable_order_for_subsets(self):
        self.assertEqual(len(CASES), 108)
        self.assertEqual(len({c.id for c in CASES}), len(CASES))
        self.assertEqual(len({c.question for c in CASES}), len(CASES))
        self.assertTrue(all(c.expected and c.expected.strip() == c.expected for c in CASES))
        self.assertEqual(len(select_cases(group="math")), 36)
        self.assertEqual(len(select_cases(group="code", limit=4)), 4)
        self.assertEqual([c.id for c in select_cases(ids=["code-11", "reason-01"])], ["reason-01", "code-11"])
        self.assertTrue(all(len(c.facts) > 10 for c in select_cases(group="memory")))
        with self.assertRaises(ValueError):
            select_cases(group="code", ids=["memory-01"])
        with self.assertRaises(ValueError):
            select_cases(limit=0)

    def test_complete_answer_only_and_no_model_text_in_output(self):
        token = "모의 문구"
        self.engine.tokens = ["  ", token, "\n"]
        cases = [Case("reason-01", "안녕", token), Case("reason-02", "인사해 줘", "문구")]
        report = evaluate(self.engine, cases)
        self.assertEqual(report["summary"], dict(correct=1, total=2, errors=0))
        self.assertEqual(report["routes"], {"local:fast": 2})
        self.assertEqual([item["correct"] for item in report["results"]], [True, False])
        self.assertNotIn(token, json.dumps(report, ensure_ascii=False))
        self.assertNotIn(token, self.console.getvalue())
        self.assertTrue(self.engine.closed)

    def test_failed_stream_does_not_score_partial_text(self):
        self.engine.tokens = ["잘린 내용"]
        self.engine.failure = RuntimeError("원문과 경로")
        report = evaluate(self.engine, [Case("reason-01", "대답해 줘", "잘린 내용")])
        self.assertEqual(report["summary"], dict(correct=0, total=1, errors=1))
        self.assertEqual(report["results"][0]["error"], "incomplete_stream")
        self.assertNotIn("원문과 경로", json.dumps(report, ensure_ascii=False))

    def test_api_uses_isolated_chats_and_calculator_without_user_settings(self):
        cases = select_cases(ids=["math-12", "memory-01", "memory-06"])
        self.engine.tokens = ["도서관"]
        with patch.dict(os.environ, {"SUA_ADAPTER": "not-a-model"}):
            report = evaluate(self.engine, cases)
            self.assertEqual(os.environ["SUA_ADAPTER"], "not-a-model")
        self.assertEqual(report["groups"]["math"]["correct"], 1)
        self.assertEqual(report["routes"], {"local:calc": 1, "local:fast": 2})
        self.assertEqual(report["groups"]["memory"], dict(correct=1, total=2, errors=0))
        self.assertNotIn("나무팀", str(self.engine.messages))
        self.assertIn("도서관", str(self.engine.messages))

    def test_comparison_requires_matching_settings_questions_and_no_errors(self):
        cases = [Case("reason-01", "첫 질문", "가"), Case("reason-02", "둘째 질문", "나")]
        self.engine.tokens = [cases[0].expected]
        report = evaluate(self.engine, cases)
        path = Path(self.enterContext(TemporaryDirectory())) / "result.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        baseline = read_baseline(path, self.engine, cases)
        self.engine.tokens = [cases[1].expected]
        new = evaluate(self.engine, cases)
        self.assertEqual(compare(new["results"], baseline),
                         dict(previous_correct=1, gained=["reason-02"], lost=["reason-01"]))
        with self.assertRaises(ValueError):
            read_baseline(path, self.engine, cases[::-1])
        for field in ("model", "device", "seed", "mode", "cases_sha256", "results"):
            path.write_text(json.dumps(dict(report, **{field: None})), encoding="utf-8")
            with self.subTest(field=field), self.assertRaises(ValueError):
                read_baseline(path, self.engine, cases)
        report["results"][0]["error"] = "incomplete_stream"
        path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaises(ValueError):
            read_baseline(path, self.engine, cases)


class SeedTest(unittest.IsolatedAsyncioTestCase):
    async def test_seed_only_on_local_completion_requests(self):
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200)

        async def connect(engine):
            if engine.client is None:
                engine.client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(respond))

        engine = SeededEngine(Path("runtime"))
        self.addAsyncCleanup(engine.close)
        with patch.object(Engine, "ensure", connect):
            await engine.ensure()
            await engine.ensure()
        payload = {"model": "sua"}
        await engine.client.post("/tokenize", json=payload)
        async with engine.client.stream("POST", "/v1/chat/completions", json=payload):
            pass
        self.assertEqual(requests, [{"model": "sua"}, {"model": "sua", "seed": 42}])
        self.assertEqual(payload, {"model": "sua"})
