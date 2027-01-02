"""Loopback-only HTTP API and static web client."""

import asyncio
from contextlib import aclosing, asynccontextmanager
import json
import logging
import os
from pathlib import Path
import re
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .agent import agent_router
from .assistant import automatic_mode, prepare_context
from .calculation import calculate
from .cloud import stream_cloud
from .comparison import comparison_router
from .engine import Engine, ModelError
from .evidence import DocumentQuery, evidence_router
from .extract import router as extract_router
from .media import media_router
from .memory import candidate, select_memories
from .multistep import solve
from .notes import notes_router
from .projects import Identifier, projects_router
from .providers import Providers, Remote, previous_turns
from .recap import recap, relevant_recap
from .review import draft_for_review, inspect_answer
from .revision import revision_router
from .store import ProjectConflict, Store
from .streaming import GenerationResponse, until_disconnect
from .training import AdapterEngine, training_router


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"
LOG = logging.getLogger("uvicorn.error")


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Question(DocumentQuery):
    use_docs: bool = True
    mode: Literal["fast", "deep", "auto", "review"] = "fast"
    remote: Remote | None = None
    context_revision: int | None = Field(default=None, ge=0, strict=True)
    history_count: int | None = Field(default=None, ge=0, strict=True)


class ContextUpdate(Input):
    project_id: Identifier | None
    count: int = Field(ge=0, strict=True)
    revision: int = Field(ge=0, strict=True)
    automatic: StrictBool
    pins: list[Annotated[int, Field(ge=0, strict=True)]] = Field(max_length=3)


class RuntimeAction(Input):
    action: Literal["auto", "cpu", "unload", "warm"]


class ChatUpdate(Input):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    pinned: StrictBool | None = None
    archived: StrictBool | None = None


class ChatFork(Input):
    count: int = Field(ge=0, multiple_of=2, strict=True)
    project_id: Identifier | None = None


class Memory(Input):
    content: str = Field(min_length=1, max_length=300)


class Settings(Input):
    tone: Literal["warm", "clear", "casual"]
    length: Literal["short", "normal", "long"]
    instructions: str = Field(max_length=600)
    memory_mode: Literal["ask", "auto", "off"]
    use_memories: StrictBool


def learn(store, message, mode):
    """A completed answer remains valid if the optional memory write fails."""
    if mode == "off":
        return {}
    try:
        fact = candidate(message)
        if not fact or mode != store.settings()["memory_mode"]:
            return {}
        result = store.learn_memory(*fact, auto=mode == "auto")
        return {"memory": result} if result else {}
    except Exception as error:
        LOG.warning("기억 처리 실패 (%s)", type(error).__name__)
        return {"memory": {"status": "failed", "content": ""}}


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


async def calculated_reply(answer):
    yield answer


def _check_piece(size, text):
    size += len(text)
    if size > 64_000 or "\x00" in text or re.search(r"[\ud800-\udfff]", text):
        raise ModelError("답변의 길이나 형식을 확인할 수 없습니다. 다시 시도해 주세요.")
    return size


def _partial(parts, marker):
    return "".join(parts)[:64_000 - len(marker)] + marker


def create_app(store=None, engine=None, *, provider_keys=None):
    store = store or load_store(ROOT / "data" / "sua.sqlite3")
    engine = engine or Engine(RUNTIME)
    planner = engine
    if isinstance(engine, Engine) and (path := os.getenv("SUA_ADAPTER")):
        engine = AdapterEngine(RUNTIME, Path(path))
    generating = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await engine.close()
            if planner is not engine:
                await planner.close()

    app = FastAPI(lifespan=lifespan, openapi_url=None, version="1.10.0")
    providers = Providers(provider_keys)
    app.include_router(providers.router(engine))
    app.include_router(comparison_router(store, engine, providers, generating))
    app.include_router(evidence_router(store))
    app.include_router(extract_router)
    app.include_router(projects_router(store, generating))
    app.include_router(notes_router(store))
    app.include_router(revision_router(engine, generating))
    app.include_router(agent_router(store, planner, generating))
    app.include_router(media_router())
    app.include_router(training_router(store))

    @app.middleware("http")
    async def protect(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if (not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", host)
                or (origin and origin != "http://" + host)
                or request.headers.get("sec-fetch-site") == "cross-site"):
            return JSONResponse({"detail": "로컬 앱에서만 접근할 수 있습니다."}, 403)
        if request.method in ("POST", "PUT", "PATCH"):
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "JSON 요청이 필요합니다."}, 415)
            length = request.headers.get("content-length", "")
            large = ("/api/vision", "/api/transcribe", "/api/documents/extract")
            limit = 12_000_000 if request.url.path in large else 2_000_000
            if not length.isdigit() or len(length) > 8 or int(length) > limit:
                return JSONResponse({"detail": "요청 크기를 확인해 주세요."}, 413)
        response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                       "media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        })
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        return JSONResponse({"detail": "입력 형식이나 글자 수를 확인해 주세요."}, 422)

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"detail": "해당 항목을 찾을 수 없습니다."}, 404)

    @app.exception_handler(ProjectConflict)
    async def stale(request, error):
        return JSONResponse({"detail": str(error)}, 409)

    @app.exception_handler(ValueError)
    async def bad_value(request, error):
        return JSONResponse({"detail": str(error)}, 400)

    @app.get("/")
    async def index():
        return FileResponse(ROOT / "web" / "index.html")

    app.mount("/assets", StaticFiles(directory=ROOT / "web"))

    managed = isinstance(engine, Engine) and engine.mmproj is None

    @app.get("/api/status")
    async def status():
        runtime = None
        if managed:
            runtime = dict(mode=engine.mode, running=engine.running, busy=generating.locked(), context=engine.context)
        return dict(app="Sua_LLM", version=app.version, model=engine.name, ready=engine.ready, device=engine.device,
                    embedding=store.embed is not None, runtime=runtime,
                    detail="로컬 모델 준비 완료" if engine.ready else "setup.cmd를 실행해 주세요.")

    @app.post("/api/runtime")
    async def configure_runtime(item: RuntimeAction, request: Request):
        if not managed:
            raise HTTPException(422, "이 모델은 실행 장치 변경을 지원하지 않습니다.")
        if generating.locked():
            raise HTTPException(409, "진행 중인 작업을 마치거나 중지한 뒤 다시 시도해 주세요.")
        async with generating:
            try:
                if item.action == "warm":
                    await until_disconnect(engine.ensure(), request.receive)
                else:
                    await engine.configure(item.action)
            except ModelError as error:
                raise HTTPException(503, str(error)) from None
            except OSError:
                raise HTTPException(503, "추론 엔진을 제어하지 못했습니다. 상태를 다시 확인해 주세요.") from None
        return await status()

    @app.get("/api/chats")
    def chats(q: str = Query(default="", max_length=120)):
        return store.chats(q)

    @app.patch("/api/chats/{chat_id}")
    def update_chat(chat_id: str, item: ChatUpdate):
        fields = item.model_dump(exclude_unset=True)
        if not fields or None in fields.values() or (item.pinned and item.archived):
            raise HTTPException(422, "변경할 대화 제목이나 고정·보관 상태를 확인해 주세요.")
        return store.update_chat(chat_id, **fields)

    @app.post("/api/chats/{chat_id}/fork")
    def fork_chat(chat_id: str, item: ChatFork):
        return store.fork_chat(chat_id, **item.model_dump(exclude_unset=True))

    @app.put("/api/chats/{chat_id}/context")
    async def update_context(chat_id: Identifier, item: ContextUpdate):
        if generating.locked():
            raise HTTPException(409, "답변이 끝난 뒤 이 대화의 설정을 바꿔 주세요.")
        return store.update_context(chat_id, **item.model_dump())

    @app.get("/api/chats/{chat_id}/external-context")
    def external_context(chat_id: Identifier):
        history = store.chat(chat_id)["messages"]
        tag = history[-1].get("model_tag") if history else None
        return dict(model_tag=tag, history_length=len(history), turns=previous_turns(history, tag))

    @app.get("/api/chats/{chat_id}/recap")
    def chat_recap(chat_id: Identifier):
        chat = store.chat(chat_id)
        return dict(messages=chat["messages"], project_id=chat.get("project_id"),
                    context=chat.get("context"), recap=recap(chat["messages"]))

    app.get("/api/settings")(store.settings)
    app.get("/api/chats/{chat_id}")(store.chat)
    app.get("/api/memories")(store.memories)
    app.get("/api/documents")(store.documents)
    app.delete("/api/memories/{item_id}")(store.delete_memory)
    app.delete("/api/documents/{doc_id}")(store.delete_document)

    @app.put("/api/settings")
    async def save_settings(value: Settings):
        return store.save_settings(value.model_dump())

    @app.put("/api/memories/{item_id}")
    def update_memory(item_id: str, item: Memory):
        return store.update_memory(item_id, item.content)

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
    async def chat(item: Question):
        busy_detail = "다른 대화에 답변 중입니다. 잠시 후 다시 시도해 주세요."
        if generating.locked():
            raise HTTPException(409, busy_detail)
        if not item.remote and not engine.ready:
            raise HTTPException(503, "모델을 설치하려면 setup.cmd를 실행해 주세요.")
        if "\x00" in item.message:
            raise HTTPException(400, "메시지에 잘못된 문자가 있습니다.")
        current, project = item.resolve(store)
        if item.document_ids and (item.remote or not item.use_docs):
            raise HTTPException(422, "선택 문서로 답하려면 로컬 모델과 문서 참조를 사용하세요.")
        item.check_documents(store, project)
        history = current["messages"] if current else []
        context = current.get("context", {}) if current else {}
        remote = item.remote
        selected = engine
        calculation = None
        if remote:
            if item.mode != "fast":
                raise HTTPException(422, "외부 모델과 로컬 답변 모드를 함께 사용할 수 없어요.")
            key = providers.authorize(remote)
            outgoing = remote.messages(item.message, history)
            tag = remote.tag
        else:
            if item.document_ids:
                history = []
                context = {}
            elif ((item.context_revision is not None and item.context_revision != context.get("revision", 0))
                  or (item.history_count is not None and item.history_count != len(history))):
                raise HTTPException(409, "다른 탭에서 대화나 고정 설정이 바뀌었어요. 대화를 다시 열어 주세요.")
            mode = item.mode
            if mode == "auto":
                if not project and not item.document_ids:
                    calculation = calculate(item.message, history) or solve(item.message)
                mode = "calc" if calculation else automatic_mode(item.message, history)
            if mode in ("deep", "review"):
                if not getattr(engine, "deep_ready", False):
                    raise HTTPException(422, "현재 로컬 모델은 심층 사고를 지원하지 않아요.")
                selected = engine.for_mode("deep")
            tag = "local:" + mode
            settings = store.settings()
            if project:
                settings.update(instructions=project["instructions"], use_memories=False, memory_mode="off")
            if item.document_ids:
                settings.update(use_memories=False, memory_mode="off")

        conditions = []

        async def local_input():
            matches = []
            if item.use_docs:
                try:
                    matches = await asyncio.to_thread(item.matches, store, project)
                except KeyError:
                    raise ModelError("선택한 문서가 삭제되었어요. 문서를 다시 선택하세요.") from None
            await selected.ensure()
            if history and context.get("automatic", True):
                items = await asyncio.to_thread(recap, history)
                conditions.extend(relevant_recap(item.message, items))
            memories = select_memories(item.message, store.memories()) if settings["use_memories"] else []
            return await prepare_context(selected, item.message, history, memories, matches, settings,
                                         focused=bool(item.document_ids), deep=mode in ("deep", "review"),
                                         context=context, conditions=conditions, automatic=item.mode == "auto")

        async def reply():
            chat_id, sources, output, recalled, earlier = None, [], [], [], []
            try:
                if remote:
                    stream = stream_cloud(remote.provider, remote.model, key, outgoing)
                elif calculation:
                    stream = calculated_reply(calculation)
                else:
                    messages, sources, recalled, earlier = await local_input()
                    if item.mode == "review":
                        yield event("phase", phase="draft")
                        reference = None
                        if not project and not sources and not item.document_ids:
                            reference = calculate(item.message, []) or solve(item.message)
                        messages = await draft_for_review(selected, engine, messages, len(sources),
                                                          reference=reference)
                        yield event("phase", phase="review")
                        stream = engine.stream(messages)
                    else:
                        stream = selected.stream(messages)
                async with aclosing(stream):
                    # Authentication errors must leave the prompt editable and
                    # avoid creating an empty transcript or a spurious turn.
                    first, size = "", 0
                    if remote or item.mode == "review":
                        prefix = []
                        async for chunk in stream:
                            size = _check_piece(size, chunk)
                            prefix.append(chunk)
                            if chunk.strip():
                                first = "".join(prefix)
                                break
                        if not first.strip():
                            raise ModelError("외부 모델에서 답변을 받지 못했어요." if remote else "검토 답변이 비어 있어요.")
                    chat_id = item.chat_id or store.create_chat(" ".join(item.message.split())[:40], item.project_id)["id"]
                    store.add_message(chat_id, "user", item.message)
                    yield event("start", chat_id=chat_id, sources=sources, model_tag=tag)
                    if first:
                        output.append(first)
                        yield event("token", text=first)
                    async for text in stream:
                        size = _check_piece(size, text)
                        output.append(text)
                        yield event("token", text=text)
                if not "".join(output).strip():
                    raise ModelError("빈 답변을 받았습니다. 질문을 바꾸어 다시 시도해 주세요.")
                store.add_message(chat_id, "assistant", "".join(output), sources, model_tag=tag)
                chat_id = None
                details = {} if remote or calculation else learn(store, item.message, settings["memory_mode"])
                if recalled:
                    details["recalled"] = recalled
                if earlier:
                    details["earlier"] = earlier
                if conflicts := [c for c in conditions if c["status"] == "conflict"]:
                    details["conflicts"] = conflicts
                if item.mode == "review":
                    details["review"] = inspect_answer("".join(output), len(sources))
                yield event("done", **details)
            except Exception as error:
                LOG.warning("응답 실패 (%s)", type(error).__name__)
                detail = str(error) if isinstance(error, ModelError) else "로컬 모델 응답에 실패했습니다. 다시 시도해 주세요."
                if chat_id:
                    store.add_message(chat_id, "assistant", _partial(output, " [응답 실패]"), sources)
                    chat_id = None
                yield event("error", detail=detail)
            finally:
                if chat_id:
                    store.add_message(chat_id, "assistant", _partial(output, " [응답 중지]"), sources)

        return GenerationResponse(reply(), generating, busy_detail)

    return app
