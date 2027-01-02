"""Manage a private, on-demand llama.cpp server bound to the loopback interface."""

import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

import httpx


DEFAULT_WEIGHTS = "Qwen3-8B-Q4_K_M.gguf"
THINKING_BUDGET = 1024
_PROVIDER_KEYS = {"OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY"}


class ModelError(Exception):
    """A message safe to display in the chat window."""


class _DeepMode:
    """Per-request view of the local server. Never toggle shared engine state."""

    def __init__(self, engine):
        self.engine = engine
        self.context = engine.context
        self.max_reply = engine.max_reply + THINKING_BUDGET

    async def ensure(self):
        await self.engine.ensure()

    async def count(self, messages):
        return await self.engine.count(messages, thinking=True)

    def stream(self, messages):
        return self.engine.stream(messages, thinking=True)


class Engine:
    context = 8192
    max_reply = 1536

    def __init__(self, runtime: Path, *, weights: Path | None = None, mmproj: Path | None = None):
        self.exe = runtime / "llama" / "llama-server.exe"
        default = (runtime / DEFAULT_WEIGHTS).resolve()
        self.weights = (weights or Path(os.environ.get("SUA_MODEL", default))).resolve()
        self.mmproj = mmproj
        self._qwen3 = mmproj is None and self.weights == default
        if self._qwen3:
            self.context = 16384
            self.max_reply = 2048
        self.name = self.weights.stem.replace("-", " ")
        self.mode = "cpu" if mmproj or os.environ.get("SUA_CPU") == "1" else "auto"
        self.process = None
        self.client = None

    @property
    def device(self):
        return "CPU" if self.mode == "cpu" else "CUDA · 자동 배분"

    @property
    def running(self):
        # The process can sleep between requests, so this is not a VRAM reading.
        return self.process is not None and self.process.poll() is None

    async def configure(self, action):
        """Called while holding the app's generation lock. Load lazily on next use."""
        if self.mmproj or action not in ("auto", "cpu", "unload"):
            raise ModelError("이 모델에서는 실행 장치를 변경할 수 없습니다.")
        if action != self.mode:
            await self.close()
            if action != "unload":
                self.mode = action

    @property
    def ready(self):
        return (self.exe.is_file() and self.weights.is_file()
                and (self.mmproj is None or self.mmproj.is_file()))

    @property
    def deep_ready(self):
        return self._qwen3 and self.ready

    def for_mode(self, mode):
        if mode == "fast":
            return self
        if mode == "deep" and self.deep_ready:
            return _DeepMode(self)
        raise ModelError("이 모델에서는 선택한 답변 모드를 사용할 수 없습니다.")

    async def close(self):
        if self.running:
            self.process.terminate()
            await asyncio.to_thread(self.process.wait)
        self.process = None
        if self.client:
            await self.client.aclose()
            self.client = None

    async def ensure(self):
        if not self.ready:
            raise ModelError("모델 또는 실행 파일이 없습니다. setup.cmd를 실행해 주세요.")
        if self.running:
            return
        await self.close()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        secret = secrets.token_urlsafe(32)
        args = [
            str(self.exe), "--model", str(self.weights), "--host", "127.0.0.1", "--port", str(port),
            "--alias", "sua", "--no-webui", "--parallel", "1", "--ctx-size", str(self.context),
            "--batch-size", "256", "--ubatch-size", "128",
            "--sleep-idle-seconds", "180", "--log-disable",
        ]
        if self._qwen3:
            # The chat template selects the mode per request. Keep internal
            # reasoning in its own field so only final text reaches the caller.
            args.extend(["--reasoning", "auto", "--reasoning-format", "deepseek",
                         "--reasoning-budget", str(THINKING_BUDGET)])
        else:
            args.extend(["--reasoning", "off"])
        if self.mmproj:
            args.extend(["--offline", "--mmproj", str(self.mmproj), "--no-mmproj-offload",
                         "--image-max-tokens", "768", "--threads", "6"])
        if self.mode == "cpu":
            args.extend(["--device", "none", "--gpu-layers", "0"])
        else:
            args.extend(["--fit", "on", "--fit-target", "768", "--flash-attn", "on",
                         "--cache-type-k", "q8_0", "--cache-type-v", "q8_0"])
        try:
            env = {k: v for k, v in os.environ.items() if k.upper() not in _PROVIDER_KEYS}
            self.process = subprocess.Popen(
                args, cwd=self.exe.parent, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env={**env, "LLAMA_API_KEY": secret},
            )
            self.client = httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}", timeout=120, trust_env=False,
                headers={"Authorization": "Bearer " + secret},
            )
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and self.process.poll() is None:
                try:
                    response = await self.client.get("/v1/models", timeout=2)
                    if response.is_success:
                        return
                except httpx.TransportError:
                    pass
                await asyncio.sleep(0.25)
            if self.mode == "cpu":
                raise ModelError("CPU에서 모델을 시작할 수 없습니다. 사용 가능한 메모리와 모델 파일을 확인해 주세요.")
            raise ModelError("모델을 시작할 수 없습니다. GPU 메모리를 확보하거나 로컬 모델에서 CPU를 선택해 주세요.")
        except BaseException:
            await self.close()
            raise

    async def count(self, messages, *, thinking=False):
        template = await self.client.post("/apply-template", json={
            "messages": messages, "chat_template_kwargs": {"enable_thinking": thinking},
        })
        prompt = template.raise_for_status().json()["prompt"]
        response = await self.client.post("/tokenize", json={
            "content": prompt, "add_special": True, "parse_special": True,
        })
        return len(response.raise_for_status().json()["tokens"])

    async def stream(self, messages, *, thinking=False):
        # Prefer reproducible descriptions for the separate vision model.
        temperature = 0.6 if thinking else 0.5
        if self.mmproj:
            temperature = 0.0
        payload = {
            "model": "sua", "messages": messages, "stream": True, "temperature": temperature,
            "max_tokens": self.max_reply + (THINKING_BUDGET if thinking else 0),
            "chat_template_kwargs": {"enable_thinking": thinking},
        }
        separated = not thinking
        async with self.client.stream("POST", "/v1/chat/completions", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                event = json.loads(data)
                if "error" in event:
                    raise ModelError("모델이 요청을 처리하지 못했습니다. 입력 길이를 줄여 다시 시도해 주세요.")
                if choices := event.get("choices"):
                    delta = choices[0]["delta"]
                    if delta.get("reasoning_content"):
                        separated = True
                    if text := delta.get("content"):
                        if not separated:
                            if not text.strip():
                                continue
                            raise ModelError("모델의 최종 답변을 구분할 수 없습니다. 빠른 모드로 다시 시도해 주세요.")
                        yield text
                    if choices[0].get("finish_reason") == "length":
                        yield "\n\n[답변 길이 제한에 도달했습니다. 이어서 질문해 주세요.]"
        raise ModelError("응답이 중간에 끊겼습니다. 다시 시도해 주세요.")
