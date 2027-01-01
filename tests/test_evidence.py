"""Keep manual document scope explicit through preview, prompting and storage."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.store import Store


class Recorder:
    ready = True
    context, max_reply = 16384, 128

    def __init__(self):
        self.prompts = []
        self.max_sources = 12

    async def ensure(self):
        pass

    async def close(self):
        pass

    async def count(self, messages):
        if messages[0]["content"].count('"번호":') > self.max_sources:
            return self.context
        return 100

    async def stream(self, messages):
        self.prompts.append(messages)
        yield "확인한 결과 [1]"


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "sample.sqlite"
        self.store = Store(path)
        self.engine = Recorder()
        self.client = self.enterContext(TestClient(create_app(self.store, self.engine),
                                                   base_url="http://127.0.0.1/api/"))
        self.first = self.store.add_document("행사 문서", "연못길 행사 장소는 바다홀입니다.")["id"]
        self.second = self.store.add_document("행사 문서", "연못길 행사 장소는 새솔관입니다.")["id"]

    def ask(self, message, **kwargs):
        response = self.client.post("chat", json=dict(message=message, **kwargs))
        response.raise_for_status()
        return [json.loads(line) for line in response.iter_lines()]

    def test_exact_body_after_reopen_and_cascade_deletion(self):
        text = ("긴 문장 사이의 공백  보존\n\n본문\t기록\n" * 90).strip()
        item = self.store.add_document("회의록", text)
        reopened = Store(self.store.path)
        self.assertEqual(reopened.document(item["id"])["content"], text)
        result = self.client.get("documents/" + item["id"]).json()
        self.assertEqual(result, dict(id=item["id"], name="회의록", content=text, legacy=False))
        self.client.delete("documents/" + item["id"]).raise_for_status()
        self.assertEqual(self.client.get("documents/" + item["id"]).status_code, 404)
        with reopened._db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM document_bodies WHERE doc_id=?", (item["id"],)).fetchone())
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_upgrade_with_only_legacy_excerpts(self):
        with self.store._db(write=True) as db:
            db.execute("DROP TABLE document_bodies")
        old = Store(self.store.path)
        self.assertTrue(old.document(self.first)["legacy"])
        self.assertIn("바다홀", old.document(self.first)["content"])
        self.assertEqual(old.search("바다홀")[0]["id"], self.first)

    def test_manual_scope_omits_history_and_read_write_memory(self):
        self.store.save_settings(dict(self.store.settings(), memory_mode="auto"))
        original = self.store.add_memory("기존기억")
        cid = self.store.create_chat("회의")["id"]
        self.store.add_message(cid, "user", "이전질문")
        self.store.add_message(cid, "assistant", "이전응답")
        payload = dict(message="내 별명은 별사탕이야.", chat_id=cid, document_ids=[self.second])
        refs = self.client.post("documents/preview", json=payload).json()
        self.assertEqual(len(refs), 1)
        self.assertEqual(self.engine.prompts, [])
        self.assertEqual(len(self.store.chat(cid)["messages"]), 2)
        events = self.ask(**payload)
        self.assertEqual(events[0]["sources"], refs)
        self.assertEqual(events[-1], {"type": "done"})
        prompt, = self.engine.prompts
        self.assertEqual([part["role"] for part in prompt], ["system", "user"])
        self.assertIn("새솔관", prompt[0]["content"])
        for omitted in ("바다홀", "이전질문", "이전응답", "기존기억"):
            self.assertNotIn(omitted, str(prompt))
        self.assertEqual(self.store.memories(), [original])
        self.assertEqual(self.store.chat(cid)["messages"][-1]["sources"], refs)
        del payload["document_ids"]
        self.assertEqual(self.client.post("documents/preview", json=payload).json(), [])

    def test_scope_rejected_before_invoking_an_engine(self):
        project = self.store.create_project("공연", "", [self.first])
        project_id = project["id"]
        self.assertEqual(self.client.get("projects/" + project_id).json()["document_ids"], [self.first])
        for path in ("chat", "documents/preview"):
            for ids, expected in [([], 422), ([self.first] * 2, 422), ([self.first] * 7, 422),
                                  ([self.second], 409), (["f" * 32], 409), (["invalid"], 422)]:
                payload = dict(message="행사", document_ids=ids, project_id=project_id)
                self.assertEqual(self.client.post(path, json=payload).status_code, expected)
        for settings in [dict(use_docs=False), dict(remote=dict(provider="openai", model="gpt-test", confirmed=True))]:
            payload = dict(message="행사", document_ids=[self.first], **settings)
            self.assertEqual(self.client.post("chat", json=payload).status_code, 422)
        self.assertEqual(self.engine.prompts, [])
        self.assertEqual(self.store.chats(), [])

    def test_budget_never_silently_excludes_a_selected_document(self):
        self.engine.max_sources = 1
        with self.assertLogs("uvicorn.error", "WARNING"):
            result = self.ask("행사 비교", document_ids=[self.first, self.second])
        self.assertEqual(result[0]["type"], "error")
        self.assertIn("선택 문서", result[0]["detail"])
        self.assertEqual(self.engine.prompts, [])
        self.assertEqual(self.store.chats(), [])

    def test_document_coverage_and_numbering_when_budget_trims_long_material(self):
        text = "\n".join(f"{number}번째 일정 " + "공연장 안내 " * 50 for number in range(40))
        third = self.store.add_document("세부 일정", text)["id"]
        options = dict(message="요약해 줘", document_ids=[third, self.first, self.second])
        preview = self.client.post("documents/preview", json=options).json()
        self.assertEqual(len(preview), 12)
        self.assertEqual([r["id"] for r in preview[:3]], options["document_ids"])
        self.engine.max_sources = 4
        start = self.ask(**options)[0]
        self.assertEqual(start["sources"], preview[:4])
        self.store.delete_document(self.first)
        saved = self.store.chat(start["chat_id"])["messages"][-1]["sources"]
        self.assertEqual([item["ordinal"] for item in saved], [1, 3, 4])
