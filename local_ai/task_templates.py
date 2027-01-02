"""Local file steps only. A template never contains a prompt, result, or approval token."""

import json
import unicodedata
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .projects import Identifier
from .tools import TOOLS


FILE_TOOLS = {"files", "read", "write", "index"}
LIMIT = 32


class TemplateScope(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    project_id: Identifier | None = None


class SaveTemplate(TemplateScope):
    plan_id: str = Field(min_length=20, max_length=80)
    name: str = Field(min_length=1, max_length=60)


class TaskTemplates:
    def __init__(self, store, max_steps):
        self.store = store
        self.max_steps = max_steps
        with store._db(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS task_templates (
                id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
                name TEXT NOT NULL COLLATE NOCASE, step_count INTEGER NOT NULL, steps TEXT NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS templates_by_project ON task_templates(project_id)")

    @staticmethod
    def _scope(db, project_id):
        if project_id and not db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
            raise KeyError(project_id)

    def list(self, project_id):
        with self.store._db() as db:
            self._scope(db, project_id)
            rows = db.execute("""SELECT id, name, step_count FROM task_templates
                                 WHERE project_id IS ? ORDER BY rowid DESC""", (project_id,))
            return [dict(row) for row in rows]

    def save(self, project_id, name, steps):
        name = unicodedata.normalize("NFC", name.strip())
        if not 1 <= len(name) <= 60 or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in name):
            raise ValueError("양식 이름을 한 줄로 60자 이내로 입력해 주세요.")
        if not 1 <= len(steps) <= self.max_steps or any(s["tool"] not in FILE_TOOLS for s in steps):
            raise ValueError("파일 목록·작성·읽기·등록 단계만 작업 양식으로 저장할 수 있어요.")
        snapshot = [{k: s[k] for k in ("tool", "argument", "content")} for s in steps]
        item = dict(id=uuid4().hex, name=name, step_count=len(steps))
        with self.store._db(write=True) as db:
            self._scope(db, project_id)
            if db.execute("SELECT 1 FROM task_templates WHERE project_id IS ? AND name=?",
                          (project_id, name)).fetchone():
                raise ValueError("같은 이름의 작업 양식이 있어요. 다른 이름을 입력해 주세요.")
            if db.execute("SELECT count(*) FROM task_templates WHERE project_id IS ?",
                          (project_id,)).fetchone()[0] >= LIMIT:
                raise ValueError(f"작업 양식은 공간마다 {LIMIT}개까지 저장할 수 있어요.")
            db.execute("""INSERT INTO task_templates(id, project_id, name, step_count, steps)
                          VALUES (?, ?, ?, ?, ?)""",
                       (item["id"], project_id, name, len(steps), json.dumps(snapshot, ensure_ascii=False)))
        return item

    def load(self, project_id, template_id):
        with self.store._db() as db:
            row = db.execute("SELECT steps, step_count FROM task_templates WHERE id=? AND project_id IS ?",
                             (template_id, project_id)).fetchone()
        if not row:
            raise KeyError(template_id)
        # File names may already exist. Defer filesystem validation to the new
        # preview, so the user can correct the destination before approving it.
        try:
            steps = json.loads(row["steps"])
            if not isinstance(steps, list) or not 1 <= len(steps) == row["step_count"] <= self.max_steps:
                raise ValueError
            for step in steps:
                if (not isinstance(step, dict) or step.keys() != {"tool", "argument", "content"}
                        or any(not isinstance(v, str) or "\x00" in v for v in step.values())
                        or step["tool"] not in FILE_TOOLS or len(step["argument"]) > 200
                        or len(step["content"]) > 4000
                        or bool(step["content"]) != (step["tool"] == "write")
                        or bool(step["argument"]) != (step["tool"] != "files")):
                    raise ValueError
                step["title"] = TOOLS[step["tool"]][0]
        except (ValueError, TypeError, RecursionError):
            raise ValueError("저장한 양식을 읽을 수 없어요. 새 계획을 만들어 주세요.") from None
        return steps

    def delete(self, project_id, template_id):
        with self.store._db(write=True) as db:
            if not db.execute("DELETE FROM task_templates WHERE id=? AND project_id IS ?",
                              (template_id, project_id)).rowcount:
                raise KeyError(template_id)
