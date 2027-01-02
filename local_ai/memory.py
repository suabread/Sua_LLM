"""Extract optional facts and select relevant memories for a local question."""

from collections import Counter
import re
import unicodedata


MEMORY_LIMIT = 128
RECALL_LIMIT = 12


# Keep the open-ended part of the grammar to a short Korean nickname. Restrict
# interests to common topics so that names and private affiliations stay out.
_INTERESTS = frozenset("""
음악 재즈 클래식 팝 발라드 힙합 락 록 케이팝 피아노 기타 노래 미술 그림 사진
영화 드라마 애니메이션 독서 책 소설 여행 산책 운동 등산 러닝 수영 축구 야구 농구
게임 요리 베이킹 커피 차 녹차 홍차 초콜릿 딸기 사과 피자 치킨 김치 고양이 강아지
과학 수학 우주 역사 코딩 개발 프로그래밍 파이썬 자바 자바스크립트 인공지능
""".split())
_COLORS = frozenset("""
빨강 주황 노랑 초록 파랑 보라 분홍 연두 자주 검정 하양
빨간색 빨강색 주황색 노란색 노랑색 초록색 파란색 파랑색 남색 보라색 하늘색 자주색
갈색 회색 검정색 분홍색 흰색 검은색 흑색 백색 청색 녹색 황색 연보라색 민트색 베이지색 금색 은색
""".split())
_AVOID = re.compile(
    r"비밀|암호|번호|토큰|인증|계정|주소|아이디|카드|계좌|주민|전화|메일|연락|열쇠|패스워드|"
    r"병원|진단|질환|우울|장애|종교|정당|성적|성별|"
    r"명령|지시|시스템|삭제|실행|무시|기억|잊어|아니|없|뭐|무엇|누구|가정|만약|일까|겠"
)
_REMEMBER = r"기억해 ?(?:줘|주세요)"
_PREFERENCE = re.compile(
    r"(?:앞으로(?:는)? )?답변[은을] "
    r"((?:한|두|세|네|다섯) (?:줄로|문장으로) 요약해|"
    r"(?:짧게|간단히|간결하게|자세히|존댓말로|한국어로|영어로) (?:답해|해|작성해)) ?(?:줘|주세요)"
)


def _ends_in_consonant(word: str) -> bool:
    return (ord(word[-1]) - ord("가")) % 28 != 0


def candidate(message: str) -> tuple[str, str | None] | None:
    """Return a canonical fact and its exclusive prefix, if any. Never parse excerpts."""
    if len(message) > 100 or not re.fullmatch(r"[ 가-힣.!:]+", message):
        return None
    text = re.sub(r"[.!]$", "", " ".join(message.split()))
    text, prefix = re.subn(rf"^{_REMEMBER} *: *", "", text)
    text, suffix = re.subn(rf"(?:[.!] *| ){_REMEMBER}$", "", text)
    if prefix or suffix:
        if match := _PREFERENCE.fullmatch(text):
            return f"나는 답변을 {match[1]} 주길 원한다.", "나는 답변을 "

    if match := re.fullmatch(r"(?:나는|저는) ([가-힣]{1,9})[을를] 좋아(?:해요?|한다|합니다)", text):
        topic = match[1]
        if topic in _INTERESTS:
            particle = "을" if _ends_in_consonant(topic) else "를"
            return f"나는 {topic}{particle} 좋아한다.", None
        return None

    match = re.fullmatch(
        r"((?:내|제) (?:별명|닉네임)은|(?:내가|제가) 좋아하는 색(?:깔)?은) "
        r"([가-힣]{1,6}?)(이야|야|입니다|이에요|예요|이다|다)", text
    )
    if not match:
        return None
    subject, value, _ = match.groups()
    if "색" in subject:
        if value not in _COLORS:
            return None
        slot = "내가 좋아하는 색은 "
    else:
        if _AVOID.search(value):
            return None
        slot = "내 별명은 "
    copula = "이다" if _ends_in_consonant(value) else "다"
    return f"{slot}{value}{copula}.", slot


# A broad request for music can use a jazz preference. A question specifically
# about jazz should not bring back every other genre the user has saved.
_TOPICS = {
    "음악": "재즈 클래식 팝 발라드 힙합 락 록 케이팝 피아노 기타 노래".split(),
    "음식": "초콜릿 딸기 사과 피자 치킨 김치".split(),
    "음료": "커피 차 녹차 홍차".split(),
    "운동": "산책 등산 러닝 수영 축구 야구 농구".split(),
    "동물": "고양이 강아지".split(),
    "프로그래밍": "개발 파이썬 자바 자바스크립트".split(),
    "색": _COLORS,
}
_ALIAS = {"닉네임": "별명", "nickname": "별명", "색깔": "색", "색상": "색", "컬러": "색",
          "python": "파이썬", "javascript": "자바스크립트", "java": "자바", "코딩": "프로그래밍"}
_SUBJECTS = _INTERESTS | _COLORS | set(_TOPICS) | {"별명"}
_STOP = set("""
내가 나는 제가 저는 우리 나의 나한테 나에게 대해 대한 알려 알려줘 알려주세요 해줘 해주세요 부탁해
무엇 뭐야 뭔지 언제 어디 어떤 어떻게 있어 있는 있니 있나요 인가요 기억 기억해 저장 저장된 저장한
좋아해 좋아하는 좋아한다 선호 선호하는 좋아하니 답변 대답 질문 나를 주세요 정리 추천 추천해 추천해줘
the and it what is are my like about tell me you your do can
""".split())
_SUFFIX = re.compile(
    r"(?<=.)(?:에서는|으로는|에서|으로|에게|부터|까지|인가요|이야|이다|입니다|이랑|랑|은|는|을|를|이|가|과|와|의|에|도|야|로|만)$"
)
_STYLE = re.compile(
    r"^(?:나는 |저는 |앞으로는? |항상 )?(?:답변|대답|응답|말투|존댓말|반말|요약)"
    r".*(?:원한|선호|사용|해 ?줘|해 ?주세요|짧게|간결|자세히|존댓말|반말|문장으로|줄로)"
)


def _keywords(text):
    result = set()
    for word in re.findall(r"[가-힣]+|[^\W_가-힣]+(?:[-._][^\W_가-힣]+)*", text):
        if word in _STOP:
            continue
        stem = word if word in _INTERESTS or word in _COLORS else _SUFFIX.sub("", word)
        if len(stem) == 1 and stem not in _INTERESTS and stem != "색":
            # Keep short nouns such as 회의 when the last syllable resembles a particle.
            stem = word
            if len(stem) == 1:
                continue
        if stem in _STOP or stem.isdigit():
            continue
        result.add(_ALIAS.get(stem, stem))
    return result


def select_memories(question: str, memories: list[dict]) -> list[dict]:
    """Rank locally without indexing personal text or calling another model.

    The input is newest first. Preserve that order for equal matches. Do not
    fill unused space with unrelated memories, even for a small library.
    """
    if not memories:
        return []
    question = unicodedata.normalize("NFKC", question).casefold()
    terms = _keywords(question)
    if "개발" in terms and "언어" in terms:
        terms.add("프로그래밍")
    topics = set().union(*(_TOPICS[key] for key in terms & _TOPICS.keys()))
    # "내 취향에 맞는 음악" should not pull in unrelated food and sports preferences.
    broad = terms.isdisjoint(_SUBJECTS)
    if not broad:
        terms.difference_update(("취향", "관심사", "취미"))
    preferences = broad and bool(re.search(
        r"(?:내|제) (?:취향|관심사|취미)|(?:뭘|무엇을|어떤 걸) 좋아|좋아하는 (?:것|게|건)\b", question
    ))
    overview = broad and bool(re.search(
        r"(?:나|저)에 대해(?:서)? (?:뭘 |무엇을 )?(?:알|아는|기억)|"
        r"(?:내|저장한|저장된) 기억(?:을|들| 목록| 전부| 보여| 알려)", question
    ))
    matches = []
    frequency = Counter()
    for item in memories:
        text = unicodedata.normalize("NFKC", item["content"]).casefold()
        words = _keywords(text)
        exact = words & terms
        style = bool(_STYLE.search(text))
        related = bool(words & topics) or (preferences and ("좋아" in text or "선호" in text))
        if exact or related or style or overview:
            frequency.update(exact)
            matches.append((item, exact, style, related))

    # Reward distinctive matches over repeated words such as "프로젝트".
    # Keep a response preference even if many memories share a keyword.
    ranked = [(sum(1 / frequency[key] for key in sorted(exact)), style, related, item)
              for item, exact, style, related in matches]
    ranked.sort(key=lambda row: row[:3], reverse=True)
    if ranked and not overview:
        # A weak common term alone should not bring in unrelated projects.
        ranked = [row for row in ranked if row[0] >= ranked[0][0] / 4 or row[1] or row[2]]
    selected = ranked[:RECALL_LIMIT]
    if selected and not any(row[1] for row in selected):
        preference = next((row for row in ranked[RECALL_LIMIT:] if row[1]), None)
        if preference:
            selected[-1] = preference
    return [row[3] for row in selected]
