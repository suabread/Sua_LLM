"""Select verbatim user excerpts from older turns of one local conversation."""

from collections import Counter
from math import log
import re
import unicodedata


_RECENT = 20
_WIDTH = 500
_PARTICLE = re.compile(
    r"(?<=..)(?:에서는|으로는|으로|에서|에게|부터|까지|이랑|하고|인가요|이었지|였지|입니다|이야|"
    r"은|는|이|가|을|를|에|의|로|과|와|도|만|랑|야)$"
)
_STOP = set("""
내가 나는 우리 저는 처음 아까 예전 이전 지난 전에 이번 다음 지금 최근 마지막 그때 당시 나중 예전에
얘기 대화 질문 답변 내용 관련 대한 대해 대해서 했던 말한 정한 알려준 말했던 이야기 기억 기억해
다시 알려 알려줘 알려주세요 보여줘 찾아줘 부탁해 정리해 해줘 주세요 어떤 얼마 얼마나 무엇 뭐야
뭐지 뭐였지 뭔가요 어디 어디야 어디였지 언제 언제야 언제였지 몇이었지 어떻게 어떻게든 필요 있을까
뭐라고 했지 했어 있었지 아니 최종 변경 정정 확정 수정 바뀐 기준 조건 몇이고
the an or on of my our in me it is be at from have with as and for to was were has this that these those
did do does what where when which how many much can you could will would please tell give show find remind
earlier again previous first now new old last about remember said we agreed final changed updated
""".split())
# These terms help distinguish facts about a named subject but do not, on their
# own, justify pulling in a different event, project or product.
_FIELDS = set("""
날짜 시간 장소 기간 마감 가격 비용 예산 금액 인원 정원 수량 버전 코드 번호 이름 신청일 마감일 배포일 출시일
""".split())
_GENERAL = _FIELDS | set("""
프로젝트 행사 모임 회의 일정 계획 시작 제품 상품 모델 방법 자료 작업 파일 문서 회의록 준비 예약 주문
학교 수업 동아리 전시 공연 신청 참가 건물 회사 사업 연습 공지 콘서트 축제
project event meeting schedule model product file plan
""".split())
_ALIAS = {"위치": "장소", "인원수": "인원", "시각": "시간", "정원수": "정원", "deadline": "마감일",
          "date": "날짜", "time": "시간", "place": "장소", "location": "장소", "cost": "비용",
          "price": "가격", "budget": "예산", "quantity": "수량", "capacity": "정원",
          "version": "버전", "code": "코드", "number": "번호", "name": "이름"}
_TOKEN = re.compile(r"[가-힣]+|[a-z0-9]+(?:[./:_-][a-z0-9]+)*")
_WORD_PART = re.compile(r"[\w./:,．／：，＿－-]")
_UPDATE = re.compile(
    r"정정|변경|바꿨|바꾸|바뀌|바뀐|수정|아니라|대신|최종|취소|확정|"
    r"\b(?:actually|changed|corrected|instead|updated|revised|rescheduled|moved|cancelled)\b"
)
_ASK = re.compile(r"[?？]$|(?:알려|찾아|보여)\s*(?:줘|주세요)[.!]?$")
_INCOMPLETE = ("[응답 실패]", "[응답 중지]", "[답변 길이 제한")


def _terms(text):
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", unicodedata.normalize("NFKC", text).casefold())
    words = set()
    for token in _TOKEN.findall(text):
        term = _PARTICLE.sub("", token)
        if token not in _STOP and term not in _STOP and (len(term) > 1 or term.isdigit()):
            words.add(_ALIAS.get(term, term))
    return words


def completed_pair(user: dict, answer: dict) -> bool:
    """Accept a complete local exchange for both manual and automatic recall."""
    if user["role"] != "user" or answer["role"] != "assistant":
        return False
    # Untagged local chats predate the optional API providers.
    for message in (user, answer):
        if (tag := message.get("model_tag")) and not tag.startswith("local:"):
            return False
    reply = answer["content"].strip()
    return (bool(reply) and bool(user["content"].strip()) and not user["content"].lstrip().startswith("[작업]")
            and not reply.startswith("[작업 결과]") and not any(mark in reply for mark in _INCOMPLETE))


def _windows(text):
    # Normalize only for matching. Offsets into normalized text can point into
    # the wrong word in the original, e.g. decomposed Hangul.
    for start in range(0, len(text), _WIDTH - 100):
        end = min(start + _WIDTH, len(text))
        left, right = max(0, end - _WIDTH), end
        # Don't let a cut through XT-1200 create a match for XT-120.
        # Overlapping windows can still find the complete identifier.
        if left and _WORD_PART.match(text[left - 1]):
            while left < right and _WORD_PART.match(text[left]):
                left += 1
        if end < len(text) and _WORD_PART.match(text[end]):
            while left < right and _WORD_PART.match(text[right - 1]):
                right -= 1
        if left < right:
            yield text[left:right]
        if end == len(text):
            break


def _is_update(text):
    return bool(_UPDATE.search(text.casefold())) and not _ASK.search(text.rstrip())


def _scope(text, words, previous, anchors):
    subject, fields = words & anchors, words & _FIELDS
    if previous & fields and _is_update(text):
        if not subject:
            first = _TOKEN.match(text.strip().casefold())
            if first and _terms(first[0]) & fields & previous:
                subject = previous & anchors
        if subject and subject == previous & anchors:
            # Remember which fields can be corrected next, without claiming
            # that this excerpt answers all of them.
            fields |= previous & _FIELDS
    return subject | fields


def _candidates(history, terms, fields, anchors, codes):
    # Resolve successive corrections in chronological order. A skipped turn
    # (including a failed or external answer) always breaks the chain.
    previous, next_index = set(), -1
    for index in range(len(history) - 1):
        user, answer = history[index], history[index + 1]
        if not completed_pair(user, answer):
            continue
        best, scope = None, set()
        for text in _windows(user["content"]):
            words = _terms(text)
            match = terms & words
            if fields and anchors and len(user["content"]) <= _WIDTH:
                scope = _scope(text, words, previous if index == next_index else set(), anchors)
                match |= scope & anchors
            if not match or (anchors and not match & anchors) or (codes and not match & codes):
                continue
            if not anchors and len(match & _GENERAL) < 2:
                continue
            if fields and words & _FIELDS and not match & fields:
                continue
            if best is None or len(match) > len(best[0]):
                best = match, text
        previous = scope or (best[0] if best else set())
        next_index = index + 2
        if best is not None:
            yield index, *best


def select_history(question: str, history: list[dict]) -> list[dict]:
    """Rank at most three older user messages. The last 20 are already in the prompt."""
    boundary = len(history) - _RECENT
    if boundary < 2:
        return []
    terms = _terms(question)
    fields = terms & _FIELDS
    anchors = {word for word in terms - _GENERAL if not word.isdigit()}
    codes = {word for word in anchors if re.search(r"[0-9]", word)}
    if not anchors and len(terms & _GENERAL) < 2:
        return []

    frequency = Counter()
    hits = {}
    superseded = {}
    for index, match, text in reversed(list(_candidates(history, terms, fields, anchors, codes))):
        subjects = match & (codes or anchors) or match & (_GENERAL - fields) or match & _GENERAL
        # A revised capacity leaves the venue in the original turn useful.
        # Count only fields not already replaced, even by a recent correction.
        if subjects <= superseded.keys():
            replaced = set.intersection(*(superseded[s] for s in subjects))
            if (match & fields or fields) <= replaced:
                continue
            match -= replaced
        revised = _is_update(text)
        if revised and (not fields or fields & match):
            for subject in subjects:
                superseded.setdefault(subject, set()).update(fields & match)
        if index + 1 >= boundary:
            continue
        key = frozenset(match)
        if key not in hits:
            frequency.update(match)
        elif not _ASK.search(hits[key][1].rstrip()) or _ASK.search(text.rstrip()):
            continue
        hits[key] = index, text, revised

    weight = {word: (1 + log(len(hits) / count)) * (0.4 if word in _GENERAL else 1)
              for word, count in frequency.items()}
    ranked = [(sum(weight[t] for t in sorted(match)) + 0.5 * revised, index, match, text)
              for match, (index, text, revised) in hits.items()]
    max_score = max((row[0] for row in ranked), default=0)
    result, covered = [], set()
    for score, index, match, text in sorted(ranked, reverse=True):
        if score < max_score * 0.45 or not match - covered:
            continue
        result.append(dict(index=index, excerpt=text))
        covered.update(match)
        if len(result) == 3:
            break
    return result
