"""End-to-end model selection and consent with no network or user credentials."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.engine import ModelError
from local_ai.providers import SESSION_TTL, take_environment_keys
from local_ai.store import Store


class FakeEngine:
    name, device = "테스트 모델", "CPU"
    ready = deep_ready = True
    max_reply, context = 64, 8192

    def for_mode(self, mode):
        self.selected = mode
        return self

    async def ensure(self):
        pass

    async def count(self, messages):
        return sum(len(m["content"]) for m in messages)

    async def stream(self, messages):
        yield "로컬 답변"

    async def close(self):
        pass


class ProviderTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(root / "test.sqlite3")
        self.engine = FakeEngine()
        self.calls = []
        self.pieces = ["외부 ", "답변"]
        self.enterContext(patch("local_ai.app.stream_cloud", self.mock_stream))
        self.remote = {"provider": "openai", "model": "gpt-test", "confirmed": True}
        app = create_app(self.store, self.engine, provider_keys={"openai": "test-environment"})
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1/api/"))

    async def mock_stream(self, provider, model, key, messages):
        self.calls.append((provider, model, key, messages))
        for piece in self.pieces:
            if isinstance(piece, Exception):
                raise piece
            yield piece

    def connect(self, provider="openai"):
        response = self.client.post("model-sessions", json={"provider": provider, "key": "test-session-key"})
        response.raise_for_status()
        self.assertNotIn("test-session-key", response.text)
        return response.json()["session"]

    def ask(self, message="질문", **options):
        response = self.client.post("chat", json={"message": message, **options})
        response.raise_for_status()
        return [json.loads(line) for line in response.iter_lines()]

    def denied(self, status, remote, **options):
        before = len(self.calls)
        response = self.client.post("chat", json={"message": "질문", "remote": remote, **options})
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(len(self.calls), before)
        self.assertNotIn("test-environment", response.text)
        self.assertNotIn("test-session-key", response.text)
        if remote.get("session"):
            self.assertNotIn(remote["session"], response.text)

    def test_environment_keys_are_consumed_once_with_gemini_precedence(self):
        values = {"OPENAI_API_KEY": " openai-test ", "GEMINI_API_KEY": "gemini-test",
                  "GOOGLE_API_KEY": "fallback-test", "ANTHROPIC_API_KEY": "anthropic-test"}
        with patch.dict(os.environ, values):
            self.assertEqual(take_environment_keys(), {
                "openai": "openai-test", "gemini": "gemini-test", "anthropic": "anthropic-test",
            })
            self.assertTrue(values.keys().isdisjoint(os.environ))
            self.assertEqual(take_environment_keys(), {})
            os.environ["GOOGLE_API_KEY"] = "fallback-test"
            self.assertEqual(take_environment_keys(), {"gemini": "fallback-test"})

    def test_catalog_reports_server_configuration_without_exposing_sessions(self):
        session = self.connect("gemini")
        response = self.client.get("models")
        self.assertEqual(response.headers["cache-control"], "no-store")
        catalog = response.json()
        self.assertTrue(catalog["deep"])
        self.assertEqual(catalog["context"], self.engine.context)
        self.assertEqual({p["id"]: p["configured"] for p in catalog["providers"]},
                         {"openai": True, "gemini": False, "anthropic": False})
        for secret in ("test-environment", "test-session-key", session):
            self.assertNotIn(secret, response.text)
        self.assertEqual(self.calls, [])

    def test_invalid_key_and_missing_session_are_rejected_without_echoing_input(self):
        for key in ("short", "invalid key", "a" * 1025, "잘못된키입니다"):
            with self.subTest(key_length=len(key)):
                response = self.client.post("model-sessions", json={"provider": "openai", "key": key})
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(key, response.text)
        self.denied(401, dict(provider="anthropic", model="claude-test", confirmed=True))
        self.denied(401, dict(self.remote, session="missing-session"))
        self.assertEqual(self.store.chats(), [])

    def test_provider_session_is_bound_revocable_and_never_falls_back_to_environment(self):
        session = self.connect()
        target = dict(self.remote, session=session)
        self.denied(401, dict(target, provider="gemini", model="gemini-test"))
        events = self.ask(remote=target)
        self.assertEqual(self.calls[-1][2], "test-session-key")
        self.client.delete("model-sessions", headers={"X-Sua-Session": session}).raise_for_status()
        self.denied(401, target)
        stored = self.client.get("chats/" + events[0]["chat_id"])
        for secret in (session, "test-session-key", "test-environment"):
            self.assertNotIn(secret, stored.text)
            self.assertNotIn(secret, str(events))

    def test_session_expires_after_inactivity(self):
        with patch("local_ai.providers.monotonic", return_value=0) as clock:
            target = dict(self.remote, session=self.connect())
            clock.return_value = SESSION_TTL - 1
            self.ask(remote=target)
            clock.return_value += 2
            self.ask(remote=target)
            clock.return_value += SESSION_TTL
            self.denied(401, target)

    def test_requires_explicit_consent_and_matching_model(self):
        self.denied(422, {"provider": "openai", "model": "gpt-test"})
        self.denied(422, dict(self.remote, confirmed=1))
        self.denied(403, dict(self.remote, confirmed=False))
        self.denied(422, dict(self.remote, model="claude-test"))
        self.denied(422, dict(self.remote, model="gpt-test/extra"))
        self.denied(422, self.remote, mode="deep")
        self.denied(422, self.remote, mode="auto")
        self.assertEqual(self.store.chats(), [])

    def test_local_deep_selection_and_fork_preserve_per_answer_tags(self):
        first = self.ask(mode="deep")[0]
        self.assertEqual(self.engine.selected, "deep")
        self.assertEqual(first["model_tag"], "local:deep")
        cid = first["chat_id"]
        self.ask(chat_id=cid)
        self.ask(chat_id=cid, remote=self.remote)
        path = "chats/" + cid
        messages = self.client.get(path).json()["messages"]
        self.assertEqual([m.get("model_tag") for m in messages[1::2]],
                         ["local:deep", "local:fast", "openai:gpt-test"])
        self.assertFalse(any("model_tag" in m for m in messages[::2]))
        fork = self.client.post(path + "/fork", json={"count": 6}).json()
        self.assertEqual(fork["messages"], messages)
        self.engine.deep_ready = False
        self.assertEqual(self.client.post("chat", json={"mode": "deep", "message": "질문"}).status_code, 422)

    def test_cloud_works_without_local_weights_and_sends_only_the_question(self):
        memory = self.store.add_memory("개인 기억")
        self.store.save_settings(dict(self.store.settings(), instructions="개인 지침", memory_mode="auto"))
        doc = self.store.add_document("별명", "별명은 비공개입니다.")
        project = self.store.create_project("회의", "회의 지침", [doc["id"]])
        cid = self.ask("비공개 대화", project_id=project["id"])[0]["chat_id"]
        self.engine.ready = False
        question = "내 별명은 물빛이야."
        events = self.ask(question, chat_id=cid, project_id=project["id"], use_docs=True,
                          remote=dict(self.remote, history_length=2))
        self.assertEqual(self.calls, [("openai", "gpt-test", "test-environment",
                                       [{"role": "user", "content": question}])])
        self.assertEqual(events[0]["sources"], [])
        self.assertEqual(events[-1], {"type": "done"})
        self.assertEqual(self.store.memories(), [memory])
        self.assertEqual(self.store.chat(cid)["messages"][-1]["content"], "외부 답변")

    def test_history_requires_opt_in_and_stops_at_different_model_or_provider(self):
        cid = self.ask("처음", remote=self.remote)[0]["chat_id"]
        self.ask("단독 질문", chat_id=cid, remote=self.remote)
        self.assertEqual(self.calls[-1][-1], [{"role": "user", "content": "단독 질문"}])
        self.denied(409, dict(self.remote, history_length=2), chat_id=cid)
        self.ask("이전 문답 포함", chat_id=cid, remote=dict(self.remote, history_length=4))
        self.assertEqual([m["content"] for m in self.calls[-1][-1]],
                         ["처음", "외부 답변", "단독 질문", "외부 답변", "이전 문답 포함"])
        self.ask("다른 모델", chat_id=cid, remote=dict(self.remote, model="gpt-other", history_length=6))
        self.assertEqual(len(self.calls[-1][-1]), 1)
        other = dict(provider="anthropic", model="claude-test", session=self.connect("anthropic"), confirmed=True)
        self.ask("다른 제공사", chat_id=cid, remote=dict(other, history_length=8))
        self.assertEqual(len(self.calls[-1][-1]), 1)
        self.ask("다시 질문", chat_id=cid, remote=dict(self.remote, history_length=10))
        self.assertEqual(self.calls[-1][-1], [{"role": "user", "content": "다시 질문"}])

    def test_preview_and_actual_history_match_and_do_not_include_local_messages(self):
        cid = self.ask("로컬 질문")[0]["chat_id"]
        path = "chats/" + cid + "/external-context"
        self.assertEqual(self.client.get(path).json()["turns"], [])
        self.ask("공개 질문", chat_id=cid, remote=self.remote)
        context = self.client.get(path).json()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(context["model_tag"], "openai:gpt-test")
        self.assertEqual(context["history_length"], 4)
        self.assertEqual([turn["content"] for turn in context["turns"]], ["공개 질문", "외부 답변"])
        self.ask("새 질문", chat_id=cid, remote=dict(self.remote, history_length=context["history_length"]))
        self.assertEqual(self.calls[-1][-1][:-1], context["turns"])

    def test_upstream_failure_before_first_text_keeps_chat_unchanged_and_releases_lock(self):
        cid = self.ask()[0]["chat_id"]
        original = self.store.chat(cid)
        for pieces in ([], [ModelError("권한 확인")], ["  ", RuntimeError("test-environment")]):
            self.pieces = pieces
            with self.assertLogs("uvicorn.error", level="WARNING") as logs:
                for target in ({}, {"chat_id": cid}):
                    events = self.ask(remote=self.remote, **target)
                    self.assertEqual([e["type"] for e in events], ["error"])
                    self.assertNotIn("test-environment", str(events))
            self.assertNotIn("test-environment", str(logs.output))
        self.assertEqual(len(self.store.chats()), 1)
        self.assertEqual(self.store.chat(cid), original)
        self.assertEqual(self.ask()[-1]["type"], "done")

    def test_continuation_limits_history_to_six_complete_pairs_and_24000_characters(self):
        cid = self.store.create_chat("긴 대화")["id"]
        for i in range(8):
            self.store.add_message(cid, "user", f"질문 {i}")
            self.store.add_message(cid, "assistant", "답변", model_tag="openai:gpt-test")
        self.ask(chat_id=cid, remote=dict(self.remote, history_length=16))
        outgoing = self.calls[-1][-1]
        self.assertEqual(len(outgoing), 13)
        self.assertEqual(outgoing[0], {"role": "user", "content": "질문 2"})
        self.store.add_message(cid, "user", "긴 요청")
        self.store.add_message(cid, "assistant", "가" * 24000, model_tag="openai:gpt-test")
        self.ask("다음 질문", chat_id=cid, remote=dict(self.remote, history_length=20))
        self.assertEqual(self.calls[-1][-1], [{"role": "user", "content": "다음 질문"}])

    def test_failed_partial_generation_cannot_be_resent_as_a_complete_pair(self):
        cid = self.ask("이전 질문", remote=self.remote)[0]["chat_id"]
        self.pieces = ["일부", ModelError("응답이 끊겼습니다.")]
        with self.assertLogs("uvicorn.error", level="WARNING"):
            events = self.ask("실패할 질문", chat_id=cid, remote=self.remote)
        self.assertEqual(events[-1]["type"], "error")
        self.pieces = ["다음 답변"]
        self.ask("새 질문", chat_id=cid, remote=dict(self.remote, history_length=4))
        self.assertEqual(self.calls[-1][-1], [{"role": "user", "content": "새 질문"}])
