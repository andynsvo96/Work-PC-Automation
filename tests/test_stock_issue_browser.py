"""Offline Chrome checks for stock selections; no CRM or messaging connections."""

import os
import tempfile
import unittest
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from salesforce_templates import STOCK_ISSUE_COMBINED_TEMPLATE
from workers import crm_stock_issue_color as stock_color
from workers import crm_stock_issue_size as stock_size
from workers import crm_stock_issue_item as stock_item


ROOT = Path(__file__).resolve().parents[1]


def product(color="Black", sizes=None):
    return {
        "style": "5040", "description": "Bayside Performance T-Shirts", "color": color,
        "available_sizes": ["S", "M", "L", "XL"] if sizes is None else sizes,
        "tab_numbers": [1], "design_item_ids": ["design-item-1"], "total_quantity": 12,
    }


def saved_swaps():
    return [
        {"selection": index, "design": label, "stock": {**product(), "quantities": {size: 2}},
         "product": {**product("Navy"), "quantities": {size: 2}}}
        for index, (label, size) in enumerate((("PO-1", "S"), ("PO-2", "L")), 1)
    ]


class StockIssueBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver_path = os.environ.get("CHROMEDRIVER")
        if not driver_path:
            candidates = list((ROOT / ".wdm/drivers/chromedriver").glob("**/chromedriver.exe"))
            if candidates:
                driver_path = str(max(candidates, key=lambda path: tuple(
                    int(number) for number in next(part for part in path.parts if part.count(".") == 3).split(".")
                )))
        if not driver_path:
            raise unittest.SkipTest("No local ChromeDriver available for offline browser tests.")
        artifact_dir = ROOT / "runtime/debug/stock_issue_tests"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        cls.profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=artifact_dir)
        cls.addClassCleanup(cls.profile.cleanup)
        options = webdriver.ChromeOptions()
        for arg in (
            "--headless=new", "--disable-background-networking", "--disable-gpu", "--no-sandbox", "--window-size=1000,900",
        ):
            options.add_argument(arg)
        options.add_argument(f"--user-data-dir={cls.profile.name}")
        options.add_argument("--host-resolver-rules=MAP printfly.file.force.com ~NOTFOUND")
        cls.driver = webdriver.Chrome(service=Service(driver_path), options=options)
        cls.addClassCleanup(cls.driver.quit)
        source = (ROOT / "crm-order-dark-mode-extension/content.js").read_text(encoding="utf-8")
        cls.functions = (
            source[source.index("function stockIssueCleanText"):source.index("const EXTRA_PRINT_AREAS")]
            + source[source.index("function stockIssueDetectedSizes"):source.index("function readComplicatedEmbMethods")]
        )
        cls.reachout = (ROOT / "crm-order-dark-mode-extension/stock-issue-reachout.js").read_text(encoding="utf-8")
        cls.styles = (ROOT / "crm-order-dark-mode-extension/order-qol.css").read_text(encoding="utf-8")
        cls.options = source[source.index("const STOCK_ISSUE_AUTOMATIONS"):source.index("function currentOrderId")]

    def show_reachout(self, products=None, swaps=None, body="<p>Stock update</p>", due_date="2026-12-11"):
        self.driver.get((ROOT / "tests/fixtures/stock_issue_crm.html").as_uri())
        self.driver.execute_script("""
            document.body.replaceChildren();
            window.calls = [];
            window.queued = [];
            const [products, swaps, body, styles, dueDate] = arguments;
            window.dueDate = dueDate;
            const style = document.createElement("style");
            style.textContent = styles;
            document.head.append(style);
            const currentOrderId = () => "1234567";
            const scanAllStockIssueProducts = async () => products;
            const readStockIssueSnapshot = async () => ({order_id: "1234567", due_date: window.dueDate});
            window.chrome = { runtime: { sendMessage: async message => {
                window.calls.push(message);
                if (message.operation === "scan") return { success: true, pending: true, scan_id: "scan1" };
                if (message.operation === "scan-status") return { success: true, swaps };
                return { success: true, preview_id: "reviewed", subject: "Order #1234567",
                         body_html: body };
            }}};
            const queueManualOrderAutomation = async (...args) => {
                window.queued.push({key: args[0].key, data: args[4]});
                return {success: true};
            };
        """ + self.options + self.functions[
            self.functions.index("function createStockIssueDialogShell"):
            self.functions.index("function readCopyrightDesignMetadata")
        ] + """
            function stockIssueCleanText(value) { return String(value || "").trim(); }
        """ + self.reachout + """
            showStockIssueReachout(null, null);
        """, products or [product()], swaps or [], body, self.styles, due_date)

    def issue(self, text):
        label = self.driver.find_element(By.XPATH, f'//legend/label[normalize-space()="{text}"]')
        label.click()
        return label.find_element(By.XPATH, "../following-sibling::div")

    @staticmethod
    def choice(section, label):
        return section.find_element(By.XPATH, f'.//label[normalize-space()="{label}"]/input')

    def press(self, text):
        self.driver.find_element(By.XPATH, f'//button[normalize-space()="{text}"]').click()

    def set_stock_delivery(self, section, date):
        field = section.find_element(By.CSS_SELECTOR, "input[type=date]")
        self.driver.execute_script("""
            const [field, date] = arguments;
            field.value = date;
            field.dispatchEvent(new Event('input', {bubbles: true}));
        """, field, date)

    def test_delivery_date_calculates_two_business_days_for_standalone_extension(self):
        self.show_reachout()
        extension = self.issue("Extension Required")
        self.choice(extension, "L").click()
        self.set_stock_delivery(extension, "2026-12-14")
        summary = extension.find_element(By.ID, "crm-stock-extension-summary")
        self.assertEqual(summary.text, "CRM due Dec 11, 2026. Request 2 business days.")
        self.press("Queue reachout")
        queued, = self.driver.execute_script("return window.queued")
        self.assertEqual(queued["data"]["issues"][0]["days"], 2)

    def test_extension_waits_for_a_saved_due_date_and_stock_arrival_that_needs_an_extension(self):
        self.show_reachout(due_date="")
        extension = self.issue("Extension Required")
        self.choice(extension, "L").click()
        self.set_stock_delivery(extension, "2026-12-14")
        self.press("Queue reachout")
        status = self.driver.find_element(By.CSS_SELECTOR, ".crm-stock-reachout-status")
        self.assertIn("The saved CRM Due Date is unavailable", status.text)
        self.assertEqual(self.driver.execute_script("return window.queued"), [])

        self.driver.execute_script("window.dueDate = '2026-12-11';")
        self.set_stock_delivery(extension, "2026-12-10")
        self.press("Queue reachout")
        self.assertIn("This stock delivery date does not require an extension", status.text)
        self.assertEqual(self.driver.execute_script("return window.queued"), [])

    def test_changed_due_date_requires_a_new_combined_preview(self):
        self.show_reachout()
        extension = self.issue("Extension Required")
        self.choice(extension, "L").click()
        self.set_stock_delivery(extension, "2026-12-14")
        size = self.issue("Suggest Different Size")
        self.choice(size, "S").click()
        size.find_element(By.CSS_SELECTOR, "input[type=text]").send_keys("Medium")
        self.press("Preview email")
        first_preview, = self.driver.execute_script("return window.calls")
        self.assertEqual(first_preview["issues"][0]["days"], 2)

        self.driver.execute_script("window.dueDate = '2026-12-14';")
        self.press("Queue reachout")
        self.assertEqual(self.driver.execute_script("return window.queued"), [])
        self.assertEqual(extension.find_element(By.ID, "crm-stock-extension-summary").text,
                         "CRM due Dec 14, 2026. Request 1 business day.")
        self.press("Preview email")
        self.press("Queue reachout")
        queued, = self.driver.execute_script("return window.queued")
        self.assertEqual(queued["data"]["issues"][0]["days"], 1)

    def test_bulk_size_toggle_is_per_product_and_respects_assignments(self):
        self.show_reachout([product(), {**product("Navy"), "design_item_ids": ["design-item-2"]}])
        extension = self.issue("Extension Required")
        black, navy = extension.find_elements(By.CSS_SELECTOR, ".crm-stock-reachout-product")
        black_toggle = black.find_element(By.TAG_NAME, "button")
        navy_toggle = navy.find_element(By.TAG_NAME, "button")
        black_sizes = black.find_elements(By.CSS_SELECTOR, 'input[type="checkbox"]')
        self.assertAlmostEqual(self.driver.execute_script("""
            const button = arguments[0];
            return button.parentElement.getBoundingClientRect().right - button.getBoundingClientRect().right;
        """, black_toggle), 0)
        self.assertEqual(black_toggle.text, "Select All")
        small = self.choice(black, "S")
        small.click()
        self.assertEqual(black_toggle.text, "Clear all")
        small.click()
        self.assertEqual(black_toggle.text, "Select All")

        size = self.issue("Suggest Different Size")
        other_black = size.find_elements(By.CSS_SELECTOR, ".crm-stock-reachout-product")[0]
        other_toggle = other_black.find_element(By.TAG_NAME, "button")
        black_toggle.click()
        self.assertTrue(all(choice.is_selected() for choice in black_sizes))
        self.assertEqual(black_toggle.text, "Clear all")
        self.assertFalse(other_toggle.is_enabled())
        self.assertEqual(navy_toggle.text, "Select All")

        black_toggle.click()
        self.assertTrue(all(not choice.is_selected() for choice in black_sizes))
        self.assertEqual(black_toggle.text, "Select All")
        self.assertTrue(other_toggle.is_enabled())
        other_small = self.choice(other_black, "S")
        other_small.click()
        black_toggle.click()
        self.assertFalse(small.is_selected())
        self.assertTrue(all(choice.is_selected() for choice in black_sizes[1:]))
        self.assertEqual(black_toggle.text, "Clear all")
        self.assertTrue(other_small.is_selected())

    def test_mixed_reachout_disables_only_matching_sizes_and_requires_preview(self):
        self.show_reachout([product(), {**product("Navy"), "design_item_ids": ["design-item-2"]}],
                           body=STOCK_ISSUE_COMBINED_TEMPLATE["body_html"])
        size = self.issue("Suggest Different Size")
        self.choice(size, "S").click()
        size.find_element(By.CSS_SELECTOR, "input[type=text]").send_keys("Medium")
        extension = self.issue("Extension Required")
        small = extension.find_elements(By.XPATH, './/label[normalize-space()="S"]/input')
        self.assertFalse(small[0].is_enabled())
        self.assertTrue(small[1].is_enabled())
        self.choice(extension, "L").click()
        self.set_stock_delivery(extension, "2026-12-17")
        self.assertFalse(self.choice(size, "L").is_enabled())
        self.assertFalse(self.driver.find_element(By.XPATH, '//button[.="Queue reachout"]').is_displayed())
        self.press("Preview email")
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, ".crm-stock-reachout-preview h3").text, "Order #1234567")
        frame = self.driver.find_element(By.CSS_SELECTOR, ".crm-stock-reachout-preview iframe")
        self.assertEqual(frame.get_dom_attribute("sandbox"), "")
        self.driver.switch_to.frame(frame)
        logo = self.driver.find_element(By.CSS_SELECTOR, 'img[alt="RushOrderTees"]')
        self.assertTrue(logo.get_dom_attribute("src").startswith("https://printfly.file.force.com/file-asset-public/"))
        self.assertIn("img-src https://printfly.file.force.com/file-asset-public/",
                      self.driver.find_element(By.CSS_SELECTOR, "meta[http-equiv]").get_dom_attribute("content"))
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return window.queued"), [])
        self.press("Queue reachout")
        queued, = self.driver.execute_script("return window.queued")
        self.assertEqual(queued["key"], "stock_issue_reachout")
        self.assertEqual(queued["data"]["preview_id"], "reviewed")
        self.assertEqual(queued["data"]["issues"][0]["days"], 5)
        self.assertEqual([(entry["kind"], entry["products"][0]["affected_sizes"]) for entry in queued["data"]["issues"]],
                         [("extension", ["L"]), ("size", ["S"])])

    def test_unchecking_releases_size_and_replacement_validation_prevents_queueing(self):
        self.show_reachout()
        color = self.issue("Suggest Different Color")
        self.choice(color, "M").click()
        replacement = self.issue("Suggest Different Item")
        medium = self.choice(replacement, "M")
        self.assertFalse(medium.is_enabled())
        self.issue("Suggest Different Color")
        self.assertTrue(medium.is_enabled())
        medium.click()
        self.assertFalse(self.driver.find_element(By.XPATH, '//button[.="Preview email"]').is_displayed())
        self.press("Queue reachout")
        self.assertIn("Enter a suggested replacement",
                      self.driver.find_element(By.CSS_SELECTOR, ".crm-stock-reachout-status").text)
        self.assertEqual(self.driver.execute_script("return window.calls"), [])
        self.assertEqual(self.driver.execute_script("return window.queued"), [])

    def test_stock_swap_alone_queues_without_a_quote_scan_or_product_choices(self):
        self.show_reachout()
        swaps = self.issue("Stock Swap")
        self.assertFalse(swaps.is_displayed())
        self.press("Queue reachout")
        self.assertEqual(self.driver.execute_script("return window.queued"), [{"key": "stock_swap", "data": {}}])
        self.assertEqual(self.driver.execute_script("return window.calls"), [])

    def test_returning_from_a_combined_reachout_queues_standalone_stock_swap(self):
        self.show_reachout(swaps=saved_swaps())
        self.issue("Stock Swap")
        self.issue("Extension Required")
        self.issue("Extension Required")
        self.press("Queue reachout")
        self.assertEqual(self.driver.execute_script("return window.queued"), [{"key": "stock_swap", "data": {}}])

    def test_excluding_a_verified_swap_releases_its_sizes_and_omits_it_from_the_reachout(self):
        saved = saved_swaps()
        saved[0]["product"].update(style="220P", description="Bahama Performance Hooded Long Sleeve T-Shirt")
        self.show_reachout(swaps=saved)
        swaps = self.issue("Stock Swap")
        extension = self.issue("Extension Required")
        rows = WebDriverWait(self.driver, 5).until(lambda _: swaps.find_elements(By.TAG_NAME, "label"))
        self.assertEqual([row.text for row in rows], [
            "5040 Black Bayside Performance T-Shirts → 220P Navy Bahama Performance Hooded Long Sleeve T-Shirt",
            "5040 Black Bayside Performance T-Shirts → 5040 Navy Bayside Performance T-Shirts",
        ])
        arrow = rows[0].find_element(By.CSS_SELECTOR, ".crm-stock-reachout-swap-arrow")
        self.assertGreater(float(arrow.value_of_css_property("font-size").removesuffix("px")),
                           float(rows[0].value_of_css_property("font-size").removesuffix("px")))
        options = [row.find_element(By.TAG_NAME, "input") for row in rows]
        self.assertTrue(all(option.is_selected() for option in options))
        self.assertFalse(self.choice(extension, "L").is_enabled())
        self.assertFalse(self.choice(extension, "S").is_enabled())
        options[0].click()
        self.choice(extension, "S").click()
        self.set_stock_delivery(extension, "2026-12-15")
        self.press("Preview email")
        self.press("Queue reachout")
        queued, = self.driver.execute_script("return window.queued")
        self.assertEqual(queued["key"], "stock_issue_reachout")
        self.assertEqual(queued["data"]["issues"][1], {"kind": "swap", "swaps": [saved[1]]})
        self.assertEqual(queued["data"]["preview_id"], "reviewed")
        self.assertEqual([call["operation"] for call in self.driver.execute_script("return window.calls")],
                         ["scan", "scan-status", "preview"])

    def test_scan_preselects_only_swaps_with_no_existing_issue_assignment(self):
        saved = saved_swaps()
        self.show_reachout([product(), product("Navy")], swaps=saved)
        extension = self.issue("Extension Required")
        navy = extension.find_elements(By.CSS_SELECTOR, ".crm-stock-reachout-product")[1]
        small = self.choice(navy, "S")
        small.click()
        self.set_stock_delivery(extension, "2026-12-15")
        swaps = self.issue("Stock Swap")
        excluded, included = WebDriverWait(self.driver, 5).until(
            lambda _: swaps.find_elements(By.CSS_SELECTOR, "input[type=checkbox]"))
        self.assertFalse(excluded.is_enabled())
        self.assertFalse(excluded.is_selected())
        self.assertTrue(included.is_selected())
        self.assertTrue(small.is_selected())
        self.assertTrue(small.is_enabled())
        self.press("Preview email")
        *_, preview = self.driver.execute_script("return window.calls")
        self.assertEqual(preview["issues"][1], {"kind": "swap", "swaps": [saved[1]]})

    def test_scanner_detects_ordered_sizes_and_unions_matching_products(self):
        self.driver.get((ROOT / "tests/fixtures/stock_issue_crm.html").as_uri())
        scanned = self.driver.execute_script(self.functions + "return scanCurrentStockIssueDesignTab(1);")
        self.assertEqual(scanned[0]["available_sizes"], ["S", "XL"])
        self.assertEqual(scanned[1]["available_sizes"], ["M"])
        combined = self.driver.execute_script(self.functions + "return deduplicateStockIssueProducts(arguments[0]);", scanned)
        self.assertEqual(len(combined), 1)
        self.assertEqual(combined[0]["available_sizes"], ["S", "XL", "M"])
        self.assertEqual(combined[0]["total_quantity"], 4)

    def test_size_email_sentences_work_for_single_and_multiple_products(self):
        single = {**product(), "affected_sizes": ["M"]}
        second = {
            **product(color="Navy"), "style": "18500", "description": "Gildan Hoodies",
            "affected_sizes": ["L", "XL"],
        }
        for products in ([single], [single, second]):
            with self.subTest(products=products):
                self.driver.get("about:blank")
                self.driver.execute_script("""
                    document.body.innerHTML = '<div contenteditable="true"><p>Unfortunately, the '
                      + '<a href="https://example.com/product">[STOCK]</a> is currently out of stock '
                      + 'and will not be available in time to meet your scheduled due date.</p>'
                      + '<p>We can offer an available size such as [SIZE].</p>'
                      + '<a id="help-link" href="https://example.com/help">Keep help link</a></div>';
                """)
                request = stock_size.normalize_request(["L", "XL"], products)
                stock_text = stock_size.format_email_stock_text(request["products"])
                size_text = stock_size.format_suggested_sizes(request["sizes"])
                result = stock_size._replace_stock_size_placeholders(self.driver, stock_text, size_text)
                text = self.driver.find_element(By.CSS_SELECTOR, '[contenteditable="true"]').text
                self.assertIn(
                    f"the {stock_text} cannot currently be supplied because of stock shortages "
                    "and will not be available in time to meet your scheduled due date.",
                    text,
                )
                self.assertIn("available size such as large or x-large", text)
                self.assertEqual(result["grammar_adjustments"], 1)
                self.assertEqual(result["[STOCK]"], 1)
                self.assertEqual(result["[SIZE]"], 1)
                self.assertEqual(len(self.driver.find_elements(By.TAG_NAME, "a")), 1)
                self.assertEqual(self.driver.find_element(By.ID, "help-link").get_attribute("href"), "https://example.com/help")

    def test_color_email_keeps_sizes_and_literal_product_names(self):
        selected = {**product(color="BLACK"), "description": "Performance Tees $&", "affected_sizes": ["M"]}
        self.driver.get("about:blank")
        self.driver.execute_script("""
            document.body.innerHTML = '<div contenteditable="true"><p>The [STOCK] is currently out of stock.</p>'
              + '<p>We can offer an available color such as [COLOR].</p></div>';
        """)
        stock_text = stock_color.format_email_stock_text([selected])
        colors = stock_color.format_suggested_colors(["Navy", "White"])
        result = stock_color._replace_stock_color_placeholders(self.driver, stock_text, colors)
        text = self.driver.find_element(By.CSS_SELECTOR, '[contenteditable="true"]').text
        self.assertIn(f"The {stock_text} cannot currently be supplied because of stock shortages.", text)
        self.assertIn("5040 black Performance Tees $& in size medium", text)
        self.assertIn("available color such as Navy or White", text)
        self.assertNotIn("[STOCK]", text)
        self.assertEqual(result["grammar_adjustments"], 1)

    def test_item_note_saves_to_sales_and_preserves_production_notes_on_retry(self):
        self.driver.get((ROOT / 'tests/fixtures/stock_issue_item_notes.html').as_uri() + '?case=sales')
        note = '5040 black stock issue\nSuggest Replacement Tee\nEmailed Txted'
        # An unsaved draft is ignored, and entering Edit Order resets it.
        draft = 'Keep unsaved Sales Note\n' + note
        self.driver.execute_script('fixtureResource.addSalesNotes = arguments[0];', draft)
        self.assertFalse(stock_item._sales_note_present(self.driver, note))
        result = stock_item._append_sales_note(self.driver, '1234567', note)
        self.assertTrue(result['confirmed'])
        saved = self.driver.execute_script('return fixtureSavedState();')
        self.assertEqual(saved['sales'], 'Keep existing Sales Note\n' + draft)
        self.assertEqual(saved['production'], 'Keep existing Production Note')
        self.assertEqual(saved['saves'], 1)
        retry = stock_item._append_sales_note(self.driver, '1234567', note)
        self.assertTrue(retry['already_present'])
        self.assertEqual(self.driver.execute_script('return fixtureSavedState().saves;'), 1)

    def test_item_note_retries_a_rejected_save_and_verifies_the_reload(self):
        self.driver.get((ROOT / 'tests/fixtures/stock_issue_item_notes.html').as_uri() + '?case=retry&reject=1')
        note = '5040 black stock issue\nSuggest Replacement Tee\nEmailed Txted'
        result = stock_item._append_sales_note(self.driver, '1234567', note)
        self.assertEqual(result['save_attempts'], 2)
        saved = self.driver.execute_script('return fixtureSavedState();')
        self.assertEqual(saved['sales'].count(note), 1)
        self.assertEqual(saved['production'], 'Keep existing Production Note')

    def test_item_note_stops_after_two_rejected_saves(self):
        self.driver.get((ROOT / 'tests/fixtures/stock_issue_item_notes.html').as_uri() + '?case=failure&reject=2')
        with self.assertRaisesRegex(stock_item.StockIssueItemError, 'Both save attempts failed verification'):
            stock_item._append_sales_note(self.driver, '1234567', 'Stock issue\nSuggest Tee\nEmailed Txted')
        saved = self.driver.execute_script('return fixtureSavedState();')
        self.assertEqual(saved['saves'], 2)
        self.assertEqual(saved['sales'], 'Keep existing Sales Note')
        self.assertEqual(saved['production'], 'Keep existing Production Note')

    def test_item_note_dry_run_never_saves_or_uses_a_production_note_as_confirmation(self):
        self.driver.get((ROOT / 'tests/fixtures/stock_issue_item_notes.html').as_uri() + '?case=dry-run')
        note = 'Stock issue\nSuggest Tee\nEmailed Txted'
        self.driver.execute_script('fixtureResource.productionNotes = arguments[0];', note)
        result = stock_item._append_sales_note(self.driver, '1234567', note, dry_run=True)
        self.assertFalse(result['confirmed'])
        self.assertTrue(result['dry_run'])
        self.assertEqual(self.driver.execute_script('return fixtureSavedState().saves;'), 0)

    def test_stock_sentence_survives_rich_text_in_a_ckeditor_frame(self):
        self.driver.get("about:blank")
        self.driver.execute_script("""
            document.body.innerHTML = '<iframe style="width:600px;height:300px"></iframe>';
            const frame = document.querySelector('iframe');
            const doc = frame.contentDocument;
            doc.open();
            doc.write('<div contenteditable="true"><p>The <b>[STO</b><i>CK]</i> '
              + '<span>is currently out of stock</span>.</p><p>Available color such as [COLOR].</p>'
              + '<a id="keep-link" href="https://example.com/help"><b>Help</b></a></div>');
            doc.close();
            window.editorUpdates = 0;
            frame.contentWindow.CKEDITOR = {instances: {fixture: {
              editable: () => ({$: doc.querySelector('[contenteditable]')}),
              updateElement: () => { window.editorUpdates += 1; },
              fire: () => {}
            }}};
        """)
        stock_text = stock_color.format_email_stock_text([{**product(), "affected_sizes": ["M", "XL"]}])
        result = stock_color._replace_stock_color_placeholders(self.driver, stock_text, "Navy or White")
        text = self.driver.execute_script("return document.querySelector('iframe').contentDocument.body.innerText;")
        self.assertIn(f"The {stock_text} cannot currently be supplied because of stock shortages.", text)
        self.assertIn("Available color such as Navy or White.", text)
        self.assertEqual(result["grammar_adjustments"], 1)
        self.assertEqual(result["[STOCK]"], 1)
        self.assertEqual(self.driver.execute_script("return window.editorUpdates;"), 1)
        self.assertEqual(self.driver.execute_script(
            "return document.querySelector('iframe').contentDocument.querySelector('[contenteditable] b').textContent;"
        ), stock_text)
        self.assertTrue(self.driver.execute_script("return !!document.querySelector('iframe').contentDocument.querySelector('#keep-link b');"))


if __name__ == "__main__":
    unittest.main()
