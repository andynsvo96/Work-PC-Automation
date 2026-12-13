"""Preview retention and native Order All with local markup and stubbed CRM services."""

import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import quote, urlsplit

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "crm-order-dark-mode-extension"


class OrderQolBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver_path = os.environ.get("CHROMEDRIVER")
        if not driver_path:
            paths = list((ROOT / ".wdm/drivers/chromedriver").glob("**/chromedriver.exe"))
            if paths:
                driver_path = str(max(paths, key=lambda path: tuple(int(value) for value in
                    next(part for part in path.parts if part.count(".") == 3).split("."))))
        if not driver_path:
            raise unittest.SkipTest("No local ChromeDriver for offline QOL browser checks.")
        fixture = (ROOT / "tests/fixtures/order_qol_crm.html").read_bytes()
        reorder_fixture = (ROOT / "tests/fixtures/reorder_history_crm.html").read_bytes()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                request = urlsplit(self.path)
                route = request.path
                data, mime = fixture, "text/html; charset=utf-8"
                if route == "/reorder-startup-fixture":
                    data = (b'<iframe id="crm" style="width:100%;height:900px" '
                            b'src="/app?history-fixture&amp;late-stats&amp;late-panel#/order/1234567"></iframe>')
                elif "history-fixture" in request.query.split("&"):
                    data = reorder_fixture
                elif route.startswith("/extension/"):
                    name = route.rsplit("/", 1)[-1]
                    data = (EXTENSION / name).read_bytes()
                    mime = "text/css" if name.endswith(".css") else "application/javascript" if name.endswith(".js") else mime
                    if name == "popup.html":
                        data = data.replace(b'<script src="order-sections.js">', b'<script>window.chrome=parent.chrome;</script><script src="order-sections.js">')
                        data = data.replace(b'<script type="module" src="all-orders-popup.mjs"></script>', b'')
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.httpd.server_port}"
        cls.artifacts = ROOT / "runtime/debug/order_qol_tests"
        cls.artifacts.mkdir(parents=True, exist_ok=True)
        cls.profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=cls.artifacts)
        cls.addClassCleanup(cls.profile.cleanup)
        options = webdriver.ChromeOptions()
        for arg in ("--headless=new", "--disable-background-networking", "--disable-gpu", "--no-sandbox", "--window-size=1200,1200"):
            options.add_argument(arg)
        options.add_argument(f"--user-data-dir={cls.profile.name}")
        cls.driver = webdriver.Chrome(service=Service(driver_path), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def setUp(self):
        self.driver.set_window_size(1200, 1200)
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})

    def show(self, route="/order/1234567"):
        self.driver.get("about:blank")
        self.driver.get(self.url + route)
        self.driver.execute_script("sessionStorage.clear(); localStorage.clear(); fixtureResetStock();")
        self.inject()

    def inject(self, automation=True):
        for name in ("all-tabs.css", "order-qol.css", "dark-mode.css", "element-picker.css"):
            self.driver.execute_script("const style = document.createElement('style'); style.textContent = arguments[0]; document.head.append(style);",
                                       (EXTENSION / name).read_text(encoding="utf-8"))
        scripts = (["order-sections.js", "stock-issue-reachout.js", "consolidate-review-model.js",
                    "consolidate-review-dialog.js", "content.js", "element-picker.js", "order-element-picker.js"] if automation else []) + [
            "all-tabs-model.js", "all-tabs.js", "order-all-batch.js", "order-all.js", "order-edit-previews.js",
            "all-orders-page.js", "order-quick-edits.js",
        ]
        self.driver.execute_script("\n".join((EXTENSION / name).read_text(encoding="utf-8") for name in scripts))

    def wait_for_button(self):
        WebDriverWait(self.driver, 5).until(lambda d: d.find_elements(By.CSS_SELECTOR, "#crm-order-all-header button"))
        return self.driver.find_element(By.CSS_SELECTOR, "#crm-order-all-header button")

    def test_stock_issue_picker_hides_ordered_tabs_from_the_size_choices(self):
        self.show()
        self.driver.execute_script("""
            const fourth = structuredClone(resource.designs[2]);
            fourth.id = '103';
            fourth.designItems[0].id = '503';
            resource.designs.push(fourth);
            inventoryScopes.push({...inventoryScopes[2], design: () => fourth,
                providers: [{id: null, allStockOrdered: true}]});
            inventoryScopes[1].providers[0].stockOrdered = true;
            const products = [['6110C', 'M'], ['3023CL', 'M'], ['2296', 'YXXL'], ['1301W', 'L']];
            products.forEach(([style, size], index) => {
                Object.assign(resource.designs[index].designItems[0], {
                    style, ourLabel: 'Fixture garment', color: 'BLACK', splitIntoSizes: 1,
                    sizes: [{sizeCode: size, quantity: 1}],
                });
            });
            resource.fulfillmentDate = '2026-12-15';
            renderFixture();
        """)
        self.driver.execute_script("\n".join((EXTENSION / name).read_text(encoding="utf-8")
            for name in ("order-scan-reader.js", "order-scan-bridge.js")))
        self.driver.find_element(By.ID, "crm-order-stock-issue-button").click()
        picker = self.driver.find_element(By.ID, "crm-stock-issue-dialog")
        picker.find_element(By.XPATH, './/label[normalize-space()="Extension Required"]').click()
        groups = WebDriverWait(self.driver, 5).until(lambda _: picker.find_elements(
            By.CSS_SELECTOR, ".crm-stock-reachout-section:not([hidden]) .crm-stock-reachout-product"))
        self.assertEqual([group.find_element(By.TAG_NAME, "legend").text.split()[0] for group in groups],
                         ["6110C", "2296"])
        self.assertEqual([group.find_element(By.CSS_SELECTOR, ".crm-stock-reachout-sizes label").text
                          for group in groups], ["M", "YXXL"])

    def show_reorder(self, flags=""):
        self.driver.get(self.url + "/app?history-fixture" + flags + "#/order/1234567")
        self.driver.execute_script("sessionStorage.clear();")
        self.driver.refresh()
        for name in ("dark-mode.css", "order-qol.css"):
            self.driver.execute_script(
                "const style = document.createElement('style'); style.textContent = arguments[0]; document.head.append(style);",
                (EXTENSION / name).read_text(encoding="utf-8"),
            )
        self.driver.execute_script("\n".join((EXTENSION / name).read_text(encoding="utf-8")
            for name in ("all-tabs-model.js", "all-orders-page.js", "order-reorder.js")))

    def history_link(self):
        return WebDriverWait(self.driver, 5).until(lambda d: d.find_element(
            By.CSS_SELECTOR, '#order-form-prior-orders a[href$="/1234501"]'))

    def history_method(self, method, order_id="1234501"):
        return WebDriverWait(self.driver, 5).until(lambda d: d.find_element(
            By.CSS_SELECTOR, f'.research-prior-orders-list-order:has(a[href$="/{order_id}"]) '
            f'img[ng-src="/img/printMethods/{method}.png"]'))

    def reorder_status(self, message):
        return WebDriverWait(self.driver, 5).until(lambda d: message in d.find_element(
            By.CSS_SELECTOR, ".crm-order-reorder-status").text)

    def test_reorder_history_auto_opens_and_related_link_finds_the_exact_card(self):
        self.show_reorder()
        self.driver.execute_script("""
          Object.defineProperty(navigator, 'clipboard', { value: { async writeText(text) {
            window.copiedOrder = {text, activated: navigator.userActivation.isActive};
          } } });
        """)
        self.history_link()
        self.driver.find_element(By.CSS_SELECTOR, "research-prior-orders-button").click()
        self.assertEqual(self.driver.find_elements(By.ID, "order-form-prior-orders"), [])
        self.driver.find_element(By.CSS_SELECTOR, ".relatedOrders a medium").click()
        self.reorder_status("Found #1234501")
        self.reorder_status("Copied to clipboard")
        self.assertEqual(self.driver.execute_script("return copiedOrder;"), dict(text="1234501", activated=True))
        match = self.history_link()
        self.assertIn("crm-order-reorder-match", match.get_attribute("class"))
        self.assertEqual(match.value_of_css_property("background-color"), "rgba(255, 235, 59, 1)")
        self.driver.execute_script("document.documentElement.classList.add('crm-order-dark-mode');")
        self.assertEqual(match.value_of_css_property("color"), "rgba(23, 23, 23, 1)")
        self.assertTrue(self.driver.execute_script(
            "return document.activeElement === arguments[0] && document.querySelector('#order-form-prior-orders').scrollTop > 0;", match))
        self.assertEqual(self.driver.execute_script("return calls;"),
                         dict(history=2, links=0, edits=0, approvals=0, saves=0))

    def test_reorder_history_leaves_disabled_customer_stats_closed(self):
        self.show_reorder("&first")
        self.driver.execute_script("""
          Object.defineProperty(navigator, 'clipboard', { value: { async writeText() { throw Error('Frame restriction'); } } });
          document.execCommand = command => {
            if (command !== 'copy') return false;
            const input = document.activeElement;
            window.copiedOrder = input.value.slice(input.selectionStart, input.selectionEnd);
            return true;
          };
        """)
        self.driver.find_element(By.CSS_SELECTOR, ".relatedOrders a").click()
        self.reorder_status("Customer order history is unavailable")
        self.assertEqual(self.driver.execute_script("return copiedOrder;"), "1234501")
        self.assertEqual(self.driver.find_elements(By.ID, "order-form-prior-orders"), [])
        self.assertEqual(self.driver.execute_script("return calls.history;"), 0)

    def test_reorder_history_retries_a_startup_click_until_the_panel_opens(self):
        script = self.driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": (EXTENSION / "order-reorder.js").read_text(encoding="utf-8"),
        })
        self.addCleanup(self.driver.execute_cdp_cmd, "Page.removeScriptToEvaluateOnNewDocument", script)
        self.driver.get(self.url + "/reorder-startup-fixture")
        self.driver.switch_to.frame("crm")
        self.history_link()
        self.assertEqual(self.driver.execute_script("return calls.history;"), 1)
        self.driver.find_element(By.CSS_SELECTOR, "research-prior-orders-button").click()
        # A native close must stay closed even after a retry would have fired.
        self.assertTrue(self.driver.execute_async_script("""
            const done = arguments[0];
            setTimeout(() => done(!document.getElementById("order-form-prior-orders") && calls.history === 1), 1100);
        """))
        self.driver.switch_to.default_content()
        self.driver.refresh()
        self.driver.switch_to.frame("crm")
        self.history_link()
        self.assertEqual(self.driver.execute_script("return calls.history;"), 1)
        self.driver.switch_to.default_content()

    def test_reorder_history_auto_opens_when_the_order_has_no_edit_access(self):
        self.show_reorder("&readonly")
        self.history_link()
        self.assertEqual(self.driver.execute_script("return calls.history;"), 1)

    def test_exact_reorder_uses_native_editor_once_and_verifies_both_saved_values(self):
        self.show_reorder()
        link = self.history_link()
        self.driver.execute_script("arguments[0].click();", link)
        self.assertEqual(self.driver.execute_script("return calls.saves;"), 0)
        link.click()
        self.reorder_status("Saved exact reorder of #1234501")
        self.history_link().click()
        self.reorder_status("already saved with Artwork Auto Approved")
        self.assertEqual(self.driver.execute_script("return calls;"),
                         dict(history=1, links=1, edits=1, approvals=1, saves=1))
        self.assertEqual(len(self.driver.window_handles), 1)
        self.driver.refresh()
        self.assertEqual(self.driver.find_element(By.ID, "saved-notes").text, "Keep the existing Art Note. "
                         "This is an EXACT reorder of 1234501. Please save old files in THIS order’s folder. "
                         "ARTIST CAN APPROVE WHEN FINISHED. Do not send proof to customer.")
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "artwork-auto-approval .approval-success").is_displayed())

    def test_reorder_in_edit_mode_toggles_only_the_draft_until_manual_save(self):
        self.show_reorder("&edit&approved")
        field = self.driver.find_element(By.CSS_SELECTOR, "textarea")
        field.send_keys("Keep my unsaved Art Note.", Keys.ENTER)
        self.history_link().click()
        self.reorder_status("Tab 1 is an EXACT reorder of 1234501. Draft updated.")
        self.assertEqual(field.get_property("value"), "Keep my unsaved Art Note.\nTab 1 is an EXACT reorder of 1234501")
        self.history_link().click()
        self.reorder_status("Tab 1 is a SIMILAR reorder of 1234501. Draft updated.")
        draft = "Keep my unsaved Art Note.\nTab 1 is a SIMILAR reorder of 1234501"
        self.assertEqual(field.get_property("value"), draft)
        self.assertEqual(self.driver.execute_script("return resource.addArtNotes;"), draft)
        self.assertEqual(self.driver.find_element(By.ID, "saved-notes").text, "Keep the existing Art Note.")
        self.assertEqual(self.driver.execute_script("return [scope.editMode, calls.edits, calls.approvals, calls.saves];"),
                         [True, 0, 0, 0])
        self.driver.find_element(By.CSS_SELECTOR, 'button[ng-click="saveOrder();"]').click()
        WebDriverWait(self.driver, 5).until(lambda d: not d.execute_script("return scope.editMode;"))
        self.assertEqual(self.driver.execute_script("return [calls.edits, calls.approvals, calls.saves];"), [0, 0, 1])
        self.driver.refresh()
        self.assertEqual(self.driver.find_element(By.ID, "saved-notes").get_property("textContent"),
                         f"Keep the existing Art Note.\n{draft}")
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "artwork-auto-approval .approval-success").is_displayed())

    def test_edit_mode_tracks_each_current_tab_and_each_source_order_or_po(self):
        self.show_reorder("&edit&restricted")
        link = self.history_link()
        pos = self.driver.find_elements(By.CSS_SELECTOR, ".research-prior-orders-list-design strong")
        first_po, third_po = pos[-3], pos[-1]
        first_tab, second_tab = self.driver.find_elements(By.CSS_SELECTOR, "#order-design-details button")
        link.click()
        self.driver.find_element(By.CSS_SELECTOR, '#order-form-prior-orders a[href$="/1234550"]').click()
        first_po.click()
        third_po.click()
        second_tab.click()
        third_po.click()
        link.click()
        first_tab.click()
        third_po.click()
        self.reorder_status("Tab 1 is a SIMILAR reorder of 1234501 tab 3. Draft updated.")
        field = self.driver.find_element(By.CSS_SELECTOR, "textarea")
        expected = [
            "Tab 1 is an EXACT reorder of 1234501",
            "Tab 1 is an EXACT reorder of 1234550",
            "Tab 1 is an EXACT reorder of 1234501 tab 1",
            "Tab 1 is a SIMILAR reorder of 1234501 tab 3",
            "Tab 2 is an EXACT reorder of 1234501 tab 3",
            "Tab 2 is an EXACT reorder of 1234501",
        ]
        self.assertEqual(field.get_property("value").splitlines(), expected)
        third_po.click()
        expected[3] = "Tab 1 is an EXACT reorder of 1234501 tab 3"
        self.assertEqual(field.get_property("value").splitlines(), expected)
        self.assertEqual(self.driver.execute_script("return [calls.edits, calls.approvals, calls.saves];"), [0, 0, 0])

    def test_edit_mode_requires_a_current_design_and_editable_art_notes(self):
        self.show_reorder("&edit")
        link = self.history_link()
        self.driver.execute_script("scope.activeDesignIndex = -1;")
        link.click()
        self.reorder_status("Select a design tab on the current order")
        self.driver.execute_script("scope.activeDesignIndex = 0; document.querySelector('textarea').readOnly = true;")
        link.click()
        self.reorder_status("choose an editable Art Notes option")
        self.assertEqual(self.driver.execute_script("return [resource.addArtNotes, calls.saves];"), ["", 0])

    def test_exact_reorder_from_po_saves_the_clicked_source_tab(self):
        self.show_reorder()
        self.history_link()
        designs = self.driver.find_elements(By.CSS_SELECTOR, ".research-prior-orders-list-design")
        third_design = designs[-1]
        third_design.find_element(By.CSS_SELECTOR, "div:nth-child(2)").click()
        self.assertEqual(self.driver.execute_script("return calls.saves;"), 0)
        third_po = third_design.find_element(By.TAG_NAME, "strong")
        self.assertEqual(third_po.text, "PO: Fixture-1")
        third_po.click()
        self.reorder_status("Saved exact reorder of #1234501 tab 3")
        third_po.click()
        self.reorder_status("#1234501 tab 3 is already saved")
        designs[-3].find_element(By.TAG_NAME, "strong").click()
        self.reorder_status("Saved exact reorder of #1234501 tab 1")
        self.assertEqual(self.driver.execute_script("return [calls.edits, calls.approvals, calls.saves];"), [2, 1, 2])
        self.driver.refresh()
        notes = self.driver.find_element(By.ID, "saved-notes").text
        expected = ("This is an EXACT reorder of 1234501 tab 3. Please save old files in THIS order’s folder. "
                    "ARTIST CAN APPROVE WHEN FINISHED. Do not send proof to customer.")
        self.assertEqual(notes.count(expected), 1)
        self.assertIn("This is an EXACT reorder of 1234501 tab 1.", notes)
        self.assertIn("Keep the existing Art Note.", notes)
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "artwork-auto-approval .approval-success").is_displayed())

    def test_exact_reorder_from_po_requires_a_complete_source_design_list(self):
        self.show_reorder()
        self.history_link()
        designs = self.driver.find_elements(By.CSS_SELECTOR, ".research-prior-orders-list-design")
        self.driver.execute_script("arguments[0].remove();", designs[-3])
        designs[-1].find_element(By.TAG_NAME, "strong").click()
        self.reorder_status("Couldn't verify the design tab in customer history.")
        self.assertEqual(self.driver.execute_script("return [calls.edits, calls.approvals, calls.saves];"), [0, 0, 0])

    def test_similar_reorder_saves_the_opposite_method_on_a_second_line(self):
        for icon, method, order_id, flags, draft, approved in (
            ("scr", "HD Digital", "1234501", "&restricted", "", False),
            ("hdd", "Screenprinting", "1234550", "&edit&approved", "Keep my draft.\n", True),
        ):
            with self.subTest(icon=icon):
                self.show_reorder(flags)
                if draft:
                    self.driver.find_element(By.CSS_SELECTOR, "textarea").send_keys(draft.rstrip())
                self.history_method(icon, order_id).click()
                self.reorder_status(f"Saved similar reorder of #{order_id} for {method}")
                self.history_method(icon, order_id).click()
                self.reorder_status(f"#{order_id} is already saved for {method}")
                self.assertEqual(self.driver.execute_script("return [calls.edits, calls.approvals, calls.saves];"),
                                 [0 if draft else 1, 0, 1])
                self.driver.refresh()
                self.assertEqual(self.driver.find_element(By.ID, "saved-notes").get_property("textContent"),
                                 f"Keep the existing Art Note.\n{draft}This is a SIMILAR reorder of {order_id}\n"
                                 f"1. Print method is now {method}")
                self.assertEqual(self.driver.find_element(By.CSS_SELECTOR,
                                 "artwork-auto-approval .approval-success").is_displayed(), approved)

    def test_similar_reorder_recognizes_the_previous_saved_wording(self):
        self.show_reorder()
        self.driver.execute_script("resource.artNotes = arguments[0];",
                                   "Similar to 1234501\n1. Print method is now HD Digital")
        self.history_method("scr").click()
        self.reorder_status("#1234501 is already saved for HD Digital")
        self.assertEqual(self.driver.execute_script("return [calls.edits, calls.approvals, calls.saves];"), [0, 0, 0])

    def test_similar_reorder_requires_a_supported_icon_and_a_verified_prior_order(self):
        self.show_reorder()
        self.history_method("emb").click()
        self.history_method("hdd", "1234567").click()
        self.driver.execute_script("arguments[0].textContent = '#1234502';", self.history_link())
        self.history_method("scr").click()
        self.reorder_status("Couldn't verify the source order in customer history")
        self.assertEqual(self.driver.execute_script("return [calls.edits, calls.approvals, calls.saves];"), [0, 0, 0])

    def test_exact_reorder_respects_disabled_approval_and_stops_on_uncertain_save(self):
        self.show_reorder("&restricted")
        self.history_link().click()
        self.reorder_status("Artwork Auto Approved checkbox is unavailable")
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, "textarea").get_property("value"), "")
        self.assertEqual(self.driver.execute_script("return calls.saves;"), 0)

        self.show_reorder("&fail")
        self.history_link().click()
        self.reorder_status("Review this order in CRM before trying again")
        self.history_link().click()
        self.reorder_status("Review the previous Save Order")
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, '[role="dialog"]').is_displayed())
        self.assertEqual(self.driver.execute_script("return calls.saves;"), 1)

    def quick_edit(self, preset, index=0):
        wait = WebDriverWait(self.driver, 5)
        toggles = wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, ".tab-pane.active .crm-order-quick-toggle"))
        toggles[index].click()
        menu_id = toggles[index].get_attribute("aria-controls")
        self.driver.find_element(By.XPATH, f'//*[@id="{menu_id}"]/button[text()="{preset}"]').click()

    def quick_status(self, message):
        WebDriverWait(self.driver, 5).until(lambda d: message in d.find_element(
            By.CSS_SELECTOR, ".crm-order-quick-status").text)

    def test_quick_left_chest_saves_only_the_clicked_front_area(self):
        self.check_quick_chest_saves_only_the_clicked_front_area("Left Chest")

    def test_quick_right_chest_saves_only_the_clicked_front_area(self):
        self.check_quick_chest_saves_only_the_clicked_front_area("Right Chest")

    def check_quick_chest_saves_only_the_clicked_front_area(self, preset):
        fixture_key = preset.lower().replace(" ", "-")
        self.show(f"/order/1234567?quick-edits={fixture_key}")
        self.driver.execute_script("""
          const design = resource.designs[1];
          design.printAreas.push({id:'other-front', description:'Front', printMethodDescription:'Screen Printing',
                                  note:'Keep this area note', designFiles:[{id:'file-to-keep'}], width:'10'});
          resource.artNotes = 'Keep the order note.';
          renderFixture();
        """)
        toggle = WebDriverWait(self.driver, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, ".crm-order-quick-toggle"))
        self.assertEqual(self.driver.execute_script("""
          document.documentElement.classList.add('crm-order-dark-mode');
          const style = getComputedStyle(arguments[0]);
          return [style.color, style.backgroundColor];
        """, toggle), ["rgb(255, 255, 255)", "rgb(45, 45, 48)"])
        self.quick_edit(preset, index=1)
        self.quick_status("Quick Edit saved.")
        self.assertEqual(self.driver.execute_script("return fixtureQuickSaves;"), 1)
        self.driver.refresh()
        location = f"Front-{preset}"
        self.assertEqual(self.driver.execute_script("return resource.designs[1].printAreas.map(area => area.description);"),
                         ["Front", "Back", location])
        self.assertEqual(self.driver.execute_script("return resource.designs[1].printAreas[2];"), {
            "id": "other-front", "description": location, "printMethodDescription": "Screen Printing",
            "note": "Keep this area note", "designFiles": [{"id": "file-to-keep"}], "width": "10",
        })
        self.assertEqual(self.driver.execute_script("return [resource.designs[0].printAreas[0].description, resource.artNotes];"),
                         ["Front", "Keep the order note."])

    def test_quick_zipper_adds_the_opposite_chest_and_respects_an_existing_editor(self):
        self.show("/order/1234567?quick-edits=right&edit")
        self.driver.execute_script("""
          resource.designs[1].printAreas[0].description = 'Front-Right Chest';
          resource.addArtNotes = 'My draft';
          renderFixture();
        """)
        self.quick_edit("Zipper")
        self.quick_status("Use Save Order to keep it")
        self.quick_edit("Zipper")
        self.quick_status("already applied")
        self.assertEqual(self.driver.execute_script("""
          return [orderScope.editMode, window.fixtureQuickSaves || 0, resource.addArtNotes,
                  resource.designs[1].printAreas.map(area => [area.description, area.printMethodDescription])];
        """), [True, 0, "My draft", [["Front-Right Chest", "HD Digital"], ["Back", "HD Digital"], ["Front-Left Chest", "HD Digital"]]])

    def test_quick_zipper_from_front_and_pants_from_front(self):
        self.show("/order/1234567?quick-edits=zipper")
        self.quick_edit("Zipper")
        self.quick_status("Quick Edit saved.")
        self.assertEqual(self.driver.execute_script("return resource.designs[1].printAreas.map(area => area.description);"),
                         ["Front-Left Chest", "Back", "Front-Right Chest"])

        self.show("/order/1234567?quick-edits=pants")
        self.quick_edit("Pants")
        self.quick_status("Quick Edit saved.")
        self.quick_edit("Pants")
        self.quick_status("already applied")
        self.assertEqual(self.driver.execute_script("return [fixtureQuickSaves, resource.designs[1].printAreas.map(area => area.description)];"),
                         [1, ["Front", "Back", "Front"]])

    def test_quick_edits_stop_on_an_uncertain_save(self):
        self.show("/order/1234567?quick-edits=failure")
        self.driver.execute_script("orderScope.fixtureSaveError = true;")
        self.quick_edit("Pants")
        self.quick_status("CRM showed a dialog or error after Save Order")
        self.driver.execute_script("document.querySelector('[role=alertdialog]').remove();")
        self.quick_edit("Pants")
        self.quick_status("Review the previous Save Order")
        self.assertEqual(self.driver.execute_script("return fixtureQuickSaves;"), 1)

    def artwork_checkbox(self, name, area="Back"):
        xpath = (
            f'//div[contains(@class,"tab-pane active")]//div[contains(@class,"print-area-column")]'
            f'[.//strong[starts-with(text(),"{area} /")]]'
            f'//div[@class="crm-order-artwork-quick-edits"]/label[not(@hidden) and text()="{name}"]/input'
        )
        return WebDriverWait(self.driver, 5).until(lambda d: d.find_element(By.XPATH, xpath))

    def test_artwork_quick_edits_use_the_native_checkbox_and_persist_on_the_selected_area(self):
        self.show("/order/1234567?quick-edits=artwork")
        self.driver.execute_script("""
          const area = resource.designs[1].printAreas[1];
          Object.assign(area, {flatten: '1', recreates: 1, imagerepair: '1', studioColorSwap: 1,
                                vinyl: [{names: 1}, {numbers: 1}]});
          resource.artNotes = 'Keep the order note.';
          const openEditor = orderScope.editModeOn;
          orderScope.editModeOn = function() {
            window.resource = structuredClone(resource);
            openEditor.call(this);
          };
          renderFixture();
        """)
        flatten = self.artwork_checkbox("Flatten")
        controls = flatten.find_element(By.XPATH, "../..")
        self.assertEqual([label.text for label in controls.find_elements(By.TAG_NAME, "label")],
                         ["Halftones", "Flatten"])
        self.assertFalse(self.artwork_checkbox("Halftones").is_selected())
        self.assertTrue(flatten.is_selected())
        self.driver.execute_script("arguments[0].click();", flatten)
        self.assertTrue(flatten.is_selected())
        self.assertIsNone(self.driver.execute_script("return window.fixtureEditOpens;"))
        for name, checked in (("Halftones", True), ("Flatten", False)):
            self.artwork_checkbox(name).find_element(By.XPATH, "..").click()
            self.quick_status("Quick Edit saved.")
            self.assertEqual(self.artwork_checkbox(name).is_selected(), checked)
        self.assertEqual(self.driver.execute_script("return [fixtureEditOpens, fixtureQuickSaves, fixtureArtworkClicks];"),
                         [2, 2, [["1011", "halftones", "1"], ["1011", "flatten", "0"]]])
        self.driver.refresh()
        self.inject()
        self.assertEqual(self.driver.execute_script("""
          return [resource.designs[1].printAreas[1], resource.designs[1].printAreas[0].halftones,
                  resource.designs[0].printAreas[1].halftones, resource.artNotes];
        """), [
            {"id": "1011", "description": "Back", "printMethodDescription": "HD Digital", "width": "12",
             "halftones": "1", "flatten": "0", "recreates": 1, "imagerepair": "1", "studioColorSwap": 1,
             "vinyl": [{"names": 1}, {"numbers": 1}]},
            None, None, "Keep the order note.",
        ])
        self.assertTrue(self.artwork_checkbox("Halftones").is_selected())
        self.assertFalse(self.artwork_checkbox("Flatten").is_selected())

    def test_artwork_quick_edits_follow_native_availability_and_leave_manual_editing_to_crm(self):
        self.show("/order/1234567?quick-edits=artwork-availability")
        self.driver.execute_script("""
          resource.designs[1].printAreas[1].printMethodDescription = 'Heat Press';
          renderFixture();
        """)
        halftones = self.artwork_checkbox("Halftones", "Front")
        self.assertTrue(self.driver.execute_script("""
          const controls = arguments[0].closest('.crm-order-artwork-quick-edits');
          const panel = controls.closest('.printarea');
          const notes = panel.querySelector('p');
          const artworkRow = panel.querySelector('input[ng-model="area.halftones"]').closest('[ng-show]');
          return notes.getBoundingClientRect().bottom <= controls.getBoundingClientRect().top &&
                 controls.nextElementSibling === artworkRow;
        """, halftones))
        visible_labels = ".tab-pane.active .crm-order-artwork-quick-edits label:not([hidden])"
        self.assertEqual([label.text for label in self.driver.find_elements(By.CSS_SELECTOR, visible_labels)],
                         ["Halftones", "Flatten"])
        self.driver.execute_script("resource.designs[1].printAreas[1].printMethodDescription = 'Embroidery'; renderFixture();")
        self.artwork_checkbox("Flatten")
        self.assertEqual([label.text for label in self.driver.find_elements(By.CSS_SELECTOR, visible_labels)],
                         ["Halftones", "Flatten", "Flatten"])
        self.edit()
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, visible_labels), [])
        self.assertIsNone(self.driver.execute_script("return window.fixtureQuickSaves;"))
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, '.tab-pane.active input[ng-model="area.flatten"]').is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, '.tab-pane.active input[ng-model="area.halftones"]').is_displayed())

    def test_artwork_quick_edits_stop_when_the_saved_order_omits_the_change(self):
        self.show("/order/1234567?quick-edits=artwork-rejected")
        self.driver.execute_script("""
          orderScope.fixtureTransformSave = saved => { delete saved.designs[1].printAreas[1].halftones; };
        """)
        self.artwork_checkbox("Halftones").click()
        self.quick_status("CRM did not confirm Halftones as checked.")
        self.assertFalse(self.artwork_checkbox("Halftones").is_selected())
        self.artwork_checkbox("Halftones").click()
        self.quick_status("Review the previous Save Order")
        self.assertEqual(self.driver.execute_script("return fixtureQuickSaves;"), 1)

    def test_order_artwork_approval_checkbox_saves_both_values_and_preserves_notes(self):
        self.show("/order/1234567?quick-edits=order-shortcuts-approval")
        self.driver.execute_script("resource.artNotes = 'Keep the existing Art Note.';")
        selector = (By.CSS_SELECTOR, "#order-notes-art-notes .crm-order-artwork-approval")
        checkbox = WebDriverWait(self.driver, 5).until(lambda d: d.find_element(*selector))
        self.assertFalse(checkbox.is_selected())
        for checked in (True, False):
            checkbox.click()
            self.quick_status(f"Artwork Auto Approved saved as {'YES' if checked else 'NO'}.")
            checkbox = WebDriverWait(self.driver, 5).until(lambda d: d.find_element(*selector))
            self.assertEqual(checkbox.is_selected(), checked)
            self.assertEqual(self.driver.execute_script(
                "return JSON.parse(sessionStorage.getItem(quickEditStorage)).artworkAutoApproval;"), checked)
        self.assertEqual(self.driver.execute_script("return [fixtureEditOpens, fixtureQuickSaves, fixtureApprovalClicks];"),
                         [2, 2, [True, False]])
        self.driver.refresh()
        self.inject()
        checkbox = WebDriverWait(self.driver, 5).until(lambda d: d.find_element(*selector))
        self.assertFalse(checkbox.is_selected())
        self.assertEqual(self.driver.execute_script("return resource.artNotes;"), "Keep the existing Art Note.")
        self.driver.execute_script("orderScope.fixtureApprovalLocked = true; renderFixture();")
        WebDriverWait(self.driver, 5).until_not(lambda d: d.find_elements(*selector))
        self.edit()
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, "artwork-auto-approval input").is_enabled())
        self.assertEqual(self.driver.find_elements(*selector), [])

    def test_order_artwork_approval_save_checks_the_value_and_blocks_an_uncertain_retry(self):
        self.show("/order/1234567?quick-edits=order-shortcuts-approval-rejected")
        self.driver.execute_script("orderScope.fixtureTransformSave = saved => { saved.artworkAutoApproval = false; };")
        selector = (By.CSS_SELECTOR, ".crm-order-artwork-approval")
        WebDriverWait(self.driver, 5).until(lambda d: d.find_element(*selector)).click()
        self.quick_status("CRM did not confirm Artwork Auto Approved as YES.")
        checkbox = WebDriverWait(self.driver, 5).until(lambda d: d.find_element(*selector))
        self.assertFalse(checkbox.is_selected())
        checkbox.click()
        self.quick_status("Review the previous Save Order")
        self.assertEqual(self.driver.execute_script("return [fixtureQuickSaves, fixtureApprovalClicks];"), [1, [True]])

    def test_sales_reviewed_replaces_only_the_arrow_and_applies_the_exact_status_once(self):
        self.show("/order/1234567?quick-edits=order-shortcuts-status")
        selector = (By.CSS_SELECTOR, ".crm-order-sales-reviewed")
        wait = WebDriverWait(self.driver, 5)
        button = wait.until(lambda d: d.find_element(*selector))
        self.assertEqual(button.text, "✓")
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, "#status-menu-inputs .dropdown-toggle").is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "#status-menu-inputs .status-apply-btn").is_displayed())
        for dark in (False, True):
            self.driver.execute_script("document.documentElement.classList.toggle('crm-order-dark-mode', arguments[0]);", dark)
            self.assertIn(button.value_of_css_property("background-color"), ("rgb(88, 211, 109)", "rgba(88, 211, 109, 1)"))
            self.assertIn(button.value_of_css_property("color"), ("rgb(0, 0, 0)", "rgba(0, 0, 0, 1)"))
        field = self.driver.find_element(By.CSS_SELECTOR, '#status-menu-inputs input[ng-model="orderStatusName"]')
        field.send_keys("cancel")
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "#status-menu-inputs [typeahead-popup] li").is_displayed())
        button.click()
        self.quick_status("Sales Reviewed applied.")
        wait.until(lambda d: d.find_element(*selector).is_enabled())
        button.click()
        self.quick_status("Sales Reviewed is already applied.")
        self.assertEqual(self.driver.execute_script("return [fixtureStatusesApplied, window.fixtureEditOpens, queueCalls];"),
                         [["Sales Reviewed"], None, []])
        self.driver.refresh()
        self.inject()
        self.assertEqual(self.driver.execute_script("return resource.orderStatuses[0].statusName;"), "Sales Reviewed")
        wait.until(lambda d: d.find_element(*selector))
        self.edit()
        wait.until_not(lambda d: d.find_elements(*selector))

    def test_sales_reviewed_leaves_a_crm_dialog_open_and_blocks_an_uncertain_retry(self):
        self.show("/order/1234567?quick-edits=order-shortcuts-status-error")
        self.driver.execute_script("orderScope.fixtureStatusError = true;")
        button = WebDriverWait(self.driver, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, ".crm-order-sales-reviewed"))
        button.click()
        self.quick_status("Review the saved CRM status before trying again.")
        dialog = self.driver.find_element(By.CSS_SELECTOR, "#status-menu-inputs [role=alertdialog]")
        self.assertTrue(dialog.is_displayed())
        self.driver.execute_script("arguments[0].remove();", dialog)
        button.click()
        self.quick_status("Review the saved CRM status and refresh this tab")
        self.assertEqual(self.driver.execute_script("return fixtureStatusesApplied;"), ["Sales Reviewed"])

    def open_hidden_sections_popup(self):
        self.driver.switch_to.default_content()
        self.driver.execute_script("""
          document.getElementById('popup')?.remove();
          const popup = document.createElement('iframe'); popup.id='popup';
          popup.style='position:fixed;top:0;left:0;width:800px;height:600px;z-index:2147483647;border:0';
          popup.src='/extension/popup.html'; document.body.append(popup);
        """)
        wait = WebDriverWait(self.driver, 5)
        self.driver.switch_to.frame(wait.until(lambda d: d.find_element(By.ID, "popup")))
        wait.until(lambda d: d.find_element(By.ID, "hidden-sections-toggle").is_displayed())
        self.driver.find_element(By.ID, "hidden-sections-toggle").click()
        return wait.until(lambda d: d.find_element(By.ID, "hidden-sections-lock").is_enabled()
                          and d.find_element(By.ID, "hidden-sections-lock"))

    def stock_action(self, op, **extra):
        return self.driver.execute_async_script("const done=arguments[arguments.length-1]; CRMOrderAllPage.execute(arguments[0]).then(done);",
            {"op": op, "orderId": "1234567", **extra})

    def test_window_adapter_orders_single_product_stock_without_adding_a_per_order_button(self):
        self.show()
        self.driver.execute_script("resource.designs=resource.designs.slice(0,1); fixtureStock.ordered[0]=false; orderScope.activeDesignIndex=0; nativeMode='success'; renderFixture();")
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-order-all-header"))
        self.assertEqual(self.driver.find_elements(By.ID, "crm-order-all-header"), [])
        read = self.stock_action("inspect")
        self.assertEqual([target['id'] for target in read['targets']], ['100'])
        result = self.stock_action("order", targets=read['targets'])
        self.assertTrue(result['success'], result)
        self.assertEqual(result['phase'], 'confirmed')
        self.assertEqual(self.driver.execute_script("return [nativeCalls,nativeReloads,queueCalls];"), [['100'], 0, []])
        inspected = self.stock_action("inspect")
        self.assertEqual(inspected['targets'], [])
        self.assertEqual([entry['id'] for entry in inspected['confirmed']], ['100'])

    def test_supplier_links_replace_only_native_links_and_follow_new_product_rows(self):
        if str(ROOT / 'workers') not in sys.path:
            sys.path.insert(0, str(ROOT / 'workers'))
        from crm_product_separator import PRODUCT_SCAN_JS
        from crm_shipping_bypasser import CRM_ORDER_DATA_SCRIPT

        self.show('/app#/reports/orders')
        self.driver.execute_script("""
          window.addFixtureProduct = (style, description) => {
            const block = document.createElement('div');
            block.innerHTML = `<div class="info edit-mode-off">
              <div class="style col-md-4"><a href="/product-info"></a>
                <span> - <a target="_blank">Alpha Stock</a></span>
              </div><div>BLACK</div><div>Total Quantity: 2</div>
              <div>Size: M</div><div>Quantity: 2</div><div>Price: $12.00</div>
            </div>`;
            const [heading, stock] = block.querySelectorAll('a');
            heading.textContent = `${style} ${description}`;
            stock.href = `https://www.alphabroder.com/product/${encodeURIComponent(style)}/?color=51`;
            document.querySelector('#order-design-details .tab-pane.active').append(block);
            return block;
          };
          window.vendorFixture = addFixtureProduct('G500', 'Gildan Heavy Cotton T-Shirt');
        """)
        native_separator_items = self.driver.execute_script(PRODUCT_SCAN_JS)
        self.assertEqual(len(native_separator_items), 1)
        native_bypasser_items = self.driver.execute_script(CRM_ORDER_DATA_SCRIPT)['items']
        self.assertTrue(native_bypasser_items)
        for name in ('vendor-stock-styles.js', 'vendor-stock-links.js'):
            self.driver.execute_script((EXTENSION / name).read_text(encoding='utf-8'))
        selector = '[data-crm-vendor-stock-links] a'
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, selector), [])
        self.driver.execute_script("location.hash = '#/order/1234567';")
        wait = WebDriverWait(self.driver, 5)
        links = wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, selector))
        self.assertEqual([link.text for link in links], ['S&S', 'Sanmar'])
        self.assertEqual([link.get_attribute('href') for link in links], [
            'https://www.ssactivewear.com/ps/?q=5000', 'https://www.sanmar.com/search?text=5000',
        ])
        self.assertTrue(all(link.get_attribute('target') == '_blank' for link in links))
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, '[data-crm-native-stock-link]').is_displayed())
        self.assertTrue(self.driver.find_element(By.LINK_TEXT, 'G500 Gildan Heavy Cotton T-Shirt').is_displayed())
        separator_items = self.driver.execute_script(PRODUCT_SCAN_JS)
        self.assertEqual(len(separator_items), 1)
        self.assertEqual(
            [separator_items[0][field] for field in ('product_name', 'color', 'total_quantity')],
            ['G500 Gildan Heavy Cotton T-Shirt', 'BLACK', 2],
        )
        self.assertEqual(self.driver.execute_script(CRM_ORDER_DATA_SCRIPT)['items'], native_bypasser_items)
        content = (EXTENSION / 'content.js').read_text(encoding='utf-8')
        helpers = content[content.index('function stockIssueCleanText'):content.index('function visibleStockIssueDesignTabs')]
        parser = content[content.index('function stockIssueDetectedSizes'):content.index('function scanCurrentStockIssueDesignTab')]
        self.assertEqual(self.driver.execute_script(helpers + parser + """
          const item = parseStockIssueProductBlock(vendorFixture, 2);
          return [item.style, item.color, item.total_quantity];
        """), ['G500', 'BLACK', 2])

        cases = [
            ('3010C', 'Bella+Canvas Tee', '3010', 'BC3010'),
            ('3413C', 'Triblend Tee', '3413', 'BC3413'),
            ('3001C', 'Bella+Canvas Tee', '3001', '3001'),
            ('3001CVC', 'Bella+Canvas CVC Tee', '3001CVC', 'BC3001CVC'),
            ('3001Y', 'Bella+Canvas Youth Tee', '3001Y', 'BC3001Y'),
            ('3200', 'Bella+Canvas Baseball Tee', '3200', 'BC3200'),
            ('1467CC', 'Comfort Colors Hoodie', '1467', '1467'),
            ('NW3201', 'Performance Tee', 'a4NW3201', 'a4NW3201'),
            ('562', 'Jerzees Fleece', '562M', '562M'),
            ('3600', 'Next Level Tee', 'NL3600', 'NL3600'),
            ('4400', 'Rabbit Skins Bodysuit', 'RS4400', 'RS4400'),
            ('BC9999C', 'Unmapped Tee', 'BC9999C', 'BC9999C'),
            ('Unknown+9', 'Unmapped Tee', 'Unknown+9', 'Unknown+9'),
        ]
        for style, description, _, _ in cases:
            self.driver.execute_script('addFixtureProduct(arguments[0], arguments[1]);', style, description)
        wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, selector)) == 2 * (len(cases) + 1))
        results = self.driver.execute_script("""
          return [...document.querySelectorAll('[data-crm-vendor-stock-links]')].slice(1)
            .map(group => [...group.querySelectorAll('a')].map(link => [...new URL(link.href).searchParams.values()][0]));
        """)
        self.assertEqual(results, [[ss, sanmar] for _, _, ss, sanmar in cases])
        self.driver.execute_script("""
          document.querySelector('.style:has([href$="q=BC9999C"]) > a').textContent = 'BC9999C Bella + Canvas Tee';
        """)
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, f'{selector}[href$="q=9999"]'))
        self.driver.execute_script("""
          vendorFixture.querySelector('.style > a').textContent = 'G640 Gildan Softstyle Tee';
          vendorFixture.querySelector('[data-crm-native-stock-link]').href = 'https://www.alphabroder.com/product/G640/';
        """)
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, selector)[0].get_attribute('href').endswith('q=64000'))
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, selector)), 2 * (len(cases) + 1))
        self.assertFalse(self.driver.execute_script("""
          return performance.getEntriesByType('resource').some(({name}) => /ssactivewear|sanmar|alphabroder/i.test(name));
        """))

    def test_edit_supplier_links_follow_the_native_stock_check(self):
        self.show('/order/1234567?edit=1')
        for name in ('vendor-stock-styles.js', 'vendor-stock-links.js'):
            self.driver.execute_script((EXTENSION / name).read_text(encoding='utf-8'))
        self.driver.execute_script("""
          window.editStockUrl = id => `https://www.alphabroder.com/cgi-bin/online/webshr/prod-detail.w?sr=${encodeURIComponent(id)}&currentColor=9k`;
          window.addEditStockProduct = (style, description) => {
            const row = document.createElement('div');
            row.className = 'info edit-mode-on';
            row.innerHTML = `<div class="style col-md-12">
              <span ng-if="!user.isAny('vendor')">Check Stock:
                <a ng-show="formItem.selectedColor.code &amp;&amp; formItem.selectedCatalogItemStyle" target="_blank">Alpha</a>
              </span>
              <div ng-if="formItem.selectedCatalogItem.label || formItem.selectedCatalogItem.ourLabel"></div>
            </div><div class="style"><input ng-model="formItem.selectedCatalogItemStyle"></div>`;
            row.querySelector('[ng-if^="formItem.selectedCatalogItem.label"]').textContent = description;
            row.querySelector('input').value = style;
            row.querySelector('a').href = editStockUrl(style);
            document.querySelector('#order-design-details .tab-pane.active').append(row);
            return row;
          };
          window.editStockProduct = addEditStockProduct('TT41Y', 'Team 365 Kids Zone Performance Hoodie');
          window.editAlpha = editStockProduct.querySelector('a');
          window.editProductLabel = editStockProduct.querySelector('[ng-if^="formItem.selectedCatalogItem.label"]');
          window.otherEditProduct = addEditStockProduct('G500', 'Gildan Heavy Cotton T-Shirt');
        """)
        wait = WebDriverWait(self.driver, 5)
        selector = '.info.edit-mode-on [data-crm-vendor-stock-links] a'
        links = wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, selector))
        self.assertEqual([link.text for link in links], ['S&S', 'Sanmar', 'S&S', 'Sanmar'])
        self.assertEqual([link.get_attribute('href') for link in links], [
            'https://www.ssactivewear.com/ps/?q=TT41Y', 'https://www.sanmar.com/search?text=TT41Y',
            'https://www.ssactivewear.com/ps/?q=5000', 'https://www.sanmar.com/search?text=5000',
        ])
        self.assertTrue(all(link.get_attribute('target') == '_blank' for link in links))
        native = self.driver.find_element(By.CSS_SELECTOR, '.info.edit-mode-on [data-crm-native-stock-link]')
        self.assertFalse(native.is_displayed())

        self.driver.execute_script("editAlpha.classList.add('ng-hide'); editStockProduct.querySelector('input').value = '3600';")
        self.assertFalse(links[0].is_displayed())
        self.assertTrue(links[2].is_displayed())
        self.driver.execute_script("editAlpha.href = editStockUrl('3600'); editAlpha.classList.remove('ng-hide');")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, f'{selector}[href$="q=3600"]'))
        self.driver.execute_script("editProductLabel.firstChild.nodeValue = 'Next Level Tee';")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, f'{selector}[href$="q=NL3600"]'))
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, selector)), 4)

        self.driver.execute_script("editAlpha.href = editStockUrl('3010C'); editProductLabel.textContent = 'Bella + Canvas Tee';")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, f'{selector}[href$="q=3010"]'))
        self.assertTrue(links[1].get_attribute('href').endswith('text=BC3010'))

        self.driver.execute_script("editAlpha.href = editStockUrl('BC9999C'); editProductLabel.textContent = 'Unmapped Tee';")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, f'{selector}[href$="q=BC9999C"]'))
        self.driver.execute_script("editProductLabel.textContent = 'Bella + Canvas Tee';")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, f'{selector}[href$="q=9999"]'))
        self.assertTrue(links[1].get_attribute('href').endswith('text=BC9999C'))

        self.driver.execute_script("editAlpha.href = editStockUrl(''); editAlpha.classList.add('ng-hide');")
        wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, selector)) == 2)
        self.assertFalse(native.get_property('hidden'))
        self.assertFalse(native.is_displayed())
        self.driver.execute_script("orderScope.saveOrder();")
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, selector), [])
        self.assertEqual(self.driver.execute_script("return [nativeCalls, queueCalls];"), [[], []])

    def test_window_adapter_rechecks_edit_mode_and_stock_fingerprints_before_any_submission(self):
        for change in ("orderScope.editMode=true", "resource.designs[2].designItems[0].quantity=2",
                       "resource.addSalesNotes='Keep this pending note'", "inventoryScopes[0].placingOrder=true",
                       "document.body.insertAdjacentHTML('beforeend','<div role=dialog>Keep this dialog</div>')"):
            with self.subTest(change=change):
                self.show()
                targets = self.stock_action("inspect")['targets']
                self.driver.execute_script(change + "; renderFixture();")
                result = self.stock_action("order", targets=targets)
                self.assertFalse(result['success'], result)
                self.assertTrue(result['notSubmitted'])
                self.assertEqual(self.driver.execute_script("return nativeCalls;"), [])

    def test_window_adapter_skips_locked_and_manual_stock_and_does_not_retry_uncertain_receipts(self):
        self.show()
        self.driver.execute_script("resource.featureFlags.stockOrderingLocked=true; renderFixture();")
        self.assertEqual(self.stock_action("inspect")['targets'], [])
        self.driver.execute_script("resource.featureFlags.stockOrderingLocked=false; inventoryScopes[1].providers[0].id=210; renderFixture();")
        read = self.stock_action("inspect")
        self.assertEqual([target['id'] for target in read['targets']], ['102'])
        self.driver.execute_script("inventoryService.orderGoodsSupplynet=()=>Promise.reject(Error('Lost response'));")
        result = self.stock_action("order", targets=read['targets'])
        self.assertEqual(result['phase'], 'review')
        inspected = self.stock_action("inspect")
        self.assertEqual(inspected['targets'], [])
        self.assertEqual([entry['id'] for entry in inspected['reviews']], ['102'])
        retry = self.stock_action("order", targets=read['targets'])
        self.assertTrue(retry['notSubmitted'])
        self.assertIn("unconfirmed stock request", retry['message'])

    def edit(self):
        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        WebDriverWait(self.driver, 5).until(lambda d: d.find_elements(By.ID, "crm-edit-design-previews"))

    def test_automation_refresh_guard_preserves_native_edits_notes_and_dialogs(self):
        self.show()
        script = (EXTENSION / "order-refresh.mjs").read_text(encoding="utf-8").replace("export function", "function")
        def safe():
            return self.driver.execute_script(script + "\nreturn canRefreshOrderPage('1234567');")
        self.assertTrue(safe())
        self.edit()
        self.assertFalse(safe())
        self.driver.execute_script("orderScope.saveOrder(); resource.addSalesNotes = 'Keep this draft';")
        self.assertFalse(safe())
        self.driver.execute_script("resource.addSalesNotes = ''; const dialog = document.createElement('div'); dialog.id = 'refresh-dialog'; dialog.setAttribute('role', 'dialog'); dialog.textContent = 'Open input'; document.body.append(dialog);")
        self.assertFalse(safe())
        self.driver.execute_script("document.getElementById('refresh-dialog').remove();")
        self.assertTrue(safe())

    def test_previews_remain_at_bottom_and_follow_highlighted_design_without_model_edits(self):
        self.show()
        original = self.driver.execute_script("return structuredClone(resource);")
        self.assertEqual(self.driver.find_elements(By.ID, "crm-edit-design-previews"), [])
        self.edit()
        panel = self.driver.find_element(By.ID, "crm-edit-design-previews")
        self.assertTrue(panel.is_displayed())
        self.assertEqual(self.driver.execute_script("return document.querySelector('#view-orders-index').lastElementChild.id;"), panel.get_attribute("id"))
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, ".crm-edit-previews-caption").text, "Highlighted tab 2")
        images = self.driver.find_elements(By.CSS_SELECTOR, ".crm-edit-previews-grid img")
        self.assertEqual(len(images), 5)
        self.assertEqual(self.driver.execute_script("return [...document.querySelectorAll('.crm-edit-previews-grid a')].filter(a => !a.hidden).length;"), 4)
        for image in images:
            self.assertIn("src=20001_", image.get_attribute("src"))
            self.assertIn("width=395", image.get_attribute("src"))
        self.driver.find_elements(By.CSS_SELECTOR, "#main-header-design-tabs button[ng-repeat]")[2].click()
        WebDriverWait(self.driver, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, ".crm-edit-previews-caption").text.endswith("3"))
        self.assertIn("src=20002_f", self.driver.find_element(By.CSS_SELECTOR, ".crm-edit-previews-grid img").get_attribute("src"))
        self.assertEqual(self.driver.execute_script("return resource;"), original)
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-edit-design-previews"))
        self.assertTrue(self.driver.find_element(By.ID, "native-preview").is_displayed())


    def test_bottom_previews_preserve_native_columns_and_drafts_at_different_widths(self):
        self.show()
        original = self.driver.execute_script("""
          window.originalPrintArea = document.querySelector('.tab-pane.active .printarea input');
          window.originalForm = originalPrintArea.closest('[ng-form="designForm"]');
          originalPrintArea.value = 'Keep this draft';
          orderScope.editMode = true; document.body.classList.toggle('changed');
          return structuredClone(resource);
        """)
        WebDriverWait(self.driver, 5).until(lambda d: d.find_elements(By.ID, "crm-edit-design-previews"))
        for width in (1200, 1600, 700):
            with self.subTest(width=width):
                self.driver.set_window_size(width, 1100)
                self.assertTrue(self.driver.execute_script("""
                  const root = document.getElementById('view-orders-index');
                  const main = document.getElementById('main-content');
                  const page = document.getElementById('content');
                  const preview = document.getElementById('crm-edit-design-previews');
                  return root.lastElementChild === preview
                    && preview.getBoundingClientRect().top >= page.getBoundingClientRect().bottom
                    && getComputedStyle(main).display === 'block'
                    && Math.abs(main.getBoundingClientRect().width - page.getBoundingClientRect().width * (innerWidth > 991 ? .5 : 1)) < 2
                    && originalPrintArea === document.querySelector('.tab-pane.active .printarea input')
                    && originalPrintArea.closest('[ng-form="designForm"]') === originalForm
                    && originalPrintArea.value === 'Keep this draft'
                    && !root.querySelector('.crm-edit-preview-layout, .crm-edit-preview-target')
                    && document.documentElement.scrollWidth <= innerWidth;
                """))
        self.assertEqual(self.driver.execute_script("return resource;"), original)

    def test_automation_menus_queue_separator_then_copyright_reachout_while_working(self):
        self.show()
        wait = WebDriverWait(self.driver, 6)
        wait.until(lambda d: d.find_elements(By.ID, "crm-order-manual-process-button"))
        self.driver.find_element(By.ID, "crm-order-manual-process-button").click()
        self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="product_separator"]').click()
        wait.until(lambda d: d.execute_script("return queueCalls.length;") == 1)
        self.driver.execute_script("fixtureRuntime = {...fixtureRuntime, queued: false, running: true};")
        wait.until(lambda d: "Working" in d.find_element(By.ID, "crm-order-manual-process-button").text)
        for button in self.driver.find_elements(By.CSS_SELECTOR, '[data-crm-order-process-trigger="true"]'):
            self.assertTrue(button.is_enabled())
        self.driver.find_element(By.ID, "crm-order-reachout-button").click()
        self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="copyright_reachout"]').click()
        self.driver.find_element(By.ID, "crm-order-automation-reason").send_keys("Protected artwork")
        self.driver.find_element(By.XPATH, '//div[@role="dialog"]//button[text()="Queue task"]').click()
        wait.until(lambda d: d.execute_script("return queueCalls.length;") == 2)
        calls = self.driver.execute_script("return queueCalls;")
        self.assertEqual([(call["automation"], call["orderId"], call["reason"]) for call in calls],
                         [("product_separator", "1234567", ""), ("copyright_reachout", "1234567", "Protected artwork")])
        self.assertTrue(all(button.is_enabled() for button in self.driver.find_elements(By.CSS_SELECTOR, '[data-crm-order-process-trigger="true"]')))
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), [])

    def test_splitter_consolidator_cancels_or_queues_splitter(self):
        self.show()
        wait = WebDriverWait(self.driver, 6)
        manual = wait.until(lambda d: d.find_element(By.ID, "crm-order-manual-process-button"))
        manual.click()
        menu_item = self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="splitter_consolidator"]')
        self.assertEqual(menu_item.text, "Splitter/Consildator")
        menu_item.click()
        dialog = self.driver.find_element(By.ID, "crm-splitter-choice")
        self.assertEqual(self.driver.execute_script("return queueCalls;"), [])
        dialog.find_element(By.XPATH, './/button[text()="Cancel"]').click()
        wait.until(lambda d: not d.find_elements(By.ID, "crm-splitter-choice"))
        self.assertEqual(self.driver.execute_script("return queueCalls;"), [])

        manual.click()
        menu_item.click()
        self.driver.find_element(By.CSS_SELECTOR, '#crm-splitter-choice [data-crm-order-automation="auto_splitter"]').click()
        wait.until(lambda d: d.execute_script("return queueCalls.length;") == 1)
        call = self.driver.execute_script("return queueCalls[0];")
        self.assertEqual((call["automation"], call["orderId"]), ("auto_splitter", "1234567"))

    def test_auto_consolidate_reviews_exact_names_without_reloading_or_editing_crm(self):
        self.show()
        wait = WebDriverWait(self.driver, 6)
        manual = wait.until(lambda d: d.find_element(By.ID, "crm-order-manual-process-button"))
        manual.click()
        self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="splitter_consolidator"]').click()
        self.assertEqual(self.driver.execute_script("return queueCalls;"), [])
        self.driver.find_element(By.CSS_SELECTOR, '#crm-splitter-choice [data-crm-order-automation="auto_consolidate"]').click()
        wait.until(lambda d: d.execute_script("return queueCalls.length;") == 1)
        call = self.driver.execute_script("return queueCalls[0];")
        self.assertEqual((call["automation"], call["orderId"]), ("auto_consolidate", "1234567"))
        self.driver.execute_script("""
          fixtureRuntime = {...fixtureRuntime, queued: false, lastSuccess: true,
            currentStep: 'auto_consolidate', completedAt: new Date().toISOString(),
            taskId: 'consolidate-fixture', draftAvailable: true, consolidationDraft: [
              {design_number:'1', order_design_id:'101', item_description:'Jacket',
               color:'Navy', size:'2XL', quantity:1, unit_price:'10.50',
               studio_url:'https://www.rushordertees.com/design/?design=111',
               name_suggestion:'Sam', review_status:'name_unconfirmed'},
              {design_number:'2', order_design_id:'102', item_description:'Jacket',
               color:'Green', size:'2XL', quantity:1, unit_price:'10.50',
               studio_url:'https://www.rushordertees.com/design/?design=112',
               name_suggestion:null, review_status:'name_needed'}
            ]};
        """)
        wait.until(lambda d: d.find_element(By.ID, "crm-consolidate-review-draft")).click()
        dialog = wait.until(lambda d: d.find_element(By.ID, "crm-consolidate-review"))
        show = dialog.find_element(By.XPATH, './/button[text()="Show confirmed roster"]')
        copy = dialog.find_element(By.XPATH, './/button[text()="Copy roster"]')
        names = dialog.find_elements(By.CSS_SELECTOR, "form tbody textarea")
        checks = dialog.find_elements(By.CSS_SELECTOR, 'input[type="checkbox"]')
        self.assertEqual(names[0].get_attribute("value"), "Sam")
        self.assertFalse(checks[1].is_enabled())
        checks[0].click()
        self.assertFalse(show.is_enabled())
        self.assertFalse(copy.is_enabled())
        names[1].send_keys("Sam")
        checks[1].click()
        show.click()
        roster = self.driver.execute_script(
            "return JSON.parse(document.querySelector('textarea[aria-label=\"Confirmed roster\"]').value);"
        )
        self.assertEqual([(row["name"], row["color"], row["size"]) for row in roster],
                         [("Sam", "Navy", "2XL"), ("Sam", "Green", "2XL")])
        self.driver.execute_script("""
          Object.defineProperty(navigator, 'clipboard', {
            configurable: true, value: {writeText: async text => { window.copiedRoster = JSON.parse(text); }}
          });
        """)
        copy.click()
        self.assertEqual(wait.until(lambda d: d.execute_script("return window.copiedRoster || null;")), roster)
        dialog.find_element(By.CSS_SELECTOR, "details summary").click()
        quantities = dialog.find_elements(By.CSS_SELECTOR, "details tbody tr")
        self.assertEqual([[cell.text for cell in row.find_elements(By.TAG_NAME, "td")][1:5] for row in quantities],
                         [["Navy", "2XL", "1", "$10.50"], ["Green", "2XL", "1", "$10.50"]])
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), [])
        self.assertIsNone(self.driver.execute_script("return sessionStorage.getItem('crm-order-process-active:1234567');"))

    def test_auto_consolidate_selects_matching_artwork_position_and_respects_overlays(self):
        from workers.crm_auto_consolidate import SELECTED_TEXT_SCRIPT
        from workers.crm_studio_text_target import MATCH_REFERENCE, RECORD_REFERENCE, select_reference_position

        def studio(width):
            markup = f"""<canvas width="{width}" height="{width}"></canvas><section hidden>
              <h2>Edit Your Text</h2><textarea placeholder="Begin Typing...">Example  Name</textarea>
              </section><script>
              document.querySelector('canvas').onclick = () => document.querySelector('section').hidden = false;
              </script>"""
            self.driver.get("data:text/html;charset=utf-8," + quote(markup))

        studio(300)
        self.driver.execute_script(RECORD_REFERENCE)
        self.driver.find_element(By.TAG_NAME, "canvas").click()
        reference = self.driver.execute_script("return window.__crmConsolidateTarget;")
        self.assertEqual(reference["tag"], "canvas")

        studio(400)
        self.assertTrue(select_reference_position(self.driver, reference, lambda browser: True))
        self.assertEqual(self.driver.execute_script(SELECTED_TEXT_SCRIPT), "Example  Name")
        self.driver.execute_script("""
            const overlay = document.createElement('div');
            Object.assign(overlay.style, {position:'fixed', inset:0});
            document.body.append(overlay);
        """)
        self.assertIsNone(self.driver.execute_script(MATCH_REFERENCE, reference))

    def test_sending_one_automation_leaves_other_actions_available_and_blocks_double_clicks(self):
        self.show()
        self.driver.execute_script("queueMode = 'hold';")
        WebDriverWait(self.driver, 5).until(lambda d: d.find_elements(By.ID, "crm-order-manual-process-button"))
        self.driver.find_element(By.ID, "crm-order-manual-process-button").click()
        self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="product_separator"]').click()
        self.driver.find_element(By.ID, "crm-order-manual-process-button").click()
        separator = self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="product_separator"]')
        self.assertFalse(separator.is_enabled())
        self.driver.execute_script("arguments[0].click();", separator)
        self.driver.find_element(By.CSS_SELECTOR, '[data-crm-order-automation="address_validator"]').click()
        self.assertEqual(self.driver.execute_script("return queueCalls.map(call => call.automation);"), ["product_separator", "address_validator"])
        self.assertTrue(self.driver.find_element(By.ID, "crm-order-reachout-button").is_enabled())
        self.driver.execute_script("fixtureQueueResolvers.splice(0).forEach(resolve => resolve());")
        WebDriverWait(self.driver, 5).until(lambda d: separator.is_enabled())
        self.assertEqual(self.driver.execute_script("return queueCalls.length;"), 2)

    def test_hidden_sections_persist_across_orders_and_restore_from_actual_popup(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        ids = ["order-purchase-orders", "order-promos", "order-cartons", "sales-tax-transactions"]
        original = self.driver.execute_script("return structuredClone(resource);")
        for section in ids:
            button = wait.until(lambda d: d.find_element(By.CSS_SELECTOR, f'#{section} .crm-order-section-hide'))
            button.click()
            wait.until(lambda d: not d.find_element(By.ID, section).is_displayed())
        self.assertEqual(self.driver.execute_script("return [resource,fixtureHeaderClicks];"), [original, 0])
        self.driver.refresh()
        self.inject()
        wait.until(lambda d: all(not d.find_element(By.ID, section).is_displayed() for section in ids))
        first = self.driver.current_window_handle
        self.driver.switch_to.new_window("tab")
        try:
            self.driver.get(self.url + "/app#/order/7654321")
            self.inject()
            wait.until(lambda d: all(not d.find_element(By.ID, section).is_displayed() for section in ids))
            self.driver.execute_script("""
              const popup = document.createElement('iframe'); popup.id='popup';
              popup.style='position:fixed;top:0;left:0;width:800px;height:600px;z-index:2147483647;border:0';
              popup.src='/extension/popup.html'; document.body.append(popup);
            """)
            self.driver.switch_to.frame(wait.until(lambda d: d.find_element(By.ID, "popup")))
            wait.until(lambda d: d.find_element(By.ID, "hidden-sections-toggle").is_displayed())
            self.driver.find_element(By.ID, "hidden-sections-toggle").click()
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "#hidden-sections-list li")) == 4)
            self.assertTrue(self.driver.execute_script("return document.getElementById('hidden-sections-toggle').getBoundingClientRect().right < document.querySelector('.toggle').getBoundingClientRect().left;"))
            self.driver.save_screenshot(str(self.artifacts / "hidden-sections-popup.png"))
            self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Promos"]').click()
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "#hidden-sections-list li")) == 3)
            self.driver.switch_to.default_content()
            wait.until(lambda d: d.find_element(By.ID, "order-promos").is_displayed())
            self.driver.switch_to.window(first)
            wait.until(lambda d: d.find_element(By.ID, "order-promos").is_displayed())
            self.assertFalse(self.driver.find_element(By.ID, "order-cartons").is_displayed())
        finally:
            for handle in self.driver.window_handles:
                if handle != first:
                    self.driver.switch_to.window(handle)
                    self.driver.close()
            self.driver.switch_to.window(first)

    def test_hidden_items_are_sorted_by_most_recent_hide_across_orders(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        self.driver.execute_async_script("""
          const done = arguments[arguments.length - 1];
          chrome.storage.local.set({
            'crmOrderHiddenSection:order-purchase-orders': true,
            [CRMOrderSections.customKey('notes', 'Earlier pick')]: {scope: 'notes', label: 'Earlier pick'},
          }).then(done);
        """)
        wait.until(lambda d: not d.find_element(By.ID, "order-purchase-orders").is_displayed())

        def hide_section(section):
            self.driver.find_element(By.CSS_SELECTOR, f'#{section} .crm-order-section-hide').click()
            wait.until(lambda d: not d.find_element(By.ID, section).is_displayed())

        hide_section("order-promos")
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        self.driver.find_element(By.ID, "invoice").click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "#invoice[data-crm-order-picker-hidden]"))
        self.driver.find_element(By.CSS_SELECTOR, ".crm-order-picker-toolbar button").click()
        hide_section("order-cartons")

        self.driver.get(self.url + "/order/7654321")
        self.inject()
        self.open_hidden_sections_popup()

        def hidden_labels():
            return self.driver.execute_script("""
              return [...document.querySelectorAll('#hidden-sections-list li span')].map(label => label.textContent);
            """)

        self.assertEqual(hidden_labels(), ["Carton Tracking", "Invoice", "Promos", "Purchase Orders", "Earlier pick"])

        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Promos"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_element(By.ID, "order-promos").is_displayed())
        self.driver.execute_script("document.getElementById('popup').remove();")
        hide_section("order-promos")
        self.open_hidden_sections_popup()
        self.assertEqual(hidden_labels(), ["Promos", "Carton Tracking", "Invoice", "Purchase Orders", "Earlier pick"])

    def test_repeated_unhide_keeps_the_current_scroll_position(self):
        self.show()
        self.driver.execute_async_script("""
          const done = arguments[arguments.length - 1];
          const rules = Array.from({length: 24}, (_, index) => {
            const label = `Fixture element ${index}`;
            const selector = `:scope > div:nth-child(${index + 100})`;
            const fingerprint = '';
            return [CRMOrderSections.customElementKey(selector, fingerprint), {scope: 'element', selector, fingerprint, label}];
          });
          chrome.storage.local.set(Object.fromEntries(rules)).then(done);
        """)
        self.open_hidden_sections_popup()
        wait = WebDriverWait(self.driver, 5)
        panel = self.driver.find_element(By.ID, "hidden-sections-panel")
        rows = wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '#hidden-sections-list button'))
        labels = [button.get_attribute("aria-label") for button in rows[10:13]]
        scroll_top = self.driver.execute_script("arguments[0].scrollTop = 380; return arguments[0].scrollTop;", panel)
        self.assertGreater(scroll_top, 0)

        actions = ActionChains(self.driver).move_to_element(rows[10])
        for removed, next_label in zip(labels, labels[1:]):
            actions.click().perform()
            wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, f'[aria-label="{removed}"]'))
            self.assertTrue(panel.is_displayed())
            self.assertEqual(panel.get_property("scrollTop"), scroll_top)
            self.assertEqual(self.driver.switch_to.active_element.get_attribute("aria-label"), next_label)

    def test_hide_controls_preserve_native_visibility_and_print_and_follow_route_changes(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        button = wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '#order-promos .crm-order-section-hide'))
        self.driver.execute_script("fixtureStorageFail = true;")
        button.click()
        self.assertTrue(self.driver.find_element(By.ID, "order-promos").is_displayed())
        self.assertIn("Could not save", button.get_attribute("title"))
        self.driver.execute_script("fixtureStorageFail = false;")
        button.click()
        wait.until(lambda d: not d.find_element(By.ID, "order-promos").is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertTrue(self.driver.find_element(By.ID, "order-promos").is_displayed())
        self.assertFalse(button.is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})
        self.driver.execute_script("history.pushState({}, '', '/reports/1234567'); dispatchEvent(new PopStateEvent('popstate'));")
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide"))
        self.assertTrue(self.driver.find_element(By.ID, "order-promos").is_displayed())
        self.driver.execute_script("history.pushState({}, '', '/app#/order/7654321'); dispatchEvent(new PopStateEvent('popstate'));")
        wait.until(lambda d: not d.find_element(By.ID, "order-promos").is_displayed())
        self.driver.execute_script("""
          document.getElementById('order-promos').outerHTML = '<section id="order-promos" class="panel ng-hide"><div class="panel-heading">Promos</div></section>';
          chrome.storage.local.set({'crmOrderHiddenSection:order-promos':false});
        """)
        wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "#order-promos .crm-order-section-hide")) == 1)
        self.assertFalse(self.driver.find_element(By.ID, "order-promos").is_displayed())

    def test_detail_hides_are_individual_and_preserve_native_views_and_edits(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        details = {
            "Event Date": "#fixture-event-date",
            "Stock Checked": "#fixture-stock-checked",
            "Design Tags": ".tab-pane.active .record-design-tags",
            "Art Points": "#order-art-points",
            "Related Design Studio Orders": ".tab-pane.active .relatedOrders",
        }
        for label, selector in details.items():
            self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed(), label)
        self.open_hidden_sections_popup()
        self.driver.find_element(By.XPATH, '//label[normalize-space(.)="Event Date"]/input').click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: not d.find_element(By.ID, "fixture-event-date").is_displayed())
        self.assertEqual(self.driver.execute_script(
            "return getComputedStyle(document.getElementById('fixture-event-date-break')).display;"), "none")
        for label, selector in list(details.items())[1:]:
            self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed(), label)

        self.driver.switch_to.frame(self.driver.find_element(By.ID, "popup"))
        for label in list(details)[1:]:
            self.driver.find_element(By.XPATH, f'//label[normalize-space(.)="{label}"]/input').click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        wait.until(lambda d: all(not d.find_element(By.CSS_SELECTOR, selector).is_displayed() for selector in details.values()))
        self.driver.find_elements(By.CSS_SELECTOR, "#order-design-details .order-form-design-tab a")[-1].click()
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, ".tab-pane.active .quantity").is_displayed())
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, '.tab-pane.active a[href="#design-name"]').text, "Example design 3")
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, details["Design Tags"]).is_displayed())
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, details["Related Design Studio Orders"]).is_displayed())
        for selector in ("#fixture-latest-date", "#order-notes-sales-notes", "#order-notes-art-notes",
                         "#order-notes-production-notes", ".tab-pane.active .order-inventory"):
            self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed(), selector)

        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        for selector in ("#fixture-event-date input", "#fixture-stock-checked select", "#order-art-points select"):
            self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed(), selector)
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, "#fixture-event-date input").get_property("value"), "2026-12-10")
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        self.assertFalse(self.driver.find_element(By.ID, "fixture-event-date").is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        for label, selector in details.items():
            self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed(), label)

    def test_detail_preferences_sync_across_orders_and_failed_saves_keep_the_previous_choice(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        first = self.driver.current_window_handle
        self.driver.switch_to.new_window("tab")
        second = self.driver.current_window_handle
        event_date = '//label[normalize-space(.)="Event Date"]/input'
        try:
            self.driver.get(self.url + "/app#/order/7654321")
            self.inject()
            self.open_hidden_sections_popup().click()
            wait.until(lambda d: d.find_element(By.ID, "hidden-sections-lock").get_attribute("aria-pressed") == "true")
            self.driver.find_element(By.XPATH, event_date).click()
            wait.until(lambda d: d.find_element(By.XPATH, event_date).is_selected())
            self.driver.switch_to.default_content()
            wait.until(lambda d: not d.find_element(By.ID, "fixture-event-date").is_displayed())
            self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide"), [])
            self.driver.switch_to.window(first)
            wait.until(lambda d: not d.find_element(By.ID, "fixture-event-date").is_displayed())
            self.driver.refresh()
            self.inject()
            wait.until(lambda d: not d.find_element(By.ID, "fixture-event-date").is_displayed())
            self.driver.execute_script("fixtureStorageFail = true;")
            self.open_hidden_sections_popup()
            self.assertTrue(self.driver.find_element(By.XPATH, event_date).is_selected())
            self.driver.find_element(By.XPATH, event_date).click()
            wait.until(lambda d: "Could not save visibility for Event Date" in d.find_element(By.ID, "hidden-sections-status").text)
            self.assertTrue(self.driver.find_element(By.XPATH, event_date).is_selected())
            self.driver.switch_to.default_content()
            self.assertFalse(self.driver.find_element(By.ID, "fixture-event-date").is_displayed())
            self.driver.execute_script("fixtureStorageFail = false;")
            self.driver.switch_to.frame(self.driver.find_element(By.ID, "popup"))
            self.driver.find_element(By.XPATH, event_date).click()
            self.driver.switch_to.default_content()
            wait.until(lambda d: d.find_element(By.ID, "fixture-event-date").is_displayed())
            self.driver.switch_to.window(second)
            wait.until(lambda d: d.find_element(By.ID, "fixture-event-date").is_displayed())
        finally:
            self.driver.switch_to.window(second)
            self.driver.close()
            self.driver.switch_to.window(first)

    def test_picker_hides_a_complete_design_line_without_following_its_links(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        name = '.tab-pane.active a[href="#design-name"]'
        preview = '.tab-pane.active a[href="#design-preview"]'
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        wait.until(lambda d: d.find_element(By.CLASS_NAME, "crm-order-picker-toolbar").is_displayed())
        link = self.driver.find_element(By.CSS_SELECTOR, preview)
        ActionChains(self.driver).move_to_element(link).perform()
        self.assertIn("Click to hide Design Name", self.driver.find_element(By.CLASS_NAME, "crm-order-picker-toolbar").text)
        self.assertTrue(self.driver.find_element(By.CLASS_NAME, "crm-order-picker-outline").is_displayed())
        link.click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, name + "[data-crm-order-picker-hidden]"))
        self.assertTrue(link.is_displayed())
        ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
        self.assertEqual(self.driver.find_elements(By.CLASS_NAME, "crm-order-picker-toolbar"), [])
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, preview).is_displayed())
        self.assertTrue(self.driver.current_url.endswith("/order/1234567"))
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, ".tab-pane.active strong").is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, ".tab-pane.active .quantity").is_displayed())
        self.driver.find_elements(By.CSS_SELECTOR, "#order-design-details .order-form-design-tab a")[-1].click()
        wait.until(lambda d: not d.find_element(By.CSS_SELECTOR, name).is_displayed())
        self.driver.refresh()
        self.inject()
        wait.until(lambda d: not d.find_element(By.CSS_SELECTOR, name).is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, name).is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})
        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, name).is_displayed())
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        wait.until(lambda d: not d.find_element(By.CSS_SELECTOR, name).is_displayed())
        self.open_hidden_sections_popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Design Name"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, name).is_displayed())

    def test_picker_previews_and_restores_saved_crm_visibility(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        self.driver.execute_async_script("""
          const done = arguments[arguments.length - 1];
          const selector = ':scope button#invoice';
          const invoice = CRMOrderSections.customElementKey(selector, '');
          const design = CRMOrderSections.customKey('design', 'Design Name');
          document.getElementById('order-promos').classList.add('ng-hide');
          chrome.storage.local.set({
            [invoice]: {scope: 'element', selector, fingerprint: '', label: 'Invoice'},
            [design]: {scope: 'design', label: 'Design Name'},
            'crmOrderHiddenDetail:event-date': true,
            'crmOrderHiddenSection:order-cartons': {hiddenAt: Date.now()},
            'crmOrderHiddenSection:order-promos': true,
          }).then(done);
        """)
        targets = {
            "Invoice": "#invoice",
            "Design Name": '.tab-pane.active a[href="#design-preview"]',
            "Event Date": "#fixture-event-date",
            "Carton Tracking": "#order-cartons",
        }
        wait.until(lambda d: all(not d.find_element(By.CSS_SELECTOR, selector).is_displayed()
                                 for selector in targets.values()))
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        self.assertFalse(self.driver.find_element(By.ID, "order-promos").is_displayed())

        toolbar = wait.until(lambda d: d.find_element(By.CLASS_NAME, "crm-order-picker-toolbar"))
        for label, selector in targets.items():
            node = wait.until(lambda d: d.find_element(By.CSS_SELECTOR, selector + "[data-crm-order-picker-hidden]"))
            self.assertTrue(node.is_displayed(), label)
            self.assertEqual(node.value_of_css_property("outline-color"), "rgba(239, 68, 68, 1)")
            self.assertIn("rgba(239, 68, 68, 0.25)", node.value_of_css_property("background-image"))
            ActionChains(self.driver).move_to_element(node).perform()
            self.assertIn(f"Click to unhide {label}", toolbar.text)
            if label != "Invoice":
                node.click()
                wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, selector + "[data-crm-order-picker-hidden]"))

        toolbar.find_element(By.TAG_NAME, "button").click()
        self.assertFalse(self.driver.find_element(By.ID, "invoice").is_displayed())
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, "[data-crm-order-picker-hidden]"), [])
        self.assertTrue(self.driver.current_url.endswith("/order/1234567"))
        self.driver.refresh()
        self.inject()
        wait.until(lambda d: not d.find_element(By.ID, "invoice").is_displayed())
        for label, selector in list(targets.items())[1:]:
            self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed(), label)

    def show_salesforce_visibility(self):
        # Reuse the fixture's Chrome storage and popup messaging on loopback.
        self.driver.get(self.url + "/lightning/r/Account/001000000000001AAA/view")
        self.driver.execute_script("localStorage.clear(); document.body.innerHTML = arguments[0];",
            (ROOT / "tests/fixtures/salesforce_account_visibility.html").read_text(encoding="utf-8"))
        for name in ("element-picker.css", "salesforce-account-visibility.css"):
            self.driver.execute_script("const style = document.createElement('style'); style.textContent = arguments[0]; document.head.append(style);",
                                       (EXTENSION / name).read_text(encoding="utf-8"))
        self.driver.execute_script("""
          window.fixtureSalesforceActions = 0;
          window.fixtureSalesforceUrl = () => new URL(window.location.pathname + window.location.hash,
            'https://fixture.lightning.force.com');
          chrome.tabs.query = async () => [{ id: 1, url: fixtureSalesforceUrl().href }];
        """)
        self.driver.execute_script("\n".join((EXTENSION / name).read_text(encoding="utf-8")
            for name in ("salesforce-visibility.js", "element-picker.js")))
        self.driver.execute_script("""
          (() => {
            const location = { get href() { return fixtureSalesforceUrl().href; },
              get hostname() { return fixtureSalesforceUrl().hostname; } };
        """ + (EXTENSION / "salesforce-account-visibility.js").read_text(encoding="utf-8") + "})();")

    def test_salesforce_related_lists_hide_as_cards_and_use_a_separate_lock(self):
        self.show_salesforce_visibility()
        wait = WebDriverWait(self.driver, 5)
        for section in ("notes", "opportunities"):
            card = self.driver.find_element(By.ID, f"account-{section}")
            wait.until(lambda _: card.find_element(By.CLASS_NAME, "crm-salesforce-section-hide")).click()
            wait.until(lambda _: not card.is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "utility-notes").is_displayed())
        self.driver.execute_script("document.querySelector('#account-notes a span:last-child').textContent = ' (5)';")
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertTrue(self.driver.find_element(By.ID, "account-notes").is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})

        self.driver.execute_script("localStorage.setItem('fixture-extension:crmOrderHiddenSection:order-totals', 'true');")
        lock = self.open_hidden_sections_popup()
        self.assertEqual(self.driver.find_element(By.ID, "hidden-sections-panel").accessible_name, "Salesforce visibility")
        self.assertFalse(self.driver.find_element(By.ID, "hidden-order-details").is_displayed())
        self.assertEqual({item.text for item in self.driver.find_elements(By.CSS_SELECTOR, "#hidden-sections-list span")},
                         {"Notes", "Opportunities"})
        lock.click()
        wait.until(lambda _: lock.get_attribute("aria-pressed") == "true")
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Notes"]').click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        wait.until(lambda d: d.find_element(By.ID, "account-notes").is_displayed()
                   and not d.find_elements(By.CLASS_NAME, "crm-salesforce-section-hide"))
        self.assertFalse(self.driver.find_element(By.ID, "account-opportunities").is_displayed())
        lock = self.open_hidden_sections_popup()
        lock.click()
        wait.until(lambda _: lock.get_attribute("aria-pressed") == "false")
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "lst-related-list-container .crm-salesforce-section-hide")) == 2)
        self.assertIsNone(self.driver.execute_script("return localStorage.getItem('fixture-extension:crmOrderSectionControlsLocked');"))

    def test_salesforce_picker_hides_fields_without_following_links_and_tracks_account_navigation(self):
        self.show_salesforce_visibility()
        wait = WebDriverWait(self.driver, 5)
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        toolbar = wait.until(lambda d: d.find_element(By.CLASS_NAME, "crm-order-picker-toolbar"))
        self.assertEqual(toolbar.accessible_name, "Salesforce Account element picker")
        for field, target, label in (("account-status", "p.fieldComponent", "Account Status"),
                                     ("account-phone", "a", "Phone"), ("customer-session", "a", "Join Customer Session")):
            block = self.driver.find_element(By.ID, field)
            pick = block.find_element(By.CSS_SELECTOR, target)
            ActionChains(self.driver).move_to_element(pick).perform()
            wait.until(lambda _: f"Click to hide {label}" in toolbar.text)
            pick.click()
            wait.until(lambda _: not block.is_displayed())
        self.assertTrue(self.driver.current_url.endswith("/view"))
        self.assertTrue(self.driver.find_element(By.ID, "account-email").is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "utility-phone").is_displayed())
        self.driver.execute_script("""
          history.pushState({}, '', '/lightning/r/Account/001000000000002AAA/view');
          const layout = document.getElementById('account');
          const next = layout.cloneNode(true);
          next.querySelectorAll('[data-crm-salesforce-hidden]').forEach(node => node.removeAttribute('data-crm-salesforce-hidden'));
          next.querySelectorAll('.crm-salesforce-section-hide').forEach(node => node.remove());
          next.querySelector('#account-status .fieldComponent').textContent = 'Inactive';
          layout.replaceWith(next);
        """)
        wait.until(lambda d: not d.find_elements(By.CLASS_NAME, "crm-order-picker-toolbar")
                   and not d.find_element(By.ID, "account-status").is_displayed())
        self.open_hidden_sections_popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Phone"]').click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        wait.until(lambda d: d.find_element(By.ID, "account-phone").is_displayed())
        self.driver.execute_script("history.pushState({}, '', '/lightning/r/Contact/003000000000001AAA/view');")
        wait.until(lambda d: d.find_element(By.ID, "account-status").is_displayed()
                   and not d.find_elements(By.CLASS_NAME, "crm-salesforce-section-hide"))

    def test_salesforce_sidebar_cards_hide_and_restore_independently(self):
        self.show_salesforce_visibility()
        wait = WebDriverWait(self.driver, 5)
        activity = self.driver.find_element(By.ID, "activity-panel")
        messages = self.driver.find_element(By.ID, "messages-panel")
        chatter = activity.find_element(By.CSS_SELECTOR, '[data-tab-value="collaborateTab"]')
        draft = messages.find_element(By.TAG_NAME, "textarea")
        chatter.click()
        draft.send_keys("Fixture draft")
        hide_activity = wait.until(lambda _: activity.find_element(By.CLASS_NAME, "crm-salesforce-section-hide"))
        self.assertTrue(self.driver.execute_script("return !arguments[0].closest('[role=tablist]');", hide_activity))
        hide_activity.click()
        wait.until(lambda _: not activity.is_displayed())
        self.assertTrue(messages.is_displayed())
        messages.find_element(By.CLASS_NAME, "crm-salesforce-section-hide").click()
        wait.until(lambda _: not messages.is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "tax-switch").is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "account-notes").is_displayed())
        self.open_hidden_sections_popup()
        for label in ("Activity / Chatter / Settings", "Messages"):
            self.driver.find_element(By.CSS_SELECTOR, f'[aria-label="Unhide {label}"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda _: activity.is_displayed() and messages.is_displayed())
        self.assertEqual(chatter.get_attribute("aria-selected"), "true")
        self.assertEqual(draft.get_attribute("value"), "Fixture draft")

    def test_salesforce_picker_hides_sidebar_switches_and_actions_without_activating_them(self):
        self.show_salesforce_visibility()
        wait = WebDriverWait(self.driver, 5)
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        toolbar = wait.until(lambda d: d.find_element(By.CLASS_NAME, "crm-order-picker-toolbar"))
        tax = self.driver.find_element(By.ID, "tax-switch")
        checkbox = tax.find_element(By.TAG_NAME, "input")
        checkbox.send_keys(Keys.SPACE)
        wait.until(lambda _: not tax.is_displayed())
        self.assertTrue(checkbox.is_selected())
        for selector, control, label in (
            ("#brand-switch", "button", "Inside Brand Tag"),
            ("#sync-account", "button", "Sync Account From CRM2"),
            ("#log-a-call", 'button[aria-label^="More"]', "Log a Call"),
            (".insights-toggle", "label", "Only show activities with insights"),
        ):
            item = self.driver.find_element(By.CSS_SELECTOR, selector)
            target = item.find_element(By.CSS_SELECTOR, control)
            ActionChains(self.driver).move_to_element(target).perform()
            wait.until(lambda _: f"Click to hide {label}" in toolbar.text)
            target.click()
            wait.until(lambda _: not item.is_displayed())
        toolbar.find_element(By.TAG_NAME, "button").click()
        self.assertEqual(self.driver.execute_script("return fixtureSalesforceActions;"), 0)
        self.assertTrue(self.driver.find_element(By.ID, "activity-panel").is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, '[data-target-selection-name="NewTaskTab"]').is_displayed())
        self.open_hidden_sections_popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Tax Exempt Status"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda _: tax.is_displayed())
        self.assertFalse(self.driver.find_element(By.ID, "brand-switch").is_displayed())

    def test_list_picker_persists_list_elements_and_restores_them_from_the_popup(self):
        def mount_report():
            self.driver.execute_script("""
              document.body.insertAdjacentHTML('afterbegin', `
                <div class="middle-pane">
                  <button id="show-images" onclick="fixtureHeaderClicks++">Show Images &amp; Sizes</button>
                  <table id="report-table"><tbody><tr class="selectable" data-id="1234567">
                    <td><a href="/order/1234567">1234567</a></td><td>1</td>
                  </tr></tbody></table>
                </div>`);
              const script = document.createElement('script');
              script.textContent = arguments[0];
              document.head.append(script);
            """, (EXTENSION / "rush-list-highlight.js").read_text(encoding="utf-8"))

        self.show("/app#/report/967")
        mount_report()
        wait = WebDriverWait(self.driver, 5)
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        toolbar = wait.until(lambda d: d.find_element(By.CLASS_NAME, "crm-order-picker-toolbar"))
        self.assertEqual(toolbar.accessible_name, "CRM list element picker")
        button = self.driver.find_element(By.ID, "show-images")
        button.click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "#show-images[data-crm-order-picker-hidden]"))
        self.assertEqual(self.driver.execute_script("return fixtureHeaderClicks;"), 0)

        quantity = self.driver.find_element(By.CSS_SELECTOR, "#report-table td:last-child")
        quantity.click()
        marked_quantity = "#report-table td:last-child[data-crm-order-picker-hidden]"
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, marked_quantity))
        self.driver.execute_script("document.querySelector('#report-table tr').dataset.id = '7654321';")
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, marked_quantity))

        button.click()
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, "#show-images[data-crm-order-picker-hidden]"))
        self.assertEqual(self.driver.execute_script("return fixtureHeaderClicks;"), 0)
        button.click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "#show-images[data-crm-order-picker-hidden]"))

        self.driver.execute_script("location.hash = '#/order/1234567';")
        wait.until(lambda d: not d.find_elements(By.CLASS_NAME, "crm-order-picker-toolbar") and button.is_displayed())
        self.driver.execute_script("location.hash = '#/report/967';")
        wait.until(lambda _: not button.is_displayed())
        self.driver.refresh()
        self.inject()
        mount_report()
        wait.until(lambda d: not d.find_element(By.ID, "show-images").is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertTrue(self.driver.find_element(By.ID, "show-images").is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})

        self.open_hidden_sections_popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Show images (CRM list)"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_element(By.ID, "show-images").is_displayed())

    def test_embedded_picker_can_stop_with_escape_or_the_popup_toggle(self):
        self.show("/app#/reports/orders")
        wait = WebDriverWait(self.driver, 5)
        self.driver.execute_script("""
          const frame = document.createElement('iframe');
          frame.id = 'embedded-order';
          frame.src = '/app#/order/7654321';
          frame.style = 'position:absolute; top:0; left:0; width:100%; height:100%; background:white;';
          document.body.append(frame);
        """)
        self.driver.switch_to.frame(self.driver.find_element(By.ID, "embedded-order"))
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, ".tab-pane.active .quantity").is_displayed())
        self.inject()
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        self.assertEqual(self.driver.find_elements(By.CLASS_NAME, "crm-order-picker-toolbar"), [])
        self.driver.switch_to.frame(self.driver.find_element(By.ID, "embedded-order"))
        wait.until(lambda d: d.find_element(By.CLASS_NAME, "crm-order-picker-toolbar").is_displayed())
        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        self.assertFalse(self.driver.execute_script("return orderScope.editMode;"))
        ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
        self.assertEqual(self.driver.find_elements(By.CLASS_NAME, "crm-order-picker-toolbar"), [])
        quantity = ".tab-pane.active .quantity"
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, quantity).is_displayed())
        self.open_hidden_sections_popup()
        picker = self.driver.find_element(By.ID, "pick-order-element")
        self.assertEqual(picker.get_attribute("aria-pressed"), "false")
        picker.click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        self.driver.switch_to.frame(self.driver.find_element(By.ID, "embedded-order"))
        self.driver.find_element(By.CSS_SELECTOR, quantity).click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, quantity + "[data-crm-order-picker-hidden]"))
        self.open_hidden_sections_popup()
        picker = self.driver.find_element(By.ID, "pick-order-element")
        wait.until(lambda d: picker.get_attribute("aria-pressed") == "true")
        picker.click()
        wait.until(lambda d: picker.get_attribute("aria-pressed") == "false")
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        self.driver.switch_to.frame(self.driver.find_element(By.ID, "embedded-order"))
        self.assertEqual(self.driver.find_elements(By.CLASS_NAME, "crm-order-picker-toolbar"), [])
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, quantity).is_displayed())
        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        self.assertTrue(self.driver.execute_script("return orderScope.editMode;"))
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, quantity).is_displayed())
        self.driver.switch_to.default_content()

    def test_design_buttons_can_be_picked_and_restored_independently(self):
        self.show("/order/1234567?design-buttons=1")
        wait = WebDriverWait(self.driver, 5)
        production_art = '.tab-pane.active a[href^="/production-art/"]'
        upload = ".tab-pane.active .btn-file-input"
        download = '.tab-pane.active a[href*="/downloadNames/"]'
        controls = {"Production Art (Testing)": production_art, "Upload Names and Numbers": upload}
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        for label, selector in controls.items():
            element = self.driver.find_element(By.CSS_SELECTOR, selector)
            ActionChains(self.driver).move_to_element(element).perform()
            self.assertIn(f"Click to hide {label}", self.driver.find_element(By.CLASS_NAME, "crm-order-picker-toolbar").text)
            element.click()
            wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, selector + "[data-crm-order-picker-hidden]"))
            self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, download).is_displayed())
        self.driver.find_element(By.CSS_SELECTOR, ".crm-order-picker-toolbar button").click()
        self.assertEqual(self.driver.find_elements(By.CLASS_NAME, "crm-order-picker-toolbar"), [])
        self.assertTrue(all(not self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed() for selector in controls.values()))
        self.assertEqual(self.driver.execute_script("return fixtureDesignActionClicks;"), [])
        self.assertEqual(self.driver.execute_script("""
          return [...document.querySelectorAll('.tab-pane.active .col-md-3 > br')].map(node => getComputedStyle(node).display);
        """), ["none"] * 6)
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertTrue(all(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed() for selector in controls.values()))
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})
        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        self.assertTrue(all(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed() for selector in controls.values()))
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        self.driver.find_elements(By.CSS_SELECTOR, "#order-design-details .order-form-design-tab a")[-1].click()
        self.assertTrue(all(not self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed() for selector in controls.values()))

        self.open_hidden_sections_popup()
        art_checkbox = self.driver.find_element(By.XPATH, '//label[normalize-space(.)="Production Art (Testing)"]/input')
        self.assertTrue(art_checkbox.is_selected())
        art_checkbox.click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, production_art).is_displayed())
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, upload).is_displayed())
        self.driver.switch_to.frame(self.driver.find_element(By.ID, "popup"))
        upload_checkbox = self.driver.find_element(By.XPATH, '//label[normalize-space(.)="Upload Names and Numbers"]/input')
        self.assertTrue(upload_checkbox.is_selected())
        upload_checkbox.click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, upload).is_displayed())

    def test_picker_reaches_header_and_side_panels_and_reuses_matching_elements(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        controls = {
            "Invoice": "#invoice",
            "Add account in contact panel": '#contact-panel button[ng-click="addAccount()"]',
            "Panel body in order cartons": "#order-cartons .panel-body",
        }
        self.driver.execute_script("""
          window.fixtureNativeClicks = 0;
          document.querySelector('#invoice').onclick = () => fixtureNativeClicks++;
          document.querySelector('#contact-panel button[ng-click]').onclick = () => fixtureNativeClicks++;
        """)
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        for label, selector in controls.items():
            element = self.driver.find_element(By.CSS_SELECTOR, selector)
            ActionChains(self.driver).move_to_element(element).perform()
            self.assertIn(f"Click to hide {label}", self.driver.find_element(By.CLASS_NAME, "crm-order-picker-toolbar").text)
            element.click()
            wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, selector + "[data-crm-order-picker-hidden]"))
        self.assertEqual(self.driver.execute_script("return fixtureNativeClicks;"), 0)
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "#order-cartons .panel-heading").is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").is_displayed())

        self.driver.get(self.url + "/app#/order/7654321")
        self.inject()
        wait.until(lambda d: all(not d.find_element(By.CSS_SELECTOR, selector).is_displayed() for selector in controls.values()))
        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        self.assertTrue(all(self.driver.find_element(By.CSS_SELECTOR, selector).is_displayed() for selector in controls.values()))
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        self.open_hidden_sections_popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Invoice"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_element(By.ID, "invoice").is_displayed())
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, "#order-cartons .panel-body").is_displayed())

    def test_picker_does_not_apply_a_positional_pick_to_a_different_button(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        first = "#order-promos .panel-body button:first-of-type"
        second = "#order-promos .panel-body button:nth-of-type(2)"
        self.driver.execute_script("""
          document.querySelector('#order-promos .panel-body').insertAdjacentHTML('beforeend',
            '<button type="button">Remove promotions</button>');
        """)
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        self.driver.find_element(By.CSS_SELECTOR, second).click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, second + "[data-crm-order-picker-hidden]"))
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, first).is_displayed())
        self.driver.execute_script("""
          document.querySelector('#order-promos .panel-body button:nth-of-type(2)').textContent = 'Show available promotions';
        """)
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, second + "[data-crm-order-picker-hidden]"))
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, second).text, "Show available promotions")

    def test_edit_order_picker_hides_fields_and_controls_only_while_editing(self):
        self.show("/order/1234567?edit")
        wait = WebDriverWait(self.driver, 5)
        event_date = "#fixture-event-date"
        control = '#contact-panel button[ng-click="addAccount()"]'
        self.driver.execute_script("""
          window.fixtureNativeClicks = 0;
          document.querySelector('#contact-panel button').onclick = () => fixtureNativeClicks++;
        """)
        self.open_hidden_sections_popup()
        self.driver.find_element(By.ID, "pick-order-element").click()
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        wait.until(lambda d: d.find_element(By.CLASS_NAME, "crm-order-picker-toolbar").is_displayed())
        self.driver.find_element(By.CSS_SELECTOR, event_date + " strong").click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, event_date + "[data-crm-order-picker-hidden]"))
        self.driver.find_element(By.CSS_SELECTOR, control).click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, control + "[data-crm-order-picker-hidden]"))
        self.driver.find_element(By.CSS_SELECTOR, control).click()
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, control + "[data-crm-order-picker-hidden]"))
        self.driver.find_element(By.CSS_SELECTOR, control).click()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, control + "[data-crm-order-picker-hidden]"))
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        self.assertTrue(self.driver.execute_script("return orderScope.editMode && fixtureNativeClicks === 0;"))
        ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, event_date).is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, control).is_displayed())
        self.driver.find_element(By.CSS_SELECTOR, ".edit-btn").click()
        wait.until(lambda d: not d.find_element(By.CSS_SELECTOR, event_date).is_displayed())
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, control).is_displayed())
        self.open_hidden_sections_popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Event Date (Edit Order)"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, event_date).is_displayed())
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, control).is_displayed())

    def test_associations_hide_by_title_and_persist_across_counts_and_orders(self):
        self.show("/order/1234567?associations=1")
        wait = WebDriverWait(self.driver, 5)
        panel = self.driver.find_element(By.CSS_SELECTOR, "[data-fixture-associations]")
        original = self.driver.execute_script("return structuredClone(resource);")
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '[data-fixture-associations] .crm-order-section-hide')).click()
        wait.until(lambda d: not panel.is_displayed())
        self.driver.execute_script("fixtureAssociationCount = 3; renderFixture();")
        self.assertFalse(panel.is_displayed())
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, "[data-fixture-associations] .crm-order-section-hide")), 1)
        lock = self.open_hidden_sections_popup()
        self.assertIn("Associations", self.driver.find_element(By.ID, "hidden-sections-list").text)
        lock.click()
        wait.until(lambda d: lock.get_attribute("aria-pressed") == "true" and lock.is_enabled())
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Associations"]').click()
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, "#hidden-sections-list li"))
        self.driver.switch_to.default_content()
        wait.until(lambda d: panel.is_displayed())
        self.assertTrue(panel.find_element(By.CLASS_NAME, "panel-body").is_displayed())
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, "[data-fixture-associations] .crm-order-section-hide"), [])
        lock = self.open_hidden_sections_popup()
        lock.click()
        wait.until(lambda d: lock.get_attribute("aria-pressed") == "false" and lock.is_enabled())
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').remove();")
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '[data-fixture-associations] .crm-order-section-hide')).click()
        wait.until(lambda d: not panel.is_displayed())
        self.assertEqual(self.driver.execute_script("return [fixtureHeaderClicks,fixtureAssociationLinkClicks,queueCalls,nativeCalls];"), [0, 0, [], []])
        self.assertEqual(self.driver.execute_script("return resource;"), original)
        self.driver.get(self.url + "/order/7654321?associations=1")
        self.inject()
        panel = self.driver.find_element(By.CSS_SELECTOR, "[data-fixture-associations]")
        wait.until(lambda d: not panel.is_displayed())
        self.open_hidden_sections_popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Associations"]').click()
        self.driver.switch_to.default_content()
        wait.until(lambda d: panel.is_displayed())
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, "[data-fixture-associations] .crm-order-section-hide")), 1)

    def test_vendor_purchase_order_uses_hide_unhide_and_lock_without_native_actions(self):
        self.show()
        self.assertEqual(self.driver.find_elements(By.ID, "order-vendor-po-panel"), [])
        self.driver.execute_script("fixtureSubcontractor = true; renderFixture();")
        wait = WebDriverWait(self.driver, 5)
        panel = self.driver.find_element(By.ID, "order-vendor-po-panel")
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '#order-vendor-po-panel .crm-order-section-hide')).click()
        wait.until(lambda d: not panel.is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "order-purchase-orders").is_displayed())
        self.assertEqual(self.driver.execute_script("return [fixtureHeaderClicks,fixtureVendorPOCalls,queueCalls,nativeCalls];"), [0, 0, [], []])
        self.driver.execute_script("fixtureSubcontractor = false; renderFixture();")
        self.assertEqual(self.driver.find_elements(By.ID, "order-vendor-po-panel"), [])
        lock = self.open_hidden_sections_popup()
        self.assertIn("Vendor Purchase Order", self.driver.find_element(By.ID, "hidden-sections-list").text)
        lock.click()
        wait.until(lambda d: lock.get_attribute("aria-pressed") == "true" and lock.is_enabled())
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Vendor Purchase Order"]').click()
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, "#hidden-sections-list li"))
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.find_elements(By.ID, "order-vendor-po-panel"), [])
        self.driver.execute_script("fixtureSubcontractor = true; renderFixture();")
        self.assertTrue(self.driver.find_element(By.ID, "order-vendor-po-panel").is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "#order-vendor-po-panel .panel-body").is_displayed())
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, "#order-vendor-po-panel .crm-order-section-hide"), [])
        lock = self.open_hidden_sections_popup()
        lock.click()
        wait.until(lambda d: lock.get_attribute("aria-pressed") == "false" and lock.is_enabled())
        self.driver.switch_to.default_content()
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "#order-vendor-po-panel .crm-order-section-hide"))
        self.assertEqual(self.driver.execute_script("return [fixtureHeaderClicks,fixtureVendorPOCalls,queueCalls,nativeCalls];"), [0, 0, [], []])
        self.driver.execute_script("document.getElementById('popup').remove(); orderScope.editModeOn();")
        self.assertEqual(self.driver.find_elements(By.ID, "order-vendor-po-panel"), [])
        self.driver.execute_script("orderScope.saveOrder();")
        wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, "#order-vendor-po-panel .crm-order-section-hide"))

    def test_section_hide_lock_persists_across_orders_and_keeps_unhide_available(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        original = self.driver.execute_script("return structuredClone(resource);")
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '#order-purchase-orders .crm-order-section-hide')).click()
        wait.until(lambda d: not d.find_element(By.ID, "order-purchase-orders").is_displayed())
        lock = self.open_hidden_sections_popup()
        self.assertEqual(lock.get_attribute("aria-pressed"), "false")
        picker = self.driver.find_element(By.ID, "pick-order-element")
        self.assertEqual(picker.accessible_name, "Pick an element")
        self.assertTrue(picker.find_element(By.TAG_NAME, "svg").is_displayed())
        self.assertTrue(self.driver.execute_script("""
          const picker = arguments[0].getBoundingClientRect();
          const lock = document.getElementById('hidden-sections-lock').getBoundingClientRect();
          const title = document.querySelector('.hidden-sections-heading h2').getBoundingClientRect();
          const panel = document.getElementById('hidden-sections-panel').getBoundingClientRect();
          return picker.left > title.right && picker.right < lock.left && picker.top === lock.top
            && lock.right < panel.right && lock.top < title.bottom;
        """, picker))
        lock.click()
        wait.until(lambda d: lock.get_attribute("aria-pressed") == "true" and lock.is_enabled())
        self.driver.save_screenshot(str(self.artifacts / "hidden-sections-locked.png"))
        self.driver.switch_to.default_content()
        wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide, .crm-order-hideable-heading"))
        self.assertFalse(self.driver.find_element(By.ID, "order-purchase-orders").is_displayed())
        self.assertEqual(self.driver.execute_script("return resource;"), original)
        self.driver.refresh()
        self.inject()
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide"), [])
        first = self.driver.current_window_handle
        self.driver.switch_to.new_window("tab")
        try:
            self.driver.get(self.url + "/app#/order/7654321")
            self.inject()
            self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide"), [])
            self.assertFalse(self.driver.find_element(By.ID, "order-purchase-orders").is_displayed())
            lock = self.open_hidden_sections_popup()
            self.assertEqual(lock.get_attribute("aria-pressed"), "true")
            self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Unhide Purchase Orders"]').click()
            wait.until(lambda d: not d.find_elements(By.CSS_SELECTOR, "#hidden-sections-list li"))
            self.assertEqual(lock.get_attribute("aria-pressed"), "true")
            self.driver.switch_to.default_content()
            wait.until(lambda d: d.find_element(By.ID, "order-purchase-orders").is_displayed())
            self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide"), [])
            self.driver.execute_script("document.getElementById('order-promos').outerHTML='<section id=order-promos class=panel><div class=panel-heading>Promos</div></section>';")
            self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, "#order-promos .crm-order-section-hide"), [])
            second = self.driver.current_window_handle
            self.driver.switch_to.window(first)
            wait.until(lambda d: d.find_element(By.ID, "order-purchase-orders").is_displayed())
            self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide"), [])
            lock = self.open_hidden_sections_popup()
            self.assertEqual(lock.get_attribute("aria-pressed"), "true")
            lock.click()
            wait.until(lambda d: lock.get_attribute("aria-pressed") == "false" and lock.is_enabled())
            self.driver.switch_to.default_content()
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide")) == 5)
            self.driver.switch_to.window(second)
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide")) == 5)
            self.driver.refresh()
            self.inject()
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide")) == 5)
        finally:
            for handle in self.driver.window_handles:
                if handle != first:
                    self.driver.switch_to.window(handle)
                    self.driver.close()
            self.driver.switch_to.window(first)

    def test_section_hide_lock_save_failures_keep_previous_lock_state_and_buttons(self):
        self.show()
        wait = WebDriverWait(self.driver, 5)
        wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide")) == 5)
        lock = self.open_hidden_sections_popup()
        for initially_locked in (False, True):
            with self.subTest(locked=initially_locked):
                self.driver.switch_to.default_content()
                self.driver.execute_script("fixtureStorageFail = true;")
                self.driver.switch_to.frame(self.driver.find_element(By.ID, "popup"))
                lock.click()
                wait.until(lambda d: "Could not save the section lock" in d.find_element(By.ID, "hidden-sections-status").text)
                self.assertEqual(lock.get_attribute("aria-pressed"), str(initially_locked).lower())
                self.assertTrue(lock.is_enabled())
                self.driver.switch_to.default_content()
                self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".crm-order-section-hide")), 0 if initially_locked else 5)
                self.assertEqual(self.driver.execute_script("return [queueCalls,nativeCalls];"), [[], []])
                self.driver.execute_script("fixtureStorageFail = false;")
                self.driver.switch_to.frame(self.driver.find_element(By.ID, "popup"))
                if not initially_locked:
                    lock.click()
                    wait.until(lambda d: lock.get_attribute("aria-pressed") == "true" and lock.is_enabled())
        self.driver.switch_to.default_content()

    def test_preview_preserves_approval_vendor_transfer_and_deleted_design_restrictions(self):
        self.show()
        self.edit()
        for expression in ("resource.features.approved = true", "orderScope.transfersOnly = true",
                           "fixtureVendor = true", "resource.designs[1].crudAction = 'd'", "orderScope.user = null"):
            self.driver.execute_script(expression + "; document.body.classList.toggle('changed');")
            WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-edit-design-previews"))
            self.driver.execute_script("resource.features.approved = false; orderScope.transfersOnly = false; fixtureVendor = false; delete resource.designs[1].crudAction; orderScope.user = {isAny: role => fixtureVendor && role === 'vendor'}; document.body.classList.toggle('changed');")
            WebDriverWait(self.driver, 5).until(lambda d: d.find_elements(By.ID, "crm-edit-design-previews"))
        self.driver.execute_script("fixtureVendor = true; resource.features.releasedToVendor = 1;")
        self.assertTrue(self.driver.find_element(By.ID, "crm-edit-design-previews").is_displayed())

    def test_previews_load_directly_in_edit_mode_and_stay_visible_in_all_tabs(self):
        self.show("/order/1234567?edit=1")
        WebDriverWait(self.driver, 5).until(lambda d: d.find_elements(By.ID, "crm-edit-design-previews"))
        self.driver.find_element(By.ID, "crm-all-tabs-header").click()
        self.assertTrue(self.driver.find_element(By.ID, "crm-edit-design-previews").is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "crm-all-tabs-panel").is_displayed())
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, ".crm-edit-previews-caption").text, "Highlighted tab 2")
        self.assertEqual(self.driver.execute_script("return [orderScope.activeDesignIndex, resource.designs.length];"), [1, 3])

    def test_order_all_submits_all_native_requests_in_one_click_without_automation(self):
        self.show()
        vendor = self.driver.find_element(By.CSS_SELECTOR, '.tab-pane.active tr[ng-repeat="provider in providers"] > :first-child')
        self.assertEqual(vendor.tag_name, "th")
        self.assertEqual(vendor.text, "Sanmar / S&S Activewear")
        button = self.wait_for_button()
        self.assertIn("tabs 2, 3", button.get_attribute("title"))
        self.assertEqual(self.driver.execute_script("return document.querySelector('#main-header-design-tabs .btn-group').lastElementChild.id;"), "crm-order-all-header")
        self.assertEqual(self.driver.execute_script("return document.querySelector('#order-design-details .nav-tabs').lastElementChild.id;"), "crm-order-all-detail")
        self.assertEqual(self.driver.execute_script("return resource.designs.length;"), 3)
        self.driver.save_screenshot(str(self.artifacts / "order-all-available.png"))
        button.click()
        WebDriverWait(self.driver, 5).until(lambda d: d.execute_script("return nativeCalls.length;") == 2)
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), ["101", "102"])
        self.assertEqual(self.driver.execute_script("return queueCalls;"), [])
        self.assertTrue(button.get_property("disabled"))
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "#crm-order-all-detail button").get_property("disabled"))
        self.assertEqual(self.driver.execute_script("return [nativeGoodsClicks, orderScope.activeDesignIndex];"), [0, 1])
        self.driver.execute_script("renderFixture();")
        self.assertTrue(self.wait_for_button().get_property("disabled"))
        self.assertEqual(self.driver.execute_script("return nativeCalls.length;"), 2)
        self.driver.execute_script("pendingNative.get('101').resolve({succeeded:true,supplier:'Sanmar'});")
        WebDriverWait(self.driver, 5).until(lambda d: "1/2" in d.find_element(By.ID, "crm-order-all-result").text)
        self.assertEqual(self.driver.execute_script("return nativeReloads;"), 0)
        self.driver.execute_script("pendingNative.get('102').resolve({succeeded:true,supplier:'Sanmar'});")
        WebDriverWait(self.driver, 5).until(lambda d: d.execute_script("return nativeReloads;") == 1)
        self.assertIn("confirmed stock ordered on tabs 2, 3", self.driver.find_element(By.ID, "crm-order-all-result").text)
        self.driver.refresh()
        self.inject(automation=False)
        self.assertEqual(self.driver.find_elements(By.ID, "crm-order-all-header"), [])
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), ["101", "102"])

    def test_order_all_accepts_older_vendor_data_cells_and_excludes_manual_order(self):
        self.show()
        self.driver.execute_script("fixtureVendorCellTag = 'td'; renderFixture();")
        button = self.wait_for_button()
        self.assertIn("tabs 2, 3", button.get_attribute("title"))
        vendor = self.driver.find_element(By.CSS_SELECTOR, '.tab-pane.active tr[ng-repeat="provider in providers"] > :first-child')
        self.assertEqual(vendor.tag_name, "td")
        self.driver.execute_script("fixtureStock.disabled = [true,true,true]; renderFixture();")
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-order-all-header"))
        # Manual Order remains enabled; it must not qualify as automatic stock.
        manual = self.driver.find_elements(By.CSS_SELECTOR, '.tab-pane.active tr[ng-repeat="provider in providers"]')[-1]
        self.assertTrue(manual.find_element(By.CSS_SELECTOR, "button").is_enabled())

    def test_order_all_hides_when_no_eligible_stock_and_returns_for_new_stock(self):
        self.show()
        self.wait_for_button()
        self.driver.execute_script("fixtureStock.ordered = [true,true,true]; renderFixture();")
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-order-all-header"))
        self.driver.execute_script("resource.stockStatus = 'Ordered'; fixtureStock.ordered[0] = false; renderFixture();")
        self.assertIn("tabs 1", self.wait_for_button().get_attribute("title"))
        self.driver.execute_script("fixtureStock.disabled[0] = true; renderFixture();")
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-order-all-header"))
        self.driver.execute_script("fixtureStock.disabled[0] = false; fixtureStock.hidden[0] = true; renderFixture();")
        self.assertEqual(self.driver.find_elements(By.ID, "crm-order-all-header"), [])

    def test_order_all_is_absent_in_edit_mode_and_on_non_order_routes(self):
        self.show()
        self.wait_for_button()
        self.edit()
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-order-all-header"))
        for route in ("/report/967", "/order/short", "/app#/reports/orders"):
            self.show(route)
            self.assertEqual(self.driver.find_elements(By.ID, "crm-order-all-header"), [])
            self.driver.execute_script("orderScope.editModeOn();")
            self.assertEqual(self.driver.find_elements(By.ID, "crm-edit-design-previews"), [])
        self.show("/app#/order/1234567")
        self.wait_for_button()
        self.edit()

    def test_refresh_keeps_unconfirmed_error_and_allows_manual_retry_without_auto_submission(self):
        self.show()
        self.wait_for_button().click()
        WebDriverWait(self.driver, 5).until(lambda d: d.execute_script("return nativeCalls.length;") == 2)
        self.assertTrue(self.wait_for_button().get_property("disabled"))
        self.driver.execute_script("document.querySelector('#crm-order-all-header').remove(); renderFixture();")
        self.assertTrue(self.wait_for_button().get_property("disabled"))
        self.assertEqual(self.driver.execute_script("return nativeCalls.length;"), 2)
        self.driver.refresh()
        self.inject(automation=False)
        self.assertFalse(self.wait_for_button().get_property("disabled"))
        self.assertIn("page changed before CRM confirmed", self.driver.find_element(By.ID, "crm-order-all-result").text)
        self.assertEqual(self.driver.execute_script("return nativeCalls.length;"), 2)
        self.wait_for_button().click()
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), ["101", "102", "101", "102"])

    def test_native_failure_has_bold_tab_and_manual_retry_skips_confirmed_stock(self):
        self.show()
        self.wait_for_button().click()
        self.driver.execute_script("pendingNative.get('101').resolve({succeeded:true,supplier:'Sanmar'}); pendingNative.get('102').resolve({succeeded:false,errors:['Not enough stock']});")
        WebDriverWait(self.driver, 5).until(lambda d: "Not enough stock" in d.find_element(By.ID, "crm-order-all-result").text)
        result = self.driver.find_element(By.ID, "crm-order-all-result")
        self.assertEqual(result.find_element(By.CSS_SELECTOR, "strong").text, "Tab 3:")
        self.assertNotIn("Check the stock on the listed tabs before ordering again.", result.text)
        self.assertFalse(self.wait_for_button().get_property("disabled"))
        self.assertIn("tabs 3", self.wait_for_button().get_attribute("title"))
        self.assertEqual(self.driver.execute_script("return [nativeCalls.length, queueCalls.length, nativeReloads];"), [2, 0, 0])
        self.driver.save_screenshot(str(self.artifacts / "order-all-retry.png"))
        self.wait_for_button().click()
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), ["101", "102", "102"])
        self.assertTrue(self.wait_for_button().get_property("disabled"))
        self.driver.execute_script("pendingNative.get('102').resolve({succeeded:true,supplier:'Sanmar'});")
        WebDriverWait(self.driver, 5).until(lambda d: d.execute_script("return nativeReloads;") == 1)

    def test_each_failed_tab_has_its_own_line_and_error_text_is_escaped(self):
        self.show()
        self.wait_for_button().click()
        self.driver.execute_script("pendingNative.get('101').resolve({succeeded:false,errors:['Not enough stock']}); pendingNative.get('102').resolve({succeeded:false,errors:['<img src=x onerror=alert(1)>']});")
        WebDriverWait(self.driver, 5).until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "#crm-order-all-result .crm-order-all-error")) == 2)
        rows = self.driver.find_elements(By.CSS_SELECTOR, "#crm-order-all-result .crm-order-all-error")
        self.assertEqual([row.find_element(By.CSS_SELECTOR, "strong").text for row in rows], ["Tab 2:", "Tab 3:"])
        self.assertIn("<img src=x onerror=alert(1)>", rows[1].text)
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, "#crm-order-all-result img"), [])
        self.assertFalse(self.wait_for_button().get_property("disabled"))
        self.wait_for_button().click()
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), ["101", "102", "101", "102"])

    def test_rejected_native_requests_can_be_retried_manually(self):
        self.show()
        self.wait_for_button().click()
        self.driver.execute_script("pendingNative.get('101').reject(new Error('Lost response')); pendingNative.get('102').reject(new Error('Lost response'));")
        WebDriverWait(self.driver, 5).until(lambda d: not self.wait_for_button().get_property("disabled"))
        self.assertIn("No confirmed CRM response.", self.driver.find_element(By.ID, "crm-order-all-result").text)
        self.assertEqual(self.driver.execute_script("return nativeCalls.length;"), 2)
        self.wait_for_button().click()
        self.assertEqual(self.driver.execute_script("return nativeCalls.length;"), 4)

    def test_native_order_all_works_with_no_automation_content_script(self):
        self.driver.get("about:blank")
        self.driver.get(self.url + "/order/1234567")
        self.driver.execute_script("sessionStorage.clear(); fixtureResetStock(); delete window.chrome;")
        self.inject(automation=False)
        self.wait_for_button().click()
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), ["101", "102"])
        self.assertEqual(self.driver.execute_script("return typeof queueManualOrderAutomation;"), "undefined")

    def test_native_locked_flag_is_respected_even_before_dom_disabled_updates(self):
        self.show()
        self.wait_for_button()
        self.driver.execute_script("resource.featureFlags.stockOrderingLocked = true; document.body.classList.toggle('locked');")
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-order-all-header"))
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), [])

    def test_native_ordering_waits_for_other_inventory_loading_or_requests(self):
        self.show()
        self.wait_for_button()
        self.driver.execute_script("inventoryScopes[0].placingOrder = true; renderFixture();")
        WebDriverWait(self.driver, 5).until(lambda d: self.wait_for_button().get_property("disabled"))
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), [])
        self.driver.execute_script("inventoryScopes[0].placingOrder = false; renderFixture();")
        WebDriverWait(self.driver, 5).until(lambda d: not self.wait_for_button().get_property("disabled"))

    def test_confirmed_stock_cannot_repeat_but_new_quantities_can_be_ordered(self):
        self.show()
        self.driver.execute_script("nativeMode = 'success';")
        self.wait_for_button().click()
        WebDriverWait(self.driver, 5).until(lambda d: d.execute_script("return nativeReloads;") == 1)
        self.driver.refresh()
        self.inject(automation=False)
        self.driver.execute_script("fixtureStock.ordered[1] = false; resource.designs[1].designItems[0].pricePerPiece = '90.00'; renderFixture();")
        self.assertEqual(self.driver.find_elements(By.ID, "crm-order-all-header"), [])
        self.driver.execute_script("resource.designs[1].designItems[0].quantity = 2; renderFixture();")
        WebDriverWait(self.driver, 5).until(lambda d: not self.wait_for_button().get_property("disabled"))
        self.wait_for_button().click()
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), ["101", "102", "101"])
        self.assertEqual(self.driver.execute_script("return queueCalls;"), [])

    def test_native_targets_cannot_escape_the_current_order_or_provider(self):
        self.show()
        self.driver.execute_script("""
            inventoryScopes[1].order = () => ({getResource: () => ({id:'7654321'})});
            inventoryScopes[2].providers[0].id = 210;
            renderFixture();
        """)
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_elements(By.ID, "crm-order-all-header"))
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), [])

    def test_an_already_submitted_older_automation_cannot_be_duplicated(self):
        self.show()
        self.wait_for_button()
        self.driver.execute_script("sessionStorage.setItem('crm-order-process-active:1234567','1'); document.body.classList.toggle('previous-task');")
        WebDriverWait(self.driver, 5).until(lambda d: self.wait_for_button().get_property("disabled"))
        self.assertIn("earlier automation", self.wait_for_button().get_attribute("title"))
        self.assertEqual(self.driver.execute_script("return nativeCalls;"), [])

    def test_preview_layout_dark_mode_and_print(self):
        self.show()
        self.edit()
        for dark in (False, True):
            self.driver.execute_script("document.documentElement.classList.toggle('crm-order-dark-mode', arguments[0]);", dark)
            self.driver.save_screenshot(str(self.artifacts / ("preview-dark.png" if dark else "preview-light.png")))
            self.assertTrue(self.driver.execute_script("return document.documentElement.scrollWidth <= innerWidth;"))
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertFalse(self.driver.find_element(By.ID, "crm-edit-design-previews").is_displayed())
        self.assertNotEqual(self.driver.execute_script("return getComputedStyle(document.getElementById('main-content')).display;"), "contents")
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})
        self.driver.find_element(By.CSS_SELECTOR, ".save-btn").click()
        self.wait_for_button()
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertFalse(self.driver.find_element(By.ID, "crm-order-all-header").is_displayed())
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})


if __name__ == "__main__":
    unittest.main()
