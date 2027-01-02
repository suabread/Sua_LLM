"""Memory management with an isolated SQLite database and Chrome."""

import unicodedata

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class MemoryRecallBrowserTest(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.search = self.page.get_by_role("searchbox", name="기억 내용 검색")
        self.count = self.loc("#library-count")
        self.rows = self.loc("#items .item")
        self.draft = self.loc("#content")

    def test_filter_edit_delete_and_switch_library(self):
        self.store.add_memory("월요일 계획표")
        self.store.add_memory("Python 강의는 월요일이다.")
        self.loc("#open-memories").click()
        self.expect(self.count).to_have_text("2 / 128개")
        self.draft.fill("작성 중인 기억")
        self.search.fill(unicodedata.normalize("NFD", "월요일  python"))
        self.expect(self.rows).to_have_count(1)
        self.expect(self.rows).to_contain_text("Python")
        self.expect(self.count).to_have_text("1개 일치")
        self.search.press("Enter")
        self.loc("#edit-content").fill("Python 강의는 금요일이다.")
        self.loc("#save-edit").click()
        self.expect(self.loc("#items")).to_contain_text("일치하는 기억이 없어요.")
        self.expect(self.draft).to_have_value("작성 중인 기억")
        self.search.press("Escape")
        self.expect(self.rows).to_have_count(2)
        self.search.fill("금요일")
        self.rows.locator(".remove").click()
        self.loc("#confirmation [value=delete]").click()
        self.expect(self.count).to_have_text("0개 일치")
        self.draft.press("Control+Enter")
        self.expect(self.search).to_have_value("")
        self.expect(self.rows).to_have_count(2)
        self.assertEqual([row["content"] for row in self.store.memories()], ["작성 중인 기억", "월요일 계획표"])
        self.search.fill("월요일")
        self.page.keyboard.press("Escape")
        self.page.keyboard.press("Escape")
        self.loc("#open-documents").click()
        self.expect(self.page.get_by_role("searchbox", name="문서 제목 검색")).to_have_value("")
        self.expect(self.loc("#items")).not_to_contain_text("월요일")

    def test_mobile_filter_handles_long_entries_without_horizontal_scroll(self):
        self.store.add_memory("긴글" + "가" * 298)
        self.store.add_memory("안전한 <button>본문</button> 표시")
        self.page.set_viewport_size({"width": 320, "height": 660})
        self.page.emulate_media(color_scheme="dark")
        self.loc("#expand").click()
        self.loc("#open-memories").click()
        self.expect(self.rows).to_have_count(2)
        self.page.evaluate("document.fonts.ready")
        self.assertEqual(self.page.evaluate("""() => [...document.querySelectorAll(
            '#library, #library-search, #items, #items .item'
        )].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.id)"""), [])
        self.search.fill("<button>")
        self.expect(self.rows).to_have_count(1)
        self.expect(self.rows.locator("span button")).to_have_count(0)
        self.expect(self.rows).to_contain_text("<button>본문</button>")
