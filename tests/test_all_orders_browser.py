"""Native Angular editing and popup replay; all URLs stay on loopback."""

import http.server
import os
import sys
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from unittest import mock

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import Select, WebDriverWait

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "crm-order-dark-mode-extension"


class AllOrdersBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver_path = os.environ.get("CHROMEDRIVER")
        if not driver_path:
            candidates = list((ROOT / ".wdm/drivers/chromedriver").glob("**/chromedriver.exe"))
            if candidates:
                driver_path = str(max(candidates, key=lambda path: tuple(
                    int(number) for number in next(part for part in path.parts if part.count(".") == 3).split(".")
                )))
        angular = ROOT / "runtime/debug/all_tabs_stock_vendor/angular.js"
        if not driver_path or not angular.is_file():
            raise unittest.SkipTest("Local ChromeDriver and the ignored Angular fixture asset are required.")

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                route = urlsplit(self.path).path
                mime = "text/html; charset=utf-8"
                if route.startswith("/extension/"):
                    name = route.rsplit("/", 1)[-1]
                    path = EXTENSION / name
                    data = path.read_bytes()
                    mime = "text/css" if name.endswith(".css") else "application/javascript" if name.endswith((".js", ".mjs")) else mime
                    if name == "popup.html":
                        data = data.replace(b"<script src=\"popup.js\">", b"<script>window.chrome=parent.fixtureApiFor(window);</script><script src=\"popup.js\">")
                elif route == "/vendor/angular.js":
                    data = angular.read_bytes()
                    mime = "application/javascript"
                elif route == "/harness":
                    data = (ROOT / "tests/fixtures/all_orders_popup_harness.html").read_bytes()
                elif route == "/framed":
                    data = b'<iframe id="crm" src="/app#/order/1000002" style="width:100%;height:1000px"></iframe>'
                else:
                    data = (ROOT / "tests/fixtures/all_orders_crm.html").read_bytes()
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
        cls.artifacts = ROOT / "runtime/debug/all_orders_tests"
        cls.artifacts.mkdir(parents=True, exist_ok=True)
        cls.profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=cls.artifacts)
        cls.addClassCleanup(cls.profile.cleanup)
        options = webdriver.ChromeOptions()
        for arg in ("--headless=new", "--disable-background-networking", "--disable-gpu", "--no-sandbox", "--window-size=1100,900"):
            options.add_argument(arg)
        options.add_argument(f"--user-data-dir={cls.profile.name}")
        cls.driver = webdriver.Chrome(service=Service(driver_path), options=options)
        cls.driver.set_script_timeout(40)
        cls.addClassCleanup(cls.driver.quit)

    def setUp(self):
        self.driver.switch_to.default_content()
        self.driver.set_window_size(1100, 900)
        self.driver.get(self.url + "/order/1000001")
        self.driver.execute_script("localStorage.clear(); sessionStorage.clear();")
        self.driver.refresh()
        self.wait = WebDriverWait(self.driver, 12)
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))

    def execute(self, op, *, settle=True, **extra):
        command = {"op": op, "orderId": "1000001", "batchId": "browser-batch", **extra}
        result = self.driver.execute_async_script("const done=arguments[arguments.length-1]; CRMAllOrdersPage.execute(arguments[0]).then(done);", command)
        if settle and op in ("apply", "save") and result.get("pending"):
            def settled(_):
                status = self.execute(f"{op}-status", orderId=command["orderId"])
                return status if not status.get("pending") else False

            return self.wait.until(settled)
        return result

    def draft(self):
        return {"changes": {"front": {"location": "Front-Left Chest"}}, "additions": [],
                "notes": {"sales": "New shared Sales Note", "production": "New shared Production Note", "art": "New shared Art Note"}}

    def test_push_back_extension_saves_both_native_dates_and_sales_note(self):
        sys.path.insert(0, str(ROOT / "workers"))
        self.addCleanup(sys.path.remove, str(ROOT / "workers"))
        import crm_shipping_bypasser as worker

        order_id = "1000001"
        original_production = date(2026, 11, 29)
        original_due = date(2026, 11, 30)
        note = "Pushed back due date to get stock\nOriginal due date: 11/30/2026"

        def read_order(driver, _order_id):
            due, production = driver.execute_script("""
                return [fixtureResource.fulfillmentDate, fixtureResource.scheduledPrintDate];
            """)
            return {"due_date": worker._parse_crm_date(due), "production_date": worker._parse_crm_date(production),
                    "absolute_latest_date": "", "order_type": "inhouse"}

        def reload_order(driver, _order_id):
            driver.refresh()
            return self.wait.until(lambda page: page.execute_script("return !!window.fixtureScope;"))

        for production_day, due_day in ((2, 3), (3, 4)):
            with self.subTest(production_day=production_day):
                self.setUp()
                production, due = date(2026, 12, production_day), date(2026, 12, due_day)
                products = self.driver.execute_script("return fixtureResource.designs.map(d => d.designItems);")
                with mock.patch.object(worker, "_extract_order_data", side_effect=read_order), \
                     mock.patch.object(worker, "_crm_order_has_free_shipping", return_value=True), \
                     mock.patch.object(worker, "_reload_crm_order_for_production_verify", side_effect=reload_order), \
                     mock.patch.object(worker, "_acknowledge_crm_production_date_warning", return_value=False):
                    self.assertEqual(worker._change_crm_production_date(
                        self.driver, order_id, production, expected_due_date=original_due,
                        due_date_extension=(due, note, original_production),
                    ), production)
                self.assertEqual(read_order(self.driver, order_id)["due_date"], due)
                self.assertEqual(self.driver.execute_script("return fixtureResource.salesNotes;"),
                                 "Keep original Sales Note\n" + note)
                self.assertEqual(self.driver.execute_script("return fixtureResource.designs.map(d => d.designItems);"), products)

    def test_push_back_stops_before_save_when_crm_rejects_production_date(self):
        sys.path.insert(0, str(ROOT / "workers"))
        self.addCleanup(sys.path.remove, str(ROOT / "workers"))
        import crm_shipping_bypasser as worker

        for fixture, target, message in (
            ("fixtureScope.current_date = new Date(2026, 11, 2)", date(2026, 12, 1), "outside the CRM calendar range"),
            ("window.fixtureRejectDate = true", date(2026, 11, 30), "production date input was not set"),
        ):
            with self.subTest(message=message):
                self.setUp()
                self.driver.execute_script(fixture)
                with mock.patch.object(worker, "_acknowledge_crm_production_date_warning", return_value=False):
                    with self.assertRaisesRegex(RuntimeError, message):
                        worker._change_crm_production_date(self.driver, "1000001", target)
                self.assertEqual(self.driver.execute_script("return fixtureSaveCount;"), 0)
                self.assertEqual(self.driver.execute_script("return fixtureResource.fulfillmentDate;"), "2026-11-30")

    def test_native_single_tab_save_reload_preserves_history_artwork_sizes_and_prices(self):
        before = self.driver.execute_script("return structuredClone(fixtureResource);")
        self.assertTrue(self.execute("begin")["success"])
        applied = self.execute("apply", draft=self.draft())
        self.assertTrue(applied["success"], applied)
        self.assertEqual(self.driver.execute_script("return fixtureSaveCount;"), 0)
        for kind in ("sales", "production", "art"):
            self.assertEqual(self.driver.execute_script("return fixtureResource[arguments[0]+'Notes'];", kind), before[kind + "Notes"])
        self.assertTrue(self.execute("save")["success"])
        self.driver.refresh()
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
        self.assertTrue(self.execute("verify", expected=applied["expected"])["success"])
        after = self.driver.execute_script("return fixtureResource;")
        self.assertEqual(after["designs"][0]["designItems"], before["designs"][0]["designItems"])
        area = after["designs"][0]["printAreas"][0]
        self.assertEqual(area["description"], "Front-Left Chest")
        for name in ("notes", "designFiles", "width", "height"):
            self.assertEqual(area[name], before["designs"][0]["printAreas"][0][name])
        for kind in ("sales", "production", "art"):
            self.assertEqual(after[kind + "Notes"], before[kind + "Notes"] + "\n" + self.draft()["notes"][kind])

    def test_reapplying_a_batch_cannot_append_a_second_copy_of_any_note(self):
        self.execute("begin")
        self.assertTrue(self.execute("apply", draft=self.draft())["success"])
        again = self.execute("apply", draft=self.draft())
        self.assertFalse(again["success"])
        self.assertEqual(self.driver.execute_script("return fixtureResource.addSalesNotes;"), "New shared Sales Note")

    def test_save_reports_the_native_crm_error_and_preserves_the_editor(self):
        self.assertTrue(self.execute("begin")["success"])
        self.assertTrue(self.execute("apply", draft=self.draft())["success"])
        message = "The order is missing a required shipping method."
        self.driver.execute_script("window.fixtureSaveError = arguments[0];", message)
        result = self.execute("save")
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], message)
        self.assertEqual(self.driver.execute_script("return [fixtureSaveCount, fixtureScope.editMode];"), [1, True])
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, ".modal").is_displayed())

    def test_missing_native_art_input_blocks_all_changes_before_mutation(self):
        self.execute("begin")
        self.driver.execute_script("fixtureScope.$apply(()=>fixtureScope.disableArt=true);")
        response = self.execute("apply", draft=self.draft())
        self.assertFalse(response["success"])
        self.assertIn("native Add Art Note", response["message"])
        self.assertEqual(self.driver.execute_script("return fixtureChangeCount;"), 0)
        self.assertEqual(self.driver.execute_script("return fixtureResource.addSalesNotes;"), "")

    def test_changed_native_drafts_are_preserved_and_block_apply(self):
        self.execute("begin")
        self.driver.execute_script("fixtureScope.$apply(()=>fixtureResource.addProductionNotes='Manually entered note');")
        response = self.execute("apply", draft=self.draft())
        self.assertFalse(response["success"])
        self.assertIn("changed", response["message"])
        self.assertEqual(self.driver.execute_script("return fixtureResource.addProductionNotes;"), "Manually entered note")

    def test_native_helper_failure_rolls_back_without_touching_saved_notes(self):
        self.execute("begin")
        self.driver.execute_script("window.fixtureFailHelper=true;")
        result = self.execute("apply", draft=self.draft())
        self.assertFalse(result["success"])
        self.assertEqual(self.driver.execute_script("return fixtureResource.designs[0].printAreas[0].description;"), "Front")
        self.assertEqual(self.driver.execute_script("return fixtureResource.addSalesNotes;"), "")

    def test_save_success_without_persisted_notes_is_reported_for_review(self):
        self.execute("begin")
        applied = self.execute("apply", draft=self.draft())
        self.driver.execute_script("window.fixtureDropNotes=true;")
        self.execute("save")
        self.driver.refresh()
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
        response = self.execute("verify", expected=applied["expected"])
        self.assertFalse(response["success"])
        self.assertIn("notes could not be verified", response["message"])

    def test_due_change_reselects_the_original_production_date_through_crm(self):
        self.assertTrue(self.execute("begin")["success"])
        draft = self.draft() | {"dates": {"due": "2026-12-03"}}
        applied = self.execute("apply", draft=draft)
        self.assertTrue(applied["success"], applied)
        self.assertEqual(applied["expected"]["dates"], {"due": "2026-12-03", "production": "2026-11-29"})
        self.assertEqual(self.driver.execute_script("return fixtureDateChanges;"), ["due", "production"])
        self.assertTrue(self.execute("save")["success"])
        self.driver.refresh()
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
        self.assertTrue(self.execute("verify", expected=applied["expected"])["success"])

    def test_production_on_or_after_due_date_fails_before_native_changes(self):
        self.assertTrue(self.execute("begin")["success"])
        for date in ("2026-11-30", "2026-12-01"):
            with self.subTest(date=date):
                response = self.execute("apply", draft=self.draft() | {"dates": {"production": date}})
                self.assertFalse(response["success"], response)
                self.assertIn(f"Order #1000001 has Due Date 2026-11-30. Move its Due Date after {date}", response["message"])
                self.assertEqual(self.driver.execute_script("return [fixtureChangeCount, fixtureDateChanges];"), [0, []])

    def test_due_change_keeps_unset_production_blank(self):
        self.driver.execute_script("fixtureScope.$apply(() => fixtureResource.scheduledPrintDate = '0000-00-00');")
        self.assertTrue(self.execute("begin")["success"])
        applied = self.execute("apply", draft=self.draft() | {"dates": {"due": "2026-12-03"}})
        self.assertTrue(applied["success"], applied)
        self.assertEqual(applied["expected"]["dates"], {"due": "2026-12-03", "production": ""})
        self.assertEqual(self.driver.execute_script("return fixtureDateChanges;"), ["due"])
        self.assertTrue(self.execute("save")["success"])

    def test_production_date_can_fill_an_omitted_value_with_valid_due_date(self):
        self.driver.execute_script("""
          fixtureScope.$apply(() => {
            delete fixtureResource.scheduledPrintDate;
            fixtureResource.fulfillmentDate = '2026-12-02';
          });
        """)
        prepared = self.execute("begin")
        self.assertTrue(prepared["success"], prepared)
        self.assertEqual(prepared["snapshot"]["dates"]["production"], "")
        applied = self.execute("apply", draft=self.draft() | {"dates": {"production": "2026-12-01"}})
        self.assertTrue(applied["success"], applied)
        self.assertEqual(self.driver.execute_script("return fixtureDateChanges;"), ["production"])
        self.assertTrue(self.execute("save")["success"])
        self.driver.refresh()
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
        self.assertTrue(self.execute("verify", expected=applied["expected"])["success"])

    def test_production_date_uses_its_native_binding_when_the_calendar_is_elsewhere(self):
        self.assertTrue(self.execute("begin")["success"])
        self.driver.execute_script("""
          const input = document.querySelector('[custom-class-datepicker-popup]');
          document.body.append(input.nextElementSibling);
          input.readOnly = true;
          input.disabled = true;
        """)
        draft = self.draft() | {"dates": {"due": "2026-12-01", "production": "2026-11-30"}}
        preview = self.execute("preview", draft=draft)
        self.assertFalse(preview["success"], preview)
        self.assertIn("Production Date field is missing, disabled, or ambiguous", preview["message"])
        self.assertEqual(self.driver.execute_script("return fixtureDateChanges;"), [])
        self.driver.execute_script("document.querySelector('[custom-class-datepicker-popup]').disabled = false;")
        applied = self.execute("apply", draft=draft)
        self.assertTrue(applied["success"], applied)
        self.assertEqual(self.driver.execute_script("return fixtureDateChanges;"), ["due", "production"])
        self.assertTrue(self.execute("save")["success"])
        self.driver.refresh()
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
        self.assertTrue(self.execute("verify", expected=applied["expected"])["success"])

    def test_date_cutoff_does_not_discard_other_requested_edits(self):
        self.assertTrue(self.execute("begin")["success"])
        draft = self.draft() | {"dates": {"due": "2026-11-30", "production": "2026-11-28"}}
        applied = self.execute("apply", draft=draft)
        self.assertTrue(applied["success"], applied)
        self.assertEqual(applied["expected"]["dates"], {"due": "2026-11-30", "production": "2026-11-29"})
        self.assertEqual(self.driver.execute_script("return fixtureDateChanges;"), [])
        self.assertTrue(self.execute("save")["success"])
        self.assertIn("New shared Sales Note", self.driver.execute_script("return fixtureResource.salesNotes;"))

    def test_save_flags_a_date_that_crm_reverts(self):
        self.assertTrue(self.execute("begin")["success"])
        applied = self.execute("apply", draft=self.draft() | {"dates": {"due": "2026-12-02", "production": "2026-11-30"}})
        self.assertTrue(applied["success"], applied)
        self.driver.execute_script("window.fixtureDropDate=true;")
        result = self.execute("save")
        self.assertFalse(result["success"], result)
        self.assertIn("Production Date should be 2026-11-30", result["message"])
        self.driver.refresh()
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
        self.assertFalse(self.execute("verify", expected=applied["expected"])["success"])

    def test_rejected_production_date_restores_the_native_input_and_other_drafts(self):
        self.driver.execute_script("fixtureScope.$apply(() => fixtureResource.fulfillmentDate = '2026-12-02');")
        self.assertTrue(self.execute("begin")["success"])
        self.driver.execute_script("window.fixtureRejectDate=true;")
        result = self.execute("apply", draft=self.draft() | {"dates": {"production": "2026-11-30"}})
        self.assertFalse(result["success"], result)
        self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, "[custom-class-datepicker-popup]").get_attribute("value"), "2026-11-29")
        self.assertEqual(self.driver.execute_script("return [fixtureResource.scheduledPrintDate, fixtureResource.addSalesNotes, fixtureResource.designs[0].printAreas[0].description];"),
                         ["2026-11-29", "", "Front"])

    def test_shipping_status_preserves_manual_edits_and_blocks_saving_if_a_draft_changed(self):
        self.assertTrue(self.execute("begin")["success"])
        self.driver.execute_script("window.fixtureHoldShipping = true;")
        result = self.execute("apply", settle=False, draft=self.draft() | {"dates": {"due": "2026-12-03"}})
        self.assertTrue(result["pending"])
        self.driver.execute_script("""
          fixtureFinishShipping();
          fixtureScope.$apply(() => fixtureResource.addSalesNotes = 'Manual note');
        """)
        status = self.execute("apply-status")
        self.assertFalse(status["success"], status)
        self.assertIn("changed while CRM was checking shipping", status["message"])
        self.assertFalse(self.execute("save")["success"])
        self.assertEqual(self.driver.execute_script("return [fixtureResource.addSalesNotes, fixtureSaveCount];"), ["Manual note", 0])

    def test_cancel_chooses_no_on_the_exact_native_warning_and_preserves_saved_notes(self):
        prepared = self.execute("begin")
        self.assertTrue(self.execute("apply", draft=self.draft())["success"])
        self.driver.execute_script("window.fixtureDelayedDiscard=true;")
        canceled = self.execute("cancel")
        self.assertTrue(canceled["success"], canceled)
        self.assertTrue(self.execute("verify", expected=prepared["original"])["success"])
        self.assertEqual(self.driver.execute_script("return [fixtureDiscardNoCount,fixtureDiscardYesCount,fixtureSaveCount];"), [1, 0, 0])

    def test_cancel_does_not_answer_unrelated_or_ambiguous_dialogs(self):
        for flag in ("fixtureOtherWarning", "fixtureAmbiguousDiscard", "fixtureDisableDiscard"):
            with self.subTest(flag=flag):
                self.driver.refresh()
                self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
                self.execute("begin")
                self.execute("apply", draft=self.draft())
                self.driver.execute_script("window[arguments[0]]=true;", flag)
                canceled = self.execute("cancel")
                self.assertFalse(canceled["success"], canceled)
                self.assertEqual(self.driver.execute_script("return [fixtureDiscardNoCount,fixtureDiscardYesCount,fixtureSaveCount];"), [0, 0, 0])
                self.assertTrue(self.driver.find_elements(By.CSS_SELECTOR, ".modal"))

    def test_embedded_order_uses_every_active_internal_tab_and_preserves_back(self):
        self.driver.get(self.url + "/framed")
        self.driver.switch_to.frame("crm")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureScope;"))
        self.assertTrue(self.execute("begin", orderId="1000002")["success"])
        applied = self.execute("apply", orderId="1000002", draft=self.draft())
        self.assertTrue(applied["success"], applied)
        self.assertEqual(self.driver.execute_script("return fixtureResource.designs.map(d=>d.printAreas.map(a=>a.description));"),
                         [["Front-Left Chest"], ["Front-Left Chest", "Back"]])

    def popup(self):
        self.driver.switch_to.default_content()
        self.driver.switch_to.frame("popup")
        self.wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".order-row")) == 2)

    def click_wait(self, button_id, text):
        self.driver.find_element(By.ID, button_id).click()
        self.wait.until(lambda d: text in d.find_element(By.ID, "orders-status").text)

    def quick_action(self, button_id):
        toggle = self.driver.find_element(By.ID, "orders-quick-toggle")
        self.wait.until(lambda d: toggle.is_enabled())
        toggle.click()
        self.driver.find_element(By.ID, button_id).click()

    def test_popup_push_back_saves_only_eligible_dates_and_unchecks_due_date_conflicts(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        original_designs = self.driver.execute_script("""
          const eligible = document.getElementById('tab-2').contentWindow;
          eligible.fixtureResource.fulfillmentDate = '2026-12-03';
          return JSON.parse(eligible.angular.toJson(eligible.fixtureResource.designs));
        """)
        self.popup()
        edit = self.driver.find_element(By.ID, "orders-edit")
        deselect = self.driver.find_element(By.ID, "orders-deselect-errors")
        quick_edits = self.driver.find_element(By.ID, "orders-quick-toggle")
        push_back = self.driver.find_element(By.ID, "orders-push-back")
        expand = self.driver.find_element(By.ID, "orders-expand")
        sort = self.driver.find_element(By.ID, "orders-sort")
        self.assertEqual(edit.text, "Edit Selected")
        self.assertEqual(deselect.text, "Deselect Errors")
        self.assertFalse(deselect.is_enabled())
        self.assertGreater(deselect.rect["x"], edit.rect["x"] + edit.rect["width"])
        self.assertGreater(quick_edits.rect["x"], deselect.rect["x"] + deselect.rect["width"])
        self.assertGreater(sort.rect["x"], expand.rect["x"] + expand.rect["width"])
        self.assertEqual(quick_edits.rect["width"], quick_edits.rect["height"])
        self.assertFalse(push_back.is_displayed())
        quick_edits.click()
        self.assertEqual(quick_edits.get_attribute("aria-expanded"), "true")
        push_back.send_keys(Keys.ESCAPE)
        self.assertFalse(push_back.is_displayed())
        self.assertEqual(self.driver.switch_to.active_element, quick_edits)
        quick_edits.click()
        self.click_wait("orders-push-back", "1 order was unchecked for review")
        self.wait.until(lambda d: "Production Date saved as 2026-12-02" in d.find_element(By.ID, "orders-list").text)
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000001"]').is_selected())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').is_selected())
        self.assertIn("Due Date 2026-11-30", self.driver.find_element(By.CSS_SELECTOR, ".order-row.error").text)

        self.driver.switch_to.default_content()
        saved, results = self.driver.execute_script("""
          const saved = JSON.parse(localStorage.getItem('offline-all-orders:1000002'),
            (key, value) => key.startsWith('$$') ? undefined : value);
          return [saved, [1, 2, 3].map(id => {
            const win = document.getElementById('tab-'+id).contentWindow;
            return [win.fixtureDateChanges, win.fixtureSaveCount, win.fixtureScope.editMode, win.fixtureStockCalls];
          })];
        """)
        self.assertEqual((saved["fulfillmentDate"], saved["scheduledPrintDate"]), ("2026-12-03", "2026-12-02"))
        self.assertEqual(saved["salesNotes"], "Keep original Sales Note")
        self.assertEqual(saved["designs"], original_designs)
        self.assertEqual(results, [[[], 0, False, []], [["production"], 1, False, []], [[], 0, False, []]])

    def test_popup_rescan_recovers_missing_frame_and_preserves_native_edits(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.wait.until(lambda d: "2 of 2 orders included" in d.find_element(By.ID, "orders-count").text)
        self.driver.switch_to.default_content()
        self.driver.execute_script("""
          for (const id of [1, 2]) document.getElementById('tab-'+id).contentWindow.CRMAllOrdersPage = null;
          const reload = fixtureApi.tabs.reload;
          let reloads = 0;
          fixtureApi.tabs.reload = async id => {
            await reload(id);
            if (id === 1 && ++reloads === 1) document.getElementById('tab-1').contentWindow.CRMAllOrdersPage = null;
          };
          const edited = document.getElementById('tab-2').contentWindow;
          edited.fixtureScope.$apply(() => {
            edited.fixtureScope.editModeOn();
            edited.fixtureResource.addSalesNotes = 'Keep manual draft';
          });
        """)
        self.popup()
        self.driver.find_element(By.ID, "orders-scan").click()
        WebDriverWait(self.driver, 25).until(lambda d: "1 of 2 orders included" in d.find_element(By.ID, "orders-count").text)
        self.assertIn("Check for unsaved edits", self.driver.find_element(By.CSS_SELECTOR, ".order-row.error").text)
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          return [fixtureTabs.find(tab => tab.id === 1).doc, fixtureTabs.find(tab => tab.id === 2).doc,
            document.getElementById('tab-2').contentWindow.fixtureResource.addSalesNotes];
        """), ["doc-1-reload-reload", "doc-2", "Keep manual draft"])

    def test_popup_starts_production_changes_together_and_waits_for_each_shipping_check(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("""
          for (const id of [1, 2]) document.getElementById('tab-'+id).contentWindow.fixtureHoldShipping = true;
        """)
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        for kind, date in (("due", "2026-12-04"), ("production", "2026-12-03")):
            self.driver.find_element(By.ID, "orders-date-" + kind).click()
            self.driver.find_element(By.CSS_SELECTOR, f'[data-calendar-key="{date}"]').click()
        self.driver.find_element(By.ID, "orders-apply").click()

        self.driver.switch_to.default_content()
        self.wait.until(lambda d: d.execute_script("""
          return [1, 2].every(id => {
            const order = document.getElementById('tab-'+id).contentWindow;
            return order.fixtureResource.scheduledPrintDate === '2026-12-03' && order.fixtureScope.selectingShipping;
          });
        """))
        self.driver.execute_script("document.getElementById('tab-1').contentWindow.fixtureFinishShipping();")
        self.wait.until(lambda d: d.execute_script("""
          const state = fixtureController.states.get(11);
          return state.busy && state.orders[0].status === 'applied' && state.orders[1].status === 'applying';
        """))
        self.popup()
        self.assertFalse(self.driver.find_element(By.ID, "orders-save").is_enabled())
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('tab-2').contentWindow.fixtureFinishShipping();")
        self.popup()
        self.wait.until(lambda d: d.find_element(By.ID, "orders-save").is_enabled())
        self.click_wait("orders-save", "completed native Save Order")

    def test_popup_rechecks_a_late_shipping_check_without_reapplying_the_date_or_note(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("""
          document.getElementById('tab-2').contentWindow.fixtureHoldShipping = true;
          const realNow = Date.now;
          const wait = fixtureController.sleep;
          let offset = 0;
          Date.now = () => realNow() + offset;
          fixtureController.sleep = async ms => {
            await wait(ms);
            offset = 120000;
          };
        """)
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-date-due").click()
        self.driver.find_element(By.CSS_SELECTOR, '[data-calendar-key="2026-12-04"]').click()
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Shared date note")
        self.click_wait("orders-apply", "shipping checks are still pending")
        self.assertFalse(self.driver.find_element(By.ID, "orders-save").is_enabled())
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".order-row.apply-pending")), 1)
        self.driver.find_element(By.ID, "orders-recheck").click()
        self.wait.until(lambda d: d.find_element(By.ID, "orders-recheck").is_enabled())
        self.assertFalse(self.driver.find_element(By.ID, "orders-save").is_enabled())

        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('tab-2').contentWindow.fixtureFinishShipping();")
        self.popup()
        self.click_wait("orders-recheck", "Changes are applied")
        self.assertFalse(self.driver.find_element(By.ID, "orders-recheck").is_displayed())
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          return [1, 2].map(id => {
            const tab = document.getElementById('tab-' + id).contentWindow;
            return [tab.fixtureDateChanges, tab.fixtureResource.addSalesNotes, tab.fixtureSaveCount];
          });
        """), [[["due", "production"], "Shared date note", 0]] * 2)
        self.popup()
        self.click_wait("orders-save", "completed native Save Order")

    def test_popup_outlines_today_in_both_calendars_using_the_local_date(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.execute_cdp_cmd("Emulation.setTimezoneOverride", {"timezoneId": "America/New_York"})
        self.addCleanup(self.driver.execute_cdp_cmd, "Emulation.setTimezoneOverride", {"timezoneId": ""})
        self.driver.execute_script("""
          // This instant is still November 30 in the browser's time zone.
          window.Date = class extends Date {
            constructor(...args) { super(...(args.length ? args : ['2026-12-01T04:30:00Z'])); }
          };
        """)

        for kind in ("due", "production"):
            self.driver.find_element(By.ID, "orders-date-" + kind).click()
            marked = self.driver.find_elements(By.CSS_SELECTOR, '[aria-current="date"]')
            self.assertEqual([day.get_attribute("data-calendar-key") for day in marked], ["2026-11-30"])
            today, = marked
            self.assertIn("Today", today.get_attribute("title"))
            legend = self.driver.find_element(By.CSS_SELECTOR, ".calendar-legend .calendar-today")
            self.assertEqual(legend.text, "Today")
            current = self.driver.find_element(By.CSS_SELECTOR, ".calendar-days .current-date:not(.calendar-today)")
            ordinary = self.driver.find_element(By.CSS_SELECTOR, ".calendar-days button:not(.current-date, .calendar-today)")
            for other in (current, ordinary):
                self.assertNotEqual(today.value_of_css_property("border-top-color"), other.value_of_css_property("border-top-color"))
            if kind == "due":
                self.assertIn("Current on #1000001", today.get_attribute("aria-label"))
                self.assertEqual(today.value_of_css_property("background-color"), current.value_of_css_property("background-color"))
                self.driver.save_screenshot(str(self.artifacts / "popup-calendar-today.png"))
                next_month = '[aria-label="Next month"]'
                self.driver.find_element(By.CSS_SELECTOR, next_month).click()
                self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, '[aria-current="date"]').get_attribute("data-calendar-key"), "2026-11-30")
                self.driver.find_element(By.CSS_SELECTOR, next_month).click()
                self.assertFalse(self.driver.find_elements(By.CSS_SELECTOR, '[aria-current="date"]'))

    def test_popup_highlights_mixed_dates_and_saves_new_dates_only_in_its_window(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")

        def day(date):
            return self.driver.find_element(By.CSS_SELECTOR, f'[data-calendar-key="{date}"]')

        self.driver.find_element(By.ID, "orders-date-due").click()
        for date, order in (("2026-11-30", "#1000001"), ("2026-12-02", "#1000002")):
            self.assertIn("current-date", day(date).get_attribute("class"))
            self.assertIn(order, day(date).get_attribute("aria-label"))
            self.assertTrue(day(date).is_enabled())
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Next month"]').click()
        self.driver.save_screenshot(str(self.artifacts / "popup-calendar-dates.png"))
        day("2026-12-04").click()
        due = self.driver.find_element(By.ID, "orders-date-due")
        production = self.driver.find_element(By.ID, "orders-date-production")
        calendar = self.driver.find_element(By.ID, "orders-date-calendar")
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".order-dates button")), 2)
        self.assertIn("new-date", due.get_attribute("class"))
        due.click()
        self.assertNotIn("new-date", due.get_attribute("class"))
        self.assertFalse(calendar.is_displayed())
        self.assertFalse(self.driver.find_element(By.ID, "orders-apply").is_enabled())
        due.click()
        self.assertTrue(calendar.is_displayed())
        day("2026-12-04").click()
        production.click()
        for date in ("2026-11-29", "2026-12-01"):
            self.assertIn("current-date", day(date).get_attribute("class"))
        day("2026-12-03").click()
        self.assertIn("new-date", production.get_attribute("class"))
        production.click()
        self.assertNotIn("new-date", production.get_attribute("class"))
        self.assertIn("new-date", due.get_attribute("class"))
        self.assertFalse(calendar.is_displayed())
        production.click()
        self.assertTrue(calendar.is_displayed())
        day("2026-12-03").click()

        self.driver.switch_to.default_content()
        self.wait.until(lambda d: d.execute_script("return fixtureController.states.get(11)?.draft.dates.production === '2026-12-03';"))
        self.driver.execute_script("""
          document.getElementById('tab-1').contentWindow.fixtureDateWarning = 'ground';
          document.getElementById('tab-2').contentWindow.fixtureDateWarning = true;
          fixtureApi.tabs.reload = async () => { throw Error('Save All must not refresh any order'); };
          reopenPopup();
        """)
        self.popup()
        for kind in ("due", "production"):
            self.assertIn("Minimum", self.driver.find_element(By.ID, "orders-date-" + kind).text)
        self.click_wait("orders-apply", "Changes are applied")
        self.click_wait("orders-save", "Review the listed CRM dialogs")
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          return [1, 2].map(id => {
            const win = document.getElementById('tab-'+id).contentWindow;
            return [win.fixtureSaveCount, win.fixtureWarningOKCount || 0, Boolean(win.document.querySelector('.modal'))];
          });
        """), [[0, 1, False], [0, 0, True]])
        self.driver.execute_script("document.getElementById('tab-2').contentDocument.querySelector('.modal').remove();")
        self.popup()
        self.click_wait("orders-save", "completed native Save Order")
        self.click_wait("orders-verify", "Current order pages checked")
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          return [1, 2, 3].map(id => {
            const win = document.getElementById('tab-'+id).contentWindow;
            return [win.fixtureResource.fulfillmentDate, win.fixtureResource.scheduledPrintDate, win.fixtureSaveCount];
          });
        """), [["2026-12-04", "2026-12-03", 1], ["2026-12-04", "2026-12-03", 1], ["2026-12-02", "2026-12-01", 0]])

    def test_popup_saves_date_only_edits_with_two_existing_front_print_areas(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        original_designs = self.driver.execute_script("""
          const tab = document.getElementById('tab-1').contentWindow;
          const design = tab.fixtureResource.designs[0];
          tab.fixtureScope.$apply(() => design.printAreas.push({
            id: '1001', description: 'Front', printMethodDescription: 'HD Digital', width: '4', height: '5',
            notes: [{text: 'Second chest placement'}], designFiles: [{id: 'second-chest-art'}]
          }));
          return JSON.parse(JSON.stringify(tab.fixtureResource.designs, (key, value) => key.startsWith('$$') ? undefined : value));
        """)
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        for kind, date in (("due", "2026-12-04"), ("production", "2026-12-03")):
            self.driver.find_element(By.ID, "orders-date-" + kind).click()
            self.driver.find_element(By.CSS_SELECTOR, f'[data-calendar-key="{date}"]').click()

        self.click_wait("orders-apply", "Changes are applied")
        self.click_wait("orders-save", "completed native Save Order")
        self.click_wait("orders-verify", "Current order pages checked")

        self.driver.switch_to.default_content()
        saved, area_changes, date_changes = self.driver.execute_script("""
          const tab = document.getElementById('tab-1').contentWindow;
          const saved = JSON.parse(localStorage.getItem('offline-all-orders:1000001'),
            (key, value) => key.startsWith('$$') ? undefined : value);
          return [saved, tab.fixtureChangeCount, tab.fixtureDateChanges];
        """)
        self.assertEqual((saved["fulfillmentDate"], saved["scheduledPrintDate"]), ("2026-12-04", "2026-12-03"))
        self.assertEqual(saved["designs"], original_designs)
        self.assertEqual((area_changes, date_changes), (0, ["due", "production"]))

    def test_popup_unchecks_due_date_conflict_and_closes_unchanged_editor(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")

        def day(date):
            return self.driver.find_element(By.CSS_SELECTOR, f'[data-calendar-key="{date}"]')

        self.driver.find_element(By.ID, "orders-date-production").click()
        day("2026-11-30").click()
        self.click_wait("orders-apply", "1 order was unchecked for review")
        error = self.driver.find_element(By.CSS_SELECTOR, ".order-row.error")
        self.assertIn("#1000001", error.text)
        self.assertIn("has Due Date 2026-11-30. Move its Due Date after 2026-11-30", error.text)
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000001"]').is_selected())
        self.click_wait("orders-save", "0 saved, 1 skipped")
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          return [1, 2].map(id => {
            const win = document.getElementById('tab-'+id).contentWindow;
            return [win.fixtureResource.fulfillmentDate, win.fixtureResource.scheduledPrintDate,
              win.fixtureDateChanges, win.fixtureSaveCount, win.fixtureScope.editMode];
          });
        """), [["2026-11-30", "2026-11-29", [], 0, True],
               ["2026-12-02", "2026-12-01", [], 0, False]])

    def test_popup_fills_blank_production_after_later_due_date_is_staged(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("""
          const order = document.getElementById('tab-1').contentWindow;
          order.fixtureScope.$apply(() => {
            order.fixtureResource.fulfillmentDate = '2026-11-27';
            order.fixtureResource.scheduledPrintDate = '0000-00-00';
          });
        """)
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-date-production").click()
        production = self.driver.find_element(By.CSS_SELECTOR, '[data-calendar-key="2026-12-01"]')
        self.assertIn("Current on #1000002", production.get_attribute("aria-label"))
        production.click()
        self.driver.find_element(By.ID, "orders-date-due").click()
        self.driver.find_element(By.CSS_SELECTOR, '[data-calendar-key="2026-12-02"]').click()
        self.click_wait("orders-apply", "Changes are applied")
        self.click_wait("orders-save", "1 saved, 1 skipped")
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          return [1, 2].map(id => {
            const order = document.getElementById('tab-'+id).contentWindow;
            return [order.fixtureResource.fulfillmentDate, order.fixtureResource.scheduledPrintDate, order.fixtureSaveCount];
          });
        """), [["2026-12-02", "2026-12-01", 1], ["2026-12-02", "2026-12-01", 0]])

    def test_popup_orders_only_checked_tabs_and_keeps_one_line_results_after_reopening(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("""
          const remove = fixtureApi.tabs.remove;
          window.fixtureCloseAttempts = [];
          fixtureApi.tabs.remove = async ids => {
            fixtureCloseAttempts.push(ids);
            if (fixtureCloseAttempts.length > 1) await remove(ids);
          };
        """)
        self.popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').click()
        self.wait.until(lambda d: d.find_element(By.ID, "orders-count").text == "1 of 2 orders included")
        order_button = self.driver.find_element(By.ID, "orders-order-all")
        self.assertFalse(order_button.is_displayed())
        self.driver.find_element(By.ID, "orders-quick-toggle").click()
        self.assertEqual(order_button.text, "Order Stock")
        order_button.click()
        self.wait.until(lambda d: "1 ordered, 0 skipped, 0 need review" in d.find_element(By.ID, "orders-stock-status").text)
        results = self.driver.find_elements(By.CSS_SELECTOR, ".order-row .stock-result")
        self.assertEqual([result.text for result in results], ["Stock ordered", "Not selected"])
        self.driver.save_screenshot(str(self.artifacts / "popup-window-stock.png"))
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return fixtureCloseAttempts;"), [[1], [1]])
        self.assertEqual(self.driver.execute_script("return fixtureClosedTabs.map(tab => [tab.id, tab.stockCalls]);"),
                         [[1, ['100']]])
        self.assertEqual(self.driver.execute_script("return document.getElementById('tab-2').contentWindow.fixtureStockCalls;"), [])
        self.assertEqual(self.driver.execute_script("return document.getElementById('tab-3').contentWindow.fixtureStockCalls;"), [])
        self.driver.execute_script("reopenPopup();")
        self.popup()
        self.assertIn("1 ordered", self.driver.find_element(By.ID, "orders-stock-status").text)
        self.click_wait("orders-scan", "1 unique CRM order")
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".order-row")), 1)

    def test_popup_stock_error_stays_on_one_line_and_clears_when_editing_starts(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("document.getElementById('tab-2').contentWindow.fixtureNoPurchasePlanFor = '100';")
        self.popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000001"]').click()
        self.wait.until(lambda d: d.find_element(By.ID, "orders-count").text == "1 of 2 orders included")
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').click()
        self.wait.until(lambda d: not d.find_element(By.ID, "orders-quick-toggle").is_enabled())
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').click()
        self.quick_action("orders-order-all")
        self.wait.until(lambda d: "0 ordered, 0 skipped, 1 need review" in d.find_element(By.ID, "orders-stock-status").text)
        result = self.driver.find_element(By.CSS_SELECTOR, ".stock-result.review")
        self.assertIn("Partially ordered ·", result.text)
        self.assertIn("No purchase plan", result.text)
        self.assertIn("Tab 1:", result.get_attribute("title"))
        self.assertNotIn("product tab", self.driver.find_element(By.ID, "orders-list").text)
        self.assertEqual(result.value_of_css_property("white-space"), "nowrap")
        self.click_wait("orders-edit", "Choose your shared edits")
        self.assertFalse(self.driver.find_element(By.ID, "orders-stock-status").is_displayed())
        self.assertEqual(self.driver.find_elements(By.CSS_SELECTOR, ".stock-result"), [])
        self.assertIn("2 product tabs", self.driver.find_element(By.ID, "orders-list").text)

    def test_popup_closes_already_ordered_stock_and_keeps_a_partially_ordered_locked_order(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("""
          for (const id of [1, 2]) {
            const win = document.getElementById('tab-' + id).contentWindow;
            win.fixtureScope.$apply(() => {
              win.fixtureStock['100'] = true;
              for (const node of win.document.querySelectorAll('[order-inventory]')) {
                const inventory = win.angular.element(node).isolateScope();
                if (String(inventory.design().id) !== '100') inventory.isOrderingLocked = () => true;
              }
            });
          }
        """)
        self.popup()
        self.quick_action("orders-order-all")
        self.wait.until(lambda d: "0 ordered, 1 already ordered, 1 skipped" in d.find_element(By.ID, "orders-stock-status").text)
        self.assertEqual([row.text for row in self.driver.find_elements(By.CSS_SELECTOR, ".stock-result")], ["Already ordered", "Skipped"])
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000001"]').is_selected())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').is_selected())
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return fixtureClosedTabs.map(tab => [tab.id, tab.stockCalls]);"), [[1, []]])
        self.assertEqual(self.driver.execute_script("return fixtureTabs.map(tab => tab.id);"), [2, 3, 4])

    def test_popup_window_stock_preserves_native_edits_and_shared_note_drafts(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Keep this draft while ordering")
        self.quick_action("orders-order-all")
        self.wait.until(lambda d: "0 ordered, 2 skipped" in d.find_element(By.ID, "orders-stock-status").text)
        self.assertEqual(self.driver.find_element(By.ID, "orders-note-sales").get_attribute("value"), "Keep this draft while ordering")
        self.assertTrue(self.driver.find_element(By.ID, "orders-note-sales").is_enabled())
        self.driver.switch_to.default_content()
        for tab in (1, 2):
            self.assertEqual(self.driver.execute_script("const win=document.getElementById('tab-'+arguments[0]).contentWindow;return [win.fixtureScope.editMode,win.fixtureStockCalls,win.fixtureSaveCount];", tab), [True, [], 0])

    def test_popup_push_back_is_enabled_after_save_all_and_stock_review(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("""
          const win = document.getElementById('tab-2').contentWindow;
          win.fixtureNoPurchasePlanFor = '100';
          win.fixtureResource.fulfillmentDate = '2026-12-04';
        """)
        self.popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000001"]').click()
        self.wait.until(lambda d: d.find_element(By.ID, "orders-count").text == "1 of 2 orders included")
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Save this once")
        self.click_wait("orders-apply", "Changes are applied")
        self.click_wait("orders-save", "completed native Save Order")
        self.quick_action("orders-order-all")
        self.wait.until(lambda d: "0 ordered, 0 skipped, 1 need review" in d.find_element(By.ID, "orders-stock-status").text)
        self.assertIn("No purchase plan", self.driver.find_element(By.CSS_SELECTOR, ".stock-result.review").text)
        self.wait.until(lambda d: d.find_element(By.ID, "orders-quick-toggle").is_enabled())
        self.driver.find_element(By.ID, "orders-quick-toggle").click()
        self.driver.find_element(By.ID, "orders-push-back").click()
        self.wait.until(lambda d: "Production Date saved as 2026-12-02" in d.find_element(By.ID, "orders-list").text)

        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          const saved = JSON.parse(localStorage.getItem('offline-all-orders:1000002'));
          const win = document.getElementById('tab-2').contentWindow;
          return [saved.scheduledPrintDate, saved.fulfillmentDate, saved.salesNotes, win.fixtureSaveCount,
            win.fixtureStockCalls, document.getElementById('tab-1').contentWindow.fixtureSaveCount];
        """), ["2026-12-02", "2026-12-04", "Keep original Sales Note\nSave this once", 2, ["100", "101"], 0])

    def test_popup_window_stock_retries_a_rejected_design_after_rescan(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("document.getElementById('tab-2').contentWindow.fixtureNoPurchasePlanFor = '100';")
        self.popup()
        self.quick_action("orders-order-all")
        self.wait.until(lambda d: "1 ordered, 0 skipped, 1 need review" in d.find_element(By.ID, "orders-stock-status").text)
        self.assertIn("No purchase plan", self.driver.find_element(By.CSS_SELECTOR, ".order-row .stock-result.review").text)
        self.driver.switch_to.default_content()
        self.driver.execute_script("delete document.getElementById('tab-2').contentWindow.fixtureNoPurchasePlanFor;")
        self.popup()
        self.click_wait("orders-scan", "1 unique CRM order")
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".order-row")), 1)
        self.quick_action("orders-order-all")
        self.wait.until(lambda d: "1 ordered, 0 skipped, 0 need review" in d.find_element(By.ID, "orders-stock-status").text)
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return fixtureClosedTabs.map(tab => [tab.id, tab.stockCalls]);"),
                         [[1, ['100']], [2, ['100', '101', '100']]])

    def test_popup_sorts_results_and_deselects_only_checked_errors(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.driver.execute_script("document.getElementById('tab-2').contentWindow.fixtureNoPurchasePlanFor = '100';")
        self.popup()

        def row_order(*ids):
            return [row.get_attribute("aria-label") for row in self.driver.find_elements(By.CSS_SELECTOR, ".order-row input")] == [
                f"Include order {order_id}" for order_id in ids
            ]

        sort = Select(self.driver.find_element(By.ID, "orders-sort"))
        self.assertEqual(sort.first_selected_option.text, "Errors first")
        self.assertTrue(row_order(1000001, 1000002))
        self.quick_action("orders-order-all")
        self.wait.until(lambda d: row_order(1000002, 1000001))
        deselect = self.driver.find_element(By.ID, "orders-deselect-errors")
        self.wait.until(lambda d: deselect.is_enabled())
        self.assertEqual(deselect.value_of_css_property("background-color"), "rgba(150, 55, 55, 1)")
        sort.select_by_visible_text("Successful first")
        self.wait.until(lambda d: row_order(1000001, 1000002))
        sort.select_by_visible_text("Order number")
        self.wait.until(lambda d: sort.first_selected_option.text == "Order number")
        self.assertTrue(row_order(1000001, 1000002))
        self.driver.switch_to.default_content()
        self.driver.execute_script("reopenPopup();")
        self.popup()
        sort = Select(self.driver.find_element(By.ID, "orders-sort"))
        self.assertEqual(sort.first_selected_option.text, "Order number")
        self.click_wait("orders-deselect-errors", "1 order with errors deselected")
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').is_selected())
        self.assertFalse(self.driver.find_element(By.ID, "orders-deselect-errors").is_enabled())
        self.assertIn("No purchase plan", self.driver.find_element(By.CSS_SELECTOR, ".stock-result.review").text)

    def test_popup_refresh_reloads_the_checked_order_and_keeps_selection(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').click()
        self.wait.until(lambda d: d.find_element(By.ID, "orders-count").text == "1 of 2 orders included")
        self.quick_action("orders-refresh")
        self.wait.until(lambda d: "Refreshed 1 tab." in d.find_element(By.ID, "orders-status").text)
        self.assertEqual(self.driver.find_element(By.ID, "orders-count").text, "1 of 2 orders included")
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return fixtureTabs.slice(0, 3).map(tab => tab.doc);"),
                         ["doc-1-reload", "doc-2", "doc-3"])

    def test_popup_complete_workflow_and_reopening_preserve_drafts_and_window_scope(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        Select(self.driver.find_element(By.ID, "orders-location-0")).select_by_visible_text("Front-Left Chest")
        for kind in ("sales", "production", "art"):
            self.driver.find_element(By.ID, "orders-note-" + kind).send_keys("Shared " + kind + " note")
        self.driver.switch_to.default_content()
        self.wait.until(lambda d: d.execute_script("return fixtureController.states.get(11)?.draft.notes.art === 'Shared art note';"))
        self.driver.execute_script("reopenPopup();")
        self.popup()
        self.assertEqual(self.driver.find_element(By.ID, "orders-note-sales").get_attribute("value"), "Shared sales note")
        self.assertEqual(Select(self.driver.find_element(By.ID, "orders-location-0")).first_selected_option.text, "Front-Left Chest")
        self.assertFalse(self.driver.find_elements(By.ID, "orders-preview"))
        self.driver.save_screenshot(str(self.artifacts / "popup-draft.png"))
        self.click_wait("orders-apply", "Changes are applied")
        self.assertEqual(self.driver.find_element(By.ID, "orders-save").text, "Save All")
        self.driver.switch_to.default_content()
        self.driver.execute_script("fixtureApi.tabs.reload=async()=>{throw Error('The extension must not refresh any order');};")
        self.popup()
        self.driver.find_element(By.ID, "orders-save").click()
        # Close the popup while the background coordinator owns the save.
        self.driver.switch_to.default_content()
        self.driver.execute_script("document.getElementById('popup').src='about:blank';")
        self.wait.until(lambda d: d.execute_script("return fixtureController.states.get(11)?.phase === 'complete';"))
        self.driver.execute_script("reopenPopup();")
        self.popup()
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".order-row.saved")), 2)
        self.driver.save_screenshot(str(self.artifacts / "popup-complete.png"))
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("return document.getElementById('tab-3').contentWindow.fixtureResource.salesNotes;"), "Keep original Sales Note")
        for tab in (1, 2):
            self.assertEqual(self.driver.execute_script("return document.getElementById('tab-'+arguments[0]).contentWindow.fixtureSaveCount;", tab), 1)
            result = self.driver.execute_script("return document.getElementById('tab-'+arguments[0]).contentWindow.fixtureResource;", tab)
            for kind in ("sales", "production", "art"):
                self.assertTrue(result[kind + "Notes"].endswith("Shared " + kind + " note"))

    def test_popup_never_applies_an_old_draft_after_the_new_draft_fails_to_reach_the_worker(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.switch_to.default_content()
        self.driver.execute_script("""
          const original=fixtureApi.runtime.sendMessage;
          fixtureApi.runtime.sendMessage=message=>message.action==='draft'
            ? Promise.reject(Error('Fixture draft delivery failed')) : original(message);
        """)
        self.popup()
        Select(self.driver.find_element(By.ID, "orders-location-0")).select_by_visible_text("Front-Left Chest")
        self.wait.until(lambda d: "Fixture draft delivery failed" in d.find_element(By.ID, "orders-status").text)
        self.driver.find_element(By.ID, "orders-apply").click()
        self.wait.until(lambda d: "Fixture draft delivery failed" in d.find_element(By.ID, "orders-status").text)
        self.assertTrue(self.driver.find_element(By.ID, "orders-location-0").is_enabled())
        self.driver.switch_to.default_content()
        for tab in (1, 2):
            self.assertEqual(self.driver.execute_script("return document.getElementById('tab-'+arguments[0]).contentWindow.fixtureChangeCount;", tab), 0)

    def test_popup_auto_unchecks_a_conflict_and_preserves_its_manual_draft(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        Select(self.driver.find_element(By.ID, "orders-location-0")).select_by_visible_text("Front-Left Chest")
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Save only included orders")
        self.driver.switch_to.default_content()
        self.driver.execute_script("""
          const win=document.getElementById('tab-2').contentWindow;
          win.fixtureScope.$apply(()=>win.fixtureResource.addProductionNotes='Keep this manual conflict');
        """)
        self.popup()
        self.click_wait("orders-apply", "1 order was unchecked for review")
        self.wait.until(lambda d: d.find_element(By.ID, "orders-count").text == "1 of 2 orders included")
        self.assertEqual(self.driver.find_element(By.ID, "orders-note-sales").get_attribute("value"), "Save only included orders")
        self.assertNotIn("#1000002", self.driver.find_element(By.ID, "orders-areas").text)
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').is_enabled())
        self.driver.switch_to.default_content()
        self.driver.execute_script("reopenPopup();")
        self.popup()
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').is_selected())
        self.click_wait("orders-save", "completed native Save Order")
        self.driver.save_screenshot(str(self.artifacts / "popup-excluded-conflict.png"))
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          const win=document.getElementById('tab-2').contentWindow;
          return [win.fixtureSaveCount,win.fixtureChangeCount,win.fixtureDiscardNoCount,
            win.fixtureScope.editMode,win.fixtureResource.addProductionNotes];
        """), [0, 0, 0, True, "Keep this manual conflict"])
        self.driver.execute_script("document.getElementById('tab-1').contentWindow.location.reload();")
        self.wait.until(lambda d: d.execute_script("return !!document.getElementById('tab-1').contentWindow.fixtureScope;"))
        saved = self.driver.execute_script("return document.getElementById('tab-1').contentWindow.fixtureResource;")
        self.assertEqual(saved["designs"][0]["printAreas"][0]["description"], "Front-Left Chest")
        self.assertEqual(saved["salesNotes"], "Keep original Sales Note\nSave only included orders")

    def test_popup_can_untick_a_pre_save_conflict_and_save_the_remaining_applied_order(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Apply this note once")
        self.click_wait("orders-apply", "Changes are applied")
        self.driver.switch_to.default_content()
        self.driver.execute_script("""
          const win=document.getElementById('tab-2').contentWindow;
          win.fixtureScope.$apply(()=>win.fixtureResource.addArtNotes='Preserve manual art note');
        """)
        self.popup()
        self.click_wait("orders-save", "changed after it was read")
        self.driver.find_element(By.CSS_SELECTOR, '[aria-label="Include order 1000002"]').click()
        self.wait.until(lambda d: d.find_element(By.ID, "orders-save").is_enabled())
        self.click_wait("orders-save", "completed native Save Order")
        self.driver.switch_to.default_content()
        self.assertEqual(self.driver.execute_script("""
          const first=document.getElementById('tab-1').contentWindow;
          const second=document.getElementById('tab-2').contentWindow;
          return [first.fixtureSaveCount,first.fixtureResource.salesNotes,second.fixtureSaveCount,
            second.fixtureScope.editMode,second.fixtureResource.addSalesNotes,second.fixtureResource.addArtNotes];
        """), [1, "Keep original Sales Note\nApply this note once", 0, True, "Apply this note once", "Preserve manual art note"])

    def test_unticking_every_applied_order_disables_save_and_preserves_native_editors(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Keep unsaved")
        self.click_wait("orders-apply", "Changes are applied")
        for order_id, count in (("1000002", 1), ("1000001", 0)):
            self.driver.find_element(By.CSS_SELECTOR, f'[aria-label="Include order {order_id}"]').click()
            self.wait.until(lambda d: d.find_element(By.ID, "orders-count").text == f"{count} of 2 orders included")
        for action in ("apply", "save", "cancel", "verify"):
            self.assertFalse(self.driver.find_element(By.ID, "orders-" + action).is_enabled())
        self.driver.switch_to.default_content()
        for tab in (1, 2):
            self.assertEqual(self.driver.execute_script("""
              const win=document.getElementById('tab-'+arguments[0]).contentWindow;
              return [win.fixtureSaveCount,win.fixtureScope.editMode,win.fixtureResource.addSalesNotes];
            """, tab), [0, True, "Keep unsaved"])

    def test_save_all_starts_other_native_saves_while_one_order_is_still_waiting(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Concurrent native save")
        self.click_wait("orders-apply", "Changes are applied")
        self.driver.switch_to.default_content()
        self.driver.execute_script("""
          const first = document.getElementById('tab-1').contentWindow;
          first.fixtureSaveDelay = 31000;
          const alert = first.document.createElement('div');
          alert.className = 'alert-danger';
          alert.textContent = 'A message from an earlier action';
          first.document.body.append(alert);
          first.setTimeout(() => {
            const progress = first.document.createElement('div');
            progress.setAttribute('role', 'alert');
            progress.textContent = 'Saving order…';
            first.document.body.append(progress);
          }, 300);
        """)
        self.popup()
        self.driver.find_element(By.ID, "orders-save").click()
        self.driver.switch_to.default_content()
        self.wait.until(lambda d: d.execute_script("""
          const first=document.getElementById('tab-1').contentWindow;
          const second=document.getElementById('tab-2').contentWindow;
          const rows = fixtureController.states.get(11)?.orders;
          return first.fixtureScope.savingOrder && second.fixtureSaveCount===1 &&
            rows?.[0].status==='saving' && rows?.[1].status==='saved';
        """))
        self.driver.execute_script("document.getElementById('popup').src='about:blank';")
        WebDriverWait(self.driver, 45).until(
            lambda d: d.execute_script("return fixtureController.states.get(11)?.phase === 'complete';")
        )
        self.assertEqual(self.driver.execute_script("return fixtureTabs.filter(tab=>tab.windowId===11 && tab.doc).map(tab=>tab.doc);"), ['doc-1', 'doc-2'])
        self.assertEqual(self.driver.execute_script("""
          return [1, 2].map(id => {
            const win = document.getElementById('tab-' + id).contentWindow;
            const saved = JSON.parse(win.localStorage.getItem('offline-all-orders:100000' + id));
            return [win.fixtureSaveCount, saved.salesNotes];
          });
        """), [[1, "Keep original Sales Note\nConcurrent native save"]] * 2)
        self.driver.execute_script("reopenPopup();")
        self.popup()
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".order-row.saved")), 2)

    def test_footer_is_one_row_with_small_actions_left_and_main_actions_right(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        positions = self.driver.execute_script("""
          return ['discard','cancel','verify','apply','save'].map(name=>{
            const r=document.getElementById('orders-'+name).getBoundingClientRect();return {x:r.x,center:r.y+r.height/2};
          });
        """)
        self.assertEqual(sorted(item['x'] for item in positions), [item['x'] for item in positions])
        self.assertLess(max(item['center'] for item in positions) - min(item['center'] for item in positions), 2)
        self.assertEqual(self.driver.execute_script("return document.querySelector('main').getBoundingClientRect().height;"), 600)
        self.assertFalse(self.driver.find_elements(By.ID, "orders-preview"))

    def test_expanded_editor_preserves_scope_and_drafts_and_fills_a_taller_resizable_view(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        self.click_wait("orders-edit", "Choose your shared edits")
        self.driver.find_element(By.ID, "orders-note-sales").send_keys("Keep this expanded draft")
        self.driver.find_element(By.ID, "orders-expand").click()
        self.driver.switch_to.default_content()
        self.wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, ".expanded-frame"))
        expanded = self.driver.find_element(By.CSS_SELECTOR, ".expanded-frame")
        self.driver.execute_script("document.getElementById('popup').style.display='none';")
        self.driver.switch_to.frame(expanded)
        self.wait.until(lambda d: d.find_element(By.ID, "orders-note-sales").get_attribute("value") == "Keep this expanded draft")
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, ".order-row")), 2)
        self.assertFalse(self.driver.find_element(By.ID, "orders-expand").is_displayed())
        self.assertGreater(self.driver.execute_script("return document.querySelector('main').getBoundingClientRect().height;"), 900)
        self.driver.set_window_size(1100, 1200)
        self.driver.save_screenshot(str(self.artifacts / "expanded-editor.png"))
        self.click_wait("orders-apply", "Changes are applied")
        self.click_wait("orders-cancel", "Unsaved batch edits were canceled")
        self.driver.switch_to.default_content()
        for tab in (1, 2):
            self.assertEqual(self.driver.execute_script("return document.getElementById('tab-'+arguments[0]).contentWindow.fixtureDiscardNoCount;", tab), 1)
        self.assertEqual(self.driver.execute_script("return document.getElementById('tab-3').contentWindow.fixtureSaveCount;"), 0)
        self.driver.execute_script("document.querySelector('.expanded-frame').style.height='700px';")
        self.driver.switch_to.frame(expanded)
        self.wait.until(lambda d: d.execute_script("return document.querySelector('main').getBoundingClientRect().height;") == 700)

    def test_popup_shrinks_to_a_smaller_screen_and_keeps_its_footer_visible(self):
        self.driver.get(self.url + "/harness")
        self.wait.until(lambda d: d.execute_script("return !!window.fixtureApi;"))
        self.popup()
        for width in (640, 500):
            with self.subTest(width=width):
                self.driver.switch_to.default_content()
                self.driver.execute_script("""
                  fixtureScreen={width:arguments[0],height:600,left:0,top:0};
                  const view=document.getElementById('popup');view.style.width=(arguments[0]-32)+'px';view.style.height='460px';
                  view.contentWindow.dispatchEvent(new Event('resize'));
                """, width)
                self.popup()
                layout = self.driver.execute_script("""
                  return {height:document.querySelector('main').getBoundingClientRect().height,
                    bottom:document.querySelector('footer').getBoundingClientRect().bottom,
                    width:document.documentElement.scrollWidth,viewport:innerWidth};
                """)
                self.assertEqual(layout['height'], 460)
                self.assertLessEqual(layout['bottom'], 460)
                self.assertLessEqual(layout['width'], layout['viewport'])


if __name__ == "__main__":
    unittest.main()
