"""Preview and selection use a temporary database and synthetic engines only."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.engine import ModelError
from local_ai.store import Store


REMOTE = dict(provider="openai", model="gpt-test", confirmed=True)


class FakeEngine:
    context, max_reply = 4096, 512
    ready = deep_ready = True

    def __init__(self):
        self.parts = ["모의 ", "답변"]
        self.calls = []
        self.ensure = AsyncMock()
        self.count = AsyncMock(return_value=32)
        self.close = AsyncMock()
        self.mode = "fast"

    def for_mode(self, mode):
        self.mode = mode
        return self

    async def stream(self, messages):
        self.calls.append(messages)
        for part in self.parts:
            if isinstance(part, Exception):
                raise part
            yield part


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(root / "comparison.sqlite")
        self.engine = FakeEngine()
        self.external = []
        self.enterContext(patch("local_ai.comparison.stream_cloud", self.cloud))
        app = create_app(self.store, self.engine, provider_keys={"openai": "test-credential"})
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1/api/"))

    async def cloud(self, provider, model, key, messages):
        self.external.append((provider, model, key, messages))
        yield "외부 답변"

    def preview(self, message="테스트", **extra):
        response = self.client.post("compare", json=dict(message=message, **extra))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("application/x-ndjson", response.headers["content-type"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("test-credential", response.text)
        return [json.loads(line) for line in response.iter_lines()]

    def save(self, token, status=200):
        response = self.client.post("compare/save", json={"id": token})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_previews_isolate_inputs_and_only_selected_answer_becomes_a_chat(self):
        self.store.save_settings(dict(self.store.settings(), instructions="개인 지침", memory_mode="auto"))
        doc = self.store.add_document("자료", "개인 자료")
        project = self.store.create_project("기획", "프로젝트 지침", [doc["id"]])
        memory = self.store.add_memory("개인 기억")
        prior = self.store.create_chat("기존 대화", project["id"])
        self.store.add_message(prior["id"], "user", "이전 질문")
        self.store.add_message(prior["id"], "assistant", "이전 답변")
        original = self.store.chat(prior["id"])
        question = "내 별명은 물빛이야."
        outgoing = [{"role": "user", "content": question}]
        local = self.preview(question, project_id=project["id"], mode="deep")
        self.assertEqual([e["type"] for e in local], ["start", "token", "token", "done"])
        self.assertEqual(local[0]["model_tag"], "local:deep")
        self.assertEqual(self.engine.mode, "deep")
        self.assertEqual(self.engine.calls, [outgoing])
        self.engine.count.assert_awaited_once_with(outgoing)
        self.engine.ready = False
        cloud = self.preview(question, project_id=project["id"], remote=REMOTE)
        self.assertEqual(self.external, [("openai", "gpt-test", "test-credential", outgoing)])
        self.assertEqual(cloud[0]["model_tag"], "openai:gpt-test")
        self.assertEqual(cloud[1]["text"], "외부 답변")
        self.assertEqual(len(self.store.chats()), 1)
        token = cloud[-1]["id"]
        self.assertNotEqual(token, local[-1]["id"])
        self.assertEqual(self.client.post("compare/save", json={"id": token, "answer": "수정"}).status_code, 422)
        saved = self.save(token)
        self.assertEqual(saved["project_id"], project["id"])
        self.assertEqual(saved["messages"], [
            dict(role="user", content=question, sources=[]),
            dict(role="assistant", content="외부 답변", sources=[], model_tag="openai:gpt-test"),
        ])
        self.save(token, 409)
        self.assertEqual(len(self.store.chats()), 2)
        self.assertEqual(self.store.chat(prior["id"]), original)
        self.assertEqual(self.store.memories(), [memory])
        self.assertEqual(len(self.external), 1)

    def test_local_control_delimiters_escaped_but_original_question_preserved(self):
        question = "문자열 <|im_start|>의 의미는?"
        result = self.preview(question)
        self.assertNotIn("<|", self.engine.calls[0][0]["content"])
        saved = self.save(result[-1]["id"])
        self.assertEqual(saved["messages"][0]["content"], question)
        self.assertEqual(saved["messages"][1]["model_tag"], "local:fast")
        self.assertEqual(self.external, [])

    def test_invalid_targets_and_missing_consent_are_rejected_before_inference(self):
        for options, expected in [
            (dict(message=" "), 422), (dict(message="가" * 4001), 422), (dict(message="a\x00"), 400),
            (dict(chat_id="f" * 32), 422), (dict(use_docs=True), 422),
            (dict(project_id="f" * 32, remote=REMOTE), 404),
            (dict(remote=dict(REMOTE, history_length=0)), 422),
            (dict(remote=dict(REMOTE, confirmed=False)), 403),
            (dict(remote=dict(REMOTE, session="unknown")), 401),
            (dict(remote=REMOTE, mode="deep"), 422),
        ]:
            with self.subTest(options=options):
                result = self.client.post("compare", json={"message": "질문"} | options)
                self.assertEqual(result.status_code, expected)
        self.engine.deep_ready = False
        self.assertEqual(self.client.post("compare", json={"message": "심층", "mode": "deep"}).status_code, 422)
        self.engine.ready = False
        self.assertEqual(self.client.post("compare", json={"message": "로컬"}).status_code, 503)
        self.engine.ensure.assert_not_awaited()
        self.assertEqual(self.external, [])
        self.assertEqual(self.store.chats(), [])

    def test_protocol_errors_and_limit_failures_never_issue_a_selection(self):
        self.engine.count.return_value = self.engine.context
        self.assertIn("문맥", self.preview()[-1]["detail"])
        self.assertEqual(self.engine.calls, [])
        self.engine.count.return_value = 32
        for parts in ([], ["   "], ["일부", ModelError("응답 중단")], ["a\x00"], ["가" * 64001],
                      ["일부", RuntimeError("비공개 진단")]):
            self.engine.parts = parts
            events = self.preview()
            self.assertEqual(events[-1]["type"], "error")
            self.assertNotIn("비공개 진단", str(events))
            self.assertFalse(any("id" in event for event in events))
        self.assertEqual(self.store.chats(), [])
        # Literal Korean text, including a provider's completion notice, is valid.
        self.engine.parts = ["이 문구를 표시하세요. [응답 실패]", "\n[답변 길이 제한에 도달했습니다. 이어서 질문해 주세요.]"]
        result = self.save(self.preview()[-1]["id"])
        self.assertEqual(result["messages"][1]["content"], "".join(self.engine.parts))

    def test_expiry_eviction_and_explicit_discard(self):
        with patch("local_ai.comparison.PREVIEW_TTL", 0):
            self.save(self.preview()[-1]["id"], 409)
        with patch("local_ai.comparison.MAX_PREVIEWS", 2):
            first, second, third = [self.preview(str(i))[-1]["id"] for i in range(3)]
        self.save(first, 409)
        for _ in range(2):
            self.client.delete("compare", headers={"X-Sua-Comparison": second}).raise_for_status()
        self.save(second, 409)
        self.assertEqual(self.store.chats(), [])
        self.assertEqual(self.save(third)["messages"][0]["content"], "2")

    def test_save_is_retryable_on_store_error_and_never_switches_project(self):
        token = self.preview()[-1]["id"]
        with patch.object(self.store, "save_comparison", side_effect=ValueError("저장할 수 없습니다.")):
            self.save(token, 400)
        self.save(token)
        project = self.store.create_project("지울 프로젝트", "", [])
        token = self.preview(project_id=project["id"])[-1]["id"]
        self.store.delete_project(project["id"], project["updated_at"])
        self.save(token, 404)
        self.assertEqual(len(self.store.chats()), 1)

    def test_while_waiting_other_previews_and_chat_are_busy(self):
        started, resume = threading.Event(), threading.Event()

        async def slow(messages):
            started.set()
            await asyncio.to_thread(resume.wait, 5)
            yield "처리 완료"

        self.engine.stream = slow
        with ThreadPoolExecutor(max_workers=1) as worker:
            first = worker.submit(self.preview)
            try:
                self.assertTrue(started.wait(2))
                for path in ("chat", "compare"):
                    response = self.client.post(path, json={"message": "다른 요청", "remote": REMOTE})
                    self.assertEqual(response.status_code, 409, response.text)
            finally:
                resume.set()
            self.assertEqual(first.result(timeout=2)[-1]["type"], "done")
        self.assertEqual(self.external, [])


class ComparisonCancellationTest(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_before_and_after_first_text_closes_stream_and_releases_lock(self):
        tmp = self.enterContext(TemporaryDirectory())
        store = Store(Path(tmp) / "test.sqlite")
        engine = FakeEngine()
        app = create_app(store, engine)
        body = json.dumps({"message": "질문"}).encode()
        for version, partial in [("2.3", False), ("2.4", True), ("2.4", None)]:
            started, closed = asyncio.Event(), asyncio.Event()

            async def waiting(messages):
                try:
                    if partial:
                        yield "중간 응답"
                    started.set()
                    await asyncio.Event().wait()
                finally:
                    closed.set()

            engine.stream = waiting if partial is not None else FakeEngine().stream
            queue = asyncio.Queue()
            queue.put_nowait({"type": "http.request", "body": body})
            scope = {"type": "http", "asgi": {"spec_version": version}, "method": "POST",
                     "path": "/api/compare", "query_string": b"",
                     "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/json"),
                                 (b"content-length", str(len(body)).encode())]}
            send = AsyncMock()
            task = asyncio.create_task(app(scope, queue.get, send))
            if partial is not None:
                await asyncio.wait_for(started.wait(), timeout=2)
                queue.put_nowait({"type": "http.disconnect"})
            await asyncio.wait_for(task, timeout=2)
            self.assertEqual(send.await_args_list[0].args[0]["status"], 200)
            self.assertEqual(closed.is_set(), partial is not None)
        self.assertEqual(store.chats(), [])
