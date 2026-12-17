# CRM Order Edit and Save Automation Runbook

## Purpose

This document explains how the current automation opens a CRM order, enters edit mode, changes order or shipping fields, saves the order, and verifies that the save actually persisted.

Use it as a handoff prompt for Codex on another computer. The goal is that a new automation can understand the CRM behavior well enough to do actions such as:

- Open order `1234567`.
- Click `Edit Order`.
- Change a date, note, product split, shipping transaction, or status.
- Click `Save Order` or modal `Save`.
- Confirm the save by reading CRM state after the page returns to normal.

The CRM is a legacy Angular app, so the reliable path is not only "find a button and click it." The scripts use visible buttons when possible, Angular `ng-click` hooks when available, direct Angular scopes as fallback, and post-save verification.

## Current Files To Study First

These are the main CRM automation files in this repo:

| File | What it demonstrates |
|---|---|
| `workers/crm_validate_address.py` | Opens a CRM order, opens the Shipping Transaction edit modal, runs `Save & Verify Address`, handles validation popups, clicks final modal `Save`, and verifies the green `Valid Address` state. |
| `workers/crm_product_separator.py` | Opens a CRM order, enters `Edit Order`, modifies order/product data through Angular scope and DOM inputs, clicks `Save Order`, and waits until CRM exits edit mode. |
| `workers/crm_auto_splitter.py` | Uses the same order edit/save contract as product separator, plus quote copy/save flows. |
| `workers/crm_shipping_bypasser.py` | Changes production dates and Production Notes through `Edit Order` and `Save Order`, then refreshes and verifies the saved fields. Shipping Bypasser preserves the CRM Due Date when it saves a new production date. |
| `workers/crm_order_goods.py` | Collects applicable orders and delegates stock-only submissions to `crm_order_goods_only.py`; feedback helpers are retained for Push Back. |
| `workers/crm_unlock_orders.py` | Demonstrates report-list bulk actions through the Order Preview panel rather than direct order edit mode. |
| `server.py` and `routes/work_routes.py` | Orchestrate workers, locks, queues, state, status polling, and `last_result.json` result handoff. |
| `automation_runtime.py` | Shared Selenium helpers: Chrome driver setup, safe navigation, screenshots, status/result payloads, and safe shutdown. |
| `config.example.py` | Template for CRM URLs, credentials, profile directories, timeouts, and headless settings. |

## Architecture Pattern

Every worker follows the same local automation pattern:

1. `server.py` or a direct CLI command starts a worker in `workers/`.
2. The worker builds a Selenium Chrome driver using `automation_runtime.py`.
3. The worker opens a report URL or direct order URL.
4. The worker logs in if CRM redirects to the login page.
5. The worker performs one focused workflow.
6. The worker writes `last_result.json` with `success`, `message`, and optional details.
7. The server reads the result, updates runtime state, exposes status endpoints, and writes audit entries.

Do not build a new automation as a single giant script if it needs to run from the UI. Use the existing worker plus server wrapper pattern.

## Order Goods native batch

CRM Order Assistant 1.8.8 also exposes **Order All in Window** in its popup.
`window-order-all.mjs` selects unique order tabs only in the originating window,
and `order-all.js` exposes a scripting-only adapter over the existing native
batch. Single-product orders are included. Native editors, pending drafts,
dialogs, and editing duplicate tabs are excluded without changing the All Orders
editor's selection or shared draft. Extension-session submission receipts protect
confirmed stock across stale duplicate tabs and later window batches; interrupted
or uncertain window requests stop for CRM review without automatic retry. Each
fully confirmed order schedules the existing single guarded page refresh. This
does not start a worker, use the queue, or save an order editor. Reload the
extension and refresh CRM pages to load it; no app restart is needed. See the
[window ordering guide](../crm-order-dark-mode-extension/README.md#order-all-in-window---188).

Normal Order Goods, including single-order runs, now uses
`workers/crm_order_goods_only.py`. The worker collects IDs using the configured
report's existing eligibility rules, opens up to 25 background tabs in one
browser, and starts every ready order's native stock requests before waiting for
another order's response. The readiness window starts after the batch opens and
gives each tab at least 45 seconds to load its order and inventory. An unreadable
page is skipped. If only some inventories remain unavailable, the worker skips
those tabs and submits the eligible requests from the same order.
Each order is attempted once per run. The worker accepts the saved
`parallel_workers` setting for compatibility and uses one browser.
Tasks still run locally under the existing queue and profile
ownership, subprocess, and result-file contracts.

`crm_order_goods_native.js` reads native inventory scopes and uses the shared
`order-all-batch.js` submission engine. Single-product orders follow the same
path. Disabled/locked controls, removed designs, Manual Order, Add Box, transfers,
native editors, and designs with no active stock items are skipped. This path
does not unlock stock, scan supplier or CRM error messages, classify automated
notes, recover pages, or refresh to verify purchases. The standalone Stock
Unlocker and Push Back workflows retain their own actions; Push Back explicitly
uses `_run_order_with_feedback`.

All intended requests are saved under
`runtime/state/order_goods_native/<order-id>.json` before submission, with the
existing per-order `.lock`. Browser receipts are retained while requests settle,
so owned tabs can close as soon as their individual submissions settle. Receipt
polling uses the tab's matching submission ID and continues while CRM
re-renders the inventory.
Response success/failure flags are used only for duplicate protection; supplier
error text is not read.
An ordering-only receipt has `submissionOnly: true`. Confirmed fingerprints skip
unchanged requests on later runs without claiming saved-value verification.
New quantities may be submitted when the native control is enabled. Lost or
interrupted submissions, unreadable receipts, and earlier unverified receipts
remain blocked for manual review. Never clear these receipts to force a retry.
The worker never automatically retries a submission or starts a fresh browser
following an uncertain run.

Reports use `order_goods_submitted` (**Submitted**) for dispatched requests,
`order_goods_skipped` (**Skipped**) for excluded controls, and retain `success`
and `message`. `submission_only: true` and `submitted_request_count` distinguish
submission completion from purchase confirmation. Even a supplier rejection is
reported as an attempted submission; it does not trigger error investigation.
Transport/storage failures still appear in the report. Dry runs inspect controls
without submitting or writing purchase receipts. Existing order editors are not
saved or canceled by this path.

Restart the app and refresh the dashboard for updated report labels; newly
queued workers load the replacement automatically. No extension reload is
needed. Offline checks use isolated profiles and local fixtures only:

```powershell
python -m unittest discover -s tests -p 'test_crm_order_goods*.py'
node --test tests/test_order_all_batch.mjs
```

The browser tests include two concurrently loaded order tabs, requests started
before result polling, locked-stock skips, ignored supplier error text, dry runs,
and duplicate-submission receipts. Live purchases and macOS remain unverified.

## Push Back due-date extensions

Push Back reads the saved order page before evaluating the deadline, including
for the 813 report. It gives the saved date fields time to render when the rest
of the CRM page has already loaded. It skips orders with a populated or unreadable
**Absolute Latest Date** and reports the order ID and reason in **Queue > View Report**.

For a production-date-only save that reports an error, Push Back reopens the
order through the regular CRM navigation flow, including when the order is
inside a frame. It verifies the order ID and waits for the saved Due Date,
Production Date, and Absolute Latest Date. It proceeds if the proposed
production date already persisted. It tries one more save if the original
production date still matches. Both paths require
the same saved Due Date and a confirmed blank Absolute Latest Date, along with
the saved Latest Ship Date checks for subcontractors. If CRM still cannot
verify a date or shows an unexpected change, the report names the field and
includes the initial save error. An unresolved native stock request stops the
order before Push Back edits dates. Review the saved CRM stock and the existing
receipt before retrying.

Push Back checks Sales **Automated Notes** for current inventory shortages in
all modes, including Rush. A shortage must match the design PO and an unfilled
style, color, and size. When a newer shortage note follows an earlier delivery
note for that same item, **View Report** records that change. Push Back looks
for shortages before editing dates, during production-date save recovery, and
when handling a failed stock attempt before another date change or Bypasser
fallback. The next worker run loads these checks.

For free-shipping orders on report 813, Push Back opens the Sales **Automated
Notes** and matches the latest applicable Auto Ordering attempt to the design
PO and its current style, color, and size. Inventory-only shortages are linked
as **Stock issue · Push Back skipped**. Delivery-only tabs can still advance.
If CRM is still loading stock controls, Push Back briefly waits for them.
Tabs with both reasons, locked controls, or unclear stock evidence are reported
for review. After a **No purchase plan** response, a later date requires a new
delivery note for the same stock. The scoped check verifies saved purchases per
design and limits order-wide Shipping Bypasser to orders whose remaining tabs
all qualify.

An overdue in-house or Mach6 order qualifies when CRM shows free shipping and
the **Absolute Latest Date** under Sales Notes is confirmed blank. The proposed
production date is the first business day after the saved production date
that falls on or after today. The new Due Date is the following business day.
Push Back saves both dates and appends this Sales Note in one **Save Order** action.

```text
Pushed back due date to get stock
Original due date: 11/16/2026
```

After refreshing, Push Back checks both dates and the saved note before ordering.
An unclear save stops for review. Push Back makes one extension per order in
that run. Its fallback to Shipping Bypasser uses the saved Due Date as a
cutoff. Paid or rush shipping and reviewed subcontractors retain their CRM Due
Date. Dry runs show the proposed dates without saving or ordering. Restart the
app and refresh the dashboard to load the report labels.

## Required Local Setup On A New Computer

1. Install dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. Create local config:

   ```powershell
   Copy-Item config.example.py config.py
   ```

3. Fill in non-secret CRM settings in `config.py`:

   ```python
   CRM_LOGIN_URL = "https://crm2.legacy.printfly.com/"
   CRM_PROFILE_DIR = "chrome_profile_crm"
   CRM_HEADLESS = True
   CRM_ALLOW_VISIBLE_FALLBACK = False
   CRM_ACTION_TIMEOUT = 15
   CRM_PAGE_LOAD_TIMEOUT = 30

   PROCESSOR_ORDER_URL_TEMPLATE = "https://crm2.legacy.printfly.com/order/{order_id}"
   ```

4. Store the CRM login in Windows Credential Manager:

   ```powershell
   python manage_windows_credentials.py set crm
   ```

5. Fill the needed list/report URLs for the workflow:

   ```python
   CRM_LOCKED_URL = ""
   CRM_UNLOCKER_FREE_URL = ""
   CRM_UNLOCKER_ALL_URL = ""
   CRM_SHIPPING_FREE_URL = ""
   CRM_SHIPPING_RUSH_URL = ""
   CRM_SHIPPING_ALL_URL = ""
   CRM_SHIPPING_813_URL = ""
   CRM_ORDER_GOODS_RUSH_URL = ""
   CRM_ORDER_GOODS_FREE_URL = ""
   CRM_ORDER_GOODS_ALL_URL = ""
   CRM_813_ORDER_GOODS_URL = ""
   CRM_SHIPPING_BYPASS_URL = ""
   CRM_PUSH_BACK_RUSH_URL = ""
   CRM_PUSH_BACK_813_URL = ""
   PRODUCT_SEPARATOR_LIST_URL_FREE = ""
   PRODUCT_SEPARATOR_LIST_URL_RUSH = ""
   PRODUCT_SEPARATOR_LIST_URL_ALL = ""
   PRODUCT_SEPARATOR_LIST_URL_813 = CRM_SHIPPING_813_URL
   CRM_AUTO_SPLITTER_LIST_URL_RUSH = ""
   CRM_AUTO_SPLITTER_LIST_URL_FREE = ""
   CRM_AUTO_SPLITTER_LIST_URL_ALL = ""
   CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE = ""
   ```

5. For first login on a new computer, temporarily set:

   ```python
   CRM_HEADLESS = False
   CRM_ALLOW_VISIBLE_FALLBACK = True
   ```

   Run one dry run so Chrome creates `chrome_profile_crm` and saves the login session. After login works, headless mode can be turned back on.

## Opening A CRM Order

Preferred direct order URL:

```text
https://crm2.legacy.printfly.com/order/{order_id}
```

Order IDs are expected to be 7 digits. Normalize user input by stripping everything except digits, then reject it unless it is exactly 7 digits.

The current workers use this pattern:

1. Build URL from `PROCESSOR_ORDER_URL_TEMPLATE` or `https://crm2.legacy.printfly.com/order/{order_id}`.
2. Call `safe_get_with_partial_load(driver, target_url, "CRM order {order_id}")`.
3. Detect login or "not authenticated".
4. If CRM requires sign-in, use the OS-stored username on the **Continue** page and the stored password on the Printfly sign-in page.
5. Reload the target order URL.
6. Wait for the CRM app context and order Angular scope.

## CRM Context And Frame Handling

The CRM may be available in the top document or inside an iframe. A new worker should not assume one or the other.

Use this approach:

1. Try top document first.
2. If the URL is not an `/app#` route or Angular is not ready, switch into CRM app iframe.
3. Wait until `window.angular` exists and `document.body.innerText` is not empty.
4. If body text contains `Not authenticated`, reload the order URL and login again.

The product separator worker demonstrates the pattern with:

- `_activate_crm_context(driver)`
- `_wait_for_crm_context(driver)`
- `_wait_for_order_scope(driver, order_id)`
- `_open_order_scope_with_reload(driver, order_url, order_id)`

The important concept is that every edit/save action must happen after the driver is focused on the actual CRM Angular app document.

CRM-only queue workers (Address Validator, Product Separator, Order Goods, and
Push Back) refresh their owned slot from the current connection profile before
opening the browser. This replaces an expired worker copy with the login that
was just verified in the connection browser. A running slot is never rebuilt.
Scanner/reachout workers keep their independently authenticated Salesforce
profiles and setup. Queue ownership, same-order exclusions, barriers, and
purchasing/recovery receipts are unchanged. Restart the app and refresh the
dashboard to load this dispatch change; no extension reload is needed.

## Finding The Order Angular Scope

The most reliable order edit/save path uses Angular scope, not only visible selectors.

The current workers search page nodes for a scope where:

- `scope.order` exists.
- `scope.order.getResource()` exists.
- The scope has order actions such as `copyOrder`, `editModeOn`, or `saveOrder`.

The useful JavaScript bootstrap shape is:

```javascript
function findOrderScope() {
  const nodes = Array.from(document.querySelectorAll('*'));
  for (const el of nodes) {
    let scope = null;
    try { scope = angular.element(el).scope && angular.element(el).scope(); } catch (err) {}
    for (let hops = 0; scope && hops < 8; scope = scope.$parent, hops++) {
      if (scope.order && scope.order.getResource && typeof scope.copyOrder === 'function') return scope;
    }
  }
  return null;
}
const s = findOrderScope();
if (!s) throw new Error('Order scope not found');
const r = s.order.getResource();
```

When changing Angular model values, wrap changes in `$apply` or `$digest`:

```javascript
function runInAngular(scope, fn) {
  const root = scope.$root || scope;
  if (root.$$phase) return fn();
  if (typeof scope.$apply === 'function') return scope.$apply(fn);
  const result = fn();
  if (typeof root.$digest === 'function') root.$digest();
  return result;
}
```

## Core Recipe: Edit Order And Save Order

### Extension All Orders editor

CRM Order Assistant 1.8.0 also exposes a user-operated **All Orders editor** in
its toolbar popup. `all-orders.mjs` coordinates only CRM order browser tabs in
the originating window, and `all-orders-page.js` reuses `all-tabs-model.js` with
the native Angular edit, print-area, add-note, save, and cancel controls. This
path does not start Selenium workers or enqueue local Automation tasks.

All included orders enter Edit Order before applying shared changes. Notes use
only the three native append inputs; saved history cannot be edited through the
popup. In 1.8.3, **Save All** journals the whole submission batch and starts all
included native Save Order actions together. Per-order completion and failures
remain visible. Starting with 1.8.22 the extension checks each save for up to
two minutes and shows new CRM validation or error messages. Saves still
awaiting confirmation remain pending. **Check save status** compares the values
on the current pages with the applied changes without resubmitting or refreshing.
Worker workflows verify persistence with their own reload checks. Popup state
lives in extension session storage, which
survives a dormant service worker but clears when Chrome or the extension
session ends. See the [All Orders guide](../crm-order-dark-mode-extension/README.md#all-orders-popup-editor---180)
for the workflow, permission/reload requirements, and local fixture checks.

In 1.8.2, Apply performs the validation without a separate Preview button.
As of 1.8.40, duplicate-location validation runs only for orders with staged
print-area edits. Date-only drafts preserve existing layouts, including multiple
Front areas on a single design tab.
Starting with 1.8.39, bulk date edits wait up to two minutes for each CRM
shipping check. **Recheck orders** checks pending edits in their original
open editors without applying the batch again. These edits stay unsaved
until **Save All**.

Native Cancel answers **No** only on the exact review-and-save discard warning
for an unchanged, batch-owned editor, then verifies the pre-edit baseline.
Unrelated or ambiguous dialogs remain for review. The optional expanded editor
is registered to its source Chrome window in extension session storage; its
commands cannot switch to another order window or scan the editor window itself.

Use this recipe when the task says something like "edit the CRM order and save it."

### 1. Open The Order

```python
order_id = normalize_order_id(raw_order_id)
order_url = f"https://crm2.legacy.printfly.com/order/{order_id}"
safe_get_with_partial_load(driver, order_url, f"CRM order {order_id}")
handle_login_if_needed(driver, order_url)
wait_for_crm_context(driver)
wait_for_order_scope(driver, order_id)
```

### 2. Enter Edit Mode

Preferred: click the Angular button by `ng-click` and exact text.

```python
_click_ng_button(driver, "editModeOn();", "edit order")
```

Fallback 1: find a visible button/link/input whose text is exactly `Edit Order`.

```javascript
const button = Array.from(document.querySelectorAll('button,a,input[type=button],input[type=submit]')).find((el) => {
  const text = (el.innerText || el.value || '').replace(/\s+/g, ' ').trim().toLowerCase();
  return text === 'edit order';
});
if (button) {
  button.scrollIntoView({block: 'center'});
  button.click();
}
```

Fallback 2: call the Angular scope method directly.

```javascript
runInAngular(s, () => s.editModeOn());
```

### 3. Verify Edit Mode Opened

Do not continue immediately after clicking. Wait until one of these is true:

- Angular says `s.editMode` is true.
- Visible controls include `Save Order`.
- Page text includes both `save order` and an edit-only affordance such as `remove item`.

Example check:

```javascript
return {
  editMode: !!s.editMode,
  id: String(r.id || '')
};
```

Visible control check:

```javascript
const controls = Array.from(document.querySelectorAll('button,a,input[type=button],input[type=submit]'));
const visible = controls.filter((el) => {
  const rect = el.getBoundingClientRect();
  const style = window.getComputedStyle(el);
  return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
}).map((el) => ({
  text: (el.innerText || el.value || '').replace(/\s+/g, ' ').trim().toLowerCase(),
  ngClick: el.getAttribute('ng-click') || '',
  disabled: !!el.disabled || el.getAttribute('disabled') !== null
}));
return {
  editOrderVisible: visible.some((item) => item.text === 'edit order' || item.ngClick === 'editModeOn();'),
  saveOrderVisible: visible.some((item) => item.text === 'save order' || item.ngClick === 'saveOrder();'),
  saveOrderEnabled: visible.some((item) => (item.text === 'save order' || item.ngClick === 'saveOrder();') && !item.disabled)
};
```

### 4. Change Fields

Prefer Angular scope updates for structured order data because the legacy CRM often keeps the real state in Angular objects.

For plain inputs or textareas, always dispatch `input` and `change` after setting values:

```javascript
textarea.focus();
textarea.value = nextValue;
textarea.dispatchEvent(new Event('input', { bubbles: true }));
textarea.dispatchEvent(new Event('change', { bubbles: true }));
```

Examples from the current workers:

- Production notes: find the textarea near a `Production Notes` label, append text, dispatch events, then save.
- Production date or due date: enter edit mode, set the labeled date field, wait for any shipping-method recalculation, acknowledge production-date warnings, then save.
- Product separation: change product/order data through Angular scope, then save and verify the order exits edit mode.

### 5. Save Order

Preferred: click the Angular `Save Order` button by `ng-click`.

```python
_click_ng_button(driver, "saveOrder();", "save order")
```

Fallback: call the Angular scope method directly.

```javascript
runInAngular(s, () => s.saveOrder());
```

Fallback for simple DOM-only flows:

```python
save = _find_clickable_by_text(driver, r"save\s+order")
if save is None:
    raise RuntimeError("CRM save order button was not found.")
_click_with_fallback(driver, save)
```

### 6. Handle Save Warnings

Some saves trigger warning modals. Current examples:

- Production date can trigger a warning about shipping options or another production date.
- The automation clicks `OK` only on matching warning modals, then tries `Save Order` again if needed.
- Never click unrelated modal buttons.

Use a narrowly scoped warning handler:

1. Find visible modal text.
2. Confirm it matches the expected warning pattern.
3. Click an exact `OK` button.
4. Retry `Save Order` only once or within a bounded timeout.

### 7. Verify Save Completion

A click is not proof. Consider the save complete only after at least two stable checks show one of these:

- `Edit Order` is visible and `Save Order` is gone.
- Angular says `s.saving` is false and `s.editMode` is false.
- The page has returned from edit mode and no save control remains enabled.

Then refresh and re-read the changed value for important data:

- Production date: refresh, re-extract order data, compare to target date.
- Due date: refresh, re-extract order data, compare to target date.
- Production note: refresh or re-read the notes if needed.
- Product changes: re-open or verify the order/product tab state.

### Product Separator

Each moved product group gets its own destination tab. Two tabs can contain
the same style, color, and quantity as independent customer items. The worker
saves the destination tabs first, reloads CRM, and verifies their identities,
products, sizes, quantities, and prices. It trims the original tabs only after
that check, then reloads again and verifies the final layout and original piece
count before copying stock records or ordering Local Inventory.

For sized items, verification uses the quantity and unit price for each size.
CRM can fill the item-level price when it saves a duplicate design. The worker
can resume from an existing checkpoint when the saved tab has the expected
PO, sizes, quantities, and size prices. It removes the moved rows from the
original design using CRM's item removal action. If the CRM order data is still
loading on the first verification reload, the worker reloads once more. If
verification still fails, the report identifies the affected tab or the design
ID check. The next worker run loads this change.

Between the two saves, CRM shows the original products and the verified copies.
An interrupted run keeps a local checkpoint. Retry the original task to continue
from the matching saved layout. While the source still holds all original
products, the worker checks its current stock and saves any newly detected vendor
PO in the checkpoint before trimming. It copies that PO to the destination as a
CRM Manual Order. For the copy step, the worker reloads the order once and waits
for the Manual Order control on each destination tab. After saving, it reloads
to verify the records before clearing the checkpoint. An existing matching
record is reused on retry. A newly detected PO after the source has been trimmed
requires review of the purchased quantities. The next worker run loads the
copy-step change.
If the saved tabs differ from the checkpoint,
review the order in CRM and restore either the original layout or the intended
final layout before retrying. Keep the checkpoint so the worker can reconcile
the saved tabs. Main automation report runs keep running the selected tools and
hold orders with unresolved split checkpoints out of later steps. The run
report lists the held order IDs. Restart the local app to load this behavior.

### Auto Splitter stock PO verification

After reloading a replacement order, Auto Splitter selects the stock tab, checks
the active CRM design, and verifies the copied vendor and PO on that design.
A tab label can show the replacement's PO instead of the design name. Before a
Manual Order save, the worker allows two refreshes for missing controls or
vendor options. Each refresh reselects the design and checks for the exact
vendor and PO. After Save, the worker verifies the record after reload. A
missing row leaves the original open for review. In a main Processing report,
an incomplete split holds both the original and the known replacement orders
out of later steps in that run. Restart the app to load the report hold.

Order scans wait for the full design count and allow longer waits for orders
with more design tabs. Readiness and recoverable quote preparation failures
get up to two refreshes. Manual payment and refund saves use the specific
transaction form. Missing Save controls can be refreshed twice. After a
transaction submission, refreshes check for the persisted result. The next
worker run loads these changes. No extension reload is needed.

### Auto Splitter retained originals

Auto Splitter's retained-original flow verifies the saved design IDs, quantities, and shipping after reload. CRM can preserve a moved design tab with no products, particularly when stock changes during the split. A planned moved tab is accepted only when its visible tab quantity and order-totals piece count are both zero and its design total is $0.00. Unexpected IDs, missing retained designs, changed retained quantities, unreadable totals, and moved tabs with products still fail verification. Empty tabs remain visible; their presence alone does not mean products were duplicated.

Stock is re-read before trimming the retained original, after saving, and after retained-order payment allocation. Stock ordered during a run changes the method to `cancel_after_split`. Existing split orders are reused, and the designs originally planned to stay on the original are copied to one replacement split-1 order. Every new order's saved design names and quantities must match the source plan before cancelling the original. Newly detected vendor/PO records follow their designs using the existing idempotent copy and reload-verification helpers. Stock routing retains the standard stocked-order rules, including the supported header-only case and manual review for unknown vendor/PO states. Source quantities and subtotals come from the initial scan because moved source tabs may now be empty.

Dashboard retries pass the saved source report and any stock-method transition to both dry-run preflight and the live worker through an ignored, temporary runtime result file. Recovery checks the initial plan, current retained quantities, and quantities on existing split orders; it preserves shipping and promo allocations already used by the new orders. A switch is checkpointed before replacement creation, and the replacement ID is recorded before further work. Conversion is checkpointed before submission; if it returns without a confirmed order ID, automatic retries stop for CRM review. Recovery also supports an original already trimmed below the normal split threshold.

During a stock-method switch, the original's Refund fee uses its current saved subtotal before tax, which may have been reduced by trimming. The original's manual Refund transaction moves only its remaining paid amount. Payment previously allocated to existing split orders is recovered from the matching retained-original transfer transaction, so the overall allocation still equals the initial payment. Financial amounts are saved with the switch and checked on retry; existing payments are verified rather than submitted again. After every split and stock record is verified, the standard original cancellation, manual transaction, sales-note, and reload-verification helpers finish the original. Restart the app and refresh the dashboard after installing these server changes. Do not clear partial split history before retrying, because it identifies existing orders and the source plan.

An original with empty tabs and no matching retained-original recovery report stops for review before creating more split orders. This prevents a fresh run from treating the visible empty tabs as another unsplit source.

The current save wait loop uses a bounded timeout and stable checks. Do the same.

### Extra Print Areas recovery

Extra Print Areas enters Edit Order and waits before resolving the resource for
changes. It reloads after every save and verifies the requested areas, exact
product/size prices, and persisted Sales Notes. Note matching normalizes whitespace
and ignores the unsaved `addSalesNotes` draft.

An embroidery `.crm.json` receipt contains intended changes recorded before
Save Order, rather than proof that the edit succeeded. Retry inspects persisted
areas and prices. Missing changes can be applied when every active product/size
row still has either its original price or the receipt's exact target price.
Recovery sets that target directly and adds only missing areas. A row already at
its target is never charged again, including a partial save with mixed original
and target prices. Every active row must match the receipt's row coordinates;
new receipts also record and check product/size identities, quantities, and original
prices. For legacy receipts, original prices are derived from their targets minus
the selected surcharge. A changed row, an unrelated price, an incomplete receipt,
or changes after a confirmed email stop before any recovery save.

If areas and prices match but the note is missing, Retry saves only the note once,
reloads, and verifies all three again before email. A note still absent after
recovery stops before email. Confirmed email receipts still suppress duplicate
sends. Keep the original queue entry and receipt; removing the receipt can cause
another surcharge. A CRM save timeout does not prove that any changes persisted.

Restart the local app to load this fix: the queued Extra Print Areas runner uses
the worker module in the server process. No extension reload is needed.

Salesforce login detection and the customer email-link lookup can race with a
Lightning page redraw. The shared login helper reacquires the entire input
snapshot up to three times on a stale element error, including errors during
collection, visibility checks, or field inspection. Persistent staleness stops
the login check; an unreadable page cannot establish an authenticated session.
The email-link helper finds and clicks the exact customer email within one
page command, walking Lightning shadow roots and returning only a boolean.
It does not return a Selenium element list: that collection itself can fail
persistently with a stale element error even after rereads. Hidden links,
different email addresses (including suffix lookalikes), plain page text, and
controls in an existing composer are excluded. Neither helper replays
credentials, CRM edits, or Send. Queue summaries identify
stale elements as **Page changed during automation**, with the detailed cause
retained in the report. Restart the app and refresh the dashboard to load these
changes, then use the original queue entry's Retry to preserve its receipts and
request. No extension reload or CRM page refresh is required.

The HTML template loader also avoids passing Lightning subject or iframe
elements through WebDriver. It fills and verifies the subject in one page
command and returns only owned frame indexes or scoped shadow paths. Editor
commands run in that same CKEditor frame through Chrome DevTools, preserving
the existing source-mode paste and text/link/image/bold/list checks. This also
avoids a stale-element failure inside WebDriver's numeric frame switch. Send
returns only button coordinates and dispatches one native press/release; a
failure after either event cannot trigger a fallback click.

Extra Print Areas and Comp Sleeves permit one email send attempt. They retain
the Activity wait and refresh checks, but missing Activity stops for review
without rebuilding or resending the draft. The attempt is receipted before the
click; an uncertain receipt blocks later sends, and a confirmed receipt skips
the email on Retry. Never delete or advance an uncertain receipt to bypass
review. These shared worker changes require an app restart; no extension reload
or CRM page refresh is needed. Windows live verification confirmed one new
matching email that survived refresh; live macOS remains unverified.

### Extra Print Areas payment texts

Paid Extra Print Areas requests now send the payment request and the captured
View Invoice URL as **two separate Twilio messages**, after Salesforce confirms
the email in Activity. The copy uses the selected category and unit prices;
mixed ink/embroidery requests keep their separate prices, and reverse prints
keep their per-area price. All-zero requests, including Comp Sleeves, send only
the existing email. Other reachout workflows do not send these payment texts.

`workers/salesforce_text_messaging.py` verifies the active Account/Contact record
and customer email, scopes controls to its visible `TwilioSFTwoWayMessages`
component, and opens a Contact's **Text** tab. Cached hidden records, multiple
visible message panels, another unsent draft, missing controls, and Twilio
configuration/opt-in errors cannot trigger a send. Lightning shadow roots are
supported. Each text must produce a new exact matching outgoing record before
the next text starts. Delivery status, including failed, undelivered, or pending,
is retained as information and does not block the invoice text. This confirms
submission for the customer's record, not delivery to their phone.

Live Lightning/Aura requires native keyboard events to bind the text to Twilio's
message model; setting the textarea value and dispatching synthetic events can
leave **Send Message** disabled. The helper centers and focuses the scoped input,
then returns only scalar readiness data. Chrome DevTools native insertion and
Tab bind the selected message without returning a Lightning textarea through
WebDriver or clicking through the fixed utility bar. An exact existing draft
is selected and replaced, so rebinding cannot append it a second time.
Confirmation includes both `.outgoing` and `.outgoing-error` rows; both prove the
text is recorded and allow the invoice message to continue.

Receipts in `runtime/state/extra_print_text_receipts/` freeze both texts and the
invoice URL before email. Confirmed email and text states survive retries and
server restarts. A confirmed legacy reverse-print/additional-embroidery email
also continues to the text stage without resending the email. Text submission
is checkpointed before each click. A process lock beside each receipt serializes
its entire send/recovery operation, including across a queued retry and a
separate recovery process. Receipt states are re-read after taking ownership.
Retry checks an attempted text's exact outgoing
history on the original customer record against its saved pre-send count. An
increased count confirms the recorded submission without another click, including
older receipts stopped by a carrier failure. Retry then sends an unattempted
second text. An attempted text with no new matching record stays stopped for
review and is never resent automatically. Do not delete or manually advance
receipts to bypass this check. Dry runs skip text clicks and text-receipt writes.

Restart the local app to load this feature; no extension reload is required.
Offline checks use `python -m unittest discover -s tests -p
"test_salesforce_text*.py"`, including the synthetic Account/Contact browser
fixture `tests/fixtures/salesforce_twilio.html`. A local ChromeDriver is required
for browser checks (`CHROMEDRIVER` can select its path). The fixture never opens
live Salesforce or sends real messages. Windows Chrome Account submission was
also verified live: the payment text and separate invoice link each persisted
once after reopening Salesforce, with carrier errors retained as information.
Contact tab handling is covered by the offline fixture; macOS remains unverified.

## Whole-order cancellation

The worker selects **Cancel Order** from the CRM order's Status menu and waits
for **Apply** to become available. It applies the status once and waits for
CRM's cancellation confirmation. When CRM asks for confirmation, the worker
clicks **Yes** once. It waits for the current status to show **Cancel Order**
and for the status save to finish before reloading the same order.

The worker checks the saved status before continuing to refund and notification
steps. A timeout identifies the step that stopped. If the report shows an
unconfirmed cancellation, inspect the saved CRM status and use **Retry** on the
original queue entry to retain its selections and receipts. The next queued
worker loads this change automatically.

## Salesforce Refund Pending Case recovery

For non-Stripe payments that require a Salesforce case, the cancellation worker
uses Advanced Search and matches the exact **Printfly Order Id**. The worker
locates the Order Number, Status, and Subject controls in the current Lightning
page for each action so it can handle a redraw while the form loads.

For a whole-order cancellation, Retry can read the confirmed email receipt
before opening a composer and resume on the verified Salesforce customer
record. The worker reserves a case receipt under
`runtime/state/salesforce_refund_cases/` immediately before Save. It records
the case number after the case creation notice and a refresh confirm the same
case number, Printfly order ID, subject, and Refund Pending status. A confirmed
receipt lets later retries reuse the case. An uncertain receipt requires
Salesforce review before another submission.

The next queued worker loads these changes automatically. Use the original
queue entry to retain its selections and receipts.

## Whole-order Stripe refund

After verifying cancellation, the worker saves the negative pre-tax **Refund**
fee and reloads the order. It retries the fee save once if the original fees
still match. CRM's saved Paid and negative Balance Due must match the Stripe
payment before the worker opens **Refund** on that payment's row. Totals may
display as $0.00 or -$0.00 when CRM's calculation leaves a tiny rounding residue.
The worker accepts that residue and checks all totals to the cent. **View** opens
Payment Info and cannot submit a refund.

The worker writes a receipt under `runtime/state/crm_stripe_refunds/` before
clicking **Save** in the Stripe dialog. It reloads CRM and verifies the new
refund transaction, retained payment history and fees, and zero Paid and
Balance Due. Only then can the queued workflow continue to the Salesforce
email. If the refund remains unconfirmed, use **Retry** on the original task
to reconcile the receipt. A pending receipt blocks another submission.
The next worker run loads these changes automatically.

## Partial copyright cancellation

The extension's Copyright - Cancel action carries a complete order design scan
and selected stable design IDs. `workers/copyright_cancel_designs.py` validates
this snapshot. All selected tabs use the existing full cancellation worker;
a proper subset uses the isolated partial workflow, which has no order-cancel
action. Resolve scope from the original selection, never from the number of
tabs left after removal. Full cancellation rechecks the complete design set
after the Sales Note save before proceeding.

For partial work, validate the exact Salesforce **[AUTO] Copyright Cancel -
Partial** draft before CRM mutations. Use `removeDesign(design, index, resource)`,
the action behind the red X, for each affected stable ID. Save Order, reload,
and verify each selected design is absent or has zero quantity and $0.00 total.
Verify the retained design identities, names, quantities, and subtotals. Do not
add the full-order Refund fee; the design removal already reduces the price.
The refund must equal the resulting negative Balance Due, with consistent
Grand Total and Paid values, and cannot exceed the payment's available refund.
Verify the new refund transaction, reduced Paid, zero Balance Due, and active
order status after reload. Non-Stripe payments use a Refund Pending Case naming
the partial refund amount. Whole-order cancelled-stock routing is skipped.

Receipts under `runtime/state/copyright_partial_cancellations/` retain the
original snapshot, reason, saved financial state, and stages. Record uncertainty
before refund/Case submission. A pending refund can reconcile to a matching
persisted refund; it must never submit a second refund automatically. An
uncertain Case submission stops for Salesforce review. Use the original queued
task for recovery, and do not remove its receipt to bypass a review stop.
Email confirmation receipts distinguish separate partial selections even when
their subjects match. Dry runs skip every CRM mutation and final submission.

A receipt still at `removed` can recover a refund completed separately while
the task was stopped. Before advancing it to `refunded`, verify the exact saved
refund amount, unchanged Grand Total and fees, reduced Paid, zero Balance Due,
all original transaction rows unchanged, and only matching new negative Refund
transactions. Save this checkpoint before repairing the note or sending email.
Changed payments without a matching refund keep the task stopped; recovery
never triggers an additional refund. Do not manually advance or delete the receipt.

The shared cancellation Sales Note helper waits for Edit Order to initialize
before reacquiring the order resource and setting its note draft. Only saved
notes count as already persisted; an existing draft still needs Save Order.
The partial workflow checks the note after reload, retries its save once if
missing, and reloads again. It verifies the retained designs and financials
after each save. A note still missing after the second save stops before
refund/email actions; recovery of an existing refund also repairs and verifies
the note before email. These worker changes load on the next run without an app
restart or extension reload. Retry the original queue entry with its original
selections and reason.

Offline verification is available with
`python -m unittest discover -s tests -p "test_copyright_cancel*.py"`.
The browser fixture `tests/fixtures/copyright_cancel_crm.html` covers red-X
removal, retained purchased-stock tabs, Save Order/reload, and partial refund
input/submission without accessing CRM or Salesforce. Browser tests use a
local ChromeDriver (`CHROMEDRIVER` can select its path).

## Core Helper: Click A Button By ng-click

This is the helper pattern used by product separator and auto splitter:

```python
def _click_ng_button(driver, ng_click, text=None):
    return bool(
        driver.execute_script(
            """
            const ngClick = arguments[0];
            const expectedText = (arguments[1] || '').toLowerCase();
            const buttons = Array.from(document.querySelectorAll('button,a,input[type=button],input[type=submit]'));
            const button = buttons.find((el) => {
              const ng = el.getAttribute('ng-click') || '';
              const text = (el.innerText || el.value || '').replace(/\\s+/g, ' ').trim().toLowerCase();
              const rect = el.getBoundingClientRect();
              return ng === ngClick && (!expectedText || text === expectedText) && rect.width >= 0 && rect.height >= 0;
            });
            if (!button) return false;
            button.scrollIntoView({block: 'center', inline: 'center'});
            button.click();
            return true;
            """,
            ng_click,
            text or "",
        )
    )
```

For payment/refund-sensitive pages, copy the safer variant from `crm_auto_splitter.py`, which refuses to click controls whose label matches refund wording.

## Core Helper: Click With Fallback

Use this pattern when clicking normal DOM controls:

1. Scroll the element into view.
2. Try normal Selenium click.
3. If intercepted or stale, use JavaScript click.
4. Keep the timeout bounded.

The existing workers name this helper `_click_with_fallback(driver, element)`.

## Shipping Transaction Edit And Save

Use this recipe when the task is about the shipping address or shipping transaction, not the whole order edit mode.

### 1. Open Order Or Report

The address validator can:

- Open a direct order URL when `--order-id` is supplied.
- Otherwise open one of the configured shipping-address reports and click the first matching order.

Direct URL:

```text
https://crm2.legacy.printfly.com/order/{order_id}
```

### 2. Find Shipping Section

Look for:

- `#order-shipping`
- A visible panel containing `Shipping transaction`
- A visible panel containing `Shipping info`
- A panel near `shipping-transactions`

Scroll the shipping section into view before searching buttons.

### 3. Click The Shipping Transaction Edit Button

Preferred selectors:

```xpath
.//a[contains(@ng-click, 'openShippingTransactionModal') and not(contains(@class, 'ng-hide'))]
.//button[contains(@ng-click, 'openShippingTransactionModal') and not(contains(@class, 'ng-hide'))]
.//div[contains(@id, 'shipping-transactions')]//a[translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='edit' and not(contains(@class, 'ng-hide'))]
```

Fallback selectors:

```xpath
//a[contains(@ng-click, 'openShippingTransactionModal') and not(contains(@class, 'ng-hide'))]
//button[contains(@ng-click, 'openShippingTransactionModal') and not(contains(@class, 'ng-hide'))]
//a[translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='edit' and not(contains(@class, 'ng-hide'))]
//button[translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='edit' and not(contains(@class, 'ng-hide'))]
```

Filter fallback `Edit` buttons by ancestor text. Only click an edit button if the surrounding text references shipping.

### 4. Wait For Shipping Modal

Wait for a visible modal containing:

```text
Shipping Transaction for
```

The modal may be inside a frame. Search current context, default content, and each frame.

### 5. Save And Verify Address

Click the modal button whose text contains:

- `Save & Verify Address`
- `Save and Verify Address`

Then wait for the Address Validation result modal or an inline valid state. Find
the candidate dialog by its title and Select button, since CRM can replace the
shipping editor while opening the dialog.

Handle outcomes:

- Existing saved address: select it if it matches the current address.
- Suggested validated address: select only if it matches closely enough. When
  the worker infers a missing house number from Address (cont), a candidate
  must start with that house number and have a compatible street suffix. The
  worker recognizes abbreviations such as Trace and TRCE. If CRM reports no
  candidates or the suggestions cannot confirm the inferred number, the worker
  discards its address edits, saves the Sales Note **Incomplete shipping
  address**, and applies **Issue - Shipping**. An empty popup or a mismatch on
  an address that already had a house number goes to manual review with the
  original address. The next worker run loads this change.
- APO/FPO or override path: set validation override when allowed.
- PO Box restrictions: apply `Issue - Shipping` for rush orders and for all Canadian orders, regardless of rush status. Other non-rush PO Boxes may use the allowed override path.

### 6. Final Modal Save

The final shipping transaction save is different from `Save Order`.

Find a button in the shipping modal or globally whose exact normalized text is `Save`:

```xpath
.//button[translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='save']
.//input[@type='submit' and translate(@value, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='save']
//button[translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='save']
//input[@type='submit' and translate(@value, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='save']
```

If normal Save is not reliable, the current script can call the modal Angular scope `send()` directly:

```javascript
const scope = resolveScope(modalRoot, (scope) => scope && typeof scope.send === 'function');
if (!scope || typeof scope.send !== 'function') {
  throw new Error('CRM modal scope is missing send().');
}
scope.send();
```

### 7. Verify Shipping Save

After final Save:

1. Wait until body text contains both the order ID and `Valid Address`, or the shipping panel contains `Valid Address`.
2. If CRM shows `Shipping transaction added successfully`, reload the direct order URL.
3. Re-check the shipping panel.
4. If still not confirmed, do one final reload and wait again.
5. Fail with a clear timeout message if the green valid-address state never appears.

## Report List Bulk Action Flow

Use this only for bulk report actions such as Stock Auto Ordering Unlocked. This is not the same as editing a single order.

The current `crm_unlock_orders.py` flow:

1. Open `CRM_LOCKED_URL`.
2. Login if needed.
3. Wait for report/order rows.
4. Select all target rows.
5. Wait for the right-side `Order Preview` panel.
6. Open the preview dropdown.
7. Type enough text to filter the option, such as `unloc`.
8. Select `Stock Auto Ordering Unlocked`.
9. Click `Apply`.
10. Confirm modal `OK`, unless dry-run.
11. Wait for `Update complete` or a lower report count.

When a user asks to save a specific order, do not use the Order Preview flow. Use the direct order edit/save recipe.

## Direct Date Or Note Change Flow

The shared CRM date and note helpers in `workers/crm_shipping_bypasser.py` use these editor steps. Shipping Bypasser uses the saved Due Date for in-house and Mach6 UPS shipments, including free shipping and NJ/ADD orders. Reviewed subcontractors use their saved Latest Ship Date. Reorder Stock uses the Due Date helper when its workflow calls for a date change.

### Production Date

1. Find visible `Edit Order`.
2. Click it.
3. Set the `Production Date` field.
4. Wait for `Selecting shipping method` to finish.
5. Acknowledge expected production date warning if present.
6. Find visible `Save Order`.
7. Click it.
8. If another expected warning appears, click `OK` and click `Save Order` again.
9. Wait for visible `Edit Order`.
10. Refresh the order and verify the production date equals the target date.

### Due Date

1. Find visible `Edit Order`.
2. Click it.
3. Set the `Due Date` field.
4. Click `Save Order`.
5. Wait for visible `Edit Order`.
6. Refresh the order and verify the due date equals the target date.

### Production Notes

1. Find visible `Edit Order`.
2. Click it.
3. Find the textarea near `Production Notes`.
4. Append the new note only if it is not already present.
5. Dispatch `input` and `change`.
6. Click `Save Order`.
7. Wait for visible `Edit Order`.
8. Refresh or re-read as needed.

### Suggest Different Item Sales Note

`workers/crm_stock_issue_item.py` saves its stock-issue follow-up in **Sales
Notes**. After the confirmed Salesforce email, enter Edit Order and wait for the
editor before resolving the resource and setting `addSalesNotes`. Preserve any
existing draft. Save Order, reload, and check `salesNotes` / `filteredSalesNotes`;
`addSalesNotes` is an unsaved draft and cannot confirm persistence. A missing
note gets one save retry, then stops for review. Production Notes stay intact
and cannot satisfy Sales Note verification.

Retry the original queue task to preserve its stock selection and confirmed
email receipt, including tasks previously stopped at `production_note`. A saved
Sales Note is reused. Next, verify the M6 Slack delivery unless the dashboard's
local **Post to M6** switch is Off, then apply and reload-verify `Issue - Stock`.
An intentional M6 skip records no delivery receipt and still permits the status
update. Keep existing email and Slack receipts to avoid duplicate sends.

## Dry Run Rules

Every destructive or final-save workflow should support `--dry-run`.

Dry-run should:

- Open CRM.
- Login if needed.
- Navigate to the target order/report.
- Find the controls.
- Enter edit mode if safe.
- Fill or calculate proposed values if safe.
- Stop before clicking final `Save`, final `OK`, order submission, or any external vendor submit button.
- Write a normal result payload saying what would have happened.

For shipping address validation, dry-run reaches a valid-address state but skips final modal `Save`.

For report bulk update, dry-run should skip the final confirm `OK`.

For SanMar or external stock ordering, dry-run must never submit the vendor order.

## Worker Result Contract

At the end of every worker, write `last_result.json` through `write_result_payload`:

```python
write_result_payload(
    "crm.my_new_action",
    "crm_my_new_worker.py",
    True,
    "Updated order 1234567 successfully.",
    {
        "action": "my_new_action",
        "order_id": "1234567",
        "order_ids": ["1234567"],
        "dry_run": dry_run,
        "details": details,
    },
)
```

On failure:

```python
write_result_payload(
    "crm.my_new_action",
    "crm_my_new_worker.py",
    False,
    str(exc),
    {
        "action": "my_new_action",
        "order_id": order_id,
        "dry_run": dry_run,
    },
)
```

Also take a screenshot on failure when a browser is available.

## Status Payloads During Long Runs

For multi-order workflows, write live status with `write_status_payload`:

```python
write_status_payload(
    "crm.my_new_action",
    f"Processing order {order_id}.",
    stage="editing_order",
    current=index,
    total=total,
    order_id=order_id,
)
```

The server/UI can poll this while the worker runs.

## Server And UI Integration

If adding a new automation to the dashboard:

1. Create a new worker under `workers/`.
2. Add a script path constant in `server.py`.
3. Add a runtime dict and lock if the worker can run independently.
4. Add a start function that launches the worker subprocess.
5. Delete stale `last_result.json` before launch.
6. Read the new result payload after completion.
7. Persist state/history.
8. Add route(s) in `routes/work_routes.py`.
9. Add buttons/status cards in `ui_panel.html`.

Existing route patterns include:

- `/crm/process/<mode>` and `/crm/process/status`
- `/crm/address-validator` and `/crm/address-validator/status`
- `/crm/order-goods` and `/crm/order-goods/status`
- `/crm/shipping-bypasser` and `/crm/shipping-bypasser/status`
- `/crm/product-separator` and `/crm/product-separator/status`
- `/crm/auto-splitter` and `/crm/auto-splitter/status`

Use a queue wrapper for user-triggered dashboard actions so overlapping CRM actions do not fight over the same Chrome profile.

## Safety Rules

- Never run two CRM workers against the same Chrome profile at the same time.
- Keep `CRM_PROFILE_DIR` isolated from Paycom, Slack, and SanMar profiles.
- Reject non-7-digit order IDs before navigating.
- Keep all waits bounded. Do not infinite-loop on CRM loading states.
- Never consider a save successful just because a click returned.
- After important saves, refresh and verify the data persisted.
- Stop for manual review when CRM displays a red error popup or a warning not explicitly handled.
- Do not click refund/payment controls unless the task explicitly requires it and the selector is very narrow.
- Keep login credentials in Windows Credential Manager. Keep private report URLs in ignored local `config.py`.
- On another computer, run visible mode first to confirm selectors and login.

## Troubleshooting

### CRM opens login or "Not authenticated"

Reload the target order URL after login. If it still says `Not authenticated`, clear the CRM profile or login manually in visible mode.

### `Edit Order` is visible but click does nothing

Switch to the correct CRM frame/context and try the `ng-click` route:

```python
_click_ng_button(driver, "editModeOn();", "edit order")
```

If that fails, call:

```javascript
runInAngular(s, () => s.editModeOn());
```

### `Save Order` click returns but save never completes

Poll both Angular state and visible controls:

- `s.saving`
- `s.editMode`
- `Edit Order` visible
- `Save Order` hidden
- `Save Order` disabled

Also scan red error text. If CRM says the save is blocked, raise manual review.

### Date changes do not persist

Refresh the order and re-extract the date. If CRM reverted the value, fail clearly and include expected vs actual. Production date may require acknowledging a shipping-method warning before saving.

### Shipping modal final Save not found

Search inside the modal and globally. Some modal buttons render outside the modal container. If the visible button path fails, resolve the modal Angular scope and call `send()`.

### Address becomes valid but order page does not show it

Reload the direct order URL. The current validator handles the success banner by reloading and checking the shipping panel again.

## Prompt Template For Codex On Another Computer

Use this prompt when asking Codex to build a new CRM order edit/save automation:

```text
Read docs/CRM_ORDER_EDIT_SAVE_RUNBOOK.md first. Build a new worker that edits CRM order <ORDER_ID> and saves it.

Use the existing repo patterns:
- Selenium through automation_runtime.py.
- Direct order URL https://crm2.legacy.printfly.com/order/{order_id}.
- Login recovery from the existing CRM workers.
- Switch to the CRM Angular app context before interacting.
- Enter edit mode using ng-click editModeOn(); with text "edit order", falling back to visible button click, then Angular scope editModeOn().
- Verify edit mode before changing fields.
- Make the requested field changes through Angular scope or DOM inputs with input/change events.
- Save using ng-click saveOrder(); with text "save order", falling back to Angular scope saveOrder().
- Wait until CRM exits edit mode, then refresh and verify the changed field persisted.
- Support --dry-run that stops before final Save.
- Write last_result.json using write_result_payload.
- Screenshot and write a failure payload on exceptions.

Do not mark success until the saved value is verified after refresh.
```

## Minimal Worker Skeleton

```python
import argparse
import os
import sys
import time

from selenium.common.exceptions import TimeoutException

from workers._bootstrap import ensure_project_root
ensure_project_root()

from automation_runtime import (
    build_chrome_driver,
    kill_stale_chrome,
    safe_driver_quit,
    safe_get_with_partial_load,
    safe_take_screenshot,
    write_result_payload,
)
from config import CRM_HEADLESS, CRM_PROFILE_DIR


def normalize_order_id(value):
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) != 7:
        raise ValueError("Order ID must be a 7-digit CRM order ID.")
    return digits


def run(order_id, dry_run=False):
    order_id = normalize_order_id(order_id)
    driver = None
    try:
        kill_stale_chrome(CRM_PROFILE_DIR, "CRM")
        driver = build_chrome_driver(CRM_PROFILE_DIR, CRM_HEADLESS)
        order_url = f"https://crm2.legacy.printfly.com/order/{order_id}"

        safe_get_with_partial_load(driver, order_url, f"CRM order {order_id}")
        # TODO: call the repo's login/context helpers or copy them from an existing CRM worker.
        # TODO: wait for CRM Angular order scope.
        # TODO: enter edit mode.
        # TODO: change fields.

        if dry_run:
            return write_result_payload(
                "crm.example_edit_order",
                "crm_example_edit_order.py",
                True,
                f"Dry run reached edit-ready state for order {order_id}; skipped Save Order.",
                {"order_id": order_id, "dry_run": True},
            )

        # TODO: click Save Order and verify after refresh.

        return write_result_payload(
            "crm.example_edit_order",
            "crm_example_edit_order.py",
            True,
            f"Saved order {order_id}.",
            {"order_id": order_id, "dry_run": False},
        )
    except Exception as exc:
        if driver is not None:
            safe_take_screenshot(driver, f"crm_example_edit_order_{order_id}_error")
        write_result_payload(
            "crm.example_edit_order",
            "crm_example_edit_order.py",
            False,
            str(exc),
            {"order_id": order_id, "dry_run": dry_run},
        )
        return 1
    finally:
        safe_driver_quit(driver, CRM_PROFILE_DIR)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--order-id", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = run(args.order_id, dry_run=args.dry_run)
    sys.exit(0 if isinstance(result, dict) and result.get("success") else 1)
```

## Final Verification Checklist

Before trusting a new CRM edit/save automation:

- It runs in visible mode on one known safe test order.
- It supports `--dry-run`.
- It refuses invalid order IDs.
- It logs in or recovers from saved-session login.
- It switches into the correct CRM app context.
- It can prove edit mode opened.
- It changes only the intended field(s).
- It clicks or calls the correct save action.
- It handles known warning modals narrowly.
- It waits until edit mode ends.
- It refreshes the order and verifies the target value persisted.
- It writes `last_result.json`.
- It takes a screenshot on failure.
- It releases/quits Chrome cleanly.
