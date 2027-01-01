"""Opt-in Chrome tests. Set SUA_BROWSER_TEST=1 with Playwright and Chrome installed."""

import asyncio
import os
from pathlib import Path
import random
import socket
from tempfile import TemporaryDirectory
import threading
import time
import unittest

import uvicorn

from local_ai.app import create_app
from local_ai.store import Store


class BrowserEngine:
    name = "테스트 모델"
    ready = True
    device = "CPU"
    max_reply = 128
    context = 8192

    def __init__(self):
        self.turns = 0

    async def ensure(self):
        pass

    async def close(self):
        pass

    async def count(self, messages):
        return sum(len(m["content"]) for m in messages)

    async def stream(self, messages):
        self.turns += 1
        yield f"모의 답변 {self.turns}"
        if messages[-1]["content"] == "중지 테스트":
            for _ in range(100):
                await asyncio.sleep(0.05)
                yield "."


@unittest.skipUnless(os.getenv("SUA_BROWSER_TEST") == "1", "Set SUA_BROWSER_TEST=1 to run Chrome")
class BrowserFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep Playwright out of the default installation and test discovery.
        from playwright.sync_api import expect, sync_playwright

        cls.expect = staticmethod(expect)
        driver = cls.enterClassContext(sync_playwright())
        cls.browser = driver.chromium.launch(channel="chrome", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.store = Store(Path(tmp) / "browser.sqlite3")
        app = create_app(self.store, BrowserEngine())
        sock = self.enterContext(socket.socket())
        # Port 0 can pick a browser-blocked service port on hosts with a low
        # dynamic range. Bind once and hand the same listening socket to uvicorn.
        for port in random.sample(range(49152, 65536), 32):
            try:
                sock.bind(("127.0.0.1", port))
                break
            except OSError:
                continue
        else:
            self.fail("Could not bind a loopback port for the browser test")
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(
            app, log_config=None, access_log=False, ws="none", timeout_graceful_shutdown=2
        ))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()

        def stop():
            server.should_exit = True
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive(), "Temporary server did not shut down")

        self.addCleanup(stop)
        deadline = time.monotonic() + 5
        while not server.started:
            self.assertTrue(worker.is_alive() and time.monotonic() < deadline, "Server failed to start")
            time.sleep(0.01)

        context = self.browser.new_context(locale="ko-KR", service_workers="block")
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.page.set_default_timeout(4000)
        self.errors = []
        self.page.on("pageerror", lambda exc: self.errors.append(str(exc)))

        def local_only(route):
            url = route.request.url
            if url == base + "/api/media":
                route.fulfill(json={"vision": False, "stt": False, "tts": False})
            elif not url.startswith(base + "/") or url in {
                base + "/api/" + path for path in ("speak", "vision", "transcribe", "execute", "plan")
            }:
                self.errors.append(url)
                route.abort()
            else:
                route.continue_()

        context.route("**/*", local_only)
        self.page.goto(base)
        self.loc = self.page.locator
        self.prompt = self.loc("#prompt")
        self.history = self.loc("#history .open-chat")
        self.questions = self.loc("#messages .turn.user")
        self.answers = self.loc("#messages .answer")
        self.expect(self.prompt).to_be_visible()

    def tearDown(self):
        self.assertEqual(self.errors, [])


class BrowserTest(BrowserFixture):
    def answered(self, number):
        self.expect(self.answers.last).to_have_text(f"모의 답변 {number}")
        self.expect(self.loc("#send")).to_be_disabled()

    def send(self, question, number=1):
        self.prompt.fill(question)
        self.prompt.press("Enter")
        self.answered(number)

    def test_keyboard_history_search_and_stop(self):
        self.prompt.fill("첫 줄")
        self.prompt.press("Shift+Enter")
        self.expect(self.prompt).to_have_value("첫 줄\n")
        self.expect(self.questions).to_have_count(0)
        self.page.keyboard.insert_text("다음 줄")
        self.prompt.press("Enter")
        self.answered(1)
        self.expect(self.history).to_have_count(1)
        self.loc("#new-chat").click()
        self.expect(self.questions).to_have_count(0)
        self.loc("#toggle-search").click()
        self.loc("#search-box").fill("없는 제목")
        self.expect(self.history).to_have_count(0)
        self.loc("#search-box").fill("첫 줄")
        self.history.click()
        self.expect(self.questions).to_contain_text("다음 줄")
        self.answered(1)
        self.prompt.fill("중지 테스트")
        self.loc("#send").click()
        self.expect(self.answers.last).to_contain_text("모의 답변 2")
        self.loc("#send").click()
        self.expect(self.answers.last).to_contain_text("중지")
        self.expect(self.loc("#send")).to_be_disabled()

    def test_memory_settings_persist_and_undo(self):
        self.loc("#open-settings").click()
        mode = self.loc('input[name="memory_mode"][value="auto"]')
        mode.check()
        self.loc("#instructions").fill("간결하게 설명해 줘.")
        self.loc("#save-settings").click()
        self.expect(self.loc("#settings")).to_be_hidden()
        self.page.reload()
        self.loc("#open-settings").click()
        self.expect(mode).to_be_checked()
        self.expect(self.loc("#instructions")).to_have_value("간결하게 설명해 줘.")
        self.page.keyboard.press("Escape")
        self.send("나는 재즈를 좋아해.")
        self.expect(self.loc(".memory-value")).to_contain_text("재즈")
        self.loc(".undo-memory").click()
        self.expect(self.loc(".memory-card")).to_have_count(0)
        self.assertEqual(self.store.memories(), [])

    def test_mobile_layout(self):
        self.page.set_viewport_size({"width": 320, "height": 640})
        for theme in ("light", "dark"):
            self.page.emulate_media(color_scheme=theme)
            self.page.reload()
            self.expect(self.prompt).to_be_visible()
            self.page.evaluate("document.fonts.ready")
            self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
                'html,body,#workspace,#composer,.toolbar'
            )].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.id || el.tagName)"""), [])
            self.expect(self.loc("#send")).to_be_in_viewport(ratio=1)
            self.loc("#expand").click()
            self.expect(self.loc("#sidebar")).to_be_in_viewport(ratio=1)
            self.loc("#new-chat").click()
            self.expect(self.prompt).to_be_visible()

    def chat_menu(self, action):
        self.history.first.hover()
        self.loc("#history .chat-more").first.click()
        self.loc("#chat-options #" + action).click()

    def test_rename_pin_export_and_archive(self):
        self.send("처음 질문")
        self.chat_menu("rename-chat")
        self.loc("#rename-title").fill("수정한 제목")
        self.loc("#save-title").click()
        self.expect(self.history).to_contain_text("수정한 제목")
        self.chat_menu("pin-chat")
        self.loc("#new-chat").click()
        self.send("별도 대화", 2)
        self.expect(self.history).to_have_count(2)
        self.expect(self.history.first).to_contain_text("수정한 제목")
        with self.page.expect_download() as download:
            self.chat_menu("export-chat")
        contents = download.value.path().read_text("utf-8-sig")
        self.assertIn("처음 질문", contents)
        self.assertIn("모의 답변 1", contents)
        self.assertNotIn("별도 대화", contents)
        self.chat_menu("archive-chat")
        self.expect(self.history).to_have_count(1)
        self.expect(self.history).to_contain_text("별도 대화")
        self.loc("#toggle-archive").click()
        self.expect(self.history).to_have_count(1)
        self.expect(self.history).to_contain_text("수정한 제목")
        self.history.click()
        self.answered(1)

    def test_retry_and_edit_branch_without_replacing_original(self):
        self.send("첫 질문")
        self.send("두 번째 질문", 2)
        original = self.store.chat(self.store.chats()[0]["id"])
        self.answers.last.hover()
        self.loc(".retry-answer").last.click()
        self.answered(3)
        self.expect(self.history).to_have_count(2)
        self.expect(self.answers).to_have_text(["모의 답변 1", "모의 답변 3"])
        self.questions.last.hover()
        self.loc(".edit-question").last.click()
        self.expect(self.loc("#edited-question")).to_have_value("두 번째 질문")
        self.loc("#edited-question").fill("수정한 질문")
        self.loc("#submit-edit").click()
        self.answered(4)
        self.expect(self.history).to_have_count(3)
        self.expect(self.questions.last).to_contain_text("수정한 질문")
        self.expect(self.answers).to_have_text(["모의 답변 1", "모의 답변 4"])
        self.assertEqual(self.store.chat(original["id"])["messages"], original["messages"])

    def test_search_drafts_and_copy_up_to_reply(self):
        self.send("업무 분담")
        self.send("자료 수합은 수요일까지", 2)
        self.prompt.fill("보내지 않은 초안")
        self.loc(".fork-chat").first.click()
        self.expect(self.history).to_have_count(2)
        self.expect(self.answers).to_have_count(1)
        self.expect(self.prompt).to_have_value("")
        self.prompt.fill("다른 초안")
        self.page.keyboard.press("Control+Shift+f")
        self.loc("#search-box").fill("수합")
        self.expect(self.loc(".match mark")).to_have_text("수합")
        self.history.click()
        self.expect(self.prompt).to_have_value("보내지 않은 초안")
        self.expect(self.questions.last).to_contain_text("수합")
        self.assertTrue(self.page.evaluate("CSS.highlights.get('sua-search').size > 0"))
        self.loc("#toggle-search").click()
        self.history.first.click()
        self.expect(self.prompt).to_have_value("다른 초안")
        self.page.reload()
        self.history.first.click()
        self.expect(self.prompt).to_have_value("")
        self.assertNotIn("초안", self.page.evaluate("JSON.stringify(localStorage)"))

    def test_mobile_theme_archive_restore_and_delete_confirmation(self):
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.emulate_media(color_scheme="light")
        self.loc("#theme").click()
        self.loc('[data-theme-choice="dark"]').click()
        self.page.reload()
        self.expect(self.loc("html")).to_have_attribute("data-theme", "dark")
        self.loc("#theme").click()
        self.loc('[data-theme-choice="auto"]').click()
        self.expect(self.loc("html")).to_have_attribute("data-theme", "light")
        self.page.emulate_media(color_scheme="dark")
        self.expect(self.loc("html")).to_have_attribute("data-theme", "dark")
        self.send("작은 화면에서 관리")
        self.loc("#current-options").click()
        self.expect(self.loc("#chat-options")).to_be_in_viewport(ratio=1)
        self.loc("#archive-chat").click()
        self.expect(self.questions).to_have_count(0)
        self.loc("#expand").click()
        self.loc("#toggle-archive").click()
        self.chat_menu("archive-chat")
        self.expect(self.history).to_have_count(0)
        self.loc("#toggle-archive").click()
        self.chat_menu("delete-chat")
        self.loc('#confirmation [value="cancel"]').click()
        self.expect(self.history).to_have_count(1)
        self.chat_menu("delete-chat")
        self.loc('#confirmation [value="delete"]').click()
        self.expect(self.history).to_have_count(0)
        self.assertEqual(self.store.chats(), [])

    def test_formatted_answer_is_inert_and_scrollable(self):
        cid = self.store.create_chat("형식 확인")["id"]
        self.store.add_message(cid, "user", "정리해 줘")
        text = (
            "## 예제\n- **항목**\n- 두 번째\n\n> 인용\n"
            "|구분|결과|비고|확인|\n|---|:---:|---:|---|\n|오전|완료|첫째|예|\n"
            "<img src='https://example.org/a'>\n~~~python\nprint('하나')\n~~~"
        )
        self.store.add_message(cid, "assistant", text)
        self.page.reload()
        self.history.click()
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.expect(self.loc(".answer h2")).to_have_text("예제")
        self.expect(self.loc(".answer li strong")).to_have_text("항목")
        self.expect(self.loc(".answer blockquote")).to_have_text("인용")
        self.expect(self.loc(".answer th")).to_have_count(4)
        self.expect(self.loc(".answer img")).to_have_count(0)
        self.expect(self.loc(".answer pre")).to_have_text("print('하나')")
        self.assertTrue(self.loc(".md-table").evaluate("el => el.scrollWidth > el.clientWidth"))
        self.assertTrue(self.loc("#thread").evaluate("el => el.scrollWidth <= el.clientWidth"))

    def create_project(self, name):
        self.loc("#open-projects").click()
        self.loc("#new-project").click()
        self.loc("#project-name").fill(name)
        self.loc("#save-project").click()
        self.expect(self.loc("#project-indicator span")).to_have_text(name)

    def test_project_document_filter_and_edit_with_chat_open(self):
        plan = self.store.add_document("일정.md", "워크숍은 수요일입니다.")
        costs = self.store.add_document("예산.md", "예산은 이십만 원입니다.")
        self.store.add_document("개인.md", "별도 메모")
        self.page.reload()
        self.loc("#open-projects").click()
        self.loc("#new-project").click()
        self.loc("#project-name").fill("워크숍")
        self.loc("#project-instructions").fill("날짜부터 알려 줘.")
        search = self.loc("#project-doc-search")
        docs = self.loc("#project-documents label")
        for name in ("일정", "예산"):
            search.fill(name)
            self.expect(docs).to_have_count(1)
            docs.click()
        search.fill("")
        self.expect(docs).to_have_count(3)
        self.expect(docs.locator(":checked")).to_have_count(2)
        search.fill("일정")
        self.expect(docs.locator("input")).to_be_checked()
        self.loc("#save-project").click()
        self.expect(self.loc("#project-indicator span")).to_have_text("워크숍")
        self.expect(self.loc("#project-summary")).to_contain_text("2")
        self.expect(self.loc("#project-summary")).to_contain_text("개인 기억")
        project = self.store.projects()[0]
        self.assertCountEqual(project["document_ids"], [plan["id"], costs["id"]])

        self.send("회의 준비")
        self.loc("#project-indicator").click()
        self.loc("#project-list .edit-project").click()
        self.expect(self.loc("#project-instructions")).to_have_value("날짜부터 알려 줘.")
        self.expect(docs.locator(":checked")).to_have_count(2)
        docs.filter(has_text="일정").click()
        self.loc("#project-name").fill("워크숍 정산")
        self.loc("#project-instructions").fill("금액만 알려 줘.")
        self.loc("#save-project").click()
        self.expect(self.loc("dialog[open]")).to_have_count(0)
        self.expect(self.loc("#project-indicator span")).to_have_text("워크숍 정산")
        self.answered(1)
        edited = self.store.project(project["id"])
        self.assertEqual(edited["instructions"], "금액만 알려 줘.")
        self.assertEqual(edited["document_ids"], [costs["id"]])

    def test_project_new_chat_drafts_are_separate_and_temporary(self):
        self.prompt.fill("일반 초안")
        for name in ("독서", "회의"):
            self.create_project(name)
            self.expect(self.prompt).to_have_value("")
            self.prompt.fill(name + " 초안")
        self.loc("#leave-project").click()
        self.expect(self.prompt).to_have_value("일반 초안")
        for name in ("독서", "회의"):
            self.loc("#open-projects").click()
            self.loc("#project-list .choose-project").filter(has_text=name).click()
            self.expect(self.prompt).to_have_value(name + " 초안")
        self.loc("#project-indicator").click()
        self.loc("#all-chats").click()
        self.expect(self.prompt).to_have_value("일반 초안")
        self.assertNotIn("초안", self.page.evaluate("JSON.stringify(localStorage)"))
        self.page.reload()
        self.expect(self.prompt).to_have_value("")
        self.loc("#open-projects").click()
        self.loc("#project-list .choose-project").first.click()
        self.expect(self.loc("#project-indicator")).to_be_visible()
        self.expect(self.prompt).to_have_value("")
        self.assertEqual(self.store.chats(), [])

    def test_project_fork_archive_move_and_delete_preserve_both_chats(self):
        self.create_project("기획")
        self.send("첫 안건")
        self.send("다음 안건", 2)
        self.loc(".fork-chat").first.click()
        self.expect(self.history).to_have_count(2)
        self.expect(self.answers).to_have_count(1)
        self.loc("#current-options").click()
        self.loc("#archive-chat").click()
        self.expect(self.history).to_have_count(1)
        self.history.click()
        self.answered(2)
        self.chat_menu("move-chat")
        self.loc("#destinations .choose-project").first.click()
        self.expect(self.loc("#project-indicator")).to_be_hidden()
        self.expect(self.answers).to_have_text(["모의 답변 1", "모의 답변 2"])
        self.loc("#toggle-archive").click()
        self.expect(self.history).to_have_count(0)
        self.loc("#toggle-archive").click()
        self.chat_menu("move-chat")
        self.loc("#destinations .choose-project").filter(has_text="기획").click()
        self.expect(self.loc("#project-indicator span")).to_have_text("기획")
        self.answered(2)
        self.loc("#edit-current-project").click()
        self.loc("#delete-project").click()
        self.loc('#remove-project [value="delete"]').click()
        self.expect(self.loc("#project-scope")).to_be_hidden()
        self.expect(self.answers).to_have_count(0)
        self.assertEqual(self.store.projects(), [])
        self.history.click()
        self.expect(self.answers).to_have_text(["모의 답변 1", "모의 답변 2"])
        self.loc("#toggle-archive").click()
        self.history.click()
        self.expect(self.answers).to_have_text(["모의 답변 1"])
        self.expect(self.questions).to_contain_text("첫 안건")

    def test_project_move_ignores_late_targets_and_dismisses_memory_prompt(self):
        project = self.store.create_project("회의", "", [])
        self.send("첫 번째")
        self.loc("#new-chat").click()
        self.send("나는 재즈를 좋아해.", 2)
        self.expect(self.loc(".memory-card")).to_be_visible()
        self.expect(self.history).to_have_count(2)
        # Hold the destination list from the first dialog until the second is open.
        self.page.evaluate("""() => {
            const real = window.fetch;
            window.fetch = async (path, options) => {
                if (path !== '/api/projects') return real(path, options);
                window.fetch = real;
                const response = real(path, options);
                await new Promise(resolve => window.releaseFirst = resolve);
                return response;
            };
        }""")
        self.history.last.hover()
        self.loc("#history .chat-more").last.click()
        self.loc("#move-chat").click()
        self.expect(self.loc("#move-project")).to_be_visible()
        self.page.keyboard.press("Escape")
        self.loc("#current-options").click()
        self.loc("#move-chat").click()
        choices = self.loc("#destinations .choose-project")
        self.expect(choices).to_have_count(2)
        self.page.evaluate("window.releaseFirst()")
        self.page.wait_for_load_state("networkidle")
        self.expect(choices).to_have_count(2)
        choices.last.click()
        self.expect(self.loc("#project-indicator")).to_be_visible()
        self.expect(self.loc(".memory-card")).to_have_count(0)
        self.expect(self.history).to_have_count(1)
        self.expect(self.history).to_contain_text("재즈")
        moved, other = self.store.chats()
        self.assertEqual(moved["project_id"], project["id"])
        self.assertNotIn("project_id", other)
        self.assertEqual(self.store.memories(), [])

    def test_project_mobile_dark_layout_with_long_names(self):
        self.store.add_document("목록" * 100 + ".md", "긴 파일명 테스트")
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.emulate_media(color_scheme="dark")
        self.page.reload()
        self.expect(self.loc("html")).to_have_attribute("data-theme", "dark")
        self.loc("#expand").click()
        self.loc("#open-projects").click()
        self.loc("#new-project").click()
        self.loc("#project-name").fill("프로젝트" * 15)
        self.loc("#project-documents input").check()
        self.expect(self.loc("#save-project")).to_be_in_viewport(ratio=1)
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            '#project-editor,#project-form,#project-documents'
        )].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.id)"""), [])
        self.loc("#save-project").click()
        self.expect(self.loc("#project-summary")).to_be_visible()
        self.expect(self.loc("#project-indicator")).to_be_in_viewport(ratio=1)
        self.expect(self.loc("#send")).to_be_in_viewport(ratio=1)
        self.loc("#project-indicator").click()
        self.expect(self.loc("#project-list .edit-project")).to_be_in_viewport(ratio=1)
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            'html,body,#workspace,#workspace > header,#greeting,#project-picker,#project-list'
        )].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.id || el.tagName)"""), [])

    def new_note(self, title, content):
        self.loc("#open-notes").click()
        self.expect(self.loc("#notes-library")).to_be_visible()
        self.loc("#new-note").click()
        self.expect(self.loc("#notebook")).to_be_visible()
        self.loc("#note-title").fill(title)
        self.loc("#note-content").fill(content)

    def save_note(self):
        self.loc("#save-note").click()
        self.expect(self.loc("#note-save-state")).to_contain_text("저장됨")

    def test_mobile_note_preview_and_unsaved_close_choices(self):
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.emulate_media(color_scheme="dark")
        self.loc("#expand").click()
        text = "## 회의 요약\n- **주제**\n<img src='https://example.org/note'>\n" + "가" * 120
        self.new_note("작은 화면", text)
        self.loc("#note-format").select_option("markdown")
        self.loc("#preview-note").click()
        self.expect(self.loc("#note-preview h2")).to_have_text("회의 요약")
        self.expect(self.loc("#note-preview li strong")).to_have_text("주제")
        self.expect(self.loc("#note-preview img")).to_have_count(0)
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            'html,body,#notebook,#note-preview'
        )].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.id || el.tagName)"""), [])
        self.loc("#preview-note").click()
        self.loc("#close-note").click()
        self.loc("#keep-note").click()
        self.expect(self.loc("#note-content")).to_have_value(text)
        self.loc("#close-note").click()
        self.loc("#discard-note").click()
        self.expect(self.loc("#notebook")).to_be_hidden()

    def test_note_restore_version_save_shortcut_and_search(self):
        self.new_note("실험 기록", "첫 번째 기록")
        self.save_note()
        content = self.loc("#note-content")
        content.fill("두 번째 기록")
        content.press("Control+s")
        self.expect(self.loc("#note-save-state")).to_contain_text("저장됨")
        self.loc("#note-history").click()
        self.loc("#note-versions .open-version").last.click()
        self.loc("#restore-version").click()
        self.expect(content).to_have_value("첫 번째 기록")
        self.save_note()
        self.loc("#close-note").click()
        self.page.reload()
        self.loc("#open-notes").click()
        notes = self.loc("#notes-library .open-note")
        self.expect(notes).to_have_count(1)
        self.loc("#note-search").fill("찾을 수 없는 제목")
        self.expect(notes).to_have_count(0)
        self.loc("#note-search").fill("실험")
        notes.click()
        self.expect(content).to_have_value("첫 번째 기록")

    def test_note_revision_is_optional_and_only_replaces_selection(self):
        original = "머리말\n고칠 문장\n맺음말"
        self.new_note("일부만 수정", original)
        self.save_note()
        content = self.loc("#note-content")
        for turn, action in [(1, "discard"), (2, "apply")]:
            content.press("Control+Home")
            content.press("ArrowDown")
            content.press("Shift+End")
            self.assertEqual(content.evaluate("e => e.value.slice(e.selectionStart, e.selectionEnd)"), "고칠 문장")
            self.loc("#revision-instruction").fill("선택한 문장을 더 짧게 다듬어 줘.")
            self.loc("#request-revision").click()
            self.expect(self.loc("#revision-result")).to_contain_text(f"모의 답변 {turn}")
            self.expect(content).to_have_value(original)
            self.loc(f"#{action}-revision").click()
            expected = original if action == "discard" else "머리말\n모의 답변 2\n맺음말"
            self.expect(content).to_have_value(expected)
        self.expect(self.history).to_have_count(0)
        self.assertEqual(self.store.chats(), [])

    def test_answer_note_survives_source_chat_deletion(self):
        self.send("노트에 옮길 답변")
        self.answers.last.hover()
        self.loc("#messages .to-note").click()
        self.expect(self.loc("#note-content")).to_have_value("모의 답변 1")
        self.loc("#note-title").fill("남겨 둘 노트")
        self.save_note()
        self.loc("#close-note").click()
        self.chat_menu("delete-chat")
        self.loc('#confirmation [value="delete"]').click()
        self.expect(self.history).to_have_count(0)
        self.assertEqual(self.store.chats(), [])
        self.page.reload()
        self.loc("#open-notes").click()
        self.loc("#notes-library .open-note").click()
        self.expect(self.loc("#note-title")).to_have_value("남겨 둘 노트")
        self.expect(self.loc("#note-content")).to_have_value("모의 답변 1")

    def test_code_note_copies_only_snippet_and_downloads_current_edit(self):
        cid = self.store.create_chat("코드 복사")["id"]
        code = "def greet():\n    print('안녕')"
        answer = f"다음 함수를 사용하세요.\n~~~python\n{code}\n~~~\n설명 끝"
        self.store.add_message(cid, "user", "함수 예제")
        self.store.add_message(cid, "assistant", answer)
        self.page.reload()
        self.history.click()
        self.loc("#messages .snippet").hover()
        self.loc("#messages .snippet .to-note").click()
        self.expect(self.loc("#note-format")).to_have_value("code")
        self.expect(self.loc("#note-content")).to_have_value(code)
        self.loc("#note-title").fill("인사 함수")
        self.save_note()
        edited = code + "\n\n    return 1  \n"
        self.loc("#note-content").fill(edited)
        with self.page.expect_download() as download:
            self.loc("#download-note").click()
        self.assertEqual(download.value.path().read_text("utf-8-sig"), edited)
        self.assertEqual(self.store.chat(cid)["messages"][1]["content"], answer)

    def test_markdown_block_and_save_before_switch(self):
        cid = self.store.create_chat("자료")["id"]
        self.store.add_message(cid, "user", "마크다운 예시")
        self.store.add_message(cid, "assistant", "예시입니다.\n~~~markdown\n# 일정\n- 정리\n~~~")
        self.page.reload()
        self.history.click()
        self.loc(".snippet .to-note").click()
        self.expect(self.loc("#note-format")).to_have_value("markdown")
        self.expect(self.loc("#note-content")).to_have_value("# 일정\n- 정리")
        self.loc("#preview-note").click()
        self.expect(self.loc("#note-preview h1")).to_have_text("일정")
        self.loc("#browse-notes").click()
        self.loc("#new-note").click()
        self.loc("#save-before-switch").click()
        self.expect(self.loc("#note-title")).to_have_value("")
        self.loc("#browse-notes").click()
        self.loc(".open-note").click()
        self.expect(self.loc("#note-title")).to_have_value("일정")
        self.expect(self.loc("#note-content")).to_have_value("# 일정\n- 정리")

    def test_concurrent_note_edits_can_be_saved_as_a_copy(self):
        self.new_note("두 탭", "같은 버전")
        self.save_note()
        other = self.page.context.new_page()
        other.set_default_timeout(4000)
        other.goto(self.page.url)
        other.locator("#open-notes").click()
        other.locator(".open-note").click()
        other.locator("#note-content").fill("둘째 편집본")
        self.loc("#note-content").fill("첫째 편집본")
        self.save_note()
        other.locator("#save-note").click()
        self.expect(other.locator("#note-error")).to_be_visible()
        self.expect(other.locator("#note-content")).to_have_value("둘째 편집본")
        other.locator("#note-save-copy").click()
        self.expect(other.locator("#note-save-state")).to_contain_text("v1 저장됨")
        self.loc("#browse-notes").click()
        self.expect(self.loc(".open-note")).to_have_count(2)
        for i, text in enumerate(["둘째 편집본", "첫째 편집본"]):
            self.loc(".open-note").nth(i).click()
            self.expect(self.loc("#note-content")).to_have_value(text)
            self.loc("#browse-notes").click()
        self.loc(".note-row .remove").first.click()
        self.loc('#delete-note [value="delete"]').click()
        self.expect(self.loc(".open-note")).to_have_count(1)
        self.loc(".open-note").click()
        self.expect(self.loc("#note-content")).to_have_value("첫째 편집본")
