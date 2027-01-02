"""Check live calculator labels and temporary memory references in Chrome."""

from unittest.mock import patch

if __package__:
    from .test_browser import BrowserEngine, BrowserFixture
else:
    from test_browser import BrowserEngine, BrowserFixture


class ReasoningBrowserTest(BrowserFixture):
    def setUp(self):
        self.enterContext(patch.object(BrowserEngine, "deep_ready", True, create=True))
        super().setUp()
        self.labels = self.loc("#messages .reply-model")
        self.recalled = self.loc("#messages .recalled")

    def send(self, question):
        count = self.answers.count()
        self.prompt.fill(question)
        self.prompt.press("Enter")
        self.expect(self.loc("#messages .answer:not(.pending)")).to_have_count(count + 1)

    def test_auto_rate_changes_and_reopened_labels_do_not_invoke_the_model(self):
        self.loc("#choose-model").click()
        self.loc("#local-auto").click()
        self.send("58,000원에서 15% 할인하면 얼마야?")
        self.expect(self.answers.first.locator("strong")).to_have_text("49,300원")
        self.expect(self.answers.first.locator("code")).to_contain_text("(100 - 15)")
        self.expect(self.labels.first).to_contain_text("로컬 계산기")
        self.send("그럼 할인율을 25%로 바꾸면? 숫자만 주세요.")
        self.expect(self.answers.last).to_have_text("43500")
        self.expect(self.loc("#quick-depth")).to_contain_text("자동 선택")
        self.send("오늘도 반가워")
        self.expect(self.answers.last).to_have_text("모의 답변 1")
        self.page.reload()
        self.history.first.click()
        self.expect(self.labels).to_have_text(["수아 · 로컬 계산기", "수아 · 로컬 계산기", "수아 · 빠른 답변"])

    def test_memory_references_are_temporary_and_removed_on_edit(self):
        self.store.add_memory("내 별명은 물빛이다.")
        self.store.add_memory("존댓말 선호")
        self.store.add_memory("나는 재즈를 좋아한다.")
        self.send("내 별명이 뭐야?")
        self.expect(self.recalled.locator("summary")).to_have_text("모델에 전달한 기억 2개")
        self.recalled.locator("summary").click()
        rows = self.recalled.locator("li")
        self.expect(rows).to_have_text(["내 별명은 물빛이다.", "존댓말 선호"])
        self.recalled.locator(".manage-memory").click()
        self.loc("#items .item").filter(has_text="물빛").locator(".edit-memory").click()
        self.loc("#edit-content").fill("내 별명은 하늘이다.")
        self.loc("#save-edit").click()
        self.expect(rows).to_have_text(["수정되거나 삭제된 기억입니다.", "존댓말 선호"])
        self.page.keyboard.press("Escape")
        self.send("내 닉네임은 뭐야?")
        self.expect(self.recalled).to_have_count(2)
        self.page.reload()
        self.history.first.click()
        self.expect(self.answers).to_have_count(2)
        self.expect(self.recalled).to_have_count(0)
        self.assertNotIn("하늘", self.loc("#messages").inner_text())

    def test_changed_in_another_tab_and_markup_do_not_leak(self):
        self.page.set_viewport_size({"width": 320, "height": 680})
        self.page.emulate_media(color_scheme="dark")
        old = self.store.add_memory("회의 장소는 초록정원이다.")
        self.store.add_memory("회의 시간 <button>아침</button>" + "가" * 180)
        self.send("회의 일정 알려 줘.")
        self.store.delete_memory(old["id"])
        self.recalled.locator("summary").click()
        self.expect(self.recalled.locator("li")).to_have_count(2)
        self.expect(self.recalled).to_contain_text("수정되거나 삭제")
        self.expect(self.recalled).not_to_contain_text("초록정원")
        self.expect(self.recalled.locator("li button")).to_have_count(0)
        self.assertTrue(self.recalled.evaluate("e => e.scrollWidth <= e.clientWidth + 1"))
