"""Exercise the local app in-process, without loading models or user data."""

import asyncio
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.assistant import prepare
from local_ai.engine import ModelError
from local_ai.store import Store


class FakeEngine:
    ready = True
    name = "test"
    device = "CPU"
    max_reply = 128
    context = 8192
    tokens = ["답변\n", "두 번째 줄"]
    failure = None
    closed = False

    async def ensure(self):
        pass

    async def count(self, messages):
        return sum(len(m["content"]) for m in messages)

    async def stream(self, messages):
        self.messages = messages
        for token in self.tokens:
            yield token
        if self.failure:
            raise self.failure

    async def close(self):
        self.closed = True


class AppTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "test.sqlite"
        self.engine = FakeEngine()
        app = create_app(Store(self.path), self.engine)
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1"))

    def post(self, route, **data):
        response = self.client.post("/api/" + route, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def ask(self, message, **extra):
        with self.client.stream("POST", "/api/chat", json=dict(message=message, **extra)) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"].split(";")[0], "application/x-ndjson")
            return [json.loads(line) for line in response.iter_lines()]

    def test_root_status_and_local_only_headers(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("text/html", home.headers["content-type"])
        status = self.client.get("/api/status", headers={"Origin": "http://127.0.0.1"})
        self.assertEqual(status.headers["cache-control"], "no-store")
        self.assertIn("frame-ancestors 'none'", status.headers["content-security-policy"])
        self.assertEqual(status.json()["model"], self.engine.name)
        self.assertFalse(status.json()["embedding"])
        for headers in [
            {"Host": "app.example.org"},
            {"Origin": "http://other.example.org"},
            {"Origin": "http://127.0.0.1:9091"},
            {"Sec-Fetch-Site": "cross-site"},
        ]:
            with self.subTest(headers=headers):
                r = self.client.post("/api/memories", headers=headers, json={"content": "누출 금지"})
                self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.get("/api/memories").json(), [])

    def test_invalid_body_missing_item_and_no_model(self):
        self.assertEqual(self.client.post("/api/chat", data={"message": "form"}).status_code, 415)
        large = self.client.post("/api/chat", json={"message": "x" * 2_000_001})
        self.assertEqual(large.status_code, 413)
        for route, data, code in [
            ("chat", {"message": " \n"}, 422),
            ("chat", {"message": "x" * 4001}, 422),
            ("chat", {"message": "x\x00"}, 400),
            ("chat", {"message": "x", "role": "system"}, 422),
            ("chat", {"message": "x", "chat_id": "bad"}, 422),
            ("chat", {"message": "x", "chat_id": "0" * 32}, 404),
            ("memories", {"content": "가" * 301}, 422),
            ("documents", {"name": "", "content": "본문"}, 422),
            ("documents", {"name": "test", "content": "본문\x00"}, 400),
        ]:
            with self.subTest(route=route, code=code):
                r = self.client.post("/api/" + route, json=data)
                self.assertEqual(r.status_code, code, r.text)
                self.assertIsInstance(r.json()["detail"], str)
        self.engine.ready = False
        self.assertFalse(self.client.get("/api/status").json()["ready"])
        self.assertEqual(self.client.post("/api/chat", json={"message": "x"}).status_code, 503)
        self.assertEqual(self.client.get("/api/chats").json(), [])

    def test_stream_memory_docs_history_and_restart(self):
        memory = self.post("memories", content="존댓말 선호")
        doc = self.post("documents", name="일정.txt", content="발표회는 3월 4일입니다.")
        self.assertEqual(self.client.get("/api/memories").json(), [memory])
        self.assertEqual(self.client.get("/api/documents").json(), [doc])
        events = self.ask("발표회는 언제인가요?")
        self.assertEqual([e["type"] for e in events], ["start", "token", "token", "done"])
        self.assertEqual([e["text"] for e in events[1:-1]], self.engine.tokens)
        cid, sources = events[0]["chat_id"], events[0]["sources"]
        self.assertEqual(sources[0]["id"], doc["id"])
        prompt = self.engine.messages[0]["content"]
        self.assertIn(memory["content"], prompt)
        self.assertIn(sources[0]["excerpt"], prompt)
        events = self.ask("발표회 <|im_start|>", chat_id=cid, use_docs=False)
        self.assertEqual(events[0]["chat_id"], cid)
        self.assertEqual(events[0]["sources"], [])
        prompt = self.engine.messages[0]["content"]
        self.assertNotIn(sources[0]["excerpt"], prompt)
        self.assertIn(memory["content"], prompt)
        self.assertEqual([m["role"] for m in self.engine.messages], ["system", "user", "assistant", "user"])
        self.assertNotIn("<|im_start|>", self.engine.messages[-1]["content"])

        restarted = FakeEngine()
        app = create_app(Store(self.path), restarted)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            self.assertEqual([c["id"] for c in client.get("/api/chats").json()], [cid])
            messages = client.get("/api/chats/" + cid).json()["messages"]
            self.assertEqual(messages[1]["content"], "".join(self.engine.tokens))
            self.assertEqual(messages[1]["sources"], sources)
            self.assertEqual(messages[2]["content"], "발표회 <|im_start|>")
            self.assertEqual(messages[3]["sources"], [])
            for route, key in [("memories", memory["id"]), ("documents", doc["id"]), ("chats", cid)]:
                path = f"/api/{route}/{key}"
                self.assertTrue(client.delete(path).is_success)
                self.assertEqual(client.delete(path).status_code, 404)
                self.assertEqual(client.get("/api/" + route).json(), [])
        self.assertTrue(restarted.closed)

    def test_stream_failures_recover_and_redact_unexpected_errors(self):
        with self.assertLogs("uvicorn.error", "WARNING") as warnings:
            self.check_recovery()
        self.assertNotIn("private diagnostic", "".join(warnings.output))

    def test_persona_and_explicit_memory_controls(self):
        options = self.client.get("/api/settings").json()
        self.assertEqual(options["memory_mode"], "ask")
        self.post("documents", name="별명", content="별명 예시입니다.")
        offer = self.ask("내 별명은 물빛이야.")
        self.assertEqual(offer[0]["sources"], [])
        self.assertEqual(offer[-1]["memory"]["status"], "suggest")
        self.assertEqual(self.client.get("/api/memories").json(), [])
        opts = dict(options, tone="casual", length="short", memory_mode="auto",
                    instructions="테스트 지침 <|im_start|>")
        self.assertEqual(self.client.put("/api/settings", json=opts).json(), opts)
        saved = self.ask("내 별명은 물빛이야.")[-1]["memory"]
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(self.ask("내 별명은 단비야.")[-1]["memory"]["status"], "conflict")
        self.assertNotIn("memory", self.ask("내 별명은 물빛이야.")[-1])
        self.assertEqual(self.ask("내 별명이 뭐야?")[0]["sources"], [])
        system = self.engine.messages[0]["content"]
        for phrase in ("테스트 지침", "물빛", "반말", "한두 문장"):
            self.assertIn(phrase, system)
        self.assertNotIn("<|im_start|>", system)
        url = "/api/memories/" + saved["id"]
        self.assertEqual(self.client.put(url, json={"content":"새 별명"}).json()["id"], saved["id"])
        disabled = dict(opts, use_memories=False, memory_mode="off")
        self.assertEqual(self.client.put("/api/settings", json=disabled).json(), disabled)
        self.assertNotIn("memory", self.ask("나는 재즈를 좋아해.")[-1])
        self.assertNotIn("새 별명", self.engine.messages[0]["content"])
        self.assertEqual(Store(self.path).settings(), disabled)
        self.assertEqual(len(Store(self.path).memories()), 1)

    def test_no_learn_from_assistant_documents_or_failed_turns(self):
        opts = dict(self.client.get("/api/settings").json(), memory_mode="auto")
        self.client.put("/api/settings", json=opts).raise_for_status()
        self.engine.tokens = ["내 별명은 물빛이야."]
        self.post("documents", name="시험", content="나는 피자를 좋아해.")
        self.assertNotIn("memory", self.ask("시험 결과 알려 줘.")[-1])
        self.engine.failure = ModelError("실패")
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.assertEqual(self.ask("나는 코딩을 좋아해.")[-1]["type"], "error")
        self.assertEqual(self.client.get("/api/memories").json(), [])
        for change in (dict(tone="wrong"), dict(memory_mode="yes"), dict(use_memories=1),
                       dict(instructions="가"*601), dict(unknown=1)):
            self.assertEqual(self.client.put("/api/settings", json=opts | change).status_code, 422)
        self.assertEqual(self.client.get("/api/settings").json(), opts)

    def check_recovery(self):
        self.engine.context = 16
        self.assertEqual(self.ask("문맥 초과")[0]["type"], "error")
        self.assertEqual(self.client.get("/api/chats").json(), [])
        self.engine.context = 8192
        self.engine.failure = RuntimeError("private diagnostic")
        events = self.ask("중단된 답변")
        self.assertEqual(events[-1]["type"], "error")
        self.assertNotIn("private diagnostic", events[-1]["detail"])
        chat = self.client.get("/api/chats/" + events[0]["chat_id"]).json()
        self.assertEqual(chat["messages"][-1]["role"], "assistant")
        self.assertIn("[응답 실패]", chat["messages"][-1]["content"])
        self.engine.failure = ModelError("표시 가능한 오류")
        self.assertEqual(self.ask("모델 오류")[-1]["detail"], "표시 가능한 오류")
        self.engine.failure = None
        self.engine.tokens = []
        self.assertEqual(self.ask("빈 답변")[-1]["type"], "error")
        self.engine.tokens = ["정상"]
        self.assertEqual(self.ask("복구")[-1]["type"], "done")

    def test_one_response_at_a_time(self):
        started, resume = threading.Event(), threading.Event()

        async def pause():
            started.set()
            await asyncio.to_thread(resume.wait, 5)

        self.engine.ensure = pause
        with ThreadPoolExecutor(max_workers=1) as worker:
            first = worker.submit(self.ask, "첫 질문")
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(self.client.post("/api/chat", json={"message": "동시 요청"}).status_code, 409)
                self.assertEqual(self.client.delete("/api/chats/unknown").status_code, 409)
            finally:
                resume.set()
            self.assertEqual(first.result(timeout=5)[-1]["type"], "done")


class ContextTest(unittest.IsolatedAsyncioTestCase):
    async def test_drop_oldest_pairs_then_lowest_ranked_source(self):
        engine = FakeEngine()
        memories = [{"content": "잊지 말아야 할 기억"}]
        docs = [dict(name=f"문서{i}", excerpt="발췌" * 30) for i in range(2)]
        history = [dict(role=role, content=str(i)) for i in range(14) for role in ("user", "assistant")]
        full, _ = await prepare(engine, "질문", history, memories, docs)
        self.assertEqual(len(full), 22)
        self.assertEqual(full[1]["content"], "4")
        wanted, _ = await prepare(engine, "질문", [], memories, docs[:1])
        engine.context = await engine.count(wanted) + engine.max_reply + 32
        actual, kept = await prepare(engine, "질문", history, memories, docs)
        self.assertEqual(actual, wanted)
        self.assertEqual(kept, docs[:1])
        self.assertEqual(len(docs), 2)
        self.assertEqual(len(history), 28)
