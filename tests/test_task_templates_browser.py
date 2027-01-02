"""Local file template save, preview and project boundaries on an isolated server."""

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class TaskTemplateBrowserTest(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.workspace = self.store.path.parent / "workspace"
        self.agent = self.loc("#agent")
        self.page.route(self.page.url + "api/plan", self.files_only)
        self.page.route(self.page.url + "api/execute", lambda route: route.continue_())
        self.load = self.loc("#open-templates")
        self.rows = self.loc("#template-list .template-row")
        self.approve = self.loc("#execute-task")

    def files_only(self, route):
        if any(line.partition(" ")[0] not in ("/files", "/write", "/read")
               for line in route.request.post_data_json["message"].splitlines()):
            self.errors.append("unexpected tool")
            return route.abort()
        route.continue_()

    def save(self, name):
        self.loc("#open-agent").click()
        self.loc("#task-message").fill("/write 일정.md | 회의는 목요일\n/read 일정.md")
        self.loc("#plan-task").click()
        self.loc("#template-save summary").click()
        self.expect(self.loc("#template-warning")).to_contain_text("작업 폴더와 보관함")
        self.loc("#template-name").fill(name)
        self.loc("#save-template button").click()
        self.expect(self.loc("#template-saved")).to_contain_text(name)
        self.assertFalse((self.workspace / "일정.md").exists())

    def test_failed_list_can_retry_without_losing_the_request(self):
        self.page.route(self.page.url + "api/task-templates", lambda route: route.fulfill(
            status=503, json={"detail": "목록을 불러올 수 없어요."}), times=1)
        self.loc("#open-agent").click()
        self.loc("#task-message").fill("/files")
        self.load.click()
        self.expect(self.loc("#task-error")).to_be_visible()
        self.assertNotIn("불러오는 중", self.loc("#template-count").inner_text())
        self.loc("#close-templates").click()
        self.expect(self.loc("#task-message")).to_have_value("/files")
        self.load.click()
        self.expect(self.loc("#template-count")).to_have_text("0 / 32개")
        self.expect(self.loc("#task-error")).to_be_hidden()

    def test_reload_draft_requires_new_preview_and_approval(self):
        self.save("주간 일정")
        self.approve.click()
        self.expect(self.loc("#task-progress")).to_contain_text("모두 마쳤어요")
        self.page.reload()
        self.loc("#open-agent").click()
        self.load.click()
        self.rows.locator(".open-template").click()
        self.expect(self.approve).to_be_hidden()
        self.loc("#review-edit").click()
        self.expect(self.loc("#task-error")).to_be_visible()
        for name in self.loc("#task-editor input").all():
            name.fill("다음 일정.md")
        self.loc("#task-editor textarea").fill("회의는 금요일")
        self.loc("#review-edit").click()
        self.expect(self.loc("#task-steps")).to_contain_text("회의는 금요일")
        target = self.workspace / "다음 일정.md"
        self.assertFalse(target.exists())
        self.approve.click()
        self.expect(self.loc("#task-progress")).to_contain_text("모두 마쳤어요")
        self.assertEqual(target.read_text("utf8"), "회의는 금요일")
        self.assertEqual((self.workspace / "일정.md").read_text("utf8"), "회의는 목요일")

    def test_project_mobile_draft_back_and_delete(self):
        self.store.create_project("연습", "", [])
        self.loc("#open-projects").click()
        self.loc("#project-list .choose-project").click()
        self.page.set_viewport_size({"width": 320, "height": 650})
        self.page.emulate_media(color_scheme="dark")
        name = "<b>계획</b>" + "A" * 47
        self.save(name)
        self.page.keyboard.press("Escape")
        self.loc("#open-agent").click()
        self.loc("#task-message").fill("내 요청 초안")
        self.load.click()
        self.expect(self.rows).to_have_count(1)
        self.expect(self.loc("#template-scope")).to_contain_text("연습")
        self.expect(self.rows.locator("b")).to_have_count(0)
        self.expect(self.rows).to_contain_text(name)
        self.assertTrue(self.agent.evaluate("e=>e.scrollWidth <= e.clientWidth+1"))
        self.rows.locator(".open-template").click()
        self.loc("#discard-edit").click()
        self.loc("#close-templates").click()
        self.expect(self.loc("#task-message")).to_have_value("내 요청 초안")
        self.page.keyboard.press("Escape")
        self.loc("#project-indicator").click()
        self.loc("#all-chats").click()
        self.loc("#open-agent").click()
        self.load.click()
        self.expect(self.loc("#template-count")).to_have_text("0 / 32개")
        self.page.keyboard.press("Escape")
        self.loc("#expand").click()
        self.loc("#open-projects").click()
        self.loc("#project-list .choose-project").click()
        self.loc("#open-agent").click()
        self.load.click()
        self.rows.locator(".icon").click()
        self.assertTrue(self.agent.evaluate("e=>e.scrollWidth <= e.clientWidth+1"))
        self.rows.locator(".secondary").click()
        self.rows.locator(".icon").click()
        self.rows.locator(".danger").click()
        self.expect(self.loc("#template-count")).to_have_text("0 / 32개")
        self.assertEqual(self.store.chats(), [])
        self.assertFalse((self.workspace / "일정.md").exists())
