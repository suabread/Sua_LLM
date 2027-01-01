"""Rank saved facts locally without modifying the underlying records."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import unicodedata

from local_ai.memory import candidate, select_memories
from local_ai.store import Store


class MemoryRecallTest(unittest.TestCase):
    def setUp(self):
        self.db = Store(Path(self.enterContext(TemporaryDirectory())) / "recall.db")

    def selected(self, question):
        return select_memories(question, self.db.memories())

    def test_known_slots_and_selective_interests(self):
        name = self.db.add_memory(candidate("내 별명은 물빛이야.")[0])
        color = self.db.add_memory(candidate("내가 좋아하는 색은 보라색이야.")[0])
        jazz = self.db.add_memory(candidate("나는 재즈를 좋아해.")[0])
        tea = self.db.add_memory(candidate("나는 녹차를 좋아해.")[0])
        self.assertEqual(self.selected("내 닉네임이 뭐야?"), [name])
        self.assertCountEqual(self.selected("내 별명이랑 좋아하는 색을 알려줘."), [name, color])
        self.assertEqual(self.selected("내가 좋아하는 음악은?"), [jazz])
        self.assertEqual(self.selected("내가 좋아하는 음료는 뭐더라?"), [tea])
        self.assertCountEqual(self.selected("내가 뭘 좋아해?"), [color, jazz, tea])
        self.assertEqual(self.selected("오늘 해 뜨는 시각은?"), [])

    def test_preference_persists_without_sending_unrelated_facts(self):
        preference = self.db.add_memory(candidate("앞으로 답변은 두 줄로 요약해 줘. 기억해 줘.")[0])
        self.db.add_memory("내 별명은 물빛이다.")
        self.db.add_memory("나는 고양이를 좋아한다.")
        self.assertEqual(self.selected("피보나치 수열을 알려줘."), [preference])
        self.db.delete_memory(preference["id"])
        self.assertEqual(self.selected("피보나치 수열을 알려줘."), [])

    def test_specific_subject_beats_generic_request_for_preferences(self):
        jazz = self.db.add_memory("나는 재즈를 좋아한다.")
        for topic in "운동 산책 초콜릿 녹차 차 커피 수학 사과 피자 수영 파이썬 고양이".split():
            self.db.add_memory(f"좋아하는 취미나 취향은 {topic}.")
        self.assertEqual(self.selected("내 취향에 맞는 음악 추천해 줘."), [jazz])
        self.assertEqual(self.selected("내 기억을 참고해서 음악만 추천해 줘."), [jazz])
        self.assertEqual(self.selected("내가 좋아하는 게임은?"), [])
        self.assertEqual(len(self.selected("내가 좋아하는 게 뭐였지?")), 12)

    def test_rare_identifier_wins_over_frequent_terms_without_reordering_store(self):
        old = self.db.add_memory("산책 프로젝트 XB-42의 집합 장소는 단풍홀이다.")
        others = [self.db.add_memory(f"산책 프로젝트 XB-{i}의 장소는 다리 입구다.") for i in range(40)]
        rows = self.db.memories()
        self.assertEqual(select_memories("산책 프로젝트 ｘｂ-４２ 장소가 어디야?", rows), [old])
        self.assertEqual(select_memories("산책 프로젝트 알려줘.", rows), others[::-1][:12])
        self.assertEqual(rows, self.db.memories())

    def test_full_store_keeps_preference_and_relevant_old_fact_after_reopen(self):
        style = self.db.add_memory("존댓말 선호")
        old = self.db.add_memory("강의에서 쓰는 언어는 파이썬이다.")
        for i in range(126):
            self.db.add_memory(f"회의실 {i}번")
        self.db = Store(self.db.path)
        with self.assertRaisesRegex(ValueError, "128개"):
            self.db.add_memory("초과")
        self.assertEqual(self.selected("PYTHON 강의 일정"), [old, style])
        selected = self.selected("회의실 번호 알려 줘")
        self.assertEqual(len(selected), 12)
        self.assertIn(style, selected)
        self.assertNotIn(old, selected)
        self.assertEqual(len(self.selected("저장한 기억 보여줘")), 12)
        self.db.delete_memory(old["id"])
        updated = self.db.add_memory("강의에서 쓰는 언어는 자바이다.")
        self.assertEqual(self.selected(unicodedata.normalize("NFD", "자바 강의")), [updated, style])
        self.assertEqual(self.selected("파이썬"), [style])
