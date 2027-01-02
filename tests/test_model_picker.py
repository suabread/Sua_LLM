"""Chrome exercises the model picker against a local app and synthetic responses."""

from unittest.mock import patch

from local_ai.engine import ModelError

if __package__:
    from .test_browser import BrowserEngine, BrowserFixture
else:
    from test_browser import BrowserEngine, BrowserFixture


class ModelPickerTest(BrowserFixture):
    def setUp(self):
        self.calls = []
        self.failure = False
        self.enterContext(patch("local_ai.app.stream_cloud", self.mock_cloud))
        self.enterContext(patch.object(BrowserEngine, "deep_ready", True, create=True))
        self.enterContext(patch.object(BrowserEngine, "for_mode", lambda engine, mode: engine, create=True))
        super().setUp()

    async def mock_cloud(self, provider, model, key, messages):
        self.calls.append((provider, model, messages))
        if self.failure:
            raise ModelError("테스트 연결 실패")
        yield "모의 외부 답변 " + str(len(self.calls))

    def connect(self):
        self.loc("#choose-model").click()
        self.loc("#use-openai").click()
        self.expect(self.loc("#provider-key")).to_have_attribute("type", "password")
        self.loc("#provider-key").fill("browser-placeholder")
        self.loc("#provider-model").fill("gpt-test")
        self.loc("#apply-provider").click()
        self.expect(self.loc("#model-picker")).to_be_hidden()
        self.expect(self.loc("#provider-key")).to_have_value("")
        self.expect(self.loc("#choose-model")).to_contain_text("GPT")

    def review(self, text):
        self.prompt.fill(text)
        self.prompt.press("Enter")
        self.expect(self.loc("#cloud-review")).to_be_visible()
        self.expect(self.loc("#outgoing-question")).to_have_text(text)
        self.expect(self.loc("#cloud-target")).to_contain_text("gpt-test")

    def confirm(self, number):
        self.loc("#confirm-cloud").click()
        self.expect(self.answers.last).to_have_text("모의 외부 답변 " + str(number))
        self.expect(self.loc("#send")).to_be_disabled()

    def test_cancel_preserves_draft_and_continuation_requires_opt_in(self):
        self.connect()
        self.expect(self.loc("#use-docs")).to_be_hidden()
        self.expect(self.loc("#attach")).to_be_hidden()
        self.review("처음 질문")
        self.expect(self.loc("#continue-remote")).to_be_hidden()
        self.loc('#cloud-review [value="cancel"]').click()
        self.expect(self.prompt).to_be_focused()
        self.expect(self.prompt).to_have_value("처음 질문")
        self.expect(self.loc("#outgoing-question")).to_be_empty()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.chats(), [])

        self.prompt.press("Enter")
        self.confirm(1)
        self.expect(self.loc(".reply-model.external")).to_contain_text("GPT · gpt-test")
        self.assertEqual(self.calls[0], ("openai", "gpt-test", [{"role": "user", "content": "처음 질문"}]))
        self.review("이어서 질문")
        self.expect(self.loc("#continue-remote")).not_to_be_checked()
        self.loc("#continue-remote").check()
        self.loc("#outgoing-history summary").click()
        self.expect(self.loc("#outgoing-history div")).to_contain_text("처음 질문")
        self.expect(self.loc("#outgoing-history div")).to_contain_text("모의 외부 답변 1")
        self.assertEqual(len(self.calls), 1)
        self.confirm(2)
        self.assertEqual([m["content"] for m in self.calls[1][-1]],
                         ["처음 질문", "모의 외부 답변 1", "이어서 질문"])
        self.review("별도 질문")
        self.expect(self.loc("#continue-remote")).not_to_be_checked()
        self.confirm(3)
        self.assertEqual(self.calls[2][-1], [{"role": "user", "content": "별도 질문"}])
        self.loc("#new-chat").click()
        self.expect(self.loc("#choose-model")).to_contain_text("수아")
        self.expect(self.loc("#use-docs")).to_be_visible()
        self.history.first.click()
        self.expect(self.loc(".reply-model.external")).to_have_count(3)
        self.expect(self.loc("#back-local")).to_be_hidden()

    def test_forget_and_reload_require_new_temporary_credentials(self):
        self.connect()
        self.loc("#choose-model").click()
        self.expect(self.loc("#use-openai")).to_contain_text("임시 키")
        self.loc("#edit-openai").click()
        self.expect(self.loc("#provider-key")).to_have_value("")
        with self.page.expect_response("**/api/model-sessions") as removed:
            self.loc("#forget-key").click()
        self.assertEqual(removed.value.request.method, "DELETE")
        self.assertTrue(removed.value.ok)
        self.expect(self.loc("#use-openai")).to_contain_text("키 연결")
        self.page.keyboard.press("Escape")
        self.expect(self.loc("#choose-model")).to_contain_text("수아")
        self.connect()
        self.assertFalse(self.page.evaluate("""() => [localStorage, sessionStorage].some(storage =>
            JSON.stringify(storage).includes('browser-placeholder'))"""))
        self.page.reload()
        self.expect(self.loc("#choose-model")).to_contain_text("수아")
        self.loc("#choose-model").click()
        self.loc("#use-openai").click()
        self.expect(self.loc("#provider-key")).to_have_value("")
        self.expect(self.loc("#forget-key")).to_be_hidden()
        self.assertEqual(self.calls, [])

    def test_first_external_error_restores_prompt_without_creating_history(self):
        self.connect()
        self.failure = True
        self.review("다시 보낼 질문")
        with self.assertLogs("uvicorn.error", level="WARNING"):
            self.loc("#confirm-cloud").click()
            self.expect(self.loc("#notice")).to_contain_text("테스트 연결 실패")
        self.expect(self.prompt).to_have_value("다시 보낼 질문")
        self.expect(self.questions).to_have_count(0)
        self.assertEqual(self.store.chats(), [])
        self.loc("#back-local").click()
        self.prompt.press("Enter")
        self.expect(self.answers).to_have_text("모의 답변 1")
        self.assertEqual(len(self.calls), 1)

    def test_switching_between_providers_never_offers_prior_turns(self):
        for index, (provider, label, prefix) in enumerate((
            ("gemini", "Gemini", "gemini-"), ("anthropic", "Claude", "claude-"),
        ), 1):
            self.loc("#choose-model").click()
            self.loc("#use-" + provider).click()
            model = self.loc("#provider-model").input_value()
            self.assertTrue(model.startswith(prefix))
            self.loc("#provider-key").fill("browser-placeholder")
            self.loc("#apply-provider").click()
            self.expect(self.loc("#choose-model")).to_contain_text(label)
            self.prompt.fill(label + " 질문")
            self.prompt.press("Enter")
            self.expect(self.loc("#cloud-target")).to_contain_text(label)
            self.expect(self.loc("#continue-remote")).to_be_hidden()
            self.confirm(index)
            self.assertEqual(self.calls[-1], (provider, model, [{"role": "user", "content": label + " 질문"}]))

    def test_local_modes_keep_answer_labels_across_turns(self):
        self.loc("#choose-model").click()
        self.loc("#local-deep").click()
        self.expect(self.loc("#quick-depth")).to_have_attribute("aria-pressed", "true")
        for i, mode in enumerate(("심층 사고", "빠른 답변"), 1):
            if i == 2:
                self.loc("#quick-depth").click()
            self.prompt.fill("로컬 질문 " + str(i))
            self.prompt.press("Enter")
            self.expect(self.answers.last).to_have_text("모의 답변 " + str(i))
            self.expect(self.loc(".reply-model").last).to_contain_text(mode)
        self.assertEqual(self.calls, [])
        self.assertEqual([m["model_tag"] for m in self.store.chat(self.store.chats()[0]["id"])["messages"][1::2]],
                         ["local:deep", "local:fast"])

    def test_mobile_dark_model_selection_and_long_review(self):
        self.page.emulate_media(color_scheme="dark")
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.reload()
        self.expect(self.loc("#choose-model")).to_be_in_viewport(ratio=1)
        self.connect()
        self.expect(self.loc("#back-local")).to_be_in_viewport(ratio=1)
        self.review("질문" * 1500)
        self.expect(self.loc("#confirm-cloud")).to_be_in_viewport(ratio=1)
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            'html,body,#workspace,#composer,#model-bar,#cloud-review,#outgoing-question'
        )].filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.id || node.tagName)"""), [])
        self.page.keyboard.press("Escape")
        self.expect(self.prompt).to_have_value("질문" * 1500)
        self.assertEqual(self.calls, [])
