"""Offline regressions for Push Back's overdue free-shipping exception."""

import sys
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest import mock

from selenium.common.exceptions import TimeoutException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
import crm_push_back as worker
import crm_shipping_bypasser as bypass


ORDER_ID = "5552901"
ORIGINAL_DUE = date(2026, 11, 16)
ORIGINAL_PRODUCTION = date(2026, 11, 29)
PROPOSED_PRODUCTION = date(2026, 11, 30)
PROPOSED_DUE = date(2026, 12, 1)
NOTE = "Pushed back due date to get stock\nOriginal due date: 11/16/2026"


def order(**overrides):
    return {
        "order_type": "inhouse",
        "due_date": ORIGINAL_DUE,
        "production_date": ORIGINAL_PRODUCTION,
        "shipping_class": "free",
        "absolute_latest_date": "",
        **overrides,
    }


class PushBackDueDateTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        clock = self.stack.enter_context(mock.patch.object(worker, "date"))
        clock.today.return_value = ORIGINAL_PRODUCTION
        self.clock = clock
        self.stack.enter_context(mock.patch.object(worker, "_publish_status"))
        self.open_order = worker._open_and_read_order
        self.read = self.stack.enter_context(mock.patch.object(worker, "_open_and_read_order", return_value=order()))
        self.stack.enter_context(mock.patch.object(worker, "_crm_order_has_free_shipping", side_effect=lambda _: self.read.return_value["shipping_class"] == "free"))
        self.save = self.stack.enter_context(mock.patch.object(worker, "_change_crm_production_date", return_value=PROPOSED_PRODUCTION))
        self.receipt_block = self.stack.enter_context(mock.patch.object(worker.crm_order_goods_worker.native_stock, "recovery_block", return_value=None))
        self.stock = self.stack.enter_context(mock.patch.object(worker, "_run_order_goods_with_push_back_status", return_value=[
            {"outcome": "auto_order_succeeded", "success": True},
        ]))
        self.stack.enter_context(mock.patch.object(worker, "_page_indicates_push_back_stock_already_ordered", return_value=False))
        self.stack.enter_context(mock.patch.object(worker, "_wait_for_push_back_stock_confirmation", return_value=True))
        self.driver = mock.Mock()

    def test_past_production_target_moves_to_today_only_if_before_due_date(self):
        today = date(2026, 12, 2)
        self.clock.today.return_value = today
        self.read.return_value = order(due_date=date(2026, 12, 7))
        self.save.return_value = today
        result = self.process()
        self.assertTrue(result["success"])
        self.assertEqual(self.save.call_args.args[2], today)
        self.stock.assert_called_once()

        self.save.reset_mock()
        self.stock.reset_mock()
        self.read.return_value = order(due_date=today)
        self.assertEqual(self.process()["outcome"], "due_date_guard_skipped")
        self.save.assert_not_called()
        self.stock.assert_not_called()

    def process(self, dry_run=False):
        row = {
            "orderId": ORDER_ID, "colorLabel": "purple",
            "productionText": "Production Date: 11/29/26", "rowText": "Due Date: 11/16/26",
        }
        return worker._run_order_with_driver(self.driver, row, "813", "offline-report", dry_run=dry_run)

    def test_overdue_free_order_saves_the_dates_and_note_before_stock(self):
        calls = mock.Mock()
        calls.attach_mock(self.save, "save")
        calls.attach_mock(self.stock, "stock")
        result = self.process()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["due_date"], "2026-12-01")
        self.assertEqual(result["original_due_date"], "2026-11-16")
        self.assertEqual(calls.mock_calls, [
            mock.call.save(self.driver, ORDER_ID, PROPOSED_PRODUCTION, expected_due_date=ORIGINAL_DUE,
                           due_date_extension=(PROPOSED_DUE, NOTE, ORIGINAL_PRODUCTION)),
            mock.call.stock(self.driver, ORDER_ID, dry_run=False),
        ])

    def test_protected_and_unverified_dates_skip_with_order_id(self):
        for value, outcome in (
            ("Wed, December 02, 2026", "absolute_latest_date_skipped"),
            (None, "absolute_latest_date_unavailable"),
        ):
            with self.subTest(value=value):
                self.read.return_value = order(absolute_latest_date=value, shipping_class="rush")
                result = self.process()
                self.assertEqual(result["outcome"], outcome)
                self.assertIn(ORDER_ID, result["message"])
                self.assertEqual(result["success"], value is not None)
                self.assertEqual(result["manual_review_required"], value is None)
        self.save.assert_not_called()
        self.stock.assert_not_called()

    def test_normal_rush_order_waits_for_absolute_latest_date_before_saving(self):
        self.read.return_value = order(due_date=PROPOSED_DUE, shipping_class="rush")
        self.read.side_effect = self.open_order
        with mock.patch.object(worker, "_open_target_order"), \
             mock.patch.object(worker, "_wait_for_order_goods_page_ready", return_value=True), \
             mock.patch.object(worker, "_order_scope", return_value=True), \
             mock.patch.object(worker.time, "sleep"), \
             mock.patch.object(worker, "_extract_order_data", side_effect=[
                 {**self.read.return_value, "absolute_latest_date": None}, self.read.return_value,
             ]) as extract:
            result = worker._run_order_with_driver(self.driver, {"orderId": ORDER_ID, "colorLabel": "tan"},
                                                   "rush", "offline-report")
        self.assertEqual(extract.call_count, 2)
        self.assertEqual(result["outcome"], "push_back_saved_stock_ordered")
        self.save.assert_called_once_with(self.driver, ORDER_ID, PROPOSED_PRODUCTION, expected_due_date=PROPOSED_DUE)
        self.stock.assert_called_once()

    def test_paid_or_not_yet_overdue_order_cannot_move_its_due_date(self):
        for fields in ({"shipping_class": "rush"}, {"due_date": ORIGINAL_PRODUCTION}, {"due_date": PROPOSED_PRODUCTION}):
            with self.subTest(fields=fields):
                self.read.return_value = order(**fields)
                self.assertEqual(self.process()["outcome"], "due_date_guard_skipped")
        self.save.assert_not_called()
        self.stock.assert_not_called()

    def test_dry_run_proposes_dates_and_does_not_save(self):
        result = self.process(dry_run=True)
        self.assertEqual(result["target_due_date"], "2026-12-01")
        self.assertEqual(result["due_date"], "2026-11-16")
        self.save.assert_not_called()
        self.stock.assert_called_once_with(self.driver, ORDER_ID, dry_run=True)

    def test_missing_note_stops_before_stock(self):
        self.save.side_effect = RuntimeError("The saved Sales Note could not be confirmed.")
        result = self.process()
        self.assertEqual(result["outcome"], "push_back_due_date_extension_unverified")
        self.assertTrue(result["manual_review_required"])
        self.save.assert_called_once()
        self.stock.assert_not_called()

    def test_no_purchase_plan_cannot_extend_due_date_again(self):
        self.stock.return_value = [{"outcome": "auto_order_no_purchase_plan", "success": False}]
        result = self.process()
        self.assertEqual(result["outcome"], "push_back_no_purchase_plan_due_date_reached")
        self.assertEqual(result["due_date"], "2026-12-01")
        self.save.assert_called_once()
        self.stock.assert_called_once()

    def test_uncertain_stock_receipt_stops_before_editing_dates(self):
        self.receipt_block.return_value = "An earlier native stock request is uncertain."
        result = self.process()
        self.assertEqual(result["outcome"], "native_stock_uncertain")
        self.assertTrue(result["manual_review_required"])
        self.assertIn(self.receipt_block.return_value, result["message"])
        self.save.assert_not_called()
        self.stock.assert_not_called()

    def test_rush_push_back_verifies_a_partially_confirmed_receipt_before_editing(self):
        self.read.return_value = order(due_date=PROPOSED_DUE, shipping_class="rush")
        native = worker.crm_order_goods_worker.native_stock
        entries = [{"id": "101", "state": "confirmed", "fingerprint": "same stock"},
                   {"id": "102", "state": "review", "failureConfirmed": True}]
        self.receipt_block.side_effect = lambda _, *, submission_only=False: None if submission_only else "Review stock."
        with mock.patch.object(native, "_load", return_value={"submissionOnly": True, "entries": entries}), \
             mock.patch.object(native, "inspect_feedback_stock") as snapshot:
            saved = {"id": "101", "kind": "ordered", "stockRecorded": True, "fingerprint": "different stock"}
            snapshot.return_value = {"designs": [saved]}
            self.assertEqual(self.process()["outcome"], "native_stock_uncertain")
            self.save.assert_not_called()
            self.stock.assert_not_called()
            saved["fingerprint"] = "same stock"
            self.assertTrue(self.process()["success"])
            self.save.assert_called_once()
            self.stock.assert_called_once()

    def test_save_retry_waits_for_dates_before_accepting_or_retrying_the_save(self):
        self.read.return_value = order(due_date=PROPOSED_DUE, shipping_class="rush")
        for already_saved in (True, False):
            with self.subTest(already_saved=already_saved), ExitStack() as stack:
                self.save.reset_mock()
                self.stock.reset_mock()
                self.save.side_effect = [RuntimeError("CRM timed out during Save Order"), PROPOSED_PRODUCTION]
                reopen = stack.enter_context(mock.patch.object(worker, "_open_target_order"))
                stack.enter_context(mock.patch.object(worker, "_order_scope", return_value=True))
                stock_ready = stack.enter_context(mock.patch.object(worker, "_wait_for_order_goods_page_ready", return_value=False))
                stack.enter_context(mock.patch.object(worker.time, "sleep"))
                partial = order(due_date=None, absolute_latest_date=None)
                loaded = {**self.read.return_value, "production_date": PROPOSED_PRODUCTION if already_saved else ORIGINAL_PRODUCTION}
                extract = stack.enter_context(mock.patch.object(worker, "_extract_order_data", side_effect=[partial, loaded]))
                result = self.process()
                self.assertTrue(result["success"], result)
                reopen.assert_called_once_with(self.driver, ORDER_ID, shipping_filter="813", list_url_override="offline-report")
                stock_ready.assert_not_called()
                self.assertEqual(extract.call_count, 2)
                self.assertEqual(self.save.call_count, 1 if already_saved else 2)
                self.stock.assert_called_once()

    def test_save_retry_reports_the_specific_date_problem_without_trying_to_order_stock(self):
        self.read.return_value = order(due_date=PROPOSED_DUE, shipping_class="rush")
        checks = (
            ({"due_date": None}, "could not read the CRM Due Date"),
            ({"due_date": date(2026, 12, 2)}, "Due Date changed from 2026-12-01 to 2026-12-02"),
            ({"absolute_latest_date": None}, "could not verify that Absolute Latest Date was blank"),
            ({"absolute_latest_date": "12/02/26"}, "Absolute Latest Date is now set to 12/02/26"),
            ({"production_date": None}, "could not read the saved CRM Production Date"),
            ({"production_date": date(2026, 11, 27)}, "Production Date changed from 2026-11-29 to 2026-11-27"),
        )
        first_error = "CRM timed out during Save Order"
        self.save.side_effect = RuntimeError(first_error)
        for fields, expected_message in checks:
            with self.subTest(fields=fields), ExitStack() as stack:
                self.save.reset_mock()
                stack.enter_context(mock.patch.object(worker, "safe_take_screenshot"))
                stack.enter_context(mock.patch.object(worker, "_open_target_order"))
                stack.enter_context(mock.patch.object(worker, "_order_scope", return_value=True))
                stack.enter_context(mock.patch.object(worker.time, "monotonic", side_effect=[0, 13]))
                stack.enter_context(mock.patch.object(worker, "_extract_order_data", return_value={**self.read.return_value, **fields}))
                result = self.process()
                self.assertEqual(result["outcome"], "push_back_save_review_required")
                self.assertIn(expected_message, result["message"])
                self.assertEqual(result["save_retry_errors"], [first_error])
                self.save.assert_called_once()
                self.stock.assert_not_called()

    def test_save_retry_stops_when_refreshed_notes_show_a_shortage(self):
        self.read.return_value = order(due_date=PROPOSED_DUE, shipping_class="rush")
        self.save.side_effect = RuntimeError("CRM production date did not persist")
        issue = "Tab 1 · ST640LS - Silver - L · CRM reports no available inventory after an earlier delivery delay"
        with mock.patch.object(worker, "_refresh_and_read_order_for_save_retry", return_value=self.read.return_value), \
             mock.patch.object(worker, "_verified_stock_issues", side_effect=[[], [issue]]):
            result = self.process()
        self.assertEqual(result["outcome"], "push_back_stock_issue_skipped")
        self.assertEqual(result["stock_issues"], [issue])
        self.assertEqual(result["saved_production_dates"], [])
        self.assertFalse(result["stock_order_attempted"])
        self.save.assert_called_once()
        self.stock.assert_not_called()

    def test_save_retry_stops_when_the_refreshed_order_never_loads(self):
        self.read.return_value = order(due_date=PROPOSED_DUE, shipping_class="rush")
        self.save.side_effect = RuntimeError("Save interrupted")
        for error in (TimeoutException("CRM order missing"), None):
            with self.subTest(error=error), ExitStack() as stack:
                self.save.reset_mock()
                stack.enter_context(mock.patch.object(worker, "safe_take_screenshot"))
                stack.enter_context(mock.patch.object(worker, "_open_target_order", side_effect=error))
                stack.enter_context(mock.patch.object(worker, "_order_scope", return_value=False))
                stack.enter_context(mock.patch.object(worker.time, "monotonic", side_effect=[0, 13]))
                extract = stack.enter_context(mock.patch.object(worker, "_extract_order_data"))
                result = self.process()
                self.assertEqual(result["outcome"], "push_back_save_review_required")
                self.assertIn("could not confirm that the refreshed CRM order was ready", result["message"])
                extract.assert_not_called()
                self.save.assert_called_once()
                self.stock.assert_not_called()


class CrmDueDateExtensionSaveTests(unittest.TestCase):
    def test_absolute_latest_date_reads_screenshot_fields_and_fails_closed(self):
        for value in ("", "Wed, December 02, 2026"):
            with self.subTest(value=value):
                body = f"Sales Notes\nExisting note\nAbsolute Latest Date:\n{value}\nEvent Date:\nStock Checked:"
                self.assertEqual(bypass._absolute_latest_date_from_text(body), value)
                self.assertIsNone(bypass._absolute_latest_date_from_text(body + "\n" + body))
        self.assertIsNone(bypass._absolute_latest_date_from_text("Absolute Latest Date:"))
        self.assertIsNone(bypass._absolute_latest_date_from_text("Event Date:"))

    def test_free_shipping_requires_a_known_zero_charge(self):
        for charge, expected in (("0.00", True), (0, True), ("0.01", False), ("25.00", False), (None, False), ("", False)):
            with self.subTest(charge=charge), mock.patch("crm_product_separator._order_scope", return_value=charge):
                self.assertEqual(bypass._crm_order_has_free_shipping(mock.Mock()), expected)

    def test_extension_checks_saved_dates_and_note_after_reload(self):
        driver = mock.Mock()
        for note_saved in (True, False):
            with self.subTest(note_saved=note_saved), ExitStack() as stack:
                changed = order(production_date=PROPOSED_PRODUCTION, due_date=PROPOSED_DUE)
                stack.enter_context(mock.patch.object(bypass, "_extract_order_data", side_effect=[order(), changed]))
                stack.enter_context(mock.patch.object(bypass, "_crm_order_has_free_shipping", return_value=True))
                stack.enter_context(mock.patch.object(bypass, "_crm_editor_due_date", side_effect=[ORIGINAL_DUE, PROPOSED_DUE]))
                stack.enter_context(mock.patch.object(bypass, "_crm_editor_production_date", return_value=PROPOSED_PRODUCTION))
                stack.enter_context(mock.patch.object(bypass.time, "sleep"))
                for name in ("_wait_for_text", "_wait_for_crm_shipping_method_selection", "_acknowledge_crm_production_date_warning"):
                    stack.enter_context(mock.patch.object(bypass, name, return_value=False))
                stack.enter_context(mock.patch.object(bypass, "_find_clickable_by_text", side_effect=["edit", "save"]))
                steps = mock.Mock()
                clicks = stack.enter_context(mock.patch.object(bypass, "_click_with_fallback"))
                dates = stack.enter_context(mock.patch.object(bypass, "_set_crm_edit_date_field", side_effect=lambda _, field, date, **kwargs: date))
                stage = stack.enter_context(mock.patch.object(bypass, "_stage_crm_sales_note"))
                reload = stack.enter_context(mock.patch.object(bypass, "_reload_crm_order_for_production_verify", return_value=True))
                verify = stack.enter_context(mock.patch.object(bypass, "_crm_sales_note_saved", return_value=note_saved))
                for name, method in (("click", clicks), ("dates", dates), ("stage", stage), ("reload", reload), ("verify", verify)):
                    steps.attach_mock(method, name)
                args = (driver, ORDER_ID, PROPOSED_PRODUCTION, ORIGINAL_DUE, (PROPOSED_DUE, NOTE, ORIGINAL_PRODUCTION))
                if note_saved:
                    self.assertEqual(bypass._change_crm_production_date(*args), PROPOSED_PRODUCTION)
                else:
                    with self.assertRaisesRegex(RuntimeError, "saved Sales Note"):
                        bypass._change_crm_production_date(*args)
                self.assertEqual(steps.mock_calls, [
                    mock.call.click(driver, "edit"),
                    mock.call.dates(driver, "Due Date", PROPOSED_DUE, selector=bypass.CRM_DUE_DATE_EDITOR_SELECTOR),
                    mock.call.dates(driver, "Production Date", PROPOSED_PRODUCTION),
                    mock.call.stage(driver, NOTE),
                    mock.call.click(driver, "save"),
                    mock.call.reload(driver, ORDER_ID),
                    mock.call.verify(driver, NOTE),
                ])


if __name__ == "__main__":
    unittest.main()
