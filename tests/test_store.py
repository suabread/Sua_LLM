import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from local_ai.store import Store


class FakeEmbedder:
    name = "test-model"

    def encode(self, texts, *, query=False):
        return np.array([
            [1, 0] if ("과일" if query else "사과") in text else [0, 1]
            for text in texts
        ], dtype=np.float32)


class StoreTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "nested" / "test.db"
        self.db = Store(self.path)

    def test_persistence_order_citations_and_deletion(self):
        first = self.db.create_chat("첫 번째")
        second = self.db.create_chat("두 번째")
        self.assertRegex(first["id"], r"^[a-f0-9]{32}$")
        self.assertEqual(datetime.fromisoformat(first["updated_at"]).utcoffset(), timedelta())
        doc = self.db.add_document("일정표", "회의는 목요일")
        self.db.add_memory("존댓말 사용")
        sources = self.db.search("회의가 언제야?")
        self.assertEqual(sources, [dict(id=doc["id"], name="일정표", excerpt="회의는 목요일", ordinal=1)])
        self.db.add_message(first["id"], "user", "회의 날짜는?")
        self.db.add_message(first["id"], "assistant", "목요일", sources)
        reopened = Store(self.path)
        self.assertEqual([x["id"] for x in reopened.chats()], [first["id"], second["id"]])
        self.assertEqual(reopened.chat(first["id"])["messages"], [
            dict(role="user", content="회의 날짜는?", sources=[]),
            dict(role="assistant", content="목요일", sources=sources),
        ])
        self.assertEqual(reopened.chat(second["id"]), second)
        self.assertEqual(reopened.memories()[0]["content"], "존댓말 사용")
        self.assertEqual(reopened.documents(), [doc])
        reopened.delete_document(doc["id"])
        self.assertEqual(reopened.chat(first["id"])["messages"][1]["sources"], [])
        self.assertEqual(reopened.search("회의"), [])
        reopened.delete_chat(first["id"])
        self.assertEqual(len(reopened.chats()), 1)
        with self.assertRaises(KeyError):
            reopened.chat(first["id"])
        with self.assertRaises(KeyError):
            reopened.add_message(first["id"], "assistant", "이미 삭제됨")

    def test_original_source_numbers_survive_partial_deletion(self):
        chat = self.db.create_chat("남은 출처")
        self.db.add_document("아침", "아침 일정")
        self.db.add_document("저녁", "저녁 일정")
        refs = self.db.search("일정")
        self.db.add_message(chat["id"], "assistant", "참고 [1] [2]", refs)
        self.db.delete_document(refs[0]["id"])
        self.assertEqual(self.db.chat(chat["id"])["messages"][0]["sources"], [refs[1]])
        self.assertEqual(refs[1]["ordinal"], 2)

    def test_lexical_search_and_overlapping_chunks(self):
        self.db.add_document("안내", "자동차의 색깔은 자주색입니다.")
        doc = self.db.add_document("연구노트", "x" * 494 + " 한국어의 형태소분석 방법을 연구합니다." + "y" * 550)
        self.assertGreater(doc["chunks"], 1)
        results = self.db.search("형태소를 연구하는 방법")
        self.assertIn("한국어의 형태소분석", results[0]["excerpt"])
        self.assertTrue(all(len(r["excerpt"]) <= 500 for r in results))
        self.assertEqual(self.db.search("연구노트", 1)[0]["id"], doc["id"])
        self.assertEqual(self.db.search('"자동차는" + NEAR * (')[0]["name"], "안내")
        self.assertEqual(self.db.search("금성의 중력"), [])
        self.assertEqual(self.db.search(" "), [])
        self.assertEqual(self.db.search("자동차", 0), [])

    def test_hybrid_semantic_lookup_and_lexical_fallback(self):
        db = Store(self.path, FakeEmbedder())
        fruit = db.add_document("농원", "사과 판매")
        db.add_document("다른 자료", "텃밭 가꾸기")
        reopened = Store(self.path, FakeEmbedder())
        self.assertEqual(reopened.search("과일")[0]["id"], fruit["id"])
        reopened.embed.name = "different-model"
        self.assertEqual(reopened.search("과일"), [])
        self.assertEqual(reopened.search("사과")[0]["id"], fruit["id"])
        self.assertEqual(self.db.search("과일"), [])
        self.assertEqual(self.db.search("판매")[0]["id"], fruit["id"])
        db.delete_document(fruit["id"])
        self.assertEqual(db.search("과일"), [])

    def test_broken_embedding_does_not_block_documents(self):
        class Broken:
            name = "broken"

            def encode(self, *args, **kwargs):
                raise OSError("internal error")

        db = Store(self.path, Broken())
        with self.assertLogs("local_ai.store", "WARNING") as logs:
            db.add_document("자료", "핵심어 모음")
            self.assertEqual(db.search("핵심어")[0]["name"], "자료")
        self.assertNotIn("internal error", "".join(logs.output))

    def test_validation_limits_and_atomic_write(self):
        chat = self.db.create_chat("검증")
        for bad in ["", "  ", "hi\x00", "x" * 301]:
            with self.assertRaises(ValueError):
                self.db.add_memory(bad)
        with self.assertRaises(ValueError):
            self.db.add_document("파일", "가" * 200_001)
        self.db.add_document("파일", "본문")
        with self.assertRaises(ValueError):
            self.db.add_document("다른 이름", " 본문 ")
        memory = self.db.add_memory("선호")
        with self.assertRaises(ValueError):
            self.db.add_memory("선호")
        self.db.delete_memory(memory["id"])
        self.assertEqual(self.db.memories(), [])
        with self.assertRaises(KeyError):
            self.db.delete_memory(memory["id"])
        with self.assertRaises(ValueError):
            self.db.add_message(chat["id"], "system", "역할")
        with self.assertRaises(ValueError):
            self.db.add_message(chat["id"], "user", "x" * 64_001)
        with self.assertRaises(ValueError):
            self.db.add_message(chat["id"], "assistant", "내용", [{"excerpt": ""}])
        self.assertEqual(self.db.chat(chat["id"]), chat)

    def test_concurrent_quota(self):
        def add(i):
            try:
                self.db.add_memory(str(i))
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual(sum(workers.map(add, range(132))), 128)
        self.assertEqual(len(self.db.memories()), 128)

    def test_settings_upgrade_preserves_older_data(self):
        previous = self.path.with_name("previous.db")
        with closing(sqlite3.connect(previous)) as db:
            db.executescript("""
                CREATE TABLE memories (id TEXT PRIMARY KEY, content TEXT NOT NULL UNIQUE);
                INSERT INTO memories VALUES ('m1', '내 별명은 달');
                CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL);
                INSERT INTO chats VALUES ('c1', '기존 대화', '2026-01-01T00:00:00+00:00');
            """)
        upgraded = Store(previous)
        defaults = dict(tone="warm", length="normal", instructions="", memory_mode="ask", use_memories=True)
        self.assertEqual(upgraded.settings(), defaults)
        updated = dict(defaults, instructions="표로 정리해 줘.\n한글로 작성해 줘.", use_memories=False)
        self.assertEqual(upgraded.save_settings(updated), updated)
        reopened = Store(previous)
        self.assertEqual(reopened.settings(), updated)
        self.assertEqual(reopened.memories(), [{"id": "m1", "content": "내 별명은 달"}])
        self.assertEqual(reopened.chat("c1")["title"], "기존 대화")
        self.assertEqual(self.db.settings(), defaults)
        reopened.save_settings(defaults)
        self.assertEqual(upgraded.settings(), defaults)

    def test_invalid_settings_leave_previous_values_intact(self):
        saved = dict(self.db.settings(), instructions="지" * 600)
        self.db.save_settings(saved)
        for bad in [
            {}, dict(saved, extra=True), dict(saved, tone=""), dict(saved, use_memories=1),
            dict(saved, length=None), dict(saved, instructions="x" * 601),
            dict(saved, instructions="\x00"), dict(saved, instructions="\udfff"),
        ]:
            with self.assertRaises(ValueError):
                self.db.save_settings(bad)
        self.assertEqual(Store(self.path).settings(), saved)

    def test_edit_and_learn_validations_at_quota(self):
        item = self.db.add_memory("처음")
        key = item["id"]
        for i in range(127):
            self.db.add_memory(f"기억 {i}")
        with self.assertRaises(KeyError):
            self.db.update_memory("missing", "다른 내용")
        with self.assertRaises(ValueError):
            self.db.update_memory(key, " 기억 0 ")
        for value in [" ", "가" * 301, "텍스트\x00"]:
            with self.assertRaises(ValueError):
                self.db.update_memory(key, value)
            with self.assertRaises(ValueError):
                self.db.learn_memory(value, None, auto=True)
        self.assertIn(item, self.db.memories())
        modified = dict(id=key, content="내 별명은 달")
        self.assertEqual(self.db.update_memory(key, " 내 별명은 달 "), modified)
        self.assertEqual(self.db.update_memory(key, "내 별명은 달"), modified)
        self.assertIsNone(self.db.learn_memory("내 별명은 달", "내 별명은 ", auto=True))
        for auto in [False, True]:
            self.assertEqual(self.db.learn_memory("내 별명은 해", "내 별명은 ", auto=auto),
                             dict(status="conflict", content="내 별명은 해"))
            self.assertEqual(self.db.learn_memory("새 정보", None, auto=auto),
                             dict(status="full", content="새 정보"))
        self.assertIn(modified, Store(self.path).memories())
        self.assertEqual(len(self.db.memories()), 128)

    def test_learning_suggestion_duplicate_and_concurrent_slot(self):
        slot = "내 별명은 "
        first = slot + "해"
        self.assertEqual(self.db.learn_memory(first, slot, auto=False), dict(status="suggest", content=first))
        self.assertEqual(self.db.memories(), [])

        def learn(i):
            return self.db.learn_memory(slot + str(i), slot, auto=True)

        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(learn, range(8)))
        self.assertCountEqual([r["status"] for r in results], ["saved"] + ["conflict"] * 7)
        winner = next(r for r in results if r["status"] == "saved")
        saved = dict(id=winner["id"], content=winner["content"])
        self.assertEqual(self.db.memories(), [saved])
        self.assertIsNone(self.db.learn_memory(winner["content"], slot, auto=False))
        self.db.delete_memory(saved["id"])
        self.assertEqual(self.db.learn_memory(first, slot, auto=True)["status"], "saved")
