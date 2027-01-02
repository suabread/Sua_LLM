"""Small synthetic long-chat retrieval check, without model or database access."""

from local_ai.history import select_history


FACTS = (
    "은하수팀 전시 장소는 솔빛관이야.",
    "해오름팀 전시 장소는 단풍홀이야.",
    "은하수팀 전시 예산은 120만 원으로 확정했어.",
    "산책 동아리 참가 정원은 40명이야.",
    "산책 동아리 정원은 36명으로 정정해 줘.",
    "산들 학교 공연 신청일은 8월 23일로 정했어.",
    "오름 학교 공연 신청일은 9월 7일로 정했어.",
    "제품 XT-11은 포장 수량 240개야.",
    "제품 XT-110은 포장 수량 300개야.",
    "The Riverstone project deadline is October 10.",
    "The Riverstone deadline moved to October 18.",
    "The Lakeside project deadline is October 27.",
    "구름 축제에 1,250명 입장하면 출구는 3개 필요해.",
    "구름 축제에 1,500명 입장하면 출구는 4개 필요해.",
    "모형 v2.1.3의 색상은 연두색이야.",
    "모형 v2.1.30의 색상은 주황색이야.",
)
CASES = (
    ("은하수팀 전시 위치가 어디였지?", 0),
    ("해오름팀 전시 장소 알려 줘.", 1),
    ("은하수팀 전시 예산은 얼마였지?", 2),
    ("산책 동아리 참가 정원이 몇 명이었지?", 4),
    ("산들 학교 공연 신청일 알려줘.", 5),
    ("오름 학교 공연 신청일이 언제였지?", 6),
    ("XT-11 포장 수량", 7),
    ("ＸＴ-１１０의 수량은?", 8),
    ("What is the Riverstone project deadline?", 10),
    ("What is the Lakeside deadline?", 11),
    ("구름 축제 1250명일 때 출구는 몇 개?", 12),
    ("구름 축제 1,500명일 때 출구는 몇 개?", 13),
    ("모형 v2.1.3 색상은?", 14),
    ("모형 v2.1.30 색상은?", 15),
)
UNRELATED = (
    "하늘팀 전시 장소는 어디야?", "해오름팀 예산은 얼마야?", "XT-1의 수량은?",
    "나래 학교 공연 신청일은?", "What was the Redwood project deadline?",
    "모형 v2.1.4 색상은?", "방금 뭐라고 했지?", "내일 아침의 날씨를 알려 줘.",
)


def evaluate():
    history = []
    for text in (*FACTS, *["오늘의 추천 메뉴를 알려 줘."] * 10):
        history.extend([dict(role="user", content=text),
                        dict(role="assistant", content="예시 답변", model_tag="local:fast")])
    matches = abstained = 0
    for query, expected in CASES:
        found = select_history(query, history)
        if found and found[0]["index"] == expected * 2:
            matches += 1
        else:
            print("Miss", query, [x["index"] // 2 for x in found])
    for query in UNRELATED:
        found = select_history(query, history)
        if not found:
            abstained += 1
        else:
            print("Unexpected match", query, [x["index"] // 2 for x in found])
    print(f"First match {matches}/{len(CASES)}, no match for unrelated questions {abstained}/{len(UNRELATED)}")


if __name__ == "__main__":
    evaluate()
