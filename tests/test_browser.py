"""Opt-in Chrome tests. Set SUA_BROWSER_TEST=1 with Playwright and Chrome installed."""

import asyncio
import os
from pathlib import Path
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
class BrowserTest(unittest.TestCase):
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
        sock.bind(("127.0.0.1", 0))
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
