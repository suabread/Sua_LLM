"""Conservative, local-only SI conversions and minute-precision wall-clock math."""

import re

from .arithmetic import evaluate


# Integer scales within each dimension. Keep SI case distinctions such as mg and Mg.
_SCALES = {
    "length": {"mm 밀리미터": 1, "cm 센티미터": 10, "m 미터": 1000, "km 킬로미터": 1_000_000},
    "mass": {"mg 밀리그램": 1, "g 그램": 1000, "kg 킬로그램": 1_000_000, "t 톤": 1_000_000_000},
    "volume": {"mL ml 밀리리터": 1, "L l 리터": 1000},
    "duration": {"ms 밀리초": 1, "s 초": 1000, "min 분": 60_000, "h 시간": 3_600_000, "일": 86_400_000},
}
_UNITS = {unit: (dimension, scale) for dimension, scales in _SCALES.items()
          for names, scale in scales.items() for unit in names.split()}
_UNIT = "(?:" + "|".join(sorted(_UNITS, key=len, reverse=True)) + ")"
_END = r"(?:이야|야|인가요|예요|이에요|이지|지)?"
_CONVERT = re.compile(
    rf"([0-9.,]{{1,32}})\s*({_UNIT})(?:은|는|을|를)?\s*"
    rf"(?:몇\s*({_UNIT}){_END}|({_UNIT})(?:으)?로\s*"
    r"(?:(?:바꿔|환산해|변환해)\s*(?:줘|주세요)|바꾸면|(?:환산|변환)(?:하면)?))"
)
_OTHER_UNIT = re.compile(rf"(?:그럼\s*)?({_UNIT})(?:으)?로(?:는|\s*(?:바꾸면|환산하면|변환하면))")

_CLOCK = r"(?:자정|정오|(?:(?:오전|오후)\s*)?[0-9]{1,2}(?::[0-9]{2}(?![0-9])|\s*시(?:\s*(?:[0-9]{1,2}\s*분|반))?))"
_SPAN = r"(?:[0-9]{1,2}\s*시간(?:\s*[0-9]{1,2}\s*분)?|[0-9]{1,4}\s*분)"
_SHIFT = re.compile(
    rf"({_CLOCK})\s*(?:부터|에서)?\s*({_SPAN})\s*(전|후|뒤)(?:은|는|면)?\s*(?:몇\s*시{_END})?"
)
_START = re.compile(rf"(?:그럼\s*)?시작\s*시(?:간|각)을\s*({_CLOCK})(?:으)?로\s*바꾸면")
_BETWEEN = re.compile(
    rf"({_CLOCK})\s*부터\s*(?:(다음\s*날)\s*)?({_CLOCK})\s*까지\s*(?:총\s*)?"
    rf"(?:몇\s*(시간|분|초){_END}|몇\s*시간\s*몇\s*분{_END}|얼마나\s*걸(?:려|리나요))"
)


def _convert(value, source, target, only):
    dimension, scale = _UNITS[source]
    target_dimension, divisor = _UNITS[target]
    if dimension != target_dimension:
        return None
    # The expression parser validates comma groups and input size, and uses exact fractions.
    result = evaluate(f"{value} × {scale} ÷ {divisor}")
    if only or result is None:
        return result
    return f"**{result} {target}**\n\n`{value} {source} = {result} {target}`"


def _minutes(clock):
    clock = clock.strip()
    if clock in ("자정", "정오"):
        return 0 if clock == "자정" else 720
    hour, *rest = map(int, re.findall("[0-9]+", clock))
    minute = rest[0] if rest else 30 if "반" in clock else 0
    if clock.startswith(("오전", "오후")):
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if clock.startswith("오후") else 0)
    elif ":" not in clock and 1 <= hour <= 12:
        return None  # "3시" alone could mean 03:00 or 15:00.
    if hour < 24 and minute < 60:
        return hour * 60 + minute
    return None


def _clock(minutes):
    return f"{minutes // 60:02}:{minutes % 60:02}"


def _shift(start, span, direction, only, hhmm):
    base = _minutes(start)
    hours = re.search(r"([0-9]+)\s*시간", span)
    minutes = re.search(r"([0-9]+)\s*분", span)
    delta = int(minutes[1]) if minutes else 0
    if hours:
        if delta >= 60:
            return None
        delta += int(hours[1]) * 60
    if base is None or delta > 1440:
        return None
    sign = "-" if direction == "전" else "+"
    day, minute = divmod(base - delta if sign == "-" else base + delta, 1440)
    result = _clock(minute)
    if only or hhmm:
        return result.replace(":", "")
    result = {-1: "전날 ", 0: "", 1: "다음 날 "}[day] + result
    return f"**{result}**\n\n`{_clock(base)} {sign} {delta}분 = {result}`"


def _elapsed(first, next_day, last, unit, only):
    start, end = _minutes(first), _minutes(last)
    if start is None or end is None or (not next_day and end <= start):
        return None
    minutes = end - start + (1440 if next_day else 0)
    if unit:
        result = evaluate(f"{minutes} × 60000 ÷ {_UNITS[unit][1]}")
        if only:
            return result
        result += unit
    elif only:
        return None  # Elapsed hours and minutes do not denote a single number.
    else:
        result = f"{minutes // 60}시간 {minutes % 60}분"
    day = "다음 날 " if next_day else ""
    return f"**{result}**\n\n`{_clock(start)} → {day}{_clock(end)} = {minutes}분`"


def quantity_reply(text, only, previous):
    """Use complete requests only. Follow-ups may change a single explicit field."""
    if source := _CONVERT.fullmatch(text):
        return _convert(source[1], source[2], source[3] or source[4], only)
    if target := _OTHER_UNIT.fullmatch(text):
        for old in previous:
            if source := _CONVERT.fullmatch(old):
                return _convert(source[1], source[2], target[1], only)
            if not _OTHER_UNIT.fullmatch(old):
                break
        return None
    if elapsed := _BETWEEN.fullmatch(text):
        return _elapsed(*elapsed.groups(), only)
    hhmm = text.endswith("HHMM")
    if hhmm:
        text = text[:-4].rstrip(" ?？")
    if shift := _SHIFT.fullmatch(text):
        return _shift(*shift.groups(), only, hhmm)
    if start := _START.fullmatch(text):
        for old in previous:
            old = old.removesuffix("HHMM").rstrip(" ?？")
            if shift := _SHIFT.fullmatch(old):
                return _shift(start[1], shift[2], shift[3], only, hhmm)
            if not _START.fullmatch(old):
                break
    return None
