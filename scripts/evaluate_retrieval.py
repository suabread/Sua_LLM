"""Check retrieval on a fixed synthetic library. No user database or network."""

from argparse import ArgumentParser
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

from local_ai.store import Store


LIBRARY = {
    "물류 이관": "서부 물류창고의 화물 입출고 시스템은 2026-03-12부터 새 주소로 이전합니다.",
    "창고 보수": "서부 물류 창고 이전 날짜는 2026-12-03입니다. 화물은 그대로 둡니다.",
    "장비 A": "교체 모델 AZ-421B의 전원은 15V, 소비 전력은 60W입니다.",
    "장비 B": "AZ-421은 구형 모델입니다. 전원 어댑터는 12V로 작동합니다.",
    "장비 C": "AZ-421B 전원 단자와 AZ-42 배터리의 호환성을 시험합니다.",
    "전원 어댑터": "실험 장비의 전원 어댑터 규격표와 교체 안내는 별첨을 확인하세요.",
    "개관 공지": "도서관은 평일 오전 아홉 시부터 오후 여덟 시까지 운영합니다.",
    "예약 규칙": "회의실 사용 신청은 이용일 사흘 전까지 시설관리팀에 제출하세요.",
    "간식 지원": "야근 식비는 밤 아홉 시부터 인당 만 이천 원까지 지원합니다.",
    "체육관": "Lost keys and wallets can be collected at the front desk in the gym.",
    "구매 내역": "나래 사업부 공기청정기 필터 교체 주기는 여섯 달이며 재고가 부족합니다.",
    "필터 교체 주기": "고객센터 통화 대기음 변경 작업을 연기했습니다.",
    "운영 계획": "나래 사업부 복합기 토너 교체 주기를 분기에서 월 단위로 바꿨습니다.",
    "항공 화물": "하늘길 운송 예약 시 포장 규정에 따라 짐의 무게를 재야 합니다.",
    "안전교육": "화재경보기가 울리면 비상계단을 이용해 운동장에 집결하세요.",
    "교통편": "여수역에서 출발하는 무료 순환버스는 홀수 시 정각에 정문에 도착합니다.",
    "빗길": "비 오는 날에는 우산과 미끄럼 방지 신발을 챙기세요.",
    "주차 할인": "지하주차장 정기권 구매자는 자동차 등록증을 지참하면 10퍼센트를 할인받습니다.",
    "방문객": "지하 주차장 방문 차량은 두 시간만 무료이며 추가 요금은 정산기에서 결제합니다.",
    "정기권 구매": "대중교통 정기권 구매 내역은 매달 초 이메일로 전달됩니다.",
    "버전 공지": "모바일 앱 2.1.7 버전에는 사진 업로드 오류 수정이 포함됩니다.",
    "변경 기록": "모바일 앱 2.7.1 버전에는 자동 로그아웃 오류 수정이 포함됩니다.",
    "수강 안내": "방과후 수영강습의 수강료 환불은 개강 이틀 전까지만 가능합니다.",
    "강의 일정": "수영 강습 수강료 안내와 수강 신청 날짜는 추후 공지합니다.",
    "분실물": "가방에 부착하는 이름표는 사무실에서 구입할 수 있습니다.",
    "테라스": "도심 양봉장 견학 신청은 월말에 마감합니다.",
    "해오름 공지": "해오름 전시회는 시청 시민홀에서 진행됩니다. 사진 촬영은 입구에서만 허용됩니다.",
    "해오름 사본": "해오름 전시회는 시청 시민홀에서 진행됩니다.\n사진 촬영은 입구에서만 허용됩니다.",
    "해오름 안내": "해오름 전시회 관람료는 성인 오천 원, 학생은 무료입니다.",
}

CASES = (
    ("2026-03-12 화물 이전 안내", "물류 이관"),
    ("2026-12-03에 서부 물류창고는?", "창고 보수"),
    ("AZ-421 전원은 몇 볼트인가요?", "장비 B"),
    ("AZ-421B 소비 전력을 알려 줘", "장비 A"),
    ("모바일 앱 2.7.1에서 어떤 오류가 수정됐나요?", "변경 기록"),
    ("2.1.7의 오류 수정 내용", "버전 공지"),
    ("공기 청정기의 필터 교체 주기는?", "구매 내역"),
    ("지하 주차장 정기권 구매 할인 혜택", "주차 할인"),
    ("수영 강습 수강료 환불 조건", "수강 안내"),
    ("화재 경보가 울리면 집결 장소가 어디인가요?", "안전교육"),
    ("여수역 무료순환버스 도착 시간", "교통편"),
    ("회의실 사용신청 기한", "예약 규칙"),
    ("책을 빌리려면 몇 시까지 가야 해?", "개관 공지"),
    ("비가 내리는 날 무엇을 준비하면 좋을까?", "빗길"),
    ("체육관에서 잃어버린 지갑을 찾으려면?", "체육관"),
    ("What are the library opening hours?", "개관 공지"),
    ("분실물 보관소에서 열쇠를 어디서 찾아?", "체육관"),
    ("How much is the allowance for dinner when working late?", "간식 지원"),
    ("해오름 전시회 관람료", "해오름 안내"),
    ("해오름 전시회 사진 촬영 장소", "해오름 공지"),
)


def evaluate(root, embed, runs):
    store = Store(root / "examples.sqlite", embed)
    for name, content in LIBRARY.items():
        store.add_document(name, content)
    times = []
    results = []
    for i in range(runs):
        for question, wanted in CASES:
            start = perf_counter()
            found = store.search(question)
            times.append((perf_counter() - start) * 1000)
            if not i:
                names = [item["name"] for item in found]
                if wanted == "해오름 공지" and "해오름 사본" in names:
                    names[names.index("해오름 사본")] = wanted
                results.append(names.index(wanted) + 1 if wanted in names else 0)
                if results[-1] != 1:
                    print(f"  {question} → {names} (expected {wanted})")
    print(f"top-1={results.count(1)}/{len(CASES)}  top-4={sum(bool(r) for r in results)}/{len(CASES)}"
          f"  median={median(times):.2f} ms")


def scan(root, runs):
    """Isolate SQLite/vector scan cost using synthetic 384-dimensional vectors."""
    class Vectors:
        name = "synthetic-384"
        rng = np.random.default_rng(42)

        def encode(self, texts, *, query=False):
            matrix = self.rng.standard_normal((len(texts), 384), dtype=np.float32)
            if query or texts[0].startswith("target"):
                matrix[0] = 0
                matrix[0, 0] = 1
            return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)

    store = Store(root / "scan.sqlite", Vectors())
    for index in range(32):
        prefix = str(index) if index else "target"
        store.add_document(prefix, prefix + "x" * 65000)
    times = []
    for _ in range(10 * runs):
        start = perf_counter()
        hits = store.search("example")
        times.append((perf_counter() - start) * 1000)
        assert hits[0]["name"] == "target"
    print(f"chunks={sum(d['chunks'] for d in store.documents())}  scan median={median(times):.2f} ms")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--e5", action="store_true", help="Use the installed local embedding model")
    parser.add_argument("--scan", action="store_true", help="Also measure synthetic vector scanning")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    embed = None
    if args.e5:
        from local_ai.embedding import Embedder
        embed = Embedder(Path(__file__).resolve().parents[1] / "runtime" / "embedding")
    with TemporaryDirectory() as directory:
        evaluate(Path(directory), embed, args.runs)
        if args.scan:
            scan(Path(directory), args.runs)
