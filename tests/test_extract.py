"""In-memory synthetic Office/PDF fixtures, never a user's files."""

import asyncio
import base64
from io import BytesIO
import json
import subprocess
import sys
import threading
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from local_ai import extract


def pdf(*pages, locked=False):
    output = BytesIO()
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(350, 350)
        if not text:
            continue
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 10 300 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = stream
    if locked:
        writer.encrypt("test-only")
    writer.write(output)
    return output.getvalue()


def docx(body, *, prefix=""):
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as package:
        package.writestr("word/document.xml", prefix +
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         f"<w:body>{body}</w:body></w:document>")
        package.writestr("word/comments.xml", "별도 의견")
    return output.getvalue()


class ExtractTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(extract.router)
        self.client = self.enterContext(TestClient(app))

    def preview(self, name, raw, status=200):
        data = base64.b64encode(raw).decode("ascii")
        result = self.client.post("/api/documents/extract", json=dict(name=name, data=data))
        self.assertEqual(result.status_code, status, result.text[:150])
        if status != 200:
            self.assertNotIn(data, result.text)
        return result.json()

    def test_pdf_preserves_page_numbers_across_blank_pages(self):
        result = self.preview("자료.PDF", pdf("Alpha", "", "Gamma"))
        self.assertEqual(result, dict(name="자료.PDF", format="pdf", pages=3, skipped_pages=1,
                                      content="[1쪽]\nAlpha\n\n[3쪽]\nGamma"))

    def test_blank_locked_and_broken_pdfs_have_safe_errors(self):
        self.assertIn("스캔", self.preview("a.pdf", pdf(""), 400)["detail"])
        self.assertIn("암호", self.preview("a.pdf", pdf("Hidden", locked=True), 400)["detail"])
        detail = self.preview("a.pdf", b"%PDF-1.4\nprivate diagnostic\n%%EOF", 400)["detail"]
        self.assertNotIn("private", detail)

    def test_docx_reads_korean_paragraphs_and_cells_but_not_fields_or_comments(self):
        raw = docx("<w:p><w:r><w:t>수아</w:t></w:r><w:r><w:tab/><w:t>문서</w:t><w:br/>"
                   "<w:t>정리</w:t><w:instrText>내부 명령</w:instrText></w:r></w:p>"
                   "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>담당</w:t></w:r></w:p></w:tc>"
                   "<w:tc><w:p><w:r><w:t>기획팀</w:t></w:r></w:p></w:tc></w:tr></w:tbl>")
        self.assertEqual(self.preview("안내.docx", raw), dict(name="안내.docx", format="docx",
                         content="수아\t문서\n정리\n담당\t기획팀", pages=None, skipped_pages=0))

    def test_docx_rejects_dtd_expansion_and_oversized_text(self):
        raw = docx("<w:p><w:t>&field;</w:t></w:p>", prefix='<!DOCTYPE d [<!ENTITY field "secret">]>')
        self.assertNotIn("secret", self.preview("invalid.docx", raw, 400)["detail"])
        self.preview("long.docx", docx("<w:t>" + "글" * 200001 + "</w:t>"), 413)
        with patch.object(extract, "MAX_XML", 64):
            with self.assertRaisesRegex(extract.Rejected, "너무 크거나 복잡"):
                extract._docx(docx("<w:t>내용</w:t>"))

    def test_reject_bad_name_encoding_and_size_before_starting_worker(self):
        with patch.object(extract.subprocess, "Popen") as spawn, patch.object(extract, "MAX_BYTES", 5):
            for name in ("../a.pdf", r"sub\file.docx", "a.exe", "a.pdf\0"):
                self.preview(name, b"text", 400)
            self.preview("a.pdf", b"123456", 413)
            self.preview("a.pdf", b"1234567", 413)
            for data in ("", "Zg==\n", "Zh==", "Zg", "Zg==!", "아"):
                result = self.client.post("/api/documents/extract", json=dict(name="a.pdf", data=data))
                self.assertEqual(result.status_code, 400)
            spawn.assert_not_called()

    def test_busy_timeout_and_retry_never_expose_input(self):
        with extract._worker_lock:
            self.preview("a.pdf", b"test", 409)
        worker = BlockingWorker()
        with patch.object(extract.subprocess, "Popen", worker), patch.object(extract, "TIME_LIMIT", 0.3):
            self.assertNotIn("hidden", self.preview("a.pdf", b"test", 408)["detail"])
        worker.check_stopped(self)
        self.preview("a.docx", docx("<w:t>재시도</w:t>"))


class BlockingWorker:
    """A real sleeping child to verify the process exits and pipe handles close."""

    def __init__(self):
        self.popen = subprocess.Popen
        self.started = threading.Event()

    def __call__(self, args, **kwargs):
        self.process = self.popen([sys.executable, "-I", "-B", "-c", "import time; time.sleep(5)"], **kwargs)
        self.started.set()
        return self.process

    def check_stopped(self, case):
        case.assertTrue(self.started.is_set())
        case.assertIsNotNone(self.process.returncode)
        case.assertNotEqual(self.process.returncode, 0)
        case.assertTrue(self.process.stdin.closed)
        case.assertTrue(self.process.stdout.closed)
        case.assertFalse(extract._worker_lock.locked())


class ExtractDisconnectTest(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_reaps_worker_and_releases_slot(self):
        app = FastAPI()
        app.include_router(extract.router)
        body = json.dumps(dict(name="wait.pdf", data=base64.b64encode(b"sample").decode())).encode()
        scope = {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "POST",
                 "path": "/api/documents/extract", "query_string": b"",
                 "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/json"),
                             (b"content-length", str(len(body)).encode())]}
        channel = asyncio.Queue()
        channel.put_nowait({"type": "http.request", "body": body})
        worker = BlockingWorker()
        with patch.object(extract.subprocess, "Popen", worker):
            task = asyncio.create_task(app(scope, channel.get, AsyncMock()))
            try:
                self.assertTrue(await asyncio.to_thread(worker.started.wait, 2))
            finally:
                channel.put_nowait({"type": "http.disconnect"})
                await asyncio.wait_for(task, 2)
        worker.check_stopped(self)
