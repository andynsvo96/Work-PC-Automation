"""Run Order Goods only against a local fixture and isolated Chrome profile."""

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from unittest import mock

from flask import Flask, request
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from werkzeug.serving import make_server


ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "workers"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import crm_order_goods as worker  # noqa: E402
import crm_order_goods_native as native  # noqa: E402
import crm_order_goods_only as only  # noqa: E402
import crm_push_back as push_back  # noqa: E402
import crm_push_back_813 as report_813  # noqa: E402
import crm_stock_issue_scan as scan  # noqa: E402
from stock_issue_data import load_rows  # noqa: E402


class StockOrderingBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver_path = os.environ.get("CHROMEDRIVER")
        if not driver_path:
            candidates = list((ROOT / ".wdm/drivers/chromedriver").glob("**/chromedriver.exe"))
            if candidates:
                driver_path = str(max(candidates, key=lambda path: next(
                    (tuple(map(int, part.split('.'))) for part in path.parts if re.fullmatch(r"\d+(?:\.\d+){3}", part)), ()
                )))
        if not driver_path:
            raise unittest.SkipTest("No local ChromeDriver for offline Order Goods verification.")
        artifact_dir = ROOT / "runtime/debug/order_goods_tests"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        cls.profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=artifact_dir)
        cls.addClassCleanup(cls.profile.cleanup)
        options = webdriver.ChromeOptions()
        for flag in ("--headless=new", "--disable-background-networking", "--disable-sync", "--disable-gpu", "--no-sandbox", "--no-first-run", "--window-size=1200,900"):
            options.add_argument(flag)
        options.add_argument(f"--user-data-dir={cls.profile.name}")
        cls.driver = webdriver.Chrome(service=Service(driver_path), options=options)
        cls.addClassCleanup(cls.driver.quit)
        cls.fixture_url = (ROOT / "tests/fixtures/crm_order_goods_tabs.html").as_uri()

    def setUp(self):
        self.driver.get(self.fixture_url)
        self.driver.execute_script("sessionStorage.clear()")
        self.driver.refresh()
        status = mock.patch.object(worker, "_publish_status")
        status.start()
        self.addCleanup(status.stop)
        receipts = tempfile.TemporaryDirectory(prefix="receipts-", dir=ROOT / "runtime/debug/order_goods_tests")
        self.addCleanup(receipts.cleanup)
        directory = mock.patch.object(native, "RECEIPT_DIR", Path(receipts.name))
        directory.start()
        self.addCleanup(directory.stop)

    def test_finds_all_designs_with_view_proofs_and_duplicate_labels(self):
        tabs = worker._find_stock_tabs(self.driver)
        self.assertEqual(len(tabs), 4)
        self.assertIn("View Proofs", tabs[1]["label"])
        self.assertEqual(tabs[2]["label"], tabs[3]["label"])

    def test_stock_issue_scan_follows_report_pages_and_reads_automated_notes(self):
        app = Flask(__name__)
        requests = []
        order_pages = []
        order_html = (ROOT / "tests/fixtures/crm_order_goods_tabs.html").read_text(encoding="utf-8")

        @app.get("/report/967")
        def report_page():
            if not request.args:
                return '<form><input name="salesNotes"><input name="_token" value="fixture-token"></form>'
            requests.append(request.args.to_dict(flat=False))
            page_two = request.args.get("page") == "2"
            second = ('<tr><td><a href="/app#/order/5000002">Lite</a></td></tr>'
                      '<tr data-id="5000004"><td>Sales Notes only</td></tr>'
                      '<tr data-id="5000005"><td>Unreadable notes</td></tr>'
                      '<tr data-id="5000006"><td>Notes available after reopening</td></tr>'
                      '<tr data-id="5749541"><td>Saved Automated Notes</td></tr>') if page_two else ''
            next_page = '' if page_two else '<ul class="pagination"><li><a href="?page=2" rel="next">Next</a></li></ul>'
            return ('<table id="report-table"><tbody><tr data-id="5758933"><td><a href="/order/5758933">Order</a></td></tr>'
                    '<tr class="image-preview"><td><a href="/order/5000003">Preview</a></td></tr>'
                    f'{second}</tbody></table>{next_page}')

        @app.get("/order/<order_id>")
        def order_page(order_id):
            order_pages.append(order_id)
            if order_id == '5749541':
                return order_html + """
                  <script>
                    resource.id = '5749541'; orderScope.copyOrder = () => {};
                    Object.assign(resource.designs[0].designItems[0],
                      {style: 'TT73', colorName: 'SPORT PURPLE', label: 'Fixture Quarter-Zip'});
                    resource.automatedSalesNotes = 'Unable to order stock for H-Fixture - ' +
                      'The following products do not have available inventory: TT73 - SPORT PURPLE - Small';
                    orderScope.$eval = expression => {
                      if (expression !== 'order.getResource().automatedSalesNotes | newLines | noteFormat') throw Error(expression);
                      return '<div class="notes-envelope"><div class="notes-user">Auto Ordering ' +
                        '<span class="notes-date">Dec 13, 2026 @ 05:00 PM</span></div>' +
                        '<div class="notes-body">' + resource.automatedSalesNotes + '</div></div>';
                    };
                  </script>
                  <div id="order-notes-sales-notes">
                    <div ng-if="isViewingAutomatedSalesNotes() === false;">
                      <strong>Sales Notes</strong>
                      <div ng-bind-html="order.getResource().filteredSalesNotes">
                        <div class="notes-envelope"><div class="notes-user">Auto Ordering</div>
                        <div class="notes-body">Unable to order stock - The following products do not have available inventory: TT73 - SPORT PURPLE - XL</div></div>
                      </div>
                    </div>
                  </div>"""
            if order_id == '5000004' or (order_id == '5000005' and order_pages.count(order_id) <= 2) or (
                order_id == '5000006' and order_pages.count(order_id) == 1
            ):
                notes = '' if order_id == '5000004' else 'Unrendered Automated Notes'
                return order_html + f"""
                  <script>
                    resource.id = '{order_id}'; orderScope.copyOrder = () => {{}};
                    resource.automatedSalesNotes = '{notes}';
                  </script>
                  <div id="order-notes-sales-notes">
                    <div ng-if="isViewingAutomatedSalesNotes() === false;">
                      <strong>Sales Notes</strong>
                      <!-- ngIf: order.getResource().automatedSalesNotes -->
                      <div ng-bind-html="order.getResource().filteredSalesNotes">
                        <div class="notes-envelope"><div class="notes-user">Auto Ordering</div>
                        <div class="notes-body">Unable to order stock - The following products do not have available inventory: ST350 - Neon Pink - M</div></div>
                      </div>
                    </div>
                  </div>"""
            return order_html + f"""
              <script>resource.id = '{order_id}'; orderScope.copyOrder = () => {{}};</script>
              <div id="order-notes-sales-notes">
                <div hidden ng-bind-html="automatedSalesNotes"></div>
                <a href="#" ng-click="toggleAutomatedSalesNotes(true)">Automated Notes ({0 if order_id == '5000002' else 2})</a>
                <div hidden ng-bind-html="automatedSalesNotes">
                  {''.join('<div class="notes-envelope"><div class="notes-user">Auto Ordering <span class="notes-date">Dec 06, 2026 @ 03:40 PM</span></div><div class="notes-body">Unable to order stock for H-Fixture - The following products do not have available inventory: ST350 - Neon Pink - S</div></div>' for _ in range(2))}
                </div>
              </div>
              <script>
                Object.assign(resource.designs[0].designItems[0], {{style: 'ST350', colorName: 'Neon Pink', label: 'Performance Tee'}});
                const toggle = document.querySelector('#order-notes-sales-notes a');
                toggle.onclick = event => {{
                  event.preventDefault();
                  const notes = toggle.nextElementSibling;
                  notes.hidden = !notes.hidden;
                  toggle.textContent = notes.hidden ? 'Automated Notes (2)' : 'Sales Notes';
                }};
              </script>"""

        with make_server("127.0.0.1", 0, app, threaded=True) as fixture_server, tempfile.TemporaryDirectory() as state:
            thread = Thread(target=fixture_server.serve_forever, daemon=True)
            thread.start()
            try:
                with (mock.patch.object(scan, "REPORT_URL", f"http://127.0.0.1:{fixture_server.server_port}/report/967"),
                      mock.patch.object(scan, "write_status_payload")):
                    success, message, result = scan.scan_orders(self.driver, state)
                    retry_ok, retry_message, retry_result = scan.scan_orders(self.driver, state, ["5000005"])
                    repeat_ok, repeat_message, repeat_result = scan.scan_orders(self.driver, state, ["5749541"])
            finally:
                fixture_server.shutdown()
                thread.join()
            self.assertFalse(success, message)
            self.assertEqual(order_pages, ["5758933", "5000002", "5000004", "5000005", "5000005",
                                           "5000006", "5000006", "5749541", "5000005", "5749541"])
            self.assertEqual(result["scanned_count"], 5)
            self.assertEqual(result["added_count"], 3)
            self.assertEqual(result["order_details"], [{
                "order_id": "5000005", "function_label": "Stock Issue Scan", "success": False,
                "status": "Needs review", "message": "Sales Notes > Automated Notes could not be read on the loaded CRM order.",
            }])
            self.assertTrue(retry_ok, retry_message)
            self.assertEqual(retry_result, {"order_details": [], "scanned_count": 1, "added_count": 1})
            self.assertTrue(repeat_ok, repeat_message)
            self.assertEqual(repeat_result, {"order_details": [], "scanned_count": 1, "added_count": 0})
            for query in requests:
                self.assertEqual(query["salesNotes"], ["do not have available inventory"])
                self.assertEqual(query["vendorName[]"], ["", "Mach 6 Manufacturing"])
                self.assertEqual(query["_token"], ["fixture-token"])
            self.assertEqual(len(requests), 2)
            row, saved = load_rows(state)
            self.assertEqual((row["style"], row["color"], row["sizes"], row["description"]),
                             ("ST350", "Neon Pink", ["S"], "Performance Tee"))
            self.assertEqual({entry["order_id"] for entry in row["scans"]}, {"5758933", "5000005", "5000006"})
            self.assertEqual((saved["style"], saved["color"], saved["sizes"], saved["description"]),
                             ("TT73", "SPORT PURPLE", ["Small"], "Fixture Quarter-Zip"))
            self.assertEqual([entry["order_id"] for entry in saved["scans"]], ["5749541"])

    def test_ordering_only_submits_without_refreshing_or_reading_error_messages(self):
        self.driver.execute_script("""
          nativeModes[3]='fail';
          const submit=inventoryService.orderGoodsSupplynet;
          inventoryService.orderGoodsSupplynet=id=>submit(id).then(response=>{
            Object.defineProperty(response,'errors',{get(){throw Error('Supplier errors must not be read');}});
            return response;
          });
        """)
        with mock.patch.object(self.driver, "refresh", wraps=self.driver.refresh) as refresh, \
             mock.patch.object(worker, "_unlock_current_order_for_auto_ordering") as unlock, \
             mock.patch.object(worker, "_wait_for_auto_order_feedback") as feedback:
            results = only.order_window(worker, self.driver, ["5000001"], existing_handle=self.driver.current_window_handle)
        self.assertEqual([row["outcome"] for row in results], ["order_goods_skipped"] + ["order_goods_submitted"] * 3)
        self.assertTrue(all(row["success"] for row in results))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])
        self.assertFalse(any("Not enough stock" in row["message"] for row in results))
        refresh.assert_not_called(); unlock.assert_not_called(); feedback.assert_not_called()
        self.assertTrue(native._load("5000001")["submissionOnly"])
        self.assertIsNone(native.recovery_block("5000001", submission_only=True))

    def test_ordering_only_skips_locked_stock_and_dry_run_never_submits(self):
        self.driver.execute_script("fixtureLocked=true;")
        results = only.order_window(worker, self.driver, ["5000001"], existing_handle=self.driver.current_window_handle)
        self.assertTrue(all(row["success"] and row["outcome"] == "order_goods_skipped" for row in results))
        self.driver.execute_script("fixtureLocked=false;")
        results = only.order_window(worker, self.driver, ["5000001"], dry_run=True, existing_handle=self.driver.current_window_handle)
        self.assertEqual(sum(row["outcome"] == "order_goods_ready" for row in results), 3)
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [])
        self.assertEqual(list(native.RECEIPT_DIR.iterdir()), [])

    def test_report_813_opens_sales_automated_notes_and_orders_only_the_matched_delay_tab(self):
        self.driver.execute_script("""
          orderScope.copyOrder = () => {};
          orderScope.activeDesignIndex = 0;
          resource.designs.forEach((design, i) => {
            design.PO = ['H-Fixture1', 'H-Fixture2', 'H-SameLabel', 'H-Fixture4'][i];
            Object.assign(design.designItems[0], {style:'PC54', colorName:'Olive Drab Green'});
            design.designItems[0].sizes[0].sizeCode = 'YS';
            const button = document.querySelectorAll('#main-header-design-tabs button')[i];
            if (i === 3) button.textContent = 'H-Fixture4 4 - QTY: 2 View Proofs';
            button.addEventListener('click', () => { orderScope.activeDesignIndex = i; });
          });
          const panel = document.createElement('div');
          panel.id = 'order-notes-sales-notes';
          document.body.append(panel);
          function showNotes(automated) {
            panel.innerHTML = '<a href="#" ng-click="toggleAutomatedSalesNotes(' + !automated + ');">' +
              (automated ? 'Sales Notes' : 'Automated Notes (3)') + '</a>';
            panel.querySelector('a').onclick = event => { event.preventDefault(); showNotes(!automated); };
            if (automated) {
              const cards = [
                ['H-Fixture2', 'are unable to be delivered on time', 'Nov 24, 2026 @ 07:00 AM'],
                ['H-Fixture2', 'do not have available inventory', 'Nov 30, 2026 @ 07:00 AM'],
                ['H-SameLabel', 'are unable to be delivered on time', 'Nov 30, 2026 @ 07:00 AM'],
              ];
              panel.innerHTML += '<span ng-bind-html="order.getResource().automatedSalesNotes">' +
                cards.map(([po, reason, date]) => '<div class="notes-envelope"><div class="notes-user">' +
                  'Auto Ordering &nbsp;<span class="notes-date">' + date + '</span></div>' +
                  '<div class="notes-body">Unable to order stock for ' + po + ' - The following products ' +
                  reason + ': PC54 - Olive Drab Grn - YS</div></div>').join('') + '</span>';
              panel.querySelector('a').onclick = event => { event.preventDefault(); showNotes(false); };
            }
          }
          showNotes(false);
        """)
        plan = report_813.read_plan(self.driver, "5000001")
        self.assertEqual(list(plan["delivery"]), ["103"])
        self.assertEqual([row["id"] for row in plan["issues"]], ["102"])
        self.assertEqual(push_back._verified_stock_issues(self.driver, "5000001"), [
            "Tab 2 · PC54 - Olive Drab Grn - YS · CRM reports no available inventory after an earlier delivery delay",
        ])
        self.assertEqual(self.driver.execute_script("return document.querySelector('#order-notes-sales-notes a').textContent"),
                         "Automated Notes (3)")
        with mock.patch.object(worker, "_dismiss_visible_auto_order_feedback"), \
             mock.patch.object(worker, "_wait_for_auto_order_feedback", return_value={"kind": "ordered"}):
            result = report_813.order_delivery_tabs(self.driver, "5000001", plan["delivery"])
        self.assertTrue(result[0]["success"], result)
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [3])

    def test_ordering_only_supports_one_product_without_legacy_button_clicks(self):
        self.driver.execute_script("""
          resource.designs=[resource.designs[3]];
          window.submittedDesigns=[];
          inventoryService.orderGoodsSupplynet=id=>{
            submittedDesigns.push(String(id));
            return Promise.resolve({succeeded:true,supplier:'Sanmar'});
          };
        """)
        results = only.order_window(worker, self.driver, ["5000001"], existing_handle=self.driver.current_window_handle)
        self.assertEqual([row["outcome"] for row in results], ["order_goods_submitted"])
        self.assertEqual(self.driver.execute_script("return submittedDesigns"), ["104"])
        self.assertEqual(self.driver.execute_script("return stockFixtureState().legacyClicks"), 0)
        repeated = only.order_window(worker, self.driver, ["5000001"], existing_handle=self.driver.current_window_handle)
        self.assertEqual(repeated[0]["outcome"], "order_goods_skipped")
        self.assertEqual(self.driver.execute_script("return submittedDesigns"), ["104"])

    def test_ordering_only_skips_missing_inventory_and_submits_other_tabs(self):
        self.driver.execute_script("document.getElementById('design-3').remove();")
        handle = self.driver.current_window_handle
        with mock.patch.object(only, "ORDER_READY_TIMEOUT_SECONDS", 0), mock.patch.object(worker, "CRM_ACTION_TIMEOUT", 0):
            results = only.order_window(worker, self.driver, ["5000001"], existing_handle=handle)
        self.assertTrue(all(row["success"] for row in results))
        self.assertEqual([row["stock_tab_index"] for row in results if row["outcome"] == "order_goods_skipped"], [1, 3])
        self.assertIn("inventory did not load", results[1]["message"])
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 4])

        self.driver.execute_script("resource.designs[2].designItems[0].crudAction='d';")
        results = only.order_window(worker, self.driver, ["5000001"], existing_handle=handle)
        self.assertTrue(all(row["success"] for row in results))
        self.assertTrue(all(row["outcome"] == "order_goods_skipped" for row in results))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 4])

    def test_ordering_only_reports_a_broken_native_submission(self):
        self.driver.execute_script("""
          const submit = inventoryService.orderGoodsSupplynet;
          inventoryService.orderGoodsSupplynet = id => {
            if (String(id) === '103') throw new Error('Native action could not be invoked');
            return submit(id);
          };
        """)
        results = only.order_window(worker, self.driver, ["5000001"], existing_handle=self.driver.current_window_handle)
        self.assertEqual([(row["stock_tab_index"], row["outcome"]) for row in results if not row["success"]],
                         [(3, "native_stock_uncertain")])
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 4])
        self.assertIsNotNone(native.recovery_block("5000001", submission_only=True))

    def test_ordering_only_reads_the_receipt_while_crm_is_saving(self):
        self.driver.execute_script("""
          const submit = inventoryService.orderGoodsSupplynet;
          inventoryService.orderGoodsSupplynet = id => {
            orderScope.savingOrder = true;
            return submit(id);
          };
        """)
        results = only.order_window(worker, self.driver, ["5000001"], existing_handle=self.driver.current_window_handle)
        self.assertTrue(all(row["success"] for row in results))
        self.assertEqual(sum(row["outcome"] == "order_goods_submitted" for row in results), 3)
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])
        self.assertEqual(native._load("5000001")["phase"], "confirmed")

    def test_ordering_only_loads_two_background_orders_in_one_browser_before_submission(self):
        url = self.fixture_url
        events = []
        original = self.driver.execute_cdp_cmd
        def create(command, options):
            if command == "Target.createTarget":
                events.append("open")
            return original(command, options)
        read = only._read
        def observe(*args, **kwargs):
            events.append(args[2] if len(args) > 2 else "inspect")
            return read(*args, **kwargs)
        source = self.driver.current_window_handle
        with mock.patch.object(self.driver, "execute_cdp_cmd", side_effect=create), mock.patch.object(only, "_read", side_effect=observe):
            results = only.order_window(worker, self.driver, ["5000001", "5000002"], order_url=lambda value: url + "?order=" + value)
        self.assertEqual(events[:2], ["open", "open"])
        self.assertLess(max(i for i, event in enumerate(events) if event == "start"), min(i for i, event in enumerate(events) if event == "status"))
        self.assertEqual(sum(row["outcome"] == "order_goods_submitted" for row in results), 6)
        self.assertEqual(self.driver.window_handles, [source])

    def test_po_detection_uses_visible_records_and_ignores_notes_and_drafts(self):
        for layout in ("table", "grid"):
            with self.subTest(layout=layout):
                self.driver.get(self.fixture_url + "?layout=" + layout)
                for index, expected in enumerate((True, True, False, False)):
                    self.assertIsNotNone(worker._activate_stock_tab(self.driver, index))
                    self.assertEqual(worker._active_stock_tab_has_purchase_order(self.driver), expected)

    def test_orders_remaining_tabs_and_revisits_new_sizes_on_a_later_run(self):
        with mock.patch.object(worker, "_require_order_goods_page_ready"), \
             mock.patch.object(worker, "_activate_stock_tab") as activate, \
             mock.patch.object(self.driver, "refresh", wraps=self.driver.refresh) as refresh:
            results = worker._order_goods_for_all_stock_tabs(self.driver, "5000001")
            self.assertEqual([item["outcome"] for item in results], [
                "already_stock_ordered", "auto_order_succeeded", "auto_order_succeeded", "auto_order_succeeded",
            ])
            self.assertEqual([item["stock_tab_index"] for item in results], [1, 2, 3, 4])
            self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])
            state = self.driver.execute_script("return stockFixtureState()")
            self.assertEqual(state["events"][:3], ["start:2", "start:3", "start:4"])
            self.assertEqual(state["legacyClicks"], 0)
            activate.assert_not_called()
            self.assertEqual(refresh.call_count, 1)

            self.driver.execute_script("addSizeToDesign(4)")
            results = worker._order_goods_for_all_stock_tabs(self.driver, "5000001")
            self.assertEqual([item["outcome"] for item in results], [
                "already_stock_ordered", "already_stock_ordered", "already_stock_ordered", "auto_order_succeeded",
            ])
            self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4, 4])

    def test_dry_run_checks_all_tabs_without_clicking_order_goods(self):
        results = worker._order_goods_for_all_stock_tabs(self.driver, "5000001", dry_run=True)
        self.assertEqual([item["outcome"] for item in results], [
            "already_stock_ordered", "order_goods_ready", "order_goods_ready", "order_goods_ready",
        ])
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [])

    def order_native(self):
        with mock.patch.object(worker, "_require_order_goods_page_ready"):
            return worker._order_goods_for_all_stock_tabs(self.driver, "5000001")

    def test_partial_failure_retains_successes_and_retry_orders_only_failed_tab(self):
        self.driver.execute_script("nativeModes[3]='fail'")
        results = self.order_native()
        self.assertEqual([item["outcome"] for item in results], [
            "already_stock_ordered", "auto_order_succeeded", "native_stock_failed", "auto_order_succeeded",
        ])
        self.assertIn("Not enough stock", results[2]["message"])
        self.assertTrue(all(item["success"] for item in self.order_native()))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4, 3])

    def test_lost_response_blocks_new_worker_and_changed_stock_before_unlocking(self):
        self.driver.execute_script("nativeModes[3]='reject'")
        results = self.order_native()
        self.assertEqual(results[2]["outcome"], "native_stock_uncertain")
        self.driver.execute_script("addSizeToDesign(3)")
        with mock.patch.object(worker, "_unlock_current_order_for_auto_ordering") as unlock, \
             mock.patch.object(worker, "_open_target_order_with_refresh") as open_order:
            retry = worker._run_order_with_driver(self.driver, "5000001")
        self.assertFalse(retry[0]["success"])
        unlock.assert_not_called()
        open_order.assert_not_called()
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])

    def test_timeout_stops_without_automatic_retry(self):
        self.driver.execute_script("nativeModes[3]='timeout'")
        with mock.patch.object(native, "REQUEST_TIMEOUT_SECONDS", 0.1):
            results = self.order_native()
        self.assertEqual(results[2]["outcome"], "native_stock_uncertain")
        self.assertIsNotNone(native.recovery_block("5000001"))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])

    def test_response_without_persisted_stock_is_not_success_and_is_not_repeated(self):
        self.driver.execute_script("nativeModes[3]='not-saved'")
        results = self.order_native()
        self.assertEqual(results[2]["outcome"], "native_stock_not_verified")
        self.assertFalse(results[2]["success"])
        self.assertFalse(self.order_native()[2]["success"])
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])

    def test_locked_hidden_disabled_manual_and_add_box_controls_are_excluded(self):
        self.driver.execute_script("""
          document.querySelector('#design-2 .order-goods').disabled=true;
          document.querySelector('#design-3 .order-goods').classList.add('ng-hide');
          const add=document.createElement('button'); add.setAttribute('ng-click','orderGoodsAddBox(provider);');
          add.textContent='Add Box'; document.getElementById('design-3').append(add);
        """)
        results = self.order_native()
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [4])
        self.assertEqual(results[1]["outcome"], "order_goods_locked")
        self.assertFalse(results[2]["success"])

    def test_durable_receipt_is_required_before_any_native_submission(self):
        with mock.patch.object(native, "_save", side_effect=OSError("disk full")):
            results = self.order_native()
        self.assertTrue(all(not item["success"] for item in results))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [])

    def test_no_native_service_never_falls_back_to_serial_clicks(self):
        self.driver.execute_script("delete inventoryService.orderGoodsSupplynet")
        results = self.order_native()
        self.assertTrue(all(not item["success"] for item in results[1:]))
        self.assertTrue(all(item["outcome"] == "native_stock_not_sent" for item in results[1:]))
        self.assertIn("service is not ready", results[1]["message"])
        state = self.driver.execute_script("return stockFixtureState()")
        self.assertEqual(state["clicks"], [])
        self.assertEqual(state["legacyClicks"], 0)

    def test_dropped_worker_connection_preserves_durable_reservation(self):
        execute = self.driver.execute_script

        def disconnected(script, *args):
            if script == native._script() and args[0] == "status":
                raise worker.TimeoutException("Simulated disconnected worker")
            return execute(script, *args)

        with mock.patch.object(self.driver, "execute_script", side_effect=disconnected):
            results = self.order_native()
        self.assertEqual([item["outcome"] for item in results[1:]], ["native_stock_uncertain"] * 3)
        # A fresh worker profile has no session receipt. Disk receipts must
        # still stop it even if CRM has since changed the quantities.
        self.driver.execute_script("sessionStorage.removeItem('crm-order-all-native:5000001'); addSizeToDesign(3)")
        self.assertTrue(all(not item["success"] for item in self.order_native()))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])

    def test_stock_changed_after_preflight_is_not_submitted(self):
        execute = self.driver.execute_script

        def changed(script, *args):
            if script == native._script() and args[0] == "start":
                execute("addSizeToDesign(3)")
            return execute(script, *args)

        with mock.patch.object(self.driver, "execute_script", side_effect=changed):
            results = self.order_native()
        self.assertTrue(all(not item["success"] for item in results[1:]))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [])
        self.assertIsNone(native.recovery_block("5000001"))

    def test_duplicate_design_ids_or_wrong_order_stop_before_submission(self):
        for change in ("resource.designs[2].id=resource.designs[1].id", "resource.id='5000002'"):
            with self.subTest(change=change):
                self.driver.refresh()
                self.driver.execute_script(change)
                results = self.order_native()
                self.assertTrue(all(not item["success"] for item in results))
                self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [])

    def test_removed_designs_and_manual_stock_are_excluded(self):
        self.driver.execute_script("""
          resource.designs[2].crudAction='d';
          document.querySelectorAll('#main-header-design-tabs button')[2].remove();
        """)
        results = self.order_native()
        self.assertTrue(all(item["success"] for item in results))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 4])

    def test_missing_supplier_is_uncertain_and_cannot_be_retried_automatically(self):
        self.driver.execute_script("nativeModes[3]='unconfirmed'")
        results = self.order_native()
        self.assertEqual(results[2]["outcome"], "native_stock_uncertain")
        self.assertTrue(all(not item["success"] for item in self.order_native()))
        self.assertEqual(self.driver.execute_script("return stockFixtureState().clicks"), [2, 3, 4])

    def test_waits_for_all_design_inventories_before_starting_requests(self):
        self.driver.execute_script("""
          const providers=inventoryScopes[2].providers;
          inventoryScopes[2].providers=[];
          setTimeout(()=>{inventoryScopes[2].providers=providers;},100);
        """)
        self.assertTrue(all(item["success"] for item in self.order_native()))
        state = self.driver.execute_script("return stockFixtureState()")
        self.assertEqual(state["events"][:3], ["start:2", "start:3", "start:4"])


if __name__ == "__main__":
    unittest.main()
