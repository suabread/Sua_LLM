"""Stop a chat while no output is arriving, through the complete ASGI app."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from local_ai.app import create_app
from local_ai.store import Store


class WaitingEngine:
    ready = deep_ready = True
    context, max_reply = 8192, 256

    def __init__(self):
        self.phase = None
        self.waiting = asyncio.Event()
        self.closed = asyncio.Event()

    def for_mode(self, mode):
        return self

    async def pause(self):
        self.waiting.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            self.closed.set()

    async def ensure(self):
        if self.phase == "loading":
            await self.pause()

    async def count(self, messages):
        return 100

    async def stream(self, messages):
        if self.phase == "partial":
            yield "일부 답변"
        if self.phase:
            await self.pause()
        yield "완료"


class ChatStopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.store = Store(Path(tmp) / "test.sqlite")
        self.store.save_settings(dict(self.store.settings(), memory_mode="auto"))
        self.engine = WaitingEngine()
        self.app = create_app(self.store, self.engine, provider_keys={"openai": "test-placeholder"})

    async def disconnect(self, phase, version="2.4", broken_write=False, **options):
        self.engine.phase = phase
        body = json.dumps(dict(message="내 별명은 물빛이야.", **options)).encode()
        scope = {"type": "http", "asgi": {"spec_version": version}, "method": "POST",
                 "path": "/api/chat", "query_string": b"",
                 "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/json"),
                             (b"content-length", str(len(body)).encode())]}
        queue = asyncio.Queue()
        queue.put_nowait({"type": "http.request", "body": body})
        events = []

        async def send(message):
            if message["type"] == "http.response.start":
                self.assertEqual(message["status"], 200)
            elif message.get("body"):
                events.append(json.loads(message["body"])["type"])
                if broken_write and events[-1] == "token":
                    await self.engine.waiting.wait()
                    raise OSError("client closed")

        task = asyncio.create_task(self.app(scope, queue.get, send))
        if broken_write:
            # The outer header middleware writes to the socket itself. It
            # cancels the inner app and propagates the socket error.
            with self.assertRaisesRegex(OSError, "client closed"):
                await asyncio.wait_for(task, 2)
        else:
            try:
                await asyncio.wait_for(self.engine.waiting.wait(), 2)
            finally:
                queue.put_nowait({"type": "http.disconnect"})
                await asyncio.wait_for(task, 2)
        self.assertTrue(self.engine.closed.is_set())
        self.assertEqual(self.store.memories(), [])
        self.assertEqual(events, {"thinking": ["start"], "partial": ["start", "token"]}.get(phase, []))

    async def check_next_request(self):
        self.engine.phase = None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                     base_url="http://127.0.0.1") as client:
            reply = await client.post("/api/chat", json={"message": "다음 질문"})
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(json.loads(reply.text.splitlines()[-1])["type"], "done")

    async def test_stop_loading_before_creating_chat(self):
        await self.disconnect("loading")
        self.assertEqual(self.store.chats(), [])
        await self.check_next_request()

    async def test_stop_deep_mode_after_start_before_first_token(self):
        await self.disconnect("thinking", mode="deep")
        chat = self.store.chat(self.store.chats()[0]["id"])
        self.assertEqual([m["content"] for m in chat["messages"]], ["내 별명은 물빛이야.", "[응답 중지]"])
        await self.check_next_request()

    async def test_stop_after_partial_answer_preserves_only_visible_text(self):
        await self.disconnect("partial", version="2.3")
        chat = self.store.chat(self.store.chats()[0]["id"])
        self.assertEqual(chat["messages"][-1]["content"], "일부 답변 [응답 중지]")
        await self.check_next_request()

    async def test_stop_waiting_for_provider_does_not_create_a_turn(self):
        with patch("local_ai.app.stream_cloud", lambda *args: self.engine.stream([])):
            await self.disconnect("provider", remote=dict(provider="openai", model="gpt-test", confirmed=True))
        self.assertEqual(self.store.chats(), [])
        await self.check_next_request()

    async def test_socket_write_failure_allows_async_cleanup_before_next_request(self):
        await self.disconnect("partial", broken_write=True)
        await self.check_next_request()
