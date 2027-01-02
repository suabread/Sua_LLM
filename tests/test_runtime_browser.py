"""Chrome verifies the local device controls without starting a model."""

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class RuntimeBrowserTest(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.runtime = dict(mode="auto", running=True, busy=False, context=16384)
        self.actions = []
        self.conflict = False
        self.pending_warm = None
        self.ready = True
        self.page.route("**/api/status", self.status)
        self.page.route("**/api/runtime", self.change)
        self.panel = self.loc("#runtime-panel")
        self.auto = self.loc("#runtime-auto")
        self.cpu = self.loc("#runtime-cpu")
        self.warm = self.loc("#runtime-warm")
        self.unload = self.loc("#runtime-unload")
        self.error = self.loc("#runtime-error")

    def status(self, route):
        device = "CUDA · 자동 배분" if self.runtime and self.runtime["mode"] == "auto" else "CPU"
        route.fulfill(json=dict(app="Sua_LLM", version="1.6.0", model="모의 실행 모델", device=device,
                                ready=self.ready, embedding=True, detail="모델 상태 확인", runtime=self.runtime))

    def change(self, route):
        request = route.request
        self.actions.append((request.method, request.post_data_json))
        if self.conflict:
            route.fulfill(status=409, json={"detail": "다른 작업이 진행 중입니다."})
            return
        action = request.post_data_json["action"]
        if action == "warm" and self.pending_warm is not None:
            # Leave this request in flight so only a browser abort can end it.
            self.pending_warm.append(route)
            return
        if action in ("cpu", "auto"):
            self.runtime["mode"] = action
        self.runtime["running"] = action == "warm"
        self.status(route)

    def open_info(self):
        self.loc("#model-info").click()
        self.expect(self.loc("#info")).to_be_visible()
        self.expect(self.panel).to_be_visible()

    def test_change_device_then_reopen_without_changing_draft(self):
        self.prompt.fill("편집 중인 질문")
        self.open_info()
        self.expect(self.auto).to_have_attribute("aria-pressed", "true")
        self.auto.click()
        self.expect(self.unload).to_be_enabled()
        self.assertEqual(self.actions, [])
        self.cpu.click()
        self.expect(self.cpu).to_have_attribute("aria-pressed", "true")
        self.expect(self.auto).to_have_attribute("aria-pressed", "false")
        self.expect(self.unload).to_be_disabled()
        self.page.keyboard.press("Escape")
        self.expect(self.prompt).to_have_value("편집 중인 질문")
        self.open_info()
        self.expect(self.cpu).to_have_attribute("aria-pressed", "true")
        self.auto.click()
        self.expect(self.auto).to_have_attribute("aria-pressed", "true")
        self.assertEqual(self.actions, [("POST", {"action": "cpu"}), ("POST", {"action": "auto"})])
        self.assertEqual(self.store.chats(), [])

    def test_warm_and_unload_without_changing_device_or_restarting_on_refresh(self):
        self.runtime["running"] = False
        self.open_info()
        self.expect(self.unload).to_be_hidden()
        self.warm.click()
        self.expect(self.unload).to_be_enabled()
        self.expect(self.warm).to_be_hidden()
        self.unload.click()
        self.expect(self.warm).to_be_enabled()
        self.loc("#refresh").click()
        self.expect(self.loc("#refresh")).to_be_enabled()
        self.expect(self.unload).to_be_hidden()
        self.expect(self.warm).to_be_visible()
        self.expect(self.auto).to_have_attribute("aria-pressed", "true")
        self.assertEqual(self.actions, [("POST", {"action": "warm"}), ("POST", {"action": "unload"})])

    def test_cancel_and_close_dialog_abort_pending_warm_requests(self):
        self.runtime["running"] = False
        self.pending_warm = []
        self.open_info()
        cancel = self.loc("#runtime-cancel")
        for close in (False, True):
            with self.page.expect_request("**/api/runtime"):
                self.warm.click()
            self.expect(cancel).to_be_visible()
            self.expect(self.cpu).to_be_disabled()
            with self.page.expect_event("requestfailed", predicate=lambda req: req.url.endswith("/api/runtime")):
                if close:
                    self.page.keyboard.press("Escape")
                else:
                    cancel.click()
            if close:
                self.expect(self.loc("#info")).to_be_hidden()
                self.open_info()
            self.expect(cancel).to_be_hidden()
            self.expect(self.warm).to_be_enabled()
            self.expect(self.error).to_be_hidden()
        self.assertEqual(self.actions, [("POST", {"action": "warm"})] * 2)
        self.assertEqual(len(self.pending_warm), 2)

    def test_busy_and_unsupported_runtime_cannot_be_changed(self):
        self.runtime["busy"] = True
        self.open_info()
        for button in (self.cpu, self.auto, self.unload):
            self.expect(button).to_be_disabled()
        self.runtime["busy"] = False
        self.loc("#refresh").click()
        self.expect(self.cpu).to_be_enabled()
        self.expect(self.unload).to_be_enabled()
        self.ready = False
        self.runtime["running"] = False
        self.loc("#refresh").click()
        self.expect(self.warm).to_be_visible()
        self.expect(self.warm).to_be_disabled()
        self.runtime = None
        self.loc("#refresh").click()
        self.expect(self.panel).to_be_hidden()
        self.expect(self.loc("#info")).to_be_visible()
        self.assertEqual(self.actions, [])

    def test_server_conflict_does_not_change_mode_or_retry_automatically(self):
        self.open_info()
        self.conflict = True
        self.cpu.click()
        self.expect(self.error).to_contain_text("다른 작업이 진행 중입니다.")
        self.expect(self.auto).to_have_attribute("aria-pressed", "true")
        self.expect(self.cpu).to_be_disabled()
        self.expect(self.unload).to_be_disabled()
        self.conflict = False
        self.loc("#refresh").click()
        self.expect(self.error).to_be_hidden()
        self.expect(self.cpu).to_be_enabled()
        self.assertEqual(self.actions, [("POST", {"action": "cpu"})])

    def test_local_startup_error_offers_device_controls_without_resubmitting(self):
        self.page.route("**/api/chat", lambda route: route.fulfill(
            status=503, json={"detail": "모델을 시작하지 못했습니다."}))
        self.open_info()
        self.page.keyboard.press("Escape")
        self.prompt.fill("보존할 질문")
        self.prompt.press("Enter")
        self.loc("#notice").get_by_text("실행 장치 확인").click()
        self.expect(self.panel).to_be_visible()
        self.cpu.click()
        self.expect(self.cpu).to_have_attribute("aria-pressed", "true")
        self.page.keyboard.press("Escape")
        self.expect(self.prompt).to_have_value("보존할 질문")
        self.assertEqual(self.store.chats(), [])

    def test_dark_mobile_fits_narrow_dialog(self):
        self.page.emulate_media(color_scheme="dark")
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.reload()
        self.loc("#expand").click()
        self.open_info()
        self.page.evaluate("document.fonts.ready")
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            '#info, #runtime-panel, #runtime-panel button'
        )].filter(node => node.scrollWidth > node.clientWidth + 1).map(node => node.id)"""), [])
        self.cpu.click()
        self.expect(self.cpu).to_have_attribute("aria-pressed", "true")
        self.assertEqual(self.actions, [("POST", {"action": "cpu"})])
