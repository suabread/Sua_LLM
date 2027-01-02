"""Exercise review, editing and partial recovery in a disposable local workspace."""

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class TaskReviewTest(BrowserFixture):
    def setUp(self):
        super().setUp()
        # BrowserFixture blocks task endpoints by default. Only accept our own
        # test server and a small subset of deterministic local file commands.
        self.workspace = self.store.path.parent / "workspace"
        self.agent = self.loc("#agent")
        self.page.route(self.page.url + "api/plan", self.allow_local_files)
        self.page.route(self.page.url + "api/execute", lambda route: route.continue_())
        self.blocks = self.loc("#task-steps .task-block")
        self.edits = self.loc("#task-editor .task-block")
        self.approve = self.loc("#execute-task")
        self.retry = self.loc("#resume-task")
        self.preview = self.loc("#review-edit")
        self.results = self.loc("#task-results .task-block")

    def allow_local_files(self, route):
        for line in route.request.post_data_json["message"].splitlines():
            if line.partition(" ")[0] not in ("/write", "/files", "/index", "/read"):
                self.errors.append("unexpected task")
                return route.abort()
        route.continue_()

    def plan(self, message):
        self.loc("#open-agent").click()
        self.loc("#task-message").fill(message)
        self.loc("#plan-task").click()
        self.expect(self.approve).to_be_visible()

    def test_edit_order_drop_and_multiline_write_need_another_preview(self):
        self.plan("/read 시작.md\n/files\n/write 시작.md | 원문")
        self.loc("#edit-task").click()
        self.expect(self.approve).to_be_hidden()
        self.edits.nth(2).locator("textarea").fill("첫째\n/files")
        self.edits.nth(2).locator("input").fill("수정.md")
        self.agent.get_by_role("button", name="2단계 제외").click()
        self.agent.get_by_role("button", name="2단계 위로").click()
        self.edits.nth(1).locator("input").fill("../금지.md")
        self.preview.click()
        self.expect(self.loc("#task-error")).to_be_visible()
        self.expect(self.edits.nth(0).locator("textarea")).to_have_value("첫째\n/files")
        self.edits.nth(1).locator("input").fill("수정.md")
        self.preview.click()
        self.expect(self.blocks).to_have_count(2)
        self.expect(self.blocks.nth(0)).to_contain_text("새 파일 작성")
        self.expect(self.blocks.nth(1)).to_contain_text("수정.md")
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.approve.click()
        self.expect(self.results).to_have_count(2)
        self.expect(self.retry).to_be_hidden()
        self.assertEqual((self.workspace / "수정.md").read_text(encoding="utf-8"), "첫째\n/files")
        self.loc("#view-task").click()
        self.expect(self.answers).to_contain_text("수정.md")

    def test_fix_failed_step_and_continue_once_in_same_chat(self):
        self.plan("/write 기록.md | 새 기록\n/read 잘못.md\n/index 기록.md")
        self.approve.click()
        self.expect(self.results).to_have_count(2)
        self.expect(self.results.nth(1)).to_contain_text("실패")
        self.expect(self.loc("#task-progress")).to_contain_text("미실행 1개")
        self.retry.click()
        self.expect(self.edits).to_have_count(2)
        self.expect(self.edits.nth(0)).to_contain_text("파일 읽기")
        self.loc("#discard-edit").click()
        self.retry.click()
        self.edits.nth(0).locator("input").fill("기록.md")
        self.preview.click()
        self.expect(self.blocks).to_have_count(2)
        self.expect(self.approve).to_be_visible()
        self.assertEqual(self.store.documents(), [])
        self.approve.click()
        self.expect(self.loc("#task-progress")).to_contain_text("모두 마쳤어요")
        self.expect(self.retry).to_be_hidden()
        self.assertEqual(len(self.store.documents()), 1)
        self.loc("#view-task").click()
        self.expect(self.answers).to_have_count(2)
        self.assertEqual(len(self.store.chats()), 1)

    def test_mobile_cancel_edit_keeps_plan_and_never_executes(self):
        self.page.set_viewport_size({"width": 320, "height": 690})
        self.page.emulate_media(color_scheme="dark")
        self.loc("#open-agent").click()
        self.loc('#examples button[data-task^="/write"]').click()
        self.loc("#plan-task").click()
        self.expect(self.blocks).to_have_count(3)
        self.loc("#edit-task").click()
        self.expect(self.edits).to_have_count(3)
        self.assertTrue(self.agent.evaluate("el => el.scrollWidth <= el.clientWidth"))
        self.edits.nth(0).locator("input").fill("취소.md")
        self.loc("#discard-edit").click()
        self.expect(self.blocks.nth(0)).to_contain_text("일정.md")
        self.loc("#cancel-task").click()
        self.expect(self.agent).to_be_hidden()
        self.assertEqual(self.store.chats(), [])
        self.assertEqual(list(self.workspace.iterdir()), [])
