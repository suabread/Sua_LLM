"""Generate independent previews. Only an explicitly chosen result becomes a chat."""

import asyncio
from contextlib import aclosing
import json
import secrets
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .assistant import safe_text
from .cloud import stream_cloud
from .engine import ModelError
from .projects import Identifier
from .providers import Remote


PREVIEW_TTL = 30 * 60
MAX_PREVIEWS = 32


class Comparison(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    message: str = Field(min_length=1, max_length=4000)
    project_id: Identifier | None = None
    mode: Literal["fast", "deep"] = "fast"
    remote: Remote | None = None


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)


def _event(kind, **data):
    return json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n"


class _PreviewResponse(StreamingResponse):
    """Observe disconnects even when no tokens are available to send yet."""

    def __init__(self, stream, busy):
        super().__init__(stream, media_type="application/x-ndjson")
        self.busy = busy

    async def __call__(self, scope, receive, send):
        if self.busy.locked():
            raise HTTPException(409, "다른 작업이 끝난 후 비교해 주세요.")
        async with self.busy, aclosing(self.body_iterator):
            sending = asyncio.create_task(self.stream_response(send))
            closed = asyncio.create_task(self.listen_for_disconnect(receive))
            try:
                await asyncio.wait((sending, closed), return_when=asyncio.FIRST_COMPLETED)
                if sending.done():
                    await sending
            except OSError:
                # ASGI 2.4 can report a closed connection directly from send().
                return
            finally:
                sending.cancel()
                closed.cancel()
                await asyncio.gather(sending, closed, return_exceptions=True)


def comparison_router(store, engine, providers, busy):
    router = APIRouter(prefix="/api")
    pending = {}

    def discard(token):
        if entry := pending.pop(token, None):
            entry[0].cancel()

    def remember(question, answer, tag, project_id):
        # Keep only the immutable result and destination, never the request or key.
        if len(pending) >= MAX_PREVIEWS:
            discard(next(iter(pending)))
        token = secrets.token_urlsafe(32)
        timer = asyncio.get_running_loop().call_later(PREVIEW_TTL, pending.pop, token, None)
        pending[token] = (timer, question, answer, tag, project_id)
        return token

    @router.post("/compare")
    async def compare(item: Comparison):
        if "\x00" in item.message:
            raise HTTPException(400, "질문에 잘못된 문자가 있습니다.")
        if item.project_id:
            store.project(item.project_id)
        remote = item.remote
        if remote:
            if item.mode != "fast" or remote.history_length is not None:
                raise HTTPException(422, "외부 모델 비교에는 이번 질문만 보낼 수 있습니다.")
            key = providers.authorize(remote)
            tag = remote.tag
        else:
            if not engine.ready:
                raise HTTPException(503, "로컬 모델을 설치하려면 setup.cmd를 실행해 주세요.")
            if item.mode == "deep" and not getattr(engine, "deep_ready", False):
                raise HTTPException(422, "현재 로컬 모델은 심층 사고를 지원하지 않아요.")
            selected = engine.for_mode("deep") if item.mode == "deep" else engine
            tag = "local:" + item.mode

        async def preview():
            yield _event("start", model_tag=tag)
            try:
                messages = [{"role": "user", "content": item.message if remote else safe_text(item.message)}]
                if remote:
                    stream = stream_cloud(remote.provider, remote.model, key, messages)
                else:
                    await selected.ensure()
                    if await selected.count(messages) + selected.max_reply + 32 > selected.context:
                        raise ModelError("모델의 문맥 한도를 넘었습니다. 질문을 줄여 주세요.")
                    stream = selected.stream(messages)
                parts, length = [], 0
                async with aclosing(stream):
                    async for text in stream:
                        length += len(text)
                        if length > 64_000 or "\x00" in text:
                            raise ModelError("답변의 길이나 형식을 확인할 수 없습니다. 다시 시도해 주세요.")
                        parts.append(text)
                        yield _event("token", text=text)
                answer = "".join(parts).strip()
                if not answer:
                    raise ModelError("빈 답변을 받았습니다. 질문을 바꾸어 다시 시도해 주세요.")
                token = remember(item.message, answer, tag, item.project_id)
                yield _event("done", id=token)
            except ModelError as error:
                yield _event("error", detail=str(error))
            except Exception:
                yield _event("error", detail="비교 답변을 만들지 못했습니다. 다시 시도해 주세요.")

        return _PreviewResponse(preview(), busy)

    @router.post("/compare/save")
    async def save(item: Selection):
        entry = pending.get(item.id)
        if not entry or entry[0].when() <= asyncio.get_running_loop().time():
            discard(item.id)
            raise HTTPException(409, "만료되었거나 이미 사용한 비교 답변입니다. 다시 비교해 주세요.")
        # No await between lookup and consumption. A failed save remains retryable.
        chat = store.save_comparison(*entry[1:])
        discard(item.id)
        return chat

    @router.delete("/compare")
    async def forget(x_sua_comparison: str = Header(max_length=100)):
        discard(x_sua_comparison)

    return router
