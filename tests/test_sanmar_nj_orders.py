import copy
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "workers"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import crm_shipping_bypasser as worker
import server


NJ = worker.NJ_WAREHOUSE
VA = "Richmond, VA"
OH = "Cincinnati, OH"


class NjStockOrderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.object(worker, "NJ_STOCK_ORDER_STATE_DIR", self.temp.name))
        self.product = {"index": 1, "product_id": "PC54", "color": "Navy", "quantities": {"S": 2, "M": 3, "XL": 5, "2XL": 4}}
        self.order = {
            "order_id": "5000001", "po": "H-CJVillafra302", "product_id": "PC54", "color": "Navy",
            "products": [self.product], "quantities": self.product["quantities"],
            "production_date": worker.datetime(2026, 10, 5).date(),
            "due_date": worker.datetime(2026, 10, 7).date(), "shipping_class": "rush",
            "order_type": "inhouse", "stock_tab_index": 1,
        }
        self.inventory = [
            {"warehouse": NJ, "stock": {"S": 12, "M": 13}},
            {"warehouse": VA, "stock": {"S": 50, "M": 50, "XL": 15}},
            {"warehouse": OH, "stock": {"2XL": 14}},
        ]
        self.cart = []
        self.pending = []
        self.rows = set()
        self.events = []
        self.current_style = "PC54"
        self.current_color = "Navy"
        self.shipping_mode = None
        self.checkout_counts = {}
        self.fail_add_checkout = None
        self.fail_submit = None
        self.fail_record = None
        self.cleanup_ok = True
        self.note_visible = True
        self.note = ""
        self.eta = worker.datetime(2026, 10, 6).date()
        self.eta_by_warehouse = {}
        self.crm = mock.Mock()
        self.sanmar = object()
        self.crm.execute_script.side_effect = lambda script, note: self.note_visible and note == self.note

        def search(_driver, style, **kwargs):
            self.current_style = style

        def color(_driver, label, **kwargs):
            self.current_color = label

        def quantities(_driver, warehouse, sizes):
            self.pending[:] = [
                {"warehouse": warehouse, "size": size, "quantity": qty, "style": self.current_style, "color": self.current_color}
                for size, qty in sizes.items()
            ]
            self.events.append(("fill", warehouse, dict(sizes)))

        def add(_driver):
            self.cart.extend(self.pending)
            self.pending.clear()

        def clear(_driver, order_id):
            if self.cleanup_ok:
                self.cart.clear()
            return {"success": self.cleanup_ok, "message": "Cart cleared"}

        def shipping(_driver, order_type, warehouse, **kwargs):
            self.shipping_mode = "pickup" if order_type == "inhouse" and warehouse == NJ else "ship"
            self.events.append(("shipping", warehouse, self.shipping_mode))
            return {"ship_mode": self.shipping_mode, "address": "Mach 6 Manufacturing" if order_type == "mach6" else NJ if warehouse == NJ else "123 EZ TEES INC"}

        def eta(_driver, order_type, **kwargs):
            names = tuple(kwargs["selected_warehouses"])
            self.checkout_counts[names] = self.checkout_counts.get(names, 0) + 1
            if self.fail_add_checkout == self.checkout_counts[names]:
                self.fail_add_checkout = None
                raise RuntimeError("ADD checkout could not be read")
            dates = {name: self.eta_by_warehouse.get(name, self.eta) for name in names}
            return {"eta": max(dates.values()), "eta_by_warehouse": {name: str(value) for name, value in dates.items()}}

        def submit(_driver, po, dry_run=False, shipping_requirements=None):
            self.assertEqual(shipping_requirements["order_type"], self.order["order_type"])
            self.assertEqual(shipping_requirements["shipping"]["ship_mode"], self.shipping_mode)
            if dry_run:
                self.events.append(("review", po))
                return "dry_run_review_ready"
            receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
            if receipt:
                group = next(group for group in receipt["groups"] if group["po"] == po)
                self.assertEqual(group["state"], "submitting", "Submit intent must be durable before purchase")
            self.events.append(("buy", po, self.shipping_mode, copy.deepcopy(self.cart)))
            self.cart.clear()
            if self.fail_submit == po:
                self.fail_submit = None
                raise RuntimeError("Thank-you page timed out after clicking Submit")
            return "submitted"

        def confirmation(_driver, order_id, po):
            return {"po": po, "po_confirmed": True, "url": f"https://www.sanmar.com/orders/{po}", "web_reference": po}

        def record(_driver, order_id, po, **kwargs):
            if self.fail_record == po:
                self.fail_record = None
                raise RuntimeError("CRM manual-order save failed")
            self.rows.add(po)
            self.order["active_panel_stock_ordered"] = True
            self.events.append(("record", po, kwargs.get("add_box", False)))
            return "recorded"

        def save_note(_driver, order_id, note):
            self.note = note
            self.events.append(("note", note))
            return "recorded"

        patches = {
            "_require_crm_order_ready_once_with_refresh": {}, "_wait_for_order_goods_page_ready": {}, "_publish_status": {},
            "_extract_order_data": {"side_effect": lambda *args, **kwargs: self.order},
            "_pending_shipping_bypass_submission": {"return_value": None},
            "_saved_shipping_bypass_confirmation": {"return_value": None},
            "_historical_shipping_bypass_po_exists": {"return_value": False},
            "_crm_stock_order_yellow_visual_exists": {"side_effect": lambda _driver, po: po in self.rows},
            "_crm_manual_order_row_exists": {"side_effect": lambda _driver, po, **kwargs: po in self.rows},
            "safe_get_with_partial_load": {}, "safe_take_screenshot": {}, "_ensure_sanmar_logged_in": {},
            "_sanmar_cart_has_items": {"side_effect": lambda _driver: {"hasItems": bool(self.cart)}},
            "_search_sanmar_product": {"side_effect": search}, "_select_sanmar_color": {"side_effect": color},
            "_wait_for_sanmar_inventory": {"side_effect": lambda *args, **kwargs: self.inventory},
            "_sanmar_closed_warehouses": {"return_value": set()},
            "_fill_sanmar_quantities": {"side_effect": quantities}, "_add_current_product_to_box": {"side_effect": add},
            "_wait_for_sanmar_cart_lines": {"side_effect": lambda *args, **kwargs: copy.deepcopy(self.cart)},
            "_click_sanmar_button": {}, "_wait_for_text": {},
            "_select_shipping_destination": {"side_effect": shipping},
            "_select_ups_eta_for_shipping_plan": {"side_effect": eta}, "_clear_sanmar_cart": {"side_effect": clear},
            "_change_crm_production_date": {"side_effect": lambda _driver, order_id, target, **_kwargs: target},
            "_change_crm_due_date": {"side_effect": lambda _driver, order_id, target: target},
            "_fill_review_and_submit": {"side_effect": submit}, "_capture_sanmar_confirmation": {"side_effect": confirmation},
            "_remember_pending_shipping_bypass_submission": {}, "_mark_pending_shipping_bypass_submission_recorded": {},
            "_record_crm_manual_order": {"side_effect": record}, "_append_crm_production_note": {"side_effect": save_note},
        }
        self.mocks = {name: self.stack.enter_context(mock.patch.object(worker, name, **options)) for name, options in patches.items()}

    def run_order(self, **kwargs):
        return worker._process_open_order(self.crm, self.sanmar, self.order["order_id"], stock_tab_index=1, stock_tab_count=1, **kwargs)

    def purchases(self):
        return [event for event in self.events if event[0] == "buy"]

    def test_nj_is_purchased_first_with_original_po_and_add_has_exact_remaining_stock(self):
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertTrue(result["stock_order_complete"])
        purchases = self.purchases()
        self.assertEqual([event[1] for event in purchases], ["H-CJVillafra302", "ADD-H-CJVillafra302"])
        self.assertEqual([event[2] for event in purchases], ["pickup", "ship"])
        self.assertEqual([(row["size"], row["quantity"], row["warehouse"]) for row in purchases[0][3]], [("S", 2, NJ), ("M", 3, NJ)])
        self.assertEqual([(row["size"], row["quantity"], row["warehouse"]) for row in purchases[1][3]], [("XL", 5, VA), ("2XL", 4, OH)])
        self.assertEqual([event for event in self.events if event[0] == "record"], [("record", "H-CJVillafra302", False), ("record", "ADD-H-CJVillafra302", True)])
        first_buy = self.events.index(purchases[0])
        self.assertIn(("review", "ADD-H-CJVillafra302"), self.events[:first_buy])
        for call in self.mocks["_select_ups_eta_for_shipping_plan"].call_args_list:
            self.assertNotIn(NJ, call.kwargs["selected_warehouses"])
        self.assertEqual(result["production_note"],
            "tab 1: Add box PO ADD-H-CJVillafra302 — 2 boxes from sanmar with the same PO\n"
            "Add box for Navy PC54 for size XL (5 pc) from VA.\n"
            "Add box for Navy PC54 for size 2XL (4 pc) from OH.")
        receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
        self.assertTrue(receipt["complete"])
        self.assertEqual([group["state"] for group in receipt["groups"]], ["recorded", "recorded"])

    def test_complete_va_shipment_is_preferred_over_unnecessary_nj_add_split(self):
        self.inventory[1]["stock"]["2XL"] = 50
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"]])
        self.assertEqual(result["warehouses"], [VA])
        self.assertEqual(self.purchases()[0][2], "ship")
        self.assertIsNone(worker._load_nj_stock_order(self.order["order_id"], self.order["po"]))
        self.assertIsNone(result["production_note"])

    def test_same_size_quantity_is_split_between_nj_and_add(self):
        self.product["quantities"] = self.order["quantities"] = {"XL": 5}
        self.inventory = [{"warehouse": NJ, "stock": {"XL": 14}}, {"warehouse": VA, "stock": {"XL": 11}}]
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual([event[3][0]["quantity"] for event in self.purchases()], [4, 1])
        self.assertIn("XL (1 pc) from VA", result["production_note"])

    def test_same_add_size_from_two_warehouses_includes_each_quantity(self):
        self.product["quantities"] = self.order["quantities"] = {"S": 2, "XL": 5}
        self.inventory = [{"warehouse": NJ, "stock": {"S": 12}}, {"warehouse": VA, "stock": {"XL": 13}}, {"warehouse": OH, "stock": {"XL": 12}}]
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertIn("XL (3 pc) from VA", result["production_note"])
        self.assertIn("XL (2 pc) from OH", result["production_note"])

    def test_normalized_youth_sizes_use_crm_labels_in_add_note(self):
        self.product["product_name"] = "Youth Tee"
        self.product["quantities"] = self.order["quantities"] = {"YS": 2, "YXL": 3}
        self.inventory = [{"warehouse": NJ, "stock": {"S": 12}}, {"warehouse": VA, "stock": {"XL": 13}}]
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertIn("YXL (3 pc) from VA", result["production_note"])

    def test_buffer_override_can_use_low_nj_stock_without_changing_add_po_rule(self):
        self.inventory = [{"warehouse": NJ, "stock": {"S": 2, "M": 3}}, {"warehouse": VA, "stock": {"XL": 5, "2XL": 4}}]
        result = self.run_order(allow_low_stock_buffer=True)
        self.assertTrue(result["success"], result["message"])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"], f"ADD-{self.order['po']}"])

    def test_multiple_products_and_colors_keep_separate_add_note_lines(self):
        second = {"index": 2, "product_id": "PC61", "color": "Red", "quantities": {"S": 2, "M": 3, "XL": 5, "2XL": 4}}
        self.order["products"].append(second)
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertIn("Navy PC54 for size XL (5 pc) from VA", result["production_note"])
        self.assertIn("Red PC61 for size XL (5 pc) from VA", result["production_note"])
        self.assertIn("Red PC61 for size 2XL (4 pc) from OH", result["production_note"])

    def test_no_nj_stock_keeps_original_po_and_existing_process(self):
        self.inventory = [{"warehouse": VA, "stock": {size: 50 for size in self.product["quantities"]}}]
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"]])
        self.assertIsNone(worker._load_nj_stock_order(self.order["order_id"], self.order["po"]))
        self.assertIsNone(result["production_note"])

    def test_closed_nj_is_not_used_and_does_not_add_po_prefix(self):
        self.mocks["_sanmar_closed_warehouses"].return_value = {NJ}
        self.inventory[1]["stock"]["2XL"] = 50
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"]])
        self.assertNotIn(NJ, result["warehouses"])

    def test_inhouse_complete_nj_order_stops_for_normal_crm_ordering(self):
        self.inventory = [{"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}}]
        for override in (False, True):
            with self.subTest(buffer_override=override):
                result = self.run_order(allow_low_stock_buffer=override)
                self.assertFalse(result["success"])
                self.assertEqual(result["outcome"], "nj_only_crm_ordering_required")
        self.assertEqual(self.purchases(), [])
        self.mocks["_fill_sanmar_quantities"].assert_not_called()
        self.mocks["_select_ups_eta_for_shipping_plan"].assert_not_called()

    def test_manual_single_nj_only_order_uses_original_po_pickup_and_retry_does_not_rebuy(self):
        self.inventory = [{"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}}]
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(worker, "_build_crm_session_driver", return_value=self.crm))
            stack.enter_context(mock.patch.object(worker, "_build_sanmar_driver", return_value=self.sanmar))
            stack.enter_context(mock.patch.object(worker, "_open_target_order"))
            stack.enter_context(mock.patch.object(worker, "_find_stock_tabs", return_value=[{"label": self.order["po"]}]))
            stack.enter_context(mock.patch.object(worker, "_visible_design_tab_number_hints", return_value=[]))
            stack.enter_context(mock.patch.object(worker, "safe_driver_quit"))
            result = worker._run_single(self.order["order_id"], visible=True, allow_nj_only_pickup=True)
            retried = worker._run_single(self.order["order_id"], visible=True, allow_nj_only_pickup=True)

        self.assertTrue(result["success"], result["message"])
        self.assertTrue(result["nj_only_pickup_allowed"])
        self.assertFalse(result["stock_buffer_override"])
        report = result["report"][0]
        self.assertEqual(report["warehouses"], [NJ])
        self.assertEqual([(event[1], event[2]) for event in self.purchases()], [(self.order["po"], "pickup")])
        self.assertEqual({row["size"]: row["quantity"] for row in self.purchases()[0][3]}, self.product["quantities"])
        self.assertEqual([event for event in self.events if event[0] == "record"], [("record", self.order["po"], False)])
        self.assertEqual(report["sanmar_confirmation"]["po"], self.order["po"])
        self.assertIsNone(report["production_note"])
        self.assertTrue(retried["success"])
        self.assertEqual(retried["report"][0]["outcome"], "already_stock_ordered")
        self.mocks["_remember_pending_shipping_bypass_submission"].assert_called_once()
        for name in ("_select_ups_eta_for_shipping_plan", "_change_crm_production_date", "_change_crm_due_date", "_append_crm_production_note"):
            self.mocks[name].assert_not_called()

    def test_custom_report_batch_uses_nj_pickup_with_original_po(self):
        self.inventory = [{"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}}]
        with (
            mock.patch.object(worker, "_build_crm_session_driver", return_value=self.crm),
            mock.patch.object(worker, "_build_sanmar_driver", return_value=self.sanmar),
            mock.patch.object(worker, "_collect_batch_order_ids_with_driver", return_value=[self.order["order_id"]]),
            mock.patch.object(worker, "_open_target_order"),
            mock.patch.object(worker, "_find_stock_tabs", return_value=[{"label": self.order["po"]}]),
            mock.patch.object(worker, "_visible_design_tab_number_hints", return_value=[]),
            mock.patch.object(worker, "safe_driver_quit"),
        ):
            options = {"list_url": "https://crm.example/report", "batch_size": 1, "visible": True}
            automatic = worker._run_batch(**options)
            self.inventory[0]["stock"] = self.product["quantities"].copy()
            below_buffer = worker._run_batch(**options, allow_nj_only_pickup=True)
            self.assertEqual(self.purchases(), [])
            self.inventory[0]["stock"] = {size: 50 for size in self.product["quantities"]}
            custom = worker._run_batch(**options, allow_nj_only_pickup=True)
            repeated = worker._run_batch(**options, allow_nj_only_pickup=True)

        self.assertFalse(automatic["nj_only_pickup_allowed"])
        self.assertEqual(automatic["report"][0]["outcome"], "nj_only_crm_ordering_required")
        self.assertEqual(below_buffer["report"][0]["outcome"], "no_single_warehouse")
        self.assertTrue(custom["success"], custom["message"])
        self.assertTrue(custom["nj_only_pickup_allowed"])
        self.assertEqual([(event[1], event[2]) for event in self.purchases()], [(self.order["po"], "pickup")])
        self.assertEqual([event for event in self.events if event[0] == "record"], [("record", self.order["po"], False)])
        self.assertEqual(repeated["report"][0]["outcome"], "already_stock_ordered")

    def test_manual_nj_only_confirmation_recovers_crm_record_without_second_purchase(self):
        self.inventory = [{"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}}]
        self.fail_record = self.order["po"]
        first = self.run_order(allow_nj_only_pickup=True)
        self.assertFalse(first["success"])
        self.assertEqual(first["outcome"], "sanmar_submitted_crm_record_failed")
        self.mocks["_pending_shipping_bypass_submission"].return_value = {"sanmar_confirmation": first["sanmar_confirmation"], "vendor": "Sanmar"}
        second = self.run_order(allow_nj_only_pickup=True)
        self.assertTrue(second["success"], second["message"])
        self.assertEqual(second["sanmar_submit_state"], "previously_submitted")
        self.assertEqual(len(self.purchases()), 1)
        self.assertEqual(self.rows, {self.order["po"]})

    def test_manual_nj_only_stock_still_requires_confirmed_pickup(self):
        self.inventory = [{"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}}]
        self.mocks["_select_shipping_destination"].side_effect = None
        self.mocks["_select_shipping_destination"].return_value = {"ship_mode": "ship"}
        result = self.run_order(allow_nj_only_pickup=True)
        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "nj_pickup_required")
        self.assertEqual(self.purchases(), [])
        self.mocks["_record_crm_manual_order"].assert_not_called()

    def test_shortage_in_add_stock_prevents_nj_purchase(self):
        self.inventory = self.inventory[:2]
        result = self.run_order()
        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "no_single_warehouse")
        self.assertEqual(self.purchases(), [])
        self.mocks["_fill_sanmar_quantities"].assert_not_called()

    def test_late_add_delivery_prevents_both_purchases(self):
        self.eta = self.order["due_date"]
        result = self.run_order()
        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "eta_after_due_date")
        report = server._build_crm_shipping_bypasser_order_results({"report": [result]})[0]
        self.assertIn("SanMar delivery ETA 2026-10-07", report["message"])
        self.assertIn("Current CRM production date 2026-10-05", report["message"])
        self.assertIn("CRM due date 2026-10-07", report["message"])
        self.assertIn("No ADD stock was ordered", report["message"])
        self.assertEqual(self.purchases(), [])
        self.mocks["_record_crm_manual_order"].assert_not_called()

    def test_late_complete_add_warehouse_falls_back_to_non_nj_split_before_purchase(self):
        self.inventory.append({"warehouse": "Seattle, WA", "stock": {size: 50 for size in self.product["quantities"]}})
        self.eta_by_warehouse["Seattle, WA"] = worker.datetime(2026, 10, 8).date()
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["stock_orders"][1]["warehouses"], [VA, OH])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"], f"ADD-{self.order['po']}"])
        self.assertIn("2 boxes from sanmar with the same PO", result["production_note"])
        self.assertNotIn("Seattle", result["production_note"])

    def test_warehouse_closure_after_nj_purchase_stops_add_and_keeps_nj_receipt(self):
        self.mocks["_sanmar_closed_warehouses"].side_effect = lambda _driver: {VA} if self.purchases() else set()
        result = self.run_order()
        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "sanmar_warehouse_closed")
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"]])
        receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
        self.assertEqual(receipt["groups"][0]["state"], "recorded")

    def test_preflight_cleanup_failure_prevents_both_purchases(self):
        self.cleanup_ok = False
        result = self.run_order()
        self.assertFalse(result["success"])
        self.assertTrue(result["stop_run"])
        self.assertEqual(self.purchases(), [])

    def test_production_date_save_failure_prevents_nj_purchase(self):
        self.mocks["_change_crm_production_date"].side_effect = RuntimeError("Production date did not persist")
        result = self.run_order()
        self.assertFalse(result["success"])
        self.assertEqual(self.purchases(), [])

    def test_late_free_shipping_add_stock_preserves_due_date_and_stops_both_purchases(self):
        self.order["shipping_class"] = "free"
        self.eta = worker.datetime(2026, 10, 8).date()
        result = self.run_order()
        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "eta_after_due_date")
        self.assertEqual(result["order"]["due_date"], "2026-10-07")
        self.assertEqual(self.purchases(), [])
        self.mocks["_change_crm_due_date"].assert_not_called()
        self.mocks["_change_crm_production_date"].assert_not_called()
        self.mocks["_record_crm_manual_order"].assert_not_called()

    def test_dry_run_checks_both_pos_without_purchases_crm_saves_or_receipts(self):
        result = self.run_order(dry_run=True)
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["outcome"], "shipping_bypass_ready")
        self.assertTrue(worker._report_orders_succeeded_or_partially_succeeded([result]))
        self.assertTrue(server._build_crm_shipping_bypasser_order_results({"report": [result]})[0]["success"])
        self.assertEqual([event[1] for event in self.events if event[0] == "review"], [self.order["po"], f"ADD-{self.order['po']}"])
        self.assertEqual(self.purchases(), [])
        self.mocks["_record_crm_manual_order"].assert_not_called()
        self.mocks["_append_crm_production_note"].assert_not_called()
        self.mocks["_change_crm_production_date"].assert_not_called()
        self.assertEqual(list(Path(self.temp.name).iterdir()), [])

    def test_add_checkout_failure_resumes_add_without_rebuying_recorded_nj(self):
        self.fail_add_checkout = 2
        first = self.run_order()
        self.assertFalse(first["success"])
        self.assertFalse(first["stock_order_complete"])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"]])
        self.assertTrue(self.order["active_panel_stock_ordered"])
        self.cart.clear()  # Existing outer worker cleanup removes the unsubmitted cart.
        second = self.run_order()
        self.assertTrue(second["success"], second["message"])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"], f"ADD-{self.order['po']}"])

    def test_multi_tab_resume_bypasses_original_po_already_ordered_gate(self):
        self.fail_add_checkout = 2
        self.assertFalse(self.run_order()["success"])
        self.cart.clear()
        tabs = [{"label": f"{self.order['po']} 1 - QTY: 14"}, {"label": "H-Other303 2 - QTY: 14"}]
        other = dict(self.order, po="H-Other303", stock_tab_index=2)
        self.rows.add(other["po"])
        active = [0]

        def activate(_driver, index):
            active[0] = index
            return tabs[index]

        self.mocks["_extract_order_data"].side_effect = lambda *args, **kwargs: self.order if active[0] == 0 else other
        with mock.patch.object(worker, "_open_target_order"), \
             mock.patch.object(worker, "_wait_for_order_goods_page_ready"), \
             mock.patch.object(worker, "_find_stock_tabs", return_value=tabs), \
             mock.patch.object(worker, "_visible_design_tab_number_hints", return_value=[1, 2]), \
             mock.patch.object(worker, "_activate_stock_tab", side_effect=activate):
            results = worker._run_order_with_drivers(self.crm, self.sanmar, self.order["order_id"])
        self.assertTrue(results[0]["success"], results[0]["message"])
        self.assertEqual(results[1]["outcome"], "already_stock_ordered")
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"], f"ADD-{self.order['po']}"])

    def test_multi_tab_history_does_not_hide_pending_crm_record(self):
        purchased = dict(self.order, po="H-Confirmed303", stock_tab_index=2)
        confirmation = {"po": purchased["po"], "po_confirmed": True, "url": "https://www.sanmar.com/orders/303"}
        tabs = [{"label": "tab 1"}, {"label": "tab 2"}]
        self.rows.add(self.order["po"])
        self.mocks["_extract_order_data"].side_effect = [self.order, purchased, purchased]
        self.mocks["_historical_shipping_bypass_po_exists"].return_value = True
        self.mocks["_pending_shipping_bypass_submission"].side_effect = (
            lambda _order_id, po: {"sanmar_confirmation": confirmation} if po == purchased["po"] else None
        )
        with mock.patch.object(worker, "_open_target_order"), \
             mock.patch.object(worker, "_find_stock_tabs", return_value=tabs), \
             mock.patch.object(worker, "_visible_design_tab_number_hints", return_value=[1, 2]), \
             mock.patch.object(worker, "_activate_stock_tab", side_effect=lambda _driver, index: tabs[index]):
            results = worker._run_order_with_drivers(self.crm, self.sanmar, self.order["order_id"])

        self.assertEqual([row["outcome"] for row in results], ["already_stock_ordered", "shipping_bypass_ordered"])
        self.assertEqual(results[1]["sanmar_submit_state"], "previously_submitted")
        self.assertEqual(self.purchases(), [])
        self.assertEqual(self.mocks["_record_crm_manual_order"].call_args.kwargs["record_attempts"], 2)

    def test_nj_crm_save_failure_retries_recording_without_rebuying_nj(self):
        self.fail_record = self.order["po"]
        first = self.run_order()
        self.assertFalse(first["success"])
        receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
        self.assertEqual(receipt["groups"][0]["state"], "confirmed")
        second = self.run_order()
        self.assertTrue(second["success"], second["message"])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"], f"ADD-{self.order['po']}"])

    def test_add_crm_save_failure_retries_recording_without_any_new_purchase(self):
        self.fail_record = f"ADD-{self.order['po']}"
        self.assertFalse(self.run_order()["success"])
        second = self.run_order()
        self.assertTrue(second["success"], second["message"])
        self.assertEqual(len(self.purchases()), 2)

    def test_uncertain_submission_blocks_rebuy_and_add_purchase(self):
        self.fail_submit = self.order["po"]
        first = self.run_order()
        self.assertEqual(first["outcome"], "nj_stock_submission_uncertain")
        self.assertTrue(first["stop_run"])
        second = self.run_order()
        self.assertEqual(second["outcome"], "nj_stock_submission_uncertain")
        self.assertEqual(len(self.purchases()), 1)
        self.mocks["_record_crm_manual_order"].assert_not_called()

    def test_uncertain_add_submission_keeps_nj_receipt_and_never_repeats_either_purchase(self):
        self.fail_submit = f"ADD-{self.order['po']}"
        first = self.run_order()
        self.assertEqual(first["outcome"], "nj_stock_submission_uncertain")
        second = self.run_order()
        self.assertEqual(second["outcome"], "nj_stock_submission_uncertain")
        self.assertEqual(len(self.purchases()), 2)
        receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
        self.assertEqual([group["state"] for group in receipt["groups"]], ["recorded", "submitting"])

    def test_unconfirmed_add_po_keeps_its_confirmation_evidence_for_review(self):
        self.mocks["_capture_sanmar_confirmation"].side_effect = lambda _driver, order_id, po: {
            "po": po, "po_confirmed": not po.startswith("ADD-"), "url": f"https://www.sanmar.com/orders/{po}", "screenshot": "local-evidence.png",
        }
        result = self.run_order()
        self.assertEqual(result["outcome"], "nj_stock_submission_uncertain")
        receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
        self.assertEqual(receipt["groups"][1]["confirmation"]["screenshot"], "local-evidence.png")
        self.assertFalse(receipt["groups"][1]["confirmation"]["po_confirmed"])
        self.assertEqual(result["sanmar_confirmation"]["po"], self.order["po"])
        self.assertEqual(len(self.purchases()), 2)

    def test_note_persistence_failure_resumes_note_only_after_both_purchases(self):
        verify = worker._verify_crm_production_note
        with mock.patch.object(worker, "_verify_crm_production_note", side_effect=lambda *args: verify(*args, timeout=0)):
            self.note_visible = False
            first = self.run_order()
            self.assertFalse(first["success"])
            self.assertFalse(first["stock_order_complete"])
            self.assertEqual(len(self.purchases()), 2)
            self.assertEqual(self.mocks["_append_crm_production_note"].call_count, 2)
            self.crm.refresh.assert_called_once()
            self.mocks["safe_take_screenshot"].assert_called_once_with(self.crm, "crm_shipping_bypass_nj_error_5000001")
            self.assertIn("Both production-note save attempts failed", first["message"])
            receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
            self.assertEqual([group["state"] for group in receipt["groups"]], ["recorded", "recorded"])
            self.assertFalse(receipt["note_recorded"])
            self.note_visible = True
            self.mocks["_ensure_sanmar_logged_in"].side_effect = RuntimeError("SanMar login unavailable")
            second = self.run_order()
        self.assertTrue(second["success"], second["message"])
        self.assertEqual(len(self.purchases()), 2)

    def test_note_is_resaved_once_after_failed_refresh_verification_without_rebuying_stock(self):
        def save_note(_driver, order_id, note):
            self.note = note
            self.note_visible = self.mocks["_append_crm_production_note"].call_count == 2
            return "recorded"

        self.mocks["_append_crm_production_note"].side_effect = save_note
        verify = worker._verify_crm_production_note
        with mock.patch.object(worker, "_verify_crm_production_note", side_effect=lambda *args: verify(*args, timeout=0)):
            result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(self.mocks["_append_crm_production_note"].call_count, 2)
        self.assertEqual(len(self.purchases()), 2)
        self.crm.refresh.assert_called_once()
        self.mocks["safe_take_screenshot"].assert_not_called()
        receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
        self.assertTrue(receipt["note_recorded"])
        self.assertTrue(receipt["complete"])

    def test_ambiguous_note_save_failure_stops_without_retry_and_keeps_purchase_receipts(self):
        self.mocks["_append_crm_production_note"].side_effect = RuntimeError("Production Notes textarea is ambiguous")
        result = self.run_order()
        self.assertFalse(result["success"])
        self.assertFalse(result["stock_order_complete"])
        self.assertEqual(self.mocks["_append_crm_production_note"].call_count, 1)
        self.assertEqual(len(self.purchases()), 2)
        self.crm.refresh.assert_not_called()
        self.mocks["safe_take_screenshot"].assert_called_once_with(self.crm, "crm_shipping_bypass_nj_error_5000001")

    def test_unreadable_production_notes_after_reopening_prevent_a_second_save(self):
        verify = worker._verify_crm_production_note
        self.crm.execute_script.side_effect = [False, None]
        with mock.patch.object(worker, "_verify_crm_production_note", side_effect=lambda *args: verify(*args, timeout=0)):
            result = self.run_order()
        self.assertFalse(result["success"])
        self.assertIn("saved Production Notes could not be read", result["message"])
        self.assertEqual(len(self.purchases()), 2)
        self.mocks["_append_crm_production_note"].assert_called_once()
        receipt = worker._load_nj_stock_order(self.order["order_id"], self.order["po"])
        self.assertEqual([group["state"] for group in receipt["groups"]], ["recorded", "recorded"])
        self.assertFalse(receipt["note_recorded"])

    def test_multi_tab_report_keeps_nj_add_confirmations_on_the_tab_that_purchased_them(self):
        result = self.run_order()
        result.update(stock_tab_index=2, stock_tab_count=2, stock_tab_label="Stock tab 2")
        failed = worker._result(self.order["order_id"], False, "sanmar_color_not_found", "Color was not found.", stock_tab_index=1, stock_tab_count=2)
        rows = server._build_crm_shipping_bypasser_order_results({"report": [failed, result]})
        self.assertIsNone(rows[0]["sanmar_confirmation"])
        self.assertNotIn("stock_orders", rows[0])
        self.assertEqual(rows[1]["sanmar_confirmation"]["po"], f"ADD-{self.order['po']}")
        self.assertEqual([group["sanmar_confirmation"]["po"] for group in rows[1]["stock_orders"]], [self.order["po"], f"ADD-{self.order['po']}"])
        self.assertIn("tab 2 of 2", rows[0]["message"])

    def test_completed_receipt_skips_all_new_purchases_and_note_edits(self):
        self.assertTrue(self.run_order()["success"])
        before = len(self.events)
        second = self.run_order()
        self.assertTrue(second["success"])
        self.assertEqual(second["outcome"], "already_stock_ordered")
        self.assertEqual(len(self.events), before)

    def test_changed_crm_quantities_stop_resume_before_any_purchase(self):
        self.fail_add_checkout = 2
        self.assertFalse(self.run_order()["success"])
        self.product["quantities"]["XL"] += 1
        second = self.run_order()
        self.assertEqual(second["outcome"], "nj_stock_allocation_changed")
        self.assertEqual(len(self.purchases()), 1)

    def test_corrupt_receipt_stops_before_duplicate_guards_can_skip_it(self):
        path = Path(worker._nj_stock_order_path(self.order["order_id"], self.order["po"]))
        path.write_text("broken receipt", encoding="utf-8")
        self.rows.add(self.order["po"])
        with self.assertRaisesRegex(RuntimeError, "receipt cannot be read"):
            self.run_order()
        self.assertEqual(self.purchases(), [])

    def test_missing_allocation_with_nj_purchase_receipt_stops_for_review(self):
        self.rows.add(self.order["po"])
        with mock.patch.object(worker, "_saved_shipping_bypass_submission", return_value={"nj_order_po": self.order["po"]}):
            result = self.run_order()
        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "nj_stock_receipt_missing")
        self.assertEqual(self.purchases(), [])

    def test_incomplete_receipt_remains_eligible_despite_success_for_another_tab(self):
        self.fail_add_checkout = 2
        self.assertFalse(self.run_order()["success"])
        self.cart.clear()  # Model the outer worker's cleanup of unsubmitted stock.
        history = Path(self.temp.name) / "history.json"
        history.write_text(json.dumps({"run_history": [{"automation_key": "shipping_bypasser", "order_results": [{"order_id": self.order["order_id"], "success": True}]}]}), encoding="utf-8")
        real_open = open
        def open_with_history(path, *args, **kwargs):
            return real_open(history if str(path) == str(worker.CRM_STATE_PATH) else path, *args, **kwargs)

        def collect(*_args, exclude_order_ids, **_kwargs):
            return [] if self.order["order_id"] in exclude_order_ids else [self.order["order_id"]]

        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(worker, "open", side_effect=open_with_history, create=True))
            stack.enter_context(mock.patch.object(worker, "_build_crm_session_driver", return_value=self.crm))
            stack.enter_context(mock.patch.object(worker, "_build_sanmar_driver", return_value=self.sanmar))
            stack.enter_context(mock.patch.object(worker, "safe_driver_quit"))
            stack.enter_context(mock.patch.object(worker, "_collect_batch_order_ids_with_driver", side_effect=collect))
            stack.enter_context(mock.patch.object(worker, "_run_order_with_drivers", side_effect=lambda *_a, **_k: [self.run_order()]))
            result = worker._run_batch_with_mode(True, list_url="https://crm.example/report")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["order_ids"], [self.order["order_id"]])
        self.assertEqual([event[1] for event in self.purchases()], [self.order["po"], f"ADD-{self.order['po']}"])
        self.assertTrue(worker._load_nj_stock_order(self.order["order_id"], self.order["po"])["complete"])

    def test_partial_result_is_not_promoted_to_complete_by_server_or_history(self):
        self.fail_add_checkout = 2
        result = self.run_order()
        payload = {"report": [result], "order_ids": [self.order["order_id"]], "success": False}
        rows = server._build_crm_shipping_bypasser_order_results(payload)
        self.assertFalse(rows[0]["success"])
        self.assertEqual(rows[0]["status"], "Partially successful")
        self.assertFalse(server._crm_shipping_bypasser_order_results_success(rows))
        self.assertFalse(worker._report_orders_succeeded_or_partially_succeeded([result]))
        self.assertEqual(server._shipping_bypasser_failed_order_ids(payload), [self.order["order_id"]])
        normalized = server._normalize_crm_stock_order_results(rows)
        self.assertEqual(normalized[0]["stock_orders"], rows[0]["stock_orders"])
        self.assertFalse(normalized[0]["stock_order_complete"])
        self.assertIn("partially succeeded", worker._summary_message([result]))

    def test_successful_history_retains_both_po_confirmations(self):
        result = self.run_order()
        rows = server._build_crm_shipping_bypasser_order_results({"report": [result]})
        history = Path(self.temp.name) / "history.json"
        history.write_text(json.dumps({"run_history": [{"automation_key": "shipping_bypasser", "order_results": server._normalize_crm_stock_order_results(rows)}]}), encoding="utf-8")
        self.assertEqual(worker._load_historical_shipping_bypass_customer_pos(str(history)), {self.order["po"].lower(), f"add-{self.order['po']}".lower()})
        for po in (self.order["po"], f"ADD-{self.order['po']}"):
            self.assertEqual(worker._historical_shipping_bypass_confirmation(po, str(history))["po"], po)


    def _use_mach6(self):
        self.order.update(order_type="mach6", subcontractor="Mach 6 Manufacturing (CA)", subcontractor_banner_present=True)

    def test_mach6_prefers_phoenix_even_when_nj_can_supply_every_size(self):
        self._use_mach6()
        self.inventory = [{"warehouse": name, "stock": {size: 50 for size in self.product["quantities"]}} for name in (NJ, "Phoenix, AZ")]
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["warehouses"], ["Phoenix, AZ"])
        self.assertEqual([(event[1], event[2]) for event in self.purchases()], [(self.order["po"], "ship")])
        self.assertIsNone(worker._load_nj_stock_order(self.order["order_id"], self.order["po"]))

    def test_mach6_nj_only_stock_ships_ups_with_original_po(self):
        self._use_mach6()
        self.inventory = [{"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}}]
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["shipping"], {"ship_mode": "ship", "address": "Mach 6 Manufacturing"})
        self.assertEqual([(event[1], event[2]) for event in self.purchases()], [(self.order["po"], "ship")])
        self.assertEqual(self.mocks["_select_ups_eta_for_shipping_plan"].call_args.kwargs["selected_warehouses"], [NJ])
        self.assertEqual([event for event in self.events if event[0] == "record"], [("record", self.order["po"], False)])

    def test_mach6_mixed_nj_boxes_use_ups_and_same_po_without_add(self):
        self._use_mach6()
        self.inventory[0]["stock"]["2XL"] = 14
        self.inventory[2]["stock"]["2XL"] = 0
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["warehouse_plan"]["mode"], "multi_warehouse")
        self.assertEqual(result["warehouses"], [VA, NJ])
        self.assertEqual([(event[1], event[2]) for event in self.purchases()], [(self.order["po"], "ship")])
        self.assertTrue(self.mocks["_select_ups_eta_for_shipping_plan"].call_args.kwargs["multi_warehouse"])
        self.assertEqual(self.mocks["_select_ups_eta_for_shipping_plan"].call_args.kwargs["selected_warehouses"], [VA, NJ])
        self.assertIn("2 boxes from sanmar with the same PO", result["production_note"])
        self.assertNotIn("ADD-", result["production_note"])
        self.assertIsNone(worker._load_nj_stock_order(self.order["order_id"], self.order["po"]))

    def test_mach6_western_split_is_preferred_over_complete_nj_stock(self):
        self._use_mach6()
        self.inventory = [
            {"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}},
            {"warehouse": "Phoenix, AZ", "stock": {"S": 12, "M": 13}},
            {"warehouse": "Reno, NV", "stock": {"XL": 15, "2XL": 14}},
        ]
        result = self.run_order()
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["warehouses"], ["Phoenix, AZ", "Reno, NV"])
        self.assertEqual(len(self.purchases()), 1)
        self.assertEqual(self.purchases()[0][2], "ship")

    def test_mach6_cannot_proceed_when_ups_is_unavailable(self):
        self._use_mach6()
        self.inventory = [{"warehouse": NJ, "stock": {size: 50 for size in self.product["quantities"]}}]
        self.mocks["_select_ups_eta_for_shipping_plan"].side_effect = RuntimeError("UPS unavailable for NJ")
        result = self.run_order()
        self.assertEqual(result["outcome"], "sanmar_ups_unavailable")
        self.assertEqual(self.purchases(), [])
        self.mocks["_record_crm_manual_order"].assert_not_called()

    def test_mach6_mixed_nj_ups_uses_latest_arrival_for_due_date_check(self):
        self._use_mach6()
        self.inventory[0]["stock"]["2XL"] = 14
        self.inventory[2]["stock"]["2XL"] = 0
        self.eta_by_warehouse[NJ] = self.order["due_date"]
        result = self.run_order()
        self.assertEqual(result["outcome"], "eta_after_due_date")
        self.assertEqual(result["eta_by_warehouse"][NJ], self.order["due_date"].isoformat())
        self.assertEqual(self.purchases(), [])
        self.mocks["_record_crm_manual_order"].assert_not_called()

    def test_mach6_nj_fallback_preserves_buffer_override_and_closed_checks(self):
        self._use_mach6()
        self.inventory = [{"warehouse": NJ, "stock": dict(self.product["quantities"])}]
        self.assertEqual(self.run_order()["outcome"], "no_single_warehouse")
        self.mocks["_sanmar_closed_warehouses"].return_value = {NJ}
        self.assertEqual(self.run_order(allow_low_stock_buffer=True)["outcome"], "no_single_warehouse")
        self.mocks["_sanmar_closed_warehouses"].return_value = set()
        result = self.run_order(allow_low_stock_buffer=True)
        self.assertTrue(result["success"], result["message"])
        self.assertEqual([(event[1], event[2]) for event in self.purchases()], [(self.order["po"], "ship")])

    def test_mach6_pickup_returned_by_checkout_is_blocked_before_payment(self):
        self._use_mach6()
        self.mocks["_select_shipping_destination"].side_effect = None
        self.mocks["_select_shipping_destination"].return_value = {"ship_mode": "pickup", "address": NJ}
        result = self.run_order()
        self.assertEqual(result["outcome"], "subcontractor_shipping_required")
        self.assertEqual(self.purchases(), [])
        self.mocks["_select_ups_eta_for_shipping_plan"].assert_not_called()

    def test_saved_nj_plan_cannot_resume_after_destination_changes_to_mach6(self):
        self.fail_add_checkout = 2
        self.assertFalse(self.run_order()["success"])
        path = Path(worker._nj_stock_order_path(self.order["order_id"], self.order["po"]))
        saved = path.read_bytes()
        purchases = copy.deepcopy(self.purchases())
        self.cart.clear()
        self._use_mach6()
        self.mocks["_ensure_sanmar_logged_in"].reset_mock()
        result = self.run_order()
        self.assertEqual(result["outcome"], "nj_stock_destination_mismatch")
        self.assertFalse(result["retryable"])
        self.assertEqual(self.purchases(), purchases)
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(result["stock_orders"][0]["state"], "recorded")
        self.mocks["_ensure_sanmar_logged_in"].assert_not_called()

    def test_completed_nj_receipt_cannot_hide_subcontractor_pickup_on_retry(self):
        self.assertTrue(self.run_order()["success"])
        self._use_mach6()
        result = self.run_order()
        self.assertEqual(result["outcome"], "nj_stock_destination_mismatch")
        self.assertEqual(len(self.purchases()), 2)
        self.assertTrue(worker._load_nj_stock_order(self.order["order_id"], self.order["po"])["complete"])

    def test_unsupported_subcontractor_cannot_use_inhouse_routing(self):
        self.order.update(subcontractor="Other Manufacturing", subcontractor_banner_present=True)
        result = self.run_order()
        self.assertEqual(result["outcome"], "subcontractor_mismatch")
        self.assertEqual(self.purchases(), [])
        self.mocks["_ensure_sanmar_logged_in"].assert_not_called()
        self.assertEqual(list(Path(self.temp.name).iterdir()), [])


class NjPickupAndPoGuardTests(unittest.TestCase):
    def test_nj_pickup_is_exclusive_to_inhouse(self):
        with mock.patch.object(worker, "_click_radio_near_text") as radio, \
             mock.patch.object(worker, "_select_dropdown_option_containing") as dropdown, \
             mock.patch.object(worker, "_sanmar_nj_pickup_selected", return_value=True), \
             mock.patch.object(worker, "_click_sanmar_button") as button:
            result = worker._select_shipping_destination(object(), "inhouse", NJ)
            self.assertEqual(result["ship_mode"], "pickup")
            self.assertEqual([call.args[1] for call in radio.call_args_list], ["Pick Up at warehouse"])
            self.assertEqual(dropdown.call_args.args[1], "Robbinsville")
            self.assertEqual(button.call_args.args[1], r"Proceed\s+To\s+Payment")

    def test_unconfirmed_nj_pickup_stops_before_payment(self):
        with mock.patch.object(worker, "_click_radio_near_text"), \
             mock.patch.object(worker, "_select_dropdown_option_containing"), \
             mock.patch.object(worker, "_sanmar_nj_pickup_selected", return_value=False), \
             mock.patch.object(worker, "_click_sanmar_button") as button:
            with self.assertRaisesRegex(RuntimeError, "pickup was not confirmed"):
                worker._select_shipping_destination(object(), "inhouse", NJ)
            button.assert_not_called()

    def test_mach6_nj_single_and_multi_select_ship_to_mach6(self):
        for multi in (False, True):
            with self.subTest(multi=multi), mock.patch.object(worker, "_click_radio_near_text") as radio, \
                 mock.patch.object(worker, "_select_dropdown_option_containing") as dropdown, \
                 mock.patch.object(worker, "_wait_for_text"), mock.patch.object(worker.time, "sleep"), \
                 mock.patch.object(worker, "_click_sanmar_button") as button:
                result = worker._select_shipping_destination(object(), "mach6", NJ, multi_warehouse=multi)
                self.assertEqual(result, {"ship_mode": "ship", "address": "Mach 6 Manufacturing"})
                self.assertEqual([call.args[1] for call in radio.call_args_list], ["Ship to an address", "Mach 6 Manufacturing"])
                dropdown.assert_not_called()
                self.assertEqual(button.call_args.args[1], r"Confirm\s+Address")

    def test_mach6_review_requires_ups_and_correct_destination(self):
        requirements = {"order_type": "mach6", "shipping": {"ship_mode": "ship", "address": "Mach 6 Manufacturing"}}
        driver = mock.Mock()
        driver.execute_script.return_value = "Ship To: Mach 6 Manufacturing (CA) Shipping Method UPS Ground Warehouse Robbinsville, NJ"
        worker._verify_sanmar_review_fulfillment(driver, requirements)
        for text in ("Mach 6 Manufacturing PICKUP Robbinsville, NJ", "Mach 6 Manufacturing UPS Ground PICKUP", "123 EZ TEES INC UPS Ground", "Mach 6 Manufacturing FedEx", "Mach 6 Manufacturing UPS Richmond, VA FedEx Robbinsville, NJ"):
            with self.subTest(text=text), self.assertRaisesRegex(RuntimeError, "refusing to submit"):
                driver.execute_script.return_value = text
                worker._verify_sanmar_review_fulfillment(driver, requirements)

    def test_mach6_bad_review_never_clicks_submit_even_with_verified_po(self):
        driver = mock.Mock()
        driver.execute_script.side_effect = ["Review & Submit Net", {"success": True}, True, "Mach 6 Manufacturing PICKUP Robbinsville, NJ"]
        with mock.patch.object(worker.time, "sleep"), mock.patch.object(worker, "_click_sanmar_button") as button:
            with self.assertRaisesRegex(RuntimeError, "UPS shipping was not confirmed"):
                worker._fill_review_and_submit(driver, "H-Test", shipping_requirements={"order_type": "mach6", "shipping": {"ship_mode": "ship"}})
            button.assert_not_called()

    def test_ups_must_remain_selected_for_each_warehouse(self):
        driver = mock.Mock()
        driver.execute_script.side_effect = [[
            {"warehouse": VA, "etaText": "Oct 6, 2026", "confirmed": True},
            {"warehouse": NJ, "etaText": "Oct 6, 2026", "confirmed": False},
        ], "UPS Ground"]
        with self.assertRaisesRegex(RuntimeError, "Robbinsville"):
            worker._select_ups_and_latest_eta_by_warehouse(driver, [VA, NJ])

    def test_base_po_is_not_confirmed_by_an_add_po_or_longer_po(self):
        for text in ("Customer PO ADD-H-CJVillafra302", "Customer PO H-CJVillafra3029"):
            driver = mock.Mock(current_url="https://www.sanmar.com/confirmation")
            driver.execute_script.return_value = text
            with mock.patch.object(worker.os, "makedirs"):
                result = worker._capture_sanmar_confirmation(driver, "5000001", "H-CJVillafra302")
            self.assertFalse(result["po_confirmed"])


if __name__ == "__main__":
    unittest.main()
