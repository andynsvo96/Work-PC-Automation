import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
WORKERS_DIR = ROOT / "workers"
for path in (ROOT, WORKERS_DIR):
    path_text = str(path)
    if path_text not in sys.path:
        sys.path.insert(0, path_text)

import crm_shipping_bypasser  # noqa: E402
import shipping_bypasser_mappings  # noqa: E402


class ShippingBypassDateVerificationTests(unittest.TestCase):
    def test_due_date_verification_recovers_lost_iframe_and_rejects_unsaved_values(self):
        target = crm_shipping_bypasser.datetime(2026, 11, 5).date()
        for persisted in (target, None):
            with self.subTest(persisted=persisted), ExitStack() as stack:
                driver = mock.Mock()
                state = {"in_order": True}
                driver.refresh.side_effect = lambda: state.update(in_order=False)
                for name in ("_find_clickable_by_text", "_click_with_fallback", "_wait_for_text"):
                    stack.enter_context(mock.patch.object(crm_shipping_bypasser, name))
                stack.enter_context(mock.patch.object(crm_shipping_bypasser.time, "sleep"))
                stack.enter_context(mock.patch.object(crm_shipping_bypasser, "_set_crm_edit_date_field", return_value=target))
                stack.enter_context(mock.patch.object(crm_shipping_bypasser, "_wait_for_order_goods_page_ready", side_effect=lambda *_args, **_kwargs: state["in_order"]))
                reopen = stack.enter_context(mock.patch.object(crm_shipping_bypasser, "_open_target_order", side_effect=lambda *_args, **_kwargs: state.update(in_order=True)))
                stack.enter_context(mock.patch.object(crm_shipping_bypasser, "_extract_order_data", side_effect=lambda *_args: {"due_date": persisted if state["in_order"] else None}))
                if persisted:
                    self.assertEqual(crm_shipping_bypasser._change_crm_due_date(driver, "5000001", target), target)
                else:
                    with self.assertRaisesRegex(RuntimeError, "did not persist"):
                        crm_shipping_bypasser._change_crm_due_date(driver, "5000001", target)
                reopen.assert_called_once_with(driver, "5000001", shipping_filter=crm_shipping_bypasser.RUSH_FILTER, list_url_override=None)


class ShippingBypassExistingStockTests(unittest.TestCase):
    def _crm_data(self):
        return {
            "bodyText": "Due Date: 10/20/2026 Production Date: 10/19/2026",
            "activeTabText": "H-Split708 8 - QTY: 1 Design Previews",
            "activePanelText": "Items on this design PC54 Cotton T-Shirt - Alpha Stock Stock Ordered: False",
            "activePanelStockOrders": [{"vendor": "Sanmar", "po": "H-Source508-I501"}],
            "items": [{"stockLine": "PC54 Cotton T-Shirt - Alpha Stock", "color": "Navy", "quantities": {"M": 1}}],
        }

    def test_transferred_stock_record_skips_purchase_despite_new_tab_po_and_false_status(self):
        driver = mock.Mock()
        driver.execute_script.return_value = self._crm_data()
        with (
            mock.patch.object(crm_shipping_bypasser, "_require_crm_order_ready_once_with_refresh"),
            mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_load_nj_stock_order", return_value=None),
            mock.patch.object(crm_shipping_bypasser, "_saved_shipping_bypass_submission", return_value=None),
            mock.patch.object(crm_shipping_bypasser, "_pending_shipping_bypass_submission", return_value=None),
            mock.patch.object(crm_shipping_bypasser, "_saved_shipping_bypass_confirmation", return_value=None),
            mock.patch.object(crm_shipping_bypasser, "_crm_stock_order_yellow_visual_exists", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_crm_manual_order_row_exists", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_historical_shipping_bypass_po_exists", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_publish_status"),
            mock.patch.object(crm_shipping_bypasser, "safe_get_with_partial_load") as vendor_navigation,
            mock.patch.object(crm_shipping_bypasser, "_fill_review_and_submit") as submit,
        ):
            result = crm_shipping_bypasser._process_open_order(driver, object(), "5000001", stock_tab_index=8, stock_tab_count=9)
        self.assertTrue(result["success"])
        self.assertEqual(result["outcome"], "already_stock_ordered")
        self.assertEqual(result["order"]["po"], "H-Split708")
        self.assertEqual(result["order"]["active_panel_stock_orders"][0]["po"], "H-Source508-I501")
        vendor_navigation.assert_not_called()
        submit.assert_not_called()

    def test_saved_nj_allocation_resumes_before_active_stock_record_skip(self):
        driver = mock.Mock()
        driver.execute_script.return_value = self._crm_data()
        receipt = {"order_id": "5000001", "po": "H-Split708"}
        with (
            mock.patch.object(crm_shipping_bypasser, "_require_crm_order_ready_once_with_refresh"),
            mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_load_nj_stock_order", return_value=receipt),
            mock.patch.object(crm_shipping_bypasser, "_process_nj_stock_order", return_value={"success": True, "outcome": "shipping_bypass_ordered"}) as resume,
            mock.patch.object(crm_shipping_bypasser, "_publish_status"),
        ):
            result = crm_shipping_bypasser._process_open_order(driver, object(), "5000001", stock_tab_index=8, stock_tab_count=9)
        self.assertEqual(result["outcome"], "shipping_bypass_ordered")
        resume.assert_called_once()
        self.assertIs(resume.call_args.kwargs["receipt"], receipt)
        self.assertTrue(resume.call_args.args[2]["active_panel_stock_ordered"])


class ShippingBypassProductQuantityTests(unittest.TestCase):
    def _process_order(self, items):
        driver = mock.Mock()
        driver.execute_script.return_value = {
            "bodyText": "Due Date: 10/20/2026 Production Date: 10/19/2026",
            "activeTabText": "H-TestSplit 1 - QTY: 2 Design Previews",
            "items": items,
        }
        patches = {
            "_require_crm_order_ready_once_with_refresh": {},
            "refresh_if_crm_challenge_attempts_exceeded": {"return_value": False},
            "_load_nj_stock_order": {"return_value": None},
            "_saved_shipping_bypass_submission": {"return_value": None},
            "_pending_shipping_bypass_submission": {"return_value": None},
            "_saved_shipping_bypass_confirmation": {"return_value": None},
            "_crm_stock_order_yellow_visual_exists": {"return_value": False},
            "_crm_manual_order_row_exists": {"return_value": False},
            "_historical_shipping_bypass_po_exists": {"return_value": False},
            "_publish_status": {},
            "safe_get_with_partial_load": {},
            "_ensure_sanmar_logged_in": {},
            "_sanmar_cart_has_items": {"return_value": {"hasItems": False}},
            "_search_sanmar_product": {},
            "_select_sanmar_color": {},
            "_wait_for_sanmar_inventory": {"return_value": []},
        }
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(crm_shipping_bypasser.time, "sleep"))
            mocks = {name: stack.enter_context(mock.patch.object(crm_shipping_bypasser, name, **opts)) for name, opts in patches.items()}
            result = crm_shipping_bypasser._process_open_order(
                driver, object(), "5000001", dry_run=True, stock_tab_index=1, stock_tab_count=1,
            )
        return result, driver, mocks

    def test_skips_removed_blocks_and_keeps_remaining_stock_quantities(self):
        empty = {"stockLine": "207GD Fixture shirt - Alpha Stock", "color": "True Black", "quantities": {}, "confirmedZeroQuantity": True}
        remaining = {"stockLine": "PC54 Fixture shirt - Alpha Stock", "color": "Navy", "quantities": {"M": 2}}
        result, driver, mocks = self._process_order([empty, remaining, dict(empty, color="Faded Navy")])
        self.assertEqual(result["outcome"], "sanmar_inventory_missing")
        self.assertEqual([(item["index"], item["quantities"]) for item in result["order"]["products"]], [(2, {"M": 2})])
        driver.refresh.assert_not_called()
        mocks["_search_sanmar_product"].assert_called_once()
        self.assertEqual(mocks["_search_sanmar_product"].call_args.args[1], "PC54")

    def test_all_removed_stock_is_skipped_before_vendor_navigation(self):
        empty = {"stockLine": "207GD Fixture shirt - Alpha Stock", "color": "True Black", "quantities": {}, "confirmedZeroQuantity": True}
        result, driver, mocks = self._process_order([empty, dict(empty, color="Faded Navy")])
        self.assertTrue(result["success"])
        self.assertEqual(result["outcome"], "shipping_bypass_no_stock_required")
        self.assertEqual(result["order"]["products"], [])
        driver.refresh.assert_not_called()
        mocks["safe_get_with_partial_load"].assert_not_called()

    def test_missing_quantities_without_confirmed_zero_still_require_review(self):
        remaining = {"stockLine": "PC54 Fixture shirt - Alpha Stock", "color": "Navy", "quantities": {"M": 2}}
        unreadable = {"stockLine": "PC61 Fixture shirt - Alpha Stock", "color": "White", "quantities": {}}
        result, driver, mocks = self._process_order([remaining, unreadable])
        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "crm_product_data_missing")
        self.assertIn("block(s): 2", result["message"])
        driver.refresh.assert_called_once()
        mocks["_search_sanmar_product"].assert_not_called()


class ShippingBypassTabPoTests(unittest.TestCase):
    def _crm_data(self):
        data = ShippingBypassExistingStockTests()._crm_data()
        data["bodyText"] += " H-OtherTab708 2 - QTY: 15 Design Previews"
        data["activeTabText"] = "PlainTab707 1 - QTY: 1 Design Previews"
        return data

    def test_selected_tab_po_takes_priority_over_other_h_prefixed_po(self):
        for context in (
            {"label": "PlainTab707 1 - QTY: 1 Design Previews"},
            {"stock_tab_label": "PlainTab707 1 - QTY: 1"},
            None,
        ):
            with self.subTest(context=context):
                driver = mock.Mock()
                driver.execute_script.return_value = self._crm_data()
                with mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False):
                    order = crm_shipping_bypasser._extract_order_data(driver, "5000001", tab_context=context)
                self.assertEqual(order["po"], "PlainTab707")

    def test_explicit_tab_context_takes_priority_over_first_visible_tab(self):
        driver = mock.Mock()
        data = self._crm_data()
        data["activeTabText"] = "H-OtherTab708 2 - QTY: 15 Design Previews"
        driver.execute_script.return_value = data
        with mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False):
            order = crm_shipping_bypasser._extract_order_data(
                driver, "5000001", tab_context={"label": "PlainTab707 1 - QTY: 1"},
            )
        self.assertEqual(order["po"], "PlainTab707")

    def test_numeric_tab_po_takes_priority_over_other_tabs(self):
        for po in ("5450885", "5450885-3", "0000885"):
            label = f"{po} 3 - QTY: 10 Design Previews"
            for context in ({"label": label}, {"stock_tab_label": label}, None):
                with self.subTest(po=po, context=context):
                    driver = mock.Mock()
                    data = self._crm_data()
                    data["activeTabText"] = label if context is None else "H-OtherTab708 2 - QTY: 15 Design Previews"
                    driver.execute_script.return_value = data
                    with mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False):
                        order = crm_shipping_bypasser._extract_order_data(driver, "5450885", tab_context=context)
                    self.assertEqual(order["po"], po)

    def test_tab_number_and_quantity_are_not_treated_as_a_po(self):
        for label in ("", "3 - QTY: 10 Design Previews", "-- 3 - QTY: 10 View Proofs"):
            with self.subTest(label=label):
                self.assertEqual(crm_shipping_bypasser._po_from_tab_label(label), "")

    def test_unlabelled_order_retains_body_po_fallback(self):
        driver = mock.Mock()
        data = self._crm_data()
        data["activeTabText"] = ""
        driver.execute_script.return_value = data
        with mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False):
            order = crm_shipping_bypasser._extract_order_data(driver, "5000001")
        self.assertEqual(order["po"], "H-OtherTab708")


class ShippingBypassDestinationTests(unittest.TestCase):
    def test_philly_banner_and_pipe_separated_preferred_fields_are_inhouse(self):
        for fields in (
            {"bodyText": "Subcontractor: M6 Print and Ship to Philly (PA) | Preferred File Types: None"},
            {"bodyText": "Subcontractor: Old visible text | Preferred File Types: None", "subcontractorBannerText": "Subcontractor: M6 Print and Ship to Philly (PA)"},
        ):
            driver = mock.Mock()
            driver.execute_script.return_value = {**ShippingBypassExistingStockTests()._crm_data(), **fields}
            with mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False):
                order = crm_shipping_bypasser._extract_order_data(driver, "5000001")
            self.assertEqual(order["order_type"], "inhouse")
            self.assertIsNone(crm_shipping_bypasser._production_destination_error(order))

    def test_subcontractor_banner_never_defaults_to_inhouse(self):
        for name, expected in (("Mach 6 Manufacturing (CA)", "mach6"), ("Mach6 Manufacturing (CA)", "mach6"), ("Other Manufacturing", "unsupported_subcontractor"), ("Other Manufacturing / Mach6", "unsupported_subcontractor"), ("", "unsupported_subcontractor")):
            with self.subTest(name=name), mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False):
                driver = mock.Mock()
                data = ShippingBypassExistingStockTests()._crm_data()
                data["bodyText"] += f" Subcontractor: {name} Preferred File Types: Raster PNG"
                driver.execute_script.return_value = data
                order = crm_shipping_bypasser._extract_order_data(driver, "5000001")
                self.assertEqual(order["order_type"], expected)
                self.assertTrue(order["subcontractor_banner_present"])
                self.assertEqual(crm_shipping_bypasser._production_destination_error(order) is None, expected == "mach6")

    def test_no_subcontractor_banner_is_inhouse(self):
        driver = mock.Mock()
        driver.execute_script.return_value = ShippingBypassExistingStockTests()._crm_data()
        with mock.patch.object(crm_shipping_bypasser, "refresh_if_crm_challenge_attempts_exceeded", return_value=False):
            order = crm_shipping_bypasser._extract_order_data(driver, "5000001")
        self.assertEqual(order["order_type"], "inhouse")
        self.assertFalse(order["subcontractor_banner_present"])
        self.assertIsNone(crm_shipping_bypasser._production_destination_error(order))


class ShippingBypassProductColorMappingTests(unittest.TestCase):
    def test_repository_mapping_file_supplies_product_and_color_overrides(self):
        self.assertEqual(
            crm_shipping_bypasser.SANMAR_PRODUCT_SEARCH_OVERRIDES["G500VL"]["search_id"],
            "5V00L",
        )
        self.assertEqual(
            crm_shipping_bypasser.SANMAR_PRODUCT_COLOR_ALIASES[("ST404", "BLACKTRIADSO")],
            ["Black Triad Solid"],
        )

    def test_blacktop_heather_uses_generic_color_abbreviation_matching(self):
        self.assertTrue(
            crm_shipping_bypasser._sanmar_color_keys_match(
                "Blacktop Heather",
                "BktpHthr",
            )
        )
        self.assertNotIn(
            ("OG160", "BKTPHTHR"),
            crm_shipping_bypasser.SANMAR_PRODUCT_COLOR_ALIASES,
        )

    def test_user_mapping_normalizes_product_and_color_ids(self):
        payload = {
            "products": [
                {
                    "crm_product_id": "test-100",
                    "sanmar_product_id": "sm-200",
                    "colors": [
                        {
                            "crm_color_id": "Blue / White",
                            "sanmar_color_id": "Blue/ White",
                        }
                    ],
                }
            ]
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "mappings.json"
            path.write_text(json.dumps(payload), encoding="utf-8")

            products, colors = shipping_bypasser_mappings.build_runtime_indexes(str(path))

        self.assertEqual(products["TEST-100"]["search_id"], "SM-200")
        self.assertEqual(colors[("TEST100", "BLUEWHITE")], ["Blue/ White"])


class ShippingBypassComfortColorsTests(unittest.TestCase):
    def test_comfort_colors_removes_c_letters_from_search_and_expected_style(self):
        cases = [
            ({"product_id": "1467CC", "product_name": "Comfort Colors Unisex Lightweight Cotton Hooded Sweatshirt"}, "1467"),
            ({"product_id": " 1467cc ", "stock_line": "1467CC comfort colors Hoodie - Alpha Stock"}, "1467"),
            ({"product_id": "1717CC", "product_name": "Comfort Colors T-Shirt"}, "1717"),
            ({"product_id": "6014C", "product_name": "Comfort Colors Long Sleeve T-Shirt"}, "6014"),
            ({"product_id": "CC1717", "product_name": "Comfort Colors T-Shirt"}, "1717"),
            ({"product_id": "1717", "product_name": "Comfort Colors T-Shirt"}, "1717"),
        ]
        for product, sanmar_style in cases:
            with self.subTest(product=product):
                original = dict(product)
                options = crm_shipping_bypasser._sanmar_search_options_for_product(product)
                self.assertEqual(options["search_id"], sanmar_style)
                self.assertEqual(options["expected_style_keys"], [sanmar_style])
                self.assertEqual(options["handler"], "Comfort Colors")
                self.assertFalse(options["click_inventory_button"])
                self.assertIn(sanmar_style, crm_shipping_bypasser._sanmar_expected_style_keys(product))
                self.assertEqual(product, original)

    def test_c_letters_are_preserved_without_the_comfort_colors_brand(self):
        for product_name in ("Generic Hoodie", "Gildan Hoodie", "ComfortWash Hoodie", ""):
            with self.subTest(product_name=product_name):
                options = crm_shipping_bypasser._sanmar_search_options_for_product(
                    {"product_id": "1467CC", "product_name": product_name}
                )
                self.assertEqual(options["search_id"], "1467CC")
                self.assertEqual(options["handler"], "")
                self.assertNotIn("1467", options["expected_style_keys"])

    def test_exact_item_mapping_takes_priority_over_comfort_colors_rule(self):
        override = {
            "search_id": "EXACT1467",
            "expected_style_keys": ["EXACT1467"],
            "click_inventory_button": True,
            "handler": "Custom item",
        }
        with mock.patch.object(crm_shipping_bypasser, "SANMAR_PRODUCT_SEARCH_OVERRIDES", {"1467CC": override}):
            options = crm_shipping_bypasser._sanmar_search_options_for_product(
                {"product_id": "1467CC", "product_name": "Comfort Colors Hoodie"}
            )
        self.assertEqual(options, override)

    def test_cart_verification_requires_the_resolved_sanmar_style(self):
        product = {"index": 1, "product_id": "1467CC", "product_name": "Comfort Colors Hoodie", "color": "Peach"}
        options = crm_shipping_bypasser._sanmar_search_options_for_product(product)
        line = {"product": product, "quantities": {"S": 1}, **options}
        for style, expected_success in (("1467", True), ("1467CC", False), ("14670", False)):
            with self.subTest(style=style):
                result = crm_shipping_bypasser._validate_sanmar_cart_contents(
                    None, [line], cart_lines=[{"style": style, "color": "Peach", "size": "S", "quantity": 1}]
                )
                self.assertEqual(result["success"], expected_success)

    def test_comfort_colors_settings_examples_match_the_worker(self):
        rule = next(rule for rule in shipping_bypasser_mappings.SHIPPING_BRAND_RULES if rule["brand"] == "Comfort Colors")
        for example in rule["examples"]:
            with self.subTest(example=example):
                options = crm_shipping_bypasser._sanmar_search_options_for_product(
                    {"product_id": example["crm_product_id"], "product_name": rule["brand"]}
                )
                self.assertEqual(options["search_id"], example["sanmar_product_id"])
                self.assertEqual(options["click_inventory_button"], rule["click_inventory_button"])


class ShippingBypass3200ColorMappingTests(unittest.TestCase):
    # CRM labels and SanMar labels from the supplied color screenshots.
    COLORS = {
        "BLACK MRBLE/BLCK": "Black Marble/ Black",
        "BLACK/RED": "Black/ Red",
        "BLACK/WHITE": "Black/ White",
        "Black Heather/ Black": "Black Heather/ Black",
        "Black/ Deep Heather": "Black/ Deep Heather",
        "Black/ True Royal": "Black/ True Royal",
        "DEEP HEATHER/BLACK": "Deep Heather/ Black",
        "DEEP HTHR/BLACK": "Deep Heather/ Black",
        "GREY/LT RED TRIBLEND": "Grey/ Red Triblend",
        "GREY/NAVY TRIBLEND": "Grey/ Navy Triblend",
        "GREY/TR RYL TRI": "Grey/ True Royal Triblend",
        "GRY/CHAR-BLK TRI": "Grey/ Charcoal-Black Triblend",
        "GRY/MAROON TRBLN": "Grey Maroon Triblend",
        "Grey/ Emerald Triblend": "Grey/ Emerald Triblend",
        "WHITE/ DEEP HTHR": "White/ Deep Heather",
        "WHITE/ DENIM": "White/ Denim",
        "WHITE/ASPHALT": "White/ Asphalt",
        "WHITE/BLACK": "White/ Black",
        "WHITE/KELLY": "White/ Kelly",
        "WHITE/NAVY": "White/ Navy",
        "WHITE/RED": "White/ Red",
        "WHITE/TRUE ROYAL": "White/ True Royal",
        "WHT FLCK/CHAR TRIBLND": "White Fleck/ Charcoal-Black Triblend",
        "White/ Heather Olive": "White/ Heather Olive",
        "White/ Heather Peach": "White/ Heather Peach",
        "White/ Maroon": "White/ Maroon",
    }

    def test_both_style_names_search_and_verify_bc3200_inventory(self):
        for product_id in ("3200", "bc3200"):
            with self.subTest(product_id=product_id):
                options = crm_shipping_bypasser._sanmar_search_options_for_product(
                    {"product_id": product_id}
                )
                self.assertEqual(options["search_id"], "BC3200")
                self.assertEqual(options["expected_style_keys"], ["BC3200"])
                self.assertTrue(options["click_inventory_button"])
                self.assertEqual(options["handler"], "Bella+Canvas")

    def test_screenshot_colors_resolve_for_selection_and_cart_confirmation(self):
        for product_id in ("3200", "bc3200"):
            product = {"product_id": product_id}
            for crm_color, sanmar_color in self.COLORS.items():
                with self.subTest(product_id=product_id, crm_color=crm_color):
                    self.assertIn(
                        sanmar_color,
                        crm_shipping_bypasser._sanmar_color_label_options(
                            crm_color.lower(), product=product
                        ),
                    )
                    self.assertTrue(
                        crm_shipping_bypasser._cart_color_matches(
                            sanmar_color, crm_color, product=product
                        )
                    )

    def test_crm_only_colors_do_not_substitute_a_shown_sanmar_color(self):
        unsupported = (
            "WHITE/NEON BLUE",
            "WHITE/NEON PINK",
            "WHT FLK/NVY TRBL",
            "WHT/NEON ORANGE",
            "WHT/NEON YELLOW",
        )
        for product_id in ("3200", "BC3200"):
            product = {"product_id": product_id}
            for crm_color in unsupported:
                with self.subTest(product_id=product_id, crm_color=crm_color):
                    self.assertEqual(
                        crm_shipping_bypasser._sanmar_product_color_alias_labels(
                            product, crm_color
                        ),
                        [],
                    )
                    for sanmar_color in set(self.COLORS.values()):
                        self.assertFalse(
                            crm_shipping_bypasser._cart_color_matches(
                                sanmar_color, crm_color, product=product
                            ),
                            sanmar_color,
                        )

    def test_custom_aliases_stay_scoped_and_distinguish_similar_combinations(self):
        for product_id in ("3200", "BC3200"):
            product = {"product_id": product_id}
            for sanmar_color, crm_color in (
                ("Black/ Deep Heather", "DEEP HTHR/BLACK"),
                ("Deep Heather/ Black", "Black/ Deep Heather"),
                ("Grey/ Navy Triblend", "GREY/LT RED TRIBLEND"),
                ("White/ Black", "WHT FLCK/CHAR TRIBLND"),
            ):
                with self.subTest(product_id=product_id, crm_color=crm_color):
                    self.assertFalse(
                        crm_shipping_bypasser._cart_color_matches(
                            sanmar_color, crm_color, product=product
                        )
                    )
        self.assertEqual(
            crm_shipping_bypasser._sanmar_product_color_alias_labels(
                {"product_id": "3413C"}, "GREY/LT RED TRIBLEND"
            ),
            [],
        )


class ShippingBypassColorConfirmationTests(unittest.TestCase):
    def test_already_selected_drawer_color_does_not_retrigger_navigation(self):
        driver = mock.Mock()

        with (
            mock.patch.object(
                crm_shipping_bypasser,
                "_sanmar_selected_color_label",
                return_value="Graphite Heather",
            ),
            mock.patch.object(crm_shipping_bypasser, "_ensure_sanmar_inventory_view", return_value=True),
        ):
            crm_shipping_bypasser._select_sanmar_color(driver, "Graphite Heather")

        driver.execute_script.assert_not_called()

    def test_new_sanmar_selected_label_confirms_color(self):
        driver = mock.Mock()
        driver.execute_script.return_value = {"success": True}

        with (
            mock.patch.object(
                crm_shipping_bypasser,
                "_sanmar_selected_color_label",
                side_effect=["", "Carolina Blue"],
            ),
            mock.patch.object(crm_shipping_bypasser, "_ensure_sanmar_inventory_view", return_value=True),
            mock.patch.object(crm_shipping_bypasser.time, "sleep"),
        ):
            crm_shipping_bypasser._select_sanmar_color(driver, "Carolina Blue")

        selection_script = driver.execute_script.call_args.args[0]
        self.assertIn('[data-testid="pdp-color-link-option"]', selection_script)
        self.assertIn("visibleDrawer.contains(best.node)", selection_script)
        self.assertIn("best.node.click()", selection_script)

    def test_selected_color_reader_prefers_new_drawer_header(self):
        driver = mock.Mock()
        driver.execute_script.return_value = "Graphite Heather"

        self.assertEqual(
            crm_shipping_bypasser._sanmar_selected_color_label(driver),
            "Graphite Heather",
        )
        script = driver.execute_script.call_args.args[0]
        self.assertIn('[data-testid="pdp-header-color-selected"] p', script)
        self.assertIn('[data-testid="pdp-drawer-product-color"]', script)


class ShippingBypassProductSearchTests(unittest.TestCase):
    def test_reuses_verified_inventory_without_submitting_another_search(self):
        driver = mock.Mock()
        with (
            mock.patch.object(crm_shipping_bypasser, "_sanmar_inventory_controls_visible", return_value=True),
            mock.patch.object(crm_shipping_bypasser, "_sanmar_active_style_matches", return_value={
                "success": True, "source": "style_header", "matched": "A903",
            }) as active_style,
        ):
            self.assertTrue(crm_shipping_bypasser._search_sanmar_product(driver, "A903"))

        active_style.assert_called_once_with(driver, ["A903"])
        driver.execute_script.assert_not_called()

    def test_other_product_or_legacy_text_match_still_requires_search(self):
        for state in (
            {"success": False, "source": "style_header"},
            {"success": True, "matched": "A903"},
        ):
            with self.subTest(state=state):
                driver = mock.Mock()
                driver.current_url = "https://www.sanmar.com/search?text=A903"
                driver.execute_script.side_effect = [
                    {"success": True, "method": "requestSubmit"},
                    "A903 Pricing and Warehouses",
                ]
                with (
                    mock.patch.object(crm_shipping_bypasser, "_sanmar_inventory_controls_visible", return_value=True),
                    mock.patch.object(crm_shipping_bypasser, "_sanmar_active_style_matches", return_value=state),
                    mock.patch.object(crm_shipping_bypasser, "_ensure_sanmar_inventory_view", return_value=True),
                    mock.patch.object(crm_shipping_bypasser, "_assert_sanmar_active_style", return_value=True),
                ):
                    self.assertTrue(crm_shipping_bypasser._search_sanmar_product(driver, "A903"))
                self.assertEqual(driver.execute_script.call_count, 2)

    def test_slow_search_redirect_can_finish_after_twenty_seconds(self):
        driver = mock.Mock()
        driver.current_url = "https://www.sanmar.com/search?text=A903"
        driver.execute_script.side_effect = [
            {"success": True, "method": "requestSubmit"},
            'Results for "A903"',
            "A903 Pricing and Warehouses",
        ]
        with (
            mock.patch.object(crm_shipping_bypasser, "_sanmar_inventory_controls_visible", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_click_sanmar_product_result", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_ensure_sanmar_inventory_view", return_value=True),
            mock.patch.object(crm_shipping_bypasser, "_assert_sanmar_active_style", return_value=True),
            mock.patch.object(crm_shipping_bypasser.time, "time", side_effect=[0, 0, 0, 0, 25]),
            mock.patch.object(crm_shipping_bypasser.time, "sleep"),
        ):
            self.assertTrue(crm_shipping_bypasser._search_sanmar_product(driver, "A903"))

    def test_absent_product_still_stops_after_bounded_search(self):
        driver = mock.Mock()
        driver.current_url = "https://www.sanmar.com/search?text=207GD"
        driver.execute_script.side_effect = [
            {"success": True, "method": "requestSubmit"},
            'No results found for "207GD"',
        ]
        with (
            mock.patch.object(crm_shipping_bypasser, "_sanmar_inventory_controls_visible", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_click_sanmar_product_result", return_value=False),
            mock.patch.object(crm_shipping_bypasser.time, "time", side_effect=[0, 0, 0, 0, 46]),
            mock.patch.object(crm_shipping_bypasser.time, "sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "SanMar product search did not open.*207GD"):
                crm_shipping_bypasser._search_sanmar_product(driver, "207GD")

    def test_product_search_navigates_directly_without_selenium_keystrokes(self):
        driver = mock.Mock()
        driver.current_url = "https://www.sanmar.com/p/example?text=PC54#drawer"
        driver.execute_script.return_value = "PC54 Check inventory and pricing"

        with (
            mock.patch.object(crm_shipping_bypasser, "safe_get_with_partial_load") as navigate,
            mock.patch.object(crm_shipping_bypasser, "_sanmar_inventory_controls_visible", return_value=False),
            mock.patch.object(crm_shipping_bypasser, "_ensure_sanmar_inventory_view", return_value=True),
            mock.patch.object(crm_shipping_bypasser, "_assert_sanmar_active_style", return_value=True),
        ):
            self.assertTrue(crm_shipping_bypasser._search_sanmar_product(driver, "PC54"))

        self.assertEqual(navigate.call_args.args[1], "https://www.sanmar.com/search?text=PC54")
        driver.find_elements.assert_not_called()


class ShippingBypassInventoryReadinessTests(unittest.TestCase):
    def test_inventory_reader_supports_new_drawer_grid_cells(self):
        driver = mock.Mock()
        driver.execute_script.return_value = [
            {"warehouse": "Robbinsville, NJ", "stock": {"S": 964}}
        ]

        rows = crm_shipping_bypasser._sanmar_inventory(driver)

        self.assertEqual(rows[0]["stock"]["S"], 964)
        script = driver.execute_script.call_args.args[0]
        self.assertIn('[data-testid="inventory-size-value-cell"]', script)
        self.assertIn('[data-testid="inventory-warehouse-input-cell"][data-available]', script)

    def test_quantity_filler_supports_new_drawer_grid_cells(self):
        driver = mock.Mock()
        driver.execute_script.return_value = {"success": True}

        with mock.patch.object(crm_shipping_bypasser.time, "sleep"):
            crm_shipping_bypasser._fill_sanmar_quantities(
                driver,
                "Robbinsville, NJ",
                {"S": 2},
            )

        script = driver.execute_script.call_args.args[0]
        self.assertIn('[data-testid="inventory-size-value-cell"]', script)

    def test_empty_warehouse_placeholders_are_not_inventory(self):
        self.assertFalse(
            crm_shipping_bypasser._sanmar_inventory_has_size_data(
                [{"warehouse": "Robbinsville, NJ", "stock": {}}]
            )
        )

    def test_zero_stock_cells_are_still_valid_inventory(self):
        self.assertTrue(
            crm_shipping_bypasser._sanmar_inventory_has_size_data(
                [{"warehouse": "Robbinsville, NJ", "stock": {"S": 0, "M": 0}}]
            )
        )


class ShippingAddressRadioTests(unittest.TestCase):
    def test_waits_for_delayed_address_radio(self):
        driver = mock.Mock()
        radio = object()
        driver.execute_script.side_effect = [None, None, radio]

        with (
            mock.patch.object(crm_shipping_bypasser, "_click_with_fallback") as click,
            mock.patch.object(crm_shipping_bypasser.time, "sleep"),
        ):
            crm_shipping_bypasser._click_radio_near_text(driver, "123 EZ TEES INC")

        self.assertEqual(driver.execute_script.call_count, 3)
        click.assert_called_once_with(driver, radio)

    def test_timeout_preserves_address_name_in_error(self):
        driver = mock.Mock()
        driver.execute_script.return_value = None

        with (
            mock.patch.object(crm_shipping_bypasser.time, "monotonic", side_effect=[0.0, 0.0, 1.0]),
            mock.patch.object(crm_shipping_bypasser.time, "sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "123 EZ TEES INC"):
                crm_shipping_bypasser._click_radio_near_text(
                    driver,
                    "123 EZ TEES INC",
                    timeout=0.5,
                )


class ShippingBypassSingleCleanupTests(unittest.TestCase):
    def test_worker_exception_cleans_sanmar_cart(self):
        crm_driver = object()
        sanmar_driver = object()

        with (
            mock.patch.object(crm_shipping_bypasser, "_build_crm_session_driver", return_value=crm_driver),
            mock.patch.object(crm_shipping_bypasser, "_build_sanmar_driver", return_value=sanmar_driver),
            mock.patch.object(crm_shipping_bypasser, "_run_order_with_drivers", side_effect=RuntimeError("address failed")),
            mock.patch.object(crm_shipping_bypasser, "_cleanup_after_failed_order", return_value=True) as cleanup,
            mock.patch.object(crm_shipping_bypasser, "safe_take_screenshot"),
            mock.patch.object(crm_shipping_bypasser, "safe_driver_quit"),
            mock.patch.object(crm_shipping_bypasser, "_publish_status"),
        ):
            payload = crm_shipping_bypasser._run_single_with_mode(False, "5039567")

        self.assertFalse(payload["success"])
        self.assertEqual(payload["report"][0]["outcome"], "worker_exception")
        cleanup.assert_called_once_with(sanmar_driver, "5039567", payload["report"])

    def test_nj_only_pickup_option_requires_a_single_order_or_explicit_list(self):
        options = crm_shipping_bypasser.parse_args(["--order-id", "5000001", "--allow-nj-only-pickup", "--dry-run"])
        with (
            mock.patch.object(crm_shipping_bypasser, "_run_single", return_value={"success": True}) as single,
            mock.patch.object(crm_shipping_bypasser, "_run_batch", return_value={"success": True}) as batch,
            mock.patch.object(crm_shipping_bypasser, "write_result_payload"),
        ):
            self.assertEqual(crm_shipping_bypasser.run(order_id=options.order_id, dry_run=options.dry_run, allow_nj_only_pickup=options.allow_nj_only_pickup), 0)
            single.assert_called_once()
            self.assertTrue(single.call_args.kwargs["allow_nj_only_pickup"])
            self.assertFalse(single.call_args.kwargs["allow_low_stock_buffer"])
            list_url = "https://crm.example/report"
            for url, requested, allowed in ((None, True, False), (list_url, False, False), (list_url, True, True)):
                with self.subTest(list_url=url, requested=requested):
                    self.assertEqual(crm_shipping_bypasser.run(list_url=url, allow_nj_only_pickup=requested, dry_run=True), 0)
                    self.assertEqual(batch.call_args.kwargs["allow_nj_only_pickup"], allowed)


class ShippingBypassStockBufferTests(unittest.TestCase):
    def _product_lines(self, available, needed=1):
        return [
            {
                "product": {"index": 1, "product_id": "PC54"},
                "quantities": {"M": needed},
                "inventory": [
                    {
                        "warehouse": "Robbinsville, NJ",
                        "stock": {"M": available},
                    }
                ],
            }
        ]

    def test_default_plan_keeps_ten_piece_safety_buffer(self):
        warehouse, plan = crm_shipping_bypasser._choose_warehouse_plan(
            self._product_lines(available=1),
            "inhouse",
        )

        self.assertIsNone(warehouse)
        self.assertIsNone(plan)

    def test_manual_override_uses_available_stock_without_safety_buffer(self):
        warehouse, plan = crm_shipping_bypasser._choose_warehouse_plan(
            self._product_lines(available=1),
            "inhouse",
            stock_buffer=0,
        )

        self.assertEqual(warehouse, "Robbinsville, NJ")
        self.assertEqual(plan["warehouses"], ["Robbinsville, NJ"])

    def test_manual_override_still_rejects_actual_stock_shortages(self):
        warehouse, plan = crm_shipping_bypasser._choose_warehouse_plan(
            self._product_lines(available=1, needed=2),
            "inhouse",
            stock_buffer=0,
        )

        self.assertIsNone(warehouse)
        self.assertIsNone(plan)

    def test_split_across_products_uses_destination_specific_nj_rules(self):
        product_lines = [
            {
                "product": {"index": 1, "product_id": "PC54"},
                "quantities": {"M": 2},
                "inventory": [
                    {"warehouse": "Robbinsville, NJ", "stock": {"M": 20}},
                    {"warehouse": "Richmond, VA", "stock": {"M": 12}},
                ],
            },
            {
                "product": {"index": 2, "product_id": "PC61"},
                "quantities": {"L": 3},
                "inventory": [{"warehouse": "Cincinnati, OH", "stock": {"L": 13}}],
            },
        ]
        for order_type in ("inhouse", "mach6"):
            for stock_buffer in (10, 0):
                with self.subTest(order_type=order_type, stock_buffer=stock_buffer):
                    warehouse, plan = crm_shipping_bypasser._choose_warehouse_plan(
                        product_lines, order_type, stock_buffer=stock_buffer,
                    )

                    self.assertIsNone(warehouse)
                    if order_type == "inhouse":
                        self.assertEqual(plan["mode"], "nj_pickup_and_add")
                        self.assertEqual(plan["warehouses"], ["Robbinsville, NJ", "Cincinnati, OH"])
                        self.assertEqual(plan["nj_plan"]["pieces_by_warehouse"], {"Robbinsville, NJ": 2})
                        self.assertEqual(plan["add_plan"]["pieces_by_warehouse"], {"Cincinnati, OH": 3})
                    else:
                        self.assertEqual(plan["mode"], "multi_warehouse")
                        self.assertEqual(plan["warehouses"], ["Richmond, VA", "Cincinnati, OH"])

    def test_same_size_split_uses_add_only_for_inhouse(self):
        for order_type in ("inhouse", "mach6"):
            for stock_buffer in (10, 0):
                with self.subTest(order_type=order_type, stock_buffer=stock_buffer):
                    lines = self._product_lines(available=stock_buffer + 4, needed=5)
                    lines[0]["inventory"].append(
                        {"warehouse": "Richmond, VA", "stock": {"M": stock_buffer + 1}}
                    )
                    warehouse, plan = crm_shipping_bypasser._choose_warehouse_plan(
                        lines, order_type, stock_buffer=stock_buffer,
                    )

                    self.assertIsNone(warehouse)
                    if order_type == "inhouse":
                        self.assertEqual(plan["nj_plan"]["expanded_lines"][0]["quantities"], {"M": 4})
                        self.assertEqual(plan["add_plan"]["expanded_lines"][0]["quantities"], {"M": 1})
                    else:
                        self.assertEqual(plan["mode"], "multi_warehouse")
                        self.assertEqual(plan["warehouses"], ["Richmond, VA", "Robbinsville, NJ"])
                        self.assertEqual(plan["pieces_by_warehouse"], {"Richmond, VA": 1, "Robbinsville, NJ": 4})


class ShippingBypassDeliveryFallbackTests(unittest.TestCase):
    def _run_order(
        self,
        *,
        eta_states=None,
        inventory=None,
        allow_low_stock_buffer=False,
        allow_nj_only_pickup=False,
        cleanup_success=True,
        cart_mismatch_attempt=None,
        shipping_class="rush",
        dry_run=False,
        order_type="inhouse",
        order_overrides=None,
    ):
        day = lambda value: crm_shipping_bypasser.datetime(2026, 10, value).date()
        product = {"index": 1, "product_id": "LST350", "color": "Lime Shock", "quantities": {"3XL": 1, "4XL": 1}}
        order = {
            "order_id": "5000001",
            "po": "H-TestSplit",
            "product_id": product["product_id"],
            "color": product["color"],
            "quantities": product["quantities"],
            "products": [product],
            "production_date": day(6),
            "due_date": day(7),
            "order_type": order_type,
            "subcontractor": "Mach 6 Manufacturing (CA)" if order_type == "mach6" else "",
            "shipping_class": shipping_class,
            "stock_tab_index": 1,
        }
        order.update(order_overrides or {})
        if inventory is None:
            inventory = [
                {"warehouse": "Robbinsville, NJ", "stock": {"3XL": 0, "4XL": 0}},
                {"warehouse": "Richmond, VA", "stock": {"3XL": 17, "4XL": 0}},
                {"warehouse": "Cincinnati, OH", "stock": {"3XL": 0, "4XL": 11}},
                {"warehouse": "Phoenix, AZ", "stock": {"3XL": 1, "4XL": 13}},
                {"warehouse": "Seattle, WA", "stock": {"3XL": 20, "4XL": 22}},
            ]
        if eta_states is None:
            eta_states = [
                {"Phoenix, AZ": day(8), "Seattle, WA": day(8)},
                {"Richmond, VA": day(5), "Cincinnati, OH": day(6)},
            ]
        eta_states = iter(eta_states)
        cart = []
        pending = []
        cart_reads = 0

        def fill_quantities(_driver, warehouse, quantities):
            pending[:] = [
                {"style": "LST350", "color": "Lime Shock", "warehouse": warehouse, "size": size, "quantity": qty}
                for size, qty in quantities.items()
            ]

        def add_to_box(_driver):
            cart.extend(pending)
            pending.clear()

        def read_cart(_driver, timeout):
            nonlocal cart_reads
            cart_reads += 1
            rows = [dict(row) for row in cart]
            if cart_reads == cart_mismatch_attempt:
                rows[-1]["size"] = "2XL"
            return rows

        def clear_cart(_driver, order_id):
            if cleanup_success:
                cart.clear()
            return {"success": cleanup_success, "message": "Cart cleared." if cleanup_success else "Cart could not be cleared."}

        def read_eta(_driver, _order_type, **kwargs):
            state = next(eta_states)
            if isinstance(state, Exception):
                raise state
            if state is None:
                return {"eta": None, "eta_by_warehouse": {}, "freight_calculation_unavailable": True}
            dates = {warehouse: state[warehouse] for warehouse in kwargs["selected_warehouses"]}
            return {"eta": max(dates.values()), "eta_by_warehouse": {name: str(value) for name, value in dates.items()}}

        patches = {
            "_require_crm_order_ready_once_with_refresh": {},
            "_publish_status": {},
            "_extract_order_data": {"return_value": order},
            "_load_nj_stock_order": {"return_value": None},
            "_saved_shipping_bypass_submission": {"return_value": None},
            "_reload_crm_order_for_production_verify": {"return_value": True},
            "_pending_shipping_bypass_submission": {"return_value": None},
            "_saved_shipping_bypass_confirmation": {"return_value": None},
            "_crm_stock_order_yellow_visual_exists": {"return_value": False},
            "_crm_manual_order_row_exists": {"return_value": False},
            "_historical_shipping_bypass_po_exists": {"return_value": False},
            "safe_get_with_partial_load": {},
            "safe_take_screenshot": {},
            "_ensure_sanmar_logged_in": {},
            "_sanmar_cart_has_items": {"side_effect": lambda _driver: {"hasItems": bool(cart)}},
            "_search_sanmar_product": {},
            "_select_sanmar_color": {},
            "_wait_for_sanmar_inventory": {"return_value": inventory},
            "_sanmar_closed_warehouses": {"return_value": set()},
            "_fill_sanmar_quantities": {"side_effect": fill_quantities},
            "_add_current_product_to_box": {"side_effect": add_to_box},
            "_wait_for_sanmar_cart_lines": {"side_effect": read_cart},
            "_click_sanmar_button": {},
            "_wait_for_text": {},
            "_select_shipping_destination": {"side_effect": lambda _driver, _order_type, warehouse, **kwargs: {"ship_mode": "pickup" if _order_type == "inhouse" and warehouse == "Robbinsville, NJ" else "ship", "address": "Mach 6 Manufacturing" if _order_type == "mach6" else warehouse or "123 EZ TEES INC"}},
            "_select_ups_eta_for_shipping_plan": {"side_effect": read_eta},
            "_clear_sanmar_cart": {"side_effect": clear_cart},
            "_change_crm_production_date": {"side_effect": lambda _driver, _order_id, target, **_kwargs: target},
            "_change_crm_due_date": {"side_effect": lambda _driver, _order_id, target: target},
            "_fill_review_and_submit": {"return_value": "dry_run_ready" if dry_run else "submitted"},
            "_capture_sanmar_confirmation": {"return_value": {"po_confirmed": True, "po": order["po"]}},
            "_remember_pending_shipping_bypass_submission": {},
            "_mark_pending_shipping_bypass_submission_recorded": {},
            "_record_crm_manual_order": {"return_value": "recorded"},
            "_append_crm_production_note": {"return_value": "recorded"},
        }
        crm_driver = object()
        sanmar_driver = object()
        with ExitStack() as stack:
            mocks = {name: stack.enter_context(mock.patch.object(crm_shipping_bypasser, name, **options)) for name, options in patches.items()}
            result = crm_shipping_bypasser._process_open_order(
                crm_driver,
                sanmar_driver,
                order["order_id"],
                dry_run=dry_run,
                stock_tab_index=1,
                stock_tab_count=1,
                allow_low_stock_buffer=allow_low_stock_buffer,
                allow_nj_only_pickup=allow_nj_only_pickup,
            )
        return result, mocks, cart

    def _assert_no_purchase(self, mocks):
        mocks["_fill_review_and_submit"].assert_not_called()
        mocks["_capture_sanmar_confirmation"].assert_not_called()
        mocks["_record_crm_manual_order"].assert_not_called()
        mocks["_append_crm_production_note"].assert_not_called()
        mocks["_change_crm_due_date"].assert_not_called()
        mocks["_change_crm_production_date"].assert_not_called()

    def test_inhouse_nj_only_order_requires_normal_crm_ordering(self):
        result, mocks, cart = self._run_order(
            inventory=[{"warehouse": "Robbinsville, NJ", "stock": {"3XL": 17, "4XL": 11}}],
            eta_states=[{"Robbinsville, NJ": crm_shipping_bypasser.datetime(2026, 10, 5).date()}],
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "nj_only_crm_ordering_required")
        self.assertEqual(result["warehouses"], ["Robbinsville, NJ"])
        self.assertEqual(cart, [])
        mocks["_fill_sanmar_quantities"].assert_not_called()
        self._assert_no_purchase(mocks)

    def test_manual_nj_only_dry_run_reaches_pickup_review_without_purchase(self):
        result, mocks, cart = self._run_order(
            inventory=[{"warehouse": "Robbinsville, NJ", "stock": {"3XL": 17, "4XL": 11}}],
            allow_nj_only_pickup=True,
            dry_run=True,
        )
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["outcome"], "shipping_bypass_ready")
        self.assertEqual(result["shipping"]["ship_mode"], "pickup")
        self.assertEqual(result["warehouses"], ["Robbinsville, NJ"])
        self.assertEqual(sum(row["quantity"] for row in cart), 2)
        self.assertTrue(mocks["_fill_review_and_submit"].call_args.kwargs["dry_run"])
        self.assertTrue(mocks["_record_crm_manual_order"].call_args.kwargs["dry_run"])
        for name in ("_capture_sanmar_confirmation", "_remember_pending_shipping_bypass_submission", "_select_ups_eta_for_shipping_plan", "_change_crm_production_date", "_change_crm_due_date", "_append_crm_production_note"):
            mocks[name].assert_not_called()

    def test_nj_stock_shortage_is_skipped_before_adding_partial_stock(self):
        for override in (False, True):
            with self.subTest(buffer_override=override):
                result, mocks, cart = self._run_order(
                    inventory=[
                        {"warehouse": "Robbinsville, NJ", "stock": {"3XL": 17, "4XL": 0}},
                        {"warehouse": "Richmond, VA", "stock": {"3XL": 0, "4XL": 0}},
                    ],
                    allow_low_stock_buffer=override,
                    allow_nj_only_pickup=True,
                )

                self.assertFalse(result["success"])
                self.assertEqual(result["outcome"], "no_single_warehouse")
                self.assertIn("No complete warehouse allocation", result["message"])
                self.assertIn("Skipped for now", result["message"])
                self.assertEqual(cart, [])
                mocks["_fill_sanmar_quantities"].assert_not_called()
                mocks["_add_current_product_to_box"].assert_not_called()
                mocks["_select_ups_eta_for_shipping_plan"].assert_not_called()
                self._assert_no_purchase(mocks)

    def test_nj_stock_at_safety_buffer_does_not_create_pickup_allocation(self):
        day = lambda value: crm_shipping_bypasser.datetime(2026, 10, value).date()
        result, mocks, _cart = self._run_order(
            inventory=[
                {"warehouse": "Robbinsville, NJ", "stock": {"3XL": 10, "4XL": 0}},
                {"warehouse": "Richmond, VA", "stock": {"3XL": 0, "4XL": 11}},
                {"warehouse": "Seattle, WA", "stock": {"3XL": 20, "4XL": 22}},
            ],
            eta_states=[{"Seattle, WA": day(8)}, {"Seattle, WA": day(8), "Richmond, VA": day(5)}],
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "eta_after_due_date")
        self.assertEqual(result["warehouses"], ["Seattle, WA", "Richmond, VA"])
        self.assertNotIn("Robbinsville, NJ", [call.args[1] for call in mocks["_fill_sanmar_quantities"].call_args_list])
        self._assert_no_purchase(mocks)

    def test_late_complete_warehouse_falls_back_to_on_time_split_with_same_po(self):
        for override, first_warehouse in [(False, "Seattle, WA"), (True, "Phoenix, AZ")]:
            with self.subTest(buffer_override=override):
                result, mocks, cart = self._run_order(allow_low_stock_buffer=override)

                self.assertTrue(result["success"], result["message"])
                self.assertEqual(result["outcome"], "shipping_bypass_ordered")
                self.assertEqual(result["warehouses"], ["Richmond, VA", "Cincinnati, OH"])
                self.assertEqual(result["eta"], "2026-10-06")
                self.assertEqual(result["shipping_plan_attempts"][0]["warehouses"], [first_warehouse])
                self.assertEqual(
                    [(call.args[1], call.args[2]) for call in mocks["_fill_sanmar_quantities"].call_args_list],
                    [(first_warehouse, {"3XL": 1, "4XL": 1}), ("Richmond, VA", {"3XL": 1}), ("Cincinnati, OH", {"4XL": 1})],
                )
                self.assertEqual([(row["warehouse"], row["size"], row["quantity"]) for row in cart], [("Richmond, VA", "3XL", 1), ("Cincinnati, OH", "4XL", 1)])
                mocks["_clear_sanmar_cart"].assert_called_once()
                mocks["_fill_review_and_submit"].assert_called_once()
                self.assertEqual(mocks["_fill_review_and_submit"].call_args.args[1], "H-TestSplit")
                mocks["_capture_sanmar_confirmation"].assert_called_once()
                mocks["_remember_pending_shipping_bypass_submission"].assert_called_once()
                mocks["_record_crm_manual_order"].assert_called_once()
                self.assertEqual(mocks["_record_crm_manual_order"].call_args.args[2], "H-TestSplit")
                mocks["_mark_pending_shipping_bypass_submission_recorded"].assert_called_once()
                note = "tab 1: 2 boxes from sanmar with the same PO\n1 pc from VA\n1 pc from OH"
                self.assertEqual(result["production_note"], note)
                self.assertEqual(mocks["_append_crm_production_note"].call_args.args[2], note)
                mocks["_change_crm_due_date"].assert_not_called()

    def test_on_time_complete_warehouse_keeps_single_warehouse_preference(self):
        result, mocks, _cart = self._run_order(eta_states=[{"Seattle, WA": crm_shipping_bypasser.datetime(2026, 10, 5).date()}])

        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["warehouses"], ["Seattle, WA"])
        self.assertEqual(len(result["shipping_plan_attempts"]), 1)
        mocks["_clear_sanmar_cart"].assert_not_called()
        mocks["_append_crm_production_note"].assert_not_called()

    def test_split_rejects_latest_arrival_on_due_date(self):
        day = lambda value: crm_shipping_bypasser.datetime(2026, 10, value).date()
        result, mocks, _cart = self._run_order(eta_states=[{"Seattle, WA": day(8)}, {"Richmond, VA": day(5), "Cincinnati, OH": day(7)}])

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "eta_after_due_date")
        self.assertEqual(result["eta"], "2026-10-07")
        self.assertEqual(result["warehouses"], ["Richmond, VA", "Cincinnati, OH"])
        self.assertIn("SanMar delivery ETA 2026-10-07", result["message"])
        self.assertIn("Current CRM production date 2026-10-06", result["message"])
        self.assertIn("CRM due date 2026-10-07", result["message"])
        self._assert_no_purchase(mocks)

    def test_split_stops_when_delivery_dates_are_unavailable(self):
        result, mocks, _cart = self._run_order(eta_states=[{"Seattle, WA": crm_shipping_bypasser.datetime(2026, 10, 8).date()}, None])

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "sanmar_ups_unavailable")
        self.assertIn("Split-warehouse delivery dates could not be confirmed", result["message"])
        self.assertIn("SanMar delivery ETA unavailable", result["message"])
        self.assertIn("earlier shipment from Seattle, WA had a delivery ETA of 2026-10-08", result["message"])
        self._assert_no_purchase(mocks)

    def test_split_stops_when_a_warehouse_eta_cannot_be_read(self):
        result, mocks, _cart = self._run_order(eta_states=[{"Seattle, WA": crm_shipping_bypasser.datetime(2026, 10, 8).date()}, RuntimeError("Missing Richmond, VA delivery date")])

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "sanmar_ups_unavailable")
        self.assertIn("Richmond, VA", result["message"])
        self._assert_no_purchase(mocks)

    def test_split_stops_if_original_cart_cannot_be_cleared(self):
        result, mocks, cart = self._run_order(cleanup_success=False)

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "sanmar_cart_cleanup_failed")
        self.assertTrue(result["stop_run"])
        self.assertEqual(mocks["_fill_sanmar_quantities"].call_count, 1)
        self.assertEqual({row["warehouse"] for row in cart}, {"Seattle, WA"})
        self._assert_no_purchase(mocks)

    def test_cart_mismatch_before_checkout_reports_crm_dates_without_an_eta(self):
        result, mocks, _cart = self._run_order(cart_mismatch_attempt=1)

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "sanmar_cart_mismatch")
        self.assertIn("size 2XL", result["message"])
        self.assertIn("Checkout stopped at cart validation", result["message"])
        self.assertIn("SanMar delivery ETA unavailable", result["message"])
        self.assertIn("Current CRM production date 2026-10-06", result["message"])
        self.assertIn("CRM due date 2026-10-07", result["message"])
        mocks["_select_ups_eta_for_shipping_plan"].assert_not_called()
        self._assert_no_purchase(mocks)

    def test_split_cart_mismatch_reports_the_prior_late_estimate(self):
        result, mocks, _cart = self._run_order(cart_mismatch_attempt=2)

        self.assertFalse(result["success"])
        self.assertEqual(result["outcome"], "sanmar_cart_mismatch")
        self.assertIn("SanMar delivery ETA unavailable", result["message"])
        self.assertIn("earlier shipment from Seattle, WA had a delivery ETA of 2026-10-08", result["message"])
        self.assertEqual(mocks["_wait_for_sanmar_cart_lines"].call_count, 2)
        self.assertEqual(mocks["_select_ups_eta_for_shipping_plan"].call_count, 1)
        self._assert_no_purchase(mocks)

    def test_split_retains_extension_override_and_default_buffer(self):
        inventory = [
            {"warehouse": "Robbinsville, NJ", "stock": {"3XL": 0, "4XL": 0}},
            {"warehouse": "Richmond, VA", "stock": {"3XL": 1, "4XL": 0}},
            {"warehouse": "Cincinnati, OH", "stock": {"3XL": 0, "4XL": 1}},
            {"warehouse": "Phoenix, AZ", "stock": {"3XL": 1, "4XL": 13}},
            {"warehouse": "Seattle, WA", "stock": {"3XL": 20, "4XL": 22}},
        ]
        late = crm_shipping_bypasser.datetime(2026, 10, 8).date()
        result, mocks, _cart = self._run_order(
            inventory=inventory,
            eta_states=[{"Seattle, WA": late}, {"Seattle, WA": late, "Phoenix, AZ": late}],
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["warehouses"], ["Seattle, WA", "Phoenix, AZ"])
        self.assertNotIn("Robbinsville, NJ", result["warehouses"])
        self.assertNotIn("Richmond, VA", result["warehouses"])
        self.assertNotIn("Cincinnati, OH", result["warehouses"])
        self._assert_no_purchase(mocks)

        result, _mocks, _cart = self._run_order(inventory=inventory, allow_low_stock_buffer=True)
        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["warehouses"], ["Richmond, VA", "Cincinnati, OH"])

    def test_existing_split_plan_uses_same_po_without_an_extra_cart_attempt(self):
        result, mocks, _cart = self._run_order(
            inventory=[
                {"warehouse": "Robbinsville, NJ", "stock": {"3XL": 0, "4XL": 0}},
                {"warehouse": "Richmond, VA", "stock": {"3XL": 17, "4XL": 0}},
                {"warehouse": "Cincinnati, OH", "stock": {"3XL": 0, "4XL": 11}},
            ],
            eta_states=[{"Richmond, VA": crm_shipping_bypasser.datetime(2026, 10, 5).date(), "Cincinnati, OH": crm_shipping_bypasser.datetime(2026, 10, 6).date()}],
        )

        self.assertTrue(result["success"], result["message"])
        self.assertIn("2 boxes from sanmar with the same PO", result["production_note"])
        self.assertEqual(len(result["shipping_plan_attempts"]), 1)
        mocks["_clear_sanmar_cart"].assert_not_called()

    def test_free_shipping_uses_on_time_split_and_preserves_due_date(self):
        day = lambda value: crm_shipping_bypasser.datetime(2026, 10, value).date()
        result, mocks, _cart = self._run_order(shipping_class="free", order_overrides={"production_date": day(5)})

        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["order"]["due_date"], "2026-10-07")
        self.assertEqual(result["warehouses"], ["Richmond, VA", "Cincinnati, OH"])
        mocks["_change_crm_due_date"].assert_not_called()
        mocks["_change_crm_production_date"].assert_called_once_with(
            mock.ANY, "5000001", day(6), expected_due_date=day(7),
        )
        mocks["_clear_sanmar_cart"].assert_called_once()

    def test_late_free_shipping_without_a_split_stops_in_live_and_dry_runs(self):
        late = crm_shipping_bypasser.datetime(2026, 10, 8).date()
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run):
                result, mocks, _cart = self._run_order(
                    shipping_class="free", dry_run=dry_run,
                    inventory=[{"warehouse": "Seattle, WA", "stock": {"3XL": 20, "4XL": 22}}],
                    eta_states=[{"Seattle, WA": late}],
                )

                self.assertFalse(result["success"])
                self.assertEqual(result["outcome"], "eta_after_due_date")
                self.assertEqual(result["order"]["due_date"], "2026-10-07")
                self.assertNotIn("proposed_due_date", result["order"])
                self._assert_no_purchase(mocks)

    def test_split_dry_run_stops_at_review_with_production_note_ready(self):
        result, mocks, _cart = self._run_order(dry_run=True)

        self.assertTrue(result["success"], result["message"])
        self.assertEqual(result["outcome"], "shipping_bypass_ready")
        self.assertEqual(result["production_note_state"], "dry_run_production_note_ready")
        self.assertTrue(mocks["_fill_review_and_submit"].call_args.kwargs["dry_run"])
        self.assertTrue(mocks["_record_crm_manual_order"].call_args.kwargs["dry_run"])
        mocks["_capture_sanmar_confirmation"].assert_not_called()
        mocks["_remember_pending_shipping_bypass_submission"].assert_not_called()
        mocks["_append_crm_production_note"].assert_not_called()


if __name__ == "__main__":
    unittest.main()
