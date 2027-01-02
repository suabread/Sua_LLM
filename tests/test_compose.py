"""Chrome tests for local-only prompt insertion and keyboard handling."""

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class ComposeTest(BrowserFixture):
    def test_keyboard_palette_inserts_once_without_sending(self):
        self.prompt.fill("/")
        active = self.loc('#prompt-choices [aria-selected="true"]')
        self.expect(active).to_contain_text("글 다듬기")
        self.prompt.press("ArrowUp")
        self.expect(active).to_contain_text("회의록 정리")
        self.prompt.press("ArrowDown")
        self.expect(active).to_contain_text("글 다듬기")
        self.prompt.fill("/요약")
        self.expect(self.loc('#prompt-choices [role="option"]')).to_have_count(1)
        self.prompt.press("Enter")
        self.expect(self.loc("#prompt-palette")).to_be_hidden()
        self.expect(self.prompt).to_have_value("다음 내용에서 핵심만 세 줄로 요약해 줘.\n")
        self.expect(self.prompt).to_be_focused()
        self.prompt.fill("/CODe")
        self.prompt.press("Tab")
        self.assertIn("다음 코드", self.prompt.input_value())
        self.prompt.fill("/plan")
        self.loc("#send").click()
        self.assertIn("단계별 계획", self.prompt.input_value())
        self.assertEqual(self.store.chats(), [])
        self.prompt.press("Enter")
        self.expect(self.answers).to_have_text("모의 답변 1")
        self.prompt.fill("/plan")
        self.expect(self.loc("#example-plan")).to_be_in_viewport()
        self.prompt.press("Enter")
        self.expect(self.questions).to_have_count(1)

    def test_ime_escape_unknown_command_and_literal_slash(self):
        self.prompt.fill("/번역")
        self.prompt.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
        self.expect(self.prompt).to_have_value("/번역")
        self.expect(self.loc("#example-translate")).to_be_visible()
        self.prompt.press("Escape")
        self.expect(self.loc("#prompt-palette")).to_be_hidden()
        self.expect(self.prompt).to_have_value("/번역")
        self.prompt.fill("/files")
        self.prompt.press("Enter")
        self.expect(self.loc(".example-empty")).to_be_visible()
        self.expect(self.prompt).to_have_value("/files")
        self.prompt.press("Shift+Enter")
        self.expect(self.prompt).to_have_value("/files\n")
        self.expect(self.loc("#prompt-palette")).to_be_hidden()
        self.assertEqual(self.store.chats(), [])
        self.prompt.fill("/files")
        self.prompt.press("Escape")
        self.prompt.press("Enter")
        self.expect(self.questions).to_contain_text("/files")
        self.expect(self.answers).to_have_text("모의 답변 1")

    def test_existing_draft_never_truncated_by_starter_or_palette(self):
        self.page.set_viewport_size({"width": 1440, "height": 960})
        self.prompt.fill("우리 팀의 개발 일정")
        self.loc("#more-prompts").click()
        self.loc("#example-compare").click()
        self.assertTrue(self.prompt.input_value().endswith("\n우리 팀의 개발 일정"))
        self.assertIn("선택지", self.prompt.input_value())
        self.loc("#starters button").first.click()
        self.assertTrue(self.prompt.input_value().startswith("다음 글"))
        draft = "예시" * 2000
        self.prompt.fill(draft)
        self.loc("#starters button").first.click()
        self.expect(self.prompt).to_have_value(draft)
        self.assertEqual(self.store.chats(), [])

    def test_mobile_dark_palette_placement(self):
        self.page.emulate_media(color_scheme="dark")
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.reload()
        self.expect(self.loc("#more-prompts")).to_be_in_viewport(ratio=1)
        self.loc("#more-prompts").click()
        self.expect(self.loc("#prompt-palette")).to_be_in_viewport(ratio=1)
        self.prompt.press("ArrowUp")
        self.expect(self.loc("#example-meeting")).to_be_in_viewport(ratio=1)
        self.loc("#example-meeting").click()
        self.expect(self.loc("#send")).to_be_in_viewport(ratio=1)
        self.assertIn("회의 내용", self.prompt.input_value())
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            'html,body,#workspace,#entry,#starters,#starters button'
        )].filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.tagName)"""), [])
        self.assertEqual(self.store.chats(), [])
