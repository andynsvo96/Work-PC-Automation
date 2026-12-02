"""Read CRM's Sales Automated Notes for stock checks and report 813 ordering."""

import re
from collections import defaultdict
from datetime import datetime

from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

import crm_order_goods as goods
from crm_product_separator import _order_scope
from crm_shipping_bypasser import _po_from_tab_label


NOTES_TOGGLE = "#order-notes-sales-notes a[ng-click*='toggleAutomatedSalesNotes']"
NOTES_SCRIPT = r"""
const panel = document.querySelector('#order-notes-sales-notes');
const notes = panel?.querySelector('[ng-bind-html*="automatedSalesNotes"]');
if (!notes?.getClientRects().length || getComputedStyle(notes).visibility !== 'visible') return null;
return Array.from(notes.querySelectorAll('.notes-envelope'), card => ({
  author: (card.querySelector('.notes-user')?.firstChild?.textContent || '').trim(),
  date: (card.querySelector('.notes-date')?.textContent || '').trim(),
  text: (card.querySelector('.notes-body')?.textContent || '').trim()
}));
"""
DESIGNS_SCRIPT = r"""
if (String(r.id) !== arguments[0] || s.editMode || s.savingOrder || !Array.isArray(r.designs)) return null;
const clean = value => String(value ?? '').trim();
const active = entry => entry && clean(entry.crudAction).toLowerCase() !== 'd';
return r.designs.flatMap((design, index) => active(design) ? [{
  id: clean(design.id), po: clean(design.PO), number: index + 1,
  selected: Number(s.activeDesignIndex) === index,
  variants: (design.designItems || []).filter(active).flatMap(item => {
    const substitutions = (item.styleSubs || []).filter(active);
    const product = Number(item.isStyleSub) === 1 ? (substitutions.length === 1 ? substitutions[0] : {}) : item;
    return (item.sizes || []).filter(size => active(size) && Number(size.quantity) > 0).map(size => [
      clean(product.style), clean(product.colorName || product.color),
      clean(size.sizeCode || size.size?.name || size.size || size.label || size.sizeType)
    ]);
  })
}] : []);
"""
NOTE_HEADER = re.compile(r"^unable to order stock for (.+?)\s+-\s+", re.I)
NOTE_SECTION = re.compile(
    rf"({goods.AUTOMATED_NOTES_STOCK_ISSUE_TEXT}|{goods.AUTOMATED_NOTES_PUSH_BACK_TEXT})\s*:\s*", re.I,
)
NOTE_DATE = re.compile(r"(?<=\d)(?:st|nd|rd|th)\b", re.I)


def _visible_toggle(driver, text):
    return next((link for link in driver.find_elements(By.CSS_SELECTOR, NOTES_TOGGLE)
                 if link.is_displayed() and link.text.lower().startswith(text)), None)


def read_notes(driver):
    def loaded(page):
        cards = page.execute_script(NOTES_SCRIPT)
        if cards:
            return cards, None
        link = _visible_toggle(page, "automated notes")
        return (None, link) if link is not None else False

    cards, link = WebDriverWait(driver, 8).until(loaded)
    if link is None:
        return cards
    if re.search(r"\(0\)\s*$", link.text):
        return []
    goods._click_with_fallback(driver, link)
    try:
        return WebDriverWait(driver, 8).until(lambda page: page.execute_script(NOTES_SCRIPT))
    finally:
        sales = _visible_toggle(driver, "sales notes")
        if sales is not None:
            goods._click_with_fallback(driver, sales)


def read_designs(driver, order_id):
    return _order_scope(driver, DESIGNS_SCRIPT, order_id)


def _item_key(style, color, size):
    color = re.sub(r"\bgrn\b", "green", color.casefold())
    return style.casefold(), re.sub(r"\s*/\s*", "/", " ".join(color.split())), size.casefold().replace(" ", "")


def classify_notes(cards, designs):
    """Use the latest matching attempt per PO, including cards with the same CRM timestamp."""
    by_po = {design["po"].casefold(): design for design in designs}
    newest = {}
    details = defaultdict(dict)
    rejected = defaultdict(set)
    first_delays = {}
    for card in cards:
        if card["author"].casefold() != "auto ordering":
            continue
        text = " ".join(card["text"].split())
        header = NOTE_HEADER.match(text)
        if not header or header[1].casefold() not in by_po:
            continue
        design = by_po[header[1].casefold()]
        key = design["id"]
        variants = {_item_key(*variant) for variant in design["variants"] if all(variant)}
        parts = NOTE_SECTION.split(text[header.end():])
        if len(parts) == 1:
            rejected[key].add("the CRM Auto Ordering note has an unrecognized stock reason")
            continue
        matches, unmatched = defaultdict(set), False
        for reason, items in zip(parts[1::2], parts[2::2]):
            kind = "shortage" if reason.lower() == goods.AUTOMATED_NOTES_STOCK_ISSUE_TEXT else "delay"
            for label in items.strip(" .,;").split(","):
                pieces = re.split(r"\s+-\s+", label.strip())
                if len(pieces) == 3 and _item_key(*pieces) in variants:
                    matches[kind].add(label.strip())
                else:
                    unmatched = True
        if not matches:
            rejected[key].add("the CRM Auto Ordering note does not match the current style, color, or size")
            continue
        try:
            stamp = datetime.strptime(NOTE_DATE.sub("", card["date"]), "%b %d, %Y @ %I:%M %p")
        except ValueError:
            rejected[key].add("the timestamp on the matching CRM Auto Ordering note could not be read")
            continue
        for label in matches.get("delay", ()):
            variant = (key, _item_key(*re.split(r"\s+-\s+", label)))
            first_delays[variant] = min(stamp, first_delays.get(variant, stamp))
        if key not in newest or stamp > newest[key]:
            newest[key] = stamp
            details[key] = {"shortage": set(), "delay": set(), "unmatched": False, "card_count": 0}
        if stamp == newest[key]:
            for kind, labels in matches.items():
                details[key][kind].update(labels)
            details[key]["unmatched"] |= unmatched
            details[key]["card_count"] += 1
    notes = {
        key: {"shortage": sorted(match["shortage"]), "delay": sorted(match["delay"]),
              "became_shortage": sorted(label for label in match["shortage"] if first_delays.get(
                  (key, _item_key(*re.split(r"\s+-\s+", label))), newest[key]) < newest[key]),
              "unmatched": match["unmatched"], "timestamp": newest[key].isoformat(timespec="minutes"),
              "card_count": match["card_count"]}
        for key, match in details.items()
    }
    return notes, rejected


def _inventory_states(driver, order_id):
    snapshot = driver.execute_script(goods.native_stock._script(), "inspect", order_id,
                                     {"submissionOnly": True, "allowIncomplete": True, "verifySavedStock": True})
    if not isinstance(snapshot, dict) or not snapshot.get("ready"):
        raise ValueError("CRM stock tabs could not be verified.")
    return {row["id"]: row for row in snapshot["designs"]}


def read_plan(driver, order_id):
    """Read the same native design controls that Order All uses, without submitting."""
    designs = read_designs(driver, order_id)
    if not isinstance(designs, list) or not designs or any(not row["po"] for row in designs) or len({row["po"].casefold() for row in designs}) != len(designs):
        raise ValueError("CRM stock design identities could not be verified.")
    states = _inventory_states(driver, order_id)
    design_ids = {row["id"] for row in designs}
    if not isinstance(states, dict) or states.keys() != design_ids:
        raise ValueError("CRM stock tabs could not be verified.")
    if any(state["kind"] == "initializing" for state in states.values()):
        def inventories_ready(_):
            nonlocal states
            current = _inventory_states(driver, order_id)
            if current.keys() != design_ids:
                raise ValueError("CRM stock tabs changed while loading.")
            states = current
            return all(state["kind"] != "initializing" for state in states.values())

        try:
            WebDriverWait(driver, 8).until(inventories_ready)
        except TimeoutException:
            pass  # The plan can still use verified tabs and report the others for review.
    candidates = [row for row in designs if states[row["id"]]["kind"] in {"eligible", "locked"}]
    notes, rejected = {}, {}
    notes_unavailable = False
    if candidates:
        try:
            notes, rejected = classify_notes(read_notes(driver), candidates)
        except TimeoutException:
            notes_unavailable = True
    plan = {"delivery": {}, "issues": [], "review": [], "ordered": {},
            "can_bypass": all(state["kind"] in {"eligible", "ordered"} for state in states.values())}
    for row in designs:
        state = states[row["id"]]
        match = notes.get(row["id"], {})
        tab = {**row, **match, "fingerprint": state["fingerprint"]}
        if state["kind"] == "ordered" and state["stockRecorded"]:
            plan["ordered"][row["id"]] = tab
        elif match.get("shortage"):
            plan["issues"].append(tab)
            if match["delay"] or match["unmatched"]:
                plan["review"].append(f"Tab {row['number']} has a shortage and other unresolved stock. Review the tab together.")
        elif match.get("delay") and not match["unmatched"] and state["kind"] == "eligible":
            plan["delivery"][row["id"]] = tab
        elif match.get("delay") and state["kind"] == "locked":
            plan["review"].append(f"Tab {row['number']} has a delivery delay and is locked for auto ordering.")
        elif state["kind"] not in {"ordered", "manual", "empty"}:
            if state["kind"] not in {"eligible", "locked"}:
                reason = "CRM stock controls did not become ready" if state["kind"] == "initializing" else "CRM could not verify the stock controls"
            elif notes_unavailable:
                reason = "CRM Sales Automated Notes did not load"
            elif not row["variants"] or not all(all(variant) for variant in row["variants"]):
                reason = "CRM could not read the current stock style, color, or size"
            elif match.get("unmatched"):
                reason = "the CRM delivery note includes stock that could not be matched to the current items"
            else:
                reason = ", ".join(sorted(rejected.get(row["id"], []))) or "no Auto Ordering stock note was found for this PO"
            plan["review"].append(f"Tab {row['number']} ({row['po']}) needs review because {reason}.")
    return plan


def issue_messages(plan):
    messages = []
    for tab in plan["issues"]:
        changed = tab["became_shortage"]
        other = [label for label in tab["shortage"] if label not in changed]
        if changed:
            messages.append(f"Tab {tab['number']} · {', '.join(changed)} · CRM reports no available inventory after an earlier delivery delay")
        if other:
            messages.append(f"Tab {tab['number']} · {', '.join(other)} · CRM reports no available inventory")
    return messages


def recovery_block(driver, order_id):
    """Reconcile confirmed Order Goods receipts with the same saved CRM designs."""
    native = goods.native_stock
    blocked = native.recovery_block(order_id)
    if not blocked or native.recovery_block(order_id, submission_only=True):
        return blocked
    try:
        receipt = native._load(order_id)
        states = _inventory_states(driver, order_id)
    except (OSError, ValueError, WebDriverException):
        return blocked
    if not receipt or not receipt.get("submissionOnly"):
        return blocked
    for entry in receipt["entries"]:
        if entry["state"] in {"prepared", "submitted"} or (
            entry["state"] == "review" and entry.get("failureConfirmed") is not True
        ):
            return blocked
        if entry["state"] == "confirmed" and entry.get("verified") is not True:
            saved = states.get(entry["id"], {})
            if saved.get("kind") != "ordered" or saved.get("fingerprint") != entry["fingerprint"]:
                return blocked
    return None


def _matches_selected_stock(driver, order_id, target):
    designs = read_designs(driver, order_id) or []
    selected = [tab for tab in designs if tab["selected"]]
    if len(selected) != 1 or (selected[0]["id"], selected[0]["po"]) != (target["id"], target["po"]):
        return False
    state = _inventory_states(driver, order_id).get(target["id"], {})
    return state.get("eligible") and state["fingerprint"] == target["fingerprint"]


def order_delivery_tabs(driver, order_id, targets, dry_run=False):
    blocked = recovery_block(driver, order_id)
    if blocked:
        return [{"success": False, "outcome": "native_stock_uncertain", "message": blocked}]
    results = []
    for target in targets.values():
        indexes = [index for index, tab in enumerate(goods._find_stock_tabs(driver))
                   if _po_from_tab_label(tab["label"]) == target["po"]]
        try:
            def verify_stock_tab():
                return _matches_selected_stock(driver, order_id, target)

            if len(indexes) != 1 or not goods._activate_stock_tab(driver, indexes[0]) or not verify_stock_tab():
                raise ValueError("CRM stock tab or quantities changed before submission.")
            result = goods._order_goods_for_open_order(
                driver, order_id, dry_run=dry_run, allow_unlock_retry=False,
                stock_tab_index=indexes[0], ignore_already_ordered=True,
                wait_for_auto_order_result=not dry_run, verify_stock_tab=verify_stock_tab,
            )
        except (WebDriverException, ValueError):
            result = {"success": False, "outcome": "stock_tab_unverified",
                      "message": "CRM could not verify the stock tab or request. Review before retrying."}
        results.append({**result, "design_id": target["id"], "stock_tab_index": target["number"]})
        if not result["success"] and result["outcome"] != "auto_order_no_purchase_plan":
            break
    return results
