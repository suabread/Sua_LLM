"""Local notes with immutable snapshots and optimistic revision checks."""

from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .store import Store, _now


MAX_NOTES = 128
KEEP_VERSIONS = 20
MAX_REVISION = 2**63 - 1


class Note(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    content: str = Field(max_length=64_000)
    format: Literal["markdown", "code"]

    @field_validator("title", "content")
    @classmethod
    def valid_text(cls, value):
        if "\x00" in value:
            raise ValueError("텍스트에 잘못된 문자가 있습니다.")
        return value


class Edit(Note):
    revision: int = Field(strict=True, ge=1, le=MAX_REVISION)


def _current(db, note_id):
    row = db.execute("""
        SELECT n.id, v.title, v.content, v.format, v.revision, v.updated_at
        FROM notes n JOIN note_versions v ON v.note_id=n.id AND v.revision=n.revision
        WHERE n.id=?
    """, (note_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "노트를 찾을 수 없습니다.")
    return dict(row)


def _check_revision(db, note_id, revision):
    current = _current(db, note_id)
    if current["revision"] != revision:
        raise HTTPException(409, "다른 곳에서 노트가 변경되었습니다. 최신 버전을 확인해 주세요.")
    return current


def _save(db, note_id, note, revision):
    # Keep the text only in the snapshot table, including the current version.
    db.execute("""
        INSERT INTO notes(id, revision) VALUES (?, ?)
        ON CONFLICT(id) DO UPDATE SET revision=excluded.revision
    """, (note_id, revision))
    db.execute("""
        INSERT INTO note_versions(note_id, revision, title, content, format, updated_at)
        VALUES (?,?,?,?,?,?)
    """, (note_id, revision, note.title, note.content, note.format, _now()))
    db.execute("DELETE FROM note_versions WHERE note_id=? AND revision<=?",
               (note_id, revision - KEEP_VERSIONS))
    return _current(db, note_id)


def notes_router(store: Store) -> APIRouter:
    # Both tables are installed in a single transaction without touching chats.
    with store._db(write=True) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY, revision INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS note_versions (
                note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL,
                title TEXT NOT NULL, content TEXT NOT NULL,
                format TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (note_id, revision)
            )
        """)

    router = APIRouter(prefix="/api/notes")

    @router.get("")
    def list_notes(q: str = Query(default="", max_length=120)):
        if "\x00" in q:
            raise HTTPException(422, "검색어를 확인해 주세요.")
        text = q.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        with store._db() as db:
            rows = db.execute("""
                SELECT n.id, v.title, v.format, v.revision, v.updated_at
                FROM notes n JOIN note_versions v ON v.note_id=n.id AND v.revision=n.revision
                WHERE v.title LIKE :query ESCAPE '!' OR v.content LIKE :query ESCAPE '!'
                ORDER BY v.updated_at DESC, v.rowid DESC
            """, {"query": f"%{text}%"})
            return [dict(row) for row in rows]

    @router.post("")
    def create_note(note: Note):
        with store._db(write=True) as db:
            if db.execute("SELECT count(*) FROM notes").fetchone()[0] >= MAX_NOTES:
                raise HTTPException(409, f"노트는 최대 {MAX_NOTES}개까지 저장할 수 있습니다.")
            return _save(db, uuid4().hex, note, 1)

    @router.get("/{note_id}")
    def get_note(note_id: str):
        with store._db() as db:
            return _current(db, note_id)

    @router.put("/{note_id}")
    def update_note(note_id: str, note: Edit):
        with store._db(write=True) as db:
            current = _check_revision(db, note_id, note.revision)
            if all(current[key] == getattr(note, key) for key in ("title", "content", "format")):
                return current
            return _save(db, note_id, note, note.revision + 1)

    @router.get("/{note_id}/versions")
    def list_versions(note_id: str):
        with store._db() as db:
            rows = db.execute("""
                SELECT note_id AS id, title, format, revision, updated_at
                FROM note_versions WHERE note_id=? ORDER BY revision DESC
            """, (note_id,)).fetchall()
            if not rows:
                raise HTTPException(404, "노트를 찾을 수 없습니다.")
            return [dict(row) for row in rows]

    @router.get("/{note_id}/versions/{revision}")
    def get_version(note_id: str, revision: int = Path(ge=1, le=MAX_REVISION)):
        with store._db() as db:
            row = db.execute("""
                SELECT note_id AS id, title, content, format, revision, updated_at
                FROM note_versions WHERE note_id=? AND revision=?
            """, (note_id, revision)).fetchone()
            if row is None:
                raise HTTPException(404, "해당 노트 버전을 찾을 수 없습니다.")
            return dict(row)

    @router.delete("/{note_id}")
    def delete_note(note_id: str, revision: int = Query(ge=1, le=MAX_REVISION)):
        with store._db(write=True) as db:
            _check_revision(db, note_id, revision)
            db.execute("DELETE FROM notes WHERE id=?", (note_id,))

    return router
