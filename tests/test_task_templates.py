"""Task templates store only explicitly selected file operations, scoped to one project."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.store import Store


class TemplateTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(self.root / "example.sqlite3")
        self.workspace = self.root / "workspace"
        self.engine = SimpleNamespace(close=AsyncMock(), ensure=AsyncMock())
        self.client = self.open()

    def open(self):
        return self.enterContext(TestClient(create_app(self.store, self.engine, provider_keys={}),
                                            base_url="http://127.0.0.1/api/"))

    def post(self, endpoint, status=200, **payload):
        response = self.client.post(endpoint, json=payload)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_persistent_template_reopens_as_a_draft_with_fresh_validation(self):
        plan = self.post("plan", message="/write 초안.md | 파일 본문\n/read 초안.md")
        item = self.post("task-templates", name="작업 A", plan_id=plan["id"])
        self.assertEqual(set(item), {"id", "name", "step_count"})
        self.assertEqual(self.client.get("task-templates").json(), [item])
        with self.store._db() as db:
            raw = db.execute("SELECT steps FROM task_templates").fetchone()[0]
        self.assertNotIn(plan["id"], raw)
        self.assertNotIn("/write", raw)
        self.assertFalse((self.workspace / "초안.md").exists())
        self.assertEqual(self.store.chats(), [])
        self.post("execute", id=plan["id"])
        self.client = self.open()
        self.assertEqual(self.client.get("task-templates").json(), [item])
        path = "task-templates/" + item["id"] + "/load"
        draft = self.post(path)
        self.assertEqual(draft["steps"], plan["steps"])
        self.assertNotEqual(draft["id"], plan["id"])
        self.post("execute", 409, id=draft["id"])
        self.post("task-templates", 409, plan_id=draft["id"], name="복제")
        # A write to the original destination now conflicts, so edit it before approval.
        self.post("plan/revise", 400, id=draft["id"], edits=[dict(index=0)])
        self.post("plan/revise", 400, id=draft["id"], edits=[dict(index=0, argument="../밖.txt")])
        body = "변경문\n/search 실행하지 않음"
        edits = [dict(index=0, argument="새 파일.md", content=body), dict(index=1, argument="새 파일.md")]
        new = self.post("plan/revise", id=draft["id"], edits=edits)
        self.assertFalse((self.workspace / "새 파일.md").exists())
        self.post("plan/revise", 409, id=draft["id"], edits=edits)
        result = self.post("execute", id=new["id"])
        self.assertEqual(result["results"][1]["text"].splitlines(), body.splitlines())
        self.post("execute", 409, id=new["id"])
        self.assertEqual(self.post(path)["steps"], plan["steps"])
        self.assertEqual((self.workspace / "초안.md").read_text("utf8"), "파일 본문")
        self.engine.ensure.assert_not_awaited()

    def test_project_scope_survives_edit_and_rejects_project_deletion(self):
        project = self.store.create_project("프로젝트 A", "", [])
        a = project["id"]
        b = self.store.create_project("프로젝트 B", "", [])["id"]
        initial = self.post("plan", message="/read 프로젝트A.txt", project_id=a)
        name = "파일 확인"
        for scope in (None, b):
            self.post("task-templates", 409, project_id=scope, name=name, plan_id=initial["id"])
        saved = self.post("task-templates", project_id=a, name=name, plan_id=initial["id"])
        path = "task-templates/" + saved["id"]
        self.assertEqual(self.client.get("task-templates", params={"project_id": a}).json(), [saved])
        for scope in (None, b):
            params = {"project_id": scope} if scope else {}
            self.assertEqual(self.client.get("task-templates", params=params).json(), [])
            self.post(path + "/load", 404, **params)
            self.assertEqual(self.client.delete(path, params=params).status_code, 404)
        draft = self.post(path + "/load", project_id=a)
        checked = self.post("plan/revise", id=draft["id"], edits=[dict(index=0)])
        self.post("execute", 409, id=checked["id"], project_id=b)
        self.post("execute", 409, id=checked["id"])
        self.post("task-templates", 409, name="일반", plan_id=checked["id"])
        other = self.post("plan", message="/files", project_id=None)
        self.post("execute", 409, id=other["id"], project_id=a)
        general = self.post("task-templates", name=name, plan_id=other["id"])
        self.store.delete_project(a, project["updated_at"])
        self.post(path + "/load", 404, project_id=a)
        self.post("execute", 404, id=checked["id"], project_id=a)
        self.post("plan/revise", 404, id=checked["id"], edits=[dict(index=0)])
        self.assertEqual(self.client.get("task-templates").json(), [general])
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM task_templates").fetchone()[0], 1)

    def test_expiry_names_forgery_and_per_scope_capacity(self):
        with patch("local_ai.agent.time") as clock:
            clock.monotonic.return_value = 5
            stale = self.post("plan", message="/files")
            clock.monotonic.return_value = 305
            self.post("task-templates", 409, name="만료", plan_id=stale["id"])
        plan = self.post("plan", message="/files")
        for name, status in [(" ", 422), ("복사\n금지", 400), ("줄\u2028바꿈", 400),
                             ("단락\u2029바꿈", 400), ("가" * 61, 422)]:
            self.post("task-templates", status, name=name, plan_id=plan["id"])
        self.post("task-templates", 422, name="임의 변경", plan_id=plan["id"], steps=[])
        item = self.post("task-templates", name="Report", plan_id=plan["id"])
        self.post("task-templates", 400, name=" report ", plan_id=plan["id"])
        for i in range(31):
            self.post("task-templates", name=str(i), plan_id=plan["id"])
        self.post("task-templates", 400, name="초과", plan_id=plan["id"])
        path = "task-templates/" + item["id"]
        self.client.delete(path).raise_for_status()
        self.post(path + "/load", 404)
        self.post("task-templates", name="공간 확보", plan_id=plan["id"])

    def test_no_external_action_or_unreviewed_steps(self):
        for command in ("/search 검색어", "/collect 검색어", "/launch 메모장", "/files\n/search 검색어"):
            plan = self.post("plan", message=command)
            self.post("task-templates", 400, name="다른 작업", plan_id=plan["id"])
        self.assertEqual(self.client.get("task-templates").json(), [])
        plan = self.post("plan", message="/files")
        saved = self.post("task-templates", name="파일", plan_id=plan["id"])
        with self.store._db(write=True) as db:
            db.execute("UPDATE task_templates SET steps=?", ('[{"tool":"search","argument":"검색어","content":""}]',))
        self.post("task-templates/" + saved["id"] + "/load", 400)
        self.assertEqual(self.store.chats(), [])
