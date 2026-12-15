"""Offline CRM list highlighting and native selection; no live orders/server."""

import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "crm-order-dark-mode-extension"
sys.path.insert(0, str(ROOT / "workers"))
import crm_unlock_orders  # noqa: E402


class RushListBrowserTests(unittest.TestCase):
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

        fixture = (ROOT / "tests/fixtures/crm_rush_list.html").read_bytes()
        selection_fixture = (ROOT / "tests/fixtures/crm_select_applicable.html").read_bytes()

        class FixtureHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlsplit(self.path)
                is_selection = url.path == "/report/select-applicable" or parse_qs(url.query).get("fixture") == ["selection"]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(selection_fixture if is_selection else fixture)

            def log_message(self, *_args):
                pass

        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)
        cls.http_thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.http_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_port}"
        artifact_dir = ROOT / "runtime/debug/rush_list_tests"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        cls.profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=artifact_dir)
        cls.addClassCleanup(cls.profile.cleanup)
        options = webdriver.ChromeOptions()
        for arg in ("--headless=new", "--disable-background-networking", "--disable-gpu", "--no-sandbox", "--window-size=1100,1000"):
            options.add_argument(arg)
        options.add_argument(f"--user-data-dir={cls.profile.name}")
        cls.driver = webdriver.Chrome(service=Service(driver_path), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def show_list(self, day=30, route="/report/967", hour=12, minute=0):
        self.driver.get(self.base_url + route)
        self.driver.execute_script("localStorage.removeItem('fixture-extension:crmListHideIssues');")
        self.load_list_tools(day, hour, minute)

    def load_list_tools(self, day, hour, minute):
        self.driver.execute_script("""
            window.RealDate = Date;
            window.fixtureNow = new RealDate(2026, 9, arguments[0], arguments[1], arguments[2]).getTime();
            window.Date = class extends RealDate {
                constructor(...args) { super(...(args.length ? args : [window.fixtureNow])); }
                static now() { return window.fixtureNow; }
            };
            window.fixtureRefreshTimers = [];
            const realSetTimeout = window.setTimeout.bind(window);
            window.setTimeout = (callback, delay, ...args) => {
                if (delay > 60000) {
                    fixtureRefreshTimers.push({callback, delay});
                    return 0;
                }
                return realSetTimeout(callback, delay, ...args);
            };
            const style = document.createElement('style');
            style.textContent = arguments[3];
            document.head.append(style);
        """, day, hour, minute, (EXTENSION / "rush-list-highlight.css").read_text(encoding="utf-8"))
        self.driver.execute_script((EXTENSION / "rush-list-highlight.js").read_text(encoding="utf-8"))
        self.driver.execute_async_script("requestAnimationFrame(() => requestAnimationFrame(arguments[0]));")

    def highlighted(self):
        return self.driver.execute_script("return [...document.querySelectorAll('.crm-list-rush')].map(row => row.id).sort();")

    def wait_for_rows(self, ids):
        WebDriverWait(self.driver, 5).until(lambda _: self.highlighted() == sorted(ids))

    def test_sales_review_shortcut_applies_the_native_status_to_the_current_selection(self):
        self.show_list(route="/report/select-applicable?sales-review=1")
        self.driver.execute_script("""
            sessionStorage.removeItem('fixture-saved-statuses');
            const style = document.createElement('style');
            style.textContent = arguments[0];
            document.head.append(style);
        """, (EXTENSION / "order-qol.css").read_text(encoding="utf-8"))
        selector = (By.CSS_SELECTOR, "#preview-pane .crm-order-sales-reviewed")
        wait = WebDriverWait(self.driver, 5)
        button = wait.until(lambda d: d.find_element(*selector))
        self.assertEqual(button.text, "✓")
        self.assertIn(button.value_of_css_property("background-color"), ("rgb(88, 211, 109)", "rgba(88, 211, 109, 1)"))
        toggle = self.driver.find_element(By.CSS_SELECTOR, "#preview-pane .dropdown-toggle")
        self.assertFalse(toggle.is_displayed())
        apply = self.driver.find_element(By.CSS_SELECTOR, '#preview-pane [ng-click="orderStatusApplyController.apply()"]')
        self.assertAlmostEqual(button.rect["x"] + button.rect["width"], apply.rect["x"], delta=1)
        self.driver.execute_script("arguments[0].click();", button)
        self.assertEqual(self.driver.execute_script("return fixtureStatusRequests;"), [])

        self.driver.find_element(By.CSS_SELECTOR, "#tan-one td:last-child").click()
        self.driver.find_element(By.ID, "order-status-apply-input").send_keys("unlock")
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, "#preview-pane [uib-typeahead-popup] a")).click()
        self.assertTrue(apply.is_enabled())
        wait.until(lambda d: d.find_element(*selector).is_enabled())
        button.click()
        feedback = (By.CSS_SELECTOR, '#preview-pane [ng-show="orderStatusApplyController.statusMessage"]')
        wait.until(lambda d: d.find_element(*feedback).text == "Status updated to include Sales Reviewed")
        self.assertEqual(self.driver.execute_script("return fixtureStatusRequests;"),
                         [{"status": "Sales Reviewed", "ids": ["1234601"]}])
        self.assertEqual(self.selected_order_ids(), ["1234601"])
        self.assertTrue(apply.is_displayed())

        self.driver.execute_script("""
            document.querySelector('#purple').dispatchEvent(new MouseEvent('click', {bubbles:true, ctrlKey:true}));
        """)
        wait.until_not(lambda d: d.find_elements(By.CSS_SELECTOR, "#preview-pane.loading"))
        wait.until(lambda d: d.find_element(*selector).is_enabled())
        button.click()
        wait.until(lambda d: d.find_element(*feedback).text == "Status updated to include Sales Reviewed")
        self.assertEqual(self.driver.execute_script("return [fixtureStatusRequests.at(-1), fixtureStatusConfirmations, fixtureMessages];"),
                         [{"status": "Sales Reviewed", "ids": ["1234601", "1234611"]}, 1, []])
        self.driver.refresh()
        self.assertEqual(self.driver.execute_script("return JSON.parse(sessionStorage.getItem('fixture-saved-statuses'));"),
                         {"1234601": "Sales Reviewed", "1234611": "Sales Reviewed"})

    def test_sales_review_auto_confirmation_requires_the_shortcut_and_a_matching_prompt(self):
        wait = WebDriverWait(self.driver, 5)
        for status, count in [("Stock Auto Ordering Unlocked", 3), ("Sales Reviewed", 4), ("Sales Reviewed", 3)]:
            with self.subTest(status=status, count=count):
                self.show_list(route="/report/select-applicable?sales-review=1")
                self.driver.execute_script("""
                    sessionStorage.removeItem('fixture-saved-statuses');
                    fixtureConfirmationText = 'Are you sure you want to apply the "' + arguments[0] +
                        '" status to ' + arguments[1] + ' orders?';
                """, status, count)
                if status == "Sales Reviewed" and count == 3:
                    self.driver.execute_script("document.querySelector('order-status-apply .dropdown > ul li:first-child a').click();")
                    self.driver.find_element(By.CSS_SELECTOR, '#preview-pane [ng-click="orderStatusApplyController.apply()"]').click()
                else:
                    self.driver.find_element(By.CSS_SELECTOR, "#preview-pane .crm-order-sales-reviewed").click()
                modal = wait.until(lambda d: d.find_element(By.CSS_SELECTOR, "#status-confirmation.in"))
                self.driver.execute_async_script("requestAnimationFrame(() => requestAnimationFrame(arguments[0]));")
                self.assertTrue(modal.is_displayed())
                self.assertEqual(self.driver.execute_script("return [fixtureStatusConfirmations, sessionStorage.getItem('fixture-saved-statuses')];"),
                                 [0, None])

    def test_sales_review_shortcut_requires_the_native_status_choice(self):
        self.show_list(route="/app?fixture=selection&sales-review=1#/reports/orders")
        wait = WebDriverWait(self.driver, 5)
        selector = (By.CSS_SELECTOR, "#preview-pane .crm-order-sales-reviewed")
        button = wait.until(lambda d: d.find_element(*selector))
        self.driver.execute_script("""
            document.querySelector('order-status-apply .dropdown > ul li:last-child a').click();
            fixtureRejectStatusChoice = true;
        """)
        button.click()
        self.assertIn("CRM could not select Sales Reviewed", self.driver.find_element(By.CSS_SELECTOR, "#preview-pane [role=status]").text)
        self.assertEqual(self.driver.execute_script("return fixtureStatusRequests;"), [])
        self.driver.execute_script("document.querySelector('order-status-apply').hidden = true;")
        wait.until_not(lambda d: d.find_elements(*selector))
        self.driver.execute_script("document.querySelector('order-status-apply').hidden = false;")
        wait.until(lambda d: d.find_element(*selector))
        self.driver.execute_script("location.hash = '#/order/1234567';")
        wait.until_not(lambda d: d.find_elements(*selector))

    def test_friday_highlights_the_fulfillment_field_and_overrides_striped_cells(self):
        self.show_list()
        self.assertEqual(self.highlighted(), ["attribute", "bound", "card", "due-column", "monday"])
        color = self.driver.execute_script("return getComputedStyle(document.querySelector('#monday td')).backgroundColor;")
        self.assertEqual(color, "rgb(34, 236, 72)")
        self.assertTrue(self.driver.execute_script("return document.querySelector('#native').classList.contains('native-green');"))
        self.assertFalse(self.driver.execute_script("return document.documentElement.classList.contains('crm-order-dark-mode');"))

    def test_other_weekdays_and_order_pages_keep_their_existing_colors(self):
        for day, route in [(29, "/report/967"), (33, "/report/967"), (30, "/order/1234567"), (30, "/app#/order/1234567")]:
            with self.subTest(day=day, route=route):
                self.show_list(day, route)
                self.assertEqual(self.highlighted(), [])

    def test_live_text_changes_and_reused_rows_remove_stale_highlights(self):
        self.show_list()
        self.driver.execute_script("""
            document.querySelector('#monday .due').firstChild.data = '11/03/2026';
            document.querySelector('#card .due').textContent = '2026-11-03';
            document.querySelector('#attribute').setAttribute('data-fulfillment-date', '2026-11-03');
        """)
        self.wait_for_rows(["bound", "due-column"])
        self.driver.execute_script("document.querySelector('#tuesday td:last-child').textContent = '11/02/2026';")
        self.wait_for_rows(["bound", "due-column"])
        self.driver.execute_script("document.querySelector('#tuesday td:nth-child(2)').textContent = '10/30/2026';")
        self.wait_for_rows(["bound", "due-column", "tuesday"])
        self.driver.execute_script("document.querySelector('#bound span[ng-bind*=scheduledPrintDate]').textContent = '11/02/2026';")
        self.wait_for_rows(["due-column", "tuesday"])

    def test_new_rows_and_embedded_route_navigation_refresh_without_reloading(self):
        self.show_list(route="/app#/reports/orders")
        self.driver.execute_script("""
            const row = document.createElement('div');
            row.id = 'added';
            row.className = 'report-row';
            row.innerHTML = '<a href="/order/1234599">1234599</a> Production Date: 10/30/2026 Due Date: 11/02/2026';
            document.body.append(row);
        """)
        self.wait_for_rows(["added", "attribute", "bound", "card", "due-column", "monday"])
        self.driver.execute_script("location.hash = '#/order/1234567';")
        self.wait_for_rows([])
        self.driver.execute_script("location.hash = '#/reports/orders';")
        self.wait_for_rows(["added", "attribute", "bound", "card", "due-column", "monday"])

    def test_date_rollover_removes_only_extension_highlights(self):
        self.show_list()
        self.driver.execute_script("fixtureNow = new RealDate(2026, 9, 31, 0, 1).getTime(); window.dispatchEvent(new Event('focus'));")
        self.wait_for_rows(["tuesday"])
        self.assertEqual(self.driver.execute_script("return getComputedStyle(document.querySelector('#native td')).backgroundColor;"), "rgb(34, 236, 72)")

    def test_cutoff_timer_highlights_tuesday_and_wednesday_production_due_thursday(self):
        self.show_list(day=27, hour=12, minute=59)
        self.assertEqual(self.highlighted(), [])
        self.assertEqual(self.driver.execute_script("return fixtureRefreshTimers[0].delay;"), 60050)
        self.driver.execute_script("""
            fixtureNow = new RealDate(2026, 9, 27, 13).getTime();
            fixtureRefreshTimers.shift().callback();
        """)
        self.wait_for_rows(["cutoff-today", "cutoff-tomorrow"])
        for row_id in ["cutoff-today", "cutoff-tomorrow"]:
            self.assertEqual(self.driver.execute_script(
                "return getComputedStyle(document.querySelector('#' + arguments[0] + ' td')).backgroundColor;", row_id
            ), "rgb(34, 236, 72)")
        self.driver.execute_script("""
            fixtureNow = new RealDate(2026, 9, 28, 0, 0, 1).getTime();
            fixtureRefreshTimers.shift().callback();
        """)
        self.wait_for_rows([])

    def test_cutoff_and_midnight_timers_preserve_friday_and_weekend_rules(self):
        self.show_list(day=29)
        self.assertEqual(self.highlighted(), [])
        friday_rows = ["attribute", "bound", "card", "due-column", "monday"]
        for day, hour, expected in [
            (29, 13, friday_rows + ["wrong-production"]), (30, 0, friday_rows),
            (30, 13, friday_rows + ["friday-cutoff", "tuesday"]),
            (31, 0, ["tuesday"]), (31, 13, ["tuesday"]),
            (32, 0, ["tuesday"]), (32, 13, ["tuesday"]), (33, 0, [])
        ]:
            with self.subTest(day=day, hour=hour):
                delay, expected_delay = self.driver.execute_script("""
                    const boundary = new RealDate(2026, 9, arguments[0], arguments[1]).getTime();
                    return [fixtureRefreshTimers[0].delay, boundary - fixtureNow + 50];
                """, day, hour)
                self.assertEqual(delay, expected_delay)
                self.driver.execute_script("""
                    fixtureNow = new RealDate(2026, 9, arguments[0], arguments[1], 0, 1).getTime();
                    fixtureRefreshTimers.shift().callback();
                """, day, hour)
                self.wait_for_rows(expected)

    def test_both_weekend_days_require_monday_production_and_tuesday_fulfillment(self):
        for day in [31, 32]:
            with self.subTest(day=day):
                self.show_list(day)
                self.assertEqual(self.highlighted(), ["tuesday"])
                self.driver.execute_script("document.querySelector('#tuesday td:nth-child(2)').textContent = '10/30/2026';")
                self.wait_for_rows([])

    def test_group_headers_supply_production_dates_without_crossing_groups(self):
        self.show_list(31, "/report/select-applicable")
        self.assertEqual(self.highlighted(), ["weekend-rush"])
        self.driver.execute_script("document.querySelector('#weekend-rush').setAttribute('data-production-date', '2026-11-03');")
        self.wait_for_rows([])
        self.driver.execute_script("document.querySelector('#weekend-rush').removeAttribute('data-production-date');")
        self.wait_for_rows(["weekend-rush"])
        self.driver.execute_script("document.querySelector('#monday-group td').textContent = 'Production Date: 2026-11-03 | Total - 8';")
        self.wait_for_rows([])
        self.driver.execute_script("document.querySelector('#monday-group td').textContent = 'Production Date: 2026-11-02 | Total - 8';")
        self.wait_for_rows(["weekend-rush"])

    def order_paint(self, row_id):
        return self.driver.execute_script("""
            const row = document.getElementById(arguments[0]);
            const preview = row.nextElementSibling;
            return [row, ...row.cells, preview, ...preview.cells].map(element => {
                const style = getComputedStyle(element);
                return [style.backgroundColor, style.color, style.borderLeftColor, style.borderLeftWidth];
            });
        """, row_id)

    def test_rush_highlight_fills_the_order_and_its_preview_over_tan_and_purple(self):
        for status in ["#f3c49c", "#86209f"]:
            with self.subTest(status=status):
                self.show_list(31, "/report/select-applicable")
                self.driver.execute_script("""
                    const row = document.querySelector('#weekend-rush');
                    row.style.backgroundColor = row.nextElementSibling.style.backgroundColor = arguments[0];
                """, status)
                self.assertTrue(all(paint[0] == "rgb(34, 236, 72)" for paint in self.order_paint("weekend-rush")))
                self.assertEqual(self.order_paint("tan-one")[0][0], "rgb(243, 196, 156)")
                self.assertEqual(self.order_paint("tan-one")[-2][0], "rgb(243, 196, 156)")

    def test_manual_selection_uses_native_colors_and_marker_then_restores_green(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.find_element(By.CSS_SELECTOR, "#tan-one td:last-child").click()
        native_selection = self.order_paint("tan-one")
        WebDriverWait(self.driver, 5).until(lambda _: not self.driver.find_elements(By.CSS_SELECTOR, "#preview-pane.loading"))
        self.driver.find_element(By.CSS_SELECTOR, "#weekend-rush td:last-child").click()
        self.assertEqual(self.order_paint("weekend-rush"), native_selection)
        self.assertEqual(self.highlighted(), ["weekend-rush"])
        self.assertEqual(self.selected_order_ids(), ["1234606"])
        WebDriverWait(self.driver, 5).until(lambda _: not self.driver.find_elements(By.CSS_SELECTOR, "#preview-pane.loading"))
        self.driver.execute_script("document.querySelector('#weekend-rush').dispatchEvent(new MouseEvent('click', {bubbles:true, ctrlKey:true, metaKey:true}));")
        self.assertEqual(self.selected_order_ids(), [])
        self.assertTrue(all(paint[0] == "rgb(34, 236, 72)" for paint in self.order_paint("weekend-rush")))

    def test_stock_issue_rush_orders_keep_status_colors_and_both_buttons_exclude_them(self):
        expected = ["1234601", "1234603", "1234605", "1234606", "1234611"]
        for day, hour, action in [
            (31, 12, self.select_applicable), (31, 12, self.open_applicable),
            (30, 13, self.select_applicable), (30, 13, self.open_applicable)
        ]:
            with self.subTest(day=day, hour=hour, action=action.__name__):
                self.show_list(day, "/report/select-applicable", hour=hour)
                self.assertEqual(self.highlighted(), ["weekend-rush"])
                self.assertEqual(self.order_paint("stock-issue-rush")[0][0], "rgb(98, 187, 192)")
                self.assertEqual(self.order_paint("stock-issue-rush")[-2][0], "rgb(98, 187, 192)")
                self.assertIn("1234613", self.selected_order_ids())
                action()
                self.assertEqual(self.selected_order_ids(), expected)
                self.assertEqual(self.highlighted(), ["weekend-rush"])
                for row_id in ["stock-issue-rush", "selected-stock-issue-rush"]:
                    self.assertEqual(self.order_paint(row_id)[0][0], "rgb(98, 187, 192)")
                    self.assertEqual(self.order_paint(row_id)[-2][0], "rgb(98, 187, 192)")
                messages = self.driver.execute_script("return fixtureMessages;")
                self.assertEqual(messages, [] if action == self.select_applicable else [
                    {"type": "crm-list:open-orders", "orderIds": expected}
                ])

    def test_changing_a_selected_rush_order_to_stock_issue_removes_highlight_and_eligibility(self):
        self.show_list(31, "/report/select-applicable")
        self.assertEqual(self.select_applicable(), "5 orders selected")
        self.driver.execute_script("""
            const row = document.querySelector('#weekend-rush');
            row.style.backgroundColor = row.nextElementSibling.style.backgroundColor = '#62bbc0';
            row.style.opacity = row.nextElementSibling.style.opacity = '.5';
        """)
        self.wait_for_rows([])
        self.assertEqual(self.open_applicable(), "4 selected · 4 tabs opened")
        expected = ["1234601", "1234603", "1234605", "1234611"]
        self.assertEqual(self.selected_order_ids(), expected)
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [
            {"type": "crm-list:open-orders", "orderIds": expected}
        ])
        self.assertEqual(self.order_paint("weekend-rush")[0][0], "rgb(98, 187, 192)")
        self.assertEqual(self.order_paint("weekend-rush")[-2][0], "rgb(98, 187, 192)")
        self.driver.execute_script("""
            const row = document.querySelector('#weekend-rush');
            row.style.backgroundColor = row.nextElementSibling.style.backgroundColor = '#f3c49c';
            row.style.opacity = row.nextElementSibling.style.opacity = '1';
        """)
        self.wait_for_rows(["weekend-rush"])
        self.assertEqual(self.select_applicable(), "5 orders selected")

    def selected_order_ids(self):
        return self.driver.execute_script("return [...fixtureSelection].sort();")

    def run_list_action(self, button_id):
        button = self.driver.find_element(By.ID, button_id)
        button.click()
        WebDriverWait(self.driver, 8).until(lambda _: not button.get_property("disabled"))
        return self.driver.find_element(By.CSS_SELECTOR, "#crm-select-applicable-controls [role='status']").text

    def open_applicable(self):
        return self.run_list_action("crm-open-applicable-button")

    def select_applicable(self):
        return self.run_list_action("crm-select-applicable-button")

    def test_buttons_are_adjacent_below_options_opposite_title_and_only_on_list_routes(self):
        self.show_list(31, "/app?fixture=selection#/report/967")
        positions = self.driver.execute_script("""
            const rect = selector => { const r = document.querySelector(selector).getBoundingClientRect(); return {left:r.left, right:r.right, top:r.top, bottom:r.bottom}; };
            return {open:rect('#crm-open-applicable-button'), select:rect('#crm-select-applicable-button'), title:rect('.dashhead-title'), options:rect('#advanceUserOptionsListForm')};
        """)
        self.assertGreaterEqual(positions["open"]["top"], positions["options"]["bottom"])
        self.assertGreater(positions["open"]["left"], positions["title"]["right"])
        self.assertLess(positions["open"]["right"], positions["select"]["left"])
        self.assertEqual(positions["open"]["top"], positions["select"]["top"])
        self.assertEqual(positions["select"]["right"], positions["options"]["right"])
        self.assertEqual(self.driver.find_element(By.ID, "crm-open-applicable-button").text, "Open Applicable")
        self.assertEqual(self.driver.find_element(By.ID, "crm-select-applicable-button").text, "Select Applicable")
        groups = self.driver.execute_script("""
            return [...document.querySelectorAll('#crm-select-applicable-controls [role=group]')].map(group =>
                [...group.querySelectorAll('button')].map(button => {
                    const style = getComputedStyle(button);
                    return [button.textContent, style.backgroundColor, style.color];
                }));
        """)
        self.assertEqual(groups, [
            [["Open Stock Issues", "rgb(70, 118, 124)", "rgb(255, 255, 255)"],
             ["Open Copyrights", "rgb(96, 34, 35)", "rgb(255, 255, 255)"],
             ["Open Design Issues", "rgb(25, 57, 92)", "rgb(255, 255, 255)"],
             ["Open All Issues", "rgb(28, 168, 221)", "rgb(255, 255, 255)"]],
            [["Open Selected", "rgb(245, 230, 66)", "rgb(0, 0, 0)"],
             ["Open Applicable", "rgb(28, 168, 221)", "rgb(255, 255, 255)"],
             ["Select Applicable", "rgb(28, 168, 221)", "rgb(255, 255, 255)"]]
        ])
        self.driver.execute_script("location.hash = '#/order/1234601';")
        WebDriverWait(self.driver, 5).until(lambda _: not self.driver.find_elements(By.ID, "crm-select-applicable-controls"))
        self.driver.execute_script("location.hash = '#/report/967';")
        WebDriverWait(self.driver, 5).until(lambda _: len(self.driver.find_elements(By.ID, "crm-select-applicable-controls")) == 1)

    def test_quick_previews_apply_only_the_two_preview_changes(self):
        self.show_list(31, "/report/select-applicable")
        button = self.driver.find_element(By.ID, "crm-list-preview-button")
        self.assertEqual(button.text, "")
        self.assertEqual(button.get_attribute("aria-pressed"), "false")
        self.assertEqual(button.accessible_name, "Design previews and customer artwork")
        self.assertTrue(button.find_element(By.CSS_SELECTOR, "svg").is_displayed())
        dropdown = self.driver.find_element(By.CSS_SELECTOR, "#advanceUserOptionsListForm [data-toggle=dropdown]")
        self.assertGreaterEqual(button.rect["x"], dropdown.rect["x"] + dropdown.rect["width"] - 1)
        self.driver.execute_script("""
            document.querySelector('[name="proofPreviews"]').checked = true;
            document.querySelector('[name="sizes"]').checked = true;
        """)
        original_selection = self.selected_order_ids()
        for pressed in ("true", "false"):
            button.click()
            WebDriverWait(self.driver, 5).until(lambda _: button.get_attribute("aria-pressed") == pressed)
            self.assertEqual(button.text, "")
            self.assertEqual(button.value_of_css_property("background-color"),
                             "rgba(28, 168, 221, 1)" if pressed == "true" else "rgba(0, 0, 0, 0)")
            self.assertEqual(button.value_of_css_property("border-top-style"), "solid")
            preview = self.driver.find_element(By.CSS_SELECTOR, "#tan-one + .image-preview td")
            self.assertEqual(preview.text, "Design preview" if pressed == "true" else "")
        self.assertEqual(self.driver.execute_script("return fixturePreviewApplies;"), [
            ["proofPreviews", "designPreviews", "customerArtwork", "sizes", "enlargePreviews"],
            ["proofPreviews", "sizes", "enlargePreviews"],
        ])
        self.assertEqual(self.selected_order_ids(), original_selection)
        self.assertEqual(self.driver.execute_script("return [fixtureClicks, fixtureMessages];"), [[], []])

    def test_quick_previews_follow_native_options_and_the_current_report(self):
        route = "/app?fixture=selection#/report/967"
        self.driver.get(self.base_url + route)
        self.driver.execute_script("""
            document.querySelector('[name="designPreviews"]').defaultChecked = true;
            document.querySelector('[name="customerArtwork"]').defaultChecked = true;
        """)
        self.load_list_tools(31, 12, 0)
        wait = WebDriverWait(self.driver, 5)
        button = self.driver.find_element(By.ID, "crm-list-preview-button")
        self.assertEqual(button.get_attribute("aria-pressed"), "true")
        self.driver.find_element(By.CSS_SELECTOR, "#advanceUserOptionsListForm [data-toggle=dropdown]").click()
        self.driver.find_element(By.NAME, "customerArtwork").click()
        wait.until(lambda _: button.get_attribute("aria-pressed") == "mixed")
        self.assertEqual(button.value_of_css_property("border-top-style"), "dashed")
        self.driver.execute_script("document.querySelector('#advanceUserOptionsListForm').classList.add('disabled');")
        wait.until(lambda _: not button.is_enabled())
        self.assertEqual(self.driver.execute_script("return fixturePreviewApplies;"), [])
        self.driver.execute_script("document.querySelector('#advanceUserOptionsListForm').classList.remove('disabled');")
        wait.until(lambda _: button.is_enabled())
        button.click()
        wait.until(lambda _: button.get_attribute("aria-pressed") == "true")
        self.assertEqual(self.driver.execute_script("return fixturePreviewApplies;"), [
            ["designPreviews", "customerArtwork", "enlargePreviews"],
        ])

        self.driver.execute_script("location.hash = '#/order/1234601';")
        wait.until(lambda d: not d.find_elements(By.ID, "crm-list-preview-button"))
        self.driver.execute_script("location.hash = '#/report/967';")
        button = wait.until(lambda d: d.find_element(By.ID, "crm-list-preview-button"))
        self.assertEqual(button.get_attribute("aria-pressed"), "true")

    def test_print_area_notes_toggle_keeps_artwork_and_other_columns_in_view(self):
        self.show_list(29, "/app?fixture=selection#/report/967")
        self.driver.execute_script("""
            const table = document.querySelector('#report-table');
            table.style.whiteSpace = 'nowrap';
            table.innerHTML = `
                <thead><tr><th>Order ID</th>
                    <th data-column-name="printAreaNotes"><a href="?sort=printAreaNotes">Notes - Print Area</a></th>
                    <th>Quantity</th><th>Notes</th>
                </tr></thead>
                <tbody>
                    <tr id="production"><td colspan="26">Production Date: 2026-12-14</td></tr>
                    <tr class="selectable" data-id="1234601">
                        <td><a href="/order/1234601">1234601</a></td>
                        <td id="print-notes"><strong>FRONT</strong> ${'Long print instructions. '.repeat(200)}</td>
                        <td id="quantity">1</td><td id="order-notes">Order notes</td>
                    </tr>
                    <tr class="image-preview"><td colspan="26">
                        <div style="display:flex"><span style="width:70%">Design Studio</span><span id="artwork">Customer Artwork</span></div>
                    </td></tr>
                </tbody>`;
            table.closest('#report-container').addEventListener('keydown', event => {
                if (event.key === ' ' || event.key === 'Enter') event.preventDefault();
            });
        """)
        wait = WebDriverWait(self.driver, 5)
        button_selector = (By.CSS_SELECTOR, ".crm-list-print-notes-toggle")
        button = wait.until(lambda d: d.find_element(*button_selector))
        self.assertEqual(button.accessible_name, "Notes - Print Area")
        self.assertEqual(button.get_attribute("aria-pressed"), "false")
        self.assertEqual(button.value_of_css_property("text-decoration-line"), "none")
        notes = self.driver.find_element(By.ID, "print-notes")
        artwork = self.driver.find_element(By.ID, "artwork")
        visible_width = self.driver.execute_script("return window.innerWidth;")
        self.assertGreater(artwork.rect["x"], visible_width)
        original_width = notes.rect["width"]

        url = self.driver.current_url
        button.click()
        wait.until(lambda _: button.get_attribute("aria-pressed") == "true")
        self.assertEqual(button.value_of_css_property("text-decoration-line"), "line-through")
        self.assertEqual(notes.value_of_css_property("content-visibility"), "hidden")
        self.assertLess(notes.rect["width"], original_width)
        self.assertLess(artwork.rect["x"] + artwork.rect["width"], visible_width)
        self.assertEqual(self.driver.current_url, url)
        self.assertTrue(self.driver.find_element(By.ID, "production").is_displayed())
        self.assertEqual(self.driver.find_element(By.ID, "order-notes").text, "Order notes")
        self.assertEqual(self.driver.find_element(By.ID, "quantity").rect["x"],
                         self.driver.find_element(By.CSS_SELECTOR, "#report-table th:nth-child(3)").rect["x"])

        self.driver.execute_script("""
            document.querySelector('#report-table tbody').insertAdjacentHTML('beforeend',
                '<tr class="selectable" data-id="1234602"><td>1234602</td><td id="new-notes">New print notes</td><td>2</td><td>Other notes</td></tr>');
        """)
        new_notes = self.driver.find_element(By.ID, "new-notes")
        wait.until(lambda _: new_notes.value_of_css_property("content-visibility") == "hidden")
        button.send_keys(Keys.SPACE)
        wait.until(lambda _: button.get_attribute("aria-pressed") == "false")
        self.assertEqual(new_notes.value_of_css_property("content-visibility"), "visible")
        self.assertEqual(notes.value_of_css_property("content-visibility"), "visible")

        button.send_keys(Keys.ENTER)
        wait.until(lambda _: button.get_attribute("aria-pressed") == "true")
        self.driver.execute_script("location.hash = '#/order/1234601';")
        wait.until(lambda d: not d.find_elements(*button_selector))
        self.assertEqual(notes.value_of_css_property("content-visibility"), "visible")
        self.driver.execute_script("location.hash = '#/report/967';")
        button = wait.until(lambda d: d.find_element(*button_selector))
        self.assertEqual(button.get_attribute("aria-pressed"), "false")

    def test_eye_shows_only_applicable_rows_and_restores_the_report_view(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("""
            const invalid = document.querySelector('#tan-one').cloneNode(true);
            invalid.id = 'mismatched-link';
            invalid.dataset.id = '1234698';
            document.querySelector('#report-table tbody').append(invalid);
        """)
        eye = self.driver.find_element(By.CSS_SELECTOR, ".dashhead-title > #crm-list-hide-issues-button")
        count = self.driver.find_element(By.CSS_SELECTOR, "#crm-list-hide-issues-button + #crm-list-hidden-issues-count")
        original_selection = self.selected_order_ids()

        def visible_orders():
            rows = self.driver.find_elements(By.CSS_SELECTOR, "#report-table tr.selectable")
            return [row.get_attribute("data-id") for row in rows if row.is_displayed()]

        original_view = visible_orders()
        self.assertEqual(eye.get_attribute("aria-pressed"), "false")
        self.assertEqual(count.text, "0")
        eye.click()
        WebDriverWait(self.driver, 5).until(lambda _: eye.get_attribute("aria-pressed") == "true")
        self.assertEqual(eye.get_attribute("title"), "Show orders with issues")
        self.assertEqual(visible_orders(), ["1234601", "1234603", "1234605", "1234606", "1234611"])
        self.assertEqual(count.text, str(len(original_view) - len(visible_orders())))
        self.assertGreater(count.rect["x"], eye.rect["x"] + eye.rect["width"])
        ActionChains(self.driver).move_to_element(count).click().perform()
        self.assertEqual(eye.get_attribute("aria-pressed"), "true")
        self.assertFalse(self.driver.find_element(By.CSS_SELECTOR, "#stock-issue-rush + .image-preview").is_displayed())
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "#tan-one + .image-preview").is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "monday-group").is_displayed())
        self.assertFalse(self.driver.find_element(By.ID, "tuesday-group").is_displayed())
        self.assertEqual(self.selected_order_ids(), original_selection)
        self.assertEqual(self.driver.execute_script("return [fixtureClicks, fixtureMessages];"), [[], []])
        eye.click()
        WebDriverWait(self.driver, 5).until(lambda _: eye.get_attribute("aria-pressed") == "false")
        self.assertEqual(count.text, "0")
        self.assertEqual(visible_orders(), original_view)
        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, "#stock-issue-rush + .image-preview").is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "tuesday-group").is_displayed())

    def test_issue_only_date_group_tracks_status_changes_and_keeps_collapsed_applicable_groups(self):
        self.show_list(31, "/report/select-applicable")
        group = self.driver.find_element(By.ID, "tuesday-group")
        order = self.driver.find_element(By.ID, "wrong-group")
        self.driver.find_element(By.ID, "crm-list-hide-issues-button").click()
        wait = WebDriverWait(self.driver, 5)
        wait.until(lambda _: not group.is_displayed() and not order.is_displayed())
        count = self.driver.find_element(By.ID, "crm-list-hidden-issues-count")
        self.assertEqual(count.text, "9")
        self.assertEqual(self.run_list_action("crm-open-all-issues-button"), "9 tabs opened")
        self.assertIn("1234609", self.driver.execute_script("return fixtureMessages.at(-1).orderIds;"))

        self.driver.execute_script("arguments[0].style.cssText = 'background-color: #f3c49c; display: none';", order)
        wait.until(lambda _: group.is_displayed())
        self.assertEqual(count.text, "8")
        self.assertFalse(order.is_displayed())
        self.driver.execute_script("arguments[0].style.display = '';", order)
        wait.until(lambda _: order.is_displayed())
        self.driver.execute_script("arguments[0].style.opacity = '.5';", order)
        wait.until(lambda _: not group.is_displayed() and not order.is_displayed())

    def test_eye_filter_tracks_status_changes_and_preserves_applicable_selection(self):
        self.show_list(31, "/app?fixture=selection#/report/967")
        eye = self.driver.find_element(By.ID, "crm-list-hide-issues-button")
        eye.click()
        brown = self.driver.find_element(By.ID, "brown")
        purple = self.driver.find_element(By.ID, "purple")
        self.driver.execute_script("""
            arguments[0].style.cssText = 'background-color: #f3c49c';
            arguments[1].style.opacity = '.5';
        """, brown, purple)
        WebDriverWait(self.driver, 5).until(lambda _: brown.is_displayed() and not purple.is_displayed())
        expected = ["1234601", "1234602", "1234603", "1234605", "1234606"]
        self.assertEqual(self.select_applicable(), "5 orders selected")
        self.assertEqual(self.selected_order_ids(), expected)
        self.assertEqual(self.open_applicable(), "5 selected · 5 tabs opened")
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [
            {"type": "crm-list:open-orders", "orderIds": expected}
        ])
        self.assertEqual(self.run_list_action("crm-open-stock-issues-button"), "2 tabs opened")
        self.assertEqual(self.driver.execute_script("return fixtureMessages.at(-1).orderIds;"), ["1234612", "1234613"])
        self.assertFalse(purple.is_displayed())

        self.driver.execute_script("location.hash = '#/order/1234601';")
        WebDriverWait(self.driver, 5).until(lambda _: not self.driver.find_elements(By.ID, "crm-list-hide-issues-button"))
        self.assertTrue(purple.is_displayed())
        self.driver.execute_script("location.hash = '#/report/967';")
        eye = WebDriverWait(self.driver, 5).until(lambda _: self.driver.find_element(By.ID, "crm-list-hide-issues-button"))
        self.assertEqual(eye.get_attribute("aria-pressed"), "true")
        self.assertFalse(purple.is_displayed())
        self.driver.execute_script("document.querySelector('.dashhead-title').firstChild.data = 'Another CRM report';")
        WebDriverWait(self.driver, 5).until(lambda _: not self.driver.find_elements(By.ID, "crm-list-hide-issues-button"))
        self.assertTrue(purple.is_displayed())
        self.assertTrue(self.driver.find_element(By.ID, "crm-select-applicable-button").is_displayed())

    def test_eye_remembers_both_visibility_settings_after_refresh(self):
        self.show_list(31, "/report/select-applicable")
        wait = WebDriverWait(self.driver, 5)
        for pressed in ("true", "false"):
            with self.subTest(pressed=pressed):
                eye = self.driver.find_element(By.ID, "crm-list-hide-issues-button")
                eye.click()
                wait.until(lambda _: eye.get_attribute("aria-pressed") == pressed)
                self.driver.refresh()
                self.load_list_tools(31, 12, 0)
                eye = wait.until(lambda _: self.driver.find_element(By.ID, "crm-list-hide-issues-button"))
                self.assertEqual(eye.get_attribute("aria-pressed"), pressed)
                self.assertEqual(self.driver.find_element(By.ID, "stock-issue-rush").is_displayed(), pressed == "false")
                self.assertTrue(self.driver.find_element(By.ID, "tan-one").is_displayed())

    def test_holding_shift_selects_only_visible_applicable_orders_between_clicks(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("document.querySelector('#native-neon').before(document.querySelector('#hidden-tan'));")
        self.driver.find_element(By.ID, "crm-list-hide-issues-button").click()
        WebDriverWait(self.driver, 5).until(lambda d: not d.find_element(By.ID, "brown").is_displayed())

        outside = self.driver.find_element(By.CSS_SELECTOR, "#purple td:last-child")
        ActionChains(self.driver).key_down(Keys.CONTROL).click(outside).key_up(Keys.CONTROL).perform()
        self.assertIn("1234602", self.selected_order_ids())
        first = self.driver.find_element(By.CSS_SELECTOR, "#tan-one td:last-child")
        last = self.driver.find_element(By.CSS_SELECTOR, "#native-neon td:last-child")
        ActionChains(self.driver, duration=0).key_down(Keys.SHIFT).click(first).click(last).key_up(Keys.SHIFT).perform()

        status = self.driver.find_element(By.CSS_SELECTOR, "#crm-select-applicable-controls [role='status']")
        WebDriverWait(self.driver, 5).until(lambda _: status.text == "3 orders selected")
        expected = ["1234601", "1234603", "1234605"]
        self.assertEqual(self.selected_order_ids(), expected)
        self.assertEqual(self.driver.find_element(By.ID, "selection-count").text, "3 orders selected")
        self.assertFalse(self.driver.execute_script("return fixtureClicks.some(click => click.shiftKey);"))
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])
        self.assertEqual(self.run_list_action("crm-open-selected-button"), "3 tabs opened")
        self.assertEqual(self.driver.execute_script("return fixtureMessages.at(-1).orderIds;"), expected)

    def test_shift_range_skips_visible_issues_when_selecting_upward_across_groups(self):
        self.show_list(31, "/app?fixture=selection#/report/967")
        self.driver.execute_script("document.querySelector('#purple').before(document.querySelector('#tuesday-group'));")
        self.assertTrue(self.driver.find_element(By.ID, "pale-green").is_displayed())
        self.driver.find_element(By.CSS_SELECTOR, "#purple td:last-child").click()
        last = self.driver.find_element(By.CSS_SELECTOR, "#tan-selected td:last-child")
        ActionChains(self.driver).key_down(Keys.SHIFT).click(last).key_up(Keys.SHIFT).perform()

        status = self.driver.find_element(By.CSS_SELECTOR, "#crm-select-applicable-controls [role='status']")
        WebDriverWait(self.driver, 5).until(lambda _: status.text == "4 orders selected")
        self.assertEqual(self.selected_order_ids(), ["1234603", "1234605", "1234606", "1234611"])

    def test_other_reports_keep_native_shift_selection(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("document.querySelector('.dashhead-title').firstChild.data = 'Another CRM report';")
        first = self.driver.find_element(By.CSS_SELECTOR, "#tan-one td:last-child")
        ActionChains(self.driver).key_down(Keys.SHIFT).click(first).key_up(Keys.SHIFT).perform()

        self.assertTrue(self.driver.execute_script("return fixtureClicks.at(-1).shiftKey;"))
        self.assertIn("1234602", self.selected_order_ids())

    def test_open_selected_uses_current_native_selection_without_toggling_rows(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.find_element(By.CSS_SELECTOR, "#navy td:last-child").click()
        self.assertEqual(self.run_list_action("crm-open-selected-button"), "1 tab opened")
        self.assertEqual(self.selected_order_ids(), ["1234615"])
        self.assertEqual(self.driver.execute_script("return fixtureClicks.length;"), 1)
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [
            {"type": "crm-list:open-orders", "orderIds": ["1234615"]}
        ])

    def test_bulk_unlock_stays_on_the_report_and_verifies_held_orders_are_excluded(self):
        report = self.base_url + "/report/select-applicable"
        for scenario in ("hold on report", "hold elsewhere", "selection changed", "dry run"):
            with self.subTest(scenario=scenario):
                held_order = "9876543" if scenario == "hold elsewhere" else "1234602"
                eligible = ["1234601", "1234603"]
                if scenario == "hold elsewhere":
                    eligible.insert(1, "1234602")
                visits = []
                submitted = []

                def open_report(driver, url, _label):
                    self.assertEqual(url, report)
                    if visits:
                        submitted.extend(driver.execute_script("return fixtureUnlocks;"))
                    visits.append(url)
                    driver.get(url)
                    driver.execute_script("""
                        const [ids, changeSelection] = arguments;
                        for (const row of document.querySelectorAll('#report-table tbody tr')) {
                            if (!ids.includes(row.dataset.id)) {
                                fixtureSelection.delete(row.dataset.id);
                                row.remove();
                            }
                        }
                        const preview = document.querySelector('#preview-pane');
                        preview.classList.add('order-preview');
                        preview.style.minHeight = '140px';
                        preview.insertAdjacentHTML('beforeend', `
                            <div>Order Preview</div><input type="text" style="width: 200px">
                            <button type="button" id="unlock-status">Stock Auto Ordering Unlocked</button>
                            <button type="button" id="unlock-apply">Apply</button>`);
                        document.querySelector('#unlock-status').onclick = event => {
                            preview.querySelector('input').value = event.target.textContent;
                            if (changeSelection) {
                                fixtureSelection.delete('1234601');
                                fixtureSelection.add('1234602');
                                document.querySelector('#tan-one').classList.remove('previewPaneSelected');
                                document.querySelector('#brown').classList.add('previewPaneSelected');
                            }
                        };
                        window.fixtureUnlocks = [];
                        document.querySelector('#unlock-apply').onclick = () => {
                            preview.insertAdjacentHTML('beforeend', `<div class="modal-dialog">
                                Are you sure you want to apply?<button type="button">OK</button></div>`);
                            preview.querySelector('.modal-dialog button').onclick = event => {
                                event.target.parentElement.remove();
                                fixtureUnlocks.push([...fixtureSelection].sort());
                                for (const id of fixtureSelection) {
                                    document.querySelector(`tr[data-id="${id}"]`).remove();
                                }
                                preview.insertAdjacentHTML('beforeend',
                                    '<div>Status updated to include Stock Auto Ordering Unlocked</div>');
                            };
                        };
                        if (!ids.length) document.body.append('No orders found');
                    """, ["1234601", "1234602", "1234603"] if len(visits) == 1 else (
                        [held_order] if scenario == "hold on report" else []
                    ), scenario == "selection changed")

                with mock.patch.object(crm_unlock_orders, "safe_get_with_partial_load", side_effect=open_report), \
                     mock.patch.object(crm_unlock_orders, "safe_take_screenshot"):
                    result = crm_unlock_orders._unlock_batch_with_holds(
                        self.driver, report, scenario == "dry run", {held_order},
                    )

                self.assertEqual(result["order_ids"], eligible)
                if scenario in ("selection changed", "dry run"):
                    self.assertEqual(visits, [report])
                    self.assertEqual(self.driver.execute_script("return fixtureUnlocks;"), [])
                    self.assertEqual(result["success"], scenario == "dry run")
                    if scenario == "selection changed":
                        self.assertIn("Apply was skipped", result["order_results"][0]["message"])
                else:
                    self.assertTrue(result["success"])
                    self.assertEqual(visits, [report, report])
                    self.assertEqual(submitted, [eligible])

    def test_issue_buttons_open_native_statuses_and_all_issues_includes_other_exclusions(self):
        self.show_list(31, "/app?fixture=selection#/report/967")
        self.driver.execute_script("document.querySelector('#hidden-tan').style.backgroundColor = '#62bbc0';")
        original_selection = self.selected_order_ids()
        for key, expected in [
            ("stock-issues", ["1234612", "1234613"]),
            ("copyrights", ["1234607"]),
            ("design-issues", ["1234615"]),
            ("all-issues", ["1234602", "1234604", "1234612", "1234613", "1234614", "1234607", "1234615", "1234609", "1234610"]),
        ]:
            with self.subTest(key=key):
                count = len(expected)
                self.assertEqual(self.run_list_action(f"crm-open-{key}-button"), f"{count} {'tab' if count == 1 else 'tabs'} opened")
                self.assertEqual(self.driver.execute_script("return fixtureMessages.at(-1);"),
                                 {"type": "crm-list:open-orders", "orderIds": expected})
                self.assertEqual(self.selected_order_ids(), original_selection)
        self.assertEqual(self.driver.execute_script("return fixtureClicks;"), [])

    def test_new_buttons_with_no_matches_open_nothing(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("document.querySelector('#report-table tbody').replaceChildren(); fixtureSelection.clear();")
        for key, status in [
            ("selected", "No selected orders"), ("stock-issues", "No stock issues"),
            ("copyrights", "No copyright issues"), ("design-issues", "No design issues"),
            ("all-issues", "No non-applicable orders"),
        ]:
            with self.subTest(key=key):
                self.assertEqual(self.run_list_action(f"crm-open-{key}-button"), f"{status} on this page.")
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])

    def test_opens_unique_tan_neon_and_purple_orders_with_exact_native_selection(self):
        self.show_list(31, "/report/select-applicable")
        original_url = self.driver.current_url
        original_tab = self.driver.current_window_handle
        self.assertEqual(self.open_applicable(), "5 selected · 5 tabs opened")
        expected = ["1234601", "1234603", "1234605", "1234606", "1234611"]
        self.assertEqual(self.selected_order_ids(), expected)
        self.assertEqual(self.driver.execute_script("return [...document.querySelectorAll('#report-table .previewPaneSelected')].map(row => row.dataset.id).sort();"), expected)
        self.assertEqual(self.order_paint("weekend-rush"), self.order_paint("tan-one"))
        messages = self.driver.execute_script("return fixtureMessages;")
        self.assertEqual(messages, [{"type": "crm-list:open-orders", "orderIds": expected}])
        self.assertEqual(self.driver.current_url, original_url)
        self.assertEqual(self.driver.current_window_handle, original_tab)
        clicks = self.driver.execute_script("return fixtureClicks;")
        self.assertNotIn("1234603", [click["id"] for click in clicks])
        self.assertTrue(all(click["ctrlKey"] and click["metaKey"] and not click["shiftKey"] for click in clicks))
        # A second click must still recognize inline status colors under gray
        # native selection and must not toggle already selected orders off.
        self.assertEqual(self.open_applicable(), "5 selected · 5 tabs opened")
        self.assertEqual(self.selected_order_ids(), expected)
        self.assertEqual(self.driver.execute_script("return fixtureClicks.length;"), len(clicks))

    def test_empty_applicable_list_clears_other_selection_and_opens_nothing(self):
        for action in [self.select_applicable, self.open_applicable]:
            with self.subTest(action=action.__name__):
                self.show_list(29, "/report/select-applicable")
                self.driver.execute_script("document.querySelectorAll('#report-table tr[data-id]').forEach(row => row.style.backgroundColor = '#afdaac');")
                self.assertEqual(action(), "No tan, neon-green, or purple orders on this page.")
                self.assertEqual(self.selected_order_ids(), [])
                self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])

    def test_selection_failure_never_opens_tabs(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("fixtureIgnoreClicks = true;")
        self.assertIn("could not be verified", self.open_applicable())
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])

    def test_opening_failure_preserves_selected_orders_and_reports_partial_result(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("fixtureReply = {success: false, openedOrderIds: ['1234601'], message: 'Opened 1 of 5 order tabs. Selection remains in the CRM list.'};")
        self.assertIn("Opened 1 of 5", self.open_applicable())
        self.assertEqual(self.selected_order_ids(), ["1234601", "1234603", "1234605", "1234606", "1234611"])
        self.assertEqual(self.driver.execute_script("return fixtureMessages.length;"), 1)

    def test_replaced_rows_stop_opening_until_selection_can_be_verified(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("""
            const first = document.querySelector('#tan-one');
            first.addEventListener('click', () => { first.replaceWith(first.cloneNode(true)); }, {once:true});
        """)
        self.assertIn("list changed", self.open_applicable())
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])

    def test_applicability_changes_during_selection_stop_tab_opening(self):
        for action in [self.select_applicable, self.open_applicable]:
            with self.subTest(action=action.__name__):
                self.show_list(31, "/report/select-applicable")
                self.driver.execute_script("""
                    document.querySelector('#tan-one').addEventListener('click', event => {
                        event.currentTarget.style.backgroundColor = '#c47d54';
                    }, {once:true});
                """)
                self.assertIn("list changed", action())
                self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])

    def test_repeated_clicks_while_selection_is_busy_open_only_one_batch(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("""
            const button = document.querySelector('#crm-open-applicable-button');
            button.click();
            button.dispatchEvent(new MouseEvent('click', {bubbles:true}));
            document.querySelector('#crm-select-applicable-button').dispatchEvent(new MouseEvent('click', {bubbles:true}));
            document.querySelector('#crm-open-all-issues-button').dispatchEvent(new MouseEvent('click', {bubbles:true}));
            window.fixtureBothDisabled = [...document.querySelectorAll('#crm-select-applicable-controls button')].every(item => item.disabled);
        """)
        WebDriverWait(self.driver, 8).until(lambda _: self.driver.execute_script("return fixtureMessages.length === 1 && [...document.querySelectorAll('#crm-select-applicable-controls button')].every(button => !button.disabled);"))
        self.assertTrue(self.driver.execute_script("return fixtureBothDisabled;"))
        self.assertEqual(self.driver.execute_script("return fixtureMessages.length;"), 1)

    def test_select_only_selects_tan_neon_and_purple_without_opening_tabs_or_using_bridge(self):
        self.show_list(31, "/report/select-applicable")
        original_url = self.driver.current_url
        original_tab = self.driver.current_window_handle
        self.driver.execute_script("chrome.runtime.sendMessage = () => { throw new Error('Selection must not use the tab bridge'); };")
        expected = ["1234601", "1234603", "1234605", "1234606", "1234611"]
        self.assertEqual(self.select_applicable(), "5 orders selected")
        self.assertEqual(self.selected_order_ids(), expected)
        self.assertEqual(self.driver.execute_script("return [...document.querySelectorAll('#report-table .previewPaneSelected')].map(row => row.dataset.id).sort();"), expected)
        self.assertEqual(self.order_paint("weekend-rush"), self.order_paint("tan-one"))
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])
        self.assertEqual(self.driver.current_url, original_url)
        self.assertEqual(self.driver.current_window_handle, original_tab)
        click_count = self.driver.execute_script("return fixtureClicks.length;")
        self.assertEqual(self.select_applicable(), "5 orders selected")
        self.assertEqual(self.driver.execute_script("return fixtureClicks.length;"), click_count)

    def test_open_after_select_only_keeps_the_same_applicable_orders_selected(self):
        self.show_list(31, "/report/select-applicable")
        self.assertEqual(self.select_applicable(), "5 orders selected")
        click_count = self.driver.execute_script("return fixtureClicks.length;")
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])
        self.assertEqual(self.open_applicable(), "5 selected · 5 tabs opened")
        self.assertEqual(self.selected_order_ids(), ["1234601", "1234603", "1234605", "1234606", "1234611"])
        self.assertEqual(self.driver.execute_script("return fixtureClicks.length;"), click_count)
        self.assertEqual(self.driver.execute_script("return fixtureMessages.length;"), 1)

    def test_select_only_on_empty_page_opens_nothing(self):
        self.show_list(31, "/report/select-applicable")
        self.driver.execute_script("document.querySelector('#report-table tbody').replaceChildren(); fixtureSelection.clear();")
        self.assertEqual(self.select_applicable(), "No tan, neon-green, or purple orders on this page.")
        self.assertEqual(self.driver.execute_script("return fixtureMessages;"), [])

    def test_supported_purple_and_neon_shades_open_while_other_colors_remain_excluded(self):
        for purple, neon in [("#86209f", "#20df4b"), ("#9c27b0", "#22ec48")]:
            with self.subTest(purple=purple, neon=neon):
                self.show_list(31, "/report/select-applicable")
                self.driver.execute_script("document.querySelector('#purple').style.backgroundColor = arguments[0]; document.querySelector('#native-neon').style.backgroundColor = arguments[1];", purple, neon)
                self.assertEqual(self.open_applicable(), "5 selected · 5 tabs opened")
                self.assertEqual(self.selected_order_ids(), ["1234601", "1234603", "1234605", "1234606", "1234611"])
        self.driver.execute_script("document.querySelector('#purple').style.backgroundColor = '#e6007a';")
        self.assertEqual(self.open_applicable(), "4 selected · 4 tabs opened")
        self.assertNotIn("1234611", self.selected_order_ids())

    def test_printing_uses_the_original_crm_row_colors(self):
        self.show_list()
        self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        try:
            self.assertEqual(self.driver.execute_script("return getComputedStyle(document.querySelector('#monday td')).backgroundColor;"), "rgb(238, 238, 238)")
        finally:
            self.driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})


if __name__ == "__main__":
    unittest.main()
