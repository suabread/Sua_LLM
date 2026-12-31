"""Simple equation display is local and leaves source text intact."""

if __package__:
    from .test_browser import BrowserFixture
else:
    from test_browser import BrowserFixture


class MathBrowserTest(BrowserFixture):
    def show_answer(self, text):
        cid = self.store.create_chat("산술식 표시")["id"]
        self.store.add_message(cid, "user", "계산해 줘")
        self.store.add_message(cid, "assistant", text)
        self.page.reload()
        if self.loc("#expand").is_visible():
            self.loc("#expand").click()
        self.history.click()
        self.expect(self.answers).to_have_count(1)
        return cid

    def test_arithmetic_and_original_copy_export(self):
        text = (r"먼저 **$48 \div 6 = 8$**입니다. 이어서 \(8 \times 3 = 24\)." "\n\n"
                r"$$x^2 + y^{12} \geq 0$$" "\n\n" r"\[10^{-2} \approx 0.01\]" "\n\n"
                "$$\n" r"\pi \cdot 2 \approx 6.28" "\n$$\n\n\\[\n8 + 1 = 9\n\\]")
        cid = self.show_answer(text)
        self.expect(self.answers.locator("strong .md-math")).to_have_text("48 ÷ 6 = 8")
        self.expect(self.answers.locator(".md-math:not(.display)").last).to_have_text("8 × 3 = 24")
        self.expect(self.answers.locator(".md-math.display")).to_have_text(
            ["x² + y¹² ≥ 0", "10⁻² ≈ 0.01", "π · 2 ≈ 6.28", "8 + 1 = 9"])
        self.page.evaluate("navigator.clipboard.writeText = async text => { window.copied = text; }")
        self.loc('.reply-actions [aria-label="복사"]').click()
        self.assertEqual(self.page.evaluate("window.copied"), text)
        self.loc("#current-options").click()
        with self.page.expect_download() as downloaded:
            self.loc("#export-chat").click()
        self.assertIn(text, downloaded.value.path().read_text("utf-8-sig"))
        self.assertEqual(self.store.chat(cid)["messages"][1]["content"], text)

    def test_currency_code_untrusted_and_unknown_markup_stay_literal(self):
        code = r"$48 \div 6 = 8$"
        literal = (r"가격 $5 + $ 10, $5 + $10 = $15, US$1,200에서 $2,000까지. \$5. "
                   r"$\frac{1}{2} \times 3$와 \(\unknown{5}\) 및 $x^{n+1}$. "
                   r"$<img src=x onerror=alert(1)>$ 마지막은 $미완성")
        self.show_answer(f"{literal}\n\n`{code}`\n~~~text\n{code}\n~~~")
        self.expect(self.answers.locator(".md-math, img, script")).to_have_count(0)
        self.expect(self.answers.locator("p").first).to_have_text(literal)
        self.expect(self.answers.locator("code")).to_have_text(code)
        self.expect(self.answers.locator("pre")).to_have_text(code)

    def test_long_expression_in_narrow_dark_chat(self):
        self.page.set_viewport_size({"width": 320, "height": 640})
        self.page.emulate_media(color_scheme="dark")
        self.show_answer("$$" + "2+" * 180 + "1$$")
        self.expect(self.answers.locator(".md-math.display")).to_be_visible()
        self.assertTrue(self.answers.evaluate("node => node.scrollWidth <= node.clientWidth + 1"))
