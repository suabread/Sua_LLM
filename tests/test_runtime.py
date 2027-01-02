"""Session-scoped device controls. Never launch a real model in this suite."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.engine import Engine
from local_ai.store import Store


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SUA_MODEL": str(self.root / "mock.gguf"),
                                                  "SUA_CPU": "1", "SUA_ADAPTER": ""}))
        self.engine = Engine(self.root)
        self.engine.exe.parent.mkdir()
        self.engine.exe.touch()
        self.engine.weights.touch()
        self.store = Store(self.root / "test.sqlite")
        self.client = self.connect(self.engine)
        self.spawn = self.enterContext(patch("local_ai.engine.subprocess.Popen"))
        self.spawn.return_value.poll.return_value = None
        self.http = AsyncMock()
        self.http.get.return_value = Mock(is_success=True)
        self.enterContext(patch("local_ai.engine.httpx.AsyncClient", return_value=self.http))

    def connect(self, engine):
        return self.enterContext(TestClient(create_app(self.store, engine), base_url="http://127.0.0.1/api/"))

    def change(self, action):
        result = self.client.post("runtime", json={"action": action})
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertEqual(data, self.client.get("status").json())
        self.assertFalse(data["runtime"]["busy"])
        return data["runtime"]

    def test_warm_switch_unload_and_startup_default(self):
        self.assertEqual(self.client.get("status").json()["runtime"],
                         dict(mode="cpu", running=False, busy=False, context=8192))
        self.spawn.assert_not_called()
        self.assertTrue(self.change("warm")["running"])
        cpu_args = self.spawn.call_args.args[0]
        self.assertEqual(cpu_args[cpu_args.index("--gpu-layers") + 1], "0")
        self.assertTrue(self.change("cpu")["running"])
        self.change("warm")
        self.spawn.assert_called_once()
        process = self.spawn.return_value
        process.terminate.assert_not_called()
        self.assertFalse(self.change("auto")["running"])
        process.terminate.assert_called_once()
        self.http.aclose.assert_awaited_once()
        self.assertEqual(self.spawn.call_count, 1)
        self.assertTrue(self.change("warm")["running"])
        self.assertIn("--fit", self.spawn.call_args.args[0])
        self.assertFalse(self.change("unload")["running"])
        self.assertEqual(self.change("unload")["mode"], "auto")
        self.assertEqual(process.terminate.call_count, 2)
        self.assertEqual(Engine(self.root).mode, "cpu")
        self.assertEqual(self.store.chats(), [])
        self.assertEqual(self.store.memories(), [])
        self.http.post.assert_not_awaited()

    def test_reject_unknown_options_and_unsupported_models(self):
        for payload in ({"action": "cuda"}, {"action": "auto", "path": "other"}, {}):
            self.assertEqual(self.client.post("runtime", json=payload).status_code, 422)
        self.assertEqual(self.client.post("runtime", headers={"Origin": "https://example.org"},
                                          json={"action": "cpu"}).status_code, 403)
        other = self.connect(Engine(self.root, mmproj=self.engine.weights))
        self.assertIsNone(other.get("status").json()["runtime"])
        self.assertEqual(other.post("runtime", json={"action": "auto"}).status_code, 422)
        self.spawn.assert_not_called()

    def test_warm_failure_cleans_up_and_allows_retry(self):
        self.spawn.side_effect = OSError("private diagnostic")
        response = self.client.post("runtime", json={"action": "warm"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private diagnostic", response.text)
        self.spawn.side_effect = None
        self.assertTrue(self.change("warm")["running"])

    def test_busy_engine_blocks_changes_and_chat(self):
        started, resume = threading.Event(), threading.Event()

        async def pending(*args, **kwargs):
            started.set()
            await asyncio.to_thread(resume.wait, 5)
            return Mock(is_success=True)

        self.http.get.side_effect = pending
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.change, "warm")
            try:
                self.assertTrue(started.wait(2))
                self.assertTrue(self.client.get("status").json()["runtime"]["busy"])
                for action in ("warm", "cpu", "auto", "unload"):
                    self.assertEqual(self.client.post("runtime", json={"action": action}).status_code, 409)
                self.assertEqual(self.client.post("chat", json={"message": "두 번째 요청"}).status_code, 409)
                self.spawn.return_value.terminate.assert_not_called()
            finally:
                resume.set()
            self.assertTrue(result.result(timeout=3)["running"])


class RuntimeDisconnectTest(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_during_warmup_stops_process_and_releases_engine(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        engine = Engine(root, weights=root / "test.gguf")
        engine.exe.parent.mkdir()
        engine.exe.touch()
        engine.weights.touch()
        store = Store(root / "test.sqlite")
        with patch.dict(os.environ, {"SUA_ADAPTER": ""}):
            app = create_app(store, engine)
        started = asyncio.Event()

        async def pending(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        http = AsyncMock()
        http.get.side_effect = pending
        body = b'{"action":"warm"}'
        scope = {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "POST",
                 "path": "/api/runtime", "query_string": b"",
                 "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/json"),
                             (b"content-length", str(len(body)).encode())]}
        channel = asyncio.Queue()
        channel.put_nowait({"type": "http.request", "body": body})
        with patch("local_ai.engine.subprocess.Popen") as spawn, \
                patch("local_ai.engine.httpx.AsyncClient", return_value=http):
            spawn.return_value.poll.return_value = None
            task = asyncio.create_task(app(scope, channel.get, AsyncMock()))
            try:
                await asyncio.wait_for(started.wait(), 2)
            finally:
                channel.put_nowait({"type": "http.disconnect"})
                await asyncio.wait_for(task, 2)
            spawn.return_value.terminate.assert_called_once()
            http.aclose.assert_awaited_once()
        self.assertFalse(engine.running)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            self.assertEqual(client.post("/api/runtime", json={"action": "cpu"}).status_code, 200)
        self.assertEqual(store.chats(), [])
