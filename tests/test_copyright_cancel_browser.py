"""Real Chrome verification using an offline order, including red-X and refunds."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest import mock

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workers"))
import crm_copyright_cancel as shared
from workers import copyright_cancel_designs as copyright
from workers import crm_login
from workers.complicated_emb import replace_design_placeholder
from workers import crm_stock_swap as stock_swap


class CopyrightCancelBrowserTests(unittest.TestCase):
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
            raise unittest.SkipTest("No local ChromeDriver available for offline copyright tests.")
        artifacts = ROOT / "runtime/debug/copyright_cancel_tests"
        artifacts.mkdir(parents=True, exist_ok=True)
        cls.profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=artifacts)
        cls.addClassCleanup(cls.profile.cleanup)
        cls.driver_path = driver_path
        cls.driver = cls._start_chrome(cls.profile.name)
        cls.addClassCleanup(cls.driver.quit)
        source = (ROOT / "crm-order-dark-mode-extension/content.js").read_text(encoding="utf-8")
        cls.ui = (
            source[source.index("function stockIssueCleanText"):source.index("const EXTRA_PRINT_AREAS")]
            + source[source.index("function createStockIssueDialogShell"):source.index("function readCopyrightDesignMetadata")]
            + source[source.index("function readCopyrightDesignMetadata"):source.index("function readComplicatedEmbMethods")]
        )

    @classmethod
    def _start_chrome(cls, profile_path):
        options = webdriver.ChromeOptions()
        for argument in ("--headless=new", "--disable-background-networking", "--disable-gpu", "--no-sandbox", "--window-size=1100,1000"):
            options.add_argument(argument)
        options.add_argument(f"--user-data-dir={profile_path}")
        return webdriver.Chrome(service=Service(cls.driver_path), options=options)

    def setUp(self):
        self.driver.get((ROOT / "tests/fixtures/copyright_cancel_crm.html").as_uri())
        self.driver.execute_script("resetFixture(false);")

    def _serve_login_fixture(self):
        handler = partial(SimpleHTTPRequestHandler, directory=str(ROOT / "tests/fixtures"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"
        login_site = mock.patch.object(crm_login, "CRM_LOGIN_URL", origin)
        login_site.start()
        self.addCleanup(login_site.stop)
        return f"{origin}/crm_order_login_redirect.html"

    def test_workers_sign_in_after_delayed_redirect_in_separate_sessions(self):
        fixture = self._serve_login_fixture()
        profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=Path(self.profile.name).parent)
        self.addCleanup(profile.cleanup)
        second_driver = self._start_chrome(profile.name)
        self.addCleanup(second_driver.quit)
        orders = ((self.driver, "5451301"), (second_driver, "5451302"))
        credential = SimpleNamespace(username="fixture.user@example.test", secret="fixture-password")
        with mock.patch.object(crm_login, "read_credential", return_value=credential), \
             ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(shared._open_initial_crm_order, driver, f"{fixture}?order={order_id}", order_id)
                for driver, order_id in orders
            ]
            for (driver, order_id), future in zip(orders, futures):
                self.assertEqual(future.result()["id"], order_id)
                self.assertEqual(driver.execute_script(
                    "return sessionStorage.getItem(arguments[0]);", f"login-count-{order_id}",
                ), "1")
                self.assertEqual(driver.execute_script(
                    "return sessionStorage.getItem(arguments[0]);", f"gate-count-{order_id}",
                ), "1")

    def test_initial_order_stops_if_crm_returns_to_sign_in(self):
        fixture = self._serve_login_fixture()
        credential = SimpleNamespace(username="fixture.user@example.test", secret="fixture-password")
        with ExitStack() as stack:
            read = stack.enter_context(mock.patch.object(crm_login, "read_credential", return_value=credential))
            stack.enter_context(mock.patch.object(shared, "PROCESSOR_ORDER_URL_TEMPLATE", f"{fixture}?order={{order_id}}&repeat"))
            stack.enter_context(mock.patch.object(shared, "_open_driver", return_value=self.driver))
            stack.enter_context(mock.patch.object(shared, "safe_take_screenshot"))
            contact = stack.enter_context(mock.patch.object(shared, "_wait_for_crm_contact_info"))
            with self.assertRaisesRegex(shared.CopyrightCancelError, "CRM returned to sign-in.*5451301"):
                shared.process_single_order("5451301", "Fixture copyright reason", attach_browser=True)
        read.assert_called_once()
        contact.assert_not_called()
        self.assertEqual(self.driver.execute_script(
            "return sessionStorage.getItem('login-count-5451301');",
        ), "1")

    def test_crm_sign_in_can_start_on_password_page_or_use_legacy_form(self):
        fixture = self._serve_login_fixture()
        credential = SimpleNamespace(username="fixture.user@example.test", secret="fixture-password")
        for order, query in (("5451303", "username=fixture.user%40example.test"), ("5451304", "login&legacy")):
            with self.subTest(query=query), mock.patch.object(crm_login, "read_credential", return_value=credential) as read:
                self.driver.get(f"{fixture}?order={order}&{query}")
                self.assertTrue(crm_login.login_if_needed(self.driver, timeout=2))
                read.assert_called_once_with(crm_login.CRM_CREDENTIAL_TARGET)
                self.assertFalse(crm_login.login_if_needed(self.driver, timeout=2))
                read.assert_called_once()

    def test_crm_sign_in_stops_on_bad_transition_or_rejected_password(self):
        fixture = self._serve_login_fixture()
        credential = SimpleNamespace(username="fixture.user@example.test", secret="fixture-password")
        scenarios = (
            ("login&stay", "did not open the password page", ["1", None]),
            ("login&reject", "stayed on sign-in", ["1", "1"]),
            ("login&external", "points outside", ["1", None]),
            ("username=another.user%40example.test", "different username", [None, None]),
        )
        with mock.patch.object(crm_login, "read_credential", return_value=credential):
            for order, (query, message, expected) in enumerate(scenarios, 5451310):
                with self.subTest(query=query):
                    self.driver.get(f"{fixture}?order={order}&{query}")
                    with self.assertRaisesRegex(crm_login.CrmLoginError, message):
                        crm_login.login_if_needed(self.driver, timeout=1)
                    self.assertEqual(self.driver.execute_script(
                        "return ['gate-count-', 'login-count-'].map(key => sessionStorage.getItem(key + arguments[0]));",
                        str(order),
                    ), expected)

    def test_whole_order_cancel_waits_for_late_dialog_and_pending_save(self):
        fixture = (ROOT / "tests/fixtures/crm_whole_order_cancel.html").as_uri()
        self.driver.get(fixture)
        self.driver.execute_script("sessionStorage.clear();")
        self.driver.refresh()

        shared._cancel_original_order(self.driver)
        result = shared._verify_persisted_cancellation(self.driver, "5451301")

        self.assertEqual(result["status"], "Cancel Order")
        self.assertEqual(self.driver.find_element(By.ID, "unrelated-search").get_attribute("value"), "")
        self.assertEqual(self.driver.execute_script("""
            return [sessionStorage.getItem('cancel-apply-clicks'), sessionStorage.getItem('cancel-yes-clicks')];
        """), ["1", "1"])

    def test_whole_order_cancel_leaves_unrelated_yes_dialog_for_review(self):
        fixture = (ROOT / "tests/fixtures/crm_whole_order_cancel.html").as_uri()
        self.driver.get(f"{fixture}?unrelated-dialog")
        self.driver.execute_script("sessionStorage.clear();")
        self.driver.refresh()

        with mock.patch.object(shared, "PROCESSOR_ACTION_TIMEOUT", 1):
            with self.assertRaisesRegex(shared.CopyrightCancelError, "waiting for the cancellation confirmation dialog"):
                shared._cancel_original_order(self.driver)

        self.assertTrue(self.driver.find_element(By.CSS_SELECTOR, '[role="dialog"]').is_displayed())
        self.assertEqual(self.driver.execute_script("""
            return [sessionStorage.getItem('cancel-apply-clicks'), sessionStorage.getItem('cancel-yes-clicks')];
        """), ["1", None])

    def test_salesforce_case_lookup_survives_replaced_input_and_opens_advanced_search(self):
        self.driver.execute_script("""
          document.body.innerHTML = '<section role="dialog"><h1>New Case</h1>'
            + '<h2>Case Information</h2><div id="lookup-host"></div></section>';
          const root = document.getElementById('lookup-host').attachShadow({mode: 'open'});
          root.innerHTML = '<lightning-input-field field-label="Order Number">'
            + '<input placeholder="Search Orders..."></lightning-input-field>';
          const input = root.querySelector('input');
          input.addEventListener('focus', () => input.replaceWith(input.cloneNode()), {once: true});
          window.quickLookupClicks = 0;
          root.addEventListener('input', event => {
            if (event.target.value !== '1234567') return;
            const quick = document.createElement('button');
            quick.setAttribute('role', 'option');
            quick.textContent = '1234567';
            quick.addEventListener('click', () => window.quickLookupClicks++);
            root.append(quick);
            const option = document.createElement('button');
            option.setAttribute('role', 'option');
            option.textContent = 'Show more results for "1234567"';
            root.append(option);
            option.addEventListener('click', () => {
              document.body.insertAdjacentHTML('beforeend', '<section role="dialog">Advanced Search</section>');
            });
          });
        """)
        self.assertEqual(shared._fill_salesforce_case_order_lookup(self.driver, "1234567"), "advanced")
        self.assertEqual(self.driver.execute_script("""
          return document.getElementById('lookup-host').shadowRoot.querySelector('input').value;
        """), "1234567")
        self.assertEqual(self.driver.execute_script("return window.quickLookupClicks;"), 0)

    def show_picker(self):
        self.driver.execute_script(copyright.READER + self.ui + """
          window.queued = [];
          window.setOrderProcessorControlsDisabled = () => {};
          window.queueManualOrderAutomation = (...args) => queued.push({reason: args[3], data: args[4]});
          // Exercise the actual identity reader while the local fixture has a file URL.
          document.addEventListener('crm-copyright-designs-request', event => {
            document.dispatchEvent(new CustomEvent('crm-copyright-designs-response', {
              detail: JSON.stringify({id: event.detail, scan: readCopyrightDesignIds()})
            }));
          }, {once: false});
          showCopyrightCancelConfirmation({key: 'copyright_cancel', label: 'Copyright - Cancel'}, null, null);
        """)
        WebDriverWait(self.driver, 10).until(lambda driver: len(driver.find_elements(By.CSS_SELECTOR, 'input[data-copyright-design]')) == 2)

    def test_picker_scans_names_restores_tab_and_queues_partial_snapshot(self):
        self.driver.execute_script("document.querySelector('[data-design-id=\"202\"]').click();")
        self.show_picker()
        self.assertEqual(self.driver.execute_script("return active"), 202)
        queue = self.driver.find_element(By.XPATH, '//button[text()="Queue task"]')
        self.assertFalse(queue.is_enabled())
        self.driver.find_element(By.ID, 'crm-copyright-cancel-reason').send_keys('Protected character')
        self.assertFalse(queue.is_enabled())
        self.driver.find_element(By.CSS_SELECTOR, 'input[data-copyright-design="202"]').click()
        self.assertIn('Partial cancellation', self.driver.find_element(By.CSS_SELECTOR, '[data-copyright-summary]').text)
        self.assertTrue(queue.is_enabled())
        queue.click()
        queued = self.driver.execute_script("return queued")
        self.assertEqual(queued[0]['data']['designs']['selected_design_ids'], ['202'])
        self.assertEqual([row['design_name'] for row in queued[0]['data']['designs']['all_designs']], ['Unaffected', 'Pokemon Crypt'])

    def test_select_all_and_clear_show_correct_scope_and_back_does_not_queue(self):
        self.show_picker()
        self.driver.find_element(By.ID, 'crm-copyright-cancel-reason').send_keys('Reason')
        self.driver.find_element(By.XPATH, '//button[text()="Select all"]').click()
        self.assertIn('Full cancellation', self.driver.find_element(By.CSS_SELECTOR, '[data-copyright-summary]').text)
        self.driver.find_element(By.XPATH, '//button[text()="Clear"]').click()
        self.assertFalse(self.driver.find_element(By.XPATH, '//button[text()="Queue task"]').is_enabled())
        self.driver.find_element(By.XPATH, '//button[text()="Back"]').click()
        self.assertEqual(self.driver.execute_script("return queued"), [])

    def test_loaded_copyright_scan_and_worker_verification_do_not_click_or_wait(self):
        self.use_shared_artwork()
        self.driver.execute_script(copyright.READER + self.ui + """
          document.addEventListener('crm-copyright-designs-request', event => {
            document.dispatchEvent(new CustomEvent('crm-copyright-designs-response', {
              detail: JSON.stringify({id: event.detail, scan: readCopyrightDesignIds()})
            }));
          });
          window.clickStockIssueDesignTab = () => {throw new Error('Unexpected tab click');};
          window.stockIssueDelay = () => {throw new Error('Unexpected fixed wait');};
          window.runLoadedScan = scanCopyrightDesigns;
        """)
        result = self.driver.execute_async_script("""
          const done = arguments[0], started = performance.now();
          runLoadedScan().then(scan => done({scan, milliseconds: performance.now() - started}),
            error => done({error: error.message}));
        """)
        self.assertNotIn('error', result)
        self.assertEqual([row['order_design_id'] for row in result['scan']['all_designs']], ['900', '901'])
        self.assertLess(result['milliseconds'], 750)
        self.assertEqual(self.driver.execute_script('return active'), 901)
        with mock.patch.object(copyright, 'click_design_tab', side_effect=AssertionError('Unexpected tab click')):
            self.assertEqual(copyright.scan_designs(self.driver, '5451301'), result['scan']['all_designs'])

    def use_shared_artwork(self):
        self.driver.execute_script("""
          resource.designs.forEach((design, index) => {
            design.id = 900 + index; design.designId = 101; design.name = 'Shared artwork';
          });
          active = 901; persist(); render();
        """)

    def test_shared_artwork_tabs_scan_restore_and_queue_individually(self):
        self.use_shared_artwork()
        self.show_picker()
        self.assertEqual(self.driver.execute_script('return active'), 901)
        self.driver.find_element(By.ID, 'crm-copyright-cancel-reason').send_keys('Protected character')
        self.driver.find_element(By.CSS_SELECTOR, 'input[data-copyright-design="order-design:900"]').click()
        summary = self.driver.find_element(By.CSS_SELECTOR, '[data-copyright-summary]').text
        self.assertIn('1 of 2 tabs selected', summary)
        self.assertIn('Partial cancellation', summary)
        self.driver.find_element(By.XPATH, '//button[text()="Queue task"]').click()
        selection = self.driver.execute_script('return queued[0].data.designs')
        self.assertEqual(selection['selected_design_ids'], ['order-design:900'])
        self.assertEqual([row['design_id'] for row in selection['all_designs']], ['101', '101'])
        self.assertEqual([row['order_design_id'] for row in selection['all_designs']], ['900', '901'])
        self.assertEqual(selection['all_designs'], copyright.scan_designs(self.driver, '5451301'))

    def test_shared_artwork_removes_or_zeroes_only_the_selected_tab_and_retry_does_not_refund_twice(self):
        for ordered, selected_index in ((False, 0), (False, 1), (True, 0)):
            with self.subTest(ordered=ordered, selected_index=selected_index), tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
                self.driver.execute_script('resetFixture(arguments[0]);', ordered)
                self.use_shared_artwork()
                key = f'order-design:{900 + selected_index}'
                selection = {'order_id': '5451301', 'all_designs': copyright.scan_designs(self.driver, '5451301'),
                             'selected_design_ids': [key]}
                stack.enter_context(mock.patch.object(copyright, 'STATE_DIR', folder))
                email = stack.enter_context(mock.patch.object(shared, '_prepare_and_maybe_send_salesforce_email',
                    side_effect=lambda *_args, **_kwargs: {'sent': not _args[4], 'dry_run': _args[4]}))
                result = copyright.process_partial(shared, self.driver, self.driver.current_window_handle, selection,
                    'Protected character', {'email': 'customer@example.test'}, dry_run=False,
                    process=shared.COPYRIGHT_CANCEL_PARTIAL_PROCESS)
                self.assertTrue(result['refund']['verified'])
                self.assertEqual(result['refund']['amount'], '120.00' if selected_index == 0 else '80.00')
                self.assertEqual(result['removal']['zeroed_design_ids' if ordered else 'removed_design_ids'], [key])
                retained = next(row for row in copyright.scan_designs(self.driver, '5451301')
                                if row['order_design_id'] != str(900 + selected_index))
                self.assertEqual(retained['quantity'], 1)
                self.assertEqual(retained['subtotal'], '80.00' if selected_index == 0 else '120.00')
                repeated = copyright.process_partial(shared, self.driver, self.driver.current_window_handle, selection,
                    'Protected character', {'email': 'customer@example.test'}, dry_run=False,
                    process=shared.COPYRIGHT_CANCEL_PARTIAL_PROCESS)
                self.assertTrue(repeated['already_completed'])
                self.assertEqual(self.driver.execute_script("return resource.transactions.filter(row => row.tag === 'Refund').length"), 1)
                self.assertEqual([call.args[4] for call in email.call_args_list], [True, False])

    def test_ambiguous_legacy_artwork_identity_stops_before_removing_any_tab(self):
        self.use_shared_artwork()
        with self.assertRaisesRegex(Exception, 'ambiguous'):
            copyright.remove_design(shared, self.driver, '101')
        self.assertEqual(self.driver.execute_script('return fixtureCounters.removals'), [])
        self.assertFalse(self.driver.execute_script('return scope.editMode'))

    def test_worker_red_x_save_reload_and_partial_refund_for_removed_and_stock_ordered_tabs(self):
        for ordered, multiple in ((False, False), (True, False), (False, True)):
            with self.subTest(ordered=ordered, multiple=multiple), tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
                self.driver.execute_script("resetFixture(arguments[0]);", ordered)
                if multiple:
                    self.driver.execute_script("""
                      resource.designs.push({designId: 303, name: 'Other affected design', quantity: 1, subtotal: '80.00'});
                      resource.transactions[0].amount = '280.00'; persist(); render();
                    """)
                selected = ['202', '303'] if multiple else ['202']
                selection = {"order_id": "5451301", "all_designs": copyright.scan_designs(self.driver, "5451301"),
                             "selected_design_ids": selected}
                stack.enter_context(mock.patch.object(copyright, 'STATE_DIR', folder))
                email = stack.enter_context(mock.patch.object(shared, '_prepare_and_maybe_send_salesforce_email',
                    side_effect=lambda *_args, **_kwargs: {'sent': not _args[4], 'dry_run': _args[4]}))
                for name in ('_cancel_original_order', '_cancel_and_refund_crm_order', '_add_refund_fee_to_original', '_handle_post_cancel_stock_return'):
                    stack.enter_context(mock.patch.object(shared, name, side_effect=AssertionError(name)))
                result = copyright.process_partial(shared, self.driver, self.driver.current_window_handle,
                    selection, 'Protected character', {'email': 'customer@example.test'}, dry_run=False,
                    process=shared.COPYRIGHT_CANCEL_PARTIAL_PROCESS)
                self.assertFalse(result['cancel']['cancelled'])
                self.assertTrue(result['refund']['verified'])
                self.assertEqual(result['refund']['amount'], '160.00' if multiple else '80.00')
                self.assertEqual(self.driver.execute_script('return scope.order.getAmountDue()'), 0)
                self.assertEqual(self.driver.execute_script('return scope.order.getAmountPaid()'), 120)
                self.assertEqual(self.driver.find_element(By.CSS_SELECTOR, '#order-info-panel h3').text, 'Approved')
                self.assertEqual(result['removal']['zeroed_design_ids' if ordered else 'removed_design_ids'], selected)
                self.assertEqual([call.args[4] for call in email.call_args_list], [True, False])

    def test_sales_note_waits_for_editor_initialization_and_survives_reload(self):
        self.driver.execute_script("localStorage.setItem('copyright-reset-note-on-edit', 'true');")
        shared._append_copyright_cancel_sales_note(self.driver, 'Protected character')
        self.driver.refresh()
        state = shared._get_order_live_state(self.driver)
        self.assertIn('Protected character copyright', state['sales_notes'])
        self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-note-save-attempts');"), '1')

    def test_stock_swap_sales_note_survives_reload_and_retry_preserves_other_notes(self):
        note = 'Swapped 5000 Black Cotton Tees to PC54 Navy Core Cotton\nEmailed'
        self.driver.execute_script("""
            resource.salesNotes = 'Existing sales note';
            resource.addSalesNotes = 'Another pending note';
        """)
        result = stock_swap._append_sales_note(self.driver, '5451301', note)
        self.assertTrue(result['confirmed'])
        saved = shared._get_order_live_state(self.driver)['sales_notes']
        self.assertIn('Existing sales note', saved)
        self.assertIn('Another pending note', saved)
        self.assertEqual(saved.count(note), 1)
        reused = stock_swap._append_sales_note(self.driver, '5451301', note)
        self.assertTrue(reused['already_present'])
        self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-note-save-attempts');"), '1')

    def test_stock_swap_saves_a_matching_unsaved_draft_after_editor_initializes(self):
        note = 'Swapped 5000 Black Cotton Tees to PC54 Navy Core Cotton\nEmailed'
        self.driver.execute_script("resource.addSalesNotes = arguments[0];", note)
        stock_swap._append_sales_note(self.driver, '5451301', note)
        self.assertEqual(shared._get_order_live_state(self.driver)['sales_notes'].count(note), 1)
        self.driver.execute_script("""
            resetFixture(false);
            resource.addSalesNotes = 'Another pending note';
            localStorage.setItem('copyright-reset-note-on-edit', 'true');
        """)
        stock_swap._append_sales_note(self.driver, '5451301', note)
        self.assertEqual(shared._get_order_live_state(self.driver)['sales_notes'].count(note), 1)
        self.assertIn('Another pending note', shared._get_order_live_state(self.driver)['sales_notes'])

    def test_stock_swap_note_dry_run_and_failed_persistence(self):
        note = 'Swapped 5000 Black Cotton Tees to PC54 Navy Core Cotton\nEmailed'
        result = stock_swap._append_sales_note(self.driver, '5451301', note, dry_run=True)
        self.assertTrue(result['dry_run'])
        self.assertEqual(self.driver.execute_script('return fixtureCounters.saves;'), 0)
        self.assertEqual(shared._get_order_live_state(self.driver)['sales_notes'], '')
        self.driver.execute_script("localStorage.setItem('copyright-note-save-failures', '1');")
        with self.assertRaisesRegex(stock_swap.StockSwapError, 'did not persist after reload'):
            stock_swap._append_sales_note(self.driver, '5451301', note)
        self.assertEqual(shared._get_order_live_state(self.driver)['sales_notes'], '')
        self.assertTrue(stock_swap._append_sales_note(self.driver, '5451301', note)['confirmed'])
        self.assertEqual(shared._get_order_live_state(self.driver)['sales_notes'].count(note), 1)

    def test_unsaved_note_draft_is_saved_and_other_draft_text_is_preserved(self):
        note = shared._copyright_cancel_sales_note('Protected character')
        for draft in (note, 'Another pending note'):
            with self.subTest(draft=draft):
                self.driver.execute_script("resetFixture(false); resource.addSalesNotes = arguments[0];", draft)
                shared._append_copyright_cancel_sales_note(self.driver, 'Protected character')
                self.driver.refresh()
                saved = shared._get_order_live_state(self.driver)['sales_notes']
                self.assertEqual(saved.count(note), 1)
                self.assertIn(draft, saved)

    def test_worker_retries_a_note_lost_on_save_after_reload_without_repeating_refund(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            self.driver.execute_script("localStorage.setItem('copyright-note-save-failures', '1');")
            selection = {'order_id': '5451301', 'all_designs': copyright.scan_designs(self.driver, '5451301'),
                         'selected_design_ids': ['202']}
            stack.enter_context(mock.patch.object(copyright, 'STATE_DIR', folder))
            email = stack.enter_context(mock.patch.object(shared, '_prepare_and_maybe_send_salesforce_email',
                side_effect=lambda *_args, **_kwargs: {'sent': not _args[4], 'dry_run': _args[4]}))
            result = copyright.process_partial(shared, self.driver, self.driver.current_window_handle, selection,
                'Protected character', {'email': 'customer@example.test'}, dry_run=False,
                process=shared.COPYRIGHT_CANCEL_PARTIAL_PROCESS)
            self.assertTrue(result['refund']['verified'])
            self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-note-save-attempts');"), '2')
            self.assertEqual(self.driver.execute_script("return resource.transactions.filter(row => row.tag === 'Refund').length;"), 1)
            self.assertEqual(shared._get_order_live_state(self.driver)['sales_notes'].count('Partial copyright cancellation -'), 1)
            self.assertEqual([call.args[4] for call in email.call_args_list], [True, False])

    def test_worker_recovers_removed_receipt_after_existing_refund_and_missing_note(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            self.driver.execute_script("localStorage.setItem('copyright-note-save-failures', '2');")
            selection = {'order_id': '5451301', 'all_designs': copyright.scan_designs(self.driver, '5451301'),
                         'selected_design_ids': ['202']}
            stack.enter_context(mock.patch.object(copyright, 'STATE_DIR', folder))
            email = stack.enter_context(mock.patch.object(shared, '_prepare_and_maybe_send_salesforce_email',
                side_effect=lambda *_args, **_kwargs: {'sent': not _args[4], 'dry_run': _args[4]}))
            with self.assertRaisesRegex(ValueError, 'Sales Note did not persist after reload and one save retry'):
                copyright.process_partial(shared, self.driver, self.driver.current_window_handle, selection,
                    'Protected character', {'email': 'customer@example.test'}, dry_run=False,
                    process=shared.COPYRIGHT_CANCEL_PARTIAL_PROCESS)
            path = copyright.receipt_path(selection, 'Protected character')
            self.assertEqual(copyright.load_receipt(path)['stage'], 'removed')
            self.assertEqual(self.driver.execute_script("return resource.transactions.filter(row => row.tag === 'Refund').length;"), 0)
            # A refund completed separately while the task was stopped.
            self.driver.execute_script("""
              resource.transactions.push({amount: '-80.00', tag: 'Refund', type: 'Refund'});
              persist(); render();
            """)
            result = copyright.process_partial(shared, self.driver, self.driver.current_window_handle, selection,
                'Protected character', {'email': 'customer@example.test'}, dry_run=False,
                process=shared.COPYRIGHT_CANCEL_PARTIAL_PROCESS)
            self.assertTrue(result['refund']['reconciled'])
            self.assertTrue(result['salesforce']['sent'])
            self.assertEqual(self.driver.execute_script("return resource.transactions.filter(row => row.tag === 'Refund').length;"), 1)
            self.assertEqual(shared._get_order_live_state(self.driver)['sales_notes'].count('Partial copyright cancellation -'), 1)
            self.assertEqual([call.args[4] for call in email.call_args_list], [True, False])

    def test_full_cancel_verifies_fee_after_reload_and_refunds_only_once(self):
        self.driver.execute_script("configureFullRefund(1);")
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(shared, 'STATE_DIR', folder):
            result = shared._cancel_and_refund_crm_order(
                self.driver, self.driver.current_window_handle, '5451301', False, reason='Protected character')
            self.assertEqual(result['cancel']['reason'], 'already_cancelled')
            self.assertTrue(result['refund_fee']['verified'])
            self.assertEqual(result['refund_fee']['fee']['amount'], '-85.27')
            self.assertEqual(result['refund']['amount'], '92.29')
            self.assertTrue(result['refund']['verified'])
            self.assertEqual(result['refund']['paid'], '0.00')
            self.assertEqual(result['refund']['balance_due'], '0.00')
            retry = shared._cancel_and_refund_crm_order(
                self.driver, self.driver.current_window_handle, '5451301', False, reason='Protected character')
            self.assertTrue(retry['refund']['reconciled'])
            self.assertEqual(json.loads(shared._full_stripe_refund_receipt('5451301').read_text())['status'], 'confirmed')
        self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-fee-save-attempts');"), '2')
        self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-refund-clicks');"), '1')
        self.assertIsNone(self.driver.execute_script("return localStorage.getItem('copyright-payment-view-clicks');"))

    def test_full_cancel_reuses_saved_fee_when_crm_calculates_negative_zero(self):
        reason = 'Protected character'
        self.driver.execute_script("""
            configureFullRefund(0);
            resource.designs[0].subtotal = '61.60';
            resource.shippingCharges = '23.99';
            resource.transactions[0].amount = '90.99';
            resource.orderFees.push({feeId: 12, name: 'Refund', code: 'refund', amount: '-85.59'});
            resource.salesNotes = arguments[0];
            persist(); render();
        """, shared._cancel_sales_note(reason, shared.COPYRIGHT_CANCEL_PROCESS))
        raw_total = self.driver.execute_script('return scope.order.getGrandTotal();')
        self.assertLess(raw_total, 0)
        self.assertAlmostEqual(raw_total, 0)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(shared, 'STATE_DIR', folder):
            result = shared._cancel_and_refund_crm_order(
                self.driver, self.driver.current_window_handle, '5451301', False, reason=reason)
            self.assertEqual(result['refund_fee']['reason'], 'already_present')
            self.assertEqual(result['refund']['amount'], '90.99')
            self.assertTrue(result['refund']['verified'])
        self.assertIsNone(self.driver.execute_script("return localStorage.getItem('copyright-fee-save-attempts');"))
        self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-refund-clicks');"), '1')

    def test_full_cancel_stops_before_opening_payment_if_fee_never_persists(self):
        self.driver.execute_script("configureFullRefund(2);")
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(shared, 'STATE_DIR', folder), \
             mock.patch.object(shared, '_open_stripe_refund_modal') as open_refund:
            with self.assertRaisesRegex(shared.CopyrightCancelError, r'-\$85\.27 Refund fee did not persist'):
                shared._cancel_and_refund_crm_order(
                    self.driver, self.driver.current_window_handle, '5451301', False, reason='Protected character')
            open_refund.assert_not_called()
            self.assertFalse(shared._full_stripe_refund_receipt('5451301').exists())
        self.assertEqual(shared._read_order_totals(self.driver)['paid'], '92.29')

    def test_unconfirmed_full_refund_stops_duplicate_save_and_can_be_reconciled(self):
        self.driver.execute_script("configureFullRefund(0, true);")
        order = ('5451301', False)
        verify = shared._verify_full_stripe_refund
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(shared, 'STATE_DIR', folder), \
             mock.patch.object(shared, '_verify_full_stripe_refund', side_effect=lambda *args, **_: verify(*args)):
            for _ in range(2):
                with self.assertRaisesRegex(shared.CopyrightCancelError, 'Stripe refund for order 5451301 is unconfirmed'):
                    shared._cancel_and_refund_crm_order(
                        self.driver, self.driver.current_window_handle, *order, reason='Protected character')
                self.assertEqual(json.loads(shared._full_stripe_refund_receipt('5451301').read_text())['status'], 'pending')
                self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-refund-clicks');"), '1')
            self.driver.execute_script("""
                resource.transactions.push({amount: '-92.29', tag: 'Refund', type: 'Refund'});
                persist();
            """)
            retry = shared._cancel_and_refund_crm_order(
                self.driver, self.driver.current_window_handle, *order, reason='Protected character')
            self.assertTrue(retry['refund']['reconciled'])
            self.assertEqual(json.loads(shared._full_stripe_refund_receipt('5451301').read_text())['status'], 'confirmed')
        self.assertEqual(self.driver.execute_script("return localStorage.getItem('copyright-refund-clicks');"), '1')

    def test_stripe_payment_info_view_is_never_used_as_a_refund(self):
        self.driver.execute_script("configureFullRefund(0);")
        with self.assertRaisesRegex(shared.CopyrightCancelError, 'CRM did not show one enabled Refund control'):
            shared._open_stripe_refund_modal(self.driver)
        self.assertIsNone(self.driver.execute_script("return localStorage.getItem('copyright-payment-view-clicks');"))

    def test_design_replacement_preserves_template_formatting_links_and_literal_names(self):
        self.driver.get('about:blank')
        self.driver.execute_script("""
          document.body.innerHTML = '<div contenteditable="true"><b>[DES</b><i>IGN]</i> contains <b>[REASON]</b>.<a href="https://example.test/help">Help</a></div>';
        """)
        self.assertEqual(replace_design_placeholder(self.driver, 'A & <Hat> $& and Pokemon Crypt'), 1)
        body = self.driver.find_element(By.CSS_SELECTOR, '[contenteditable]').text
        self.assertIn('A & <Hat> $& and Pokemon Crypt', body)
        self.assertIn('[REASON]', body)
        self.assertEqual(self.driver.find_element(By.TAG_NAME, 'a').get_attribute('href'), 'https://example.test/help')


if __name__ == '__main__':
    unittest.main()
