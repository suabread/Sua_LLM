"""Exercise comparison drafts, approval and saving with temporary Chrome data."""

from unittest.mock import patch

from local_ai.engine import ModelError

if __package__:
    from .test_browser import BrowserEngine, BrowserFixture
else:
    from test_browser import BrowserEngine, BrowserFixture


class CompareBrowserTest(BrowserFixture):
    def setUp(self):
        self.cloud = []
        self.fail_cloud = False
        self.enterContext(patch.object(BrowserEngine, "deep_ready", True, create=True))
        self.enterContext(patch.object(BrowserEngine, "for_mode", lambda engine, mode: engine, create=True))
        self.enterContext(patch("local_ai.comparison.stream_cloud", self.mock_cloud))
        self.enterContext(patch("local_ai.app.stream_cloud", self.mock_cloud))
        super().setUp()
        self.dialog = self.loc("#compare-dialog")
        self.question = self.loc("#compare-question")
        self.start = self.loc("#compare-start")
        self.cards = self.loc(".compare-card")
        self.completed = self.loc('.compare-card[data-state="done"]')
        self.confirm = self.loc("#compare-confirm")

    async def mock_cloud(self, provider, model, key, messages):
        self.cloud.append((provider, model, messages))
        if self.fail_cloud:
            raise ModelError("모의 연결 실패")
        yield "외부 답변"

    def open_compare(self, draft):
        self.prompt.fill(draft)
        self.loc("#compare-open").click()
        self.expect(self.dialog).to_be_visible()
        self.expect(self.question).to_have_value(draft)
        self.expect(self.loc("#compare-a")).to_have_value("fast")
        self.expect(self.loc("#compare-b")).to_have_value("deep")

    def connect(self, provider="openai", model="gpt-test"):
        self.loc("#choose-model").click()
        self.loc("#use-" + provider).click()
        self.loc("#provider-key").fill("browser-placeholder")
        self.loc("#provider-model").fill(model)
        self.loc("#apply-provider").click()
        self.loc("#back-local").click()

    def choose_cloud(self, draft):
        self.connect()
        self.open_compare(draft)
        self.loc("#compare-b").select_option("openai")
        self.start.click()
        self.expect(self.confirm).to_be_visible()

    def test_close_before_and_after_previews_preserves_draft_and_empty_history(self):
        self.store.save_settings(dict(self.store.settings(), memory_mode="auto"))
        draft = "보관할 초안"
        self.open_compare(draft)
        self.expect(self.loc('#compare-b option[value="openai"]')).to_be_disabled()
        self.page.keyboard.press("Escape")
        self.expect(self.dialog).to_be_hidden()
        self.expect(self.prompt).to_have_value(draft)
        self.open_compare(draft)
        self.question.fill("내 별명은 물빛이야.")
        self.start.click()
        self.expect(self.completed).to_have_count(2)
        self.expect(self.cards.locator(".compare-output")).to_have_text(["모의 답변 1", "모의 답변 2"])
        self.page.keyboard.press("Escape")
        self.expect(self.dialog).to_be_hidden()
        self.expect(self.prompt).to_have_value(draft)
        self.assertEqual(self.store.chats(), [])
        self.assertEqual(self.store.memories(), [])
        self.assertEqual(self.cloud, [])

    def test_save_one_answer_as_project_chat_and_follow_up_without_changing_original(self):
        project = self.store.create_project("연구", "간단히 설명", [])
        self.loc("#open-projects").click()
        self.loc("#project-list .choose-project").click()
        self.expect(self.loc("#project-indicator span")).to_have_text("연구")
        self.prompt.fill("기존 대화")
        self.prompt.press("Enter")
        self.expect(self.answers).to_have_text("모의 답변 1")
        original = self.store.chat(self.store.chats()[0]["id"])
        self.open_compare("기존 대화의 초안")
        self.question.fill("비교할 질문")
        self.start.click()
        self.expect(self.completed).to_have_count(2)
        self.assertEqual(len(self.store.chats()), 1)
        self.cards.last.locator(".compare-keep").click()
        self.expect(self.dialog).to_be_hidden()
        self.expect(self.history).to_have_count(2)
        self.expect(self.answers).to_have_text("모의 답변 3")
        selected = next(c for c in self.store.chats() if c["id"] != original["id"])
        self.assertEqual(selected["project_id"], project["id"])
        saved = self.store.chat(selected["id"])["messages"]
        self.assertEqual([m["content"] for m in saved], ["비교할 질문", "모의 답변 3"])
        self.assertEqual(saved[1]["model_tag"], "local:deep")
        self.prompt.fill("이어서 설명해 줘")
        self.prompt.press("Enter")
        self.expect(self.answers).to_have_text(["모의 답변 3", "모의 답변 4"])
        self.assertEqual(len(self.store.chat(selected["id"])["messages"]), 4)
        self.history.filter(has_text="기존 대화").click()
        self.expect(self.prompt).to_have_value("기존 대화의 초안")
        self.assertEqual(self.store.chat(original["id"]), original)

    def test_cancel_then_confirm_sends_only_the_comparison_question(self):
        self.store.add_memory("개인 기억")
        self.store.add_document("기획", "공개하지 않는 문서")
        self.prompt.fill("로컬에서만 할 질문")
        self.prompt.press("Enter")
        self.expect(self.answers).to_have_text("모의 답변 1")
        self.choose_cloud("기획 회의 안건 추천")
        self.expect(self.confirm).to_contain_text("기획 회의 안건 추천")
        self.expect(self.confirm).to_contain_text("gpt-test")
        self.page.keyboard.press("Escape")
        self.expect(self.confirm).to_be_hidden()
        self.expect(self.dialog).to_be_visible()
        self.assertEqual(self.cloud, [])
        self.question.fill("기획 회의 안건 세 가지")
        self.start.click()
        self.loc("#approve-comparison").click()
        self.expect(self.completed).to_have_count(2)
        self.assertEqual(self.cloud, [("openai", "gpt-test", [
            {"role": "user", "content": "기획 회의 안건 세 가지"}
        ])])
        self.cards.last.locator(".compare-keep").click()
        self.expect(self.answers).to_have_text("외부 답변")
        self.expect(self.loc(".reply-model.external")).to_contain_text("gpt-test")
        self.assertEqual(len(self.store.chats()), 2)
        self.assertEqual(len(self.cloud), 1)

    def test_retry_only_failed_cloud_card_requires_fresh_approval(self):
        self.fail_cloud = True
        self.choose_cloud("비교 테스트")
        self.loc("#approve-comparison").click()
        self.expect(self.cards.last).to_have_attribute("data-state", "error")
        self.expect(self.cards.first).to_have_attribute("data-state", "done")
        self.fail_cloud = False
        self.cards.last.locator(".compare-retry").click()
        self.expect(self.confirm).to_be_visible()
        self.assertEqual(len(self.cloud), 1)
        self.loc("#approve-comparison").click()
        self.expect(self.completed).to_have_count(2)
        self.expect(self.cards.locator(".compare-output")).to_have_text(["모의 답변 1", "외부 답변"])
        self.assertEqual(len(self.cloud), 2)
        self.assertEqual(self.store.chats(), [])

    def test_two_external_recipients_and_reset_without_saving(self):
        self.connect()
        self.connect("anthropic", "claude-test")
        self.open_compare("독립적으로 비교")
        self.loc("#compare-a").select_option("anthropic")
        self.loc("#compare-b").select_option("openai")
        self.start.click()
        for model in ("claude-test", "gpt-test"):
            self.expect(self.loc("#compare-recipients")).to_contain_text(model)
        self.assertEqual(self.cloud, [])
        self.loc("#approve-comparison").click()
        self.expect(self.completed).to_have_count(2)
        self.start.click()
        self.expect(self.question).to_be_editable()
        self.expect(self.loc("#compare-results")).to_be_hidden()
        turns = [{"role": "user", "content": "독립적으로 비교"}]
        self.assertEqual(self.cloud, [("anthropic", "claude-test", turns), ("openai", "gpt-test", turns)])
        self.assertEqual(self.store.chats(), [])

    def test_stop_prevents_second_generation_and_does_not_save_partial_answer(self):
        requests = []
        self.page.on("request", lambda req: requests.append(req.url)
                     if req.method == "POST" and req.url.endswith("/api/compare") else None)
        self.open_compare("중지 테스트")
        self.start.click()
        self.expect(self.cards.first.locator(".compare-output")).to_contain_text("모의 답변 1")
        self.loc("#compare-stop").click()
        self.expect(self.cards.first).to_have_attribute("data-state", "stopped")
        self.page.keyboard.press("Escape")
        self.expect(self.dialog).to_be_hidden()
        self.expect(self.prompt).to_have_value("중지 테스트")
        self.assertEqual(len(requests), 1)
        self.assertEqual(self.store.chats(), [])

    def test_mobile_dark_comparison_with_long_question(self):
        self.page.emulate_media(color_scheme="dark")
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.reload()
        self.expect(self.loc("#compare-open")).to_be_in_viewport(ratio=1)
        self.open_compare("질문" * 1800)
        self.start.click()
        self.expect(self.completed).to_have_count(2)
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            'html,body,#workspace,#model-bar,#compare-dialog,#compare-form,#compare-results,.compare-card'
        )].filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.id || node.tagName)"""), [])
        self.cards.first.locator(".compare-keep").click()
        self.expect(self.answers).to_have_text("모의 답변 1")
