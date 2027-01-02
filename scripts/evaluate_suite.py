"""Score short answers via the local API. Synthetic data only, no generated text in reports."""

import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from fastapi.testclient import TestClient

from local_ai.app import create_app
from local_ai.engine import DEFAULT_WEIGHTS, Engine
from local_ai.store import Store
from scripts.suite_cases import CASES


SEED = 42
GROUPS = tuple(dict.fromkeys(case.group for case in CASES))


class SeededEngine(Engine):
    """Use the same sampling seed on each inference without changing app defaults."""

    async def ensure(self):
        previous = self.client
        await super().ensure()
        if previous is self.client:
            return
        build = self.client.build_request

        def seeded(method, url, **kwargs):
            if url == "/v1/chat/completions" and isinstance(kwargs.get("json"), dict):
                kwargs["json"] = {**kwargs["json"], "seed": SEED}
            return build(method, url, **kwargs)

        self.client.build_request = seeded


def select_cases(group=None, ids=None, limit=None):
    chosen = [case for case in CASES if group is None or case.group == group]
    if ids:
        missing = set(ids) - {case.id for case in chosen}
        if missing:
            raise ValueError("선택한 영역에 없는 문항 ID입니다. " + ", ".join(sorted(missing)))
        chosen = [case for case in chosen if case.id in ids]
    if limit is not None and limit < 1:
        raise ValueError("문항 수는 1 이상이어야 합니다.")
    return chosen[:limit]


def grade(case, store, client):
    start = perf_counter()
    result = dict(id=case.id, group=case.group, correct=False, route=None, error=None)
    try:
        chat_id = store.create_chat(case.id)["id"]
        for fact in case.facts:
            store.add_message(chat_id, "user", fact)
            store.add_message(chat_id, "assistant", "알겠습니다.", model_tag="local:fast")
        response = client.post("/api/chat", json=dict(
            chat_id=chat_id, mode="auto", message=case.question, use_docs=False,
        ))
        if not response.is_success:
            result["error"] = f"HTTP {response.status_code}"
        else:
            events = [json.loads(line) for line in response.iter_lines() if line]
            if events and events[0]["type"] == "start":
                result["route"] = events[0]["model_tag"]
            if not result["route"] or events[-1]["type"] != "done" or any(e["type"] == "error" for e in events):
                result["error"] = "incomplete_stream"
            else:
                answer = "".join(e["text"] for e in events if e["type"] == "token")
                result["correct"] = answer.strip() == case.expected
    except Exception as error:
        # A failed item counts against the total. Never copy prompts, completions
        # or exception text containing local details into a report.
        result["error"] = type(error).__name__
    result["seconds"] = round(perf_counter() - start, 3)
    return result


def scores(rows):
    return dict(correct=sum(r["correct"] for r in rows), total=len(rows),
                errors=sum(r["error"] is not None for r in rows))


def settings(engine, cases):
    encoded = json.dumps([asdict(c) for c in cases], sort_keys=True, ensure_ascii=False).encode()
    return dict(seed=SEED, model=engine.name, device=engine.device, mode="auto",
                cases_sha256=hashlib.sha256(encoded).hexdigest())


def read_baseline(path, engine, cases):
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        if any(report[key] != value for key, value in settings(engine, cases).items()):
            raise ValueError
        rows = report["results"]
        if len(rows) != len(cases) or any(
                row["id"] != case.id or type(row["correct"]) is not bool or row["error"] is not None
                for row, case in zip(rows, cases)):
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError("같은 문항, 모델, 장치 설정과 시드로 오류 없이 마친 평가 결과를 지정하세요.") from error
    return {row["id"]: row["correct"] for row in rows}


def compare(rows, baseline):
    return dict(previous_correct=sum(baseline.values()),
                gained=[r["id"] for r in rows if r["correct"] and not baseline[r["id"]]],
                lost=[r["id"] for r in rows if not r["correct"] and baseline[r["id"]]])


def evaluate(engine, cases):
    rows = []
    with TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "suite.sqlite3")
        store.save_settings({**store.settings(), "memory_mode": "off", "use_memories": False})
        with patch.dict(os.environ, {"SUA_ADAPTER": ""}):
            app = create_app(store, engine, provider_keys={})
        print(f"Sua {app.version}  seed={SEED}  items={len(cases)}", flush=True)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            for case in cases:
                row = grade(case, store, client)
                rows.append(row)
                state = row["error"] or ("ok" if row["correct"] else "miss")
                print(f"{len(rows):3}/{len(cases)} {case.id} {row['route']} {state} {row['seconds']}s", flush=True)
    groups = {group: scores([r for r in rows if r["group"] == group]) for group in GROUPS
              if any(r["group"] == group for r in rows)}
    return dict(version=app.version, **settings(engine, cases), summary=scores(rows), groups=groups,
                routes=dict(Counter(r["route"] or "unknown" for r in rows)), results=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=GROUPS)
    parser.add_argument("--ids", nargs="+", help="Example: --ids math-03 code-12")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--output", type=Path, help="Write a new JSON report without saving model replies")
    parser.add_argument("--compare", type=Path, help="Compare with a previous JSON report for these items")
    parser.add_argument("--runtime", type=Path, default=Path("runtime"))
    args = parser.parse_args()
    try:
        cases = select_cases(args.group, args.ids, args.limit)
    except ValueError as error:
        parser.error(str(error))
    if args.output and (args.output.suffix != ".json" or args.output.exists() or not args.output.parent.is_dir()):
        parser.error("기존 폴더 안에 새 .json 파일 경로를 지정하세요.")
    runtime = args.runtime.resolve()
    engine = SeededEngine(runtime, weights=runtime / DEFAULT_WEIGHTS)
    if not engine.deep_ready:
        parser.error("기본 Qwen3 8B 모델과 로컬 추론 엔진이 필요합니다. --runtime 경로를 확인하세요.")
    try:
        baseline = read_baseline(args.compare, engine, cases) if args.compare else None
    except ValueError as error:
        parser.error(str(error))
    report = evaluate(engine, cases)
    for label, stats in {**report["groups"], "all": report["summary"]}.items():
        print(f"{label} {stats['correct']}/{stats['total']}  errors={stats['errors']}")
    if baseline and not report["summary"]["errors"]:
        changes = report["comparison"] = compare(report["results"], baseline)
        print("Gained", *changes["gained"])
        print("Lost", *changes["lost"])
    if args.output:
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.write("\n")
    if report["summary"]["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
