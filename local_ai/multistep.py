"""Exact solutions to a bounded set of self-contained Korean word problems."""

from fractions import Fraction
import re

from .arithmetic import evaluate


_N = r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3}|[1-9][0-9]{0,11}|0)"
_END = r"(?:이야|야|인가요|이지|이지요|예요|이에요|일까|일까요|입니까)?"
_ONLY = re.compile(r"숫자만(?:(?:알려|말해|답해|적어|출력해)?(?:줘|주세요))?$")


def _int(text):
    return int(text.replace(",", ""))


def _answer(value, unit, only, steps, check):
    if only:
        return str(value)
    display = f"{value:,}" if isinstance(value, int) else value
    return f"**{display}{unit}**\n\n" + "\n".join(f"- {step}" for step in steps + [f"검산 · {check}"])


_PERSON = rf"(?:학생|어른|어린이|아이|교사|선생님|인솔자|참가자|승객|직원|인원)?({_N})명"
_PEOPLE = re.compile(rf"(?:총)?{_PERSON}(?:(?:과|,|및){_PERSON})?(?:을|이|,)?")
_NEED = r"필요(?:해|해요|한가요|할까|할까요|하지)?"
_VEHICLES = rf"(?:최소)?(?:버스[는가]?)?(?:최소)?몇대(?:가)?(?:{_NEED}|{_END})"
_BUS = re.compile(
    rf"(?:({_N})인승버스(?:에|로|를)?|(?:버스)?(?:한대에|한대당|1대당)?({_N})명씩(?:버스에)?)"
    rf"(?:모두|나눠|나누어)?(?:태우면|타면|타려면|태우려면|이동하려면|이동하면){_VEHICLES}"
)
_BUS_FIRST = re.compile(
    rf"버스(?:한대에|한대당|1대당)({_N})명(?:씩|까지)?(?:탈수있|태울수있)(?:으면|다면|어\.|다\.)"
    rf"(?:총)?{_PERSON}(?:(?:과|,|및){_PERSON})?(?:을|이)(?:모두)?(?:타려면|태우려면){_VEHICLES}"
)
_BOX = re.compile(
    rf"(?:사과|귤|배|과자|연필|공|쿠키|책|물건|상품)?({_N})(개|권|자루|병|장)(?:를|을)?"
    rf"(?:한상자에|상자당|상자하나에|상자에)?({_N})\2씩(?:상자에)?(?:나눠)?담으면"
    rf"(?:(?:최소)?(?:몇상자|상자[는가]?(?:최소)?몇개)(?:가)?{_NEED}"
    rf"|(?P<left>몇\2(?:가|이)?남(?:아|아요|을까|을까요|지|나요)))"
)


def _capacity(text, only):
    if box := _BOX.fullmatch(text):
        total, capacity = _int(box[1]), _int(box[3])
        unit, container = box[2], "상자"
        steps = []
    else:
        if (people := _PEOPLE.match(text)) and (bus := _BUS.fullmatch(text[people.end():])):
            seats, first, second = bus[1] or bus[2], people[1], people[2]
        elif bus := _BUS_FIRST.fullmatch(text):
            seats, first, second = bus.groups()
        else:
            return None
        total, capacity = _int(first) + _int(second or "0"), _int(seats)
        unit, container = "명", "대"
        steps = [f"탑승 인원 · `{first} + {second} = {total}`명"] if second else []
        steps.append(f"버스 한 대에 {capacity}명까지 탈 수 있다고 가정합니다.")
    if not total or not capacity:
        return None
    full, left = divmod(total, capacity)
    if full or (box and box["left"]):
        steps.append(f"{capacity}{unit}씩 나누면 {full}{container}를 채우고 {left}{unit} 남습니다.")
    else:
        one = "한 상자" if box else "버스 한 대"
        steps.append(f"{one}에 {capacity}{unit}까지 들어가므로 {total}{unit} 전부 들어갑니다.")
    if box and box["left"]:
        if not (0 <= left < capacity and capacity * full + left == total):
            return None
        return _answer(left, unit, only, steps, f"`{capacity} × {full} + {left} = {total}`")
    count = full + bool(left)
    if not (count - 1) * capacity < total <= count * capacity:
        return None
    if full and left:
        steps.append(f"남은 {left}{unit}까지 담으려면 한 상자가 더 필요합니다." if box
                     else f"남은 {left}명까지 태우려면 한 대가 더 필요합니다.")
    check = f"`{(count - 1) * capacity} < {total} ≤ {count * capacity}`"
    return _answer(count, container, only, steps, check)


_BUDGET = re.compile(rf"예산(?:이|은)?({_N})원(?:으로|에서|인데,?|이고,?|,)")
_UNIT = r"개|권|자루|병|장|봉지|상자|잔"
_ITEM = re.compile(
    rf"(?:(?P<unit>{_UNIT})당|한(?P<one>{_UNIT})에)?"
    rf"(?P<price>{_N})원(?:짜리|인|씩)?(?:사과|귤|배|과자|책|노트|펜|연필|공책|우유|주스|커피|상품|물건)?"
    rf"(?P<count>{_N})(?P<each>{_UNIT})"
)
_PRICE = re.compile(rf"(?:(?:상품|상품금액|상품가격|상품합계|물건값)(?:은|이)?)?({_N})원")
_DISCOUNT = re.compile(
    r"(?:전체|총|상품)?(?:금액|합계)?(?:에서|의|을|를)?([0-9]{1,3}(?:\.[0-9]{1,2})?)%"
    r"할인(?:을)?(?:받고|받은뒤|받은후|받으면|하고|한뒤|한후|후|하면|적용후)"
)
_DELIVERY = re.compile(rf"(?:여기에|에)?(?:배송비|택배비)({_N})원(?:을)?(?:더하면|추가하면|포함하면|내면|붙이면)")
_TOTAL = re.compile(rf"(?:총|최종)?(?:(?:합계|총액|비용|가격|금액|결제금액|결제액)(?:은|는|이)?"
                    rf"(?:(?:얼마|몇원){_END})?|(?:얼마|몇원){_END})")
_BALANCE = re.compile(rf"(?:얼마(?:가)?남(?:아|아요|을까|을까요|지|나요)|(?:잔액|남은돈|남는돈|남은예산)은?(?:얼마)?{_END})")


def _purchase(text, only):
    budget = _BUDGET.match(text)
    if budget:
        text = text[budget.end():]
    items = []
    while row := _ITEM.match(text):
        if (row["unit"] or row["one"] or row["each"]) != row["each"] or not _int(row["count"]):
            return None
        items.append((_int(row["price"]), _int(row["count"])))
        text = text[row.end():]
        if not (join := re.match(r"(?:와|과|,|그리고|및|\+)", text)):
            break
        text = text[join.end():]
        if not _ITEM.match(text):
            return None
    has_items = bool(items)
    if has_items:
        text = re.sub(r"^(?:을|를)?(?:사고|사면|구매하고|구매하면|구매한뒤)?", "", text)
    elif price := _PRICE.match(text):
        items.append((_int(price[1]), 1))
        text = text[price.end():]
    else:
        return None
    subtotal = sum(price * quantity for price, quantity in items)
    steps = [f"상품 합계 · `{' + '.join(f'{p} × {n}' for p, n in items)} = {subtotal}`원"] if has_items else []
    discount = _DISCOUNT.match(text)
    rate = 0
    if discount:
        whole, _, decimal = discount[1].partition(".")
        rate = int(whole) * 100 + int(decimal.ljust(2, "0"))
        text = text[discount.end():]
    # A fractional won needs an explicit rounding rule. Do not invent one.
    discounted, fraction = divmod(subtotal * (10000 - rate), 10000)
    if rate > 10000 or fraction:
        return None
    if discount:
        steps.append(f"{discount[1]}% 할인 · `{subtotal} − {subtotal - discounted} = {discounted}`원")
    shipping = _DELIVERY.match(text)
    if not (has_items or discount or shipping):
        return None
    fee = _int(shipping[1]) if shipping else 0
    total = discounted + fee
    if shipping:
        text = text[shipping.end():]
        steps.append(f"배송비 포함 · `{discounted} + {fee} = {total}`원")
    if budget:
        if not _BALANCE.fullmatch(text):
            return None
        available = _int(budget[1])
        result = available - total
        if result < 0:
            return None
        steps.append(f"잔액 · `{available} − {total} = {result}`원")
        paid = available - result
    elif _TOTAL.fullmatch(text):
        paid = result = total
    else:
        return None
    # Reconstruct the undiscounted sum from the final payment and original rate.
    reduction = subtotal * rate // 10000
    restored = paid - fee + reduction
    others = sum(p * n for p, n in items[1:])
    first_price, first_count = items[0]
    if divmod(restored - others, first_count) != (first_price, 0):
        return None
    if discount or shipping:
        expression = str(paid) + (f" − {fee}" if shipping else "") + (f" + {reduction}" if discount else "")
        check = f"`{expression} = {subtotal}`원"
    elif budget:
        check = f"`{result} + {subtotal} = {available}`원"
    else:
        amount = f"({subtotal} − {others})" if others else str(subtotal)
        check = f"첫 상품의 단가 · `{amount} ÷ {first_count} = {first_price}`원"
    return _answer(result, "원", only, steps, check)


_SCORE = re.compile(
    r"(?:중간(?:고사)?|기말(?:고사)?|과제|출석|실기|필기|수행평가|퀴즈)?"
    r"([0-9]{1,4}(?:\.[0-9]{1,2})?)점(?:을|이|은)?(\()?([0-9]{1,3}(?:\.[0-9]{1,2})?)%(?(2)\))"
)
_AVERAGE = re.compile(
    rf"(?:의|면|이면|일때|로반영하면|를반영하면|반영하면)?(?:가중평균|최종점수|가중평균점수)(?:은|는|가)?"
    rf"(?:(?:몇점|얼마){_END})?"
)


def _weighted_average(text, only):
    pairs = []
    while score := _SCORE.match(text):
        pairs.append((score[1], score[3]))
        text = text[score.end():]
        if not (join := re.match(r"(?:,|와|과|그리고|이고|로,|를,|및|\+)", text)):
            break
        text = text[join.end():]
        if not _SCORE.match(text):
            return None
    if len(pairs) < 2 or not _AVERAGE.fullmatch(text):
        return None
    values = [(Fraction(n), Fraction(w)) for n, w in pairs]
    if sum(w for _, w in values) != 100:
        return None
    weighted = sum(n * w for n, w in values)
    result = evaluate(f"{weighted.numerator} / {weighted.denominator * 100}")
    if result is None:
        return None
    # Verify the actual answer, including decimal rendering, against the inputs.
    mean = Fraction(result)
    if sum((n - mean) * w for n, w in values) != 0:
        return None
    formula = " + ".join(f"{n} × {w}" for n, w in pairs)
    steps = [f"반영 비율 · `{' + '.join(w for _, w in pairs)} = 100`%",
             f"가중 평균 · `({formula}) ÷ 100 = {result}`점"]
    return _answer(result, "점", only, steps, "각 점수와 평균의 차이에 반영 비율을 곱해 더하면 0입니다.")


def solve(question: str) -> str | None:
    """Return None for unmatched requests, including any extra instructions."""
    if len(question) > 320 or "\n" in question or "\r" in question or re.search(r"\d\s+\d", question):
        return None
    text = re.sub(r"[ \t]", "", question).rstrip("?.？")
    only = _ONLY.search(text)
    if only:
        text = text[:only.start()].rstrip("?.？")
    if re.search(r"\d원", text):
        return _purchase(text, bool(only))
    if "점" in text:
        return _weighted_average(text, bool(only))
    return _capacity(text, bool(only))
