"""Extract one optional memory from a single, direct Korean user message."""

import re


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
