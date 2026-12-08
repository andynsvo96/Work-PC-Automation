"""Build a single-order Auto-Consolidate draft without changing CRM."""

import argparse
from base64 import b64encode
from collections import Counter
from dataclasses import asdict
from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.support.ui import WebDriverWait

WORKERS_DIR = str(Path(__file__).resolve().parent)
if WORKERS_DIR not in sys.path:
    sys.path.insert(0, WORKERS_DIR)
from _bootstrap import ensure_project_root_on_path

ensure_project_root_on_path()

from automation_runtime import (
    ChromeDriverPolicyError,
    safe_driver_quit,
    safe_get_with_partial_load,
    write_result_payload,
    write_status_payload,
)
from runtime_paths import GENERATED_PROFILES_DIR, ensure_runtime_dirs, result_file
from workers.crm_consolidate_invoice import INVOICE_HEADERS, parse_invoice_rows
from workers.crm_studio_text_target import RECORD_REFERENCE, dismiss_active_order_notice, select_reference_position

AUTOMATION_NAME = "crm.auto_consolidate"
STUDIO_HOST = "www.rushordertees.com"
ORDER_DESIGNS_SCRIPT = """
if (String(r.id) !== arguments[0] || s.editMode || s.saving || s.savingOrder) return null;
return (r.designs || []).flatMap((design, index) => {
    if (!design || String(design.crudAction).toLowerCase() === 'd') return [];
    const sums = s.order.getDesignSums(design);
    const subtotal = sums?.pricePerPiece;
    const readableTotal = (typeof subtotal === 'number' || typeof subtotal === 'string' && subtotal.trim())
        && Number.isFinite(Number(subtotal));
    return [{
        tab_number: String(index + 1),
        order_design_id: String(design.id || ''),
        artwork_id: String(design.designId || ''),
        quantity: String(sums?.quantity ?? ''),
        subtotal: readableTotal ? Number(subtotal).toFixed(2) : ''
    }];
});
"""
INVOICE_ROWS_SCRIPT = r"""
const [orderId, headers] = arguments;
const clean = text => text.replace(/\s+/g, ' ').trim();
const orderNumber = new RegExp('\\bOrder\\s*#\\s*' + orderId + '\\b', 'i');
if (!orderNumber.test(document.body?.innerText ?? '')) return null;
const matchingTables = Array.from(document.querySelectorAll('table'))
    .map(table => Array.from(table.rows, row => Array.from(row.cells, cell => clean(cell.innerText))))
    .filter(rows => rows.some(row => JSON.stringify(row) === JSON.stringify(headers)));
if (matchingTables.length !== 1) return null;
const rows = matchingTables[0];
return rows.slice(rows.findIndex(row => JSON.stringify(row) === JSON.stringify(headers)) + 1);
"""
SELECTED_TEXT_SCRIPT = r"""
const heading = document.body?.innerText.split('\n').some(line => line.trim() === 'Edit Your Text');
if (!heading) return null;
const fields = Array.from(document.querySelectorAll('textarea[placeholder], input[placeholder]'))
    .filter(field => /^Begin Typing[.\u2026]*$/.test(field.placeholder) && field.getClientRects().length
          && getComputedStyle(field).visibility === 'visible');
return fields.length === 1 && fields[0].value.trim() ? fields[0].value : null;
"""


def _is_rushordertees_page(url, path_prefix):
    page = urlsplit(url)
    return (
        page.scheme == "https"
        and page.netloc == STUDIO_HOST
        and page.path.startswith(path_prefix)
    )


def _studio_url(artwork_id):
    encoded = b64encode(artwork_id.encode("ascii")).decode("ascii")
    return f"https://{STUDIO_HOST}/design/?{urlencode({'design': encoded})}"


def build_draft(designs, invoice_rows):
    """Tie each invoice row to its CRM tab and leave its personalization unconfirmed."""
    if not designs or len(designs) < 2:
        raise ValueError("Auto-Consolidate needs at least two active design tabs.")
    if any(not re.fullmatch(r"[1-9][0-9]*", design[key])
           for design in designs for key in ("order_design_id", "artwork_id", "tab_number")):
        raise ValueError("A CRM tab is missing its saved tab or artwork ID.")
    by_number = {design["tab_number"]: design for design in designs}
    if len(by_number) != len(designs) or len({design["order_design_id"] for design in designs}) != len(designs):
        raise ValueError("CRM returned duplicate source tabs.")
    items = parse_invoice_rows(invoice_rows, by_number)
    counts = Counter()
    subtotals = Counter()
    for item in items:
        counts[item.design_number] += item.quantity
        subtotals[item.design_number] += item.subtotal
    for design in designs:
        number = design["tab_number"]
        if (
            not re.fullmatch(r"[1-9][0-9]*", design["quantity"])
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", design["subtotal"])
            or int(design["quantity"]) != counts[number]
            or Decimal(design["subtotal"]) != subtotals[number]
        ):
            raise ValueError(f"Invoice quantities or prices disagree with CRM on tab {number}.")

    rows = []
    for item in items:
        design = by_number[item.design_number]
        row = asdict(item)
        row.update(
            order_design_id=design["order_design_id"],
            studio_url=_studio_url(design["artwork_id"]),
            unit_price=str(item.unit_price),
            subtotal=str(item.subtotal),
            name_suggestion=None,
            review_status="name_needed" if counts[item.design_number] == 1 else "assignment_needed",
        )
        rows.append(row)
    return rows


def _is_expected_studio(driver, studio_url):
    current_url = driver.current_url
    if not _is_rushordertees_page(current_url, "/design/"):
        return False
    current_design = [value.rstrip("=") for value in parse_qs(urlsplit(current_url).query).get("design", [])]
    expected_design = [value.rstrip("=") for value in parse_qs(urlsplit(studio_url).query).get("design", [])]
    return bool(expected_design) and current_design == expected_design


def _read_selected_text(driver, studio_url):
    if _is_expected_studio(driver, studio_url):
        return driver.execute_script(SELECTED_TEXT_SCRIPT)
    return None


def _capture_names(driver, rows, report_progress):
    reference = None
    reference_group = None
    for row in rows:
        if row["review_status"] != "name_needed":
            continue
        studio_url = row["studio_url"]
        safe_get_with_partial_load(driver, studio_url, "Design Studio artwork for Auto-Consolidate")
        if not _is_expected_studio(driver, studio_url):
            continue
        group = (row["item_description"], row["print_spec"])
        if reference and row["print_spec"] and group == reference_group:
            report_progress(f"Tab {row['design_number']}: checking the selected name position.")
            if select_reference_position(driver, reference, lambda browser: _is_expected_studio(browser, studio_url)):
                try:
                    name = WebDriverWait(driver, 4).until(lambda browser: _read_selected_text(browser, studio_url))
                except TimeoutException:
                    pass
                else:
                    row.update(name_suggestion=name, review_status="name_unconfirmed")
                    continue
        dismiss_active_order_notice(driver)
        driver.execute_script(RECORD_REFERENCE)
        report_progress(f"Tab {row['design_number']}: select the name lettering in Design Studio.")
        try:
            name = WebDriverWait(driver, 45).until(lambda browser: _read_selected_text(browser, studio_url))
        except TimeoutException:
            continue
        row.update(name_suggestion=name, review_status="name_unconfirmed")
        if not reference:
            reference = driver.execute_script("return window.__crmConsolidateTarget || null;")
            reference_group = group


def scan_order(driver, order_id, *, read_names=False, report_progress=print):
    from workers import crm_auto_splitter as crm
    from workers.crm_sleeve_prints import SleevePrintsError, _capture_view_invoice_link

    designs = crm._order_scope(driver, ORDER_DESIGNS_SCRIPT, order_id)
    if not designs or len(designs) < 2:
        raise ValueError("Load a saved CRM order with at least two active design tabs.")
    try:
        invoice_url = _capture_view_invoice_link(driver)
    except SleevePrintsError:
        raise ValueError("CRM did not expose a verifiable View Invoice link.") from None
    if not _is_rushordertees_page(invoice_url, "/order-invoice/"):
        raise ValueError("CRM did not provide a RushOrderTees View Invoice link.")

    crm_tab = driver.current_window_handle
    driver.switch_to.new_window("tab")
    try:
        safe_get_with_partial_load(driver, invoice_url, "View Invoice for Auto-Consolidate")
        try:
            invoice_rows = WebDriverWait(driver, 20).until(
                lambda browser: _is_rushordertees_page(browser.current_url, "/order-invoice/")
                and browser.execute_script(INVOICE_ROWS_SCRIPT, order_id, INVOICE_HEADERS)
            )
        except TimeoutException:
            raise ValueError("The invoice table could not be verified for this order.") from None
        rows = build_draft(designs, invoice_rows)
        if read_names:
            _capture_names(driver, rows, report_progress)
        return rows
    finally:
        driver.close()
        driver.switch_to.window(crm_tab)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Prepare a read-only Auto-Consolidate roster.")
    parser.add_argument("order_id", help="Seven-digit CRM order number")
    parser.add_argument("--read-names", action="store_true", help="Read the selected text layer in each Design Studio")
    parser.add_argument("--result-file", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[0-9]{7}", args.order_id):
        parser.error("order_id must contain exactly seven digits")

    from workers import crm_auto_splitter as crm

    ensure_runtime_dirs()
    draft_path = args.result_file or result_file(f"crm_consolidate_{args.order_id}_{uuid4().hex}.json")
    details = {"dry_run": True, "order_id": args.order_id}

    def report_progress(message):
        print(message, flush=True)
        if args.result_file:
            write_status_payload(AUTOMATION_NAME, message, stage="studio", order_id=args.order_id)

    try:
        with tempfile.TemporaryDirectory(prefix="crm_consolidate_", dir=GENERATED_PROFILES_DIR) as profile:
            driver = crm._build_splitter_driver(profile, visible=True)
            try:
                order_url = crm._order_url(order_id=args.order_id)
                safe_get_with_partial_load(driver, order_url, "CRM order for Auto-Consolidate")
                crm._handle_login_if_needed(driver, order_url, login_wait_seconds=120)
                crm._wait_for_order_scope(driver, order_id=args.order_id)
                details["report"] = scan_order(driver, args.order_id, read_names=args.read_names, report_progress=report_progress)
            finally:
                safe_driver_quit(driver, profile_path=profile)
        success = True
        message = f"Prepared {len(details['report'])} draft rows for order {args.order_id}. Review against the source designs."
    except ValueError as error:
        success = False
        message = str(error)
    except (OSError, ChromeDriverPolicyError, WebDriverException, crm.SplitterError):
        success = False
        message = "Auto-Consolidate could not read the CRM order or open its browser. Check the CRM session and try again."

    write_result_payload(AUTOMATION_NAME, "crm_auto_consolidate.py", success, message, details, result_file=draft_path)
    print(json.dumps({"success": success, "message": message, "draft_file": draft_path}))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
