"""Offline Chrome coverage for import, preview, editing, and library filters."""

import base64

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class LibraryBrowserTest(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.form = self.loc("#add-item")
        self.file = self.loc("#file")
        self.name = self.loc("#doc-name")
        self.text = self.loc("#content")
        self.error = self.loc("#library-error")
        self.preview = self.loc("#import-preview")
        self.docs = self.loc("#items .open-document")
        self.requests = []

    def open(self):
        self.loc("#open-documents").click()
        self.expect(self.loc("#library")).to_be_visible()

    def select(self, name, data=b"sample"):
        self.file.set_input_files(dict(name=name, mimeType="application/octet-stream", buffer=data))

    def extract(self, route):
        data = route.request.post_data_json
        self.requests.append(data)
        pdf = data["name"].endswith(".pdf")
        route.fulfill(json=dict(name=data["name"], format="pdf" if pdf else "docx",
                                content="미리 보는 본문 <b>안전</b>",
                                pages=3 if pdf else None, skipped_pages=1 if pdf else 0))

    def test_extract_stays_local_and_unsaved_until_keyboard_submission(self):
        self.page.route("**/api/documents/extract", self.extract)
        self.open()
        self.select("계획.pdf", b"\x00\xfd\xfe")
        self.expect(self.preview).to_contain_text("PDF 3쪽")
        self.expect(self.preview).to_contain_text("1쪽 제외")
        self.expect(self.text).to_have_value("미리 보는 본문 <b>안전</b>")
        self.assertEqual(self.requests, [dict(name="계획.pdf", data=base64.b64encode(b"\x00\xfd\xfe").decode())])
        self.assertEqual(self.store.documents(), [])
        self.name.fill("검토한 자료")
        self.text.fill("수정한 일정은 수요일입니다.")
        self.text.press("Control+Enter")
        self.expect(self.docs).to_have_count(1)
        self.expect(self.docs).to_contain_text("검토한 자료")
        self.expect(self.text).to_have_value("")
        self.expect(self.preview).to_be_hidden()
        self.assertIn("수요일", self.store.search("수요일")[0]["excerpt"])
        self.assertEqual(self.store.chats(), [])

    def test_drop_and_confirm_before_replacing_a_draft(self):
        self.page.route("**/api/documents/extract", self.extract)
        self.open()
        self.text.fill("보존할 초안")
        self.name.fill("원래 제목")
        choose = self.loc("#choose-file")
        transfer = self.page.evaluate_handle("""() => {
            const dt = new DataTransfer();
            dt.items.add(new File(["test"], "회의록.DOCX"));
            return dt;
        }""")
        choose.dispatch_event("dragover", dict(dataTransfer=transfer))
        choose.dispatch_event("drop", dict(dataTransfer=transfer))
        self.loc("#keep-draft").click()
        self.expect(self.text).to_have_value("보존할 초안")
        self.assertEqual(self.requests, [])
        choose.dispatch_event("drop", dict(dataTransfer=transfer))
        self.loc("#replace-draft").click()
        self.expect(self.preview).to_contain_text("DOCX")
        self.expect(self.name).to_have_value("회의록.DOCX")
        self.assertEqual(self.requests, [dict(name="회의록.DOCX", data="dGVzdA==")])
        self.assertEqual(self.store.documents(), [])

    def test_cancel_or_close_cannot_overwrite_new_input_or_memory(self):
        held = []
        self.page.route("**/api/documents/extract", lambda route: held.append(route))
        self.open()
        for close in (False, True):
            with self.page.expect_request("**/api/documents/extract"):
                self.select("대기.pdf")
            self.expect(self.loc("#save")).to_be_disabled()
            self.expect(self.loc("#import-stage")).to_contain_text("본문 추출")
            with self.page.expect_event("requestfailed",
                                        predicate=lambda req: req.url.endswith("/api/documents/extract")):
                if close:
                    self.page.keyboard.press("Escape")
                else:
                    self.loc("#cancel-import").click()
            held[-1].abort()
            if not close:
                self.expect(self.loc("#save")).to_be_enabled()
                self.expect(self.preview).to_be_hidden()
                self.expect(self.error).to_be_hidden()
        self.assertEqual(len(held), 2)
        self.loc("#open-memories").click()
        self.expect(self.loc("#file-options")).to_be_hidden()
        self.expect(self.loc("#library-search")).to_be_hidden()
        self.expect(self.text).to_have_value("")
        self.text.fill("메모리 검증")
        self.loc("#save").click()
        self.expect(self.loc("#items")).to_contain_text("메모리 검증")
        self.assertEqual(self.store.documents(), [])

    def test_invalid_or_oversized_preview_does_not_replace_draft(self):
        self.open()
        self.select("바인딩.exe")
        self.expect(self.error).to_contain_text("PDF")
        self.select("오류.txt", b"\xff")
        self.expect(self.error).to_contain_text("UTF-8")
        self.select("긴 문서.md", ("🙂" * 100001).encode())
        self.expect(self.error).to_contain_text("20만")
        self.select("회의록.md", "\ufeff회의 날짜\r\n월요일".encode())
        self.expect(self.text).to_have_value("회의 날짜\n월요일")
        self.page.route("**/api/documents/extract", lambda route: route.fulfill(
            status=422, json={"detail": "읽을 수 없는 PDF입니다."}))
        self.select("빈.pdf")
        self.loc("#replace-draft").click()
        self.expect(self.error).to_contain_text("읽을 수 없는 PDF")
        self.expect(self.text).to_have_value("회의 날짜\n월요일")
        self.expect(self.name).to_have_value("회의록.md")
        self.expect(self.loc("#save")).to_be_enabled()
        self.assertEqual(self.store.documents(), [])

    def test_local_filter_and_reader_on_small_dark_screen(self):
        self.store.add_document("매뉴얼" + "Z" * 205, "가상의 내용")
        self.store.add_document("Report 경비", "열람할 보고서")
        self.page.set_viewport_size({"width": 320, "height": 660})
        self.page.emulate_media(color_scheme="dark")
        self.page.reload()
        self.loc("#expand").click()
        self.open()
        self.expect(self.docs).to_have_count(2)
        self.page.evaluate("document.fonts.ready")
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            '#library, #add-item, #choose-file, #items, .open-document'
        )].filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.id)"""), [])
        search = self.loc("#document-filter")
        search.fill("검색 결과 없음")
        self.expect(self.docs).to_have_count(0)
        search.fill("report")
        self.expect(self.docs).to_have_count(1)
        self.expect(self.docs).to_contain_text("경비")
        self.text.fill("읽는 동안 유지할 내용")
        search.press("Enter")
        self.expect(self.loc("#reader-text")).to_contain_text("열람할 보고서")
        self.page.keyboard.press("Escape")
        self.expect(self.text).to_have_value("읽는 동안 유지할 내용")
