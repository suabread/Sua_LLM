"""Search, source jumps, per-chat pins and stale tabs in an isolated Chrome session."""

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class ChatContextBrowserTest(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.panel = self.loc("#chat-context")
        self.search = self.loc("#context-filter")
        self.rows = self.loc("#context-results .context-row")
        self.automatic = self.loc("#context-auto")
        self.pins = self.loc("#messages .question-pin")
        self.references = self.loc("#messages .earlier")

    def seed(self, pairs=12):
        self.chat_id = self.store.create_chat("가을소풍 준비")["id"]
        for i in range(pairs):
            question = "가을소풍 집합 장소는 노을무대 앞이야." if not i else f"연습 문제 {i}"
            self.store.add_message(self.chat_id, "user", question)
            self.store.add_message(self.chat_id, "assistant", f"풀이 {i}", model_tag="local:fast")
        self.page.reload()
        self.history.first.click()
        self.expect(self.pins).to_have_count(pairs)

    def send(self, question):
        count = self.answers.count()
        self.prompt.fill(question)
        self.prompt.press("Enter")
        self.expect(self.loc("#messages .answer:not(.pending)")).to_have_count(count + 1)

    def test_automatic_link_then_pin_and_disable_automatic_across_reload(self):
        self.expect(self.loc("#open-context")).to_be_hidden()
        self.seed()
        self.send("가을소풍 집합 장소는 어디였지?")
        self.references.locator("summary").click()
        link = self.references.locator("button")
        self.expect(link).to_contain_text("자동")
        self.expect(link).to_contain_text("노을무대")
        link.click()
        self.expect(self.questions.first).to_be_focused()
        self.expect(self.questions.first).to_be_in_viewport()
        self.pins.first.click()
        self.expect(self.pins.first).to_have_attribute("aria-pressed", "true")
        self.loc("#current-options").click()
        self.loc("#search-in-chat").click()
        self.expect(self.automatic).to_be_enabled()
        self.automatic.uncheck()
        self.expect(self.automatic).to_be_enabled()
        self.loc("#context-pinned").click()
        self.expect(self.rows).to_have_count(1)
        self.page.keyboard.press("Escape")
        self.page.reload()
        self.history.first.click()
        self.expect(self.references).to_have_count(0)
        self.expect(self.loc("#open-context span")).to_have_text("1")
        self.loc("#open-context").click()
        self.expect(self.automatic).to_be_enabled()
        self.expect(self.automatic).not_to_be_checked()
        self.panel.locator(".dismiss").click()
        self.send("어디로 가면 될까?")
        self.references.locator("summary").click()
        self.expect(self.references.locator("button")).to_contain_text("고정")
        self.loc("#new-chat").click()
        self.send("새 질문")
        self.expect(self.pins).to_have_count(1)
        self.expect(self.pins.first).to_have_attribute("aria-pressed", "false")
        self.expect(self.references).to_have_count(0)
        self.loc("#open-context").click()
        self.expect(self.automatic).to_be_checked()

    def test_search_keyboard_paging_and_pin_limits(self):
        self.seed(24)
        self.prompt.fill("작성 중")
        self.loc("#open-context").click()
        self.expect(self.rows).to_have_count(40)
        self.loc("#context-results .secondary").click()
        self.expect(self.rows).to_have_count(48)
        oldest = self.rows.last.locator(".question-pin")
        oldest.click()
        self.expect(oldest).to_have_attribute("aria-pressed", "true")
        self.expect(oldest).to_be_focused()
        oldest.click()
        self.expect(oldest).to_have_attribute("aria-pressed", "false")
        self.expect(self.rows).to_have_count(48)
        self.search.fill("없는 문자열")
        self.expect(self.rows).to_have_count(0)
        self.search.press("Escape")
        self.expect(self.panel).to_be_visible()
        self.expect(self.search).to_have_value("")
        self.search.fill("연습 문제")
        for i in range(3):
            pin = self.rows.nth(i).locator(".question-pin")
            pin.click()
            self.expect(pin).to_have_attribute("aria-pressed", "true")
        self.rows.nth(3).locator(".question-pin").click()
        self.expect(self.loc("#context-error")).to_contain_text("최대 3개")
        self.loc("#context-pinned").click()
        self.expect(self.rows).to_have_count(3)
        self.rows.first.locator(".question-pin").click()
        self.expect(self.rows).to_have_count(2)
        self.loc("#context-all").click()
        self.search.fill("풀이 10")
        self.expect(self.rows.locator("mark")).to_have_text("풀이 10")
        self.search.press("Enter")
        self.expect(self.panel).to_be_hidden()
        self.expect(self.answers.nth(10)).to_be_in_viewport()
        self.assertEqual(self.page.evaluate("CSS.highlights.get('sua-search').size"), 1)
        self.expect(self.prompt).to_have_value("작성 중")

    def test_stale_configuration_rejected_without_losing_draft(self):
        self.seed(1)
        self.store.update_context(self.chat_id, project_id=None, count=2, revision=0,
                                  automatic=False, pins=[0])
        self.loc("#open-context").click()
        self.expect(self.loc("#context-error")).to_contain_text("다른 탭")
        self.expect(self.automatic).to_be_disabled()
        self.page.keyboard.press("Escape")
        self.prompt.fill("유지할 초안")
        self.prompt.press("Enter")
        self.expect(self.loc("#notice")).to_contain_text("다른 탭")
        self.expect(self.prompt).to_have_value("유지할 초안")
        self.expect(self.questions).to_have_count(1)
        self.history.first.click()
        self.expect(self.pins.first).to_have_attribute("aria-pressed", "true")
        self.expect(self.prompt).to_have_value("유지할 초안")

    def test_mobile_search_escapes_markup_and_skips_ineligible_questions(self):
        self.seed(1)
        for text, tag, reply in (("<button>Test</button>" + "가" * 1100, "local:fast", "완료"),
                                 ("Test 둘", "openai:model", "완료"),
                                 ("Test 셋", "local:fast", "일부 [응답 중지]")):
            self.store.add_message(self.chat_id, "user", text)
            self.store.add_message(self.chat_id, "assistant", reply, model_tag=tag)
        self.history.first.click()
        self.expect(self.answers).to_have_count(4)
        self.expect(self.pins).to_have_count(1)
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.emulate_media(color_scheme="dark")
        self.loc("#open-context").click()
        self.search.fill("test")
        self.expect(self.rows).to_have_count(3)
        self.expect(self.rows.locator("button button, .question-pin")).to_have_count(0)
        for selector in ("#workspace > header", "#chat-context", "#context-results"):
            self.assertTrue(self.loc(selector).evaluate("e => e.scrollWidth <= e.clientWidth + 1"), selector)
        self.rows.last.locator(".context-link").click()
        self.expect(self.questions.nth(1)).to_be_focused()
