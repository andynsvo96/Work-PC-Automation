import unittest
from decimal import Decimal
from unittest.mock import Mock

from workers.crm_auto_consolidate import _read_selected_text, _studio_url, build_draft
from workers.crm_consolidate_invoice import parse_invoice_rows


class ParseInvoiceRowsTests(unittest.TestCase):
    def _row(self, design, qty, size, color, desc, price, subtotal):
        return [design, qty, size, color, desc, price, subtotal]

    def test_two_designs_different_colors_same_size(self):
        rows = [
            self._row("Design 1: sample", "2", "A4", "Red", "Red sample", "10.50", "21.00"),
            self._row("Design 2: sample", "3", "A4", "Blue", "Blue sample", "5.25", "15.75"),
        ]
        result = parse_invoice_rows(rows, {"1", "2"})
        self.assertEqual(len(result), 2)

        first = result[0]
        self.assertEqual(first.design_number, "1")
        self.assertEqual(first.quantity, 2)
        self.assertEqual(first.size, "A4")
        self.assertEqual(first.color, "Red")
        self.assertEqual(first.item_description, "Red sample")
        self.assertEqual(first.unit_price, Decimal("10.50"))
        self.assertEqual(first.subtotal, Decimal("21.00"))

        second = result[1]
        self.assertEqual(second.design_number, "2")
        self.assertEqual(second.quantity, 3)
        self.assertEqual(second.size, "A4")
        self.assertEqual(second.color, "Blue")
        self.assertEqual(second.item_description, "Blue sample")
        self.assertEqual(second.unit_price, Decimal("5.25"))
        self.assertEqual(second.subtotal, Decimal("15.75"))

    def test_missing_design_coverage(self):
        rows = [
            self._row("Design 1: sample", "1", "A5", "Green", "Green sample", "3.00", "3.00"),
        ]
        with self.assertRaises(ValueError):
            parse_invoice_rows(rows, {"1", "2"})

    def test_subtotal_inconsistent_with_quantity_and_price(self):
        rows = [
            self._row("Design 1: sample", "2", "A4", "Red", "Red sample", "10.00", "25.00"),
        ]
        with self.assertRaises(ValueError):
            parse_invoice_rows(rows, {"1"})

    def test_invalid_data_raises_value_error(self):
        rows = [
            self._row("Design 1: sample", "not-a-number", "A4", "Red", "Red sample", "10.00", "10.00"),
        ]
        with self.assertRaises(ValueError):
            parse_invoice_rows(rows, {"1"})


class ConsolidationDraftTests(unittest.TestCase):
    def setUp(self):
        self.designs = [
            {"tab_number": "1", "order_design_id": "300", "artwork_id": "1001", "quantity": "1", "subtotal": "31.50"},
            {"tab_number": "2", "order_design_id": "301", "artwork_id": "1002", "quantity": "2", "subtotal": "63.00"},
        ]
        self.rows = [
            ["Design 1", "1", "2XL", "Navy | Front", "Example jacket", "$31.50", "$31.50"],
            ["Design 2", "1", "2XL", "Green | Front", "Example jacket", "$31.50", "$31.50"],
            ["Design 2", "1", "2XL", "Navy | Front", "Example jacket", "$31.50", "$31.50"],
        ]

    def test_draft_keeps_source_tab_color_size_and_cost(self):
        draft = build_draft(self.designs, self.rows)
        self.assertEqual([row["color"] for row in draft], ["Navy", "Green", "Navy"])
        self.assertEqual([row["order_design_id"] for row in draft], ["300", "301", "301"])
        self.assertEqual(draft[1]["size"], "2XL")
        self.assertEqual(draft[1]["print_spec"], "Front")
        self.assertEqual(draft[1]["unit_price"], "31.50")
        self.assertEqual([row["review_status"] for row in draft],
                         ["name_needed", "assignment_needed", "assignment_needed"])
        self.assertTrue(all(row["name_suggestion"] is None for row in draft))

    def test_draft_rejects_disagreement_with_saved_crm_tab(self):
        self.designs[0]["subtotal"] = "30.50"
        with self.assertRaisesRegex(ValueError, "disagree with CRM on tab 1"):
            build_draft(self.designs, self.rows)

    def test_selected_text_preserves_exact_text_after_studio_normalizes_url(self):
        studio_url = _studio_url("1001")
        driver = Mock(current_url=studio_url.removesuffix("%3D%3D"))
        driver.execute_script.return_value = "Ana-María  II"
        self.assertEqual(_read_selected_text(driver, studio_url), "Ana-María  II")

    def test_selected_text_refuses_wrong_artwork(self):
        driver = Mock(current_url=_studio_url("1002"))
        self.assertIsNone(_read_selected_text(driver, _studio_url("1001")))
        driver.execute_script.assert_not_called()


if __name__ == "__main__":
    unittest.main()
