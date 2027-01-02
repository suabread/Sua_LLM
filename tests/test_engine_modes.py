"""Local Qwen3 mode selection with a simulated llama.cpp server."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from local_ai.engine import DEFAULT_WEIGHTS, THINKING_BUDGET, Engine, ModelError


class EngineModeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SUA_MODEL": str(self.root / DEFAULT_WEIGHTS)}))
        self.engine = Engine(self.root)
        self.engine.exe.parent.mkdir()
        self.engine.exe.touch()
        self.engine.weights.touch()
        self.addAsyncCleanup(self.engine.close)
        self.calls = []
        self.deltas = []
        self.done = True

    def respond(self, request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={})
        data = json.loads(request.content)
        self.calls.append((request.url.path, data))
        if request.url.path == "/apply-template":
            return httpx.Response(200, json={"prompt": "질문"})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [1, 2, 3]})
        self.assertEqual(request.url.path, "/v1/chat/completions")
        lines = ["data: " + json.dumps({"choices": [{"delta": delta}]}) for delta in self.deltas]
        if self.done:
            lines.append("data: [DONE]")
        return httpx.Response(200, text="\n\n".join(lines))

    def client(self):
        return httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(self.respond))

    def test_unknown_and_vision_weights_preserve_limits_and_reject_deep(self):
        other = self.root / "other.gguf"
        other.touch()
        for engine in (Engine(self.root, weights=other), Engine(self.root, mmproj=other)):
            self.assertTrue(engine.ready)
            self.assertFalse(engine.deep_ready)
            self.assertEqual((engine.context, engine.max_reply), (8192, 1536))
            self.assertIs(engine.for_mode("fast"), engine)
            with self.assertRaises(ModelError):
                engine.for_mode("deep")
        self.engine.weights.unlink()
        self.assertFalse(self.engine.deep_ready)

    async def test_mode_is_per_request_and_count_matches_the_chat_template(self):
        engine = self.engine
        engine.client = self.client()
        self.assertTrue(engine.deep_ready)
        self.assertEqual(engine.context, 16384)
        deep = engine.for_mode("deep")
        self.assertEqual(deep.context, engine.context)
        self.assertEqual(deep.max_reply, engine.max_reply + THINKING_BUDGET)
        self.deltas = [{"role": "assistant"}, {"reasoning_content": "비공개"}, {"content": "답"}, {"content": "변"}]
        for mode in (engine, deep, engine):
            self.assertEqual(await mode.count([]), 3)
            self.assertEqual([piece async for piece in mode.stream([])], ["답", "변"])
            template, _, chat = self.calls[-3:]
            self.assertEqual(template[1]["chat_template_kwargs"], {"enable_thinking": mode is deep})
            self.assertEqual(chat[1]["chat_template_kwargs"], template[1]["chat_template_kwargs"])
            self.assertEqual(chat[1]["max_tokens"], mode.max_reply)
            self.assertEqual(chat[1]["temperature"], 0.6 if mode is deep else 0.5)

    async def test_image_descriptions_use_greedy_decoding(self):
        vision = Engine(self.root, mmproj=self.root / "vision.gguf")
        self.addAsyncCleanup(vision.close)
        vision.client = self.client()
        self.deltas = [{"content": "빨간색"}]
        self.assertEqual([piece async for piece in vision.stream([])], ["빨간색"])
        self.assertEqual(self.calls[-1][1]["temperature"], 0.0)

    async def test_unparsed_or_interrupted_thinking_is_not_a_final_answer(self):
        self.engine.client = self.client()
        deep = self.engine.for_mode("deep")
        self.deltas = [{"content": " "}, {"content": "<think>"}]
        with self.assertRaises(ModelError):
            await anext(deep.stream([]))
        self.deltas = [{"reasoning_content": "비공개"}]
        self.done = False
        with self.assertRaises(ModelError):
            await anext(deep.stream([]))

    async def test_server_is_shared_and_does_not_inherit_provider_keys(self):
        keys = {name: "unavailable" for name in (
            "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY",
        )}
        client = self.client()
        with patch.dict(os.environ, keys), patch("local_ai.engine.subprocess.Popen") as spawn, \
                patch("local_ai.engine.httpx.AsyncClient", return_value=client):
            spawn.return_value.poll.return_value = None
            await self.engine.for_mode("deep").ensure()
            await self.engine.for_mode("fast").ensure()
            spawn.assert_called_once()
            self.assertTrue(keys.keys().isdisjoint(spawn.call_args.kwargs["env"]))
            args = spawn.call_args.args[0]
            self.assertEqual(args[args.index("--reasoning-format") + 1], "deepseek")
            self.assertEqual(args[args.index("--reasoning-budget") + 1], str(THINKING_BUDGET))
