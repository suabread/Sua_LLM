"""Project links, isolation and optimistic writes on temporary stores."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_ai.store import ProjectConflict, Store


class ProjectStoreTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "store.db"
        self.db = Store(self.path)

    def test_migration_preserves_old_chats_and_installs_nullable_foreign_key(self):
        path = self.path.with_name("legacy.db")
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE chats (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL,
                    pinned INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0
                );
                INSERT INTO chats VALUES ('old', '저장한 대화', '2026-01-01T00:00:00+00:00', 1, 0);
            """)
        upgraded = Store(path)
        original = upgraded.chat("old")
        self.assertNotIn("project_id", original)
        self.assertTrue(original["pinned"])
        project = upgraded.create_project("기존 대화 정리", "", [])
        upgraded.move_chat("old", project["id"])
        reopened = Store(path)
        self.assertEqual(reopened.chat("old"), dict(original, project_id=project["id"]))
        reopened.delete_project(project["id"], project["updated_at"])
        self.assertEqual(reopened.chat("old"), original)
        with reopened._db() as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_metadata_edit_and_reopen(self):
        docs = [self.db.add_document("안내", str(i))["id"] for i in range(3)]
        a = self.db.create_project("  실험  ", "  표로 보여 줘.  ", docs)
        b = self.db.create_project("별도", " ", [docs[1]])
        self.assertEqual(set(a), {"id", "name", "instructions", "document_ids", "updated_at"})
        self.assertEqual(a["name"], "실험")
        self.assertEqual(a["instructions"], "표로 보여 줘.")
        self.assertEqual(a["document_ids"], docs)
        self.assertEqual(datetime.fromisoformat(a["updated_at"]).utcoffset(), timedelta())
        self.assertEqual(self.db.projects(), [b, a])
        edited = self.db.update_project(a["id"], "변경", "", docs[2:0:-1], a["updated_at"])
        self.assertGreater(edited["updated_at"], a["updated_at"])
        self.assertEqual(edited["document_ids"], [docs[2], docs[1]])
        self.assertEqual(Store(self.path).projects(), [edited, b])
        with self.assertRaises(ProjectConflict):
            self.db.update_project(a["id"], "덮어쓰기", "", docs, a["updated_at"])
        with self.assertRaises(ProjectConflict):
            self.db.delete_project(a["id"], a["updated_at"])
        self.assertEqual(self.db.project(a["id"]), edited)

    def test_validation_and_failed_writes_leave_project_unchanged(self):
        doc = self.db.add_document("자료", "상세")["id"]
        a = self.db.create_project("A", "지침", [doc])
        b = self.db.create_project("가" * 60, "나" * 1200, [])
        for args in [
            (" a ", "", []), (" ", "", []), ("가" * 61, "", []), ("A\x00", "", []),
            ("정리", "x" * 1201, []), ("정리", None, []), ("정리", "", [doc, doc]),
            ("정리", "", doc), ("정리", "", [None]),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.db.create_project(*args)
        with self.assertRaises(ValueError):
            self.db.update_project(a["id"], b["name"], "", [], a["updated_at"])
        with self.assertRaises(KeyError):
            self.db.update_project(a["id"], "변경", "", [doc, "missing"], a["updated_at"])
        with self.assertRaises(KeyError):
            self.db.create_project("없는 문서", "", ["missing"])
        with self.assertRaises(KeyError):
            self.db.create_chat("없는 프로젝트", "missing")
        with self.assertRaises(KeyError):
            self.db.move_chat("missing", b["id"])
        self.assertEqual(self.db.chats(), [])
        self.assertEqual(self.db.projects(), [b, a])

    def test_chat_move_fork_and_project_delete_keep_messages_and_shared_documents(self):
        doc = self.db.add_document("자료", "발표회는 수요일입니다.")
        a, b = [self.db.create_project(name, "", [doc["id"]]) for name in ("첫째", "둘째")]
        chat = self.db.create_chat("대화", project_id=a["id"])
        cid = chat["id"]
        self.assertEqual(chat["project_id"], a["id"])
        self.db.add_message(cid, "user", "발표회 날짜")
        self.db.add_message(cid, "assistant", "수요일 [1]", self.db.search("발표회"))
        first = self.db.chat(cid)
        self.assertEqual(self.db.chats("발표회")[0]["project_id"], a["id"])
        branch = self.db.fork_chat(cid, 2)
        self.assertEqual(branch["project_id"], a["id"])
        self.assertNotIn("project_id", self.db.move_chat(cid, None))
        self.assertEqual(self.db.move_chat(cid, b["id"])["project_id"], b["id"])
        with self.assertRaises(KeyError):
            self.db.move_chat(cid, "missing")
        self.db.delete_project(a["id"], a["updated_at"])
        with self.assertRaises(KeyError):
            self.db.project(a["id"])
        self.assertEqual(self.db.chat(cid), dict(first, project_id=b["id"]))
        branch.pop("project_id")
        self.assertEqual(self.db.chat(branch["id"]), branch)
        self.assertEqual(self.db.documents(), [doc])
        self.assertEqual(self.db.project(b["id"]), b)

    def test_deleting_shared_document_invalidates_only_affected_project_forms(self):
        doc = self.db.add_document("자료", "기존 문서")["id"]
        other = self.db.add_document("자료", "남은 문서")["id"]
        shared = [self.db.create_project(name, "", [doc, other]) for name in ("가", "나")]
        unrelated = self.db.create_project("다", "", [other])
        self.db.delete_document(doc)
        self.assertEqual(self.db.project(unrelated["id"]), unrelated)
        for project in shared:
            self.assertEqual(self.db.project(project["id"])["document_ids"], [other])
            with self.assertRaises(ProjectConflict):
                self.db.delete_project(project["id"], project["updated_at"])

    def test_concurrent_updates_have_one_winner_even_with_frozen_clock(self):
        project = self.db.create_project("원본", "", [])

        def edit(name):
            try:
                return self.db.update_project(project["id"], name, "", [], project["updated_at"])
            except ProjectConflict:
                return None

        with patch("local_ai.store.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(project["updated_at"])
            with ThreadPoolExecutor(max_workers=2) as pool:
                winners = [result for result in pool.map(edit, ["첫 편집", "둘째 편집"]) if result]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.db.projects(), winners)

    def test_quota_is_enforced_under_concurrent_creates(self):
        def add(n):
            try:
                self.db.create_project(str(n), "", [])
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(add, range(36))), 32)
        self.assertEqual(len(self.db.projects()), 32)

    def test_keyword_scope_precedes_candidate_limit(self):
        for i in range(8):
            self.db.add_document(str(i), "발표회 " * 8 + str(i))
        selected = self.db.add_document("허용", "발표회 장소 변경 금요일 오후 세 시")
        self.assertNotEqual(self.db.search("발표회", 1)[0]["id"], selected["id"])
        scoped = self.db.search("발표회", 1, document_ids=[selected["id"]])
        self.assertEqual([r["id"] for r in scoped], [selected["id"]])
        self.assertEqual(self.db.search("발표회", document_ids=[]), [])
        self.assertEqual(self.db.search("발표회", document_ids=["' OR 1=1"]), [])

    def test_vector_scope_precedes_similarity_cutoff(self):
        class Embeddings:
            name = "test-model"

            def encode(self, texts, *, query=False):
                return [[0.8, 0.6] if "배추" in t else [1, 0] for t in texts]

        db = Store(self.path, Embeddings())
        close = db.add_document("제외", "상추")
        far = db.add_document("허용", "배추")
        self.assertEqual([r["id"] for r in db.search("채소")], [close["id"]])
        result = db.search("채소", document_ids=[far["id"]])
        self.assertEqual([r["id"] for r in result], [far["id"]])
        with patch.object(db, "_vectors") as vectors:
            self.assertEqual(db.search("채소", document_ids=[]), [])
            vectors.assert_not_called()
