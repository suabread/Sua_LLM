"""Notes API contracts using only temporary SQLite files."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_ai.notes import notes_router
from local_ai.store import Store


META = {"id", "title", "format", "revision", "updated_at"}


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.sqlite3"
        self.store = Store(self.path)
        self.client = self.open_app(self.store)

    def open_app(self, store):
        app = FastAPI()
        app.include_router(notes_router(store))
        return self.enterContext(TestClient(app, base_url="http://127.0.0.1"))

    def create(self, title="첫 노트", content="", fmt="markdown"):
        response = self.client.post("/api/notes", json=dict(title=title, content=content, format=fmt))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def edit(self, note, **changes):
        payload = {k: note[k] for k in ("title", "content", "format", "revision")}
        response = self.client.put("/api/notes/" + note["id"], json=payload | changes)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_versions_preserve_whitespace_restore_and_noop(self):
        code = "\r\n\tif True:\r\n\t    print('수아')  \r\n\r\n"
        first = self.create("  코드  ", code, "code")
        path = "/api/notes/" + first["id"]
        self.assertEqual(set(first), META | {"content"})
        self.assertEqual(first["revision"], 1)
        self.assertEqual(first["title"], "코드")
        self.assertEqual(first["content"], code)
        self.assertEqual(datetime.fromisoformat(first["updated_at"]).utcoffset(), timedelta(0))
        self.assertEqual(self.edit(first, title=" 코드 "), first)
        second = self.edit(first, title="바꾼 제목")
        third = self.edit(second, format="markdown")
        fourth = self.edit(third, content="")
        previous = self.client.get(path + "/versions/1").json()
        self.assertEqual(previous, first)
        restored = self.edit(previous, revision=fourth["revision"])
        self.assertEqual(restored["revision"], 5)
        self.assertEqual(restored["content"], code)
        self.assertEqual(self.client.get(path).json(), restored)
        self.assertEqual(self.client.get(path + "/versions/4").json(), fourth)
        snapshots = self.client.get(path + "/versions").json()
        self.assertEqual([v["revision"] for v in snapshots], [5, 4, 3, 2, 1])
        self.assertTrue(all(set(v) == META and v["id"] == first["id"] for v in snapshots))

    def test_search_current_versions_recent_first(self):
        first = self.create("회의 자료", "제거할 항목")
        other = self.create("공지", "회의 ABC 100%!_")
        first = self.edit(first, content="현재")

        def ids(q):
            rows = self.client.get("/api/notes", params={"q": q}).json()
            self.assertTrue(all(set(row) == META for row in rows))
            return [row["id"] for row in rows]

        self.assertEqual(ids("회의"), [first["id"], other["id"]])
        self.assertEqual(ids("  "), [first["id"], other["id"]])
        for term in ("abc", "%", "_", "!_", "100%!_"):
            self.assertEqual(ids(term), [other["id"]])
        self.assertEqual(ids("제거할"), [])
        self.assertEqual(ids("' OR 1=1"), [])

    def test_history_retention_and_revision_protected_deletion(self):
        note = self.create()
        path = "/api/notes/" + note["id"]
        for i in range(2, 24):
            note = self.edit(note, content=str(i))
        revisions = self.client.get(path + "/versions").json()
        self.assertEqual([v["revision"] for v in revisions], list(range(23, 3, -1)))
        self.assertEqual(self.client.get(path + "/versions/4").json()["content"], "4")
        self.assertEqual(self.client.get(path + "/versions/3").status_code, 404)
        self.assertEqual(self.client.delete(path).status_code, 422)
        self.assertEqual(self.client.delete(path + "?revision=22").status_code, 409)
        self.assertEqual(self.client.get(path).json(), note)
        self.assertEqual(self.client.delete(path + "?revision=23").status_code, 200)
        for suffix in ("", "/versions", "/versions/23"):
            self.assertEqual(self.client.get(path + suffix).status_code, 404)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM note_versions").fetchone()[0], 0)

    def test_input_validation_and_boundaries(self):
        fields = dict(title="제목", content="", format="markdown")
        for bad in [
            dict(title=" \t"), dict(title="가" * 121), dict(title="\x00"), dict(content=None),
            dict(content=100), dict(content="가" * 64_001), dict(content="x\x00"),
            dict(format="html"), dict(revision=1), dict(chat_id="no"),
        ]:
            self.assertEqual(self.client.post("/api/notes", json=fields | bad).status_code, 422)
        note = self.create("가" * 120, " " * 64_000, "code")
        self.assertEqual(note["content"], " " * 64_000)
        path = "/api/notes/" + note["id"]
        for invalid in [True, None, -1, 0, 2**63, 1.0, "1"]:
            self.assertEqual(self.client.put(path, json=dict(fields, revision=invalid)).status_code, 422)
        self.assertEqual(self.client.put(path, json=fields).status_code, 422)
        self.assertEqual(self.client.delete(path + "?revision=0").status_code, 422)
        self.assertEqual(self.client.get(path + "/versions/0").status_code, 422)
        self.assertEqual(self.client.get(path).json(), note)
        self.assertEqual(self.client.get("/api/notes", params={"q": "x" * 121}).status_code, 422)
        self.assertEqual(self.client.get("/api/notes", params={"q": "\x00"}).status_code, 422)
        self.assertEqual(self.client.put("/api/notes/absent", json=dict(fields, revision=1)).status_code, 404)

    def test_concurrent_edits_from_two_connections_have_one_winner(self):
        second = self.open_app(Store(self.path))
        note = self.create()
        path = "/api/notes/" + note["id"]
        body = dict(title="새 제목", format="code", revision=1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = [pool.submit(c.put, path, json=dict(body, content=str(i)))
                      for i, c in enumerate([self.client, second])]
            results = [f.result() for f in writes]
        self.assertCountEqual([r.status_code for r in results], [200, 409])
        latest = next(r.json() for r in results if r.status_code == 200)
        self.assertEqual(latest["revision"], 2)
        self.assertEqual(second.get(path).json(), latest)
        # A stale request must conflict even when its values match the winning write.
        self.assertEqual(second.put(path, json=dict(body, content=latest["content"])).status_code, 409)
        self.assertEqual(len(second.get(path + "/versions").json()), 2)

    def test_concurrent_creation_enforces_quota(self):
        for i in range(127):
            self.create(str(i))
        with ThreadPoolExecutor(max_workers=3) as pool:
            writes = [pool.submit(self.client.post, "/api/notes", json=dict(
                title=f"새 노트 {i}", format="markdown", content=""
            )) for i in range(3)]
            self.assertCountEqual([job.result().status_code for job in writes], [200, 409, 409])
        self.assertEqual(len(self.client.get("/api/notes").json()), 128)

    def test_startup_preserves_existing_workspace_and_notes(self):
        path = self.path.with_name("before-notes.sqlite3")
        store = Store(path)
        chat_id = store.create_chat("기존 대화")["id"]
        store.add_document("보고서", "보관된 근거")
        store.add_message(chat_id, "user", "근거")
        store.add_message(chat_id, "assistant", "출처 [1]", store.search("근거"))
        store.add_memory("기존 기억")
        store.save_settings(dict(store.settings(), instructions="기존 지침"))
        store.update_chat(chat_id, pinned=True)

        def existing(db):
            return db.chat(chat_id), db.memories(), db.search("근거"), db.settings(), db.documents()

        before = existing(store)
        app = self.open_app(store)
        self.assertEqual(app.get("/api/notes").json(), [])
        note = app.post("/api/notes", json=dict(title="노트", content="별도 내용", format="code")).json()
        reopened = Store(path)
        restarted = self.open_app(reopened)
        self.assertEqual(restarted.get("/api/notes/" + note["id"]).json(), note)
        self.assertEqual(existing(reopened), before)
        reopened.delete_chat(chat_id)
        self.assertEqual(restarted.get("/api/notes/" + note["id"]).json(), note)
