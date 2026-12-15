# CRM Order Assistant

Private Manifest V3 extension for the Automation project's CRM pages. It provides local order-page dark mode, native editing and stock ordering across orders in one Chrome window, bulk stock and print-area editing within an order, queued single-order tools, list selection and rush highlighting, reliable Salesforce tab reuse, and an automatic Orders email sender default. CRM lists support selecting orders, opening tabs, and applying Sales Reviewed from Order Preview. Queued tools remain scoped to individual order pages.

## Install locally

1. Open the dedicated CRM Chrome profile. From the Automation app, use the CRM Chrome-profile setup action if needed.
2. Visit `chrome://extensions` in that profile and enable **Developer mode**.
3. Choose **Load unpacked** and select this `crm-order-dark-mode-extension` folder.
4. Pin **CRM Order Assistant** and open its toolbar popup. Use **Edit Selected** for CRM orders in that window, or the **Dark mode** toggle at the top right for styling. The order page also provides single-order Manual Process, Cancel, Reachout, and Stock Issue controls.

Preferences are stored locally in that Chrome profile and survive extension reloads. Clearing Chrome extension data removes them.

After extension updates, reload the extension at `chrome://extensions` and refresh open CRM order/list and Salesforce pages. Updates that also change the local Automation app require an app restart as noted below.

### Auto-Consolidate draft

From a saved CRM order, open **Manual Process > Splitter/Consildator**. Choose
**Splitter** to queue Auto Splitter or **Consolidator** to prepare a roster draft.
For a roster draft, select the personalization lettering in the worker's first Design Studio
proof. The worker reads the actual text field and uses that position on
comparable designs. Once the scan finishes, **Review roster** shows each
garment's source design, size, color, price, and editable name. Confirm the
names to view or copy the confirmed roster as JSON.

Restart the local Automation app, reload the extension at `chrome://extensions`,
and refresh the order page to load the draft and review controls.

Version **1.6.2** removes **Auto-Process** from order pages and **Process current order** from the toolbar popup. Manual Process, Cancel, Reachout, and Stock Issue remain available on order pages, with queue status and completion refreshes. Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM order pages to load this removal; no local Automation app restart is needed.

## Sales Reviewed on CRM lists - 1.8.78

The green **✓** replaces the dropdown arrow next to **Apply** in **Order Preview**.
Select orders and click it to apply **Sales Reviewed** when the report supports
it. The shortcut clicks **OK** on CRM's matching confirmation. Check the
result in Order Preview.
For other statuses, type in the status field, choose the suggestion, and click
**Apply**.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM lists.
The local Automation app can stay running.

## Close already ordered stock - 1.8.74

**Quick Edits > Order Stock** shows **Already ordered**, unchecks the order,
and closes its matching tabs in the original Chrome window when CRM inventory
or matching purchase receipts confirm stock for every active product tab.
Other skips, including orders with remaining locked or manual stock, stay open.
Tabs with unsaved edits, dialogs, changed stock, or uncertain requests stay open
for review.

Resolve open edits, reload CRM Order Assistant at `chrome://extensions`, and
refresh open CRM order pages. The local Automation app can stay running.

## CRM frame recovery - 1.8.73

When **Scan this window** or the checks before **Edit Selected** or **Push Back**
cannot find the order's CRM frame uniquely, the All Orders editor refreshes the
affected order tab up to twice. If the frame returns, the action continues. The
order row shows **Manual review required** if both attempts fail or if unsaved
edits, open dialogs, or pending work prevent a safe refresh.

Resolve open edits, reload CRM Order Assistant at `chrome://extensions`, and
refresh open CRM order pages. The local Automation app can stay running.

## All Orders toolbar - 1.8.72

Select the orders you want to work on and click **Edit Selected**. Use
**Deselect Errors** to uncheck selected orders with errors and keep their results
visible. The button turns red when there are selected errors you can uncheck.

The **Quick Edits** arrow contains **Push Back**, **Order Stock**, and **Refresh**.
**Refresh** reloads the checked orders' CRM tabs, including duplicates in the
original Chrome window. Tabs with unsaved edits, open dialogs, or pending work
stay open for review. Selections and stock results stay visible after a refresh.

The sort control to the right of **Expand editor** offers **Errors first**,
**Successful first**, and **Order number**. Errors first is the default and uses
ascending order numbers when there are no errors. Successful first prioritizes
confirmed stock or completed saves. The chosen sort follows the window's batch
between the popup and expanded editor.

Resolve open edits, reload CRM Order Assistant at `chrome://extensions`, and
refresh open CRM order pages. The local Automation app can stay running.

## Close confirmed stock orders - 1.8.71

**Quick Edits > Order Stock** unchecks each fully confirmed order and closes its
matching CRM tabs in the original Chrome window as soon as that order finishes.
This includes matching duplicates opened while CRM was ordering. **Stock ordered
· Tab open** means a tab still needs attention. Hover over the result for the
reason. Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM
order pages after resolving open edits.

## Push Back after Order All Selected - 1.8.70

After **Order Stock** finishes, use **Quick Edits > Push Back** on checked
orders whose tabs stayed open, including orders that show **No purchase plan**.
Push Back can start a fresh date edit after **Save All** and reads the current
dates from each order. Reload CRM Order Assistant at `chrome://extensions` and
refresh open CRM order pages after resolving any open edits.

## Push Back quick edit - 1.8.69

In **All Orders editor**, use the square arrow beside **Deselect Errors**
and choose **Push Back**. Each checked order moves one calendar day later from
its own Production Date. Orders with missing dates or a new Production Date on
or after their Due Date are unchecked with a reason. The quick edit uses each
order's current Due Date as its cutoff and keeps that date in place.

From the scanned list, Push Back opens the eligible orders, applies the new
dates, and saves after CRM's shipping checks. If the orders are already in
**Edit Order**, use **Save All** after reviewing the new dates. When other shared
edits are pending, use **Apply changes** to apply them together. Clear any staged
Production Date from the calendar before switching to Push Back. If CRM asks
for review or needs more time to check shipping, use the listed order status
and the editor's regular **Recheck orders** and **Save All** controls.

After resolving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local Automation app can stay running.

## Order All Selected - 1.8.68

In the toolbar popup or expanded editor, check the orders you want to submit
and choose **Quick Edits > Order Stock**. The action skips unchecked orders, including
orders automatically unchecked after an edit error. Each row shows one stock
status in place of its product-tab count. Hover over a result for product-tab
details. **Edit Selected** clears the stock messages and brings back the
product-tab counts. Confirmed orders still close when safe.

Reload CRM Order Assistant at `chrome://extensions` and refresh the open CRM
order pages. The local Automation app can stay running.

## Print area notes on CRM lists - 1.8.67

Click **Notes - Print Area** in a CRM list header to hide the print area notes
and make room for customer artwork. The heading is crossed out while notes
are hidden. Click it again to show the notes. Notes start visible when you
reload the page or open another report.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM lists.
The local Automation app can stay running.

## Window ordering and bulk date edits - 1.8.66

**Order All in Window** shows stock results on the existing order rows. Once
CRM confirms every submitted product tab for an order, the extension closes
its order tabs in that window if they are still safe to close. **Rescan** removes
the closed orders so you can work on the remaining tabs.

**Scan** can [refresh an order](#crm-frame-recovery---1873) when its CRM frame is
missing or ambiguous. **Apply changes** unchecks each order that
fails validation or applying and continues with the remaining selections. The
excluded order stays open for review. During a date change, the extension
clicks **OK** on CRM's **Ground Shipping is not available for this date**
warning. Other dialogs still require review. Use **Save All** to save the
included edits.

Resolve open edits, reload CRM Order Assistant at `chrome://extensions`, and
refresh the open CRM order pages. The local Automation app can stay running.

## Artwork approval and Sales Reviewed shortcuts - 1.8.65

In the order view, check or uncheck **Artwork Auto Approved?** beside **YES**
or **NO** under **Art Notes**. The checkbox reflects the saved setting. The
extension uses CRM's native **Edit Order** and **Save Order** to save the change
and verify the result.

The green **✓** beside the status field applies **Sales Reviewed** in one click.
To apply a different status, type it in the status field, choose the suggestion,
and click **Apply**. If CRM asks for review after either shortcut, check the
order before trying again.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM order
tabs. The local Automation app can stay running.

## Artwork Quick Edits - 1.8.64

In the order view, use **Halftones** or **Flatten** below the print-area notes.
The two shortcuts reflect the current settings and appear where CRM offers the
corresponding checkbox in **Edit Order**. The extension saves the change for
that print area through **Save Order** and checks the saved value. If a save
needs review, check the order in CRM before trying again.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM order
tabs. The local Automation app can stay running.

## Bella+Canvas supplier searches - 1.8.63

On CRM orders and in **Edit Order**, the **S&S** link uses the Bella+Canvas
style without the SanMar `BC` prefix or the CRM-only `C` suffix. For example,
CRM style `3010C` searches for `3010` on S&S and `BC3010` on SanMar. S&S style
variants keep their suffixes, such as `3001CVC`.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM
order tabs. The local Automation app can stay running.

## Reorder notes for the selected design tab - 1.8.62

In **Edit Order**, select a design tab on the current order, then click a previous
order number in customer history. The first click adds a line such as
`Tab 1 is an EXACT reorder of 5419319` to the Art Notes draft. Click the same
order number again on Tab 1 to replace that line with
`Tab 1 is a SIMILAR reorder of 5419319`. Further clicks toggle between the two.

Click a previous design's **PO** to include its source tab in the note, such as
`Tab 1 is an EXACT reorder of 5419319 tab 3`. Each current tab can have several
reorder lines. The extension preserves other draft text and the artwork approval
setting. Click **Save Order** when you're ready to save the draft.

In standard view, order numbers and POs still save exact-reorder notes
automatically with **Artwork Auto Approved?** enabled.

Reload CRM Order Assistant at `chrome://extensions` and refresh your open CRM
order tabs. The local Automation app can stay running.

## Stock Issue delivery date - 1.8.61

On a CRM order, open **Stock Issue > Extension Required**, select the affected
sizes, and enter the **Estimated stock delivery date**. The dialog reads the
saved CRM Due Date and shows the requested extension through the first weekday
after the stock arrives. It skips Saturdays and Sundays. A Friday, December 11
due date and Monday, December 14 stock arrival request **2 business days**.

The same calculation applies to single and combined reachouts. If the CRM Due
Date changes after you preview a combined email, review the updated extension
and preview it again before queueing.

Reload CRM Order Assistant at `chrome://extensions` and refresh your open CRM
orders. The local Automation app can stay running.

## SanMar delivery estimates and cutoffs

On SanMar, open **Check inventory and pricing** to see **Est. Delivery** and
**Order By** under each warehouse. At the warehouse's cutoff, the order moves
to the next business day and the row shows **Ships next business day**.
Cutoffs are displayed in Eastern time as EST in winter and EDT in summer.
Open drawers update at cutoffs and at midnight in each warehouse's time zone.

Robbinsville, NJ shows **Est. Pickup: Today** before **1 p.m. ET** on business
days. At or after the cutoff, and on closed days, it shows the next pickup
date. The warehouse schedule skips weekends, Memorial Day, Independence Day,
Labor Day, Thanksgiving, Christmas Eve, Christmas Day, New Year's Eve, New
Year's Day, and the Friday or Monday observance of Independence Day, Christmas
Day, and New Year's Day when they fall on a weekend. The transit calendar uses
UPS Ground holiday rules, so packages already in transit can arrive on
Christmas Eve. [UPS holiday schedule](https://www.ups.com/us/en/support/shipping-support/shipping-services/holiday-shipping-schedule)

UPS Ground transit uses the **Estimated ETA** column of the warehouse shipping
reference. Richmond takes 1 business day, Cincinnati takes 2, Jacksonville,
Minneapolis, and Dallas take 3, Phoenix takes 4, and Reno and Seattle take 5.
Confirm the delivery date for your address at checkout. Phoenix's 4 p.m.
Arizona cutoff is displayed as 6 p.m. EST or 7 p.m. EDT. [SanMar cutoff times](https://www.sanmar.com/resources/shipping-cutoff-times)

In **1.8.75**, the drawer replaces **No Companions Available** with **View as**.
On products with companions, **View as** appears alongside their selector.
**Rush Order Tees** starts selected and shows the usual warehouse order and NJ
pickup. Select **Mach6** for standard UPS Ground estimates to San Diego, CA
92154. The drawer sorts by earliest arrival, with closer warehouses first on
ties, and keeps entered quantities with their warehouse. The view selection
carries over when the drawer updates and returns to Rush Order Tees on page reload.

Mach6 applies a 4 p.m. cutoff in each warehouse's local time, including
Robbinsville for shipping. The planning estimates use two transit business days
from Phoenix and Reno, three from Seattle and Dallas, four from Minneapolis,
Cincinnati and Robbinsville, and five from Jacksonville and Richmond. Confirm
the actual delivery date with the Mach6 ship-to address at checkout.
[SanMar cutoff times](https://www.sanmar.com/resources/shipping-cutoff-times) ·
[UPS Ground maps](https://www.ups.com/maps/) ·
[Phoenix map example](https://imlss.com/assets/Locations/Location%20map/Phoenix%20Shipping%20Map.pdf) ·
[New Jersey transit data](https://pick3pl.com/ground-shipping-from-new-jersey)

Reload CRM Order Assistant at `chrome://extensions`, allow access to
`www.sanmar.com` if Chrome asks, and refresh open SanMar tabs. The local
Automation app can stay running.

## Similar reorders by print method - 1.8.58

In customer history, click a previous order's orange **Screen Printing** or
**HD Digital** icon in the **Summary** row. Screen Printing saves this Art Note
on the current order, using the order number from that row:

```text
This is a SIMILAR reorder of 1234501
1. Print method is now HD Digital
```

HD Digital uses `Screenprinting` on the second line. The extension appends the
note through **Save Order** and preserves the artwork approval setting. If
**Edit Order** is already open, the save also includes your other edits.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM order
tabs. The local Automation app can stay running.

## Salesforce Account sidebar visibility - 1.8.55

Use the red **×** to hide the **Activity / Chatter / Settings** panel or the
**Messages** card independently. The eye menu's **Salesforce visibility**
eyedropper also works on **Tax Exempt Status**, **Inside Brand Tag**, Account
header actions such as **Sync Account From CRM2**, and Activity controls
such as **Log a Call** and **Only show activities with insights**. A pick
hides the control without running its action.

Use **Unhide** to restore items and the lock to hide or show the red **×**
buttons. Reload CRM Order Assistant at `chrome://extensions` and refresh open
Salesforce Account pages. The local Automation app can stay running.

## Salesforce Account visibility - 1.8.54

On a Salesforce Lightning Account, click the red **×** beside a related list
title to hide the whole card. This includes **Notes**, **Opportunities**,
**Cases**, **Files**, and other related lists in the Account layout.

To hide an individual field in the Account header, open the extension and
choose **Salesforce visibility** (the eye icon), then click the eyedropper.
Point at a field such as **Account Status**, **Phone**, or
**Join Customer Session** and click to hide its label and value together.
Press **Esc** or click **Done** to finish.

Use **Unhide** in **Salesforce visibility** to restore a card or field, and
use the lock to hide or show the red **×** buttons. Choices apply to matching
Accounts on the same Salesforce site in this Chrome profile and affect the
on-screen layout only. Reload CRM Order Assistant at `chrome://extensions`
and refresh open Salesforce Account pages. The local Automation app can stay running.

## Quick previews on CRM lists - 1.8.52

Click the magnifying glass beside **Show Images & Sizes** to switch **Design
Previews** and **Customer Artwork** on or off together using CRM's **Apply** action.
The button is filled when both options are on and outlined when both are off.
A dashed outline means one option is on. Click to enable both.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM lists.
The local Automation app can stay running.

## CRM list visibility - 1.8.50

On a CRM list, open the extension popup and select **Order visibility**, then
click the eyedropper. Click each element you want to hide and press **Esc** or
click **Done** to finish. Picks apply to matching elements on CRM lists in this
Chrome profile. Use **Unhide** beside an item labeled **CRM list** to restore it.

On **Non High Value Goods - Unreviewed DS Orders**, **Hide orders with issues**
also hides Production Date headers for groups containing only excluded orders.
Groups with applicable orders remain available to expand. Click the crossed-out
eye to restore the hidden rows and headers.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM lists.
The local Automation app can stay running.

## Exact reorder by design tab - 1.8.49

In standard view, click a design's **PO** in customer history to save an
exact-reorder Art Note that names the old order and design tab, such as
`This is an EXACT reorder of 1234501 tab 3.` The extension uses the old
order's design row order and checks it against CRM's displayed tab count.
This action uses the [existing exact-reorder save](#exact-reorders-from-customer-history---1841),
including **Artwork Auto Approved?**. In **Edit Order**, a PO click updates the
[current tab's Art Notes draft](#reorder-notes-for-the-selected-design-tab---1862).

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM
order pages. The local Automation app can stay running.

## Quick Edits, order number copy, and edit-mode visibility - 1.8.45

Click an order number under **Related Design Studio Orders** to copy its
digits and highlight the matching order in customer history.

Use the square **Quick Edits** arrow on a Front or chest print-area heading.
Each preset applies to that design tab:

- **Left Chest** changes the selected area to **Front-Left Chest**.
- **Right Chest** changes the selected area to **Front-Right Chest**. Available
  in version **1.8.53** and later.
- **Zipper** changes a selected **Front** area to **Front-Left Chest** and
  adds **Front-Right Chest** if needed. Starting from either chest area keeps
  it in place and adds the opposite chest if it is missing.
- **Pants** adds a second **Front** area when the design has only one.

New areas use the selected area's print method.
From the order view, the extension opens the native editor, saves, and checks
the resulting order. If **Edit Order** is already open, the preset applies
in the editor for you to review and keep with **Save Order**. If CRM shows
a save error or the saved changes cannot be verified, review the order before
trying the preset again.

In **Edit Order**, use the **Order visibility** eyedropper to pick elements
you want to hide while editing. **Unhide** lists these picks with an
**(Edit Order)** label. Picks made in the order view apply there. Press **Esc**
or click **Done** to finish picking.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local Automation app can stay running.

## Preview and restore hidden elements in the CRM picker

Open **Order visibility** and click the eyedropper on a CRM order, in
**Edit Order**, or on a CRM list. Hidden elements for the current view reappear
with translucent red boxes. Click a red element to unhide it. Click a visible
element to mark it red and hide it when you leave the picker. Each click saves
the visibility choice in the current Chrome profile.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh the CRM pages. The local Automation app can stay running.

## Toggle the element picker - 1.8.44

On a CRM order in view mode, open **Order visibility** and click the
eyedropper. Click each highlighted element you want to hide. The picker stays
active between clicks. To finish, press **Esc**, click **Done** on the order
page, or reopen **Order visibility** and click the highlighted eyedropper.
Each pick saves as you go and can be restored using the visibility controls.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local Automation app can stay running.

## Customer history on order load - 1.8.42

Customer history opens automatically on orders with enabled purple customer
stats, including when CRM takes longer to initialize the history button.
Closing the panel manually keeps it closed for that visit.

After resolving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order tabs. The local Automation app can stay running.

## Exact reorders from customer history - 1.8.41

The extension opens customer history when an order loads with the purple
customer stats panel. Click an order number under **Related Design Studio
Orders** to scroll to and highlight that order in the history on the left.

In standard view, click an earlier order number in the left panel to append the
exact-reorder Art Note to the current order, turn on **Artwork Auto Approved?**,
and save.
If the editor is already open, the click updates the
[current tab's Art Notes draft](#reorder-notes-for-the-selected-design-tab---1862).
Saved Art Notes are preserved. Use Ctrl+click (Cmd+click on Mac) to open a previous
order normally. If the save needs review, check the current order in CRM and
refresh the tab before trying again.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM
order tabs. The local Automation app can stay running.

## Date edits with existing duplicate print areas - 1.8.40

**All Orders editor** can apply **Due Date** and **Production Date** changes to
orders with two existing **Front** print areas, such as zip hoodies with separate
chest artwork. Both areas are preserved. Duplicate-location validation runs
when the draft includes print-area edits for the order.

After resolving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh the CRM order tabs. The local Automation app can stay running.

## Recheck slow shipping checks - 1.8.39

In **All Orders editor**, **Apply changes** gives CRM up to two minutes per
order to finish the shipping check triggered by a bulk date change. Orders that
reach the limit stay pending with their unsaved edits in place. Select **Recheck
orders** to check those same open editors and acknowledge the ground-shipping
warning if it appears. Rechecking leaves the draft in the editor. Once all
included orders finish applying, review any remaining CRM dialogs and use
**Save All**.

After resolving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh the CRM order tabs. The local Automation app can stay running.

## Supplier links in Edit Order - 1.8.35

In **Edit Order**, **Check Stock** shows **S&S / Sanmar** for the selected
product. Each link opens a new tab using the same style mappings as the
supplier links in view mode. The links follow CRM's selected product and
appear when its stock check is available.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Eyedropper in Order visibility - 1.8.34

Click the eyedropper beside the lock at the top of **Order visibility** to
start **Pick an element**. After saving open edits, reload CRM Order Assistant
at `chrome://extensions` and refresh open CRM order pages. The local app can
stay running.

## Most recently hidden items first - 1.8.33

The **Unhide** list in **Order visibility** shows hidden panels and picked
elements from newest to oldest. If you unhide an item and hide it again, it
moves to the top. Items without a saved hide time appear below newly hidden
items.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Unhide without jumping to the top - 1.8.32

Click **Unhide** in **Order visibility** to restore an item and keep your
place in the list. Keyboard focus moves to the neighboring row so you can
keep unhiding items.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Pick elements across the order page - 1.8.31

Choose the **Pick an element** eyedropper in the eye-slash menu, then point
at an element in the order header, main content, or side panels. Click the
highlighted element to hide it. The same choice applies to matching elements
in other orders in this Chrome profile. Layout differences can prevent a match.
Use **Unhide** in the eye-slash menu to restore a pick.

Picked elements appear in **Edit Order** and print. **Edit Order**, **Save
Order**, and CRM dialogs stay available. After saving open edits, reload
the extension at `chrome://extensions` and refresh the CRM order pages.
The local app can stay running.

## Hide design buttons - 1.8.30

Hide **Production Art (Testing)** and **Upload Names and Numbers** independently
using **Pick an element** or the checkboxes under **Hide order details** in
the eye-slash menu. Uncheck a button to restore it across orders and design tabs
in the Chrome profile. CRM still shows these buttons in **Edit Order** and
print when its native rules allow them.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Pick order details to hide - 1.8.29

On a CRM order in view mode, open the **eye-slash menu** beside **Dark mode**
and choose **Pick an element**. Point at a labeled field in the order notes
or design summary, then click the highlighted field. For example, picking
**Design Name** hides its label and links. Press **Esc** or click **Done**
to exit the picker.

A pick applies to matching fields across orders and design tabs in this
Chrome profile. To restore a picked field, open **Order visibility** in the
eye-slash menu and click **Unhide** beside it. Picked fields appear in **Edit
Order** and print output.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Hide individual order details - 1.8.28

Open **CRM Order Assistant** and click the **eye-slash icon** beside **Dark
mode**. Under **Hide order details**, check **Event Date**, **Stock Checked**,
**Design Tags**, **Art Points**, or **Related Design Studio Orders** to hide
that field. Uncheck it to show it again.

Changes apply to open and future CRM orders in this Chrome profile, including
every design tab. The fields start visible and appear in **Edit Order** and
print output. The existing lock controls the red **×** buttons on panel
titles. The detail checkboxes remain available while the lock is closed.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Hide issue orders in the CRM report

Click the eye beside **Non High Value Goods - Unreviewed DS Orders** to show
only the orders eligible for **Open Applicable** and **Select Applicable**.
Starting with **1.8.50**, this also hides Production Date headers for groups
containing only excluded orders. Click the crossed-out eye to restore the issue
rows, their image previews, and the date headers.
The number immediately to the right of the eye shows how many orders the filter
hides on the current page, including **0** when the filter is off. Click the eye
to change visibility.

To select a range on this report, click the first order row, then hold **Shift**
and click the last row. You can also hold **Shift** for both clicks. The range
replaces the current selection and includes only visible orders that qualify
for **Select Applicable**. It skips issue orders even when the eye shows them.

Clicking the eye leaves your selections in place. The issue-opening buttons can
still open hidden issue rows on the current report page. Starting with **1.8.27**,
the eye remembers your choice in the current Chrome profile across refreshes and
when you return to the report. Issue rows are visible by default.

Reload CRM Order Assistant at `chrome://extensions` and refresh the CRM report.
The local app can stay running.

## Supplier search links - 1.8.25

Under **Items on this design**, **S&S** and **Sanmar** replace **Alpha Stock**.
Both open a search in a new tab using the Shipping Bypasser style rules. For
example, `G500` searches for `5000`, and an unmapped style uses its CRM ID.
The extension adds the links after CRM renders the product rows. Vendor pages
load when you open a link.

Reload CRM Order Assistant at `chrome://extensions` and refresh the CRM order
pages. The local app can stay running. After editing Shipping mappings, run
`python workers/export_vendor_stock_styles.py` from the repository root with
the project's virtual environment, then reload the extension and refresh the
orders to use the updated mappings.

## Embroidery reachout print methods - 1.8.24

In **Reachout > Oversize EMB to HDD** or **Reachout > Complicated EMB**, select
the affected print areas and choose **HD Digital** (the default) or **Screen
Printing**. One method applies to all checked areas. The worker saves the
change in CRM and reloads the order to verify it before sending the Salesforce
email. An unverified save stops the task for review before email. Retrying the
original task keeps its method and area selections. If the selected areas already
have the requested method, the worker proceeds with the existing email receipt
checks. Both Complicated EMB feedback choices use the same print-method selection.

Restart the local Automation app, reload CRM Order Assistant at
`chrome://extensions`, and refresh the open CRM order pages after saving any edits.

## CRM list buttons and Salesforce placement - 1.8.23

CRM lists show two groups below **Show Images & Sizes**. Each opening action
opens one background tab per matching order in the current Chrome window and
keeps the report active. The actions work on the currently loaded page.

- **Open Stock Issues**, **Open Copyrights**, and **Open Design Issues** match
  CRM's teal, maroon, and navy statuses, including dimmed and highlighted rows.
  **Open All Issues** opens every order excluded by **Open Applicable**, including
  other status colors and dimmed orders. These four buttons preserve the selection.
- **Open Selected** is the gold button beside **Open Applicable** and
  **Select Applicable**. It opens the orders you currently have highlighted,
  regardless of their status color, and keeps them selected.

Salesforce links clicked from a CRM order open immediately to the right of that
order tab. The extension places a reused Salesforce tab there too, including
one from another window in the same Chrome profile. See [Salesforce tab reuse](#salesforce-tab-reuse).

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM lists
and orders. The local Automation app can stay running.

## Slow order saves - 1.8.22

**Save All** starts the native saves together and checks each order for up to
two minutes. Orders appear as saved individually when CRM finishes. The popup
shows a new CRM validation or error message on the affected order. A save that
reaches the wait limit stays pending. Select **Check save status** to compare
the current page with the applied changes. Each check reads the open CRM page
without refreshing or resubmitting the order.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Today marker in order calendars - 1.8.21

The **Due Date** and **Production Date** calendars in **All Orders editor**
outline today's date in teal and show **Today** in the legend. If today is also
a current order date, it keeps its amber fill inside the teal outline.

After saving open edits, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local app can stay running.

## Bulk order dates - 1.8.20

In **All Orders editor**, select the orders, click **Edit Selected**, and
open **Due Date** or **Production Date** under **Order dates**. The calendar
marks current dates in amber and shows their order numbers in the day's tooltip.
The date button turns blue and shows the selected minimum for that field. Orders
with a blank date get the selected day. Earlier dates move forward to it, and
orders already on that day or later keep their dates. Before applying changes,
click a blue date button to clear its staged date. Click it again to reopen the
calendar.

Production Date must fall before the order's Due Date. If a production change
would land on or after its Due Date, **Apply changes** unchecks the order and
shows its Due Date. Stage a later Due Date in the same batch if you want the
order included before applying.

Choose **Apply changes** to start date updates across the affected orders
together. **Save All** becomes available after all CRM shipping checks finish.
The Production Date field works even when CRM renders its calendar elsewhere
on the page. CRM clears Production Date when Due Date changes, so the editor
selects each order's original production date again if it fits the new date
range. If CRM's calendar disallows that production date, choose a new Production
Date before applying. CRM may recalculate shipping and show a warning. The
extension acknowledges the ground-shipping warning. Review any remaining
dialogs on the order pages, then choose **Save All**. The batch closes its unchanged editors and saves
orders with pending changes. Shared print-area and note edits still apply to
included orders whose dates already meet the selected minimum. The editor
checks the dates on each saved page.

Reload **CRM Order Assistant 1.8.20** at `chrome://extensions` and refresh the
open CRM order pages after saving existing edits. An app restart is unnecessary.

## Hide Associations - 1.8.14

**Associations** now has a red **×** when section controls are unlocked. Hiding
it stays saved across orders, including orders with different association counts.
Restore it using **Order visibility > Associations > Unhide**. The existing
lock applies to its **×**, and order associations and their links are preserved.

Reload **CRM Order Assistant 1.8.14** at `chrome://extensions` and refresh open
CRM pages after saving existing edits. **No app restart or new permission is
needed.** The local QOL browser fixture checks count changes, persistence across
orders, lock/Unhide behavior, and preservation of native actions. Live CRM and
macOS remain unverified.

## Hide Vendor Purchase Order - 1.8.13

The **Vendor Purchase Order** panel on subcontractor orders now has the same
red **×** as other hideable sections when section controls are unlocked. Its
preference is saved across orders in the Chrome profile, and it appears as
**Vendor Purchase Order** in the popup's **Order visibility** list.
The existing lock applies to its **×** too. Purchase-order data and CRM's native
role/edit visibility rules are preserved.

Reload **CRM Order Assistant 1.8.13** at `chrome://extensions` and refresh open
CRM order pages after saving existing edits. **No app restart or new permission
is needed.** The local QOL browser fixture checks the subcontractor-only panel,
hide/Unhide, lock behavior, and preserved native actions and visibility. Live CRM
and macOS remain unverified.

## Lock section hide buttons - 1.8.12

Open **Order visibility** using the eye-slash button beside Dark mode.
The **lock icon at the top right** controls the red **×** buttons on CRM section
titles. A closed lock hides those buttons; an open lock shows them again.
It starts unlocked so existing section controls remain available after updating.

The setting stays saved in the Chrome profile and updates open and newly opened
orders. Existing hidden sections stay hidden, and **Unhide** remains available
while locked. The lock changes the section controls without editing order data.

Reload **CRM Order Assistant 1.8.12** at `chrome://extensions` and refresh open
CRM order pages after saving existing edits. **No app restart or new permission
is needed.** Offline checks use the actual popup and local order fixtures:

```powershell
python -m unittest discover -s tests -p test_order_qol_browser.py
python -m unittest discover -s tests -p test_all_orders_browser.py
```

These cover locking, unlocking, popup reopening, multiple order tabs, persistence,
Unhide while locked, and failed preference saves. Live CRM and macOS remain
unverified.

## Original edit-mode previews restored - 1.8.11

**Design Studio Previews** again appear in their regular position at the bottom
of the order during **Edit Order**, including while **All Tabs** is open. They
follow the highlighted design and use the original two-column image grid.
CRM panels, print areas, and order columns retain their original layout. The
preview script and styles match their behavior before the 1.8.9 layout changes.
Existing preview approval/vendor restrictions and light print behavior remain.

The automation queue controls and hidden-section preferences remain available.

Reload **CRM Order Assistant 1.8.11** at `chrome://extensions` and refresh open
CRM order pages after saving existing edits. **No app restart or new permission
is needed.** Offline checks:

```powershell
python -m unittest discover -s tests -p test_order_qol_browser.py
python -m unittest discover -s tests -p test_all_orders_browser.py
node --test tests/test_all_tabs.mjs tests/test_all_tabs_stock.mjs tests/test_all_orders.mjs tests/test_order_refresh.mjs
```

The local fixture checks the original CRM columns, bottom preview placement,
unchanged inputs and drafts, highlighted-tab previews, All Tabs, and printing.
Live CRM and macOS remain unverified.

## Queue controls, previews, and hidden sections - 1.8.9

**Manual Process**, **Cancel**, **Reachout**, and **Stock Issue** remain usable
while an automation is queued or running. For example, queue **Manual Process >
Product Separator**, then **Reachout > Copyright - Reachout** with its required
reason. Both requests go to the existing local queue, which waits for the first
task on that order before starting the next. Different orders retain the existing
worker-pool rules. Queue status continues updating without closing an open menu.
Only the same action is briefly unavailable while its request is being sent;
existing scan dialogs and confirmation requirements remain in place.

During **Edit Order**, the highlighted tab's **Design Studio Previews** remain
available at the bottom of the order, including in **All Tabs**. The original
preview layout is restored in **1.8.11**.

Use the red **×** at the right of a supported panel's title to hide that section
on **all CRM orders in the same Chrome profile**. Supported panels include
Contact Info and Send Options, Associations, Design Assignments, Status History and Art Changes,
Access Log, Station Assignments, Subcontractor Assignments, Order Totals,
Payments and Credits, Shipping Info, **Vendor Purchase Order**, **Purchase Orders**, **Promos**,
**Carton Tracking**, and **Sales Tax Transactions**. Hiding only changes the
screen display; the native contents and light print output remain intact.

To restore a section, open the extension and click the **eye-slash icon to the
left of Dark mode**, then **Unhide** beside its name. The list includes sections
hidden on other orders, even when the active tab is not a CRM order. Changes
update open order pages immediately and remain saved after opening another
order or restarting Chrome. These preferences need no local Automation app.

Reload **CRM Order Assistant 1.8.9** at `chrome://extensions` and refresh open
CRM order pages. Resolve unsaved edits before refreshing. **No app restart or
new permission is needed.** Offline checks:

```powershell
node --test tests/test_order_refresh.mjs tests/test_extension_bridge.mjs tests/test_salesforce_tabs.mjs tests/test_all_orders.mjs tests/test_all_tabs.mjs tests/test_all_tabs_stock.mjs tests/test_order_all_batch.mjs tests/test_order_scan_reader.mjs
python -m unittest discover -s tests -p test_order_qol_browser.py
python -m unittest discover -s tests -p test_all_orders_browser.py
```

The browser checks use local fixtures and isolated profiles. Installed-extension
behavior, live CRM workflows, and macOS remain unverified.

## Stock ordering from the popup

Open the toolbar popup, check the CRM orders you want to submit, and click
**Quick Edits > Order Stock**. Both single- and multi-product orders are supported.
The expanded editor uses the selection from its original Chrome window. Other
windows, reports, and websites are excluded.

An order in **Edit Order** is skipped, including when any duplicate tab for that
order is editing. Pending notes, All Tabs drafts, dialogs, busy inventory, and
transfers-only orders are also left for manual resolution. Sleeping, loading,
unreadable, or ambiguous order tabs need review. Duplicate order tabs count once;
only the chosen order tab submits stock. The shared editing draft and existing
native editors are preserved.

Duplicate tabs with different stock contents stop that order for review. Existing
per-order purchase confirmations on duplicate tabs are honored by the window
action, including a purchase that finishes while the window is being read.

The action uses the same native **Order Goods** requests and stock fingerprints
as the order page's **Order All**. All eligible requests start without waiting
for another order to finish. Locked, disabled, removed, manual-order, Add Box,
and already ordered stock are excluded. A one-line stock result replaces each
product-tab count. Hover over the result for product-tab details. Starting an
edit clears the stock results from the popup. Once the extension records that
all stock is confirmed or was already ordered, matching tabs close in the
source window. A matching tab with changed stock, a draft, or a dialog keeps
the order open. Tabs in other windows stay open. Failed or uncertain requests stay open
for review. **Rescan** removes the closed orders from the list.

Submission intents and confirmations are retained in extension session storage,
as well as the existing order-page receipts. Confirmed, unchanged stock is
excluded even if a later click chooses a stale duplicate tab or another window.
Newly eligible product tabs can be ordered. An explicit **No purchase plan**
response allows a new manual **Order Stock** request after correcting
the order. An interrupted or unconfirmed request still protects the affected
design from another window submission. Check that design in CRM before retrying
from its order page. Other eligible designs can proceed. Closing and reopening
the popup preserves results while an initiated operation continues. An
interrupted service worker never resumes stock requests. The action requires
no local Automation app or queue.

Reload CRM Order Assistant at `chrome://extensions` and refresh open CRM
order pages. No app restart or new permission is needed. Offline checks:

```powershell
node --test tests/test_all_orders.mjs tests/test_order_all_batch.mjs
python -m unittest discover -s tests -p test_all_orders_browser.py
python -m unittest discover -s tests -p test_order_qol_browser.py
```

These checks use local fixtures, including the actual popup and native Angular
inventory adapter. Live stock purchases, installed-extension behavior, and macOS
remain unverified.

## Order Goods automation submits stock only

**Manual Process > Order Goods** and the dashboard's existing Order Goods action
now use one automation browser with background order tabs, applying the same
native automatic stock requests as Order All. They submit enabled controls only,
including single-product orders, and skip locked, disabled, manual, and editing
stock. List runs retain their configured eligibility filters and open up to 25
orders at a time. The existing action is replaced; there is no additional mode.

The worker does not unlock stock, inspect CRM or supplier error messages, recover
orders, or refresh to verify purchases. It keeps submitted pages alive until
their requests settle and retains receipts to prevent duplicate submissions.
Reports show **Submitted**, with purchase outcomes left for manual CRM review.
Interrupted or uncertain submissions keep their review protection. Dry runs make
no stock requests. The separate Stock Unlocker and Push Back actions keep their
own workflows; the extension's Order All buttons keep their existing behavior.

Restart the local app and refresh the dashboard for updated report labels. New
worker runs load the replacement automatically. No extension reload or new
permission is required.

## Exclude orders during batch editing - 1.8.6

Uncheck an included order while editing to continue with the other orders.
**Apply changes** automatically unchecks orders with validation or apply
errors. You can also uncheck orders after a blocked rescan or a conflict
detected before Save All starts. The shared draft stays intact, and print-area
cards and counts update to include only the remaining orders. Apply validates
those orders again; Save All and Cancel unsaved edits also skip excluded orders.
Selection is locked while an action is running.

Excluding an order leaves its native editor and any existing edits untouched.
Use its order link to resolve that editor manually. An excluded order cannot be
checked again in the active batch; resolve open native editors and scan again
to start a new selection. Batch-owned excluded editors retain their reservation
against another window's batch until they are resolved and the source window is
scanned again. Interrupted or uncertain saves remain for review and are never
retried by changing selection.

Reload **CRM Order Assistant 1.8.6** at `chrome://extensions` and reopen the popup
or expanded editor. Extension reload clears the current in-memory batch, so
resolve any existing native edits first. No app restart, order-page refresh, or
new permission is needed for this update.

## Compact automation dialogs - 1.8.5

Order-page automation dialogs omit workflow descriptions and explanatory hints.
They retain titles, product details, selection controls, field labels, selected-tab
and cancellation-scope indicators, scan status, and validation/error messages.
Shared price inputs show their affected tabs without the pricing explanation.

Reload **CRM Order Assistant 1.8.5** at `chrome://extensions` and refresh open CRM
order pages. No app restart or new permission is needed.

## On-demand order scans - 1.8.4

Stock Issue, Copyright - Cancel, Complicated EMB, and Oversize EMB read CRM's
already-loaded order data when you open their selection dialog. When the required
fields are available, they collect every active product/design tab together,
leave the highlighted tab untouched, and skip the old per-tab waits. Stock keeps
each product's saved item IDs, color, positive size quantities, and tab membership;
copyright keeps distinct saved tab IDs even when artwork is shared. Removed tabs,
removed products, and zero-quantity stock are excluded from stock selection.

The reader performs no background scan, network request, prefetch, or timer on
order opening. It does not cache selections across orders. Each scan reads the
current resource again before returning and stops if the data changed. Missing
required fields retain the existing visible-tab scan, which restores the original
tab. Conflicting totals, wrong orders, unsaved edits, and active saves stop for
review. A missing/old reader requests an extension reload and page refresh.

Copyright and embroidery workers use the same read-only helpers for fresh
verification during their existing queued workflows. Save/reload verification,
payment checks, email/Slack receipts, retry rules, and queue serialization retain
their existing behavior. This change speeds up reading order data; it does not
remove CRM saves or external-service waits.

Reload **CRM Order Assistant 1.8.4** at `chrome://extensions` and refresh open CRM
order pages. No app restart or new permission is needed; workers load the change
on their next queued run. Offline regression checks include:

```powershell
node --test tests/test_order_scan_reader.mjs tests/test_extension_bridge.mjs tests/test_salesforce_tabs.mjs
python -m unittest discover -s tests -p 'test_copyright_cancel*.py'
python -m unittest discover -s tests -p 'test_complicated_emb*.py'
python -m unittest discover -s tests -p 'test_all_tabs_stock_browser.py'
```

The local Chrome fixtures check that complete scans make no tab clicks or fixed
waits, and cover fallback scans and saved-value/retry verification. Live CRM
timing, installed-extension behavior, and macOS remain unverified.

## Native Save All without refresh - 1.8.3

**Save All** starts the native **Save Order** action on every included unique
order together, after checking that all included editors still match the batch
and belong to the originating window. It records the entire submission intent
before starting any save, then waits for per-order native completion. A slow or
failed order does not delay submitting the others. Saved orders are shown
individually; failed, blocked, or uncertain saves remain for CRM review without
automatic retries.

The extension no longer refreshes saved order tabs or duplicate tabs. CRM keeps
its own normal Save Order behavior and validation dialogs. **Check save status**
only inspects values already loaded in the current pages; it never reloads,
saves, or adds notes. It does not perform a fresh server read. Inspect the actual
order pages to confirm the result. Cancel unsaved edits skips orders with a
confirmed native save completion.

Reload **CRM Order Assistant 1.8.3** at `chrome://extensions` and reopen the popup.
No app restart or new permission is needed. This release does not change the
CRM page adapter; refresh an order page only if it requests updated controls.

## All Orders apply, discard, and larger editor - 1.8.2

**Apply changes** validates all included orders before applying edits; the
separate Preview changes button is removed. Inspect the actual CRM order pages
before using **Save All**. The footer has one row: **Discard pending
changes**, **Cancel unsaved edits**, and **Check save status** on the left;
**Apply changes** and **Save All** on the right. Very narrow windows
wrap controls when necessary to keep them accessible.

**Cancel unsaved edits** uses native Cancel and automatically chooses **No** only
on CRM's exact "Some changes were made to the form, do you want to review and
save them?" warning for an unchanged, batch-owned editor. It never chooses Yes.
Unrelated dialogs, multiple dialogs, ambiguous buttons, and disabled No controls
stop for review. After discarding, the original print areas, products, artwork,
and saved note histories must match the pre-edit baseline, including when CRM
reloads during cancellation. No save or note submission is retried.

The toolbar popup now uses Chrome's full 600-pixel maximum height when the screen
allows it, with tighter spacing and a single-row footer. For more room, choose
**Expand editor**. It opens the same batch in a taller, resizable Chrome window
sized to the available monitor space. Its drafts and results remain bound to the
original window's orders; the new window is never used as the order source.
Clicking Expand again focuses the existing expanded window. Order links bring
the original order window forward for manual inspection. Closing either editor
view does not discard the batch or interrupt an initiated operation.

Reload **CRM Order Assistant 1.8.2** at `chrome://extensions` and refresh open CRM
pages. No app restart or additional extension permission is needed.

## Popup header - 1.8.1

The popup shows the local Automation app bridge status at the top left and the
**Dark mode** toggle at the top right, above the All Orders editor. The separate
CRM Order Assistant title, window badge, and Extension settings section are
removed. Hover over the dark-mode toggle for the current page's styling status.
Order selection remains limited to the originating Chrome window.

Reload **CRM Order Assistant 1.8.1** at `chrome://extensions` and refresh open CRM
pages. No local Automation app restart is needed.

## All Orders popup editor - 1.8.0

Click the extension icon to open **All Orders editor** directly in the toolbar
popup. It reads CRM order tabs in that Chrome window, including single-product-tab
orders, multi-product-tab orders, and embedded `/app#/order/…` pages. Reports,
other websites, and other windows are excluded. One order open in several browser
tabs appears once, with its duplicate-tab count. The dark-mode control is at the
top right, and the local-app connection status is at the top left.

1. Use **Scan this window**, review the order list, and select the orders to
   include. The first popup opening in a window scans automatically without
   editing anything. An already-editing, loading, frozen, discarded, or ambiguous
   order is excluded with its reason. Activate sleeping tabs and finish loading,
   or resolve their existing edits, before scanning again.
2. Click **Edit Selected**. Each included page's enabled native **Edit Order**
   action starts together. Shared edits require every included order's editor to
   be ready. Resolve an entry failure or uncheck that failed order to continue.
   A duplicate tab with unsaved edits blocks that order as well. Orders may also
   be unchecked later during editing, including after a validation conflict.
   Their native editors stay untouched; the remaining shared draft is retained.
3. Set print-area locations or methods in the All Tabs-style cards. Each card
   lists the exact order numbers and internal product-tab numbers it affects.
   Mixed methods stay unchanged until explicitly selected. Location swaps,
   **Add print area**, and removal with **× / Undo** use the existing All Tabs
   model. Additions fill only missing locations. Duplicate final locations block
   the batch when the order has staged print-area edits. Artwork, dimensions,
   existing area notes, stock, sizes, and prices
   remain with their original tabs. Changing a location does not redraw or resize
   Design Studio artwork.
4. Optionally enter **Add Sales Note**, **Add Production Note**, or **Add Art
   Note**. These are order-level additions, submitted once per included order
   through its native `addSalesNotes`, `addProductionNotes`, and `addArtNotes`
   inputs. They do not replace, edit, or remove saved notes. Blank inputs add
   nothing; new draft text remains editable until applied. A requested native
   add-note input that is disabled, unavailable, or ambiguous blocks the batch;
   the extension does not change Art Note options to bypass that restriction.
5. **Apply changes** validates every included order before updating the unsaved
   native editors. Conflicts block the batch before mutation; resolve or uncheck
   the affected orders, then apply to the remaining orders. **Discard pending
   changes** clears the popup draft before Apply. After Apply, inspect the actual
   order pages, then use **Save All** to keep the changes.
6. **Save All** starts every included order's native **Save Order** action
   together, retaining CRM's validation and warning dialogs. It waits for each
   native save to finish and lists each result. The extension does not refresh
   any tabs afterward. Clicking an order number focuses its existing tab for
   manual inspection. Failed or uncertain saves stay listed for review and are
   never retried automatically.

The popup draft and batch results survive closing/reopening the popup, and an
initiated operation runs in the extension service worker after the popup closes.
State uses extension-only `chrome.storage.session`; it is kept in browser memory,
is not synced or sent to the local app, and clears on browser shutdown or
extension reload/disable/update. A service-worker interruption marks unfinished
work for review instead of resuming edits, appending notes, or repeating saves.
**Check save status** only inspects the values already loaded in the current
pages; it never refreshes, submits notes, or saves. Review unknown outcomes in CRM
before starting a new batch. Each new scan starts with an empty draft.

**Cancel unsaved edits** invokes CRM's native Cancel only for batch-owned editors
whose contents still match the batch and chooses **No** on its exact discard
warning. It cannot undo a completed save or discard unrelated manual edits.
Resolve remaining errors on the affected order pages.
Tabs are rechecked for their order ID, original window, and document before each
action; closing, moving, or navigating a tab stops work on that target. The same
order cannot join unfinished All Orders batches in two open windows.

This feature uses the logged-in Chrome session and CRM's native Angular controls
and helpers. It requires no Selenium/Python worker, automation queue, or running
local Automation app. Version **1.8.0** adds Chrome's **scripting** permission to
invoke the adapter in the selected CRM document; it adds no host access and no
page-event or local-server write channel. The editing actions do not order stock
or send messages, and do not alter the existing single-order queued workflows.
Use **Quick Edits > Order Stock** to submit eligible stock for the checked orders.

Reload **CRM Order Assistant 1.8.0** at `chrome://extensions`, accept Chrome's
permission prompt if shown, and refresh open CRM order pages before using it.
**No local Automation app restart is needed.**

Offline checks use sanitized fixtures and local Angular, with all persistence
on loopback. The popup harness simulates the extension transport and a second
window; it never opens live customer orders. Live CRM saves, installed-extension
behavior, and macOS remain unverified. This environment's Chrome debugging API
does not permit loading an unpacked extension for the additional installation
smoke check; the popup/transport replay uses the actual shipped modules instead.

```powershell
node --test tests/test_all_orders.mjs tests/test_all_tabs.mjs tests/test_all_tabs_stock.mjs tests/test_extension_bridge.mjs tests/test_salesforce_tabs.mjs
python -m unittest discover -s tests -p test_all_orders_browser.py
```

The browser replay needs a local ChromeDriver and the existing ignored Angular
asset at `runtime/debug/all_tabs_stock_vendor/angular.js`. Screenshots are kept
under ignored `runtime/debug/all_orders_tests/`.

## All Tabs print-area title colors - 1.7.29

In **Edit Order > All Tabs**, print-area titles use CRM's native method colors:
**HD Digital** pink (`#ff5686`), **Screen Printing** blue (`#5bbad3`),
**Embroidery** green (`#69bd45`), and **Direct To Garment** purple (`#7e51a1`).
The full title bar uses the same color in light and dark mode, with white text.
Other methods and rows keeping mixed methods retain their uncolored titles.

Titles follow staged method selections, including new print areas. Choosing
**Keep** restores the original single-method color or uncolored mixed title;
discarding pending changes also restores the current order's colors.

Reload **CRM Order Assistant 1.7.29** at `chrome://extensions` and refresh open
CRM order pages. **No local Automation app restart is needed.**

## All Tabs shared stock editing - 1.7.28

In **Edit Order > All Tabs**, **Shared stock** lists each native catalog
product/color combination that appears on **two or more distinct active product
tabs in this order**. Sizes do not split a group. For example, NF1270 BLACK/WHITE
on four tabs with L, M, M, and L produces one row affecting tabs 1, 2, 3, and 4.
G500 on tab 1, ST350 BLACK on tabs 2 and 3, and ST350 WHITE on tab 4 produces only
the ST350 BLACK row. Duplicate items on just one tab do not qualify. Removed tabs,
removed items, and custom Style Sub items are excluded.

Version **1.7.28** uses a horizontal native-style product row with the product
preview, description, optional product note, native product input, and color
dropdown. The current color starts selected and stays selected when the panel
is rebuilt. The **Size / Quantity** table shows combined, read-only quantities
for matching items on the affected tabs, with no prices or quantity editors.
Only sizes in use are listed. For example, L × 1 on tab 2 and XL × 2 on tab 3
show **L: 1, XL: 2**; another color on tab 4 does not count. NF1270 BLACK/WHITE
with L, M, M, and L shows **M: 2, L: 2**. Items without assigned sizes show their
remaining quantity as **Unspecified**. The row stacks on narrow windows.

Choose a product from **CRM's native autocomplete suggestions**, then a color
from its native dropdown. Only that row's original matching items change. Each
item keeps its own sizes in use, quantities, prices, and names; each tab keeps its
artwork and notes. Changing only the color is supported. A replacement must be a
native catalog product; free-text product names and Style Sub are not accepted.

The replacement color's native catalog size list must include every size with a
nonzero quantity on every affected tab. Otherwise, the row names the missing
sizes and tab numbers, and **Apply changes** stays disabled for the entire batch,
including pending print-area edits. Empty size options do not block a change.
Catalog colors and sizes must finish loading before applying. A product that
does not load within 15 seconds requires another explicit selection.

Selections are staged until **Apply changes**, which calls CRM's native product
Apply helper for each matching item and verifies the product/color and retained
sizes, quantities, names, and prices. A native rejection or verification failure
rolls back the combined stock/print-area batch. Resolve any pending product
selection on a real tab first; disabled native stock controls remain blocked.
**Keep original stock** resets one stock row;
**Discard pending changes** resets all staged stock and print-area edits. Pending
selections survive navigation between real tabs and All Tabs, and block Save
Order until applied or discarded.

Review the affected tabs, use CRM's **Save Order**, then refresh and confirm the
saved product/color and each tab's size quantities. Apply changes does not save
the order. CRM's normal Cancel discards applied, unsaved changes.

Reload **CRM Order Assistant 1.7.28** at `chrome://extensions` and refresh open CRM
order pages. **No local Automation app restart is needed.** The feature works
independently of dark mode and requires no new extension permissions.

Offline model checks:

```powershell
node --test tests/test_all_tabs.mjs tests/test_all_tabs_stock.mjs
python -m unittest discover -s tests -p 'test_all_tabs*browser.py'
```

The native stock browser replay additionally uses local, untracked Angular 1.2,
legacy UI Bootstrap, and native CRM product scripts under
`runtime/debug/all_tabs_stock_vendor/` (or `ALL_TABS_STOCK_VENDOR_DIR`); see
`tests/test_all_tabs_stock_browser.py` for the asset contract. It skips when those
assets or a local ChromeDriver are unavailable. Catalog responses and saving are
local fixtures; it never opens or edits a live customer order. Live CRM save
behavior and macOS browser behavior still require verification in those environments.

## Multi-tab controls - 1.7.26

**All Tabs** and **Order All** appear only on orders with more than one active
product tab. They stay hidden on single-tab orders, including after tabs are
removed, and return when a second tab is added. Tabs marked for deletion do not
count. All Tabs still requires Edit Order; Order All still requires eligible
automatic stock outside edit mode, even when only one of several tabs needs it.

Reload **CRM Order Assistant 1.7.26** at `chrome://extensions` and refresh open
CRM order pages. No local Automation app restart is needed.

## Editing previews and Order All - 1.7.22

**Design Studio Previews stay at the bottom during Edit Order.** They follow
the highlighted real tab, including while All Tabs is open, and show that tab
number above the images. Front, Back, sleeve, and inside-tag images use the same
artwork IDs, site configuration, and image sizes as CRM's normal previews.
Unavailable images are hidden. Existing transfers-only, approved-order, and
vendor-release restrictions still apply. Leaving edit mode returns to CRM's
normal preview section. Previews display the saved Design Studio artwork;
changing a print-area label does not redraw that artwork.

**Order All** appears after the last real tab in both tab bars outside Edit
Order, on orders with multiple active product tabs when at least one tab has an
enabled automatic **Order Goods** control.
In **1.7.24**, one click immediately submits CRM's own **Order Goods** request
for every eligible tab in the current order. It works with the local Automation
app closed and creates no automation job. The extension uses the same native CRM
inventory service as each individual button, keeps the highlighted tab, and
shows per-tab results. Requests start together; the page refreshes once after
all requests return confirmed success, so one tab's normal five-second reload
cannot interrupt the rest. The customer's tab count stays the same.

An order-wide **Ordered** status does not hide Order All when a tab still has
stock available to order, such as newly added sizes. When no tab is eligible,
including when all stock is ordered, Order All is hidden. Disabled/locked or
hidden native controls, **Manual Order** dialogs, and **Add Box** are excluded.
Both Order All buttons stay disabled during requests or while native inventory
is still loading/ordering. Locked stock remains locked; this button never applies
an unlock status. A failed, timed-out, or interrupted request shows the affected
tab on its own line with a **bold tab number**. In **1.7.25**, errors no longer
disable Order All: press it again to retry currently eligible failed tabs.
Confirmed purchases are excluded from the retry, including when a successful
tab's native control remains busy until refresh. Retries always require another
click; the extension never retries automatically. Browser-tab
session receipts are written before submission and retain confirmed results
across refreshes. Confirmed stock contents are not submitted again through Order
All; new quantities/sizes may be ordered after CRM exposes an eligible button.
If an earlier extension version already submitted an automation task for this
order, its saved pending/uncertain request is still honored. Check that existing
queue entry before starting direct stock ordering; updating does not cancel it.

Version **1.7.23** fixes a missing Order All button on CRM's native inventory
tables. Eligibility reads the vendor's header cell as well as older data-cell
layouts. Available stock now shows Order All after the last real tab; the same
ordered/locked/manual-order exclusions remain in effect.

Reload **CRM Order Assistant 1.7.25** at `chrome://extensions` and refresh open CRM
order pages. **No local Automation app restart is needed** for these extension
changes. Order All works directly in the current CRM browser session.

Offline verification uses local images, stubbed native CRM responses, and stock
fixtures; it never submits a real purchase:

```powershell
python -m unittest discover -s tests -p test_order_qol_browser.py
node --test tests/test_order_all_batch.mjs
```

## All Tabs print-area editing - 1.7.21

In **Edit Order** on orders with multiple active product tabs, **All Tabs**
appears before tab 1 in both design-tab bars.
Your highlighted real tab stays selected until you click All Tabs. The added
control is a local view; the order's real tabs, numbering, and customer tab count
stay the same. It disappears after leaving edit mode and is excluded from printing.

All Tabs lists the **union of print-area locations** across available design tabs,
with the affected tab numbers on every row. For example, Front on tabs 1 and 2,
Back on tab 2, and Front-Left Chest on tab 3 produce three rows. Each row edits
its original areas, so swapping Front and Front-Left Chest keeps the correct
targets. It changes **print-area location and print method**. Each area's notes,
artwork, dimensions, and product prices stay with their original tab. Mixed
methods remain separate until you explicitly select a method for that row.

1. Open **Edit Order**, then **All Tabs**.
2. Choose location or method changes. Complete both sides of a swap before applying.
3. Use **Add print area** to select a new location and method. Its preview lists
   only tabs missing that location after your pending edits. Existing areas and
   their methods are kept; selecting an already-present location adds nothing.
   In **1.7.22**, the red **×** at the top right of an existing area stages its
   removal from exactly the listed tabs. Removing Front leaves Front-Left Chest
   and Front-Right Chest in place. **Undo** restores that pending row; **Discard
   pending changes** clears all staged removals. Remove several rows to remove
   several locations, or every row to remove all areas. Removals are applied with
   the rest of the batch, then saved with **Save Order**.
4. Review the affected tabs and click **Apply changes**. Conflicts identify every
   tab that would have duplicate locations and block the batch. No changes are
   applied until the entire batch validates.
5. Inspect the real tabs, then use CRM's **Save Order**. After saving, refresh and
   confirm the intended locations/methods persisted. CRM's normal save validation
   still applies. Apply changes updates the unsaved order; it does not save it.

Pending edits stay available when switching between real tabs and All Tabs.
**Discard pending changes** rereads the current order without undoing changes
already applied to the native editor. Save Order is blocked while bulk edits are
pending, so they cannot be silently omitted. CRM's normal Cancel discards unsaved
native edits. If tabs or areas change after the bulk preview, applying stops;
discard the pending bulk edits and read the tabs again. A rejected native helper
rolls back the batch before reporting the error.

This feature works independently of dark mode and the local Automation app. It
uses CRM's existing Angular print-area controls on the current order, including
the embedded order app, without additional extension permissions.

Reload **CRM Order Assistant 1.7.21** at `chrome://extensions` and refresh open CRM
order pages. **No local Automation app restart is needed.**

Offline tests use sanitized order markup and an isolated Chrome profile. They
verify saved values after a fixture save and reload, without editing live orders:

```powershell
node --test tests/test_all_tabs.mjs
python -m unittest discover -s tests -p test_all_tabs_browser.py
```

Set `CHROMEDRIVER` if a local driver is not available under `.wdm/`. Live CRM saves
and macOS browser behavior require verification on their respective environments.

## SanMar-only Reorder - 1.7.16

Version **1.7.16** removes the S&S browser connection, sign-in launcher, read-only
browser checks, background worker, alarms, scripting permission, and supplier
website access. Reorder runs only through the local app's SanMar worker and no
longer needs an extension supplier connection. CRM order tools, dark mode, list
controls, and Salesforce tab reuse retain their existing behavior.

Restart the local Automation app, reload CRM Order Assistant at
`chrome://extensions`, and refresh the dashboard and open CRM pages. Existing
S&S purchase receipts and historical confirmation links remain available; their
unfinished tasks require manual review. See the [Reorder guide](../docs/REORDER_STOCK.md).

## Open Applicable and Select Applicable

Version **1.6.6** provides two adjacent buttons at the right of the report title,
below **Show Images & Sizes**, on the currently loaded CRM list page:

- **Open Applicable** (previously named Select Applicable) selects the **tan**,
  **neon-green**, and **purple** orders using CRM's native selection, deselects
  any other colors, and opens one new order tab per applicable order. Tabs open
  in list order in the **same Chrome window**; the CRM list stays active with
  those orders selected. Brown, pale green, maroon, and other colors are excluded.
- **Select Applicable** applies the same **tan**, **neon-green**, and **purple**
  selection, deselecting other colors, without opening tabs. It uses CRM's native
  selection and requires no connection to the local Automation app or tab-opening
  bridge.

Applicable status colors include tan (`#f3c49c`), native/extension neon green
(`#20df4b` / `#22ec48`), and purple (`#86209f` / `#9c27b0`).

Version **1.7.18** excludes stock-issue orders and dimmed rows from both buttons,
including max-rush orders. Rush highlighting respects the original CRM status
color: it applies only to undimmed tan, neon-green, or purple orders. Stock-issue
orders keep their original status color instead of turning dark green. Already
selected issue orders are deselected by either button and never opened.

Native selection may turn a row gray with a yellow selection marker; its
underlying status color still determines eligibility for both buttons. Both native
neon green and the extension's rush highlight qualify. The regular and **Lite**
links to one order produce only one new tab. Both buttons exclude hidden rows,
image-preview rows, and orders on other pagination pages. Clicking Open Applicable
again after completion opens a fresh set of tabs; repeating Select Applicable
keeps the applicable orders selected. Both buttons are disabled while either action runs.

If CRM's selection cannot be verified or the list changes during selection, no
tabs are opened. If Chrome opens only part of a batch, the status reports the
count and keeps the selection; inspect the open tabs before clicking again.

## Max-rush list highlighting

Version **1.7.20** adds a daily **1 PM cutoff**, using the computer's local time.
Starting at **1:00 PM**, orders with **Production Date** set to **today or the
next business day** qualify as max rush when their **Fulfillment Date** (also
spelled **Fulfilment Date**) or **Due Date** is the **business day after that**:

| Viewing day, from 1 PM | Production Date | Fulfillment / Due Date |
| --- | --- | --- |
| Monday | That Monday or Tuesday | Immediately following Wednesday |
| Tuesday | That Tuesday or Wednesday | Immediately following Thursday |
| Wednesday | That Wednesday or Thursday | Immediately following Friday |
| Thursday | That Thursday or Friday | Immediately following Monday |
| Friday | That Friday or Monday | Immediately following Tuesday |
| Saturday or Sunday | That viewing day or Monday | Immediately following Tuesday |

The existing rules remain active **all day**: Friday production due the following
Monday qualifies on Friday; Monday production due Tuesday qualifies on Saturday
and Sunday. Before 1 PM, Monday through Thursday retain CRM's own urgency behavior.

Matching orders display the CRM's neon green (`rgb(34, 236, 72)`). Business-day
calculations skip Saturday and Sunday, without a holiday calendar. Both production
and fulfillment/due dates must be readable and consistent. Production dates in
report group headers are supported. Stock-issue and dimmed orders keep their
original colors and remain excluded from both list buttons.

Version **1.7.17** fills the entire matching order, including its companion
image-preview row, so no tan or purple strip remains underneath. Selecting the
order temporarily hides the green and shows CRM's normal selection color and
marker. Deselecting restores the full green highlight. Both list buttons still
recognize eligible selected rush orders as applicable.

Highlighting is automatic, independent of the dark-mode setting and local
Automation app. It follows list refreshes, pagination, changed dates, the local
1 PM cutoff, and midnight, removing stale extension highlights as the time or
list changes.
Unreadable or conflicting dates are left unchanged. Printed pages retain their
original CRM colors and omit both list controls.

Reload **CRM Order Assistant 1.7.20** at `chrome://extensions`, then refresh open CRM
list/report pages. **No local Automation app restart is needed.**

## Retry an unfinished automation

In the local Automation dashboard's queue, every failed or canceled extension
automation offers **Retry** beside **Delete**: Manual Process,
Cancel, Reachout, and Stock Issue. Retry keeps the original queue entry and its
order number, selected designs/products/sizes, prices, and reason. It waits in
the same local queue and uses the workflow's existing saved-state checks and
receipts. Completed tasks do not offer Retry. An uncertain purchase, refund,
email, or Slack submission still stops for review when its recovery checks
cannot confirm the result.

Restart the local Automation app and refresh the dashboard to enable retries
for Extra Print Areas and all three Stock Issue actions. No extension reload or
CRM page refresh is needed for this update.
Queue entries and their original requests now persist locally across app updates
and restarts, until you use **Delete** or **Clear finished**. Waiting requests
resume in queue order. A request interrupted while running remains visible as
failed or canceled for review; it never reruns automatically. Retry retains its
original selections and uses the same recovery receipts. Restart the app and
refresh the dashboard to enable persistence; no extension reload is needed.
Saving begins with this app version. A request already lost under an older
version must be queued again with the same selections and prices; its durable
workflow receipts remain available to the recovery checks.

## Extra Print Areas

Under **Manual Process → Extra Print Areas**, select design tabs and choose one category per tab: **Sleeve Prints**, **Reversible Prints**, or **Side Prints**. Sleeves and sides offer **Ink print / Embroidery**, followed by **Left / Right / Both**. Reversible prints are ink only and have no left/right selector.

The worker waits up to **45 seconds** for the invoice popup's non-PDF **View
Invoice** link, checking the CRM app frame and the parent page as it loads. It
copies the link and clicks **Cancel**; it never sends the CRM invoice. If the
link does not appear, the task fails with the timeout in its message. Use
**Retry** on that original queue entry to retain the request and resume through
the existing checks for saved areas, pricing, clones, notes, and email receipts.

Ink pricing uses the combined garment quantity of selected tabs with an ink or reverse request, counting each original tab once: $8 for 1–9, $7 for 10–19, $6 for 20–99, and $5 for 100+. Embroidery defaults to $15. Custom sleeve/side ink prices are shared across those ink areas; the separate reverse-price override is shared across every selected reverse tab. Unselected tabs do not affect the tier.

For sleeve ink-print requests, the Salesforce email names the price **per sleeve print**, including when both sleeves are selected. For example: `There will be an additional charge of $2.66 per sleeve print to include this request.` Restart the local Automation app to load this wording change; no extension reload or CRM page refresh is needed.

For **Sleeve Prints** only, setting every selected sleeve method's price to **$0.00** uses the Salesforce **[AUTO] Comp Sleeves** template. Left, right, or both sleeve areas are still added with the selected print method, and existing product and size prices are retained and verified after saving and reloading the order. This also supports sleeve embroidery priced at $0.00. Requests that include side, reversible, or extra embroidery areas, or any paid sleeves, keep the **[AUTO] Additional Requests** template.

New zero-price sleeve Sales Notes read `Comped Sleeve prints` and `Emailed` on separate lines. Matching notes from the earlier `$0.00 per sleeve` wording are retained on retries to avoid duplicate notes.

The Comp Sleeves template does not need the paid email's `[REQUEST]`, `[COST]`, or `[INVOICE_LINK]` placeholders; any of those present are filled and verified. The order number and Salesforce Activity confirmation remain required. Restart the local Automation app to load this worker update; no extension reload or page refresh is needed.

Reverse printing clones each selected original as **REVERSEPRINT** (without a hyphen), explicitly selects **Style Sub** and clicks **Apply** for each product, and selects the original vendor from its dropdown. Style and description are copied; two-color names are reversed and single colors retained. Quantities are restored by size label. The clone's unit price is the reverse price multiplied by its front/back area count (front or back: one charge; both: two). The original product prices are preserved. CRM carries over artwork and print methods.

On retry, existing clones are inspected and completed fields are skipped. Older **REVERSE-PRINT** clones are renamed. CRM has saved that hyphenated name as **H-PRINT**, causing verification to fail before email. An H-PRINT tab is reused only when its artwork identity, print areas, Style Sub vendor/style/description, reversed colors, and size quantities match the source. Uncertain or duplicate matches stop for review before another clone is created. CRM changes and sales notes are verified after saving and reloading the order, before the existing Salesforce Additional Requests email is sent with `reverse prints`, the per-area charge, and the invoice link. A local receipt prevents the same reverse-print email being sent again after a successful run; receipts are stored under the app's runtime state directory.

For the reverse-print naming/recovery fix, restart the local Automation app and refresh the dashboard, then use **Retry** on the original queue entry to retain its selections, price, and email receipts. No extension reload is needed. Refresh the CRM order page after the task completes.

### Extra EMB Area

Choose **Extra EMB Area** inside **Manual Process → Extra Print Areas** for each desired tab. It uses the shared, editable **Embroidery** price, defaulting to **$15 per additional area per garment**. The existing area is included, so each selected tab receives one surcharge even if both chest areas already exist.

Front is converted to Front-left chest, and Front-right chest is added. If either chest area already exists, it is reused and the missing side is added. Both chest methods are set to Embroidery. Other locations and existing artwork are retained. Unsupported or duplicate chest configurations stop for review.

The sales note is `Additional embroidery area`, `$15.00 each` (or the custom price), and `emailed txted` on separate lines. The existing Additional Requests email uses `additional embroidery area`, the charge, and the invoice link. No text message is sent. Local receipts verify saved changes and prevent duplicate pricing/email on matching retries; an interrupted save with unverified prices stops for review.

## Copyright cancellation by design

Choose **Cancel → Copyright - Cancel** to scan every order design tab and list
its **Design Name**, tab number, and quantity. Loaded data is read without changing
tabs; a visible-tab fallback returns to the previously open tab. Select the
affected designs and enter the required copyright names. For both **Copyright -
Cancel** and **Copyright - Reachout**, separate multiple names with commas. For
example, enter `Disney, WWE, Philadelphia Eagles` to use “Disney, WWE, and
Philadelphia Eagles” in CRM Sales Notes and the customer email. Successful runs
appear in the dashboard's **Processing > Copyright Data** view, available from
the **Stock Issue Data** tab dropdown. Restart the local app, reload the
extension at `chrome://extensions`, and refresh the dashboard and open order
pages to load the new input and history.
Tabs can share the same artwork **Design ID** and Design Name. Each remains
individually selectable using its persisted order-tab ID, including after another
tab is removed and the remaining tabs are renumbered.
Multiple designs start unchecked; a single design starts checked. **Select all**
and **Clear** change the selection, and the dialog explains its scope before
**Queue task** is enabled. The dialog wraps long design names without horizontal
scrolling and marks **Full cancellation** in red when every tab is selected.

- Selecting every tab uses the existing whole-order cancellation/refund flow and
  Salesforce **[AUTO] Copyright Cancel**.
- Selecting some tabs uses Salesforce **[AUTO] Copyright Cancel - Partial**. Only
  the affected tabs are removed using CRM's red-X action. Purchased-stock tabs
  may remain at **QTY 0** with a **$0.00 design total**. The remaining order stays
  active; its other designs and quantities are verified after saving and reload.

Both templates receive the order number, entered reason, and selected Design
Names. A partial cancellation refunds only the verified credit balance after
CRM recalculates the remaining order. It does not add the whole-order Refund
fee. Stripe refunds are checked against the saved total, paid amount, credit
balance, input, and available refund; the saved payment and refund transaction
are verified afterward. Non-Stripe payments use the existing Salesforce
**Refund Pending** Case route with the partial amount in the Case subject.
Whole-order cancelled-stock Slack routing is skipped for partial cancellations.

An unreadable or changed design, inconsistent price/payment, unsupported Contact
email, or missing/wrong template stops for review. Refund emails are not sent
when the removal produces no refundable credit. Partial work is recorded under
`runtime/state/copyright_partial_cancellations/`. Use **Retry on the original
Automation queue task** after an interruption so its original design IDs and
scope are retained. An unconfirmed refund or Case submission stops for review;
automatic retries do not submit it again. Existing Salesforce Activity
confirmation and email receipts also apply, with separate receipts for each
partial selection. Keep these receipts until recovery is complete.

If a refund was completed while a task was stopped after design removal, Retry
can recognize it even when the partial receipt still says `removed`. It checks
the exact refund, reduced Paid, zero Balance Due, unchanged total/fees, and all
original transaction rows before continuing with the Sales Note and email.
It never repeats that verified refund. A missing Sales Note gets one more save
attempt after reload and must persist before the workflow continues. Other
payment changes and uncertain email submissions still stop for review.
These recovery fixes load with the next queued worker: keep the original task
and use **Retry**. No app restart, extension reload, or CRM refresh is needed
for these fixes.

The extension always requires a complete scan and explicit design selection.
The worker's `--copyright-designs-json` argument carries the complete scan and
selected IDs for a selected single-order request; `--dry-run` validates the
selection and email draft without removing/saving designs, refunding, creating
a Case, or sending email.

After updating to **1.6.1**, restart the local Automation app, reload CRM Order
Assistant at `chrome://extensions`, and refresh open CRM order pages.
Selected copyright requests use a dedicated bridge endpoint. An older app that
has not been restarted rejects them; the extension never falls back to the
old whole-order copyright endpoint.

Version 1.6.1 fixes the repeated "Could not identify every design tab" error for
orders that reuse artwork across tabs. Both the app and extension need the update.
Existing queued requests and recovery receipts remain compatible when their
artwork IDs identify tabs uniquely. Ambiguous older requests stop for review.

For dialog appearance updates only, reload CRM Order Assistant and refresh the
CRM order page; the local Automation app does not need a restart.

## Stock Issue Reachout - 1.8.36

Version **1.8.48** queues a standalone **Stock Swap** immediately. Choose
**Reachout > Stock Swap > Queue task**, or check only **Stock Swap** in the
**Stock Issue** popup and choose **Queue reachout**. The worker compares the
original quote with the saved CRM order when the task runs and sends one email
covering all verified swaps. Reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The Automation app can stay running.

Version **1.8.47** shows only the product ID, color, and name for the original
and replacement items in each **Stock Swap** row, with a larger blue arrow
between them. Reload CRM Order Assistant at `chrome://extensions` and refresh
open CRM order pages. The local Automation app can stay running.

Version **1.8.46** automatically includes verified **Stock Swaps** from the
original quote comparison. Reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages. The local Automation app can stay running.

Version **1.8.43** adds a button at the right of each product and color’s size
group. **Select All** checks every size available for that issue. When any size
is checked, **Clear all** clears the group. Reload CRM Order Assistant at
`chrome://extensions` and refresh open CRM order pages. The local Automation app
can stay running.

Version **1.8.38** shows **Queue reachout** immediately for a single issue and
keeps **Preview email** for combined reachouts. The dashboard’s combined
template editor now shows fields for **[STOCK-ISSUES]** and **[CUSTOMER-REPLY]**
below the body. Save them with **Save template**.

Version **1.8.37** matches the existing stock emails more closely. The combined
starter uses the existing RushOrderTees logo, offers a reply or call at
**(800) 620-1233**, and explains the options in paragraphs. Edit it under
**Settings > Salesforce Template > [AUTO] STOCK - Combined Reachout**. If the
dashboard was already open, select **Reload templates**. Restart the local app,
refresh the dashboard, reload the extension at `chrome://extensions`, and
refresh open CRM orders to load the new preview.

**Stock Issue** opens a popup on the current order. Check any combination of
**Extension Required**, **Suggest Different Color**, **Suggest Different Size**,
**Suggest Different Item**, and **Stock Swap**. Select the affected order sizes
for each product and color and enter the proposed resolution. The size pickers
hide designs whose CRM inventory confirms stock is already ordered. If a
product also appears on a design that still needs stock, that design's sizes
remain selectable. Reload CRM Order Assistant at `chrome://extensions` and
refresh the CRM order page. The Automation app can stay running.

A size assigned to one issue is disabled in the other sections for that
product and color. Clear its assignment to make it selectable again.

For a combined reachout, select **Stock Swap** and at least one other issue to
start the quote comparison. The scan includes every verified replacement by
default, unless its style, color, and size are already assigned to another
issue. Clear a swap’s checkbox to leave it out. Save any replacement in CRM
before queueing or previewing the reachout.

An extension names the affected sizes. It uses **in all other ordered sizes**
when the extension includes every remaining size and the other selected issues
cover the rest, and **in all ordered sizes** when every ordered size is delayed.

Choose **Queue reachout** to send a single issue using its existing Salesforce
template. For two or more issues, select **Preview email**, review the subject
and body, then choose **Queue reachout**. All 26
multi-issue combinations use **[AUTO] STOCK - Combined Reachout**, with one
email grouped by product. The combined email distinguishes saved swaps from
proposed size, color, item, or timing changes. The worker rechecks saved stock,
the reviewed draft, the recipient, and the Orders sender before sending.

After Salesforce Activity confirms the email, the worker saves and verifies one
Sales Note. Extension and suggestion requests also apply the existing stock
issue Slack and CRM status steps. Use **Retry** on the original task to recover
a later step after a confirmed send. Uncertain sends stop for Activity review.

Restart the local Automation app, refresh the dashboard, reload the extension
at `chrome://extensions`, and refresh open CRM orders.

### Earlier Stock Issue requests

The following sections describe the previous dialog and its queued requests.

## Stock Issue: Extension Required

Choose **Stock Issue → Extension Required** on an order page, select the affected
products/colors, and enter the extension days. Each product starts with all its
detected order sizes checked. Use its **Clear** button to deselect those sizes,
then check only the sizes that need an extension. Each selected product requires
at least one size before **Queue task** is enabled. Products with unreadable order
sizes cannot be queued for this workflow.

The saved CRM Sales Note and Salesforce email place the color before the product
description and describe each product/color with its own sizes. One size uses
`size x-large`; multiple sizes use `sizes medium, large, and x-large`.
Selecting every detected size uses `all ordered sizes`
(a product with only one ordered size still names that size). CRM size codes such
as `XL` are expanded for the message text. A note can read `An extension of 5 days
is needed for 5040 black Bayside Performance T-Shirts in size x-large`,
followed by the existing `Emailed Txted` line.

After updating to **1.5.9**, restart the local Automation app, reload CRM Order
Assistant at `chrome://extensions`, and refresh open CRM order pages.

Restart the local Automation app to load changes to the sales notes and email
wording.

## Stock Issue: Suggest Different Size or Color

The Size and Color emails use the same color-before-description wording as
Extension Required, such as `5040 black Bayside Performance T-Shirts in size
medium`. Multiple sizes use `in sizes medium and large`. Each product/color
keeps its own affected sizes, and the Size email names all selected sizes even
when every order size was selected. Suggested replacement sizes or colors remain
alternatives joined with `or`.

The generated draft changes the template's stock availability sentence to
`The [selected products] cannot currently be supplied because of stock shortages`.
This works for both one product and multiple products without choosing `is` or
`are` from catalog descriptions. The draft is verified before sending.

Restart the local Automation app to load this wording update.

## Unresponsive cancellation and item suggestion emails

Version **1.7.12** provides these email options on the current order:

- **Cancel > Unresponsive** runs the existing unresponsive cancellation/refund
  workflow. Its editable **[AUTO] CANCEL - Unresponsive** starter template
  requires `[ORDER-NUMBER]` in the title and contains placeholder body copy.
- **Stock Issue > Suggest Different Item** scans the CRM order's products/colors.
  Check each affected item. A required **Suggested replacement product** input
  appears directly underneath each checked product/color. A single detected
  product starts checked; multiple products start unchecked so you choose every
  affected item explicitly. Each checked item also shows its detected order sizes,
  initially all checked. Use **Clear** to choose particular sizes or **Select all**
  to restore all sizes for that item. **Queue task** requires at least one size
  and a replacement for every checked item. Products with unreadable order sizes
  cannot be queued. Unchecking hides its controls and excludes the item from the request;
  checking it again restores the text entered while this dialog is open.
  The **[AUTO] STOCK - Item** template requires `[ORDER-NUMBER]` in the title
  and `[STOCK]` and `[PRODUCT]` in the body. These placeholders use corresponding
  stock and replacement lists in the same order: one item, two joined with
  `and`, or three or more separated by commas with a final `and`. Commas inside
  a replacement remain part of that item's text. All pairs use one email.
  Only `[STOCK]` receives size wording: `in size medium`, `in sizes medium and
  x-large`, or exactly `in all sizes` when every detected size is selected,
  including an item with only one detected size. `[PRODUCT]` uses your replacement
  text without adding sizes. The worker rechecks saved item IDs, product details, sizes, and
  quantities before preparing the email. Save any actual replacement in CRM
  through your normal editing workflow.

Edit placeholder copy in **Settings > Salesforce Template** before using these
emails. Both starter templates are added once, preserving any existing saved
content, renames, or deliberate removals. Missing required placeholders stop
the email for review.

Suggest Different Item uses the local queue, recipient/Orders sender checks,
Salesforce Activity confirmation, and bounded resend policy. Its per-order
receipt under `runtime/state/stock_issue_item_emails/` prevents a title edit from
repeating a confirmed email. A changed replacement, stock, recipient, or an
edited draft after an uncertain attempt stops for Activity review. Use **Retry**
on the original queue entry to retain its selections and entered replacement.

After Salesforce Activity confirms the email, the worker appends this **Sales
Note**, using the same stock sizes and corresponding replacement list as the email:

```text
[STOCK] stock issue
Suggest [PRODUCT]
Emailed Txted
```

Each line is separated by a real newline. The saved note must persist after a
reload. The worker then sends `[CRM ORDER LINK] - Rush Order stock issue` to the
same Rush Order Slack channel used by the other stock issue reachouts when the
dashboard's **Post to M6** switch is On. It requires a confirmed Slack delivery
receipt, or an intentional skip while that switch is Off, before applying the configured stock issue
status (normally **Issue - Stock**) and verifying it after a reload. Retrying the
original queue entry reuses the confirmed email and Slack receipts and skips an
already saved note. A failed or uncertain follow-up stops the task at that stage
for recovery; it cannot report completion before all stages succeed.

The worker enters Edit Order before setting the Sales Note draft and verifies
saved Sales Notes after reloading. An unsaved draft or a matching Production Note
does not count. A missing Sales Note gets one save retry. Existing Production
Notes remain intact. Restart the local app and refresh the dashboard after this
correction; no extension reload or CRM page refresh is required. Retry the
original failed queue entry, including tasks stopped at `production_note`, to
reuse its confirmed email and finish the Sales Note, Slack, and status steps.

**Post to M6** sits at the right end of the dashboard's main tab bar. It defaults
to On, persists on the computer running the local app, and applies to both
dashboard automation and extension requests through that app. Off skips only
M6 (`T03DK2TN7/C04KPACK6VC`); other Slack channels retain their behavior. It does
not suppress CRM saves, status updates, or Salesforce emails. Changes apply at
the Slack step without an extension reload. Turning it back on does not send
messages skipped by finished tasks.

Previously queued requests retain their original combined replacement text on
Retry. The worker does not guess individual replacements from that older text.
An existing confirmed single-item email is recognized after updating; changed
or ambiguous older multi-item receipts stop for review before another send.
Requests queued before size selection retain their original whole-item scope.
Confirmed emails with the same stock/replacement pairs can be reused when all
sizes are selected. A changed size selection or an unconfirmed draft whose
wording changes stops for Activity review instead of starting another send budget.
Older app versions reject the new requests rather than dropping the sizes.

Restart the local Automation app, refresh the dashboard, reload CRM Order
Assistant at `chrome://extensions`, and refresh open CRM order pages.

## Salesforce Orders email default - 1.7.19

Each newly opened Salesforce Lightning email composer automatically selects
**Orders &lt;orders@rushordertees.com&gt;** in its **From** dropdown. This works
independently of CRM dark mode and the local Automation app, including composers
opened after navigating between Salesforce records without refreshing the page.

An email already using Orders is left alone. After the default is applied, you
can manually choose another sender for that draft. The extension yields if you
start clicking or typing while its selection is pending. It uses only the
composer's From dropdown and its linked popup, with an exact email-address match;
Orders Team and similar addresses do not qualify. It never clicks Send or edits
the recipients, subject, or body.

If Orders is missing, disabled, ambiguous, or the dropdown does not load within
three seconds, selection stops and the current sender remains. A rejected
selection is not retried. Check the visible From value before sending. Reload
**CRM Order Assistant 1.7.19** at `chrome://extensions` and refresh open Salesforce
pages to enable this feature. No local Automation app restart is needed.

Offline browser verification uses sanitized markup based on saved Salesforce
pages and an isolated Chrome profile; it never opens a live customer record:

```powershell
python -m unittest discover -s tests -p test_salesforce_sender_browser.py
```

Set `CHROMEDRIVER` if a local driver is not already available under `.wdm/`.

## Salesforce tab reuse

Clicking a Salesforce link in CRM reuses an existing Salesforce tab in the current Chrome profile, with a preference for the order's window. From a CRM order, a new or reused Salesforce tab opens immediately to the right of the order. Reusing a tab from another window brings it into the order's window. Chrome's pinning and window rules can limit tab placement.

The extension also catches Salesforce links that create a new tab or window through browser navigation and folds them into the existing Salesforce tab. Chrome extensions cannot reuse tabs from another Chrome profile, an incognito session where the extension is disabled, or a separate browser application.

## Supported pages

- `https://crm2.legacy.printfly.com/order/<id>`
- The same-origin embedded order app at `https://crm2.legacy.printfly.com/app#/order/<id>`

Dark mode and order tools remain scoped to these order routes. The separate
list highlighter supports `/report`, `/reports`, and `/orders` list routes,
including their embedded `/app#` forms. It only styles rows containing one
identifiable order and matching readable production and fulfillment/due dates.
The list buttons use the native selectable rows in CRM's report table. The manifest injects
across the CRM host to reach embedded frames; `content.js` keeps its order-page
gate. Styling exists only in screen media, so CRM printing stays light.

Account visibility runs on desktop Lightning Account record views on HTTPS
`*.salesforce.com` and `*.force.com`. It uses the existing Salesforce host access.
The separate sender content script runs on HTTPS `*.salesforce.com` and
`*.force.com` pages, including matching frames, and acts only on Salesforce's
OutgoingEmail From fields. It uses the extension's existing Salesforce host
access and adds no permissions or local-app requests.

## Local app bridge and order tools

### Parallel order workers — 1.8.7

Supported single-order actions share the local app's existing 1–8 worker setting
in **Settings > System & workers**: all five Cancel choices, Copyright Removal
and Copyright Reachout, Complicated EMB (both routes), Oversize EMB, Address
Validator, Product Separator, Order Goods, and Push Back. An arriving order can
take a free slot while earlier orders are still working. Each order keeps its
own queue entry, progress, report, cancellation, and receipt-preserving Retry.
Only different orders run together. Work stops admitting new orders at an
intervening unsupported queue entry, so it runs after the current workers drain.
Stock Issue, Stock Swap, Extra Print Areas, Auto Splitter, Shipping Bypasser,
Reorder Stock, dry runs, list runs, and scheduled/repeating tasks retain their existing
queue execution. Push Back's vendor-cart fallback remains serialized.

Cancellation/reachout slots reuse the existing Salesforce Worker Setup/Test
profiles; sign in to any newly enabled slots there. Saved queue requests retain
their exact reason and design/area selections. Restart recovery never replays an
interrupted running action automatically; review it and use its original Retry.

Order-page status is now scoped to its own queued request. Matching open order
tabs, including duplicate tabs, refresh once after completion. Native edits,
unsaved notes, staged All Tabs edits, and open dialogs defer the refresh until
they close. Lost app connections are checked again automatically. Native All
Orders Save All keeps its existing no-refresh behavior.

Restart the local app and refresh the dashboard, reload **CRM Order Assistant
1.8.7** at `chrome://extensions`, and refresh open CRM order pages. No new
extension permission is needed. QGT spreadsheet support is unchanged.

The extension checks `http://127.0.0.1:5123/api/extension/bridge/status` when its popup opens, so it can confirm the local Automation app is running. It never asks for, reads, or stores the Automation app PIN. The control bridge accepts only loopback Chrome-extension requests.

The **Manual Process** menu beside **Send Invoice** provides **Address Validator**, **Product Separator**, **Splitter/Consildator**, **Order Goods**, **Shipping Bypasser**, **Push Back**, and **Extra Print Areas** for the open order. Cancel, Reachout, and Stock Issue provide their own workflow menus. Each request targets only the current order and enters the local Automation queue, waiting for any active task. The order page shows queued, working, and review status beside Manual Process and refreshes after tasks that change the order.

Selecting **Shipping Bypasser** from **Manual Process** is an explicit approval to use SanMar stock without the normal 10-piece per-size safety buffer. It still stops when SanMar has fewer units than the order requires. List-driven Shipping Bypasser runs retain the 10-piece buffer.

The same action supports 45 reviewed additional subcontractors. The local worker
matches the approved SanMar saved address and ships UPS, including NJ stock,
without pickup. The newest saved Production Note containing **LATEST SHIP DATE**
sets their deadline; arrival and production must both be earlier, with production
on arrival day allowed. Missing/ambiguous notes or ETAs stop that tab. CRM's actual
Due Date is preserved. Other eligible tabs continue, and the desktop notification
identifies failed tabs even after partial success, including Mach6. Restart the
local app to load notifications; no extension reload or page refresh is required.
No new automatic list is configured. See the
[subcontractor guide](../docs/SHIPPING_BYPASSER_SUBCONTRACTORS.md) for aliases,
year rollover, shipping checks, and initial manual testing.

Manually queued single-order Shipping Bypasser tasks also support in-house NJ-only stock: the worker verifies **Pick Up at warehouse > Robbinsville**, uses the original customer PO, and records one CRM Manual Order without an ADD PO or Add box. Retry retains this behavior and the existing purchase receipts. Automatic Processing and list-driven runs keep the NJ-only review stop. Restart the local Automation app to enable this change; no extension reload or page refresh is needed.

The worker prefers one warehouse, but checks a closer split before stopping when that complete shipment would arrive too late. The split retains the selected buffer setting and must pass cart validation and the delivery-date check for every warehouse. It uses one customer PO and the usual production note describing the boxes and quantities from each warehouse. This worker update loads on the next queued run; no app restart, extension reload, or page refresh is required.

## Stock Swap reachout

Save the replacement products in CRM first, then use **Reachout > Stock Swap >
Queue task**. You can also check only **Stock Swap** in the **Stock Issue** popup
and choose **Queue reachout**. The worker scans after the task starts and emails
all verified swaps. The comparison reads the original items
from `https://crm2.legacy.printfly.com/app#/quotes/<linked-quote-id>` and the
replacement items from the saved current order, including **Style Sub** fields.
The product comparison reads both pages; the workflow records the confirmed
customer reachout in the order's Sales Notes.

The quote ID comes from the saved order's **Quote** link (`quoteId`), rather
than assuming it equals the order number. For example, an order numbered
**1234567** can link to quote **7654321**. The worker checks
the quote ID, linked order when present, and customer account before comparison.
It waits for CRM's identity, design, and product data to load, and supports the
original quote's `items`/`po` fields as well as the order's `designItems`/`PO`.

Edit **[AUTO] Stock Swap** in the app's **Settings > Salesforce Template**.
The initial title is `Order #[ORDER-NUMBER] - Stock Swap`; the body contains
placeholder copy for you to edit. Keep `[ORDER-NUMBER]` in the title,
`[STOCK]` for the original item(s), and `[PRODUCT]` for the replacement item(s)
in the body. Each item includes its style, color, description, and affected
sizes. Multiple swaps use corresponding numbered lists in both
placeholders. Unchanged products and unaffected quantities are excluded.

The email and Sales Note name one affected size as `in size medium` and a
partial selection as `in sizes medium and large`. When the affected sizes cover
every ordered size for that product/color and there is more than one size,
they use `in all sizes`. A product with only one ordered size still names that
size. Original and replacement products are checked independently against their
own complete ordered sizes, including other design tabs. Stock Swap detects
these sizes automatically from the saved quote and order.
Size quantities remain part of the comparison and retry checks. Existing
confirmed email receipts and earlier Sales Notes are retained; a changed draft
after an unconfirmed attempt still stops for review. This wording update loads
with the next queued worker; no app restart or extension reload is needed.

The scanner matches design tabs by unique saved IDs, artwork and PO, artwork,
or PO. After Product Separator, it includes products from an extra order tab
when its saved Design Name exactly matches one order tab already matched to the
quote. When there is no individual tab match, the worker can match a group
to one quote design by their exact saved Design Name and shared artwork ID,
even when the order uses different PO labels. It then compares style/color and
quantities by size. Saved product IDs distinguish multiple equal-quantity swaps
when available. A missing or wrong quote,
multiple quote options, unmatched designs, added/removed quantities, or
ambiguous replacement pairs stop for review before sending. A single original
and replacement with equal total quantities can have different size labels;
the email and Sales Note retain each item's own sizes. Multiple products still
require an unambiguous pairing.

The existing recipient/Orders sender checks, Salesforce Activity confirmation,
and bounded resend policy apply. Per-order receipts under
`runtime/state/stock_swap_emails/` also prevent title edits from repeating a
confirmed email. A confirmed reachout with a different solution, such as an
alternate size suggestion, allows the standalone Stock Swap to send for the
same stock. An uncertain send, changed standalone swap, or changed recipient requires
review of Salesforce Activity; keep the original queue entry and receipts.
Use **Retry** on that entry after resolving the reported issue.

After Salesforce Activity confirms the email, the workflow appends this Sales
Note, using the same original and replacement item lists as the email:

```text
Swapped [STOCK] to [PRODUCT]
Emailed
```

It preserves existing notes and draft text, reloads the order to verify the new
note persisted, and skips a matching saved note on retries. If the note fails
to save, Retry uses the confirmed-email receipt and recovers the note without
resending the email. Dry runs preview the note without saving it. The Sales
Note update loads on the next queued run; no app restart or extension reload
is needed for this worker update.

The loading, linked-quote, and original-quote product-field fixes also load on
the next queued run; no app restart or extension reload is needed.

For a single-order draft check, `python workers/crm_stock_swap.py --order-id
1234567 --dry-run` reads both pages and verifies the Salesforce draft without
clicking Send. The queue uses the same worker subprocess and saved result contract.

Restart the local app, refresh the dashboard, reload CRM Order Assistant at
`chrome://extensions`, and refresh open CRM order pages after updating.

# Complicated EMB design selection

Reachout > Complicated EMB scans the order design tabs and offers tabs with
readable print methods, including ink and mixed-method designs. Designs already
switched from embroidery to ink printing remain selectable. Choose the affected
print area(s) under each Design Name, then answer "Feedback required?" with Yes
or No. A single design with one area is preselected, including tabs labelled
View Proofs after proof creation. Multiple designs or areas require selection.
The scan returns to the tab that was open before scanning.

Both feedback and HDD routes retain their selected areas. Templates containing
`[PRINT] for [DESIGN]` or `[PRINT] for "[DESIGN]"` list each selected area with
its own design in one email, for example `front print and back print for
"Team Logo" and the front-left chest print for "Crest"`. Area names use lowercase
and include `print`; Design Names keep their original case and template quotes.
Straight and smart quotes are supported. Earlier `[DESIGN]`-only templates,
including feedback templates, remain supported.

The worker rechecks each selection before processing and stops if its name or
area changed, the tab is unavailable, or its print methods cannot be read.
Choose the replacement method in the [print method picker](#embroidery-reachout-print-methods---1824).
Older queued requests without area selections can resolve one unambiguous area per selected design;
multiple areas stop for selection through the extension. Direct single-order runs
without design selections require one available design with one area.

For an order with one active design tab, the sales note starts with
`Complicated embroidery` and omits the tab number. Orders with multiple tabs keep
the selected tab numbers, even when only one tab is selected. Retrying an order
with the earlier `Tab 1 is Complicated Embroidery` note does not add another note.

The HDD template check accepts the current Salesforce wording
`updated the [PRINT] for "[DESIGN]", from embroidery to ink printing instead`,
the earlier `updated the design, [DESIGN]` wording, and order-level wording.
It still requires the embroidery-detail
explanation and the ink-conversion text before sending.

After updating to 1.5.11, restart the local Automation app, reload CRM Order
Assistant at `chrome://extensions`, and refresh open CRM order pages.

## Oversize EMB print-area selection

Reachout > Oversize EMB to HDD scans all available design tabs and lists their
current print areas, such as `Front-left Chest` and `Back`. Readable ink and
mixed-method designs remain available after switching from embroidery. **Front**
and **Back** areas start checked across every scanned design. Chest areas,
including **Front-left Chest** and **Front-right Chest**, and other locations
start unchecked, even when they are the only area. Adjust the affected area(s)
under each Design Name as needed, choose the replacement method, then select **Queue task**.
The scan returns you to the design tab that was open before scanning.

The `[AUTO] Oversize Embroidery` template must contain `[PRINT] for [DESIGN]` or
a quoted Design Name placeholder, such as `[PRINT] for "[DESIGN]"`. Straight
and smart quotation marks are supported and retained around each design name.
One email names each selected area with its own design: for example,
`the back print for Team Logo and the front-left chest print for Crest`. Area
names use lowercase and include `print`; Design Names keep their original case.
This email wording update loads with the next queued task. The worker preserves
surrounding template formatting and links, rechecks selected Design Names and
print areas before CRM notes and email preparation, and stops for review when
an area changed, is unavailable, or cannot be identified uniquely. The existing
email Activity confirmation, resend limit, and durable receipts still apply.

Direct single-order runs without extension selections can resolve a single available
design with one print area. Multiple designs or areas stop for selection through
the extension instead of guessing which area is oversized.

After updating to 1.5.12, reload CRM Order Assistant at `chrome://extensions`
and refresh open CRM order pages to load the automatic Front/Back selection.
No local Automation app restart is needed for this selection change.
