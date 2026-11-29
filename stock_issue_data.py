"""Local history of stock affected by confirmed customer outreach."""

import json
from pathlib import Path

from process_locks import exclusive_process_lock
from runtime_paths import write_json_atomically


EMAIL_CONFIRMATION_DIRECTORY = "extra_print_email_confirmations"
REACHOUT_RECEIPT_FIELD = "stock_issue_reachout"
HISTORY_FILENAME = "stock_issue_data.json"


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


def _history_lock(path):
    return exclusive_process_lock(
        path.with_suffix(".lock"), timeout=5,
        timeout_message="Stock Issue Data is busy. Refresh to try again.",
    )


def _read_history(path):
    try:
        history = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "reachouts": {}}
    if (not isinstance(history, dict) or history.get("version") != 1
            or not isinstance(history.get("reachouts"), dict)):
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
    return _group_rows(reachouts.values())


def _add_sizes(target, sizes):
    for size in sizes:
        target.setdefault(size.casefold(), size)


def _group_rows(reachouts):
    rows = {}
    for reachout in sorted(reachouts, key=lambda event: event["confirmed_at"], reverse=True):
        order = {key: reachout[key] for key in ("order_id", "solution", "confirmed_at")}
        by_stock = {}
        for item in reachout["items"]:
            key = (item["style"].casefold(), item["color"].casefold())
            row = rows.setdefault(key, {
                "style": item["style"], "description": item["description"], "color": item["color"],
                "sizes": {}, "solutions": set(), "suggestions": {}, "reachouts": [],
            })
            _add_sizes(row["sizes"], item["sizes"])
            row["solutions"].add(order["solution"])
            suggestion = item["suggestion"]
            suggestion_key = suggestion.casefold()
            row["suggestions"].setdefault(suggestion_key, suggestion)

            details = by_stock.setdefault(key, {}).setdefault(suggestion_key, {"suggestion": suggestion, "sizes": {}})
            _add_sizes(details["sizes"], item["sizes"])

        for key, suggestions in by_stock.items():
            details = [{**detail, "sizes": list(detail["sizes"].values())} for detail in suggestions.values()]
            sizes = {}
            for detail in details:
                _add_sizes(sizes, detail["sizes"])
            rows[key]["reachouts"].append({**order, "sizes": list(sizes.values()), "details": details})

    for row in rows.values():
        solutions = row.pop("solutions")
        suggestions = row.pop("suggestions")
        row.update(
            sizes=list(row["sizes"].values()),
            solution=next(iter(solutions)) if len(solutions) == 1 else "Varies",
            suggestion=next(iter(suggestions.values())) if len(suggestions) == 1 else "Varies",
            reachout_count=len(row["reachouts"]),
            last_reached_at=row["reachouts"][0]["confirmed_at"],
        )
    return list(rows.values())
