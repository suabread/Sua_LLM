"""Approval and tool integration in an isolated workspace with no external I/O."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
import httpx

from local_ai.app import create_app
from local_ai.store import Store


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(self.root / "test.sqlite")
        self.workspace = self.root / "workspace"
        self.workflows = self.root / "workflows"
        self.engine = SimpleNamespace(ensure=AsyncMock(), close=AsyncMock(),
                                      client=SimpleNamespace(post=AsyncMock()))
        self.client = self.enterContext(TestClient(
            create_app(self.store, self.engine), base_url="http://127.0.0.1"
        ))

    def plan(self, message, status=200):
        response = self.client.post("/api/plan", json={"message": message})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def execute(self, plan, status=200, **extra):
        response = self.client.post("/api/execute", json={"id": plan["id"], **extra})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def mock_transport(self, module, handler):
        def client(**kwargs):
            return httpx.Client(transport=httpx.MockTransport(handler), **kwargs)

        fake = SimpleNamespace(Client=client, HTTPError=httpx.HTTPError)
        self.enterContext(patch(f"local_ai.{module}.httpx", fake))

    def test_three_steps_require_approval_and_continue_existing_chat(self):
        plan = self.plan("/write 기록.md | 첫 줄 | 둘째 칸\n/read 기록.md\n/index 기록.md")
        self.assertEqual([s["tool"] for s in plan["steps"]], ["write", "read", "index"])
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.assertEqual(self.store.documents(), [])
        self.assertEqual(self.store.chats(), [])
        self.engine.ensure.assert_not_awaited()
        approved = self.execute(plan)
        self.assertEqual([r["ok"] for r in approved["results"]], [True] * 3)
        self.assertEqual(approved["results"][1]["text"], "첫 줄 | 둘째 칸")
        self.assertEqual((self.workspace / "기록.md").read_text("utf-8"), "첫 줄 | 둘째 칸")
        self.assertEqual(self.store.documents()[0]["name"], "기록.md")
        cid = approved["chat_id"]
        listing = self.execute(self.plan("/files"), chat_id=cid)
        self.assertEqual(listing["results"][0]["text"], "기록.md")
        history = self.store.chat(cid)["messages"]
        self.assertEqual([e["role"] for e in history], ["user", "assistant"] * 2)
        self.assertIn("첫 줄 | 둘째 칸", history[1]["content"])
        self.assertIn("/files", history[2]["content"])
        self.assertEqual(len(self.store.chats()), 1)

    def test_invalid_and_out_of_scope_commands(self):
        name = self.client.get("/api/tools").json()["workspace"]
        self.assertEqual(Path(name), self.workspace.resolve())
        for message in (
            "/write ../기록.txt|내용", r"/read ..\기록.md", "/index /밖.md",
            "/write 폴더/기록.md|내용", "/read 읽기.md:other", "/read CON.txt",
            "/write 실행.exe|내용", "/write 빈파일.md|", "/launch 다른앱",
            "/blender 알수없는도형", "/workflow ../다른.json", "/기타",
            "/files\n두번째 줄", "/files\n/files\n/files\n/files", "/files 다른폴더", "/comfy 옵션",
        ):
            with self.subTest(message=message):
                self.plan(message, 400)
        self.assertEqual(self.store.chats(), [])

    def test_reject_hardlinked_file(self):
        outside = self.root / "outside.txt"
        outside.write_text("격리된 텍스트", encoding="utf-8")
        try:
            (self.workspace / "연결.txt").hardlink_to(outside)
        except OSError as error:
            self.skipTest(str(error))
        self.plan("/read 연결.txt", 400)
        self.plan("/index 연결.txt", 400)

    def test_workspace_rechecked_after_preview(self):
        plan = self.plan("/write 기록.md|본문")
        original = Path.resolve

        def redirected(path, *args, **kwargs):
            if path == self.workspace:
                return self.root / "elsewhere"
            return original(path, *args, **kwargs)

        # Emulate a directory junction even when Windows symlink permissions are absent.
        with patch.object(Path, "resolve", redirected):
            self.plan("/files", 400)
            self.assertFalse(self.execute(plan)["results"][0]["ok"])
        self.assertFalse((self.workspace / "기록.md").exists())

    def test_failed_write_does_not_overwrite_or_proceed(self):
        plan = self.plan("/write 첫째.txt|첫째\n/write 둘째.txt|둘째\n/write 셋째.txt|셋째")
        second = self.workspace / "둘째.txt"
        second.write_text("기존 내용", encoding="utf-8")
        result = self.execute(plan)
        self.assertEqual([r["ok"] for r in result["results"]], [True, False])
        self.assertEqual(second.read_text("utf-8"), "기존 내용")
        self.assertFalse((self.workspace / "셋째.txt").exists())
        self.assertIn("실패", self.store.chat(result["chat_id"])["messages"][-1]["content"])
        self.plan("/write 둘째.txt|교체", 400)
        self.execute(plan, 409)

    def test_cannot_execute_raw_or_modified_steps(self):
        write = {"tool": "write", "argument": "다른.md", "content": "다른 내용"}
        for path in ("/api/execute", "/api/plan"):
            r = self.client.post(path, json={"steps": [write]})
            self.assertEqual(r.status_code, 422)
        self.execute({"id": "0" * 32}, 409)
        plan = self.plan("/write 원본.md|원본")
        self.execute(plan, 422, steps=[write])
        self.execute(plan, 422, content="다른 내용")
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.execute(plan)
        self.execute(plan, 409)
        self.assertEqual((self.workspace / "원본.md").read_text("utf-8"), "원본")
        self.assertFalse((self.workspace / "다른.md").exists())

    def test_expiry_duplicate_and_single_use(self):
        with patch("local_ai.agent.time") as clock:
            clock.monotonic.return_value = 100
            a = self.plan("/files")
            b = self.plan("/files")
            self.assertNotEqual(a["id"], b["id"])
            self.execute(a)
            self.execute(a, 409)
            clock.monotonic.return_value = 401
            self.execute(b, 409)
        self.assertEqual(len(self.store.chats()), 1)

    def test_natural_language_plans_are_validated_before_approval(self):
        def propose(step):
            self.engine.client.post.return_value = httpx.Response(
                200, request=httpx.Request("POST", "http://127.0.0.1/v1/chat/completions"),
                json={"choices": [{"finish_reason": "stop", "message": {
                    "content": json.dumps({"steps": [step]})}}]})

        propose({"tool": "unknown", "argument": "", "content": ""})
        self.plan("지원하지 않는 요청", 400)
        propose({"tool": "write", "argument": "../바깥.md", "content": "내용"})
        self.plan("지원하지 않는 경로", 400)
        propose({"tool": "write", "argument": "인사.md", "content": "안녕"})
        plan = self.plan("인사.md에 안녕이라고 적어줘.")
        self.assertEqual(self.engine.client.post.await_count, 3)
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.execute(plan)
        self.assertEqual((self.workspace / "인사.md").read_text("utf-8"), "안녕")

    def test_approved_search_and_collection(self):
        requests = []

        def respond(request):
            requests.append(request.url.params["q"])
            return httpx.Response(200, text=(
                '<a class="result__a" href="https://example.invalid/info">자료</a>'
                '<a class="result__snippet">설명</a>'))

        self.mock_transport("search", respond)
        plan = self.plan("/search 첫 검색 | 대안\n/collect 둘째 검색")
        self.assertFalse(requests)
        results = self.execute(plan)["results"]
        self.assertEqual(requests, ["첫 검색 | 대안", "둘째 검색"])
        self.assertEqual(results[0]["links"], [{"title": "자료", "url": "https://example.invalid/info"}])
        self.assertEqual(len(self.store.documents()), 1)
        self.assertIn("둘째 검색", self.store.documents()[0]["name"])

    def test_comfy_status_and_workflow_are_bound_to_reviewed_json(self):
        paths = []
        submitted = []

        def respond(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            paths.append(request.url.path)
            if request.url.path == "/prompt":
                submitted.append(json.loads(request.content)["prompt"])
                return httpx.Response(200, json={"prompt_id": "mock-id"})
            if request.url.path == "/system_stats":
                return httpx.Response(200, json={"system": {"comfyui_version": "test"}})
            return httpx.Response(200, json={"queue_running": [], "queue_pending": [1]})

        self.mock_transport("tools", respond)
        path = self.workflows / "테스트.json"
        path.write_text("{", encoding="utf-8")
        self.plan("/workflow 테스트.json", 400)
        path.write_text("{}", encoding="utf-8")
        self.plan("/workflow 테스트.json", 400)
        graph = {"1": {"class_type": "MockNode", "inputs": {}}}
        path.write_text(json.dumps(graph), encoding="utf-8")
        plan = self.plan("/comfy\n/workflow 테스트.json")
        self.assertIn("SHA-256", plan["steps"][1]["content"])
        self.assertFalse(paths)
        results = self.execute(plan)["results"]
        self.assertEqual(paths, ["/system_stats", "/queue", "/prompt"])
        self.assertEqual(submitted, [graph])
        self.assertIn("mock-id", results[1]["text"])
        self.engine.close.assert_awaited()
        second = self.plan("/workflow 테스트.json")
        path.write_text(json.dumps({"2": graph["1"]}), encoding="utf-8")
        self.assertFalse(self.execute(second)["results"][0]["ok"])
        self.assertEqual(submitted, [graph])
