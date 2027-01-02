"""Recognize self-contained Korean arithmetic requests. Ambiguity stays with the model."""

from decimal import Decimal
import re

from .arithmetic import evaluate
from .quantities import quantity_reply


_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_RATE = r"([0-9]{1,3}(?:\.[0-9]{1,6})?)\s*%"
_OF = re.compile(rf"({_NUMBER})\s*(원)?의\s*{_RATE}")
_CHANGE = re.compile(rf"({_NUMBER})\s*(?:(원)(?:에서|에)?|에서)\s*{_RATE}\s*"
                     r"(할인|인상|증가|감소)(?:하면|한\s*가격)?")
_REPLACE = re.compile(rf"(?:그럼\s*)?(할인|인상|증가|감소)[율률]을\s*{_RATE}(?:으)?로\s*바꾸면")
_ONLY = re.compile(r"숫자만(?:\s*(?:(?:알려|말해|답해)\s*)?(?:줘|주세요))?$")
_END = re.compile(r"(?:은|는|을|를)?\s*(?:얼마(?:야|인가요|예요)?|계산해\s*(?:줘|주세요)|구해\s*(?:줘|주세요)|=)$")


def _request(text):
    # Never trim a trailing exclamation mark from a factorial expression.
    text = text.strip().rstrip("?.？").rstrip()
    only = _ONLY.search(text)
    if only:
        text = text[:only.start()].rstrip(" ?.？")
    return _END.sub("", text).strip(), bool(only)


def _previous_questions(history):
    """Only use consecutive successful calculator turns, never generated text."""
    for end in range(len(history), max(1, len(history) - 20), -2):
        question, answer = history[end - 2:end]
        if question["role"] != "user" or answer.get("model_tag") != "local:calc":
            break
        yield _request(question["content"])[0]


def _original_amount(history, action):
    # A changed percentage replaces the rate on the original price, never the last total.
    for prev in _previous_questions(history):
        if change := _CHANGE.fullmatch(prev):
            return (change[1], change[2]) if change[4] == action else None
        replace = _REPLACE.fullmatch(prev)
        if not replace or replace[1] != action:
            break
    return None


def _percent(text, history):
    if part := _OF.fullmatch(text):
        value, unit, rate = part.groups()
        return f"{value} × {rate} ÷ 100", unit
    if change := _CHANGE.fullmatch(text):
        value, unit, rate, action = change.groups()
    elif replace := _REPLACE.fullmatch(text):
        action, rate = replace.groups()
        original = _original_amount(history, action)
        if not original:
            return None
        value, unit = original
    else:
        return None
    sign = "-" if action in ("할인", "감소") else "+"
    if sign == "-" and Decimal(rate) > 100:
        return None
    return f"{value} × (100 {sign} {rate}) ÷ 100", unit


def calculate(question, history):
    """Return a transparent calculation or None. Never extract a substring from prose."""
    if len(question) > 320 or "\n" in question or "\r" in question:
        return None
    text, only = _request(question)
    if "%" in text:
        percent = _percent(text, history)
        if not percent:
            return None
        expression, unit = percent
    else:
        if reply := quantity_reply(text, only, _previous_questions(history)):
            return reply
        expression, unit = text, None
    result = evaluate(expression)
    if result is None or only:
        return result
    if unit:
        whole, dot, decimal = result.partition(".")
        result = f"{int(whole):,}" + dot + decimal + unit
    return f"**{result}**\n\n`{expression} = {result}`"
