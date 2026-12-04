"""Preview or send one customer email for selected stock issues on one CRM order."""

import argparse
import hashlib
from html import escape, unescape
import json
import os
from pathlib import Path
import re
import sys

if __package__:
    from ._bootstrap import ensure_project_root_on_path
else:
    from _bootstrap import ensure_project_root_on_path

ensure_project_root_on_path()

from process_locks import exclusive_process_lock
from runtime_paths import STATE_DIR
from salesforce_email_html import clean_email_html
from salesforce_templates import STOCK_ISSUE_COMBINED_TEMPLATE_NAME, default_template_store
from salesforce_templates import fill_stock_reachout_copy
from stock_issue_data import affected_stock, find_reachout_conflict
from workers import crm_stock_issue_color as color
from workers import crm_stock_issue_extension as extension
from workers import crm_stock_issue_item as item
from workers import crm_stock_issue_size as size
from workers import crm_stock_swap as swap
from workers import salesforce_activity_confirmation as confirmation
from workers import salesforce_template_composer as composer


shared = swap.shared
AUTOMATION_KEY = "stock_issue_reachout"
AUTOMATION_NAME = "crm.stock_issue_reachout"
LABELS = {
    "extension": "Extension Required",
    "color": "Suggest Different Color",
    "size": "Suggest Different Size",
    "item": "Suggest Different Item",
    "swap": "Stock Swap",
}
TEMPLATE_NAMES = {
    "extension": extension.SALESFORCE_TEMPLATE,
    "color": color.SALESFORCE_TEMPLATE,
    "size": size.SALESFORCE_TEMPLATE,
    "item": item.STOCK_ISSUE_ITEM_TEMPLATE_NAME,
    "swap": swap.STOCK_SWAP_TEMPLATE_NAME,
}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _product_key(product):
    return tuple(product[key].casefold() for key in ("style", "color"))


def _size_keys(sizes):
    return {item._size_key(label) for label in sizes if label}


def _normalize_swap(raw):
    if not isinstance(raw, dict):
        raise ValueError("Select a verified Stock Swap.")
    record = {
        "selection": extension._positive_integer(raw.get("selection"), label="Verified swap", maximum=1000),
        "design": extension._clean_text(raw.get("design"), field="design", maximum=180, required=False),
    }
    for side in ("stock", "product"):
        product = raw.get(side)
        if not isinstance(product, dict) or not isinstance(product.get("quantities"), dict):
            raise ValueError("Select a verified Stock Swap with its quantities.")
        quantities = {
            extension._clean_text(label, field="size", maximum=80, required=False):
            extension._positive_integer(count, label="Stock Swap quantity", maximum=1_000_000)
            for label, count in product["quantities"].items()
        }
        ordered = product.get("ordered_sizes")
        if not isinstance(ordered, list) or len(ordered) > 20 or not quantities or len(quantities) > 20:
            raise ValueError("Stock Swap sizes could not be read.")
        record[side] = {
            field: extension._clean_text(product.get(field), field=field, maximum=limit)
            for field, limit in (("style", 40), ("color", 80), ("description", 180))
        } | {
            "ordered_sizes": [extension._clean_text(label, field="size", maximum=80) for label in ordered],
            "quantities": quantities,
        }
    return record


def _issue_stock(issue):
    if issue["kind"] == "swap":
        for record in issue["swaps"]:
            for side in ("stock", "product"):
                product = record[side]
                yield product, _size_keys(swap._affected_sizes(product))
    else:
        for product in issue["products"]:
            yield product, _size_keys(product["affected_sizes"])


def _check_assignments(issues):
    assigned = {}
    for issue in issues:
        kind = issue["kind"]
        for product, sizes in _issue_stock(issue):
            previous = assigned.setdefault(_product_key(product), {})
            for other, other_sizes in previous.items():
                if other != kind and (not sizes or not other_sizes or sizes & other_sizes):
                    raise ValueError(f"{product['style']} in {product['color']} has a size assigned to both "
                                     f"{LABELS[other]} and {LABELS[kind]}.")
            if kind not in previous:
                previous[kind] = sizes
            else:
                previous[kind] = previous[kind] | sizes if previous[kind] and sizes else set()


def normalize_request(data):
    raw = data.get("issues") if isinstance(data, dict) else None
    if not isinstance(raw, list) or not 1 <= len(raw) <= len(LABELS):
        raise ValueError("Choose at least one stock issue.")
    issues = {}
    for issue in raw:
        kind = issue.get("kind") if isinstance(issue, dict) else None
        if not isinstance(kind, str) or kind not in LABELS or kind in issues:
            raise ValueError("Choose each stock issue once.")
        if kind == "swap":
            swaps = issue.get("swaps")
            if not isinstance(swaps, list) or not 1 <= len(swaps) <= 100:
                raise ValueError("Choose which verified Stock Swaps to mention.")
            selected = [_normalize_swap(record) for record in swaps]
            request = {"swaps": list({_digest(record): record for record in selected}.values())}
        else:
            products = issue.get("products")
            if kind == "item":
                request = item.normalize_request(None, products)
            elif kind == "extension":
                request = extension.normalize_request(issue.get("days"), products)
            elif kind == "color":
                request = color.normalize_request(issue.get("colors"), products)
            else:
                request = size.normalize_request(issue.get("sizes"), products)
            for product in request["products"]:
                if (not product["design_item_ids"] or product["total_quantity"] is None
                        or not product.get("affected_sizes") or not product.get("available_sizes")
                        or not _size_keys(product["affected_sizes"]) <= _size_keys(product["available_sizes"])):
                    raise ValueError("Each selected product needs a saved CRM ID, quantity, and affected sizes.")
                if kind == "item" and not product.get("replacement_product"):
                    raise ValueError("Enter a suggested replacement for every selected item.")
        issues[kind] = {"kind": kind, **request}
    ordered = [issues[kind] for kind in LABELS if kind in issues]
    _check_assignments(ordered)
    return {"issues": ordered}


def _size_label(sizes):
    return extension._extension_size_text({"affected_sizes": sizes}, summarize_all_sizes=False).strip()


def _extension_scope(product, issues):
    selected = _size_keys(product["affected_sizes"])
    ordered = _size_keys(product["available_sizes"])
    other = set()
    key = _product_key(product)
    for issue in issues:
        if issue["kind"] != "extension":
            for record, sizes in _issue_stock(issue):
                if _product_key(record) == key:
                    other.update(sizes)
                    ordered.update(_size_keys(record.get("ordered_sizes", [])))
    if selected == ordered and len(ordered) > 1:
        return "in all ordered sizes"
    if selected < ordered and (ordered - selected) <= other:
        if len(selected) == 1:
            return f"in the remaining size, {extension._format_size_name(product['affected_sizes'][0])}"
        return "in all other ordered sizes"
    return _size_label(product["affected_sizes"])


def _options(issue):
    if issue["kind"] == "color":
        return color.format_suggested_colors(issue["colors"])
    return size.format_suggested_sizes(issue["sizes"])


def _stock_name(product):
    return f"{product['style']} {product['color']} {product['description']}"


def _combined_sections(issues, *, customer_facing=False, copy=None):
    copy = copy or {}
    groups = {}
    for issue in sorted(issues, key=lambda issue: issue["kind"] == "extension"):
        kind = issue["kind"]
        if kind == "swap":
            for record in issue["swaps"]:
                stock, replacement = record["stock"], record["product"]
                count = sum(stock["quantities"].values())
                units = "unit" if count == 1 else "units"
                scope = _size_label(swap._affected_sizes(stock))
                affected = f"{count} {units}" + (f" {scope}" if scope else "")
                replacement_text = swap._product_label(replacement)
                line = (fill_stock_reachout_copy(copy, kind, swapped_units=affected, replacement=replacement_text)
                        if customer_facing else f"We replaced {affected} with {replacement_text}.")
                groups.setdefault(_stock_name(stock), []).append(line)
            continue
        for product in issue["products"]:
            lines = groups.setdefault(_stock_name(product), [])
            if kind == "extension":
                days = issue["days"]
                unit = "day" if days == 1 else "days"
                business_days = f"{days} additional business {unit}"
                scope = _extension_scope(product, issues)
                lines.append(fill_stock_reachout_copy(copy, kind, business_days=business_days, affected_sizes=scope)
                             if customer_facing else f"We need {business_days} to fulfill this item {scope}.")
            else:
                affected = _size_label(product["affected_sizes"])
                suggestion = product["replacement_product"] if kind == "item" else _options(issue)
                if customer_facing:
                    lines.append(fill_stock_reachout_copy(copy, kind, affected_sizes=affected, suggestion=suggestion))
                    continue
                action = (f"offer {suggestion} as a replacement" if kind == "item" else
                          f"offer {suggestion} as an alternative {kind}")
                lines.append(f"This item is unavailable {affected}. We can {action}.")
    return groups


_TOKEN = re.compile(r"\[[A-Z][A-Z0-9_-]*\]", re.IGNORECASE)
_ANCHOR = re.compile(r"<a\b[^>]*>(.*?)</a\s*>", re.IGNORECASE | re.DOTALL)
_STOCK_SENTENCE = re.compile(
    r"(\[STOCK\](?:\s|&nbsp;|</?[^>]+>)*)\b(?:is|are)\s+currently\s+out\s+of\s+stock\b", re.I)


def _single_values(order_id, issue):
    kind = issue["kind"]
    if kind == "swap":
        return swap.placeholder_values(order_id, issue["swaps"])
    stock = extension._natural_join([
        extension._format_stock_product(product, summarize_all_sizes=(kind == "extension"))
        for product in issue["products"]
    ])
    if kind == "item":
        return item.placeholder_values(order_id, issue)
    if kind == "extension":
        return {"[STOCK]": stock, "[DAYS]": str(issue["days"])}
    return {"[STOCK]": stock, f"[{kind.upper()}]": _options(issue)}


def _email_text(value):
    return escape(value).replace("\n", "<br>")


def render_preview(order_id, request, *, store=None):
    issues = request["issues"]
    multiple = len(issues) > 1
    kind = issues[0]["kind"]
    store = store or default_template_store()
    template = store.get_template(STOCK_ISSUE_COMBINED_TEMPLATE_NAME if multiple else TEMPLATE_NAMES[kind])
    subject = template["subject"]
    if not shared._subject_has_order_placeholder(subject):
        raise ValueError("Keep [ORDER-NUMBER] in the Salesforce email title.")
    subject = shared.LEGACY_PLACEHOLDER_RE.sub(order_id, shared.ORDER_NUMBER_PLACEHOLDER_RE.sub(order_id, subject))
    body = clean_email_html(template["body_html"])
    if multiple:
        copy = template.get("stock_reachout_copy", {})
        groups = _combined_sections(issues, customer_facing=True, copy=copy)
        section = "".join(f"<p><strong>{escape(product)}</strong></p>"
                          + "".join(f"<p>{_email_text(line)}</p>" for line in lines)
                          for product, lines in groups.items())
        if body.count("[STOCK-ISSUES]") != 1 or body.count("[CUSTOMER-REPLY]") != 1:
            raise ValueError("Keep [STOCK-ISSUES] and [CUSTOMER-REPLY] once in the combined template body.")
        issue_block = r"<p(?:\s[^>]*)?>(?:\s|&nbsp;|<span\b[^>]*>|</span>)*\[STOCK-ISSUES\](?:\s|&nbsp;|<span\b[^>]*>|</span>)*</p>"
        body, count = re.subn(issue_block, lambda _match: section, body, flags=re.I)
        if count != 1:
            raise ValueError("Put [STOCK-ISSUES] in its own paragraph in the combined template.")
        kinds = {issue["kind"] for issue in issues}
        if "extension" not in kinds:
            reply_key = "reply_suggestions"
        elif kinds & {"color", "size", "item"}:
            reply_key = "reply_mixed"
        else:
            reply_key = "reply_extension"
        body = body.replace("[CUSTOMER-REPLY]", _email_text(fill_stock_reachout_copy(copy, reply_key)))
    else:
        values = {key: value for key, value in _single_values(order_id, issues[0]).items()
                  if key != "[ORDER-NUMBER]"}
        if not all(re.search(re.escape(token), body, flags=re.I) for token in values):
            raise ValueError(f"Keep {' and '.join(values)} in the {LABELS[kind]} template body.")
        body = _ANCHOR.sub(lambda m: m[1] if any(token in m[1].upper() for token in values) else m[0], body)
        if kind in {"size", "color"}:
            body = _STOCK_SENTENCE.sub(r"\1 cannot currently be supplied because of stock shortages", body)
        if kind == "extension":
            days = issues[0]["days"]
            unit = "day" if days == 1 else "days"
            body = re.sub(r"\[DAYS\]\s*-\s*business day\(s\)\s+extension",
                          f"extension of {days} business {unit}", body, flags=re.I)
            body = re.sub(r"\ba(?=\s+(?:<[^>]+>\s*)*extension of\b)", "an", body, flags=re.I)
        body = _TOKEN.sub(lambda m: escape(str(values[m[0].upper()]), quote=True)
                          if m[0].upper() in values else m[0], body)
    body = shared.ORDER_NUMBER_PLACEHOLDER_RE.sub(order_id, body)
    if _TOKEN.search(subject) or _TOKEN.search(unescape(body)):
        raise ValueError("The Salesforce email has an unresolved placeholder. Review Settings > Salesforce Template.")
    composer.validate_email_html(body)
    return {**template, "subject": subject, "body_html": body,
            "preview_id": _digest([order_id, request, subject, body])}


def read_verified_swaps(driver, order_id, current, *, login_wait_seconds=0):
    quote_id = str(current.get("quote_id") or "")
    if not re.fullmatch(r"[1-9]\d{0,11}", quote_id):
        raise ValueError("The saved order has no readable original quote ID.")
    quote_url = swap.QUOTE_URL.format(quote_id=quote_id)
    shared.safe_get_with_partial_load(driver, quote_url, f"Original quote for {order_id}")
    shared._login_to_crm_if_needed(driver, quote_url, login_wait_seconds=login_wait_seconds)
    original = swap._read_snapshot(driver, order_id, quote=True, quote_id=quote_id, account_id=current["account_id"])
    swaps = swap.find_swaps(original, current)
    order_url = shared.PROCESSOR_ORDER_URL_TEMPLATE.format(order_id=order_id)
    shared.safe_get_with_partial_load(driver, order_url, f"CRM order {order_id} verification")
    if swap._read_snapshot(driver, order_id) != current:
        raise ValueError("The saved order changed during the quote scan. Review it and scan again.")
    return [_normalize_swap({**record, "selection": index}) for index, record in enumerate(swaps, 1)]


def _history_items(issues):
    for issue in issues:
        kind = issue["kind"]
        if kind == "swap":
            for record in issue["swaps"]:
                yield affected_stock(record["stock"], swap._product_label(record["product"]),
                                     sizes=swap._affected_sizes(record["stock"])) | {"solution": LABELS[kind].capitalize()}
            continue
        for product in issue["products"]:
            if kind == "extension":
                suggestion = f"{issue['days']}-day extension"
            elif kind == "item":
                suggestion = product["replacement_product"]
            else:
                suggestion = _options(issue)
            yield affected_stock(product, suggestion) | {"solution": LABELS[kind].capitalize()}


def _prepare_email(driver, crm_handle, order_id, recipient, preview):
    shared._open_salesforce_account(driver, crm_handle, recipient, order_id=order_id)
    shared._verify_salesforce_email(driver, recipient)
    shared._click_salesforce_email(driver, recipient)
    shared._wait_for_email_composer(driver)
    shared._set_salesforce_from_orders(driver)
    draft = composer.fill_rendered_template(driver, preview)["state"]
    extension._verify_final_recipients(driver, recipient)
    return draft


def _send_email(driver, crm_handle, order_id, recipient, request, preview_id):
    order_dir = Path(STATE_DIR) / "stock_issue_reachouts" / order_id
    request_key = _digest(request)
    path = order_dir / f"{request_key}.json"
    scope = f"{AUTOMATION_KEY}:{request_key}"
    solution = LABELS[request["issues"][0]["kind"]] if len(request["issues"]) == 1 else "Combined stock reachout"
    stock_issue = {"solution": solution, "items": list(_history_items(request["issues"]))}
    assignments = [
        {"style": product["style"], "color": product["color"], "sizes": sorted(sizes)}
        for issue in request["issues"] for product, sizes in _issue_stock(issue)
    ]
    with exclusive_process_lock(order_dir / "send.lock", timeout=5,
                                timeout_message="Another stock reachout is being sent for this order."):
        previous = confirmation._load_receipt(path, order_id)
        if previous:
            if previous.get("recipient") != recipient.casefold() or not previous.get("subject"):
                raise ValueError("The recipient or previous stock reachout changed. Review Salesforce Activity.")
            confirmed = confirmation.previous_email_receipt(order_id, previous["subject"], recipient, receipt_scope=scope)
            if confirmed:
                return confirmed
        find_reachout_conflict(STATE_DIR, order_id, stock_issue, assignments=assignments, current=path)
        preview = render_preview(order_id, request)
        if preview["preview_id"] != preview_id:
            if len(request["issues"]) == 1:
                raise ValueError("The saved email template changed after queueing. Review it and queue the stock issue again.")
            raise ValueError("The reviewed email has changed. Preview it again before queueing another reachout.")
        if previous and previous.get("preview_id") != preview_id:
            raise ValueError("The previous stock reachout draft changed. Review Salesforce Activity.")
        if previous is None:
            confirmation._write_receipt(path, {"recipient": recipient.casefold(), "subject": preview["subject"],
                                               "preview_id": preview_id, "items": assignments,
                                               "confirmation_file": confirmation._receipt_path(
                                                   order_id, " ".join(preview["subject"].split()), recipient, scope).name})
        prepare = lambda: _prepare_email(driver, crm_handle, order_id, recipient, preview)
        draft = prepare()
        return confirmation.send_and_confirm(
            driver, order_id, draft["subject"], recipient, shared._click_salesforce_send_button,
            body=draft["body"], receipt_scope=scope, prepare_retry=prepare,
            stock_issue=stock_issue,
        )


def run(order_id, *, mode, visible=False, request=None, preview_id=""):
    order_id = shared._normalize_order_id(order_id)
    if mode == "send":
        request = normalize_request(request)
        if not re.fullmatch(r"[a-f0-9]{64}", preview_id):
            raise ValueError("The queued stock reachout is missing its email revision.")
    driver = shared._open_driver(visible=visible)
    result = {"order_id": order_id}
    stage = "stock_issue_reachout"

    def progress(key, message):
        nonlocal stage
        stage = key
        shared.write_status_payload(AUTOMATION_NAME, message, stage=stage, order_id=order_id)

    try:
        progress(stage, f"Reading saved stock on order {order_id}.")
        order_url = shared.PROCESSOR_ORDER_URL_TEMPLATE.format(order_id=order_id)
        shared.safe_get_with_partial_load(driver, order_url, f"CRM order {order_id}")
        shared._login_to_crm_if_needed(driver, order_url)
        current = swap._read_snapshot(driver, order_id)
        if mode == "scan":
            return True, "Verified the saved Stock Swaps.", {**result, "swaps": read_verified_swaps(driver, order_id, current)}
        crm_handle = driver.current_window_handle
        for issue in request["issues"]:
            if issue["kind"] == "swap":
                verified = {_digest(record) for record in read_verified_swaps(driver, order_id, current)}
                if any(_digest(record) not in verified for record in issue["swaps"]):
                    raise ValueError("A selected Stock Swap changed after review. Scan and preview it again.")
            else:
                item.verify_selected_stock(current, issue["products"])
        contact = shared._wait_for_crm_contact_info(driver, order_id=order_id)
        progress("salesforce_email", "Sending the reviewed stock reachout and checking Salesforce Activity.")
        salesforce = _send_email(driver, crm_handle, order_id, contact["email"], request, preview_id)
        result["salesforce"] = salesforce
        if salesforce.get("activity_verified") is not True:
            raise ValueError("Salesforce Activity did not confirm the stock reachout.")
        progress("sales_note", "Saving and verifying the stock reachout Sales Note.")
        driver.switch_to.window(crm_handle)
        shared.safe_get_with_partial_load(driver, order_url, f"CRM order {order_id} Sales Note")
        groups = _combined_sections(request["issues"])
        note = "\n".join(f"{product}: {' '.join(lines)}" for product, lines in groups.items()) + "\nEmailed"
        note_result = item._append_sales_note(driver, order_id, note)
        result["sales_note"] = note_result
        if any(issue["kind"] != "swap" for issue in request["issues"]):
            progress("slack", "Confirming the stock issue Slack notification.")
            result["slack"] = item._send_required_slack(order_id, delivery_key=f"{AUTOMATION_KEY}:{order_id}:{_digest(request)}")
            progress("crm_status", "Applying and verifying the stock issue status.")
            result["crm_status"] = item._apply_stock_issue_status(driver, order_id)
        return True, "Stock reachout complete.", result
    except Exception as exc:
        return False, str(exc), {**result, "failed_stage": stage}
    finally:
        shared.safe_driver_quit(driver, profile_path=shared._profile_path())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order-id", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--scan", action="store_true")
    mode.add_argument("--request-file", type=Path)
    parser.add_argument("--visible", action="store_true")
    args = parser.parse_args()
    try:
        if args.scan:
            ok, message, result = run(args.order_id, mode="scan", visible=args.visible)
        else:
            data = json.loads(args.request_file.read_text(encoding="utf-8"))
            ok, message, result = run(args.order_id, mode="send", visible=args.visible,
                                      request=data, preview_id=data.get("preview_id", ""))
    except Exception as exc:
        ok, message, result = False, str(exc), {"order_id": args.order_id}
    shared.write_result_payload(AUTOMATION_NAME, os.path.basename(__file__), ok, message, extra_fields=result)
    sys.exit(0 if ok else 1)
