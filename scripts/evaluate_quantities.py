"""Evaluate complete answers for fixed clock and unit questions, preserving HHMM zeros."""

from scripts.evaluate_arithmetic import evaluate


QUANTITY_CASES = (
    ("오전 9시 40분부터 95분 후는 몇 시야? HHMM", "1115"),
    ("23:50에서 35분 뒤는? HHMM", "0025"),
    ("정오에서 135분 전은 몇 시야? HHMM", "0945"),
    ("자정부터 2시간 7분 후는 몇 시야? HHMM", "0207"),
    ("오전 8시 47분부터 오후 3시 12분까지 몇 분이야?", "385"),
    ("23:51부터 다음 날 02:05까지 몇 분이야?", "134"),
    ("2.375km는 몇 m야?", "2375"),
    ("4,072밀리미터는 몇 센티미터야?", "407.2"),
    ("0.0375kg은 몇 mg이야?", "37500"),
    ("1,875mL는 몇 L야?", "1.875"),
    ("2.125시간은 몇 초야?", "7650"),
    ("965초는 몇 밀리초야?", "965000"),
)


if __name__ == "__main__":
    evaluate(QUANTITY_CASES)
