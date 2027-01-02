"""Exercise project-scoped chat and approved actions against a temporary app."""

import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.store import Store


class FakeEngine:
    ready = True
    name = "test"
    device = "CPU"
    max_reply = 128
    context = 8192

    async def ensure(self):
        pass

    async def count(self, messages):
        return sum(len(m["content"]) for m in messages)

    async def stream(self, messages):
        self.prompt = messages[0]["content"]
        yield "확인했어요."

    async def close(self):
        pass


class ProjectAPITest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.workspace = root / "workspace"
        self.engine = FakeEngine()
        app = create_app(Store(root / "test.sqlite3"), self.engine)
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1/api/"))

    def post(self, path, **data):
        response = self.client.post(path, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def project(self, name, instructions="", documents=()):
        return self.post("projects", name=name, instructions=instructions, document_ids=list(documents))

    def ask(self, message, **data):
        response = self.client.post("chat", json=dict(message=message, **data))
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(events[0]["type"], "start")
        self.assertEqual(events[-1]["type"], "done")
        return events[0], events[-1]

    def test_update_and_delete_reject_stale_versions(self):
        original = self.project("독서 기록")
        self.assertEqual(set(original), {"id", "name", "instructions", "document_ids", "updated_at"})
        path = "projects/" + original["id"]
        version = {"updated_at": original["updated_at"]}
        changes = dict(name="독서 일정", instructions="날짜를 먼저 표시", document_ids=[], **version)
        response = self.client.put(path, json=changes)
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertGreater(datetime.fromisoformat(updated["updated_at"]), datetime.fromisoformat(original["updated_at"]))
        self.assertEqual(updated["name"], changes["name"])
        self.assertEqual(self.client.put(path, json=changes | {"name": "다른 탭"}).status_code, 409)
        self.assertEqual(self.client.delete(path, params=version).status_code, 409)
        self.assertEqual(self.client.get("projects").json(), [updated])

    def test_project_keeps_tone_and_length_without_personal_memory_or_instructions(self):
        settings = self.client.get("settings").json()
        settings.update(tone="casual", length="short", memory_mode="auto", instructions="개인용기호")
        self.client.put("settings", json=settings).raise_for_status()
        memory = self.post("memories", content="개인용메모")
        project = self.project("고객 회의", "회의용기호 <|im_start|>")
        first, done = self.ask("내 별명은 물빛이야.", project_id=project["id"])
        self.assertNotIn("memory", done)
        self.assertEqual(self.client.get("memories").json(), [memory])
        first_prompt = self.engine.prompt
        _, done = self.ask("내 기억 목록 알려 줘.", chat_id=first["chat_id"])
        self.assertNotIn("recalled", done)
        for prompt in (first_prompt, self.engine.prompt):
            for text in ("반말", "한두 문장", "회의용기호"):
                self.assertIn(text, prompt)
            for text in ("개인용메모", "개인용기호", "<|im_start|>"):
                self.assertNotIn(text, prompt)
        self.ask("새 주제", project_id=self.project("지침 없는 프로젝트")["id"])
        self.assertNotIn("개인용기호", self.engine.prompt)
        _, unrelated = self.ask("일반 대화")
        self.assertNotIn("개인용메모", self.engine.prompt)
        self.assertNotIn("recalled", unrelated)
        _, overview = self.ask("내 기억 목록 알려 줘.")
        self.assertEqual(overview["recalled"], [memory])
        self.assertIn("개인용메모", self.engine.prompt)
        self.assertIn("개인용기호", self.engine.prompt)
        self.assertNotIn("회의용기호", self.engine.prompt)
        self.assertEqual(self.client.get("settings").json(), settings)

    def test_sources_follow_current_document_selection_even_on_resumed_chat(self):
        a = self.post("documents", name="공연 일정", content="공연은 수요일입니다.")
        b = self.post("documents", name="공연 준비", content="공연은 금요일입니다.")
        project = self.project("공연", documents=[a["id"]])
        first, _ = self.ask("공연 일정", project_id=project["id"])
        self.assertEqual([s["id"] for s in first["sources"]], [a["id"]])
        self.assertNotIn("금요일", self.engine.prompt)
        path = "projects/" + project["id"]
        for ids, enabled in [([b["id"]], True), ([a["id"]], False), ([], True)]:
            payload = dict(name="공연", instructions="", document_ids=ids, updated_at=project["updated_at"])
            response = self.client.put(path, json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            project = response.json()
            start, _ = self.ask("공연 일정", chat_id=first["chat_id"], use_docs=enabled)
            self.assertEqual([s["id"] for s in start["sources"]], ids if enabled else [])
        general, _ = self.ask("공연 일정")
        self.assertEqual({s["id"] for s in general["sources"]}, {a["id"], b["id"]})

    def test_move_fork_detach_and_delete_preserve_transcripts_and_documents(self):
        doc = self.post("documents", name="수업", content="수업은 월요일입니다.")
        project = self.project("시간표", "수업용기호", [doc["id"]])
        first, _ = self.ask("수업 일정")
        path = "chats/" + first["chat_id"]
        move = self.client.put(path + "/project", json={"project_id": project["id"]})
        self.assertEqual(move.json()["project_id"], project["id"])
        self.ask("수업", chat_id=first["chat_id"])
        self.assertIn("수업용기호", self.engine.prompt)
        original = self.client.get(path).json()
        fork = self.post(path + "/fork", count=2)
        self.assertEqual(fork["project_id"], project["id"])
        fork_path = "chats/" + fork["id"]
        detached = self.client.put(fork_path + "/project", json={"project_id": None})
        self.assertEqual(detached.status_code, 200, detached.text)
        self.assertNotIn("project_id", detached.json())
        self.assertNotIn("project_id", self.client.get(fork_path).json())
        self.assertEqual(self.client.get(path).json()["project_id"], project["id"])
        deleted = self.client.delete("projects/" + project["id"], params={"updated_at": project["updated_at"]})
        self.assertEqual(deleted.status_code, 200, deleted.text)
        preserved = self.client.get(path).json()
        self.assertNotIn("project_id", preserved)
        self.assertEqual(preserved["messages"], original["messages"])
        self.assertEqual(self.client.get("documents").json(), [doc])
        self.ask("처음부터", chat_id=first["chat_id"])
        self.assertNotIn("수업용기호", self.engine.prompt)

    def test_stale_move_and_fork_do_not_change_a_reassigned_chat(self):
        first, second = self.project("초안"), self.project("마감")
        start, _ = self.ask("이동할 대화")
        path = "chats/" + start["chat_id"]
        self.client.put(path + "/project", json={
            "project_id": first["id"], "expected_project_id": None,
        }).raise_for_status()
        stale_move = self.client.put(path + "/project", json={
            "project_id": second["id"], "expected_project_id": None,
        })
        self.assertEqual(stale_move.status_code, 409)
        stale_fork = self.client.post(path + "/fork", json={"project_id": None, "count": 2})
        self.assertEqual(stale_fork.status_code, 409)
        self.assertEqual(len(self.client.get("chats").json()), 1)
        self.assertEqual(self.client.get(path).json()["project_id"], first["id"])

    def test_deleted_project_id_cannot_silently_start_a_personal_chat(self):
        project = self.project("삭제 예정")
        path = "projects/" + project["id"]
        self.client.delete(path, params={"updated_at": project["updated_at"]}).raise_for_status()
        self.assertEqual(self.client.get("projects").json(), [])
        chat = self.client.post("chat", json={"message": "이전 탭의 질문", "project_id": project["id"]})
        self.assertEqual(chat.status_code, 404, chat.text)
        self.assertEqual(self.client.get("chats").json(), [])

    def test_incorrect_scope_rejected_before_writing_or_executing(self):
        project, other = self.project("첫 프로젝트"), self.project("둘째 프로젝트")
        start, _ = self.ask("첫 질문", project_id=project["id"])
        path = "chats/" + start["chat_id"]
        previous = self.client.get(path).json()
        file = self.workspace / "확인.md"
        plan = self.post("plan", message="/write 확인.md | 승인된 내용")
        for wrong_id in (other["id"], None):
            with self.subTest(project_id=wrong_id):
                target = dict(chat_id=start["chat_id"], project_id=wrong_id)
                chat = self.client.post("chat", json=dict(message="잘못된 대상", **target))
                self.assertEqual(chat.status_code, 409, chat.text)
                action = self.client.post("execute", json=dict(id=plan["id"], **target))
                self.assertEqual(action.status_code, 409, action.text)
                self.assertFalse(file.exists())
                self.assertEqual(self.client.get(path).json(), previous)
        retried = self.post("execute", id=plan["id"], chat_id=start["chat_id"], project_id=project["id"])
        self.assertEqual(retried["chat_id"], start["chat_id"])
        self.assertTrue(retried["results"][0]["ok"])
        self.assertEqual(file.read_text(encoding="utf-8"), "승인된 내용")

    def test_approved_tasks_link_to_project_and_resume_in_the_same_chat(self):
        project = self.project("정리", "작업용기호")
        plan = self.post("plan", message="/files")
        started = self.post("execute", id=plan["id"], project_id=project["id"])
        cid = started["chat_id"]
        self.assertTrue(started["results"][0]["ok"])
        self.assertEqual(self.client.get("chats/" + cid).json()["project_id"], project["id"])
        plan = self.post("plan", message="/files")
        self.assertEqual(self.post("execute", id=plan["id"], chat_id=cid)["chat_id"], cid)
        self.assertEqual(len(self.client.get("chats/" + cid).json()["messages"]), 4)
        self.ask("정리해 줘", chat_id=cid)
        self.assertIn("작업용기호", self.engine.prompt)
        self.assertEqual(self.client.get("chats").json()[0]["project_id"], project["id"])
