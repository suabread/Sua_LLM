"""Small, opt-in Qwen3 follow-up check using synthetic data only."""

import asyncio
from pathlib import Path
import re
from time import perf_counter

import httpx

from local_ai.assistant import automatic_mode, prepare_context
from local_ai.engine import Engine, ModelError


# Fixed prior turns isolate follow-up performance from first-turn variability.
CASES = (
    ("학생 48명이 한 모둠에 6명씩 앉고 모둠마다 사과를 3개씩 받는다면 사과가 몇 개 필요한가요? 계산식을 포함해 두 문장으로 답해 주세요.",
     r"48명의 학생이 6명씩 모둠을 형성하므로, 모둠의 개수는 $48 \div 6 = 8$개입니다. "
     r"각 모둠에 사과를 3개씩 배포하므로, 필요한 사과의 총 개수는 $8 \times 3 = 24$개입니다. 답: 사과는 24개가 필요합니다.",
     "사과 대신 귤을 모둠마다 4개씩 주면 총 몇 개야? 숫자만 알려 줘.", 32),
    ("학생 60명이 5명씩 조를 짜면 몇 조야?", "12조입니다.",
     "그럼 한 조에 4명씩으로 바꾸면 몇 조일까? 숫자만 말해 줘.", 15),
    ("기차 한 칸에 24석, 총 7칸이면 몇 자리야?", "168자리입니다.",
     "칸은 그대로 두고 한 칸에 26석으로 바꾸면? 숫자만 줘.", 182),
    ("한 권에 700원 하는 노트 8권의 가격은?", "700 × 8 = 5600원입니다.",
     "노트 한 권을 50원씩 할인한다면 총 얼마야? 숫자만.", 5200),
    ("오전 9시부터 45분 동안 회의하면 몇 시에 끝나니?", "오전 9시 45분입니다.",
     "시작 시각은 그대로 두고 회의 시간을 30분 늘리면 몇 시에 끝나지? HHMM 숫자만 답해 줘.", 1015),
    ("물병 12개를 4상자에 나눠 담으면 한 상자에 몇 개야?", "3개입니다.",
     "상자는 그대로인데 물병이 20개로 늘어났다면? 숫자만.", 5),
)


def final_number(text):
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))|(?<=\d):(?=\d{2}(?!\d))", "", text)
    numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", text)
    return numbers[-1] if numbers else None


async def evaluate():
    engine = Engine(Path(__file__).resolve().parents[1] / "runtime")
    if not engine.deep_ready:
        raise SystemExit("기본 Qwen3 8B 모델과 추론 엔진이 필요합니다.")
    scores = dict(fast=0, deep=0, auto=0)
    try:
        await engine.ensure()
        for i, (question, answer, follow_up, expected) in enumerate(CASES, 1):
            history = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
            route = automatic_mode(follow_up, history)
            print(f"{i} / {len(CASES)}  expected={expected}  auto={route}", flush=True)
            for mode in ("fast", "deep"):
                messages, _, _, _ = await prepare_context(
                    engine.for_mode(mode), follow_up, history, [], [], deep=mode == "deep")
                start = perf_counter()
                # Use the same seed, temperature and token cap in both modes.
                response = await engine.client.post("/v1/chat/completions", timeout=600, json={
                    "model": "sua", "messages": messages, "stream": False, "temperature": 0.5,
                    "seed": 42, "max_tokens": 1280, "chat_template_kwargs": {"enable_thinking": mode == "deep"},
                })
                choice = response.raise_for_status().json()["choices"][0]
                number = None
                if choice["finish_reason"] == "stop":
                    number = final_number(choice["message"].get("content") or "")
                correct = number == str(expected)
                scores[mode] += correct
                if route == mode:
                    scores["auto"] += correct
                print(f"  {mode}  result={number}  {perf_counter() - start:.2f}s", flush=True)
    finally:
        await engine.close()
    print("  ".join(f"{mode}={score}/{len(CASES)}" for mode, score in scores.items()))


if __name__ == "__main__":
    try:
        asyncio.run(evaluate())
    except ModelError as error:
        raise SystemExit(str(error)) from None
    except httpx.HTTPError:
        raise SystemExit("로컬 평가 응답을 받지 못했습니다. 모델 실행 상태와 메모리를 확인해 주세요.") from None
