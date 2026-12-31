"""Provider protocols against in-process transports only."""

import json
import unittest
from unittest.mock import patch

import httpx

from local_ai.cloud import stream_cloud
from local_ai.engine import ModelError


MODELS = {"openai": "gpt-6.3-astra", "anthropic": "claude-sonnet-5-6", "gemini": "gemini-3.8-flash"}
KEY = "synthetic-test-value"
TURNS = [{"role": "user", "content": "안녕"}, {"role": "assistant", "content": "반가워요"},
         {"role": "user", "content": "도와줘"}]
OPEN_TEXT = {"type": "response.output_text.delta", "delta": "답변"}
CLAUDE_TEXT = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "답변"}}
GEMINI_TEXT = {"candidates": [{"content": {"parts": [{"text": "답변"}]}}]}


def sse(*events):
    return "".join("data: " + json.dumps(event, ensure_ascii=False) + "\n\n" for event in events)


class CloudTest(unittest.IsolatedAsyncioTestCase):
    async def run_stream(self, provider, body, status=200, messages=TURNS):
        calls = []
        client = httpx.AsyncClient

        def handle(request):
            calls.append(request)
            self.assertEqual(request.method, "POST")
            self.assertNotIn(KEY, str(request.url))
            self.assertNotIn(KEY, request.content.decode())
            if isinstance(body, Exception):
                raise body
            return httpx.Response(status, text=body, headers={
                "Content-Type": "text/event-stream", "Location": "https://example.invalid/",
            })

        def connect(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return client(transport=httpx.MockTransport(handle), **kwargs)

        self.chunks = []
        with patch("local_ai.cloud.httpx.AsyncClient", side_effect=connect):
            try:
                async for text in stream_cloud(provider, MODELS.get(provider, "test"), KEY, messages):
                    self.chunks.append(text)
            finally:
                self.assertLessEqual(len(calls), 1)
        self.assertEqual(len(calls), 1)
        return calls[0], json.loads(calls[0].content)

    async def test_openai_text_and_refusal_exclude_reasoning_and_local_metadata(self):
        payload = ": keepalive\r\nevent: response.output_text.delta\r\n" + (
            'data: {"type":"response.output_text.delta",\r\ndata: "delta":"설명"}\r\n\r\n')
        payload += sse(
            {"type": "response.reasoning_summary_text.delta", "delta": "비공개"},
            {"type": "response.refusal.delta", "delta": "거절"},
            {"type": "response.output_text.done", "text": "중복"},
            {"type": "response.completed"},
        )
        messages = [dict(m, sources=[{"excerpt": "개인 자료"}]) for m in TURNS]
        request, data = await self.run_stream("openai", payload, messages=messages)
        self.assertEqual(self.chunks, ["설명", "거절"])
        self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
        self.assertEqual(request.headers["authorization"], "Bearer " + KEY)
        self.assertEqual(data, dict(model=MODELS["openai"], input=TURNS, stream=True,
                                    store=False, max_output_tokens=4096))

    async def test_anthropic_only_text_deltas(self):
        request, data = await self.run_stream("anthropic", sse(
            {"type": "ping"},
            {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "비공개"}},
            CLAUDE_TEXT,
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
            {"type": "message_stop"},
        ))
        self.assertEqual(self.chunks, ["답변"])
        self.assertEqual(str(request.url), "https://api.anthropic.com/v1/messages")
        self.assertEqual(request.headers["x-api-key"], KEY)
        self.assertEqual(request.headers["anthropic-version"], "2026-10-21")
        self.assertEqual(data, dict(model=MODELS["anthropic"], messages=TURNS, stream=True, max_tokens=4096))

    async def test_gemini_model_role_and_final_text_exclude_thoughts(self):
        parts = [{"text": "비공개", "thought": True}, {"text": "입니다."}]
        request, data = await self.run_stream("gemini", sse(
            GEMINI_TEXT, {"candidates": [{"finishReason": "STOP", "content": {"parts": parts}}]},
        ))
        self.assertEqual(self.chunks, ["답변", "입니다."])
        self.assertEqual(str(request.url), "https://generativelanguage.googleapis.com/v1beta/models/"
                                           "gemini-3.8-flash:streamGenerateContent?alt=sse")
        self.assertEqual(request.headers["x-goog-api-key"], KEY)
        self.assertEqual(data, {"contents": [
            {"role": "user", "parts": [{"text": "안녕"}]},
            {"role": "model", "parts": [{"text": "반가워요"}]},
            {"role": "user", "parts": [{"text": "도와줘"}]},
        ], "generationConfig": {"maxOutputTokens": 4096}})

    async def test_token_limits_mark_only_nonempty_partial_answers(self):
        cases = [
            ("openai", OPEN_TEXT, [{"type": "response.incomplete", "response": {
                "incomplete_details": {"reason": "max_output_tokens"}}}]),
            ("gemini", GEMINI_TEXT, [{"candidates": [{"finishReason": "MAX_TOKENS"}]}]),
            ("anthropic", CLAUDE_TEXT, [{"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
                                        {"type": "message_stop"}]),
        ]
        for provider, first, end in cases:
            with self.subTest(provider=provider):
                await self.run_stream(provider, sse(first, *end))
                self.assertEqual(self.chunks[0], "답변")
                self.assertIn("길이 제한", self.chunks[1])
                with self.assertRaises(ModelError):
                    await self.run_stream(provider, sse(*end))
                self.assertEqual(self.chunks, [])

    async def test_missing_provider_terminal_marker_fails_even_after_text(self):
        for provider, payload in [
            ("openai", sse(OPEN_TEXT) + "data: [DONE]\n\n"),
            ("gemini", sse(GEMINI_TEXT)),
            ("anthropic", sse(CLAUDE_TEXT, {"type": "message_delta", "delta": {"stop_reason": "end_turn"}})),
        ]:
            with self.subTest(provider=provider), self.assertRaisesRegex(ModelError, "중단"):
                await self.run_stream(provider, payload)

    async def test_blocked_or_failed_events_are_never_echoed(self):
        for provider, event in [
            ("openai", {"type": "response.failed", "response": {"error": KEY}}),
            ("openai", {"type": "response.incomplete", "response": {
                "incomplete_details": {"reason": "content_filter"}}}),
            ("openai", {"type": "response.output_text.delta", "delta": {"error": KEY}}),
            ("anthropic", {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "\x00"}}),
            ("anthropic", {"type": "error", "error": {"message": KEY}}),
            ("anthropic", {"type": "message_delta", "delta": {"stop_reason": "refusal"}}),
            ("gemini", {"promptFeedback": {"blockReason": "SAFETY"}}),
            ("gemini", {"candidates": [{"finishReason": "SAFETY", "content": {"parts": [{"text": KEY}]}}]}),
        ]:
            with self.subTest(provider=provider):
                with self.assertRaises(ModelError) as error:
                    await self.run_stream(provider, sse(event))
                self.assertNotIn(KEY, str(error.exception))
                self.assertEqual(self.chunks, [])

    async def test_redirects_status_errors_malformed_data_and_network_errors_are_safe(self):
        for status, body in ([(n, KEY) for n in (307, 400, 401, 403, 404, 429, 503)] + [
            (200, "data: " + KEY + "\n\n"), (200, httpx.ReadTimeout(KEY)), (200, httpx.ConnectError(KEY)),
        ]):
            with self.subTest(status=status):
                with self.assertRaises(ModelError) as error:
                    await self.run_stream("openai", body, status)
                self.assertNotIn(KEY, str(error.exception))
                self.assertEqual(self.chunks, [])

    async def test_unknown_provider_and_system_message_never_reach_transport(self):
        with patch("local_ai.cloud.httpx.AsyncClient") as client:
            for provider, messages in [("https://example.invalid", TURNS),
                                       ("openai", [{"role": "system", "content": "금지"}])]:
                with self.assertRaises(ModelError):
                    await anext(stream_cloud(provider, "model", KEY, messages))
            client.assert_not_called()
