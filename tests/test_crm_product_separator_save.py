import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from unittest import mock

from selenium.common.exceptions import JavascriptException

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "workers"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import crm_product_separator as separator

ORDER_ID = "1234567"
ORDER_URL = f"https://crm2.legacy.printfly.com/order/{ORDER_ID}"


def product(item_id, name, size, price):
    return {
        "id": item_id, "style": name.split()[0], "ourLabel": name, "color": "BLACK",
        "quantity": 1, "pricePerPiece": price, "splitIntoSizes": 1,
        "sizes": [{"sizeCode": size, "quantity": 1, "pricePerPiece": price}],
    }


def design(number, items):
    return {"id": 100 + number, "PO": f"H-Test{number:03d}", "designItems": items}


@unittest.skipUnless(shutil.which("node"), "Node is required to exercise the CRM edit scripts")
class ProductSeparatorSaveTests(unittest.TestCase):
    def setUp(self):
        grownup = product(40, "N3142 Adult Tee", "M", 40.45)
        moving_youth = product(41, "NB3142 Kids Tee", "YS", 40.45)
        womens = product(42, "NW3201 Women's Tee", "S", 40.45)
        self.original = {"id": ORDER_ID, "designs": [
            design(1, [product(10, "TST350 Tall Tee", "LT", 51.41)]),
            design(2, [product(20, "NB3142 Kids Tee", "YL", 40.97)]),
            design(3, [product(30, "NB3142 Kids Tee", "YS", 40.97)]),
            design(4, [grownup, moving_youth, womens]),
        ]}
        self.saved = deepcopy(self.original)
        self.draft = None
        self.submissions = []
        self.save_outcomes = []
        self.expose_items_alias = True
        self.driver = mock.Mock()
        self.driver.execute_script.side_effect = self.execute_script
        scan = {"tabs": [
            {"tab_number": number, "tab_name": tab["PO"], "quantity": len(tab["designItems"]),
             "needs_split": number == 4, "products": [
                 separator._classify_product({
                     "product_name": item["ourLabel"], "color": item["color"], "total_quantity": 1,
                 }) for item in tab["designItems"]
             ]}
            for number, tab in enumerate(self.original["designs"], 1)
        ]}
        for tab in scan["tabs"]:
            tab["groups"] = [{"group": group} for group in sorted({item["group"] for item in tab["products"]})]
        self.scan = scan
        self.plan = separator._build_separator_plan(scan)
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(mock.patch.object(separator, "STATE_DIR", str(folder)))
        stack.enter_context(mock.patch.object(separator.time, "sleep"))
        stack.enter_context(mock.patch.object(separator, "_enter_edit_mode", side_effect=self.edit))
        stack.enter_context(mock.patch.object(separator, "_save_order_and_wait", side_effect=self.save))
        stack.enter_context(mock.patch.object(separator, "_refresh_order_before_final_split_verification",
                                              side_effect=self.reload))
        self.zero_cleanup = stack.enter_context(mock.patch.object(
            separator, "_zero_non_keep_group_quantity_inputs", side_effect=self.zero
        ))

    def execute_script(self, script, *args):
        resource = self.saved if self.draft is None else self.draft
        program = (
            "const resource = " + json.dumps(resource) + ";\n"
            "const editing = " + json.dumps(self.draft is not None) + ";\n"
        ) + r"""
        if (EXPOSE_ALIAS) for (const tab of resource.designs) tab.items = tab.designItems;
        const scope = {
          order: {getResource: () => resource},
          editMode: editing,
          copyOrder() {},
          duplicateDesign(index) {
            const clone = structuredClone(resource.designs[index]);
            clone.id = null;
            clone.crudAction = 'c';
            for (const item of clone.designItems) item.id = null;
            resource.designs.push(clone);
          },
          removeDesignItem(item) { item.crudAction = 'd'; }
        };
        const document = {querySelectorAll: () => [{}]};
        const angular = {element: () => ({scope: () => scope})};
        """.replace("EXPOSE_ALIAS", json.dumps(self.expose_items_alias)) + (
            "const script = new Function('document', 'angular', 'args', "
            + json.dumps("return (function () {\n" + script + "\n}).apply(null, args);") + ");\n"
            "const result = script(document, angular, " + json.dumps(args) + ");\n"
            "for (const tab of resource.designs) delete tab.items;\n"
            "console.log(JSON.stringify({result, resource}));"
        )
        run = subprocess.run(["node", "-e", program], check=True, capture_output=True, text=True)
        payload = json.loads(run.stdout)
        if self.draft is not None:
            self.draft = payload["resource"]
        return payload["result"]

    def edit(self, driver):
        self.assertIsNone(self.draft)
        self.draft = deepcopy(self.saved)

    def reload(self, *args, **kwargs):
        self.draft = None

    def save(self, driver):
        self.submissions.append(deepcopy(self.draft))
        outcome = self.save_outcomes.pop(0) if self.save_outcomes else "success"
        if outcome == "unchanged":
            return {"saved": True}
        self.saved = self.draft
        for tab in self.saved["designs"]:
            if tab["id"] is None:
                tab["id"] = 105
            for item in tab["designItems"]:
                if item["id"] is None:
                    item["id"] = 51
            tab["designItems"] = [item for item in tab["designItems"] if item.get("crudAction") != "d"]
        if outcome == "wrong_size":
            self.saved["designs"][4]["designItems"][0]["sizes"][0]["sizeCode"] = "YM"
        if outcome == "wrong_price":
            self.saved["designs"][4]["designItems"][0]["sizes"][0]["pricePerPiece"] = 55
        if outcome == "interrupted":
            raise RuntimeError("Disconnected after Save Order")
        return {"saved": True}

    def zero(self, driver, index, group):
        for item in self.draft["designs"][index]["designItems"]:
            if item["style"] == "NB3142":
                item["quantity"] = 0
                item["sizes"][0]["quantity"] = 0
        return {}

    def apply(self, checkpoint=None):
        return separator._apply_live_split(
            self.driver, self.plan, ORDER_ID, ORDER_URL, checkpoint=checkpoint, expected_total=6,
        )

    def test_clones_dedicated_tab_then_trims_source_with_all_six_pieces_preserved(self):
        self.apply()

        first, second = self.submissions
        self.assertEqual(first["designs"][:4], self.original["designs"])
        self.assertEqual(len(second["designs"]), 5)
        self.assertEqual(self.saved["designs"][:3], self.original["designs"][:3])
        self.assertEqual(self.saved["designs"][4]["PO"], "H-Test005")
        moving_youth = self.saved["designs"][4]["designItems"][0]
        self.assertEqual(moving_youth["sizes"], self.original["designs"][3]["designItems"][1]["sizes"])
        self.assertEqual(sum(len(tab["designItems"]) for tab in self.saved["designs"]), 6)

    def test_missing_saved_tab_never_submits_source_removal(self):
        self.save_outcomes = ["unchanged"]
        with self.assertRaisesRegex(separator.ManualReviewRequired, "original products are still"):
            self.apply()
        self.assertEqual(len(self.submissions), 1)
        self.assertEqual(self.saved, self.original)
        self.assertIsNone(separator._load_split_checkpoint(ORDER_ID))

    def test_split_finishes_when_crm_order_scope_is_missing_on_first_reload(self):
        read_saved = separator._split_product_state
        checked_saved_clone = False

        def read_state(driver, order_id, saved_only=False):
            nonlocal checked_saved_clone
            if saved_only and len(self.submissions) == 1 and not checked_saved_clone:
                checked_saved_clone = True
                raise JavascriptException("Order scope not found")
            return read_saved(driver, order_id, saved_only=saved_only)

        with mock.patch.object(separator, "_split_product_state", side_effect=read_state):
            self.apply()

        self.assertTrue(checked_saved_clone)
        self.assertEqual(len(self.submissions), 2)
        self.assertEqual(len(self.saved["designs"]), 5)
        self.assertEqual(separator._split_state_quantity(read_saved(self.driver, ORDER_ID, saved_only=True)), 6)

    def test_wrong_size_or_price_on_persisted_clone_blocks_source_removal(self):
        for outcome in ("wrong_size", "wrong_price"):
            with self.subTest(outcome=outcome):
                self.saved = deepcopy(self.original)
                self.submissions = []
                self.save_outcomes = [outcome]
                with self.assertRaisesRegex(separator.ManualReviewRequired, "could not confirm all new tabs"):
                    self.apply()
                self.assertEqual(len(self.submissions), 1)
                self.assertEqual(self.saved["designs"][:4], self.original["designs"])
                checkpoint = separator._load_split_checkpoint(ORDER_ID)
                with self.assertRaisesRegex(separator.ManualReviewRequired, "incomplete saved split"):
                    self.apply(checkpoint=checkpoint)
                self.assertEqual(len(self.submissions), 1)
                Path(separator._split_checkpoint_path(ORDER_ID)).unlink()

    def test_resume_reuses_only_the_checkpointed_split(self):
        self.save_outcomes = ["interrupted"]
        with self.assertRaisesRegex(RuntimeError, "Disconnected"):
            self.apply()
        self.reload()
        checkpoint = separator._load_split_checkpoint(ORDER_ID)
        result = self.apply(checkpoint=checkpoint)
        self.assertTrue(result["resumed"])
        self.assertEqual(len(self.submissions), 2)
        self.assertEqual(len(self.saved["designs"]), 5)
        self.assertTrue(self.apply(checkpoint=checkpoint)["source_save_already_verified"])
        self.assertEqual(len(self.submissions), 2)

    def test_existing_source_quantity_fallback_requires_verified_destination(self):
        self.save_outcomes = ["success", "unchanged"]
        self.apply()
        self.zero_cleanup.assert_called_once()
        self.assertEqual(len(self.submissions), 3)
        self.assertEqual(separator._split_state_quantity(
            separator._split_product_state(self.driver, ORDER_ID, saved_only=True)
        ), 6)

    def test_resume_trims_original_after_crm_backfills_sized_item_price(self):
        self.expose_items_alias = False
        self.saved["designs"][3]["designItems"][1]["pricePerPiece"] = None
        before = separator._split_product_state(self.driver, ORDER_ID, saved_only=True)
        for tab in before.values():
            for item in tab["products"]:
                del item["split_into_sizes"]
        separator._create_split_checkpoint(ORDER_ID, self.plan, before)
        saved_youth = deepcopy(self.saved["designs"][3]["designItems"][1])
        saved_youth.update(id=51, pricePerPiece=40.45)
        self.saved["designs"].append(design(5, [saved_youth]))

        self.apply(checkpoint=separator._load_split_checkpoint(ORDER_ID))

        self.assertEqual(len(self.submissions), 1)
        self.assertEqual(len(self.saved["designs"]), 5)
        self.assertEqual([item["style"] for item in self.saved["designs"][3]["designItems"]], ["N3142", "NW3201"])
        youth, = self.saved["designs"][4]["designItems"]
        self.assertEqual(youth["sizes"], [{"sizeCode": "YS", "quantity": 1, "pricePerPiece": 40.45}])
        self.zero_cleanup.assert_not_called()

    def test_resumed_split_copies_vendor_po_that_appeared_after_checkpoint(self):
        before = separator._split_product_state(self.driver, ORDER_ID, saved_only=True)
        separator._create_split_checkpoint(ORDER_ID, self.plan, before)
        self.edit(self.driver)
        separator._stage_split_tabs(self.driver, self.plan)
        self.save(self.driver)
        self.reload()

        stock = {
            "state": "ordered", "has_po_row": True, "stock_status_ordered": True,
            "manual_order_vendor": "S&S Activewear", "manual_order_po": "H-Test004-O701",
            "manual_order_rows": [{"vendor": "S&S Activewear", "po": "H-Test004-O701"}],
        }
        resumed_scan = deepcopy(self.scan)
        resumed_scan["tabs"][3]["stock"] = stock
        resumed_scan["order_stock_status"] = {"state": "ordered"}
        split_scan = deepcopy(resumed_scan)
        split_scan["tabs"][3].update(quantity=2, needs_split=False)
        split_scan["tabs"].append({"tab_number": 5, "tab_name": "H-Test005", "quantity": 1, "needs_split": False})
        recorded_scan = deepcopy(split_scan)
        recorded_scan["tabs"][4]["stock"] = stock

        def record_po(driver, order_id, url, plan, **kwargs):
            checkpoint = separator._load_split_checkpoint(ORDER_ID)
            self.assertEqual(plan["manual_order_records"][0]["po"], "H-Test004-O701")
            self.assertEqual(plan["manual_order_records"][0]["vendor"], "S&S Activewear")
            self.assertEqual(plan["manual_order_records"][0]["target_tab_number"], 5)
            self.assertEqual(checkpoint["plan"]["manual_order_records"][0]["po"], "H-Test004-O701")
            raise RuntimeError("Lost response after saving the Manual Order")

        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(separator, "_build_driver", return_value=(self.driver, None)))
            for name in ("safe_get_with_partial_load", "_handle_login_if_needed", "_wait_for_crm_context",
                         "_recover_not_authenticated_page", "safe_driver_quit", "safe_take_screenshot"):
                stack.enter_context(mock.patch.object(separator, name))
            scan = stack.enter_context(mock.patch.object(separator, "_scan_order", return_value=resumed_scan))
            verify = stack.enter_context(mock.patch.object(separator, "_verify_split_persisted_after_save",
                                                          return_value=({"scan_after": split_scan}, [])))
            stack.enter_context(mock.patch.object(separator, "_split_tabs_have_screenprinting", return_value=True))
            stack.enter_context(mock.patch.object(separator, "_append_production_notes", return_value={}))
            record = stack.enter_context(mock.patch.object(separator, "_record_separator_manual_orders", side_effect=record_po))
            write = stack.enter_context(mock.patch.object(separator, "_write_result"))

            self.assertEqual(separator.run_product_separator_order(order_id=ORDER_ID, dry_run=False), 4)
            self.assertEqual(write.call_args.kwargs["resolution"], "manual_order_record_failed", write.call_args.args[1])
            self.assertIsNotNone(separator._load_split_checkpoint(ORDER_ID))

            scan.return_value = recorded_scan
            verify.return_value = ({"scan_after": recorded_scan}, [])
            self.assertEqual(separator.run_product_separator_order(order_id=ORDER_ID, dry_run=False), 0)

        record.assert_called_once()
        self.assertEqual(len(self.submissions), 2)
        self.assertEqual(write.call_args.kwargs["report"]["manual_order_recording"]["state"], "already_recorded")
        self.assertIsNone(separator._load_split_checkpoint(ORDER_ID))


if __name__ == "__main__":
    unittest.main()
