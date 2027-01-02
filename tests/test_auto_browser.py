"""Chrome checks the resolved local mode on each live and restored answer."""

from unittest.mock import patch

if __package__:
    from .test_browser import BrowserEngine, BrowserFixture
else:
    from test_browser import BrowserEngine, BrowserFixture


GROUPS = "학생 48명을 6명씩 나누면 몇 모둠인가요?"


class AutoBrowserTest(BrowserFixture):
    def setUp(self):
        self.modes = []

        def select(engine, mode):
            self.modes.append(mode)
            return engine

        self.enterContext(patch.object(BrowserEngine, "deep_ready", True, create=True))
        self.enterContext(patch.object(BrowserEngine, "for_mode", select, create=True))
        super().setUp()
        self.labels = self.loc("#messages .reply-model")
        self.loc("#choose-model").click()
        self.loc("#local-auto").click()
        self.expect(self.loc("#quick-depth")).to_contain_text("자동")

    def send(self, question, number, label):
        self.prompt.fill(question)
        self.prompt.press("Enter")
        self.expect(self.answers.last).to_have_text(f"모의 답변 {number}")
        self.expect(self.labels.last).to_contain_text(label)
        self.expect(self.loc("#send")).to_be_disabled()

    def test_auto_routes_each_question_and_restores_actual_answer_labels(self):
        self.send("오늘도 반가워", 1, "빠른 답변")
        self.assertNotIn("deep", self.modes)
        self.send(GROUPS, 2, "심층 사고")
        self.assertIn("deep", self.modes)
        self.expect(self.loc("#quick-depth")).to_contain_text("자동")
        messages = self.store.chat(self.store.chats()[0]["id"])["messages"]
        self.assertEqual([m["model_tag"] for m in messages[1::2]], ["local:fast", "local:deep"])
        self.page.reload()
        self.history.first.click()
        self.expect(self.labels.first).to_contain_text("빠른 답변")
        self.expect(self.labels.last).to_contain_text("심층 사고")

    def test_explicit_fast_overrides_auto_for_the_same_math_question(self):
        self.send(GROUPS, 1, "심층 사고")
        self.loc("#choose-model").click()
        self.loc("#local-fast").click()
        self.expect(self.loc("#quick-depth")).not_to_contain_text("자동")
        self.modes.clear()
        self.send(GROUPS, 2, "빠른 답변")
        self.assertNotIn("deep", self.modes)
        self.expect(self.labels.first).to_contain_text("심층 사고")
