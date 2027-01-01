"""Small synthetic checks for search quality and scope isolation."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from local_ai.retrieval import select
from local_ai.store import Store


class Vectors:
    name = "fake-e5"

    def encode(self, texts, *, query=False):
        if query:
            return [[1, 0] for _ in texts]
        values = [float(text.split()[0]) for text in texts]
        return [[x, math.sqrt(1 - x * x)] for x in values]


class RetrievalTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = Store(root / "search.sqlite")

    def test_equal_scores_follow_keyword_rank_not_sql_row_order(self):
        rows = [(1, "first", "related", "연관 단락"), (2, "second", "exact", "질문에 맞는 단락")]
        scores = {2: 0.2, 1: 0.2}
        for sequence in (rows, list(reversed(rows))):
            self.assertEqual(select(sequence, scores, set(), 1)[0]["name"], "exact")

    def test_ordered_dates_versions_and_identifiers_beat_partial_matches(self):
        for first, second in (("2027-02-03", "2027-03-02"), ("2.0.3", "2.3.0"), ("NX-12X", "NX-12")):
            with self.subTest(first=first, second=second):
                a = self.store.add_document("이전", f"{first} 일정 변경 신청은 접수대에서 합니다.")
                b = self.store.add_document("신규", f"{second} 일정 안내는 내일 오전부터 게시합니다.")
                query = f"{second.lower()}의 일정 변경 신청"
                self.assertEqual(self.store.search(query, 1)[0]["id"], b["id"])
                hits = self.store.search(query, document_ids=[a["id"]])
                self.assertEqual([h["id"] for h in hits], [a["id"]])

    def test_ordered_phrase_survives_candidate_cutoff(self):
        for n in range(20):
            self.store.add_document(str(n), f"2027-01-02 공지 {n}")
        wanted = self.store.add_document("표", "2027-02-01 " + "난이도 " * 20)
        self.assertEqual(self.store.search("2027-02-01", 1)[0]["id"], wanted["id"])

    def test_whitespace_and_wrapper_copies_do_not_hide_different_amounts(self):
        paragraph = "강연이 끝나면 기념품 수령 장소로 이동합니다. 등록 참가자의 식대는 6000원입니다."
        self.store.add_document("안내", paragraph)
        self.store.add_document("인쇄", paragraph.replace(" ", "\n"))
        self.store.add_document("복사본", "[사본] " + paragraph)
        self.store.add_document("정정", paragraph.replace("6000", "7000"))
        hits = self.store.search("참가자 식대")
        self.assertEqual([h["ordinal"] for h in hits], [1, 2])
        self.assertTrue(any("6000" in h["excerpt"] for h in hits))
        self.assertTrue(any("7000" in h["excerpt"] for h in hits))

    def test_similar_passages_prefer_a_second_source(self):
        self.store.add_document("페이지", "안내 " + "가" * 432 + "안내 " + "나" * 432)
        self.store.add_document("다른 페이지", "안내 " + "다" * 432)
        hits = self.store.search("안내")
        self.assertEqual(len(hits), 3)
        self.assertEqual(len({item["id"] for item in hits[:2]}), 2)

    def test_semantic_margin_computed_within_scope_and_short_greetings_ignored(self):
        self.store.embed = Vectors()
        self.store.add_document("인사", "0.89 안녕")
        self.store.add_document("제외", "0.98 강좌 시작 기준 시각")
        best = self.store.add_document("후보", "0.79 강의 개설 예정 일자")
        ids = [best["id"]]
        for i in range(7):
            ids.append(self.store.add_document(str(i), f"0.68 공연 좌석 배치도 {i}")["id"])
        self.assertEqual([r["name"] for r in self.store.search("registration")], ["제외"])
        self.assertEqual([r["name"] for r in self.store.search("registration", document_ids=ids)], ["후보"])
        self.assertEqual(self.store.search("registration", document_ids=ids[1:]), [])
        self.assertEqual(self.store.search("registration", document_ids=ids[:1]), [])

    def test_invalid_stored_vectors_do_not_break_keyword_results(self):
        self.store.embed = Vectors()
        for n, value in enumerate((b"oops", None, np.array([float("inf"), 1], dtype=np.float32).tobytes())):
            item = self.store.add_document(str(n), f"0.95 폐관 시간 변경 {n}")
            with self.store._db(write=True) as db:
                db.execute("UPDATE chunks SET vector=? WHERE doc_id=?", (value, item["id"]))
        self.assertEqual(self.store.search("opening hours"), [])
        self.assertEqual(len(self.store.search("폐관")), 3)
