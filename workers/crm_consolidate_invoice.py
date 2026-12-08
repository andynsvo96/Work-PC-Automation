"""Read and reconcile the line items displayed by CRM's View Invoice page."""

from dataclasses import dataclass
from decimal import Decimal
import re


INVOICE_HEADERS = (
    "Design Name", "Qty", "Size", "Item Color & Spec",
    "Item Description", "Price/Piece", "Subtotal",
)
DESIGN_LABEL = re.compile(r"Design\s+([1-9][0-9]*)(?::.*)?", re.IGNORECASE)
MONEY = re.compile(r"\$?([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\.[0-9]{2}")


@dataclass(frozen=True)
class InvoiceRow:
    design_number: str
    quantity: int
    size: str
    color: str
    item_description: str
    print_spec: str
    unit_price: Decimal
    subtotal: Decimal


def _read_money(value):
    if not MONEY.fullmatch(value):
        raise ValueError("Invoice price is missing or unreadable.")
    return Decimal(value.removeprefix("$").replace(",", ""))


def parse_invoice_rows(rows, expected_design_numbers):
    """Parse the invoice body rows and require coverage of every active CRM tab."""
    items = []
    for row in rows:
        if len(row) != len(INVOICE_HEADERS) or any(not isinstance(cell, str) for cell in row):
            raise ValueError("An invoice row has an unexpected layout.")
        design, quantity, size, color_and_spec, description, price, subtotal = (
            " ".join(cell.split()) for cell in row
        )
        match = DESIGN_LABEL.fullmatch(design)
        color, _, print_spec = color_and_spec.partition("|")
        if not match or not re.fullmatch(r"[1-9][0-9]*", quantity) or not all((size, color.strip(), description)):
            raise ValueError("An invoice row has an unreadable design, garment, size, or quantity.")
        design_number = match[1]
        piece_count = int(quantity)
        unit_price = _read_money(price)
        line_subtotal = _read_money(subtotal)
        if unit_price * piece_count != line_subtotal:
            raise ValueError(f"Invoice design {design_number} has an inconsistent line subtotal.")
        items.append(InvoiceRow(
            design_number, piece_count, size, color.strip(), description,
            print_spec.strip(), unit_price, line_subtotal,
        ))

    actual = {item.design_number for item in items}
    expected = {str(number) for number in expected_design_numbers}
    if not actual or actual != expected:
        raise ValueError("Invoice design numbers do not match the active CRM tabs.")
    return items
