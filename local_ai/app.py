"""Loopback-only HTTP API and static web client."""

import asyncio
from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .assistant import prepare
from .engine import Engine, ModelError
from .store import Store


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"
LOG = logging.getLogger("uvicorn.error")


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Question(Input):
    message: str = Field(min_length=1, max_length=4000)
    chat_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    use_docs: bool = True


class Memory(Input):
    content: str = Field(min_length=1, max_length=300)


class Document(Input):
    name: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=200_000)


def load_store(path: Path):
    try:
        from .embedding import Embedder
        embedder = Embedder(RUNTIME / "embedding")
    except Exception as error:
        LOG.warning("문서 검색을 키워드 모드로 시작합니다 (%s).", type(error).__name__)
        embedder = None
    return Store(path, embedder)


def event(kind, **data):
    return json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n"


def create_app(store=None, engine=None):
    store = store or load_store(ROOT / "data" / "sua.sqlite3")
    engine = engine or Engine(RUNTIME)
    generating = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await engine.close()

    app = FastAPI(lifespan=lifespan, openapi_url=None)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if (not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", host)
                or (origin and origin != "http://" + host)
                or request.headers.get("sec-fetch-site") == "cross-site"):
            return JSONResponse({"detail": "로컬 앱에서만 접근할 수 있습니다."}, 403)
        if request.method == "POST":
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "JSON 요청이 필요합니다."}, 415)
            length = request.headers.get("content-length", "")
            if not length.isdigit() or len(length) > 8 or int(length) > 2_000_000:
                return JSONResponse({"detail": "요청 크기를 확인해 주세요."}, 413)
        response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        })
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        return JSONResponse({"detail": "입력 형식이나 글자 수를 확인해 주세요."}, 422)

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"detail": "해당 항목을 찾을 수 없습니다."}, 404)

    @app.exception_handler(ValueError)
    async def bad_value(request, error):
        return JSONResponse({"detail": str(error)}, 400)

    @app.get("/")
    async def index():
        return FileResponse(ROOT / "web" / "index.html")

    app.mount("/assets", StaticFiles(directory=ROOT / "web"))

    @app.get("/api/status")
    async def status():
        return dict(app="Sua_LLM", model=engine.name, ready=engine.ready, device=engine.device,
                    embedding=store.embed is not None,
                    detail="로컬 모델 준비 완료" if engine.ready else "setup.cmd를 실행해 주세요.")

    app.get("/api/chats")(store.chats)
    app.get("/api/chats/{chat_id}")(store.chat)
    app.get("/api/memories")(store.memories)
    app.get("/api/documents")(store.documents)
    app.delete("/api/memories/{item_id}")(store.delete_memory)
    app.delete("/api/documents/{doc_id}")(store.delete_document)

    @app.delete("/api/chats/{chat_id}")
    async def delete_chat(chat_id: str):
        if generating.locked():
            raise HTTPException(409, "응답이 끝난 후 대화를 삭제해 주세요.")
        store.delete_chat(chat_id)

    @app.post("/api/memories")
    def remember(item: Memory):
        return store.add_memory(item.content)

    @app.post("/api/documents")
    def index_document(item: Document):
        return store.add_document(item.name, item.content)

    @app.post("/api/chat")
    async def chat(item: Question, request: Request):
        if generating.locked():
            raise HTTPException(409, "다른 대화에 답변 중입니다. 잠시 후 다시 시도해 주세요.")
        if not engine.ready:
            raise HTTPException(503, "모델을 설치하려면 setup.cmd를 실행해 주세요.")
        if "\x00" in item.message:
            raise HTTPException(400, "메시지에 잘못된 문자가 있습니다.")
        history = store.chat(item.chat_id)["messages"] if item.chat_id else []
        await generating.acquire()

        async def reply():
            chat_id, sources, output = None, [], []
            try:
                matches = []
                if item.use_docs and store.documents():
                    matches = await asyncio.to_thread(store.search, item.message)
                await engine.ensure()
                messages, sources = await prepare(engine, item.message, history, store.memories(), matches)
                if await request.is_disconnected():
                    return
                chat_id = item.chat_id or store.create_chat(" ".join(item.message.split())[:40])["id"]
                store.add_message(chat_id, "user", item.message)
                yield event("start", chat_id=chat_id, sources=sources)
                async for text in engine.stream(messages):
                    if await request.is_disconnected():
                        return
                    output.append(text)
                    yield event("token", text=text)
                if not "".join(output).strip():
                    raise ModelError("빈 답변을 받았습니다. 질문을 바꾸어 다시 시도해 주세요.")
                store.add_message(chat_id, "assistant", "".join(output), sources)
                chat_id = None
                yield event("done")
            except Exception as error:
                LOG.warning("응답 실패 (%s)", type(error).__name__)
                detail = str(error) if isinstance(error, ModelError) else "로컬 모델 응답에 실패했습니다. 다시 시도해 주세요."
                if chat_id:
                    store.add_message(chat_id, "assistant", "".join(output) + " [응답 실패]", sources)
                    chat_id = None
                yield event("error", detail=detail)
            finally:
                generating.release()
                if chat_id:
                    store.add_message(chat_id, "assistant", "".join(output) + " [응답 중지]", sources)

        return StreamingResponse(reply(), media_type="application/x-ndjson")

    return app
