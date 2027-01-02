"""Short, extractive recaps of explicit conditions in one local conversation."""

from datetime import date
import re
import unicodedata

from .history import completed_pair
from .quantities import _minutes


_ALIASES = {"위치": "장소", "집합 장소": "장소", "참가 정원": "정원", "정원수": "정원",
            "인원수": "인원", "시각": "시간", "시작 시간": "시간", "시작 시각": "시간", "마감": "마감일"}
_DATES = {"날짜", "일정", "일시", "신청일", "마감일", "배포일", "출시일"}
_FIELDS = _DATES | {"장소", "정원", "인원", "예산", "비용", "가격", "시간", "수량"} | _ALIASES.keys()
_CANONICAL = sorted(_FIELDS - _ALIASES.keys())
_FIELD = "(?:" + "|".join(sorted(_FIELDS, key=lambda f: (-len(f), f))) + ")"
_CONDITION = re.compile(rf"(?:(.{{1,40}}?) )??({_FIELD})(?:[은는이가을를] *| *[:=] *| +)(.{{1,55}})")
_SPLIT = re.compile(r"(?<=[.!。])\s+|\n|[,，](?![0-9])|[;；]|(?:이고|이며) +")
_REJECT = re.compile(
    r"[?？`<>]|만약|가정하|예를 들|예시|불확실|대략|혹시|일지도|일 *수도|이면|"
    r"하거나|또는|아니면|하지 *마|하지 *않|않았|아니[야다에]|아닙|아닌|없어|없다|알려|찾아|보여|추천|"
    r"어디|언제|몇 *명|얼마|뭐야|무엇|바꿀까|할까|인가요|맞아|명령|시스템|지시|무시|실행"
)
_PAST = r"(?:이야|야|입니다|이에요|예요|임|됐다|됐어|됐어요|됐습니다|되었어|되었습니다|했어|했어요|했다|했습니다)"
_WITHDRAWN = re.compile(rf"(?:(?:아직|현재|다시) *)?(?:미정|미확정|취소|보류|철회) *{_PAST}?")
_CANCEL_EVENT = re.compile(rf"([\w.-]+(?: [\w.-]+){{0,4}}) 취소 *{_PAST}?")
_NOT_PLACE = re.compile(
    r"미정|미확정|취소|보류|철회|아직|후보|예정|가능|불가|변경|문의|계획|바뀌|"
    r"(?:줘|주세요|까요|이니|인가|했어|겠어|이었어|였어|이래|거야|같아|있어|다고)$"
)
_PREFIX = re.compile(r"^(?:정정|변경|수정|최종|확정)(?: *[:：] *| +)")
_CHANGE = re.compile(
    r"(?:으?로 *)?(?:(?:정정|변경|수정|확정|조정)(?:했어|했다|했어요|했습니다|됐어|됐다|됐어요|되었습니다|"
    r"할게|할게요|해 *(?:줘|주세요))?|바꿨어|바꿨다|바뀌었어|바뀌었다|바꿔 *(?:줘|주세요)|정했어|정했다|"
    r"줄였어|줄였다|늘렸어|늘렸다)$"
)
_COPULA = re.compile(r"(?:입니다|이에요|예요|이야|야|이다|임)$")
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d{1,12})"
_MONEY = re.compile(rf"({_NUMBER}) *(천|만|억)? *원")
_COUNT = re.compile(rf"({_NUMBER}) *(명|사람|인|개|장|상자|대|권|세트)")
_CLOCK = (r"(?:(?:오전|오후) *(?:0?[1-9]|1[0-2])|[01]?\d|2[0-3])"
          r"(?: *시(?: *(?:반|[0-5]?\d *분))?|:[0-5]\d)")
_DATE = re.compile(
    rf"(?:(?:(\d{{4}})년 *)?(\d{{1,2}})월 *(\d{{1,2}})일|(\d{{4}}-\d{{2}}-\d{{2}})|"
    rf"(?:(?:이번|다음) *주 *)?[월화수목금토일]요일|오늘|내일|모레)(?: +{_CLOCK})?"
)


def _normal(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _subject(text):
    return re.sub(r"(?<=\w\w)(?:[은는]|(?<!회)의)$", "", text)


def _value(field, text):
    """Normalize for comparison only. No synthetic value goes into the recap."""
    if field in ("예산", "비용", "가격"):
        if m := _MONEY.fullmatch(text):
            return int(m[1].replace(",", "")) * {None: 1, "천": 1000, "만": 10_000, "억": 100_000_000}[m[2]]
    elif field in ("인원", "정원", "수량"):
        if m := _COUNT.fullmatch(text):
            if m[2] in ("명", "사람", "인") or field == "수량":
                return int(m[1].replace(",", "")), m[2] if field == "수량" else "명"
    elif field == "장소":
        if len(text) <= 32 and not _NOT_PLACE.search(text) and re.fullmatch(r"[\w.-]+(?: [\w.-]+){0,3}", text):
            return _normal(text)
    elif field in _DATES and (day := _DATE.fullmatch(text)):
        try:
            if day[2]:
                date(int(day[1] or 2000), int(day[2]), int(day[3]))
            elif day[4]:
                date.fromisoformat(day[4])
        except ValueError:
            return None
        return text.replace(" ", "")
    elif field == "시간" and (text in ("정오", "자정") or re.fullmatch(_CLOCK, text)):
        minutes = _minutes(text)
        return minutes if minutes is not None else text.replace(" ", "")
    return None


def _parse(clause):
    text = " ".join(clause.rstrip(".!。").split())
    text, prefix = _PREFIX.subn("", text)
    match = _CONDITION.fullmatch(text)
    if not match:
        return None
    topic, label, raw = match.groups()
    if topic:
        if not re.fullmatch(r"[\w.-]+(?: [\w.-]+){0,4}", topic):
            return None
        topic = _subject(topic)
    field = _ALIASES.get(label, label)
    if _WITHDRAWN.fullmatch(raw):
        return topic, field, None, True
    text, changed = _CHANGE.subn("", raw)
    value = _value(field, _COPULA.sub("", text.strip()))
    if value is not None:
        return topic, field, value, bool(prefix or changed)
    return None


def _merge(old, value, entry, changed):
    if not old:
        return "current", [entry]
    previous, item = old
    if previous == value:
        # Repeating an assertion doesn't resolve two incompatible statements.
        status = "updated" if changed and item["status"] == "conflict" else item["status"]
        return status, [entry, *item["entries"][1:]]
    if value is None:
        status = "withdrawn"
    else:
        status = "updated" if changed or previous is None else "conflict"
    return status, [entry, item["entries"][0]]


def _cancel_event(facts, index, excerpt):
    """Prefer the exact event name before removing a possible Korean particle."""
    match = _CANCEL_EVENT.fullmatch(excerpt.rstrip(".!。"))
    if not match:
        return
    name = _normal(match[1])
    if not any((name, field) in facts for field in _CANONICAL):
        name = re.sub(r"(?<=\w)[은는이가을를]$", "", name)
    for field in _CANONICAL:
        key = name, field
        if key in facts:
            old = facts.pop(key)
            entry = dict(index=index, excerpt=excerpt)
            status, entries = _merge(old, None, entry, True)
            facts[key] = None, dict(old[1], status=status, entries=entries)


def recap(history: list[dict]) -> list[dict]:
    """Return up to 12 recent conditions. Each source is verbatim and addressable."""
    facts = {}
    previous, next_index = None, -1
    for index in range(len(history) - 1):
        user, answer = history[index], history[index + 1]
        if not completed_pair(user, answer):
            continue
        text = user["content"]
        if len(text) > 1000 or ("취소" not in text and not any(key in text for key in _FIELDS)):
            continue
        if _REJECT.search(text):
            continue
        # Only an adjacent correction of an already-mentioned field may
        # inherit a subject across turns. Unrelated or skipped turns break it.
        implicit = previous if index == next_index else None
        scope, topics = None, set()
        for clause in _SPLIT.split(text):
            excerpt = clause.strip()
            if not excerpt:
                continue
            parsed = _parse(excerpt) if len(excerpt) <= 120 else None
            if not parsed:
                if "취소" in excerpt and len(excerpt) <= 120:
                    _cancel_event(facts, index, excerpt)
                implicit = scope = None
                continue
            topic, field, value, changed = parsed
            if not topic and not scope and implicit and changed and (_normal(implicit), field) in facts:
                scope = implicit
            scope = topic or scope
            if not scope:
                continue
            topics.add(scope)
            key = _normal(scope), field
            if value is None and key not in facts:
                continue
            entry = dict(index=index, excerpt=excerpt)
            status, entries = _merge(facts.pop(key, None), value, entry, changed)
            facts[key] = value, dict(topic=scope, field=field, status=status, entries=entries)
        previous, next_index = scope if len(topics) == 1 else None, index + 2
    return [facts[key][1] for key in list(reversed(facts))[:12]]


_QUERY = re.compile(rf"(?<!\w)({_FIELD})(?:[은는이가을를과와도]|이랑|하고|만|의|에서|에)?(?!\w)")
_CUE = re.compile(r"어디|언제|몇 *명|조건|요약|정리")
_GENERIC = set("회의 공연 전시 행사 모임 프로젝트 제품 학교 동아리 축제".split())


def relevant_recap(question: str, items: list[dict]) -> list[dict]:
    """Prefer a complete subject. Accept shorthand only if it is unambiguous."""
    text = _normal(question)
    matches = list(_QUERY.finditer(text))
    cue = _CUE.search(text)
    if not matches and not cue:
        return []
    fields = {_ALIASES.get(m[1], m[1]) for m in matches}
    if not fields:
        if "어디" in text:
            fields.add("장소")
        if "언제" in text:
            fields.update(_DATES | {"시간"})
        if re.search("몇 *명", text):
            fields.update({"인원", "정원"})
    prefix = text[:matches[0].start() if matches else cue.start()].strip()
    prefix = re.sub(r"(?<!\w)(?:앞서|아까|그때|우리|현재|최종|지금|마지막|수정된|바뀐|변경된|원래)(?!\w)", "", prefix)
    subject = _subject(" ".join(prefix.split()))
    if not subject:
        return []
    names = {_normal(item["topic"]) for item in items}
    if subject not in names:
        specific = {word for word in subject.split() if word not in _GENERIC}
        candidates = {name for name in names if " ".join(w for w in name.split() if w not in _GENERIC) == subject}
        if not specific or len(candidates) != 1:
            return []
        subject = candidates.pop()
    return [item for item in items if _normal(item["topic"]) == subject
            and (not fields or item["field"] in fields)][:3]
