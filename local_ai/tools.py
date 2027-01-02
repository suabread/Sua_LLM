"""Small allowlist of actions. Model output never becomes a command line."""

import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
from uuid import uuid4

import httpx

from .search import search


TOOLS = {
    "files": ("파일 목록", "작업 폴더 파일명 조회. 인자 없음"),
    "read": ("파일 읽기", "작업 폴더의 TXT 또는 MD 파일명"),
    "write": ("새 파일 작성", "새 TXT 또는 MD 파일명. content에 저장할 본문을 작성. 덮어쓰기 불가"),
    "index": ("파일을 보관함에 추가", "작업 폴더의 TXT 또는 MD 파일명"),
    "launch": ("프로그램 열기", "메모장, 계산기, 작업 폴더 중 하나"),
    "search": ("웹 검색", "검색어만 입력. DuckDuckGo, 실패하면 한국어 위키백과로 검색어 전송"),
    "collect": ("검색 결과를 보관함에 추가", "웹 검색어. 검색 요약과 출처 URL까지 저장"),
    "blender": ("Blender 장면 만들기", "구, 원기둥, 도넛, 정육면체 중 하나. 새 .blend 파일 생성"),
    "comfy": ("ComfyUI 상태 확인", "로컬 서버와 대기열 조회. 인자 없음"),
    "workflow": ("ComfyUI 작업 등록", "관리자가 등록한 API 워크플로 JSON 파일명. 설정 그대로 대기열에 제출"),
}
APPS = {"메모장": "notepad.exe", "계산기": "calc.exe", "작업 폴더": "explorer.exe"}
SHAPES = ("구", "원기둥", "도넛", "정육면체")


def _file(folder: Path, name: str, extensions=(".md", ".txt")):
    if (not re.fullmatch(r"[\w가-힣][\w가-힣 .()-]{0,119}", name)
            or PureWindowsPath(name).is_reserved() or Path(name).suffix.lower() not in extensions):
        raise ValueError("하위 경로나 특수문자 없이 허용된 확장자의 파일명을 입력해 주세요.")
    p = folder / name
    if p.is_symlink() or p.resolve().parent != folder.resolve() or (p.exists() and p.stat().st_nlink != 1):
        raise ValueError("연결된 파일에는 접근할 수 없습니다.")
    return p


def _read(p: Path):
    if not p.is_file():
        raise ValueError("지정한 파일이 없습니다.")
    with p.open("rb") as stream:
        data = stream.read(800_004)
    if len(data) > 800_003 or b"\x00" in data:
        raise ValueError("UTF-8 텍스트 파일 크기를 확인해 주세요.")
    return data.decode("utf-8-sig")


def _scene(folder, shape):
    base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
    found = sorted(base.glob("Blender */blender.exe"))
    if not found and not os.getenv("SUA_BLENDER"):
        raise ValueError("Blender 설치 경로를 찾지 못했습니다. SUA_BLENDER를 설정해 주세요.")
    binary = Path(os.getenv("SUA_BLENDER") or found[-1])
    target = folder / f"Sua-{uuid4().hex[:12]}.blend"
    args = [str(binary), "--background", "--factory-startup", "--disable-autoexec",
            "--python-exit-code", "1", "--python", str(Path(__file__).with_name("blender_scene.py")),
            "--", shape, str(target)]
    subprocess.run(args, check=True, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not target.is_file() or target.stat().st_size < 100:
        raise ValueError("Blender 결과 파일을 확인할 수 없습니다.")
    return f"새 장면을 만들었습니다. {target.name} ({shape})"


def _comfy(graph=None):
    port = int(os.getenv("SUA_COMFY_PORT", "8188"))
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10) as client:
        if graph is not None:
            response = client.post("/prompt", json={"prompt": graph, "client_id": uuid4().hex})
            return "대기열에 등록했습니다. 작업 ID " + response.raise_for_status().json()["prompt_id"]
        info = client.get("/system_stats").raise_for_status().json()["system"]
        queue = client.get("/queue").raise_for_status().json()
        return (f"ComfyUI {info.get('comfyui_version', '')} 연결됨 · "
                f"실행 {len(queue['queue_running'])}건 · 대기 {len(queue['queue_pending'])}건")


class Toolbox:
    def __init__(self, store):
        self.store = store
        self.folder = store.path.parent / "workspace"
        self.workflows = store.path.parent / "workflows"
        for folder in (self.folder, self.workflows):
            folder.mkdir(exist_ok=True)

    def _check_folders(self):
        base = self.store.path.parent.resolve()
        for folder in (self.folder, self.workflows):
            if folder.resolve() != base / folder.name or not folder.is_dir():
                raise ValueError("작업 폴더와 워크플로 폴더는 로컬 데이터 폴더에 있어야 합니다.")

    def describe(self):
        self._check_folders()
        return {"workspace": str(self.folder.resolve()), "tools": [
            dict(name=k, title=v[0], description=v[1]) for k, v in TOOLS.items()
        ], "workflows": sorted(p.name for p in self.workflows.glob("*.json") if p.is_file())[:40]}

    def validate(self, tool: str, argument: str, content: str):
        """Return exactly the fields to be displayed and later executed."""
        self._check_folders()
        arg = argument.strip()
        if tool not in TOOLS or "\0" in content or any(ord(c) < 32 for c in arg):
            raise ValueError("지원하지 않는 작업입니다.")
        body = content.strip() if tool == "write" else ""
        if tool in ("files", "comfy"):
            arg = ""
        elif not arg or len(arg) > 200:
            raise ValueError("파일명 또는 검색어를 200자 이내로 지정해 주세요.")
        if tool in ("read", "write", "index"):
            path = _file(self.folder, arg)
            if tool == "write":
                if not body or len(body) > 4000 or path.exists():
                    raise ValueError("새 파일명과 4,000자 이하의 본문을 지정해 주세요.")
        elif tool == "launch" and arg not in APPS:
            raise ValueError("메모장, 계산기 또는 작업 폴더만 열 수 있습니다.")
        elif tool == "blender" and arg not in SHAPES:
            raise ValueError("지원하는 도형은 구, 원기둥, 도넛, 정육면체입니다.")
        elif tool == "workflow":
            raw = _read(_file(self.workflows, arg, (".json",)))
            try:
                graph = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError("워크플로의 JSON 형식을 확인해 주세요.") from exc
            if not isinstance(graph, dict) or not graph or not all(
                isinstance(node, dict) and isinstance(node.get("class_type"), str)
                and isinstance(node.get("inputs"), dict) for node in graph.values()
            ):
                raise ValueError("ComfyUI의 API 형식 JSON을 등록해 주세요.")
            body = "등록된 워크플로 실행 · SHA-256 " + hashlib.sha256(raw.encode()).hexdigest()
        return dict(tool=tool, title=TOOLS[tool][0], argument=arg, content=body)

    def execute(self, step):
        title, tool, arg = step["title"], step["tool"], step["argument"]
        links = []
        try:
            self._check_folders()
            if tool == "files":
                names = sorted(p.name for p in self.folder.iterdir() if p.is_file() and not p.is_symlink())
                text = "\n".join(names[:100]) or "작업 폴더가 비어 있습니다."
            elif tool in ("read", "write", "index"):
                path = _file(self.folder, arg)
                if tool == "write":
                    with path.open("x", encoding="utf-8") as out:
                        out.write(step["content"])
                    text = f"{arg} 파일을 새로 저장했습니다."
                elif tool == "read":
                    raw = _read(path)
                    text = raw[:6000] + ("\n[6,000자까지만 표시]" if len(raw) > 6000 else "")
                else:
                    result = self.store.add_document(arg, _read(path))
                    text = f"{arg} 문서를 보관함에 추가했습니다. 검색 단락 {result['chunks']}개"
            elif tool == "launch":
                windows = Path(os.environ["SystemRoot"])
                args = [windows / "explorer.exe", self.folder] if arg == "작업 폴더" else [
                    windows / "System32" / APPS[arg]]
                subprocess.Popen(args, cwd=windows)
                text = f"{arg} 실행을 요청했습니다."
            elif tool in ("search", "collect"):
                items = search(arg)
                text = "\n\n".join(f"[{i}] {r['title']}\n{r['snippet']}\n{r['url']}"
                                   for i, r in enumerate(items, 1))
                links = [dict(title=r["title"], url=r["url"]) for r in items]
                if tool == "collect":
                    self.store.add_document("웹 검색 · " + arg, text)
                    text = "보관함에 검색 요약과 출처를 추가했습니다.\n" + text
            elif tool == "blender":
                text = _scene(self.folder, arg)
            elif tool == "comfy":
                text = _comfy()
            elif tool == "workflow":
                raw = _read(_file(self.workflows, arg, (".json",)))
                if step["content"].split()[-1] != hashlib.sha256(raw.encode()).hexdigest():
                    raise ValueError("승인 전에 워크플로가 변경됐습니다. 다시 확인해 주세요.")
                text = _comfy(json.loads(raw))
            else:
                raise ValueError("알 수 없는 작업입니다.")
            return dict(title=title, ok=True, text=text[:10000], links=links)
        except FileExistsError:
            error = "같은 이름의 파일이 있어 저장하지 않았습니다."
        except (UnicodeError, json.JSONDecodeError):
            error = "파일 또는 응답 형식을 확인해 주세요."
        except ValueError as exc:
            error = str(exc)
        except httpx.HTTPError:
            error = ("ComfyUI 연결 또는 요청 실패. 서버 포트와 워크플로를 확인해 주세요."
                     if tool in ("comfy", "workflow") else "검색 서비스에 연결하지 못했습니다.")
        except (OSError, subprocess.SubprocessError, KeyError, TypeError):
            error = "실행에 실패했습니다. 파일과 프로그램 설정을 확인해 주세요."
        return dict(title=title, ok=False, text=error, links=[])
