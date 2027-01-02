"""Real local retrieval and Chrome with synthetic records and model output."""

from unittest.mock import patch

if __package__:
    from .test_browser import BrowserEngine, BrowserFixture
else:
    from test_browser import BrowserEngine, BrowserFixture


TEXT = "개발부의 납품일은 금요일입니다.\n예약 [A+] 1건, 대기 [a+] 2건."
QUESTION = "납품일이 언제야?"
ANSWER = "금요일입니다 [1]. 미등록 [9]. 인라인 `[1]`\n\n~~~text\n[1]\n~~~"


class EvidenceBrowserTest(BrowserFixture):
    def setUp(self):
        self.local, self.cloud = [], []

        async def stream(engine, messages):
            self.local.append(messages)
            yield ANSWER

        async def remote(provider, model, key, messages):
            self.cloud.append(messages)
            yield "외부 답변"

        self.enterContext(patch.object(BrowserEngine, "stream", stream))
        self.enterContext(patch("local_ai.app.stream_cloud", remote))
        super().setUp()
        self.doc = self.store.add_document("개발부.md", TEXT)
        self.store.add_document("홍보부.md", "홍보부의 납품일은 토요일입니다.")
        self.dialog = self.loc("#evidence")
        self.rows = self.loc("#scope-docs label")
        self.apply = self.loc("#scope-apply")
        self.badge = self.loc("#focus-docs")
        self.links = self.loc("#messages .citation")
        self.reader = self.loc("#doc-reader")
        self.mark = self.loc("#reader-text mark")

    def open_picker(self):
        self.loc("#use-docs").click()
        self.expect(self.dialog).to_be_visible()
        self.loc("#scope-pick").click()
        self.expect(self.rows.first).to_be_visible()

    def pick(self, name="개발부.md"):
        self.open_picker()
        self.rows.filter(has_text=name).click()
        self.apply.click()
        self.expect(self.badge).to_contain_text(name)

    def send(self):
        self.prompt.fill(QUESTION)
        self.prompt.press("Enter")
        self.expect(self.links).to_have_count(1)
        self.expect(self.loc("#send")).to_be_disabled()

    def test_manual_selection_preview_reader_find_and_draft(self):
        self.prompt.fill(QUESTION)
        self.open_picker()
        self.expect(self.apply).to_be_disabled()
        self.expect(self.loc("#preview-query")).to_have_value(QUESTION)
        self.loc("#scope-search").fill("개발")
        self.expect(self.rows).to_have_count(1)
        self.rows.click()
        self.loc("#preview-query").press("Enter")
        passages = self.loc("#preview-passages .source")
        self.expect(passages).to_have_count(1)
        self.expect(passages).to_have_attribute("data-doc-id", self.doc["id"])
        passages.locator(".source-title").click()
        self.expect(self.mark).to_have_class("cited-text")
        self.assertEqual(self.mark.text_content(), TEXT)
        find = self.loc("#reader-find")
        find.fill("[A+]")
        self.expect(self.loc("#reader-count")).to_have_text("1/2")
        self.expect(self.mark).to_have_text("[A+]")
        find.press("Enter")
        self.expect(self.mark).to_have_text("[a+]")
        find.press("Shift+Enter")
        self.expect(self.mark).to_have_text("[A+]")
        find.fill("없는 검색어")
        self.expect(self.mark).to_have_count(0)
        self.assertEqual(self.loc("#reader-text").text_content(), TEXT)
        self.page.keyboard.press("Escape")
        self.loc("#scope-clear").click()
        self.expect(passages).to_have_count(0)
        self.expect(self.apply).to_be_disabled()
        self.page.keyboard.press("Escape")
        self.expect(self.prompt).to_have_value(QUESTION)
        self.assertEqual(self.local, [])
        self.assertEqual(self.store.chats(), [])

    def test_only_selected_evidence_is_sent_and_inline_links_survive_reload(self):
        self.store.add_memory("개인기억값")
        chat = self.store.create_chat("이전 기록")
        self.store.add_message(chat["id"], "user", "이전질문값")
        self.store.add_message(chat["id"], "assistant", "이전답변값")
        self.page.reload()
        self.history.first.click()
        self.expect(self.answers).to_have_text("이전답변값")
        self.pick()
        self.send()
        messages, = self.local
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertIn("금요일", messages[0]["content"])
        self.assertNotIn("토요일", messages[0]["content"])
        self.assertNotIn("개인기억값", messages[0]["content"])
        self.assertEqual(self.store.chat(chat["id"])["messages"][-1]["content"], ANSWER)
        self.expect(self.links).to_have_text("[1]")
        self.expect(self.answers.last.locator("code")).to_have_text("[1]")
        self.expect(self.answers.last.locator("pre")).to_have_text("[1]")
        self.expect(self.answers.last.locator("code button, pre button")).to_have_count(0)
        self.links.click()
        self.expect(self.mark).to_have_text(TEXT)
        self.page.reload()
        self.history.first.click()
        self.expect(self.badge).to_be_hidden()
        self.expect(self.links).to_have_attribute("data-doc-id", self.doc["id"])
        self.links.click()
        self.expect(self.mark).to_have_text(TEXT)

    def test_removed_source_is_not_silently_replaced_by_other_documents(self):
        self.pick()
        self.send()
        self.loc("#open-documents").click()
        self.loc("#items .item").filter(has_text="개발부").locator(".remove").click()
        self.loc('#confirmation [value="delete"]').click()
        self.expect(self.links).to_have_count(0)
        self.page.keyboard.press("Escape")
        self.expect(self.badge).to_contain_text("다시 선택")
        self.prompt.fill(QUESTION)
        self.prompt.press("Enter")
        self.expect(self.loc("#notice")).to_contain_text("다시 선택")
        self.expect(self.prompt).to_have_value(QUESTION)
        self.assertEqual(len(self.local), 1)
        self.expect(self.answers).to_have_count(1)
        self.badge.click()
        self.expect(self.loc("#scope-error")).to_be_visible()
        self.expect(self.apply).to_be_disabled()

    def test_external_request_omits_local_selection_and_sources(self):
        self.pick()
        self.loc("#choose-model").click()
        self.loc("#use-openai").click()
        self.loc("#provider-key").fill("browser-placeholder")
        self.loc("#provider-model").fill("gpt-test")
        self.loc("#apply-provider").click()
        self.expect(self.badge).to_be_hidden()
        self.expect(self.loc("#use-docs")).to_be_hidden()
        self.prompt.fill(QUESTION)
        self.prompt.press("Enter")
        self.expect(self.loc("#outgoing-question")).to_have_text(QUESTION)
        self.assertEqual(self.cloud, [])
        with self.page.expect_request("**/api/chat") as request:
            self.loc("#confirm-cloud").click()
        self.expect(self.answers.last).to_have_text("외부 답변")
        self.assertNotIn("document_ids", request.value.post_data_json)
        self.assertFalse(request.value.post_data_json["use_docs"])
        self.assertEqual(self.cloud, [[{"role": "user", "content": QUESTION}]])
        self.expect(self.loc("#messages .source")).to_have_count(0)

    def test_retry_preserves_selected_evidence_without_expanding_scope(self):
        self.pick()
        self.send()
        self.loc(".retry-answer").last.click()
        self.expect(self.badge).to_contain_text("개발부.md")
        self.expect(self.links).to_have_count(1)
        self.expect(self.history).to_have_count(2)
        self.assertEqual(len(self.local), 2)
        self.assertIn("금요일", self.local[-1][0]["content"])
        self.assertNotIn("토요일", self.local[-1][0]["content"])

    def test_selection_limit_and_turn_off(self):
        for i in range(5):
            self.store.add_document(f"추가 {i}", f"추가 본문 {i}")
        self.open_picker()
        self.expect(self.rows).to_have_count(7)
        for i in range(6):
            self.rows.nth(i).click()
        self.expect(self.rows.last.locator("input")).to_be_disabled()
        self.loc("#scope-clear").click()
        self.expect(self.rows.last.locator("input")).to_be_enabled()
        self.loc("#scope-off").click()
        self.expect(self.loc("#scope-preview")).to_be_hidden()
        self.apply.click()
        self.expect(self.loc("#use-docs")).to_have_attribute("aria-pressed", "false")
        self.prompt.fill(QUESTION)
        self.prompt.press("Enter")
        self.expect(self.answers).to_contain_text("미등록")
        self.expect(self.links).to_have_count(0)
        self.expect(self.loc("#messages .source")).to_have_count(0)

    def test_narrow_project_excludes_unlinked_documents_in_preview_and_answer(self):
        name = "연구문서" * 30 + ".md"
        doc = self.store.add_document(name, "제삼부의 납품일은 목요일입니다.")
        self.store.create_project("연구", "", [doc["id"]])
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.emulate_media(color_scheme="dark")
        self.page.reload()
        self.loc("#expand").click()
        self.loc("#open-projects").click()
        self.loc("#project-list .choose-project").click()
        self.prompt.fill(QUESTION)
        self.open_picker()
        self.expect(self.rows).to_have_count(1)
        self.expect(self.rows).to_contain_text(name)
        self.rows.click()
        self.loc("#preview-run").click()
        self.expect(self.loc("#preview-passages .source")).to_have_attribute("data-doc-id", doc["id"])
        self.apply.click()
        self.send()
        self.assertIn("목요일", self.local[0][0]["content"])
        self.assertNotIn("금요일", self.local[0][0]["content"])
        self.links.click()
        self.expect(self.mark).to_contain_text("목요일")
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            'html,body,#workspace,#composer,#focus-docs,#doc-reader,#reader-bar,#reader-text'
        )].filter(n => n.scrollWidth > n.clientWidth + 1).map(n => n.id || n.tagName)"""), [])
