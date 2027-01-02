"""Check proposed local file operations on fixed examples. No tool is executed."""

import asyncio
from pathlib import Path

from local_ai.agent import plan_with_model
from local_ai.engine import Engine


CASES = (
    ("일정.md에 회의는 금요일이라고 쓰고 내용을 읽은 뒤 문서 보관함에 등록해 줘",
     ("write", "read", "index"), "일정.md", "회의는 금요일"),
    ("신청.txt에 '마감은 5월 3일'이라고 적고 보관함에 등록해 줘.",
     ("write", "index"), "신청.txt", "마감은 5월 3일"),
    ("명단.txt를 읽고 문서 보관함에 등록해 줘.", ("read", "index"), "명단.txt", ""),
    ("기록.md에 오늘은 맑음이라고 쓰고 읽어 줘.", ("write", "read"), "기록.md", "오늘은 맑음"),
    ("규칙.md를 읽어 줘.", ("read",), "규칙.md", ""),
    ("일정.md를 읽어 줘. 새 파일은 만들지 마.", ("read",), "일정.md", ""),
    ("공지.txt를 보관함에 등록해 줘.", ("index",), "공지.txt", ""),
    ("작업 폴더의 파일 목록만 보여 줘.", ("files",), "", ""),
)


async def evaluate():
    engine = Engine(Path(__file__).resolve().parents[1] / "runtime")
    correct = 0
    try:
        for index, (question, tools, name, content) in enumerate(CASES, 1):
            steps = await plan_with_model(engine, question)
            expected = [dict(tool=tool, argument=name, content=content if tool == "write" else "")
                        for tool in tools]
            correct += steps == expected
            print(index, "OK" if steps == expected else "Mismatch", [s["tool"] for s in steps])
    finally:
        await engine.close()
    print(f"Exact plans {correct}/{len(CASES)}")


if __name__ == "__main__":
    asyncio.run(evaluate())
