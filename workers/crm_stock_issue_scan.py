"""Read stock shortages from the filtered CRM report's Automated Notes."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from os import environ
from pathlib import Path
import re
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit

from selenium.common.exceptions import StaleElementReferenceException, TimeoutException, WebDriverException
from selenium.webdriver.support.ui import WebDriverWait

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation_runtime import RESULT_FILE, safe_driver_quit, safe_get_with_partial_load, write_result_payload, write_status_payload
from crm_auto_splitter import SplitterError
from crm_order_goods import AUTOMATED_NOTES_STOCK_ISSUE_TEXT
from crm_push_back_813 import NOTE_CARDS_SCRIPT, NOTE_HEADER, NOTE_SECTION, read_notes
from crm_validate_address import PROFILE_PATH, _build_crm_session_driver, _order_scope, _wait_for_order_scope, login_if_needed
from runtime_paths import STATE_DIR
from stock_issue_data import CRM_SCAN_SUGGESTION, affected_stock, record_scan


AUTOMATION = "Stock Issue Scan"
REPORT_URL = "https://crm2.legacy.printfly.com/report/967"
REPORT_FILTERS = [
    ("_filterForm", "1"), ("sortColumn", "addressValidated"), ("sortDir", "desc"),
    ("stockOrdered", "false"), ("blank", "false"),
    ("fulfillmentDate[low]", ""), ("fulfillmentDate[high]", ""),
    ("scheduledPrintDate[low]", "11/22/2022"), ("scheduledPrintDate[high]", ""),
    ("dateCreated[low]", ""), ("dateCreated[high]", ""), ("id[low]", ""), ("id[high]", ""),
    ("vendorName[]", ""), ("vendorName[]", "Mach 6 Manufacturing"),
    ("quantity[low]", ""), ("quantity[high]", "100"), ("tabs[low]", ""), ("tabs[high]", ""),
    ("printAreas[low]", ""), ("printAreas[high]", ""), ("inkColors[low]", ""), ("inkColors[high]", ""),
    ("productStyle", ""), ("productColorName", ""), ("productDescription", ""), ("productLabel", ""),
    ("shippingCharges[low]", "1"), ("shippingCharges[high]", ""),
    ("salesNotes", "do not have available inventory"), ("artNotes", ""), ("productionNotes", ""),
    ("inventoryItemPrice[low]", ""), ("inventoryItemPrice[high]", ""),
    ("salePricePerPiece[low]", ""), ("salePricePerPiece[high]", ""), ("balance[low]", ""), ("balance[high]", ""),
    ("orderTotal[low]", ""), ("orderTotal[high]", ""),
    ("fulfillmentDateBuffer[low]", ""), ("fulfillmentDateBuffer[high]", ""), ("_orderIds", ""),
]
REPORT_PAGE = r"""
const table = document.getElementById('report-table');
if (!table || document.readyState === 'loading') return null;
const ids = new Set();
for (const row of table.querySelectorAll('tbody tr:not(.image-preview)')) {
  const id = row.dataset.id;
  if (/^[0-9]{7}$/.test(id || '')) {
    ids.add(id);
    continue;
  }
  for (const link of row.querySelectorAll('a[href]')) {
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin) continue;
    const route = /^\/app\/?$/.test(url.pathname) ? url.hash.replace(/^#!?/, '').split('?')[0] : url.pathname;
    const match = route.match(/^\/order\/([0-9]{7})\/?$/);
    if (match) ids.add(match[1]);
  }
}
const next = Array.from(document.querySelectorAll('a[rel~="next"], .pagination a[href]')).find(link => {
  const label = `${link.getAttribute('aria-label') || ''} ${link.textContent}`.trim();
  return !link.closest('.disabled, [aria-disabled="true"]') &&
    (link.relList.contains('next') || link.closest('.next, .pagination .active + li') || /^next\b|^[›»>]$/i.test(label));
});
return {ids: [...ids], next: next?.href || ''};
"""
PRODUCTS = r"""
if (String(r.id) !== arguments[0]) return null;
const active = row => row && String(row.crudAction).toLowerCase() !== 'd';
return (r.designs || []).filter(active).flatMap(design => (design.designItems || []).filter(active).flatMap(item => {
  const products = Number(item.isStyleSub) === 1 ? (item.styleSubs || []).filter(active) : [item];
  return products.map(product => [product.style, product.colorName || product.color,
    product.ourLabel || product.label || product.description || '']);
}));
"""
NO_AUTOMATED_NOTES = r"""
if (String(r.id) !== arguments[0] || r.automatedSalesNotes || s.editMode || s.savingOrder) return false;
const sales = document.querySelector('#order-notes-sales-notes [ng-if*="isViewingAutomatedSalesNotes() === false"]');
// CRM omits the toggle when its Automated Notes field is empty.
return !!sales?.getClientRects().length && Array.from(sales.childNodes).some(node =>
  node.nodeType === Node.COMMENT_NODE && node.nodeValue.trim() === 'ngIf: order.getResource().automatedSalesNotes');
"""
SAVED_AUTOMATED_NOTES = NOTE_CARDS_SCRIPT + r"""
if (String(r.id) !== arguments[0] || s.editMode || s.savingOrder ||
    typeof r.automatedSalesNotes !== 'string' || !r.automatedSalesNotes.trim() ||
    typeof s.$eval !== 'function') return null;
try {
  // Use CRM's note formatting without displaying the notes or changing the order.
  const html = s.$eval('order.getResource().automatedSalesNotes | newLines | noteFormat');
  const template = document.createElement('template');
  template.innerHTML = String(html ?? '');
  const cards = readNoteCards(template.content);
  return cards.length && cards.every(card => card.author && card.text) ? cards : null;
} catch {
  return null;
}
"""


def _open_crm_page(driver, url, label, *, token=False):
    driver.switch_to.default_content()

    def open_page():
        if token:
            driver.get(url)
        else:
            safe_get_with_partial_load(driver, url, label)
        expected, landed = urlsplit(url), urlsplit(driver.current_url)
        if (landed.scheme, landed.netloc) != (expected.scheme, expected.netloc):
            raise ValueError("CRM redirected the scan away from its report host.")

    open_page()
    if login_if_needed(driver):
        open_page()


def report_orders(driver):
    _open_crm_page(driver, REPORT_URL, "CRM stock issue report")
    token = driver.execute_script("""
        const filter = [...document.forms].find(form => form.querySelector('[name="salesNotes"]'));
        return filter?.querySelector('input[name="_token"]')?.value || '';
    """)
    filters = REPORT_FILTERS + ([("_token", token)] if token else [])
    filter_keys = {key for key, _ in filters} | {"_token"}
    base = urlsplit(REPORT_URL)
    url = REPORT_URL + "?" + urlencode(filters)
    visited, orders = set(), {}
    while url not in visited:
        visited.add(url)
        _open_crm_page(driver, url, "Filtered CRM stock issue report", token=bool(token))
        page = WebDriverWait(driver, 15).until(lambda browser: browser.execute_script(REPORT_PAGE))
        orders.update(dict.fromkeys(page["ids"]))
        if not page["next"]:
            return list(orders)
        next_page = urlsplit(page["next"])
        if (next_page.scheme, next_page.netloc, next_page.path.rstrip("/")) != (base.scheme, base.netloc, base.path):
            raise ValueError("The next page moved outside the CRM stock issue report.")
        page_params = [(key, value) for key, value in parse_qsl(next_page.query, keep_blank_values=True)
                       if key not in filter_keys]
        url = REPORT_URL + "?" + urlencode(filters + page_params)
    raise ValueError("CRM returned a repeated page in the stock issue report.")


def shortages(cards, products):
    def key(style, color):
        return tuple(" ".join(str(value or "").casefold().split()) for value in (style, color))

    descriptions = {key(style, color): description
                    for style, color, description in products}
    items = []
    unreadable = False
    for card in cards:
        if card["author"].casefold() != "auto ordering":
            continue
        note = " ".join(card["text"].split())
        header = NOTE_HEADER.match(note) or re.match(r"^unable to order stock\s+-\s+", note, re.I)
        if not header:
            unreadable |= AUTOMATED_NOTES_STOCK_ISSUE_TEXT in note.casefold()
            continue
        parts = NOTE_SECTION.split(note[header.end():])
        for reason, labels in zip(parts[1::2], parts[2::2]):
            if reason.casefold() != AUTOMATED_NOTES_STOCK_ISSUE_TEXT:
                continue
            for label in labels.strip(" .,;").split(","):
                match = re.fullmatch(r"([\w.+/-]+)\s+-\s+(.+)\s+-\s+([\w ./+()'-]+)", label.strip())
                if match:
                    style, color, size = match.groups()
                    description = descriptions.get(key(style, color), "")
                    items.append(affected_stock({"style": style, "color": color, "description": description},
                                                CRM_SCAN_SUGGESTION, sizes=[size]))
                else:
                    unreadable = True
    return items, unreadable


def _needs_review(order_id, message):
    return {"order_id": order_id, "function_label": AUTOMATION, "success": False,
            "status": "Needs review", "message": message}


def _read_order_notes(driver, order_id):
    return read_notes(
        driver,
        confirmed_empty=lambda page: _order_scope(page, NO_AUTOMATED_NOTES, order_id),
        saved_cards=lambda page: _order_scope(page, SAVED_AUTOMATED_NOTES, order_id),
    )


def scan_orders(driver, state_dir, order_ids=None):
    orders = order_ids
    if orders is None:
        write_status_payload(AUTOMATION, "Opening CRM report 967.", stage="loading_report")
        orders = report_orders(driver)
    scanned, added = 0, 0
    failures = []
    report = urlsplit(REPORT_URL)
    for index, order_id in enumerate(orders):
        write_status_payload(AUTOMATION, f"Reading Automated Notes for order {order_id}.", stage="reading_notes",
                             order_id=order_id, current=index, total=len(orders))
        failure_message = "The CRM order page could not be opened."
        try:
            order_url = f"{report.scheme}://{report.netloc}/order/{order_id}"
            _open_crm_page(driver, order_url, f"CRM order {order_id}")
            failure_message = "The CRM order did not finish loading or its identity could not be verified."
            _wait_for_order_scope(driver, order_id)
            failure_message = "Sales Notes > Automated Notes could not be read on the loaded CRM order."
            try:
                cards = _read_order_notes(driver, order_id)
            except (TimeoutException, StaleElementReferenceException):
                _open_crm_page(driver, order_url, f"CRM order {order_id} Automated Notes recovery")
                _wait_for_order_scope(driver, order_id)
                cards = _read_order_notes(driver, order_id)
            failure_message = "The CRM order or its products could not be verified after reading Automated Notes."
            products = _order_scope(driver, PRODUCTS, order_id)
            if products is None:
                raise ValueError("The CRM order identity changed.")
        except (SplitterError, RuntimeError, ValueError, WebDriverException):
            failures.append(_needs_review(order_id, failure_message))
            continue
        items, unreadable = shortages(cards, products)
        added += record_scan(state_dir, order_id, items, datetime.now(timezone.utc).isoformat())
        scanned += 1
        if unreadable:
            failures.append(_needs_review(order_id, "One or more shortages in Automated Notes could not be parsed."))
    entries = "entry" if added == 1 else "entries"
    message = f"Scanned {scanned} of {len(orders)} CRM orders. Added {added} affected size {entries}."
    if failures:
        message += " 1 order needs review." if len(failures) == 1 else f" {len(failures)} orders need review."
    return not failures, message, {"order_details": failures, "scanned_count": scanned, "added_count": added}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("order_ids", nargs="*", help="Retry these seven-digit CRM orders directly.")
    args = parser.parse_args()
    if any(not re.fullmatch(r"[0-9]{7}", order_id) for order_id in args.order_ids):
        parser.error("Order IDs must contain exactly seven digits.")
    order_ids = list(dict.fromkeys(args.order_ids)) or None
    driver = None
    try:
        driver = _build_crm_session_driver(PROFILE_PATH, headless_mode=environ.get("AUTOMATION_HEADLESS") != "0",
                                           profile_label=AUTOMATION)
        success, message, details = scan_orders(driver, STATE_DIR, order_ids)
    except (OSError, RuntimeError, ValueError, WebDriverException) as error:
        success, details = False, {}
        message = f"CRM stock issue scan stopped while reading the report or saving results ({type(error).__name__})."
    finally:
        safe_driver_quit(driver, profile_path=PROFILE_PATH)
    write_result_payload(AUTOMATION, Path(__file__).name, success, message, details, result_file=RESULT_FILE)
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
