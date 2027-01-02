import asyncio
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_ai.engine import ModelError
from local_ai.store import Store
from local_ai.training import AdapterEngine, training_router


class DatasetTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "training.jsonl"
        self.store = Store(root / "test.sqlite3")
        self.chat = self.store.create_chat("내 대화")["id"]
        app = FastAPI()
        app.include_router(training_router(self.store))
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1"))

    def post(self, index):
        return self.client.post("/api/dataset", json={"index": index, "chat_id": self.chat})

    def test_export_just_selected_pair_once(self):
        self.store.add_memory("비공개 기억")
        self.store.add_document("비공개 자료", "비공개 문서")
        self.store.add_message(self.chat, "user", "첫 질문")
        self.store.add_message(self.chat, "assistant", "첫 답변")
        self.store.add_message(self.chat, "user", "둘째 질문\n둘째 줄")
        self.store.add_message(self.chat, "assistant", "답변", self.store.search("비공개"))
        self.assertEqual(self.post(3).json(), {"count": 1})
        self.assertEqual(self.post(3).status_code, 409)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {
            "messages": [{"role": "user", "content": "둘째 질문\n둘째 줄"}, {"role": "assistant", "content": "답변"}]
        })
        self.assertEqual(self.post(1).json(), {"count": 2})
        self.assertEqual(len(self.path.read_text(encoding="utf-8").splitlines()), 2)

    def test_reject_partial_task_and_unknown(self):
        for i, (question, answer) in enumerate([
            ("질문", "[작업 결과] 파일 저장"),
            ("[작업] 실행", "실행함"),
            ("질문", "일부 [응답 실패]"),
            ("질문", "일부 [응답 중지]"),
            ("질문", "일부 [답변 길이 제한에 도달했습니다.]"),
        ]):
            self.store.add_message(self.chat, "user", question)
            self.store.add_message(self.chat, "assistant", answer)
            self.assertEqual(self.post(i * 2 + 1).status_code, 422)
        for idx in (0, -1, 2, True, "3"):
            self.assertEqual(self.post(idx).status_code, 422)
        self.assertEqual(self.post(11).status_code, 404)
        self.store.delete_chat(self.chat)
        self.assertEqual(self.post(1).status_code, 404)
        self.assertFalse(self.path.exists())

    def test_preserve_corrupt_dataset(self):
        self.path.write_bytes(b"invalid-json")
        self.store.add_message(self.chat, "user", "질문")
        self.store.add_message(self.chat, "assistant", "답변")
        self.assertEqual(self.post(1).status_code, 409)
        self.assertEqual(self.path.read_bytes(), b"invalid-json")


class AdapterTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = AdapterEngine(root, root / "adapter")

    async def test_missing_model(self):
        self.assertFalse(self.engine.ready)
        with self.assertRaises(ModelError):
            await self.engine.ensure()

    @patch("local_ai.training.subprocess.Popen")
    async def test_timeout(self, spawn):
        proc = spawn.return_value
        proc.poll.return_value = None
        proc.communicate.side_effect = subprocess.TimeoutExpired("infer", 240)
        with self.assertRaises(ModelError):
            await anext(self.engine.stream([]))
        proc.kill.assert_called_once()
        self.assertIsNone(self.engine.process)

    @patch("local_ai.training.subprocess.Popen")
    async def test_cancel_kills_worker(self, spawn):
        proc = spawn.return_value
        proc.poll.return_value = None
        started, killed = threading.Event(), threading.Event()

        def run(**kwargs):
            started.set()
            killed.wait(3)
            return b"", None

        proc.communicate.side_effect = run
        proc.kill.side_effect = killed.set
        task = asyncio.create_task(anext(self.engine.stream([])))
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(killed.is_set())
        self.assertIsNone(self.engine.process)
