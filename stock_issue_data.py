"""Local history of stock affected by confirmed outreach and CRM shortages."""

import json
from pathlib import Path
import re

from process_locks import exclusive_process_lock
from runtime_paths import write_json_atomically


EMAIL_CONFIRMATION_DIRECTORY = "extra_print_email_confirmations"
REACHOUT_RECEIPT_FIELD = "stock_issue_reachout"
HISTORY_FILENAME = "stock_issue_data.json"
CRM_SCAN_SUGGESTION = "Scanned from the CRM list"


def _text(value):
    return " ".join(str(value or "").split())


def affected_stock(product, suggestion, *, sizes=None):
    """Keep just the stock fields needed for the report."""
    if sizes is None:
        sizes = product.get("affected_sizes") or []
    return {
        "style": _text(product["style"]),
        "description": _text(product["description"]),
        "color": _text(product["color"]),
        "sizes": [_text(size) for size in sizes if _text(size)],
        "suggestion": _text(suggestion),
    }


def _size_key(label):
    key = label.casefold().strip()
    short = {"s": "small", "m": "medium", "l": "large", "os": "one size", "osfa": "one size fits all"}
    match = re.fullmatch(r"(x+|[1-9]\d*x)(s|l)", key)
    if match:
        prefix, base = match.groups()
        number = len(prefix) if prefix.startswith("x") else int(prefix[:-1])
        return f"{'x' if number == 1 else str(number) + 'x'}-{short[base]}"
    return short.get(key, key)


def _stock_key(item):
    return tuple(_text(item[key]).casefold() for key in ("style", "color"))


def _offer_key(item, solution):
    return (*_stock_key(item), _text(item.get("solution") or solution).casefold(),
            _text(item.get("suggestion")).casefold())


def _covers_update(previous, requested):
    for item in requested["items"]:
        offer = _offer_key(item, requested["solution"])
        matches = [old for old in previous["items"] if _offer_key(old, previous["solution"]) == offer]
        if any(not old["sizes"] for old in matches):
            continue
        covered = {_size_key(size) for old in matches for size in old["sizes"]}
        if not item["sizes"] or not {_size_key(size) for size in item["sizes"]} <= covered:
            return False
    return True


def find_reachout_conflict(state_dir, order_id, stock_issue, *, assignments=None, current=None, combined_only=False):
    """Block repeated offers and preserve review for overlapping uncertain sends."""
    root = Path(state_dir)
    confirmations = root / EMAIL_CONFIRMATION_DIRECTORY
    items = assignments if assignments is not None else stock_issue["items"]

    def read(path):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(record, dict):
                return record
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            pass
        raise ValueError("A previous stock email receipt is unreadable. Review Salesforce Activity.")

    def overlaps(previous):
        for first in items:
            for second in previous:
                if _stock_key(first) != _stock_key(second):
                    continue
                if (not first["sizes"] or not second["sizes"]
                        or {_size_key(label) for label in first["sizes"]} & {_size_key(label) for label in second["sizes"]}):
                    return True
        return False

    def check(receipt, previous):
        if receipt.get("activity_verified") is not True or not previous:
            raise ValueError("An earlier stock email for the selected sizes needs Salesforce Activity review.")
        if _covers_update(previous, stock_issue):
            raise ValueError("A previous stock email already covers this update. Review Salesforce Activity before sending.")

    for path in (root / "stock_issue_reachouts" / order_id).glob("*.json"):
        if path == current:
            continue
        record = read(path)
        if record and overlaps(record["items"]):
            receipt = read(confirmations / record["confirmation_file"])
            if receipt:
                check(receipt, receipt.get(REACHOUT_RECEIPT_FIELD))
    if combined_only:
        return

    latest = _read_history(root / HISTORY_FILENAME)["reachouts"]
    combined_scope = "stock_issue_reachout:"
    uncertain = False
    for path in confirmations.glob("*.json"):
        if path.name.endswith(".reviewed-unsent.json"):
            continue
        try:
            record = read(path)
        except ValueError:
            # Earlier hashed receipts have no order identifier in their filename.
            continue
        if not record or record.get("order_id") != order_id or str(record.get("receipt_scope", "")).startswith(combined_scope):
            continue
        stock = record.get(REACHOUT_RECEIPT_FIELD) or latest.get(path.name)
        if stock:
            if overlaps(stock["items"]):
                check(record, stock)
        elif record.get("activity_verified") is False and re.search(
                r"\bstock\b|\bextension required\b", record.get("subject", ""), flags=re.I):
            reviewed = read(path.with_suffix(".reviewed-retry.json"))
            if not reviewed or reviewed.get("activity_verified") is not True:
                uncertain = True
    for folder in ("stock_swap_emails", "stock_issue_item_emails"):
        receipt = read(root / folder / f"{order_id}.json")
        if receipt and receipt.get("confirmed") is not True:
            uncertain = True
    if uncertain:
        raise ValueError("An earlier stock email attempt needs Salesforce Activity review before sending this reachout.")


def _history_lock(path):
    return exclusive_process_lock(
        path.with_suffix(".lock"), timeout=5,
        timeout_message="Stock Issue Data is busy. Refresh to try again.",
    )


def _read_history(path):
    try:
        history = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "reachouts": {}, "scans": {}}
    if (not isinstance(history, dict) or history.get("version") != 1
            or not isinstance(history.get("reachouts"), dict)
            or not isinstance(history.setdefault("scans", {}), dict)):
        raise ValueError("Invalid Stock Issue Data format")
    return history


def record_reachout(state_dir, receipt_name, reachout):
    """Add a confirmed receipt once, including across worker processes."""
    path = Path(state_dir) / HISTORY_FILENAME
    with _history_lock(path):
        history = _read_history(path)
        if receipt_name not in history["reachouts"]:
            history["reachouts"][receipt_name] = reachout
            write_json_atomically(path, history)


def record_scan(state_dir, order_id, items, scanned_at):
    """Keep one scan entry per order, style and color, adding newly found sizes."""
    if not items:
        return 0
    path = Path(state_dir) / HISTORY_FILENAME
    with _history_lock(path):
        history = _read_history(path)
        scans = history["scans"].setdefault(order_id, [])
        by_stock = {_stock_key(item): item for item in scans}
        added_sizes = 0
        for item in items:
            key = _stock_key(item)
            if key not in by_stock:
                entry = {**item, "sizes": [], "scanned_at": scanned_at}
                by_stock[key] = entry
                scans.append(entry)
            entry = by_stock[key]
            sizes = {_size_key(size): size for size in entry["sizes"]}
            original_count = len(sizes)
            for size in item["sizes"]:
                sizes.setdefault(_size_key(size), size)
            if len(sizes) > original_count:
                added_sizes += len(sizes) - original_count
                entry.update(sizes=list(sizes.values()), scanned_at=scanned_at)
        if added_sizes:
            write_json_atomically(path, history)
        return added_sizes


def load_rows(state_dir):
    """Recover any confirmed outreach missed by the history write, then group it."""
    root = Path(state_dir)
    path = root / HISTORY_FILENAME
    with _history_lock(path):
        history = _read_history(path)
        reachouts = history["reachouts"]
        initial_count = len(reachouts)
        for receipt_path in (root / EMAIL_CONFIRMATION_DIRECTORY).glob("*.json"):
            if receipt_path.name in reachouts or receipt_path.name.endswith(".reviewed-unsent.json"):
                continue
            try:
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # A live worker may still be writing a new reservation.
                continue
            if isinstance(receipt, dict) and receipt.get("activity_verified") is True:
                reachout = receipt.get(REACHOUT_RECEIPT_FIELD)
                if reachout:
                    reachouts[receipt_path.name] = reachout
        if len(reachouts) != initial_count:
            write_json_atomically(path, history)
    return _group_rows(reachouts.values(), history["scans"])


def _add_sizes(target, sizes):
    for size in sizes:
        target.setdefault(size.casefold(), size)


def _group_rows(reachouts, scans):
    rows = {}

    def row_for(item):
        row = rows.setdefault(_stock_key(item), {
            "style": item["style"], "description": item["description"], "color": item["color"],
            "sizes": {}, "solutions": set(), "suggestions": {}, "reachouts": [], "scans": [],
        })
        if not row["description"]:
            row["description"] = item["description"]
        return row

    for reachout in sorted(reachouts, key=lambda event: event["confirmed_at"], reverse=True):
        order = {key: reachout[key] for key in ("order_id", "confirmed_at")}
        by_stock = {}
        for item in reachout["items"]:
            key = _stock_key(item)
            row = row_for(item)
            _add_sizes(row["sizes"], item["sizes"])
            solution = item.get("solution", reachout["solution"])
            row["solutions"].add(solution)
            suggestion = item["suggestion"]
            suggestion_key = suggestion.casefold()
            row["suggestions"].setdefault(suggestion_key, suggestion)

            details = by_stock.setdefault(key, {}).setdefault((solution, suggestion_key),
                {"solution": solution, "suggestion": suggestion, "sizes": {}})
            _add_sizes(details["sizes"], item["sizes"])

        for key, suggestions in by_stock.items():
            details = [{**detail, "sizes": list(detail["sizes"].values())} for detail in suggestions.values()]
            sizes = {}
            for detail in details:
                _add_sizes(sizes, detail["sizes"])
            solutions = {detail["solution"] for detail in details}
            solution = next(iter(solutions)) if len(solutions) == 1 else reachout["solution"]
            for detail in details:
                if detail["solution"] == solution:
                    del detail["solution"]
            rows[key]["reachouts"].append({**order, "solution": solution, "sizes": list(sizes.values()), "details": details})

    for order_id, items in scans.items():
        for item in items:
            row = row_for(item)
            known_sizes = {_size_key(size) for size in row["sizes"].values()}
            _add_sizes(row["sizes"], (size for size in item["sizes"] if _size_key(size) not in known_sizes))
            row["suggestions"][CRM_SCAN_SUGGESTION.casefold()] = CRM_SCAN_SUGGESTION
            row["scans"].append({"order_id": order_id, "scanned_at": item["scanned_at"], "sizes": item["sizes"]})

    for row in rows.values():
        solutions = row.pop("solutions")
        suggestions = row.pop("suggestions")
        row.update(
            sizes=list(row["sizes"].values()),
            solution="Varies" if len(solutions) > 1 else next(iter(solutions), ""),
            solutions=sorted(solutions),
            suggestion=next(iter(suggestions.values())) if len(suggestions) == 1 else "Varies",
            reachout_count=len(row["reachouts"]),
            last_reached_at=row["reachouts"][0]["confirmed_at"] if row["reachouts"] else "",
        )
        row["scans"].sort(key=lambda entry: entry["scanned_at"], reverse=True)
    return list(rows.values())
