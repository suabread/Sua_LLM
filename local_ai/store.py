"""Local chat history, shared memories and Korean/English document retrieval."""

import hashlib
import json
import logging
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np

from .memory import MEMORY_LIMIT


_DEFAULT_SETTINGS = {
    "tone": "warm",
    "length": "normal",
    "instructions": "",
    "memory_mode": "ask",
    "use_memories": True,
}


_SCHEMA = """
PRAGMA journal_mode=WAL;
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    instructions TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS chat_context (
    chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
    automatic INTEGER NOT NULL, pins TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL, content TEXT NOT NULL, model_tag TEXT
);
CREATE INDEX IF NOT EXISTS messages_by_chat ON messages(chat_id);
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY, content TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, digest BLOB NOT NULL UNIQUE,
    chunks INTEGER NOT NULL, model TEXT
);
CREATE TABLE IF NOT EXISTS document_bodies (
    doc_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    content TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_documents (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    PRIMARY KEY (project_id, doc_id)
);
CREATE INDEX IF NOT EXISTS projects_by_doc ON project_documents(doc_id);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    excerpt TEXT NOT NULL, vector BLOB
);
CREATE INDEX IF NOT EXISTS chunks_by_doc ON chunks(doc_id);
CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(words);
CREATE TRIGGER IF NOT EXISTS remove_terms AFTER DELETE ON chunks BEGIN
    DELETE FROM terms WHERE rowid=old.id;
END;
CREATE TABLE IF NOT EXISTS sources (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    excerpt TEXT NOT NULL, ordinal INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sources_by_message ON sources(message_id);
"""


class ProjectConflict(ValueError):
    """The form was opened against a different project revision."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _next_update(previous):
    # updated_at doubles as a revision token. Clocks can tick coarsely or go back.
    after = datetime.fromisoformat(previous) + timedelta(microseconds=1)
    return max(datetime.now(timezone.utc), after).isoformat()


def _project_row(db, project_id):
    row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        raise KeyError(project_id)
    return row


def _project_data(db, row):
    ids = db.execute("SELECT doc_id FROM project_documents WHERE project_id=? ORDER BY rowid",
                     (row["id"],))
    return dict(row, document_ids=[doc_id for (doc_id,) in ids])


def _check_project(db, project_id, expected_updated_at):
    current = _project_row(db, project_id)
    if current["updated_at"] != expected_updated_at:
        raise ProjectConflict("프로젝트가 변경되었습니다. 최신 내용을 확인해 주세요.")
    return current


def _metadata(row):
    item = dict(id=row["id"], title=row["title"], updated_at=row["updated_at"],
                pinned=bool(row["pinned"]), archived=bool(row["archived"]))
    if row["project_id"] is not None:
        item["project_id"] = row["project_id"]
    return item


def _chat_row(db, chat_id, expected_project_id=...):
    row = db.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone()
    if row is None:
        raise KeyError(chat_id)
    # An explicit None checks for a general chat. Older callers omit the check.
    if expected_project_id is not ... and row["project_id"] != expected_project_id:
        raise ProjectConflict("대화의 프로젝트가 바뀌었습니다. 대화를 다시 열어 주세요.")
    return row


def _context(db, chat_id):
    row = db.execute("SELECT automatic,pins,revision FROM chat_context WHERE chat_id=?", (chat_id,)).fetchone()
    if not row:
        return dict(automatic=True, pins=[], revision=0)
    return dict(automatic=bool(row["automatic"]), pins=json.loads(row["pins"]), revision=row["revision"])


def _set_context(db, chat_id, automatic, pins, revision):
    db.execute("""
        INSERT INTO chat_context(chat_id,automatic,pins,revision) VALUES (?,?,?,?)
        ON CONFLICT(chat_id) DO UPDATE SET automatic=excluded.automatic,pins=excluded.pins,revision=excluded.revision
    """, (chat_id, automatic, json.dumps(sorted(pins)), revision))


def _insert_chat(db, title, project_id):
    if project_id is not None:
        _project_row(db, project_id)
    chat_id = uuid4().hex
    db.execute("INSERT INTO chats(id,title,updated_at,project_id) VALUES (?,?,?,?)",
               (chat_id, title, _now(), project_id))
    return chat_id


def _text(value, label, maximum):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"빈 입력은 저장할 수 없습니다. {label} 항목을 확인해 주세요.")
    value = value.strip()
    if len(value) > maximum:
        raise ValueError(f"{label} 길이를 {maximum:,}자 이하로 줄여 주세요.")
    if "\x00" in value or re.search(r"[\ud800-\udfff]", value):
        raise ValueError("텍스트를 읽을 수 없습니다. 인코딩을 확인해 주세요.")
    return value


def _save_project(db, project_id, name, instructions, document_ids, previous=None):
    name = unicodedata.normalize("NFC", _text(name, "프로젝트 이름", 60))
    if not isinstance(instructions, str):
        raise ValueError("프로젝트 지침은 텍스트로 입력해 주세요.")
    instructions = _text(instructions, "프로젝트 지침", 1200) if instructions.strip() else ""
    if (not isinstance(document_ids, (list, tuple)) or len(document_ids) > 128
            or not all(isinstance(doc_id, str) and doc_id for doc_id in document_ids)
            or len(set(document_ids)) != len(document_ids)):
        raise ValueError("중복 없이 문서를 선택해 주세요.")
    if document_ids:
        existing = {row[0] for row in db.execute("SELECT id FROM documents")}
        for doc_id in document_ids:
            if doc_id not in existing:
                raise KeyError(doc_id)
    if db.execute("SELECT 1 FROM projects WHERE name=? AND id<>?", (name, project_id)).fetchone():
        raise ValueError("같은 이름의 프로젝트가 이미 있습니다.")
    if previous is None:
        db.execute("INSERT INTO projects(id, name, instructions, updated_at) VALUES (?,?,?,?)",
                   (project_id, name, instructions, _now()))
    else:
        db.execute("UPDATE projects SET name=?, instructions=?, updated_at=? WHERE id=?",
                   (name, instructions, _next_update(previous["updated_at"]), project_id))
        db.execute("DELETE FROM project_documents WHERE project_id=?", (project_id,))
    db.executemany("INSERT INTO project_documents(project_id, doc_id) VALUES (?,?)",
                   [(project_id, doc_id) for doc_id in document_ids])
    return _project_data(db, _project_row(db, project_id))


def _chunks(text):
    # Keep some overlap for answers spanning paragraph or chunk boundaries.
    start = 0
    while start < len(text):
        end = min(start + 500, len(text))
        if end < len(text):
            for separator in ("\n", " "):
                split = text.rfind(separator, start + 300, end)
                if split != -1:
                    end = split
                    break
        if excerpt := text[start:end].strip():
            yield excerpt
        if end == len(text):
            break
        start = end - 64


_PARTICLE = re.compile(
    r"(?<=..)(?:에서는|으로는|에게|에서|으로|까지|부터|인가요|입니다|이야|은|는|이|가|을|를|에|의|로|과|와|도|만|야)$"
)
_FILLER = set((
    "무엇 무엇인가요 뭐야 뭔가요 알려 알려줘 알려주세요 대한 대해 찾아줘 찾아주세요 해줘 문서 내용 자료 "
    "은 는 이 가 을 를 에 의 로 과 와 야 입니다 주세요 하세요 세요 해줘 안녕하세요 뭐 언제 어디 어떤 있나요 "
    "a an the of to in is i and for what where when are how"
).split())


def _terms(text):
    # SQLite's default tokenizer treats a Korean word with its particle as one
    # term. Also index the stem and adjacent syllables for compound nouns.
    for word in re.findall(r"[가-힣]+|[^\W_가-힣]+", unicodedata.normalize("NFKC", text).casefold()):
        stem = _PARTICLE.sub("", word)
        if stem in _FILLER or word in _FILLER:
            continue
        yield word
        if word != stem:
            yield stem
        if len(stem) > 2 and "가" <= stem[0] <= "힣":
            for i in range(len(stem) - 1):
                pair = stem[i:i + 2]
                if pair not in _FILLER:
                    yield pair


class Store:
    def __init__(self, path: Path, embed=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.embed = embed
        with self._db() as db:
            # executescript commits the initial BEGIN. The script starts a new
            # write transaction so schema checks and migrations remain atomic.
            db.executescript(_SCHEMA)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(chats)")}
            if "pinned" not in columns:
                db.execute("ALTER TABLE chats ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            if "archived" not in columns:
                db.execute("ALTER TABLE chats ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
            if "project_id" not in columns:
                db.execute("ALTER TABLE chats ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE SET NULL")
            db.execute("CREATE INDEX IF NOT EXISTS chats_by_project ON chats(project_id)")
            if "model_tag" not in {row["name"] for row in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN model_tag TEXT")
            if "ordinal" not in {row["name"] for row in db.execute("PRAGMA table_info(sources)")}:
                db.execute("ALTER TABLE sources ADD COLUMN ordinal INTEGER")
                db.execute("""UPDATE sources SET ordinal = (
                    SELECT count(*) FROM sources x WHERE x.message_id=sources.message_id
                    AND x.rowid<=sources.rowid)""")

    @contextmanager
    def _db(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                # Serialize read-check-write sequences, including quota checks.
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    def _rows(self, sql):
        with self._db() as db:
            return [dict(row) for row in db.execute(sql)]

    def _delete(self, table, item_id):
        with self._db(write=True) as db:
            if not db.execute(f"DELETE FROM {table} WHERE id=?", (item_id,)).rowcount:
                raise KeyError(item_id)

    def settings(self):
        with self._db() as db:
            row = db.execute("SELECT payload FROM settings WHERE id=1").fetchone()
        return _DEFAULT_SETTINGS | (json.loads(row["payload"]) if row else {})

    def save_settings(self, settings: dict) -> dict:
        if not isinstance(settings, dict) or settings.keys() != _DEFAULT_SETTINGS.keys():
            raise ValueError("설정 항목을 확인해 주세요.")
        values = settings.copy()
        for key, default in _DEFAULT_SETTINGS.items():
            if not isinstance(values[key], type(default)):
                raise ValueError("설정 값의 형식을 확인해 주세요.")
            if isinstance(default, str):
                value = values[key].strip()
                values[key] = "" if key == "instructions" and not value else _text(value, "설정", 600)
        with self._db(write=True) as db:
            db.execute("""INSERT INTO settings(id, payload) VALUES (1, ?)
                          ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
                       (json.dumps(values, ensure_ascii=False),))
        return values

    def projects(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM projects ORDER BY updated_at DESC, rowid DESC")
            return [_project_data(db, row) for row in rows]

    def project(self, project_id):
        with self._db() as db:
            return _project_data(db, _project_row(db, project_id))

    def create_project(self, name, instructions, document_ids):
        with self._db(write=True) as db:
            if db.execute("SELECT count(*) FROM projects").fetchone()[0] >= 32:
                raise ValueError("프로젝트는 최대 32개까지 저장할 수 있습니다.")
            return _save_project(db, uuid4().hex, name, instructions, document_ids)

    def update_project(self, project_id, name, instructions, document_ids, expected_updated_at):
        with self._db(write=True) as db:
            previous = _check_project(db, project_id, expected_updated_at)
            return _save_project(db, project_id, name, instructions, document_ids, previous)

    def delete_project(self, project_id, expected_updated_at):
        with self._db(write=True) as db:
            _check_project(db, project_id, expected_updated_at)
            db.execute("DELETE FROM projects WHERE id=?", (project_id,))

    def chats(self, q: str = ""):
        if not q.strip():
            rows = self._rows("SELECT * FROM chats ORDER BY pinned DESC, updated_at DESC, rowid DESC")
            return [_metadata(row) for row in rows]
        q = _text(q, "검색어", 120)
        literal = q.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        # SQLite's LIKE folds ASCII case only. Use the same rule to locate
        # the matching excerpt, keeping complete message bodies off the wire.
        locate = re.compile(re.escape(q), re.IGNORECASE | re.ASCII)
        results = []
        with self._db() as db:
            rows = db.execute("""
                SELECT c.*, hit.content AS matched
                FROM chats c LEFT JOIN messages hit
                    ON c.title NOT LIKE :pattern ESCAPE '!' AND hit.id = (
                        SELECT m.id FROM messages m WHERE m.chat_id=c.id
                        AND m.content LIKE :pattern ESCAPE '!' ORDER BY m.id LIMIT 1
                    )
                WHERE c.title LIKE :pattern ESCAPE '!' OR hit.id IS NOT NULL
                ORDER BY c.pinned DESC, c.updated_at DESC, c.rowid DESC
            """, {"pattern": f"%{literal}%"})
            for row in rows:
                item = _metadata(row)
                if text := row["matched"]:
                    match = locate.search(text)
                    start, end = max(0, match.start() - 20), match.end() + 25
                    item["snippet"] = ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")
                results.append(item)
        return results

    def create_chat(self, title, project_id=None):
        title = _text(title, "대화 제목", 120)
        with self._db(write=True) as db:
            chat_id = _insert_chat(db, title, project_id)
            return dict(_metadata(_chat_row(db, chat_id)), messages=[])

    def save_comparison(self, question, answer, model_tag, project_id):
        """Commit only the chosen pair, including its original model and project."""
        question = _text(question, "질문", 4000)
        answer = _text(answer, "답변", 64000)
        with self._db(write=True) as db:
            chat_id = _insert_chat(db, " ".join(question.split())[:40], project_id)
            db.executemany("INSERT INTO messages(chat_id,role,content,model_tag) VALUES (?,?,?,?)",
                           [(chat_id, "user", question, None), (chat_id, "assistant", answer, model_tag)])
        return self.chat(chat_id)

    def move_chat(self, chat_id, project_id, *, expected_project_id=...):
        with self._db(write=True) as db:
            _chat_row(db, chat_id, expected_project_id)
            if project_id is not None:
                _project_row(db, project_id)
            db.execute("UPDATE chats SET project_id=? WHERE id=?", (project_id, chat_id))
            return _metadata(_chat_row(db, chat_id))

    def update_chat(self, chat_id, *, title=None, pinned=None, archived=None):
        if pinned and archived:
            raise ValueError("고정과 보관을 동시에 설정할 수 없습니다.")
        with self._db(write=True) as db:
            row = _chat_row(db, chat_id)
            title = row["title"] if title is None else _text(title, "대화 제목", 120)
            if archived:
                pinned = False
            if pinned:
                archived = False
            pinned = row["pinned"] if pinned is None else pinned
            archived = row["archived"] if archived is None else archived
            db.execute("UPDATE chats SET title=?, pinned=?, archived=? WHERE id=?",
                       (title, pinned, archived, chat_id))
            return _metadata(_chat_row(db, chat_id))

    def fork_chat(self, chat_id, count, *, project_id=...):
        if type(count) is not int or count < 0 or count % 2:
            raise ValueError("질문과 답변 한 쌍을 기준으로 분기해 주세요.")
        with self._db(write=True) as db:
            original = _chat_row(db, chat_id, project_id)
            if count > db.execute("SELECT count(*) FROM messages WHERE chat_id=?", (chat_id,)).fetchone()[0]:
                raise ValueError("분기 위치가 대화 범위를 벗어났습니다.")
            # Put the number first so even truncated sidebar labels are distinct.
            title = re.sub(r"^분기 [0-9]+ · ", "", original["title"])
            used = {row[0] for row in db.execute("SELECT title FROM chats WHERE title LIKE '분기 %'")}
            number = 1
            while (label := f"분기 {number} · {title}"[:120].rstrip()) in used:
                number += 1
            branch = _insert_chat(db, label, original["project_id"])
            context = _context(db, chat_id)
            pins = [i for i in context["pins"] if i + 1 < count]
            if pins or not context["automatic"]:
                _set_context(db, branch, context["automatic"], pins, 1)
            rows = db.execute("SELECT id, role FROM messages WHERE chat_id=? ORDER BY id LIMIT ?",
                              (chat_id, count))
            for index, row in enumerate(rows):
                if row["role"] != ("user" if index % 2 == 0 else "assistant"):
                    raise ValueError("질문과 답변이 짝을 이룬 대화만 분기할 수 있습니다.")
                new_id = db.execute("""
                    INSERT INTO messages(chat_id, role, content, model_tag)
                    SELECT ?, role, content, model_tag FROM messages WHERE id=?
                """, (branch, row["id"])).lastrowid
                # Deleted documents can leave gaps in the original citations.
                db.execute("""
                    INSERT INTO sources(message_id, doc_id, excerpt, ordinal)
                    SELECT ?, doc_id, excerpt, ordinal FROM sources WHERE message_id=? ORDER BY rowid
                """, (new_id, row["id"]))
        return self.chat(branch)

    def chat(self, chat_id):
        with self._db() as db:
            chat = _chat_row(db, chat_id)
            messages = {}
            for row in db.execute("""
                SELECT m.id, m.role, m.content, m.model_tag, s.doc_id, d.name, s.excerpt, s.ordinal
                FROM messages m LEFT JOIN sources s ON s.message_id=m.id
                LEFT JOIN documents d ON d.id=s.doc_id
                WHERE m.chat_id=? ORDER BY m.id, s.rowid
            """, (chat_id,)):
                message = messages.setdefault(row["id"], dict(role=row["role"], content=row["content"], sources=[]))
                if row["model_tag"]:
                    message["model_tag"] = row["model_tag"]
                if row["doc_id"]:
                    message["sources"].append(dict(id=row["doc_id"], name=row["name"],
                                                   excerpt=row["excerpt"], ordinal=row["ordinal"]))
            result = dict(_metadata(chat), messages=list(messages.values()))
            context = _context(db, chat_id)
            if context["revision"]:
                result["context"] = context
            return result

    def update_context(self, chat_id, *, project_id, revision, count, automatic, pins):
        """Message positions are stable within an append-only chat. Never copy user text."""
        from .history import completed_pair

        if len(pins) > 3 or any(type(i) is not int or not 0 <= i < count - 1 for i in pins):
            raise ValueError("완료된 질문을 최대 3개까지 선택하세요.")
        if len(set(pins)) != len(pins):
            raise ValueError("같은 질문을 두 번 고정할 수 없어요.")
        with self._db(write=True) as db:
            _chat_row(db, chat_id, project_id)
            current = _context(db, chat_id)
            n = db.execute("SELECT count(*) FROM messages WHERE chat_id=?", (chat_id,)).fetchone()[0]
            if current["revision"] != revision or n != count:
                raise ProjectConflict("대화나 고정 설정이 바뀌었어요. 대화를 다시 열어 주세요.")
            for index in pins:
                pair = db.execute("""
                    SELECT role,content,model_tag FROM messages WHERE chat_id=? ORDER BY id LIMIT 2 OFFSET ?
                """, (chat_id, index)).fetchall()
                if not completed_pair(dict(pair[0]), dict(pair[1])) or len(pair[0]["content"]) > 1000:
                    raise ValueError("로컬 대화에서 답변이 끝난 1,000자 이내 질문만 고정할 수 있어요.")
            if automatic != current["automatic"] or sorted(pins) != current["pins"]:
                _set_context(db, chat_id, automatic, pins, revision + 1)
            return _context(db, chat_id)

    def delete_chat(self, chat_id):
        self._delete("chats", chat_id)

    def add_message(self, chat_id, role, content, sources=None, *, model_tag=None):
        if role not in ("user", "assistant"):
            raise ValueError("메시지 역할을 확인해 주세요.")
        content = _text(content, "메시지", 64_000)
        with self._db(write=True) as db:
            if not db.execute("""
                UPDATE chats SET updated_at=?, archived=CASE WHEN ?='user' THEN 0 ELSE archived END
                WHERE id=?
            """, (_now(), role, chat_id)).rowcount:
                raise KeyError(chat_id)
            message_id = db.execute("INSERT INTO messages(chat_id,role,content,model_tag) VALUES (?,?,?,?)",
                                    (chat_id, role, content, model_tag)).lastrowid
            for ordinal, source in enumerate(sources or (), 1):
                # A document might have been removed while the model was generating.
                excerpt = _text(source["excerpt"], "발췌문", 500)
                db.execute("INSERT INTO sources SELECT ?, id, ?, ? FROM documents WHERE id=?",
                           (message_id, excerpt, ordinal, source["id"]))

    def memories(self):
        return self._rows("SELECT * FROM memories ORDER BY rowid DESC")

    def add_memory(self, content):
        result = self.learn_memory(content, None, auto=True)
        if result is None:
            raise ValueError("이미 저장된 기억입니다.")
        if result["status"] == "full":
            raise ValueError(f"기억은 최대 {MEMORY_LIMIT}개까지 저장할 수 있습니다.")
        return dict(id=result["id"], content=result["content"])

    def update_memory(self, item_id: str, content: str) -> dict:
        content = _text(content, "기억", 300)
        with self._db(write=True) as db:
            try:
                updated = db.execute("UPDATE memories SET content=? WHERE id=?", (content, item_id))
            except sqlite3.IntegrityError as error:
                raise ValueError("이미 저장된 기억입니다.") from error
            if not updated.rowcount:
                raise KeyError(item_id)
        return dict(id=item_id, content=content)

    def learn_memory(self, content: str, slot: str | None, *, auto: bool) -> dict | None:
        """Check both manual and learned records under one lock. Never replace a fact."""
        content = _text(content, "기억", 300)
        with self._db(write=True) as db:
            existing = {row["content"] for row in db.execute("SELECT content FROM memories")}
            if content in existing:
                return None
            if slot and any(text.startswith(slot) for text in existing):
                return dict(status="conflict", content=content)
            if len(existing) >= MEMORY_LIMIT:
                return dict(status="full", content=content)
            if not auto:
                return dict(status="suggest", content=content)
            item_id = uuid4().hex
            db.execute("INSERT INTO memories(id, content) VALUES (?, ?)", (item_id, content))
        return dict(status="saved", content=content, id=item_id)

    def delete_memory(self, item_id):
        self._delete("memories", item_id)

    def documents(self):
        return self._rows("SELECT id, name, chunks FROM documents ORDER BY rowid DESC")

    def document(self, doc_id):
        """Never claim to reconstruct original whitespace from overlapping legacy excerpts."""
        with self._db() as db:
            row = db.execute("""
                SELECT d.id, d.name, b.content FROM documents d
                LEFT JOIN document_bodies b ON b.doc_id=d.id WHERE d.id=?
            """, (doc_id,)).fetchone()
            if row is None:
                raise KeyError(doc_id)
            if row["content"] is not None:
                return dict(row, legacy=False)
            excerpts = db.execute("SELECT excerpt FROM chunks WHERE doc_id=? ORDER BY id", (doc_id,))
            return dict(row, legacy=True, content="\n\n".join(x[0] for x in excerpts))

    def passages(self, doc_ids):
        """Load only the explicitly selected documents, in the user's selection order."""
        with self._db() as db:
            result = {}
            for doc_id in doc_ids:
                rows = db.execute("""
                    SELECT d.id, d.name, c.excerpt FROM chunks c JOIN documents d ON d.id=c.doc_id
                    WHERE c.doc_id=? ORDER BY c.id
                """, (doc_id,))
                parts = [dict(row) for row in rows]
                if not parts:
                    raise KeyError(doc_id)
                result[doc_id] = parts
            return result

    def _vectors(self, texts, *, query=False):
        if self.embed is None:
            return None
        try:
            encoded = self.embed.encode(texts, query=query)
            vectors = np.asarray(encoded, dtype=np.float32)
            if vectors.ndim != 2 or vectors.shape[0] != len(texts) or not np.isfinite(vectors).all():
                raise ValueError("Invalid embedding matrix")
            return vectors
        except Exception as error:
            logging.getLogger(__name__).warning("키워드 검색만 사용합니다 (%s).", type(error).__name__)
            return None

    def add_document(self, name, content):
        name = _text(name, "문서 이름", 255)
        content = _text(content, "문서 내용", 200_000)
        digest = hashlib.sha256(content.encode()).digest()
        doc_id = uuid4().hex
        parts = list(_chunks(content))
        # Never hold SQLite's writer lock during model inference.
        vectors = self._vectors(parts)
        model = self.embed.name if vectors is not None else None
        with self._db(write=True) as db:
            if db.execute("SELECT count(*) FROM documents").fetchone()[0] >= 128:
                raise ValueError("문서는 최대 128개까지 저장할 수 있습니다.")
            if not db.execute("INSERT OR IGNORE INTO documents VALUES (?,?,?,?,?)",
                              (doc_id, name, digest, len(parts), model)).rowcount:
                raise ValueError("같은 내용의 문서가 이미 있습니다.")
            db.execute("INSERT INTO document_bodies(doc_id,content) VALUES (?,?)", (doc_id, content))
            for i, part in enumerate(parts):
                vector = vectors[i].tobytes() if vectors is not None else None
                chunk_id = db.execute("INSERT INTO chunks(doc_id,excerpt,vector) VALUES (?,?,?)",
                                      (doc_id, part, vector)).lastrowid
                db.execute("INSERT INTO terms(rowid,words) VALUES (?,?)",
                           (chunk_id, " ".join(_terms(name + " " + part))))
        return dict(id=doc_id, name=name, chunks=len(parts))

    def delete_document(self, doc_id):
        with self._db(write=True) as db:
            linked = db.execute("""
                SELECT p.id, p.updated_at FROM projects p JOIN project_documents pd ON p.id=pd.project_id
                WHERE pd.doc_id=?
            """, (doc_id,)).fetchall()
            if not db.execute("DELETE FROM documents WHERE id=?", (doc_id,)).rowcount:
                raise KeyError(doc_id)
            # Cascading link removal also invalidates open project edit forms.
            db.executemany("UPDATE projects SET updated_at=? WHERE id=?",
                           [(_next_update(stamp), project_id) for project_id, stamp in linked])

    def search(self, query, limit=4, *, document_ids=None):
        if not query.strip() or limit <= 0:
            return []
        # Exclude unrelated chunks before the keyword limit and semantic cutoff.
        ids = () if document_ids is None else tuple(document_ids)
        if document_ids is not None and not ids:
            return []
        scope = " AND c.doc_id IN (" + ",".join("?" for _ in ids) + ")" if ids else ""
        words = list(dict.fromkeys(_terms(query)))[:64]
        if not words:
            return []
        from .retrieval import identifiers, select, semantic_ranks

        codes = set(list(dict.fromkeys(identifiers(query)))[:8])
        for code in sorted(codes):
            parts = list(_terms(code))
            if len(parts) > 1:
                words.append(" ".join(parts))
        match = " OR ".join(f'"{word}"' for word in words)
        vector = self._vectors([query], query=True) if self.embed else None
        scores = {}
        pool = limit * 5
        with self._db() as db:
            if vector is not None:
                # Read-only mapping for this scan; SQLite may cap or disable it.
                db.execute("PRAGMA mmap_size=134217728")
            join = " JOIN chunks c ON c.id=terms.rowid" if ids else ""
            rows = db.execute(f"SELECT terms.rowid FROM terms{join} WHERE terms MATCH ?{scope} ORDER BY rank LIMIT ?",
                              (match, *ids, pool))
            for rank, (chunk_id,) in enumerate(rows):
                scores[chunk_id] = 1 / (5 + rank)
            if vector is not None and vector.size:
                is_e5 = "e5" in self.embed.name.lower()
                length = "length(c.excerpt)" if is_e5 else "0"
                rows = db.execute(f"""
                    SELECT c.id, c.vector, {length} FROM chunks c
                    WHERE c.doc_id IN (SELECT id FROM documents WHERE model=?)
                    AND typeof(c.vector)='blob' AND length(c.vector)=?{scope}
                """, (self.embed.name, vector[0].nbytes, *ids))
                for chunk_id, score in semantic_ranks(rows, vector[0], is_e5, pool):
                    scores[chunk_id] = scores.get(chunk_id, 0) + score
            if not scores:
                return []
            placeholders = ",".join("?" for _ in scores)
            rows = db.execute(f"""
                SELECT c.id, d.id, d.name, c.excerpt FROM chunks c JOIN documents d ON c.doc_id=d.id
                WHERE c.id IN ({placeholders})
            """, tuple(scores))
            return select(rows, scores, codes, limit)
