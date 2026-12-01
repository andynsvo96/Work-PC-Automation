# Salesforce template editor

Open **Settings > Salesforce Template**, then choose an email from the dropdown.
Edit its **Email template name**, **Title** (email subject), and **Body**.

Use **Add** to open a new template draft. **Duplicate** copies the currently
displayed name, title, and HTML body into a new draft with a unique copy name;
this includes unsaved edits. Review it and select **Create template** to save.
The original saved template stays unchanged. Copies receive a new ID and do not
inherit the original template's previous-name references. **Cancel** discards the
new draft and returns to the saved library.

**Remove** confirms the selected saved template before deleting its local
record. If the editor has unsaved changes, the confirmation also explains that
they will be discarded. Automations that reference a removed template stop for
review until it is replaced. The previous library remains in the backup file,
and original captures are untouched. Removing the final template leaves an
empty library; use **Add** to create one again. Reload does not restore removed
templates from the capture.

New templates are available in this local library; adding or duplicating one
does not create a new automation or change an existing automation's configured
template reference. No email is sent by these controls.

Use the single **HTML** button to switch between formatted editing and HTML
source. The button is highlighted while HTML source is active; click it again
to return to the formatted view.
The toolbar supports font family, text size, bold, italic, underline, text color,
numbered and bulleted lists, indentation, alignment, links, unlinking, images,
and clearing formatting. Select text in the body before formatting it.
Use **Automatic** beside the text-color picker to reset only the selected
text's color. It follows light/dark mode while retaining fonts, sizes, bold,
italic, underline, links, lists, and other formatting. With only a caret,
Automatic applies to text typed next. New templates start with automatic text
color; choosing a color in the picker keeps that color fixed in either theme.
Existing template colors stay unchanged until you explicitly edit them. To
reset an existing body, select its normal text and choose Automatic, leaving
intentional accent colors unselected, then **Save template**.
Automatic saves inherited color rather than a light- or dark-mode RGB value;
the email's inherited color depends on its surrounding HTML and email client.
The Image control accepts a public HTTPS image URL, keeping the image hosted
with Salesforce or another public image host. Link URLs can also use a template
placeholder such as [INVOICE_LINK].

Select **Save template** or press Ctrl+S / Cmd+S while editing. This editor uses
explicit saves. Switching templates or reloading asks before discarding a draft.
If another tab or a manual JSON edit changes the same template, Save preserves
the open draft and asks you to reload and review the latest version.

The formatted view uses a separate frame. It does not execute template scripts,
submit forms, navigate links, or fetch application endpoints. Source is preserved
when you switch views or edit only the name/title, except for the metadata
cleanup described below. Editing the formatted
body serializes the body markup; browsers can normalize entities and formatting
tags during those edits. The existing document wrapper is retained.

In night mode, the formatted body and HTML source use the title field's dark
background and default light text, with readable links and dark scrollbars.
Automatic text follows theme changes immediately; explicitly assigned text
colors remain fixed. Switching themes does not change the saved HTML or the
email sent to customers.
Refresh the dashboard to load the Automatic control; no app restart or extension
reload is needed.

Keep placeholders such as [ORDER-NUMBER], [ORDER_NUMBER], [DESIGN], [PRINT], [STOCK], [PRODUCT],
[REQUEST], [COST], and [INVOICE_LINK]. Existing image URLs and link attributes
remain in the source. The two captured embroidery-guide anchors without href
remain unchanged until they are explicitly edited.

**[AUTO] STOCK - Combined Reachout** provides the greeting and sign-off for
emails with multiple Stock Issue selections. Edit the introduction, contact
instructions, sign-off, and hosted logo in the body. Keep **[ORDER-NUMBER]**
in the title, **[STOCK-ISSUES]** in its own paragraph, and **[CUSTOMER-REPLY]**
where the customer’s response is requested. CRM Order Assistant previews the
combined subject and body before the task is queued. Use the two sections
below the Body editor to change the sentences produced by those placeholders.
The stock issue fields show which tokens to keep, such as **[AFFECTED-SIZES]**
or **[BUSINESS-DAYS]**, so the email can insert the selected order details.
Choose wording for each of the three reply situations and use **Save
template** to save the body and generated wording together. Reopening Salesforce
Template refreshes the list when the editor has no unsaved changes. Use
**Reload templates** for an explicit refresh.

The first load after the combined email update upgrades the original starter
body with the familiar RushOrderTees logo and reply or call instructions.
Saved custom bodies keep their wording and HTML. Restart the app, refresh
the dashboard, reload CRM Order Assistant **1.8.38**, and refresh the CRM order.

Pasted editor metadata such as `data-pm-slice`, `data-start`, and `data-end`
is removed from HTML tags when a template is created, duplicated, or saved.
This applies to both formatted editing and HTML source. It prevents the
Salesforce error **Attribute "data-pm-slice" on element &lt;p&gt; is not allowed**.
All `data-*` attributes are removed; the remaining markup, inline styles,
links, images, text, and placeholders are preserved. After saving, the editor
shows the cleaned HTML and remains saved until you make another edit.

Existing library entries are cleaned together on their next load, retaining
the previous library in `salesforce_templates.json.bak`. Original captures are
untouched. Each email worker also cleans its HTML before filling Salesforce,
including templates supplied by an older or custom library. Recipient checks,
Activity confirmation, and duplicate-send receipts still apply.

Restart the local app and refresh the dashboard to load the save cleanup and
editor update. Workers use the cleanup on their next run. No Chrome extension
reload is needed. This cleanup addresses editor metadata; other unsupported
HTML still follows the existing sender validation.

## Local files

The active library is:

    runtime/state/salesforce_templates.json

Its previous saved version is:

    runtime/state/salesforce_templates.json.bak

On first use, if the active file does not exist, the app copies templates whose
names start with [AUTO] from the latest local capture:

    runtime/state/salesforce_email_templates_capture/<capture-date>/email_templates.json

The captured files remain a source backup. A malformed active library is reported
as an error and is never silently replaced from the capture. On a computer with
no active library or captures, the editor starts with the Stock Swap,
Unresponsive cancellation, and Suggest Different Item starter templates.

The Stock Swap update adds **[AUTO] Stock Swap** once to the active library,
retaining a backup when the library already exists. An existing template with
that name (including a retained previous name) is preserved. The initialization
is recorded in `initialized_workflow_templates`, so later edits, renames, and
deliberate removal survive reloads.

The order-email update also adds **[AUTO] CANCEL - Unresponsive** and
**[AUTO] STOCK - Item** once, using the same preservation and backup rules.
Their initial copy is placeholder text for you to edit. Existing matching
templates, including their saved previous names, are adopted without replacing
their content.

The active file uses this structure:

    {
      "schema_version": 1,
      "templates": [
        {
          "id": "stable_template_id",
          "name": "[AUTO] Example",
          "subject": "Order #[ORDER-NUMBER]",
          "body_html": "<p>Hello,</p>"
        }
      ]
    }

IDs remain stable when names change. Previous names are retained in
`previous_names`, so a worker configured with the original template name keeps
using the same record after a rename. A name reserved by another template's
history cannot be reused. Unknown per-template metadata is retained.
Files are written atomically, and a prior version is retained before a changed
template is saved, created, or removed. Duplicate names (including names retained
after a rename) are rejected. Removal requires the revision that was opened, so
another tab's newer changes cannot be deleted accidentally. The library holds up
to 500 templates. The files stay machine-local and ignored by Git. To use the
same library on another computer, copy the active JSON file there while it is
not being edited. Windows and macOS use the same relative location and format.

The editor reads and writes through the dashboard's existing PIN, CSRF, and
version-lock protections. Saving here updates the local library; it does not edit
the original Salesforce templates or send email.

## Automated emails

All 18 automation templates now load from this same JSON library: full and
partial Copyright Cancel, Content Violation, Existing T-shirt, Outside Limit,
Unresponsive, Copyright Reachout and Removal, both Complicated Embroidery routes,
Oversize Embroidery, Additional Requests, Comp Sleeves, and Stock Extension,
Color, Size, Item, and Stock Swap. Sleeve, side, reverse-print, and extra embroidery requests share
the Additional Requests sender. Sheets Scanner, queue actions, direct single-order
actions, and email recovery use the same sender paths.

Once the customer account and Orders sender are verified, the worker fills the
subject and switches the composer editor to HTML source mode. It inserts the
saved HTML in one operation, returns to formatted mode, and verifies the text,
links, images, bold text, and lists before applying the workflow's placeholders.
It does not open or search the Salesforce template picker. The send composer
does not show the template editor's Source toolbar button; its CKEditor source
command provides the same HTML mode. No operating-system clipboard is needed.

Template loading keeps Lightning DOM elements inside the page. The subject is
filled and checked in one command; the owned editor frame is addressed by its
native index or a scoped shadow path. Chrome DevTools executes the HTML source
commands in that frame, so neither element serialization nor WebDriver frame
switching is needed. All existing HTML verification still runs before Send.
Send uses verified button coordinates for one native mouse press/release, with
no fallback click after an uncertain event. Restart the app to load these shared
worker changes; no extension reload or CRM page refresh is needed.

Placeholder replacements retain their surrounding bold, font, and size markup.
The Additional Requests invoice placeholder becomes a clickable link when it is
body text, and can also be used in an anchor's `href` with a label such as
"Pay invoice". Stock Color/Size grammar changes preserve the product name's
formatting.

Workers resolve an exact configured template name (case-insensitive), a retained
previous name, or an exact stable ID. They read the latest saved content for each
draft. A missing, corrupt, ambiguous, or unsupported local template stops the
email step for review; there is no fallback to a Salesforce template or an older
plain-text library. Keep each workflow's required placeholders and identifying
wording when editing its body/title. Images must use public HTTPS URLs. Script,
form, embedded-frame, event-handler, and resource-loading CSS content is rejected
before it enters the browser.

Existing CRM save verification, recipient/From checks, Activity confirmation,
bounded resend checks, workflow receipts, and queue locks remain in effect.
Extra Print Areas/Comp Sleeves allow one send attempt, with Activity and refresh
checks but no automatic resend. An unconfirmed attempt stops for review and
keeps its receipt; a confirmed receipt suppresses later sends on Retry.
An edited template does not reset a send receipt or automatically resend an
already-confirmed email. A retry whose rebuilt subject/body differs from the
first draft stops before another send. Review an uncertain send in Salesforce
Activity using its original queue entry and receipts.

**Reachout > Stock Swap** uses `[ORDER-NUMBER]` in the title and `[STOCK]` and
`[PRODUCT]` in the body. Stock is the original product from the order's CRM quote;
Product is its saved replacement on the current order. One email covers every
unambiguous swap, with corresponding numbered lists for multiple swaps. Product
text is escaped as text while retaining surrounding template HTML formatting.
Keep each placeholder intact when formatting it. Its additional per-order
receipt prevents a changed template title from sending a confirmed email again.

**Cancel > Unresponsive** uses **[AUTO] CANCEL - Unresponsive**, retaining
`[ORDER-NUMBER]` in the title. Its body is freely editable placeholder copy.
**Stock Issue > Suggest Different Item** uses **[AUTO] STOCK - Item**, retaining
`[ORDER-NUMBER]` in the title and `[STOCK]` and `[PRODUCT]` in the body. Stock
comes from selected, verified CRM order rows. In extension **1.7.12**, each checked
item reveals its detected sizes and its own required replacement field underneath it. Multiple stock
items start unchecked. Product combines those individual replacements in the
same order as Stock; two items use `and`, and three or more use a comma-separated
list with a final `and`. All selected pairs use one email. Queue task requires
every checked item's replacement, and Retry retains those pairings. Keep each
placeholder intact when formatting it.
All detected sizes start checked, with **Clear** and **Select all** controls for
each item. Select at least one affected size for every checked item. Only Stock
gets the size suffix: `in size medium`, `in sizes medium and x-large`, or
`in all sizes` when every detected size is checked. This includes items with one
detected size. Product keeps the entered replacement text without adding sizes.
The worker verifies the saved size set and retains selections in the queue and
email receipts. Earlier whole-item requests retain their original scope.
After the email is confirmed, this workflow appends the following Production Note
with real newlines, using the same stock and replacement values as the email:

```text
[STOCK] stock issue
Suggest [PRODUCT]
Emailed Txted
```

It verifies that the note persisted after reload, sends
`[CRM ORDER LINK] - Rush Order stock issue` to the same Slack channel as the other
stock issue reachouts, then applies the configured stock issue status (normally
`Issue - Stock`) after Slack delivery is confirmed. The status must persist after
reload. Retry the original queue entry to recover a failed follow-up without
repeating the confirmed email, saved note, or confirmed Slack message. Its per-order
email receipts also block another send after title changes or uncertain attempts
with changed inputs. The workflow leaves actual product replacement to your
normal CRM editing workflow.

Copy the active JSON library to each computer that runs email workers. Missing
libraries use captures already present on that computer plus the three built-in
starter templates; each computer uses its own local library and queue.

Restart the local app and refresh the dashboard after installing this change.
No Chrome extension reload is required.

For the Stock Swap addition, restart the local app, refresh the dashboard,
reload CRM Order Assistant **1.6.7**, and refresh open CRM order pages.

For the Unresponsive starter and Suggest Different Item option, restart the
local app, refresh the dashboard, reload CRM Order Assistant **1.7.9**, and
refresh open CRM order pages.

For individual replacement fields, restart the local app, refresh the dashboard,
reload CRM Order Assistant **1.7.10**, and refresh open CRM order pages.

For affected sizes in Suggest Different Item, restart the local app, refresh the
dashboard, reload CRM Order Assistant **1.7.11**, and refresh CRM order pages.

For Suggest Different Item's production note, Slack message, and stock status,
restart the local app, refresh the dashboard, reload CRM Order Assistant
**1.7.12**, and refresh CRM order pages. The updated worker loads on its next
queued run; the extension reload displays the expanded workflow description.

## Validation

Focused storage/API checks:

    python -m unittest discover -s tests -p test_salesforce_templates.py

Worker loading, every template route, saved HTML state, and blocked active content:

    python -m unittest discover -s tests -p test_salesforce_template_composer.py

Send confirmation and recovery guards:

    python -m unittest discover -s tests -p test_salesforce_email_workflows.py

The browser fixture starts its own temporary Flask server and library, uses
the actual editor markup and assets, and never opens Salesforce or customer
orders:

    python -m unittest discover -s tests -p test_salesforce_template_editor_browser.py

It checks source preservation, saving and reloading, formatting, automatic and
fixed colors across themes, color resets on selections and newly typed text,
links, images, adding, duplicating unsaved content, removal/cancel confirmation, empty-library
recovery, draft conflicts, responsive layout, and blocked script/local-endpoint
execution. Storage/API tests also check name/history collisions, backup recovery,
failed writes, and the existing PIN/CSRF/version protections for create/remove.
If needed, set SALESFORCE_EDITOR_CHROMEDRIVER to a local ChromeDriver path and
SALESFORCE_EDITOR_CHROME to the Chrome executable. Profiles, screenshots, and
test artifacts live under runtime/debug/salesforce_template_editor_tests.
