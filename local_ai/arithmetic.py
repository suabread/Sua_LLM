"""Small, exact calculator for unambiguous arithmetic in local chat."""

from fractions import Fraction
from math import gcd
import operator
import re


# Only translate known input characters. NFKC would silently turn 2² into 22.
_WIDTH = str.maketrans("０１２３４５６７８９＋－＊／（），．　", "0123456789+-*/(),. ")
_SYMBOLS = str.maketrans("×÷−", "*/-")
_NUMBER = re.compile(r"(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)")
_IDENTIFIER = re.compile(
    r"[0-9]{4}([-/])[0-9]{1,2}\1[0-9]{1,2}"          # year first
    r"|[0-9]{1,2}([-/])[0-9]{1,2}\2(?:[0-9]{2}|[0-9]{4})"
    r"|(?:19|20)[0-9]{2}[-/](?:0?[1-9]|1[0-2])"
    r"|(?:\+?[0-9]{1,3}-)?[0-9]{1,4}-[0-9]{3,4}-[0-9]{4}"
    r"|0[0-9]{1,2}(?:-[0-9]{7,8}|[0-9]{3,4}-[0-9]{4})"
    r"|1[568][0-9]{2}-[0-9]{4}"
)
_OPS = {"+": (1, operator.add), "-": (1, operator.sub), "*": (2, operator.mul), "/": (2, operator.truediv)}


def _format(value: Fraction) -> str:
    # A reduced fraction terminates exactly when its denominator divides 10**places.
    denominator, places = value.denominator, 0
    while denominator > 1:
        factor = gcd(denominator, 10)
        if factor == 1:
            return str(value)
        denominator //= factor
        places += 1
    if not places:
        return str(value.numerator)
    digits = str(abs(value.numerator) * 10**places // value.denominator).zfill(places + 1)
    return ("-" if value < 0 else "") + digits[:-places] + "." + digits[-places:]


def evaluate(expression: str) -> str | None:
    """Parse only four-operation expressions. Decline malformed or ambiguous inputs."""
    if not expression or len(expression) > 256:
        return None
    text = expression.translate(_WIDTH)
    if _IDENTIFIER.fullmatch(re.sub(r"[ \t()]", "", text.replace("−", "-"))):
        return None
    parts = re.split(r"([()+*/-])", text.translate(_SYMBOLS))
    tokens = [token for part in parts if (token := part.strip(" \t"))]
    tokens.append("")  # End marker, never a valid number.
    index = operations = 0

    def parse(priority: int, depth: int) -> Fraction:
        nonlocal index, operations
        if depth > 12:
            raise ValueError
        sign = tokens[index]
        if sign in ("+", "-"):
            index += 1
        token = tokens[index]
        if token == "(":
            index += 1
            value = parse(1, depth + 1)
            if tokens[index] != ")":
                raise ValueError
        else:
            if not _NUMBER.fullmatch(token) or sum(c.isdigit() for c in token) > 24:
                raise ValueError
            value = Fraction(token.replace(",", ""))
        index += 1
        if sign == "-":
            value = -value
        # Require strictly higher precedence on the right so 8 / 4 / 2 is (8 / 4) / 2.
        while step := _OPS.get(tokens[index]):
            level, apply = step
            if level < priority:
                break
            operations += 1
            if operations > 32:
                raise ValueError
            index += 1
            value = apply(value, parse(level + 1, depth))
            if max(value.numerator.bit_length(), value.denominator.bit_length()) > 256:
                raise ValueError
        return value

    try:
        value = parse(1, 0)
    except (ValueError, ZeroDivisionError):
        return None
    if tokens[index] or not operations:
        return None
    result = _format(value)
    return result if len(result) <= 128 else None
