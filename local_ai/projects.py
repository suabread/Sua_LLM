"""Project settings and chat destinations shared by replies and approved actions."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field


Identifier = Annotated[str, Field(pattern="^[0-9a-f]{32}$")]


class ChatTarget(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    chat_id: Identifier | None = None
    project_id: Identifier | None = None

    def resolve(self, store):
        chat = store.chat(self.chat_id) if self.chat_id else None
        project_id = chat.get("project_id") if chat else self.project_id
        # Older clients only send a chat ID. An explicit null means general chat.
        if "project_id" in self.model_fields_set and project_id != self.project_id:
            raise HTTPException(409, "대화의 프로젝트가 바뀌었습니다. 대화를 다시 열어 주세요.")
        return chat, store.project(project_id) if project_id else None


class Project(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    instructions: str = Field(default="", max_length=1200)
    document_ids: list[Identifier] = Field(default_factory=list, max_length=128)


class ProjectUpdate(Project):
    updated_at: str = Field(min_length=1, max_length=64)


class Move(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: Identifier | None
    expected_project_id: Identifier | None = None


def projects_router(store, busy):
    router = APIRouter(prefix="/api")
    router.get("/projects")(store.projects)

    @router.get("/projects/{project_id}")
    def get_project(project_id: Identifier):
        return store.project(project_id)

    def check_idle():
        if busy.locked():
            raise HTTPException(409, "진행 중인 작업이 끝난 후 프로젝트를 변경해 주세요.")

    @router.post("/projects")
    def create(item: Project):
        return store.create_project(item.name, item.instructions, item.document_ids)

    @router.put("/projects/{project_id}")
    async def update(project_id: Identifier, item: ProjectUpdate):
        check_idle()
        return store.update_project(project_id, item.name, item.instructions, item.document_ids, item.updated_at)

    @router.delete("/projects/{project_id}")
    async def delete(project_id: Identifier, updated_at: str = Query(min_length=1, max_length=64)):
        check_idle()
        store.delete_project(project_id, updated_at)

    @router.put("/chats/{chat_id}/project")
    async def move(chat_id: Identifier, item: Move):
        check_idle()
        return store.move_chat(chat_id, **item.model_dump(exclude_unset=True))

    return router
