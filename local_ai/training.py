"""Explicit export of selected replies and optional CPU-only LoRA inference."""

import asyncio
import json
from pathlib import Path
import subprocess
from threading import Lock

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .engine import ModelError


_EXPORT_LOCK = Lock()
_INFER = Path(__file__).resolve().parents[1] / "scripts" / "training" / "infer.py"
_INCOMPLETE = ("[응답 실패]", "[응답 중지]", "[답변 길이 제한")


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chat_id: str = Field(pattern="^[0-9a-f]{32}$")
    index: int = Field(ge=1, strict=True)


def _export(path, pair):
    """Append one JSON object. Serialize duplicate checks across request threads."""
    with _EXPORT_LOCK, path.open("a+", encoding="utf-8", newline="\n") as stream:
        stream.seek(0)
        count = 0
        last = ""
        for last in stream:
            line = last.lstrip("\ufeff").strip()
            if not line:
                continue
            prior = json.loads(line)
            if not isinstance(prior, dict) or "messages" not in prior:
                raise ValueError("잘못된 학습 파일입니다.")
            if prior["messages"] == pair:
                raise HTTPException(409, "이미 학습 자료에 추가한 대화입니다.")
            count += 1
        prefix = "\n" if last and not last.endswith("\n") else ""
        stream.write(prefix + json.dumps({"messages": pair}, ensure_ascii=False) + "\n")
    return {"count": count + 1}


def training_router(store):
    router = APIRouter()

    @router.post("/api/dataset")
    def export_pair(item: Selection):
        try:
            history = store.chat(item.chat_id)["messages"]
        except KeyError as exc:
            raise HTTPException(404, "대화를 찾을 수 없습니다.") from exc
        if item.index >= len(history):
            raise HTTPException(404, "답변을 찾을 수 없습니다.")
        user, assistant = history[item.index - 1:item.index + 1]
        if (user["role"] != "user" or assistant["role"] != "assistant"
                or user["content"].startswith("[작업] ") or assistant["content"].startswith("[작업 결과]")
                or any(marker in assistant["content"] for marker in _INCOMPLETE)):
            raise HTTPException(422, "완료된 일반 대화의 질문과 답변만 추가할 수 있습니다.")
        pair = [{"role": m["role"], "content": m["content"]} for m in (user, assistant)]
        try:
            return _export(store.path.parent / "training.jsonl", pair)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "학습 파일의 형식과 쓰기 권한을 확인해 주세요.") from exc

    return router


class AdapterEngine:
    """Run the isolated interpreter per answer and release the model afterwards."""

    name = "Qwen3 0.6B · LoRA"
    device = "CPU"
    context = 4096
    max_reply = 384

    def __init__(self, runtime: Path, adapter: Path):
        self.python = runtime / "training" / ".train-venv" / "Scripts" / "python.exe"
        self.base = runtime / "training" / "base"
        self.adapter = Path(adapter).resolve()
        self.process = None
        self.tokenizer = None

    @property
    def ready(self):
        return (self.python.is_file() and _INFER.is_file()
                and (self.adapter / "adapter_model.safetensors").is_file()
                and all((self.base / name).is_file() for name in
                        ("model.safetensors", "config.json", "tokenizer.json", "tokenizer_config.json")))

    async def ensure(self):
        if not self.ready:
            raise ModelError("setup-training.cmd 설치 상태와 SUA_ADAPTER 경로를 확인해 주세요.")
        if self.tokenizer is None:
            from tokenizers import Tokenizer

            def load():
                return Tokenizer.from_file(str(self.base / "tokenizer.json")).compile()

            self.tokenizer = await asyncio.to_thread(load)

    async def count(self, messages):
        # Reserve framing tokens for each turn and the final assistant prompt.
        texts = [message["content"] for message in messages]
        encodings = self.tokenizer.encode_batch(texts, add_special_tokens=False)
        return 32 + sum(12 + len(row.ids) for row in encodings)

    async def close(self):
        proc = self.process
        if proc is not None and proc.poll() is None:
            proc.kill()
            await asyncio.to_thread(proc.wait)
        self.process = None

    async def stream(self, messages):
        payload = json.dumps({"messages": messages}, ensure_ascii=False).encode("utf-8")
        args = [str(self.python), str(_INFER), "--adapter", str(self.adapter), "--max-tokens", str(self.max_reply)]
        try:
            proc = self.process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            raw, _ = await asyncio.to_thread(proc.communicate, input=payload, timeout=240)
            if proc.returncode or not raw.strip():
                raise ModelError("어댑터 응답에 실패했습니다. 모델 파일과 대화 길이를 확인해 주세요.")
            answer = raw.decode("utf-8")
        except subprocess.TimeoutExpired as exc:
            raise ModelError("어댑터 응답 시간이 초과되었습니다.") from exc
        except (OSError, UnicodeError) as exc:
            raise ModelError("학습용 실행 환경을 확인해 주세요.") from exc
        finally:
            await self.close()
        yield answer
