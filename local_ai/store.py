"""Local chat history, shared memories and Korean/English document retrieval."""

import hashlib
import json
import logging
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np


_DEFAULT_SETTINGS = {
    "tone": "warm",
    "length": "normal",
    "instructions": "",
    "memory_mode": "ask",
    "use_memories": True,
}


_SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL, content TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_chat ON messages(chat_id);
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY, content TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, digest BLOB NOT NULL UNIQUE,
    chunks INTEGER NOT NULL, model TEXT
);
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


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(value, label, maximum):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"빈 입력은 저장할 수 없습니다. {label} 항목을 확인해 주세요.")
    value = value.strip()
    if len(value) > maximum:
        raise ValueError(f"{label} 길이를 {maximum:,}자 이하로 줄여 주세요.")
    if "\x00" in value or re.search(r"[\ud800-\udfff]", value):
        raise ValueError("텍스트를 읽을 수 없습니다. 인코딩을 확인해 주세요.")
    return value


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
            db.executescript(_SCHEMA)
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

    def chats(self):
        return self._rows("SELECT * FROM chats ORDER BY updated_at DESC, rowid DESC")

    def create_chat(self, title):
        title = _text(title, "대화 제목", 120)
        chat_id, now = uuid4().hex, _now()
        with self._db(write=True) as db:
            db.execute("INSERT INTO chats VALUES (?,?,?)", (chat_id, title, now))
        return dict(id=chat_id, title=title, updated_at=now, messages=[])

    def chat(self, chat_id):
        with self._db() as db:
            chat = db.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone()
            if chat is None:
                raise KeyError(chat_id)
            messages = {}
            for row in db.execute("""
                SELECT m.id, m.role, m.content, s.doc_id, d.name, s.excerpt, s.ordinal
                FROM messages m LEFT JOIN sources s ON s.message_id=m.id
                LEFT JOIN documents d ON d.id=s.doc_id
                WHERE m.chat_id=? ORDER BY m.id, s.rowid
            """, (chat_id,)):
                message = messages.setdefault(row["id"], dict(role=row["role"], content=row["content"], sources=[]))
                if row["doc_id"]:
                    message["sources"].append(dict(id=row["doc_id"], name=row["name"],
                                                   excerpt=row["excerpt"], ordinal=row["ordinal"]))
            return dict(chat, messages=list(messages.values()))

    def delete_chat(self, chat_id):
        self._delete("chats", chat_id)

    def add_message(self, chat_id, role, content, sources=None):
        if role not in ("user", "assistant"):
            raise ValueError("메시지 역할을 확인해 주세요.")
        content = _text(content, "메시지", 64_000)
        with self._db(write=True) as db:
            if not db.execute("UPDATE chats SET updated_at=? WHERE id=?", (_now(), chat_id)).rowcount:
                raise KeyError(chat_id)
            message_id = db.execute("INSERT INTO messages(chat_id,role,content) VALUES (?,?,?)",
                                    (chat_id, role, content)).lastrowid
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
            raise ValueError("기억은 최대 12개까지 저장할 수 있습니다.")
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
            if len(existing) >= 12:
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
            for i, part in enumerate(parts):
                vector = vectors[i].tobytes() if vectors is not None else None
                chunk_id = db.execute("INSERT INTO chunks(doc_id,excerpt,vector) VALUES (?,?,?)",
                                      (doc_id, part, vector)).lastrowid
                db.execute("INSERT INTO terms(rowid,words) VALUES (?,?)",
                           (chunk_id, " ".join(_terms(name + " " + part))))
        return dict(id=doc_id, name=name, chunks=len(parts))

    def delete_document(self, doc_id):
        self._delete("documents", doc_id)

    def search(self, query, limit=4):
        if not query.strip() or limit <= 0:
            return []
        words = list(dict.fromkeys(_terms(query)))[:64]
        if not words:
            return []
        match = " OR ".join(f'"{word}"' for word in words)
        vector = self._vectors([query], query=True) if self.embed else None
        scores = {}
        with self._db() as db:
            if match:
                rows = db.execute("SELECT rowid FROM terms WHERE terms MATCH ? ORDER BY rank LIMIT ?",
                                  (match, limit * 5))
                for rank, (chunk_id,) in enumerate(rows):
                    scores[chunk_id] = 1 / (5 + rank)
            if vector is not None:
                is_e5 = "e5" in self.embed.name.lower()
                semantic = []
                for chunk_id, blob, length in db.execute("""
                    SELECT c.id, c.vector, length(c.excerpt) FROM chunks c JOIN documents d ON c.doc_id=d.id
                    WHERE d.model=?
                """, (self.embed.name,)):
                    # Very short greetings score highly even on unrelated E5
                    # queries. Lexical matches are always retained independently.
                    threshold = (0.9 if length < 10 else 0.8) if is_e5 else 0.45
                    stored = np.frombuffer(blob, dtype=np.float32)
                    if stored.shape == vector[0].shape:
                        similarity = float(stored @ vector[0])
                        if similarity >= threshold:
                            semantic.append((similarity, chunk_id))
                # Reciprocal rank fusion avoids comparing BM25 and cosine scales.
                best = max(semantic, default=(0, None))[0]
                for rank, (similarity, chunk_id) in enumerate(sorted(semantic, reverse=True)[:limit * 5]):
                    if similarity < best - 0.035:
                        break
                    scores[chunk_id] = scores.get(chunk_id, 0) + 1 / (5 + rank)
            results = []
            for chunk_id in sorted(scores, key=scores.get, reverse=True)[:limit]:
                row = db.execute("""
                    SELECT d.id, d.name, c.excerpt FROM chunks c JOIN documents d ON c.doc_id=d.id
                    WHERE c.id=?
                """, (chunk_id,)).fetchone()
                results.append(dict(row, ordinal=len(results) + 1))
            return results
