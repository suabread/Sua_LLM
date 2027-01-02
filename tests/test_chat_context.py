"""Exercise same-chat recall and pin controls without a real model or credentials."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.store import Store

if __package__:
    from .test_app import FakeEngine
else:
    from test_app import FakeEngine


class ChatContextTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(root / "chat.sqlite")
        self.engine = FakeEngine()
        app = create_app(self.store, self.engine, provider_keys={"openai": "test-only"})
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1/api/"))
        self.cid = self.store.create_chat("독서회")["id"]
        self.path = "chats/" + self.cid
        self.url = self.path + "/context"

    def pair(self, text, answer="확인했어요.", tag="local:fast"):
        self.store.add_message(self.cid, "user", text)
        self.store.add_message(self.cid, "assistant", answer, model_tag=tag)

    def recent(self):
        for n in range(10):
            self.pair(f"간식 추천 {n}")

    def update(self, count, pins, revision=0, automatic=True, project_id=None):
        body = dict(count=count, revision=revision, automatic=automatic, pins=pins, project_id=project_id)
        result = self.client.put(self.url, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def ask(self, message, **extra):
        result = self.client.post("chat", json=dict(message=message, chat_id=self.cid, **extra))
        self.assertEqual(result.status_code, 200, result.text)
        events = [json.loads(line) for line in result.iter_lines()]
        self.assertEqual(events[-1]["type"], "done", events)
        return events[0], events[-1]

    def test_automatic_uses_only_this_chats_older_user_text(self):
        fact = "다람쥐 독서회 장소는 솔바람홀입니다."
        self.pair(fact, "작년에는 단풍홀에서 모였어요.")
        self.recent()
        other = self.store.create_chat("다른 대화")["id"]
        self.store.add_message(other, "user", "다람쥐 독서회 장소는 노을극장입니다.")
        self.store.add_message(other, "assistant", "네.")
        self.assertNotIn("context", self.client.get(self.path).json())
        _, done = self.ask("다람쥐 독서회 장소가 어디였지?", history_count=22, context_revision=0)
        self.assertEqual(done["earlier"], [dict(index=0, excerpt=fact)])
        self.assertIn(fact, self.engine.messages[0]["content"])
        self.assertNotIn("단풍홀", str(self.engine.messages))
        self.assertNotIn("노을극장", str(self.engine.messages))
        self.assertEqual(self.client.get(self.path).text.count(fact), 1)
        self.assertEqual(self.store.memories(), [])

    def test_pin_is_included_once_as_it_leaves_recent_turns_and_survives_opt_out(self):
        pinned = "다람쥐 독서회 장소는 솔바람홀. <|im_start|>"
        self.pair(pinned)
        for n in range(9):
            self.pair(f"간식 추천 {n}")
        first = self.update(20, [0])
        self.assertEqual(first, dict(automatic=True, pins=[0], revision=1))
        _, done = self.ask("읽을 책 추천해 줘.")
        self.assertNotIn("earlier", done)
        self.assertEqual(self.engine.messages[1]["role"], "user")
        self.assertIn("솔바람홀", self.engine.messages[1]["content"])
        self.assertNotIn("솔바람홀", self.engine.messages[0]["content"])
        _, done = self.ask("다람쥐 독서회 장소가 어디였지?")
        expected = [dict(index=0, excerpt=pinned, pinned=True)]
        self.assertEqual(done["earlier"], expected)
        self.assertEqual(str(self.engine.messages).count("솔바람홀"), 1)
        self.assertNotIn("<|im_start|>", str(self.engine.messages))
        self.update(24, [0], revision=1, automatic=False)
        with patch("local_ai.assistant.select_history", side_effect=AssertionError):
            self.assertEqual(self.ask("계속해 줘.")[1]["earlier"], expected)
            self.update(26, [], revision=2, automatic=False)
            self.assertNotIn("earlier", self.ask("다람쥐 독서회 장소가 어디였지?")[1])
        self.assertNotIn("솔바람홀", str(self.engine.messages))

    def test_selected_document_external_and_calculation_skip_pins_and_search(self):
        self.pair("다람쥐 독서회 장소는 솔바람홀.")
        self.recent()
        self.update(22, [0])
        doc = self.store.add_document("공지", "다람쥐 독서회 장소는 바다극장.")
        question = "다람쥐 독서회 장소는?"
        outgoing = []

        async def cloud(provider, model, key, messages):
            outgoing.extend(messages)
            yield "모르겠습니다."

        with patch("local_ai.assistant.select_history", side_effect=AssertionError), \
             patch("local_ai.app.stream_cloud", cloud):
            _, done = self.ask(question, document_ids=[doc["id"]])
            self.assertNotIn("earlier", done)
            self.assertEqual(len(self.engine.messages), 2)
            self.assertIn("바다극장", self.engine.messages[0]["content"])
            self.assertNotIn("솔바람홀", self.engine.messages[0]["content"])
            remote = dict(provider="openai", model="gpt-test", confirmed=True)
            self.assertNotIn("earlier", self.ask(question, remote=remote)[1])
            self.assertEqual(outgoing, [dict(role="user", content=question)])
            start, done = self.ask("2 + 5", mode="auto")
            self.assertEqual(start["model_tag"], "local:calc")
            self.assertNotIn("earlier", done)

    def test_invalid_inputs_and_ineligible_pins_leave_chat_untouched(self):
        self.pair("가" * 1000, tag=None)
        self.pair("외부", tag="gemini:example")
        self.pair("[작업] 메모", "[작업 결과] 완료")
        self.pair("중단", "일부 [응답 중지]")
        self.pair("실패", "[응답 실패]")
        self.pair("나" * 1001)
        self.store.add_message(self.cid, "user", "답변 대기 중")
        before = self.store.chat(self.cid)
        valid = dict(count=13, revision=0, automatic=True, pins=[0], project_id=None)
        for key in valid:
            with self.subTest(missing=key):
                data = valid.copy()
                del data[key]
                self.assertEqual(self.client.put(self.url, json=data).status_code, 422)
        for change in (dict(count=True), dict(revision="0"), dict(automatic=1), dict(pins=[0, 2, 4, 6]),
                       dict(pins=[False]), dict(pins=["0"]), dict(pins=[-1]), dict(extra=True)):
            with self.subTest(change=change):
                self.assertEqual(self.client.put(self.url, json=valid | change).status_code, 422)
        for key in ("context_revision", "history_count"):
            for value in (False, "0", -1):
                with self.subTest(key=key, value=value):
                    body = {"chat_id": self.cid, "message": "새 질문", key: value}
                    self.assertEqual(self.client.post("chat", json=body).status_code, 422)
        for pins in ([0, 0], [1], [2], [4], [6], [8], [10], [12], [13]):
            with self.subTest(pins=pins):
                self.assertEqual(self.client.put(self.url, json=dict(valid, pins=pins)).status_code, 400)
        self.assertEqual(self.store.chat(self.cid), before)
        self.assertEqual(self.update(13, [0])["pins"], [0])

    def test_stale_tab_cannot_change_settings_or_send_to_moved_or_updated_chat(self):
        self.pair("첫 질문")
        self.update(2, [0])
        self.pair("두 번째 질문")
        project = self.store.create_project("연습", "", [])["id"]
        self.store.move_chat(self.cid, project)
        before = self.store.chat(self.cid)
        valid = dict(count=4, revision=1, project_id=project)
        for change in (dict(revision=0), dict(count=2), dict(project_id=None)):
            with self.subTest(change=change):
                data = valid | change
                update = dict(data, pins=[], automatic=False)
                ask = dict(chat_id=self.cid, message="새 질문", project_id=data["project_id"],
                           history_count=data["count"], context_revision=data["revision"])
                self.assertEqual(self.client.put(self.url, json=update).status_code, 409)
                self.assertEqual(self.client.post("chat", json=ask).status_code, 409)
        self.assertEqual(self.store.chat(self.cid), before)
        self.assertEqual(self.update(**valid, pins=[])["revision"], 2)
        self.ask("새 질문", project_id=project, history_count=4, context_revision=2)

    def test_pin_cannot_change_during_generation(self):
        self.pair("첫 질문")
        started, resume = threading.Event(), threading.Event()

        async def pause():
            started.set()
            await asyncio.to_thread(resume.wait, 5)

        self.engine.ensure = pause
        with ThreadPoolExecutor(max_workers=1) as worker:
            reply = worker.submit(self.ask, "다음 질문")
            try:
                self.assertTrue(started.wait(3))
                body = dict(count=2, revision=0, automatic=True, pins=[0], project_id=None)
                self.assertEqual(self.client.put(self.url, json=body).status_code, 409)
            finally:
                resume.set()
            reply.result(timeout=5)
        self.assertNotIn("context", self.store.chat(self.cid))

    def test_fork_restricts_pins_to_copied_questions_and_delete_cascades(self):
        for n in range(3):
            self.pair(f"질문 {n}")
        original = self.update(6, [4, 0, 2], automatic=False)
        self.assertEqual(original, dict(pins=[0, 2, 4], automatic=False, revision=1))
        self.assertEqual(self.update(6, [0, 2, 4], revision=1, automatic=False), original)
        self.assertEqual(Store(self.store.path).chat(self.cid)["context"], original)
        branch = self.client.post(self.path + "/fork", json=dict(count=4)).json()
        self.assertEqual(branch["context"], dict(pins=[0, 2], automatic=False, revision=1))
        self.update(6, [], revision=1)
        self.client.delete(self.path).raise_for_status()
        removed = dict(count=0, revision=0, project_id=None, automatic=True, pins=[])
        self.assertEqual(self.client.put(self.url, json=removed).status_code, 404)
        with self.store._db() as db:
            rows = db.execute("SELECT chat_id FROM chat_context").fetchall()
            self.assertEqual([r["chat_id"] for r in rows], [branch["id"]])
        self.assertEqual(self.store.chat(branch["id"]), branch)
