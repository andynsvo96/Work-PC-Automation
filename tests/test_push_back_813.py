"""Isolated regressions for the report 813 note gate and scoped stock ordering."""

import sys
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
import crm_push_back as worker
import crm_push_back_813 as notes


ORDER_ID = "5663532"
REPORT_URL = "https://crm.example/report/813"
ROW = {"orderId": ORDER_ID, "colorLabel": "purple"}
PRODUCTION = date(2026, 12, 2)
DUE = date(2026, 12, 10)
HOODIE = ("PC90YH", "Olive Drab Green", "YS")
SHIRT = ("G180B", "Safety Pink", "YXS")
SHORTAGE = "do not have available inventory"
DELAY = "are unable to be delivered on time"


def stock(design_id, number, po, *variants):
    return {"id": design_id, "number": number, "po": po, "variants": variants, "selected": False}


HOLLIE = stock("717", 7, "H-Fixture741", HOODIE)
OTHER = stock("718", 8, "H-Fixture742", SHIRT)


def card(tab, reason, product, minute="59", day=30):
    return {"author": "Auto Ordering", "date": f"Nov {day}, 2026 @ 07:{minute} AM",
            "text": f"Unable to order stock for {tab['po']} - The following products {reason}: {product}"}


def order(production=PRODUCTION):
    return {"production_date": production, "due_date": DUE, "absolute_latest_date": "", "order_type": "mach6"}


def inventory(tab, kind):
    return {"id": tab["id"], "kind": kind, "stockRecorded": kind == "ordered",
            "eligible": kind == "eligible", "fingerprint": tab["po"]}


class Report813Tests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        patch = lambda mod, name, **kwargs: stack.enter_context(mock.patch.object(mod, name, **kwargs))
        self.driver = mock.Mock()
        patch(worker, "date").today.return_value = PRODUCTION
        patch(worker, "_publish_status")
        patch(worker, "_crm_order_has_free_shipping", return_value=True)
        patch(worker, "_page_indicates_push_back_stock_already_ordered", return_value=False)
        patch(worker.crm_order_goods_worker.native_stock, "recovery_block", return_value=None)
        self.open = patch(worker, "_open_and_read_order", return_value=order())
        self.save = patch(worker, "_change_crm_production_date_with_retry", return_value=(date(2026, 12, 3), 0, None))
        self.scoped = patch(notes, "order_delivery_tabs")
        self.legacy = patch(worker, "_run_order_goods_with_push_back_status", return_value=[{"success": True}])
        patch(worker, "_wait_for_push_back_stock_confirmation", return_value=True)
        patch(notes, "read_designs", return_value=[HOLLIE, OTHER])
        self.inventory = patch(notes, "_inventory_states")
        self.read = patch(notes, "read_notes")

    def states(self, first="eligible", second="ordered"):
        return {tab["id"]: inventory(tab, kind) for tab, kind in zip((HOLLIE, OTHER), (first, second))}

    def run_order(self, mode="813", url=REPORT_URL, dry_run=False):
        return worker._run_order_with_driver(self.driver, ROW, mode, url, dry_run=dry_run)

    def test_new_shortage_replaces_older_delays_and_skips_before_date_guard(self):
        self.inventory.return_value = self.states()
        self.open.return_value = {**order(date(2026, 12, 9))}
        self.read.return_value = [
            card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", day=24),
            card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Grn - YS"),
            card(OTHER, DELAY, "G180B - Safety Pink - YXS"),
        ]
        result = self.run_order()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["outcome"], "push_back_stock_issue_skipped")
        self.assertIn("Tab 7 · PC90YH - Olive Drab Grn - YS", result["message"])
        self.save.assert_not_called()
        self.scoped.assert_not_called()

    def test_open_delay_proceeds_while_a_separate_shortage_is_reported(self):
        self.inventory.side_effect = [self.states(second="eligible"), self.states(second="ordered")]
        self.read.return_value = [
            card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Grn - YS"),
            card(OTHER, DELAY, "G180B - Safety Pink - YXS"),
        ]
        self.open.side_effect = [order(), order(date(2026, 12, 3))]
        self.scoped.return_value = [{"design_id": OTHER["id"], "success": True, "outcome": "auto_order_succeeded"}]
        result = self.run_order()
        self.assertTrue(result["stock_order_success"], result)
        self.assertEqual(result["outcome"], "push_back_saved_stock_ordered")
        self.assertEqual(list(self.scoped.call_args.args[2]), [OTHER["id"]])
        self.assertIn("PC90YH", result["stock_issues"][0])
        self.save.assert_called_once()
        self.legacy.assert_not_called()

    def test_delivery_only_tab_proceeds_when_inventory_renders_after_order_page(self):
        self.inventory.side_effect = [self.states(first="initializing"), self.states(), self.states(first="ordered")]
        self.read.return_value = [card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS")]
        self.open.side_effect = [order(), order(date(2026, 12, 3))]
        self.scoped.return_value = [{"design_id": HOLLIE["id"], "success": True, "outcome": "auto_order_succeeded"}]

        result = self.run_order()

        self.assertEqual(result["outcome"], "push_back_saved_stock_ordered")
        self.assertEqual(list(self.scoped.call_args.args[2]), [HOLLIE["id"]])
        self.save.assert_called_once()
        self.scoped.assert_called_once()

    def test_same_tab_with_both_reasons_is_reviewed_without_saving(self):
        self.inventory.return_value = self.states()
        self.read.return_value = [
            card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Grn - YS"),
            card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS"),
        ]
        result = self.run_order()
        self.assertEqual(result["outcome"], "push_back_stock_notes_review")
        self.assertTrue(result["manual_review_required"])
        self.save.assert_not_called()

    def test_mixed_order_does_not_fall_back_to_order_wide_purchasing(self):
        self.inventory.return_value = self.states(second="eligible")
        self.read.return_value = [
            card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Grn - YS"),
            card(OTHER, DELAY, "G180B - Safety Pink - YXS"),
        ]
        self.open.side_effect = [order(), order(date(2026, 12, 3))]
        self.scoped.return_value = [
            {"design_id": OTHER["id"], "success": False, "outcome": "auto_order_shipment_cost_exceeded"},
        ]
        with mock.patch.object(worker, "_run_shipping_bypasser_with_current_crm_driver") as bypass:
            result = self.run_order()
        self.assertEqual(result["outcome"], "push_back_stock_notes_review")
        self.assertIn("PC90YH", result["stock_issues"][0])
        bypass.assert_not_called()

    def test_confirmed_shortage_after_no_plan_stops_further_changes(self):
        self.inventory.return_value = self.states()
        self.read.side_effect = [
            [card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", minute="46")],
            [card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Grn - YS")],
        ]
        self.open.side_effect = [order(), order(date(2026, 12, 3))]
        self.scoped.return_value = [{"design_id": HOLLIE["id"], "success": False, "outcome": "auto_order_no_purchase_plan"}]
        result = self.run_order()
        self.assertTrue(result["success"], result)
        self.assertEqual(result["outcome"], "push_back_stock_issue_skipped")
        self.assertEqual(result["saved_production_dates"], ["2026-12-03"])
        self.save.assert_called_once()

    def test_fresh_delay_retries_and_stale_delay_stops(self):
        for next_minute in ("46", "59"):
            with self.subTest(next_minute=next_minute):
                self.save.reset_mock()
                self.save.side_effect = [(date(2026, 12, 3), 0, None), (date(2026, 12, 4), 0, None)]
                self.inventory.side_effect = [self.states(), self.states(), self.states(first="ordered")]
                self.read.side_effect = [
                    [card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", minute="46")],
                    [card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", minute=next_minute)],
                ]
                self.open.side_effect = [order(), order(date(2026, 12, 3)), order(date(2026, 12, 4))]
                self.scoped.side_effect = [
                    [{"design_id": HOLLIE["id"], "success": False, "outcome": "auto_order_no_purchase_plan"}],
                    [{"design_id": HOLLIE["id"], "success": True, "outcome": "auto_order_succeeded"}],
                ]
                result = self.run_order()
                self.assertEqual(result["success"], next_minute == "59", result)
                self.assertEqual(self.save.call_count, 2 if next_minute == "59" else 1)

    def test_fresh_delay_on_separate_tab_can_retry_when_another_tab_becomes_mixed(self):
        self.save.side_effect = [(date(2026, 12, 3), 0, None), (date(2026, 12, 4), 0, None)]
        self.inventory.side_effect = [self.states(second="eligible"), self.states(second="eligible"), self.states()]
        first_delay = card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", minute="46")
        other_delay = card(OTHER, DELAY, "G180B - Safety Pink - YXS", minute="46")
        mixed = [
            card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Grn - YS"),
            card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS"),
        ]
        self.read.side_effect = [[first_delay, other_delay],
                                 [*mixed, card(OTHER, DELAY, "G180B - Safety Pink - YXS")], mixed]
        self.open.side_effect = [order(), order(date(2026, 12, 3)), order(date(2026, 12, 4))]
        self.scoped.side_effect = [
            [{"design_id": tab["id"], "success": False, "outcome": "auto_order_no_purchase_plan"}
             for tab in (HOLLIE, OTHER)],
            [{"design_id": OTHER["id"], "success": True, "outcome": "auto_order_succeeded"}],
        ]
        result = self.run_order()
        self.assertTrue(result["manual_review_required"])
        self.assertIn("confirmed stock ordered on 1", result["message"])
        self.assertEqual(list(self.scoped.call_args.args[2]), [OTHER["id"]])

    def test_other_reports_use_the_existing_stock_workflow(self):
        self.inventory.return_value = self.states()
        self.read.return_value = [card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS")]
        result = self.run_order("rush")
        self.assertTrue(result["success"], result)
        self.legacy.assert_called_once()
        self.scoped.assert_not_called()

    def test_rush_reports_new_stock_issue_for_same_po_and_size(self):
        polo = stock("719", 1, "H-Fixture747", ("ST640LS", "Silver", "L"))
        with mock.patch.object(notes, "read_designs", return_value=[polo]):
            self.inventory.return_value = {polo["id"]: inventory(polo, "eligible")}
            self.read.return_value = [
                {**card(polo, DELAY, "ST640LS - Silver - L"), "date": "Nov 30, 2026 @ 02:07 PM"},
                {**card(polo, SHORTAGE, "ST640LS - Silver - L"), "date": "Nov 30, 2026 @ 03:42 PM"},
            ]
            result = self.run_order("rush")

        self.assertEqual(result["outcome"], "push_back_stock_issue_skipped")
        self.assertIn("ST640LS - Silver - L · CRM reports no available inventory after an earlier delivery delay", result["stock_issues"][0])
        self.save.assert_not_called()
        self.legacy.assert_not_called()

    def test_rush_does_not_classify_a_shortage_for_another_size_or_po(self):
        self.inventory.return_value = self.states()
        self.read.return_value = [
            card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", minute="46"),
            card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Green - YL"),
            card(OTHER, SHORTAGE, "PC90YH - Olive Drab Green - YS"),
        ]
        result = self.run_order("rush")
        self.assertTrue(result["success"], result)
        self.save.assert_called_once()
        self.legacy.assert_called_once()

    def test_rush_stops_date_changes_after_no_plan_and_new_shortage(self):
        self.inventory.return_value = self.states()
        delay = card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", minute="46")
        self.read.side_effect = [[delay], [delay, card(HOLLIE, SHORTAGE, "PC90YH - Olive Drab Grn - YS")]]
        self.legacy.return_value = [{"success": False, "outcome": "auto_order_no_purchase_plan"}]
        result = self.run_order("rush")
        self.assertEqual(result["outcome"], "push_back_stock_issue_skipped")
        self.assertEqual(result["saved_production_dates"], ["2026-12-03"])
        self.assertIn("after an earlier delivery delay", result["message"])
        self.save.assert_called_once()
        self.legacy.assert_called_once()

    def test_stale_item_or_missing_notes_stop_before_a_save(self):
        self.inventory.return_value = self.states()
        for cards, reason in (
            ([card(HOLLIE, DELAY, "PC90YH - Black - YS")], "does not match the current style, color, or size"),
            ([card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS", minute="xx")], "timestamp"),
            ([card(HOLLIE, "could not be placed", "PC90YH - Olive Drab Green - YS")], "unrecognized stock reason"),
            ([], "no Auto Ordering stock note"),
        ):
            with self.subTest(reason=reason):
                self.read.return_value = cards
                result = self.run_order()
                self.assertEqual(result["outcome"], "push_back_stock_notes_review")
                self.assertIn(HOLLIE["po"], result["message"])
                self.assertIn(reason, result["message"])
        self.save.assert_not_called()
        self.scoped.assert_not_called()

    def test_note_loading_failure_and_unverified_controls_name_their_tabs(self):
        self.inventory.return_value = self.states(second="initializing")
        self.read.side_effect = notes.TimeoutException("notes did not load")
        with mock.patch.object(notes, "WebDriverWait") as wait:
            wait.return_value.until.side_effect = notes.TimeoutException()
            result = self.run_order()
        self.assertIn(f"Tab 7 ({HOLLIE['po']}) needs review because CRM Sales Automated Notes did not load", result["message"])
        self.assertIn(f"Tab 8 ({OTHER['po']}) needs review because CRM stock controls did not become ready", result["message"])
        self.save.assert_not_called()
        self.scoped.assert_not_called()


class Report813ReceiptTests(unittest.TestCase):
    def test_note_reader_waits_for_the_toggle_and_restores_sales_notes(self):
        driver = mock.Mock()
        records = [card(HOLLIE, DELAY, "PC90YH - Olive Drab Green - YS")]
        driver.execute_script.side_effect = [None, None, records]
        automated = mock.Mock(text="Automated Notes (1)")
        sales = mock.Mock(text="Sales Notes")

        def poll(callback):
            for _ in range(2):
                result = callback(driver)
                if result:
                    return result
            raise notes.TimeoutException()

        with mock.patch.object(notes, "WebDriverWait") as wait, \
             mock.patch.object(notes, "_visible_toggle", side_effect=[None, automated, sales]), \
             mock.patch.object(notes.goods, "_click_with_fallback") as click:
            wait.return_value.until.side_effect = poll
            self.assertEqual(notes.read_notes(driver), records)
            self.assertEqual(click.call_args_list, [mock.call(driver, automated), mock.call(driver, sales)])

    def test_confirmed_sibling_receipt_requires_matching_saved_stock(self):
        record = {"submissionOnly": True, "entries": [
            {"id": OTHER["id"], "state": "confirmed", "fingerprint": OTHER["po"]},
            {"id": HOLLIE["id"], "state": "review", "failureConfirmed": True},
        ]}
        driver = mock.Mock()
        native = notes.goods.native_stock
        with mock.patch.object(native, "recovery_block", side_effect=lambda _, **kwargs: None if kwargs else "Blocked"), \
             mock.patch.object(native, "_load", return_value=record), \
             mock.patch.object(native, "inspect_feedback_stock") as snapshot:
            snapshot.return_value = {"designs": [inventory(OTHER, "ordered")]}
            self.assertIsNone(notes.recovery_block(driver, ORDER_ID))
            snapshot.return_value = {"designs": [{**inventory(OTHER, "ordered"), "fingerprint": "changed"}]}
            self.assertEqual(notes.recovery_block(driver, ORDER_ID), "Blocked")
            snapshot.return_value = {"designs": [inventory(OTHER, "ordered")]}
            record["entries"][1]["failureConfirmed"] = False
            self.assertEqual(notes.recovery_block(driver, ORDER_ID), "Blocked")


if __name__ == "__main__":
    unittest.main()
