"""Select evidence for the current question with the same rules for preview and chat."""

import re

from fastapi import APIRouter, HTTPException
from pydantic import Field

from .memory import candidate
from .projects import ChatTarget, Identifier


class DocumentQuery(ChatTarget):
    message: str = Field(min_length=1, max_length=4000)
    document_ids: list[Identifier] | None = Field(default=None, min_length=1, max_length=6)

    def check_documents(self, store, project):
        if "\x00" in self.message:
            raise HTTPException(400, "질문에 잘못된 문자가 있습니다.")
        ids = self.document_ids
        if ids is None:
            return
        if len(ids) != len(set(ids)):
            raise HTTPException(422, "같은 문서를 중복 선택할 수 없습니다.")
        allowed = project["document_ids"] if project else {doc["id"] for doc in store.documents()}
        if not set(ids).issubset(allowed):
            raise HTTPException(409, "선택한 문서가 삭제되었거나 프로젝트 범위가 바뀌었어요. 문서를 다시 선택하세요.")

    def matches(self, store, project):
        if self.document_ids:
            return focused_passages(store, self.message, self.document_ids)
        # Auto search should not attach unrelated citations to personal introductions.
        if candidate(self.message) or re.fullmatch(
            r"(?:내|제)\s*(?:별명|닉네임|이름)(?:은|이|을)?\s*(?:뭐야|뭔가요|뭐예요|알려\s*줘|기억해)\s*[?.!]*",
            self.message,
        ):
            return []
        if project:
            return store.search(self.message, document_ids=project["document_ids"])
        return store.search(self.message) if store.documents() else []


def focused_passages(store, query, ids):
    """Keep at least one excerpt per chosen document, even for a generic summary request."""
    groups = store.passages(ids)
    ranked = {key: [] for key in groups}
    for hit in store.search(query, limit=12, document_ids=ids):
        ranked[hit["id"]].append(hit)
    overview = re.search(r"요약|개요|핵심|정리해|summari[sz]e|overview", query, re.IGNORECASE)
    # Spread samples over the document when there is no useful lexical match.
    slots = 12
    for key, parts in groups.items():
        count = min(len(parts), slots)
        sample = [parts[round(i * (len(parts) - 1) / max(1, count - 1))] for i in range(count)]
        ordered = ranked[key]
        if overview:
            ordered = [sample[0], *ordered[:1], sample[-1], *sample, *ordered[1:]]
        elif ordered:
            ordered = [*ordered, *sample]
        else:
            ordered = [sample[0], sample[-1], *sample]
        seen = set()
        ranked[key] = []
        for item in ordered:
            if item["excerpt"] not in seen:
                seen.add(item["excerpt"])
                ranked[key].append(item)
    result = []
    for index in range(slots):
        for items in ranked.values():
            if index < len(items):
                result.append(dict(items[index], ordinal=len(result) + 1))
                if len(result) == slots:
                    return result
    return result


def evidence_router(store):
    router = APIRouter(prefix="/api/documents")

    @router.get("/{doc_id}")
    def read_document(doc_id: Identifier):
        return store.document(doc_id)

    @router.post("/preview")
    def preview(item: DocumentQuery):
        _, project = item.resolve(store)
        item.check_documents(store, project)
        return item.matches(store, project)

    return router
