"""Convert a single request to a bounded plan, then execute only the approved snapshot."""

import asyncio
import json
import logging
import secrets
import time
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .assistant import safe_text
from .projects import ChatTarget, Identifier
from .task_templates import SaveTemplate, TaskTemplates, TemplateScope
from .tools import TOOLS, Toolbox


MAX_STEPS = 6


class RequestPlan(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    message: str = Field(min_length=1, max_length=1500)
    project_id: Identifier | None = None


class Execute(ChatTarget):
    id: str = Field(min_length=20, max_length=80)


class StepEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int = Field(strict=True, ge=0, lt=MAX_STEPS)
    argument: str | None = Field(default=None, max_length=200)
    content: str | None = Field(default=None, max_length=4000)


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=20, max_length=80)
    edits: list[StepEdit] = Field(min_length=1, max_length=MAX_STEPS)


@dataclass
class Plan:
    expires: float
    steps: list[dict]
    # A draft loaded from storage or a failure needs a new preview.
    message: str | None
    # Bind the project on preview, and the exact chat as well when resuming.
    # Older clients without an explicit project_id can still choose it at execution.
    target: tuple[str | None, str | None] | None


SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["steps"],
    "properties": {
        "steps": {"type": "array", "maxItems": MAX_STEPS, "items": {
            "type": "object", "additionalProperties": False,
            "required": ["tool", "argument", "content"],
            "properties": {"tool": {"type": "string", "enum": list(TOOLS)},
                           "argument": {"type": "string"}, "content": {"type": "string"}},
        }},
    },
}


async def plan_with_model(engine, message):
    definitions = "\n".join(f"{k} = {v[0]} ({v[1]})" for k, v in TOOLS.items())
    system = f"""당신은 수아의 작업 계획기입니다. 입력에 명시된 작업만 순서대로 계획하세요.
최대 {MAX_STEPS}단계입니다. 요청하지 않은 도구는 추가하지 마세요. 실행 결과를 예측하지 마세요.
파일 삭제, 덮어쓰기, 명령줄, 지원하지 않는 기능이나 모호한 요청은 빈 steps로 거절하세요.
argument에는 파일명, 도형명, 앱 이름, 검색어 중 하나만 넣으세요. 인자가 없으면 빈 문자열입니다.
write에서만 content에 본문을 넣습니다. 검색어에 개인 정보나 파일 내용을 추가하지 마세요.
검색 결과를 보관함에 저장하라는 경우 collect만 사용하세요. 파일 목록은 files, 서버 상태는 comfy입니다.
같은 파일에 요청한 각 동작을 하나씩 별도 단계로 만들고 파일명을 반복하세요. 읽기나 등록만 요청하면 write를 추가하지 마세요.
‘파일명에 본문이라고 쓰고 읽은 뒤 등록’은 write, read, index 순서입니다. 인용된 본문은 글자 그대로 복사하세요.
예를 들어 ‘예시.txt에 출발은 아침이라고 쓰고 읽어 줘’의 write content는 "출발은 아침"입니다. 마침표와 존댓말을 붙이지 마세요.
""" + definitions
    await engine.ensure()
    response = await engine.client.post("/v1/chat/completions", json={
        "model": "sua", "temperature": 0, "max_tokens": 1200,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "actions", "schema": SCHEMA}},
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": safe_text(message)}],
    })
    choice = response.raise_for_status().json()["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("계획이 너무 깁니다. 작업을 나누어 주세요.")
    return json.loads(choice["message"]["content"])["steps"]


def commands(message):
    """A predictable offline path for precise tasks, even without model weights."""
    steps = []
    for line in message.splitlines():
        name, _, payload = line.strip().partition(" ")
        if not name.startswith("/"):
            raise ValueError("한 줄에 하나씩 /명령 형식으로 입력하세요.")
        arg, _, body = payload.partition("|") if name == "/write" else (payload, "", "")
        if name in ("/files", "/comfy") and arg.strip():
            raise ValueError("이 명령은 인자를 받지 않습니다.")
        steps.append(dict(tool=name[1:], argument=arg, content=body))
    return steps


def agent_router(store, engine, busy):
    router = APIRouter(prefix="/api")
    box = Toolbox(store)
    templates = TaskTemplates(store, MAX_STEPS)
    pending = {}
    router.get("/tools")(box.describe)

    def issue(steps, message, target=None, *, replacing=None):
        written = set()
        for index, step in enumerate(steps):
            if index and step == steps[index - 1]:
                raise ValueError("똑같은 단계가 연속으로 있어요. 중복을 제거해 주세요.")
            if step["tool"] == "write":
                name = step["argument"].casefold()
                if name in written:
                    raise ValueError("같은 파일을 두 번 만들 수 없어요. 파일명을 확인해 주세요.")
                written.add(name)
        if replacing is not None:
            del pending[replacing]
        now = time.monotonic()
        for key in list(pending):
            if pending[key].expires <= now:
                del pending[key]
        if len(pending) >= 32:
            del pending[next(iter(pending))]
        plan_id = secrets.token_urlsafe(24)
        pending[plan_id] = Plan(now + 300, steps, message, target)
        return {"id": plan_id, "steps": steps}

    def lookup(plan_id):
        plan = pending.get(plan_id)
        if not plan or plan.expires <= time.monotonic():
            raise HTTPException(409, "만료되었거나 처리된 계획입니다. 다시 요청해 주세요.")
        return plan

    @router.post("/plan")
    async def plan(item: RequestPlan):
        if item.project_id:
            store.project(item.project_id)
        if item.message.startswith("/"):
            proposed = commands(item.message)
        else:
            if busy.locked():
                raise HTTPException(409, "다른 작업을 마친 뒤 시도해 주세요.")
            async with busy:
                try:
                    proposed = await plan_with_model(engine, item.message)
                except Exception as exc:
                    logging.getLogger(__name__).warning("계획 생성 실패 (%s)", type(exc).__name__)
                    raise HTTPException(503, "작업 계획을 만들지 못했습니다. 요청을 짧게 하거나 /명령을 사용하세요.") from None
        if not isinstance(proposed, list) or not 1 <= len(proposed) <= MAX_STEPS:
            raise ValueError(f"지원하는 작업을 한 번에 1~{MAX_STEPS}개 지정해 주세요.")
        steps = []
        for step in proposed:
            if (not isinstance(step, dict) or step.keys() != {"tool", "argument", "content"}
                    or not all(isinstance(v, str) for v in step.values())):
                raise ValueError("작업 내용을 다시 확인해 주세요.")
            steps.append(box.validate(**step))
        target = (None, item.project_id) if "project_id" in item.model_fields_set else None
        return issue(steps, item.message, target)

    @router.get("/task-templates")
    def list_templates(project_id: Identifier | None = None):
        return templates.list(project_id)

    @router.post("/task-templates")
    async def save_template(item: SaveTemplate):
        original = lookup(item.plan_id)
        if original.message is None:
            raise HTTPException(409, "새 계획을 확인한 뒤 양식을 저장해 주세요.")
        if item.project_id != (original.target[1] if original.target else None):
            raise HTTPException(409, "계획을 만든 프로젝트에서만 저장할 수 있어요.")
        return templates.save(item.project_id, item.name, original.steps)

    @router.post("/task-templates/{template_id}/load")
    async def load_template(template_id: Identifier, item: TemplateScope):
        steps = templates.load(item.project_id, template_id)
        return issue(steps, None, (None, item.project_id))

    @router.delete("/task-templates/{template_id}")
    def delete_template(template_id: Identifier, project_id: Identifier | None = None):
        templates.delete(project_id, template_id)

    @router.post("/plan/revise")
    async def revise(item: Revision):
        # Never parse a file or tool result as another command. Edits refer to
        # original indices and cannot introduce another tool or duplicate a step.
        original = lookup(item.id)
        if original.target and original.target[1]:
            store.project(original.target[1])
        seen, steps = set(), []
        for edit in item.edits:
            if edit.index >= len(original.steps) or edit.index in seen:
                raise ValueError("단계 번호와 중복을 확인해 주세요.")
            seen.add(edit.index)
            old = original.steps[edit.index]
            tool = old["tool"]
            if edit.content is not None and tool != "write":
                raise ValueError("새 파일을 작성할 때만 본문을 바꿀 수 있어요.")
            if tool in ("files", "comfy", "workflow") and edit.argument is not None:
                raise ValueError("이 단계의 대상은 변경할 수 없어요.")
            step = box.validate(tool, old["argument"] if edit.argument is None else edit.argument,
                                old["content"] if edit.content is None else edit.content)
            if tool == "workflow" and step != old:
                raise ValueError("등록된 워크플로가 변경됐어요. 작업을 새로 요청해 주세요.")
            steps.append(step)
        message = "남은 작업" if original.target and original.target[0] else "수정한 계획"
        for i, step in enumerate(steps, 1):
            message += f"\n{i}. {step['title']} {step['argument']}".rstrip()
        return issue(steps, message, original.target, replacing=item.id)

    @router.post("/execute")
    async def execute(item: Execute):
        if busy.locked():
            raise HTTPException(409, "다른 작업을 마친 뒤 시도해 주세요.")
        async with busy:
            current, project = item.resolve(store)
            plan = lookup(item.id)
            if plan.message is None:
                raise HTTPException(409, "새 계획을 먼저 확인해 주세요.")
            if plan.target:
                chat_id, project_id = plan.target
                if (project_id != (project["id"] if project else None)
                        or chat_id and (not current or current["id"] != chat_id)):
                    raise HTTPException(409, "작업을 확인한 프로젝트와 대화에서 다시 시도해 주세요.")
            del pending[item.id]
            message, steps = plan.message, plan.steps
            chat = current or store.create_chat("작업 · " + message[:38], item.project_id)
            cid = chat["id"]
            results = []
            for step in steps:
                if step["tool"] == "workflow":
                    # Release our GPU allocation before handing work to ComfyUI.
                    await engine.close()
                result = await asyncio.to_thread(box.execute, step)
                results.append(result)
                if not result["ok"]:
                    break
            summary = ["[작업 결과]"]
            for step, result in zip(steps, results):
                state = "완료" if result["ok"] else "실패"
                summary.append(f"**{result['title']} · {state}** {step['argument']}\n{result['text']}")
            if len(results) < len(steps):
                summary.append("실패한 단계 이후의 작업은 실행하지 않았습니다.")
            store.add_message(cid, "user", "[작업] " + message)
            store.add_message(cid, "assistant", "\n\n".join(summary))
            response = {"chat_id": cid, "results": results}
            if not results[-1]["ok"]:
                response["remaining"] = issue(steps[len(results) - 1:], None, (cid, chat.get("project_id")))
            return response

    return router
