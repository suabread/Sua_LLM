import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.store import Store


class LocalStub:
    name = "stub"
    device = "CPU"
    ready = True
    context = 4096
    max_reply = 64

    async def ensure(self):
        pass

    async def count(self, messages):
        return len(messages)

    async def stream(self, messages):
        yield "답변"

    async def close(self):
        pass


class MigrationTest(unittest.TestCase):
    def test_preserve_old_messages_and_citations_on_repeated_open(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "legacy.db"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE messages (id INTEGER PRIMARY KEY, chat_id TEXT, role TEXT, content TEXT);
                CREATE TABLE sources (message_id INTEGER, doc_id TEXT, excerpt TEXT);
                CREATE TABLE documents (id TEXT PRIMARY KEY, name TEXT, digest BLOB, chunks INTEGER, model TEXT);
                INSERT INTO chats VALUES ('old', '이전 대화', '2026-01-01T10:20:30+00:00');
                INSERT INTO messages VALUES (30, 'old', 'user', '근거가 궁금해요.');
                INSERT INTO messages VALUES (41, 'old', 'assistant', '이전 답변 [1] [2]');
                INSERT INTO documents VALUES ('a', '출처', X'01', 2, NULL);
                INSERT INTO sources VALUES (41, 'a', '첫 문장');
                INSERT INTO sources VALUES (41, 'a', '둘째 문장');
            """)
        store = Store(path)
        self.assertEqual(store.chats(), [
            dict(id="old", title="이전 대화", updated_at="2026-01-01T10:20:30+00:00", pinned=False, archived=False)
        ])
        store.update_chat("old", pinned=True)
        reopened = Store(path)
        chat = reopened.chat("old")
        self.assertTrue(chat["pinned"])
        self.assertEqual([s["ordinal"] for s in chat["messages"][1]["sources"]], [1, 2])
        self.assertEqual(reopened.fork_chat("old", 2)["messages"], chat["messages"])
        self.assertEqual(reopened.chat("old"), chat)


class ChatManagementTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(root / "test.db")
        app = create_app(self.store, LocalStub())
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1"))
        self.cid = self.store.create_chat("첫 대화")["id"]
        self.path = "/api/chats/" + self.cid

    def patch(self, **fields):
        response = self.client.patch(self.path, json=fields)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("messages", response.json())
        return response.json()

    def test_order_and_archive_state_through_send(self):
        self.assertEqual(self.client.get("/api/status").json()["version"], self.client.app.version)
        second = self.store.create_chat("나중 대화")
        self.assertEqual(self.client.get("/api/chats").json()[0]["id"], second["id"])
        stamp = self.store.chat(self.cid)["updated_at"]
        pinned = self.patch(title="  내 기록  ", pinned=True)
        self.assertEqual(pinned, dict(id=self.cid, title="내 기록", pinned=True, archived=False, updated_at=stamp))
        self.assertIs(pinned["pinned"], True)
        self.assertIs(pinned["archived"], False)
        self.assertEqual(self.client.get("/api/chats").json()[0], pinned)
        archived = self.patch(archived=True)
        self.assertEqual(archived, dict(pinned, archived=True, pinned=False))
        self.assertIn(archived, self.client.get("/api/chats").json())
        self.assertEqual(self.patch(pinned=True), pinned)
        self.patch(archived=True)
        result = self.client.post("/api/chat", json={"chat_id": self.cid, "message": "다시 시작"})
        self.assertEqual(json.loads(result.text.splitlines()[-1])["type"], "done")
        resumed = self.client.get(self.path).json()
        self.assertFalse(resumed["archived"])
        self.assertFalse(resumed["pinned"])
        self.assertEqual(self.store.chats()[0]["id"], self.cid)

    def test_update_validation_and_protection(self):
        initial = self.store.chat(self.cid)
        for value in [
            {}, {"title": None}, {"archived": None}, {"title": "  "}, {"title": "가" * 121},
            {"pinned": "true"}, {"archived": 1}, {"pinned": True, "archived": True}, {"messages": []},
        ]:
            with self.subTest(value=value):
                self.assertEqual(self.client.patch(self.path, json=value).status_code, 422)
        self.assertEqual(self.client.patch(self.path, json={"title": "x\x00"}).status_code, 400)
        self.assertEqual(self.client.patch("/api/chats/missing", json={"pinned": True}).status_code, 404)
        self.assertEqual(self.client.patch(self.path, data={"title": "x"}).status_code, 415)
        cross = self.client.patch(self.path, json={"title": "외부"}, headers={"Origin": "https://example.org"})
        self.assertEqual(cross.status_code, 403)
        self.assertEqual(self.client.patch(self.path, json={"title": "x" * 2_000_001}).status_code, 413)
        self.assertEqual(self.store.chat(self.cid), initial)

    def test_search_titles_messages_and_literal_wildcards(self):
        self.patch(title="회의 계획", archived=True)
        other = self.store.create_chat("진행 사항")
        self.store.add_message(other["id"], "user", "앞" * 25 + "회의" + "뒤" * 30)
        self.store.add_message(other["id"], "assistant", "회의 100%!_ C:\\notes\\file")
        self.store.update_chat(other["id"], pinned=True)
        self.store.create_chat("일치하지 않는 제목")

        def search(term):
            response = self.client.get("/api/chats", params={"q": term})
            self.assertEqual(response.status_code, 200)
            return response.json()

        hits = search("회의")
        self.assertEqual([r["id"] for r in hits], [other["id"], self.cid])
        self.assertEqual(hits[0]["snippet"], "…" + "앞" * 20 + "회의" + "뒤" * 25 + "…")
        self.assertNotIn("snippet", hits[1])
        self.assertTrue(hits[1]["archived"])
        for keyword in ("%", "_", "!", "%!_", "\\", "NOTES"):
            self.assertEqual([m["id"] for m in search(keyword)], [other["id"]])
        self.assertEqual(search("' OR 1=1"), [])
        self.assertEqual(search("  "), self.store.chats())
        self.assertEqual(self.client.get("/api/chats", params={"q": "가" * 121}).status_code, 422)

    def test_fork_selected_pairs_preserves_original_and_source_numbers(self):
        for term in ["봄 일정", "여름 일정"]:
            self.store.add_document(term, term)
        refs = self.store.search("일정")
        self.store.add_message(self.cid, "user", "일정은?")
        self.store.add_message(self.cid, "assistant", "두 번째 자료 [2]", refs)
        self.store.delete_document(refs[0]["id"])
        self.store.add_message(self.cid, "user", "다음 질문")
        self.store.add_message(self.cid, "assistant", "일부 [응답 중지]")
        self.patch(title="한" * 120, archived=True)
        original = self.store.chat(self.cid)
        for count in (0, 2, 4):
            response = self.client.post(self.path + "/fork", json={"count": count})
            self.assertEqual(response.status_code, 200, response.text)
            branch = response.json()
            self.assertNotEqual(branch["id"], self.cid)
            self.assertLessEqual(len(branch["title"]), 120)
            self.assertFalse(branch["pinned"] or branch["archived"])
            self.assertEqual(branch["messages"], original["messages"][:count])
            if count:
                self.assertEqual(branch["messages"][1]["sources"][0]["ordinal"], 2)
            self.store.add_message(branch["id"], "user", "변경한 질문")
            self.assertEqual(self.store.chat(self.cid), original)

    def test_fork_invalid_or_unpaired_prefix_rolls_back(self):
        self.store.add_message(self.cid, "user", "첫 질문")
        self.store.add_message(self.cid, "user", "연속 질문")
        for count in (True, "2", 1.0, -2, 1, None):
            self.assertEqual(self.client.post(self.path + "/fork", json={"count": count}).status_code, 422)
        for count in (2, 4, 2**64):
            self.assertEqual(self.client.post(self.path + "/fork", json={"count": count}).status_code, 400)
        self.assertEqual(self.client.post("/api/chats/missing/fork", json={"count": 0}).status_code, 404)
        self.assertEqual(len(self.store.chats()), 1)

    def test_nested_forks_have_distinct_short_prefixes(self):
        first = self.store.fork_chat(self.cid, 0)
        second = self.store.fork_chat(first["id"], 0)
        third = self.store.fork_chat(self.cid, 0)
        self.assertEqual([c["title"] for c in (first, second, third)],
                         ["분기 1 · 첫 대화", "분기 2 · 첫 대화", "분기 3 · 첫 대화"])

    def test_concurrent_edits_do_not_clobber_other_fields(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(self.store.update_chat, self.cid, title="새 제목")
            b = pool.submit(self.store.update_chat, self.cid, pinned=True)
            a.result()
            b.result()
        chat = self.store.chat(self.cid)
        self.assertTrue(chat["pinned"])
        self.assertEqual(chat["title"], "새 제목")
