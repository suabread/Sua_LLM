"""Extract a text preview in a limited worker, without storing the upload."""

import base64
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

MAX_BYTES = 8 * 1024 * 1024
MAX_CHARS = 200_000
MAX_PAGES = 500
MAX_XML = 12 * 1024 * 1024
MEMORY_LIMIT = 384 * 1024 * 1024
TIME_LIMIT = 15
_INVALID = "파일 형식이나 내용이 올바르지 않습니다. 원본을 확인해 주세요."
_LIMIT = "문서가 너무 크거나 복잡합니다. 파일을 나누어 주세요."
_LOCKED = "암호로 보호된 문서는 읽을 수 없습니다."
_LONG = "추출한 본문이 20만 자를 넘습니다. 문서를 나누어 주세요."
_worker_lock = threading.Lock()


class Rejected(Exception):
    """Only predefined messages may cross the worker boundary."""

    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _pdf(raw):
    from pypdf import PdfReader

    if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-1024:]:
        raise Rejected(400, _INVALID)
    reader = PdfReader(BytesIO(raw))
    if reader.is_encrypted:
        raise Rejected(400, _LOCKED)
    pages = len(reader.pages)
    if pages > MAX_PAGES:
        raise Rejected(413, "PDF는 500쪽까지 읽을 수 있습니다. 문서를 나누어 주세요.")
    parts = []
    length = 0
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text().strip()
        if not text:
            continue
        part = f"[{number}쪽]\n{text}"
        length += len(part) + (2 if parts else 0)
        if length > MAX_CHARS:
            raise Rejected(413, _LONG)
        parts.append(part)
    if not parts:
        raise Rejected(400, "추출할 글자가 없습니다. 스캔한 PDF는 문자 인식 후 다시 시도해 주세요.")
    return dict(content="\n\n".join(parts), pages=pages, skipped_pages=pages - len(parts))


def _docx(raw):
    from defusedxml.ElementTree import fromstring

    if not raw.startswith(b"PK\x03\x04"):
        raise Rejected(400, _INVALID)
    with ZipFile(BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > 4096 or sum(e.file_size for e in entries) > 64 * 1024 * 1024:
            raise Rejected(413, _LIMIT)
        if any(e.flag_bits & 1 for e in entries):
            raise Rejected(400, _LOCKED)
        # Read just this one part into memory. Never unpack or resolve relationships.
        part = "word/document.xml"
        if archive.namelist().count(part) != 1:
            raise Rejected(400, _INVALID)
        info = archive.getinfo(part)
        if info.file_size > MAX_XML or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise Rejected(413, _LIMIT)
        xml = archive.read(info)
    document = fromstring(xml, forbid_dtd=True)
    if document.tag not in ("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document",
                            "{http://purl.oclc.org/ooxml/wordprocessingml/main}document"):
        raise Rejected(400, _INVALID)
    ns = document.tag.removesuffix("document")
    body = document.find(ns + "body")
    if body is None:
        raise Rejected(400, _INVALID)

    def render(node, depth):
        if depth > 80:
            raise Rejected(413, _LIMIT)
        tag = node.tag.removeprefix(ns)
        if tag == "t":
            return node.text or ""
        if tag == "tab":
            return "\t"
        if tag in ("br", "cr"):
            return "\n"
        if tag in ("del", "moveFrom", "instrText"):
            return ""
        value = "".join(render(child, depth + 1) for child in node)
        if tag == "p":
            return value + "\n"
        if tag == "tc":
            return value.rstrip("\n") + "\t"
        if tag == "tr":
            return value.rstrip("\t") + "\n"
        return value

    content = render(body, 0).strip()
    if not content:
        raise Rejected(400, "DOCX 본문에서 글자를 찾지 못했습니다.")
    if len(content) > MAX_CHARS:
        raise Rejected(413, _LONG)
    return dict(content=content, pages=None, skipped_pages=0)


def _limit_memory():
    """Cap the short-lived parser process, never the application or model."""
    if os.name != "nt":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
        return

    import ctypes as ct
    from ctypes.wintypes import DWORD, HANDLE

    class ExtendedLimits(ct.Structure):
        # JOBOBJECT_BASIC_LIMIT_INFORMATION, IO_COUNTERS, then four SIZE_Ts.
        _fields_ = [("times", ct.c_int64 * 2), ("flags", DWORD), ("working_set", ct.c_size_t * 2),
                    ("processes", DWORD), ("affinity", ct.c_size_t), ("classes", DWORD * 2),
                    ("io", ct.c_uint64 * 6), ("process_memory", ct.c_size_t), ("other", ct.c_size_t * 3)]

    kernel = ct.WinDLL("kernel32")
    kernel.CreateJobObjectW.restype = HANDLE
    job = kernel.CreateJobObjectW(None, None)
    limits = ExtendedLimits(flags=0x100, process_memory=MEMORY_LIMIT)  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    if not job or not kernel.SetInformationJobObject(HANDLE(job), 9, ct.byref(limits), ct.sizeof(limits)):
        raise OSError
    if not kernel.AssignProcessToJobObject(HANDLE(job), HANDLE(-1)):  # GetCurrentProcess()
        raise OSError
    # Keep the job handle open until this worker exits.


def _worker():
    try:
        _limit_memory()
    except (OSError, ValueError):
        return dict(status=503, detail="문서를 안전하게 열기 위한 메모리 제한을 설정하지 못했습니다.")
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        result = _pdf(raw) if sys.argv[1] == "pdf" else _docx(raw)
        if "\0" in result["content"]:
            raise Rejected(400, _INVALID)
    except Rejected as error:
        result = dict(status=error.status, detail=error.detail)
    except (MemoryError, RecursionError):
        result = dict(status=413, detail=_LIMIT)
    except ImportError:
        result = dict(status=503, detail="문서 읽기 모듈이 없습니다. setup.cmd를 실행해 주세요.")
    except Exception:
        result = dict(status=400, detail=_INVALID)
    return result


def _decode(name, data):
    name = name.strip()
    match = re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]+\.(pdf|docx)', name, re.I)
    if not match:
        raise Rejected(400, "PDF 또는 DOCX 파일 이름을 확인해 주세요.")
    if len(data) > ((MAX_BYTES + 2) // 3) * 4:
        raise Rejected(413, "파일을 8MB 이하로 줄여 주세요.")
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise Rejected(400, _INVALID) from None
    if len(raw) > MAX_BYTES:
        raise Rejected(413, "파일을 8MB 이하로 줄여 주세요.")
    if not raw or base64.b64encode(raw).decode("ascii") != data:
        raise Rejected(400, _INVALID)
    return name, match[1].lower(), raw


class _Extraction:
    """Keep all blocking pipe I/O in one thread, including on Windows selector loops."""

    def __init__(self):
        self.stopped = threading.Event()
        self.process = None
        self.result = None

    def stop(self):
        self.stopped.set()
        if self.process is not None:
            self.process.kill()

    def run(self, upload):
        name, kind, raw = _decode(upload.name, upload.data)
        if self.stopped.is_set():
            return
        try:
            # Input stays in pipes. No filename, document contents or API credentials
            # on the command line, in temporary files, in logs or in the environment.
            with subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve()), kind],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR")},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process:
                self.process = process
                # Cancellation might have arrived while Popen was still starting.
                if self.stopped.is_set():
                    process.kill()
                    return
                output, _ = process.communicate(raw)
                if process.returncode:
                    raise Rejected(400, _INVALID)
            result = json.loads(output)
        except (OSError, subprocess.SubprocessError, ValueError):
            raise Rejected(400, _INVALID) from None
        if "status" in result:
            raise Rejected(result["status"], result["detail"])
        self.result = dict(name=name, format=kind, **result)

    async def extract(self, upload):
        if not _worker_lock.acquire(blocking=False):
            raise Rejected(409, "다른 문서를 읽고 있습니다. 잠시 후 다시 시도해 주세요.")
        try:
            work = asyncio.create_task(asyncio.to_thread(self.run, upload))
            try:
                async with asyncio.timeout(TIME_LIMIT):
                    await asyncio.shield(work)
            except TimeoutError:
                raise Rejected(408, "문서를 읽는 시간이 초과됐습니다. 파일을 나누어 주세요.") from None
            finally:
                # Wait for communicate() and Popen.__exit__ to reap the worker
                # before allowing another request to claim the extraction slot.
                if not work.done():
                    with CancelScope(shield=True):
                        self.stop()
                        await asyncio.gather(work, return_exceptions=True)
        finally:
            _worker_lock.release()


if __name__ == "__main__":
    sys.stdout.buffer.write(json.dumps(_worker(), ensure_ascii=False).encode("utf-8"))
else:
    # Avoid importing the web server and schema stack on every file read.
    import asyncio
    from anyio import CancelScope
    from fastapi import APIRouter, HTTPException, Request
    from pydantic import BaseModel, ConfigDict, Field

    from .streaming import until_disconnect

    class Upload(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str = Field(min_length=1, max_length=255)
        data: str = Field(repr=False)

    router = APIRouter()

    @router.post("/api/documents/extract")
    async def preview(upload: Upload, request: Request):
        worker = _Extraction()
        try:
            await until_disconnect(worker.extract(upload), request.receive)
            return worker.result
        except Rejected as error:
            raise HTTPException(error.status, error.detail) from None
