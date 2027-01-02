"""Check local automatic answers to fixed numeric questions in an empty, temporary store."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.engine import Engine
from local_ai.store import Store


CASES = (
    ("2387 × 7649", "18258163"),
    ("38762 * 549", "21280338"),
    ("(99807 - 2398) × 137", "13345033"),
    ("(1,234,567 - 76,543) * 19", "22002456"),
    ("(7.5 - 3.25) × 12.8", "54.4"),
    ("0.1 + 0.2", "0.3"),
    ("1 ÷ 8 + 2 ÷ 5", "0.525"),
    ("340,000원에서 16.5% 할인하면 얼마야?", "283900"),
    ("48,750원의 12.5%는 얼마야?", "6093.75"),
    ("123,450원에서 7.5% 인상하면 얼마야?", "132708.75"),
)


def evaluate(cases=CASES):
    engine = Engine(Path(__file__).resolve().parents[1] / "runtime")
    with TemporaryDirectory() as tmp:
        app = create_app(Store(Path(tmp) / "example.sqlite3"), engine, provider_keys={})
        with TestClient(app, base_url="http://127.0.0.1") as client:
            print("Sua", app.version)
            numeric = exact = 0
            for index, (question, expected) in enumerate(cases, 1):
                start = perf_counter()
                response = client.post("/api/chat", json={
                    "mode": "auto", "message": question + " 숫자만 알려 줘.",
                })
                events = [json.loads(line) for line in response.raise_for_status().iter_lines()]
                if events[-1]["type"] != "done":
                    raise RuntimeError(events[-1].get("detail", "No complete answer"))
                answer = "".join(e["text"] for e in events if e["type"] == "token").strip()
                numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", answer))
                last = numbers[-1] if numbers else None
                numeric += last == expected
                exact += answer == expected
                print(index, events[0]["model_tag"], last, expected, f"{perf_counter()-start:.3f}s", flush=True)
    print(f"Last number {numeric}/{len(cases)}, exact answer {exact}/{len(cases)}")


if __name__ == "__main__":
    evaluate()
