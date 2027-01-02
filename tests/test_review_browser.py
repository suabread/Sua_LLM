"""Exercise the two local passes and source-linked conditions in Chrome."""

from unittest.mock import patch

if __package__:
    from .test_browser import BrowserEngine, BrowserFixture
else:
    from test_browser import BrowserEngine, BrowserFixture


class ReviewBrowserTest(BrowserFixture):
    def setUp(self):
        self.enterContext(patch.object(BrowserEngine, "deep_ready", True, create=True))
        self.enterContext(patch.object(BrowserEngine, "for_mode", lambda engine, mode: engine, create=True))
        super().setUp()
        self.panel = self.loc("#chat-context")
        self.filter = self.loc("#context-filter")

    def select_review(self):
        self.loc("#choose-model").click()
        self.loc("#local-review").click()
        self.expect(self.loc("#quick-depth")).to_have_text("검토 답변")

    def send(self, question):
        self.prompt.fill(question)
        self.prompt.press("Enter")

    def test_review_draft_is_never_rendered_or_saved(self):
        self.select_review()
        self.send("검토할 질문")
        self.expect(self.answers).to_have_text("모의 답변 2")
        self.expect(self.loc(".reply-model")).to_have_text("수아 · 검토 답변")
        self.expect(self.loc(".review-notes summary")).to_have_text("답변 검토 내역")
        self.assertNotIn("모의 답변 1", self.loc("#messages").text_content())
        self.page.reload()
        self.history.first.click()
        self.expect(self.answers).to_have_text("모의 답변 2")
        self.expect(self.loc(".reply-model")).to_have_text("수아 · 검토 답변")
        self.expect(self.loc(".review-notes")).to_have_count(0)

    def test_cancelling_a_draft_restores_the_prompt_without_a_partial_turn(self):
        self.select_review()
        self.send("중지 테스트")
        self.expect(self.loc(".waiting")).to_contain_text("초안을 작성")
        self.loc("#send").click()
        self.expect(self.questions).to_have_count(0)
        self.expect(self.prompt).to_have_value("중지 테스트")
        self.expect(self.history).to_have_count(0)
        self.assertEqual(self.store.chats(), [])
        self.loc("#quick-depth").click()
        self.send("계속")
        self.expect(self.answers).to_have_text("모의 답변 2")

    def test_checkable_mismatch_is_shown_even_on_small_screen(self):
        async def stream(engine, messages):
            yield "7 × 9 = 62"

        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.emulate_media(color_scheme="dark")
        self.select_review()
        with patch.object(BrowserEngine, "stream", stream):
            self.send("계산해 줘")
            self.expect(self.loc(".review-warning code")).to_have_text("7 × 9 = 63")
        self.expect(self.answers).to_have_text("7 × 9 = 62")
        self.assertTrue(self.loc(".review-warning").evaluate("e => e.scrollWidth <= e.clientWidth + 1"))

    def test_recap_conflicts_corrections_and_source_navigation(self):
        cid = self.store.create_chat("봄맞이 행사")["id"]
        for text in ("소나무 회의 정원은 30명이야.", "소나무 회의 정원은 45명이야.",
                     "소나무 회의 장소는 강당이야.", "장소를 별관으로 변경했어.",
                     "소나무 회의 예산은 50만원이야.", "예산은 미정이야."):
            self.store.add_message(cid, "user", text)
            self.store.add_message(cid, "assistant", "네.", model_tag="local:fast")
        self.page.reload()
        self.history.first.click()
        self.expect(self.answers).to_have_count(6)
        self.page.set_viewport_size({"width": 320, "height": 680})
        self.page.emulate_media(color_scheme="dark")
        self.loc("#open-context").click()
        self.loc("#context-summary").click()
        self.expect(self.panel.locator(".condition")).to_have_count(3)
        self.expect(self.panel.locator(".condition.withdrawn")).to_contain_text("철회됨")
        self.expect(self.panel.locator(".condition.updated")).to_contain_text("별관")
        self.expect(self.panel.locator(".condition.conflict")).to_contain_text("확인 필요")
        self.assertTrue(self.panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1"))
        self.filter.fill("강당")
        self.expect(self.loc("#context-count")).to_have_text("1건")
        self.panel.locator(".context-link").last.click()
        self.expect(self.questions.nth(2)).to_be_focused()
        self.send("소나무 회의 정원은?")
        conflict = self.loc("#messages .condition.conflict")
        self.expect(conflict).to_contain_text("45명")
        self.expect(conflict).to_contain_text("30명")
        conflict.locator(".context-link").first.click()
        self.expect(self.questions.nth(1)).to_be_focused()
