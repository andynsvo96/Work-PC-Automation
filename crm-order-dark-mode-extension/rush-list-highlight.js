// List tools have their own route gate; order tools and dark mode stay order-only.
const CRM_LIST_RUSH_CLASS = "crm-list-rush";
const CRM_LIST_ISSUE_FILTER_TITLE = "Non High Value Goods - Unreviewed DS Orders";
const CRM_LIST_HIDE_ISSUES_KEY = "crmListHideIssues";
const CRM_LIST_HIDE_ISSUES_ATTR = "data-crm-hide-issues";
const CRM_LIST_HIDDEN_ISSUES_COUNT_ID = "crm-list-hidden-issues-count";
const CRM_LIST_ISSUE_ROW_ATTR = "data-crm-list-issue-row";
const CRM_LIST_EMPTY_GROUP_ATTR = "data-crm-list-empty-production-group";
const CRM_LIST_ORDER_ROW_SELECTOR = "tbody tr.selectable[data-id]";
const CRM_LIST_SELECTED_ORDER_ROW_SELECTOR = `${CRM_LIST_ORDER_ROW_SELECTOR}.previewPaneSelected`;
const CRM_LIST_IMAGE_FORM = "form#advanceUserOptionsListForm";
const CRM_LIST_PRINT_NOTES_CELL_ATTR = "data-crm-list-print-notes-hidden";
const CRM_LIST_SALES_REVIEW_FORM = '#preview-pane order-status-apply[order-selection="report.selection"] .order-status-apply-input';
const CRM_LIST_PRODUCTION_CUTOFF_HOUR = 13;
const CRM_LIST_APPLICABLE_COLORS = new Set([
  "rgb(243, 196, 156)", // Tan.
  "rgb(32, 223, 75)", "rgb(34, 236, 72)", // Native and extension neon green.
  "rgb(134, 32, 159)", "rgb(156, 39, 176)" // Purple.
]);
const CRM_LIST_ISSUE_COLORS = {
  "stock-issues": "rgb(98, 187, 192)", // CRM's Issue - Stock.
  copyrights: "rgb(128, 0, 0)",
  "design-issues": "rgb(0, 64, 128)"
};
const CRM_LIST_DATE_PATTERN = /\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}\/\d{1,2}\/(?:\d{4}|\d{2}))(?!\d)/g;
const CRM_LIST_DATE_FIELDS = {
  fulfillment: {
    attributes: ["data-fulfillment-date", "data-fulfilment-date", "data-due-date"],
    bindings: ["fulfillmentDate", "fulfilmentDate", "dueDate"],
    label: "(?:fulfill?ment|due)\\s+date"
  },
  production: {
    attributes: ["data-production-date", "data-scheduled-print-date"],
    bindings: ["productionDate", "scheduledPrintDate"],
    label: "(?:production|scheduled\\s+print)\\s+date"
  }
};
let crmRushListRows = new Set();
let crmRushListRefreshQueued = false;
let crmListActionBusy = false;
let crmListHideIssues = null;
let crmListIssuePreferenceRevision = 0;
let crmListIssueSavePending = false;
let crmListFilteredTable = null;
let crmListRangeAnchor = null;
let crmListFirstShiftClick = null;
let crmListRangeRequest = null;
let crmListPrintNotesRoute = "";
let crmListPrintNotesButton = null;
let crmListPrintNotesHidden = false;
let crmListHiddenPrintNotesCells = new Set();
let crmListSalesReviewControl = null;
let crmListSalesReviewPending = null;

function crmListDateKey(value) {
  const dates = new Set();
  for (const token of String(value || "").match(CRM_LIST_DATE_PATTERN) || []) {
    const parts = token.split(/[-/]/).map(Number);
    let [year, month, day] = token.includes("-") ? parts : [parts[2], parts[0], parts[1]];
    if (year < 100) year += 2000;
    const date = new Date(year, month - 1, day, 12);
    if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return "";
    dates.add(`${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`);
  }
  return dates.size === 1 ? [...dates][0] : "";
}

function crmListCalendarDay(today, offset = 0) {
  // Local calendar arithmetic survives DST and month/year boundaries.
  const date = new Date(today.getFullYear(), today.getMonth(), today.getDate() + offset, 12);
  return crmListDateKey(`${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`);
}

function crmListNextBusinessDay(today) {
  const next = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1, 12);
  while (next.getDay() === 6 || next.getDay() === 0) next.setDate(next.getDate() + 1);
  return next;
}

function crmListRushDates(today = new Date()) {
  const dates = [];
  const addDates = (production, fulfillment) => {
    const pair = { production: crmListCalendarDay(production), fulfillment: crmListCalendarDay(fulfillment) };
    if (!dates.some(date => date.production === pair.production && date.fulfillment === pair.fulfillment)) dates.push(pair);
  };
  const day = today.getDay();
  const nextBusinessDay = crmListNextBusinessDay(today);
  if (day === 5) addDates(today, nextBusinessDay);
  if (day === 6 || day === 0) {
    addDates(nextBusinessDay, crmListNextBusinessDay(nextBusinessDay));
  }
  if (today.getHours() >= CRM_LIST_PRODUCTION_CUTOFF_HOUR) {
    // After the cutoff, the next working day becomes the production baseline.
    // Keep today's production eligible when CRM has not yet moved its date.
    const fulfillment = crmListNextBusinessDay(nextBusinessDay);
    addDates(today, fulfillment);
    addDates(nextBusinessDay, fulfillment);
  }
  return dates;
}

function crmListRoute(location = window.location) {
  const path = location.pathname.replace(/\/$/, "");
  return path === "/app" ? location.hash.replace(/^#!?\/?/, "/").split("?")[0] : path;
}

function crmIsOrderListRoute(location = window.location) {
  return /^\/(?:reports?|orders)(?:\/|$)/i.test(crmListRoute(location));
}

function crmListOrderId(link) {
  try {
    const url = new URL(link.getAttribute("href"), window.location.href);
    if (url.origin !== window.location.origin) return "";
    return crmListRoute(url).match(/^\/order\/(\d{7})\/?$/)?.[1] || "";
  } catch (_error) {
    return "";
  }
}

function crmListCellAtColumn(row, column) {
  let offset = 0;
  for (const cell of row.cells) {
    if (offset === column && cell.colSpan === 1) return cell;
    offset += cell.colSpan;
    if (offset > column) break;
  }
  return null;
}

function crmListDateValues(row, kind) {
  const { attributes, bindings, label } = CRM_LIST_DATE_FIELDS[kind];
  const values = [];
  const selector = [...attributes.map(name => `[${name}]`), ...bindings.map(name => `[ng-bind*='${name}']`)].join(", ");
  for (const field of [row, ...row.querySelectorAll(selector)]) {
    for (const attribute of attributes) {
      if (field.hasAttribute(attribute)) values.push(field.getAttribute(attribute));
    }
    if (bindings.some(name => (field.getAttribute("ng-bind") || "").includes(name))) values.push(field.textContent);
  }

  const text = String(row.innerText || row.textContent || "").replace(/\s+/g, " ");
  // Keep malformed labeled dates as evidence, so a group header cannot mask one.
  for (const match of text.matchAll(new RegExp(`\\b${label}\\s*:?\\s*([^|]*?)(?=\\b(?:production|scheduled|fulfill?ment|due)\\s+(?:print\\s+)?date\\b|$|\\|)`, "gi"))) {
    values.push(match[1]);
  }

  const table = row.closest("table");
  if (table && row.cells) {
    const headers = new Set(Array.from(table.querySelectorAll("th"), cell => cell.parentElement));
    for (const header of headers) {
      if (header.closest("table") !== table || !header.cells) continue;
      let column = 0;
      for (const cell of header.cells) {
        if (new RegExp(`\\b${label}\\b`, "i").test(cell.textContent) && cell.colSpan === 1) {
          const dataCell = crmListCellAtColumn(row, column);
          if (dataCell) values.push(dataCell.textContent);
        }
        column += cell.colSpan;
      }
    }
  }
  return values;
}

function crmListConsistentDate(values) {
  const dates = values.map(crmListDateKey);
  return dates.length && dates.every(date => date && date === dates[0]) ? dates[0] : "";
}

function crmListFulfillmentDate(row) {
  return crmListConsistentDate(crmListDateValues(row, "fulfillment"));
}

function crmListIsGroupRow(row) {
  return row.cells?.length === 1 && row.cells[0].colSpan > 1 && !row.matches(".image-preview")
    && !Array.from(row.querySelectorAll("a[href]")).some(crmListOrderId);
}

function crmListProductionDate(row) {
  const values = crmListDateValues(row, "production");
  // Legacy reports put Production Date in a group header, before several orders
  // and their companion image-preview rows. Never borrow a date across groups.
  if (!row.matches("tr")) return crmListConsistentDate(values);
  for (let previous = row.previousElementSibling; previous; previous = previous.previousElementSibling) {
    if (crmListIsGroupRow(previous)) {
      return crmListConsistentDate([...values, ...crmListDateValues(previous, "production")]);
    }
  }
  return crmListConsistentDate(values);
}

function crmListRowForOrder(link) {
  for (let row = link.parentElement; row && row !== document.body; row = row.parentElement) {
    const ids = new Set(Array.from(row.querySelectorAll("a[href]"), crmListOrderId).filter(Boolean));
    if (ids.size !== 1) return null;
    if (crmListFulfillmentDate(row)) return row;
  }
  return null;
}

function crmRefreshRushListRows() {
  const nextRows = new Set();
  const dates = crmIsOrderListRoute() ? crmListRushDates() : [];
  if (dates.length) {
    const checked = new Set();
    for (const link of document.querySelectorAll("a[href]")) {
      if (!crmListOrderId(link)) continue;
      const row = crmListRowForOrder(link);
      if (!row || checked.has(row) || !crmListRowIsApplicable(row)) continue;
      checked.add(row);
      const fulfillment = crmListFulfillmentDate(row);
      const production = crmListProductionDate(row);
      if (dates.some(date => fulfillment === date.fulfillment && production === date.production)) nextRows.add(row);
    }
  }
  for (const row of crmRushListRows) {
    if (!nextRows.has(row)) row.classList.remove(CRM_LIST_RUSH_CLASS);
  }
  for (const row of nextRows) {
    if (!row.classList.contains(CRM_LIST_RUSH_CLASS)) row.classList.add(CRM_LIST_RUSH_CLASS);
  }
  crmRushListRows = nextRows;
}

function crmListRowHasOrderLink(row) {
  const ids = new Set(Array.from(row.querySelectorAll("a[href]"), crmListOrderId).filter(Boolean));
  return ids.size === 1 && ids.has(row.getAttribute("data-id"));
}

function crmListSelectableRows() {
  const table = document.getElementById("report-table");
  if (!table) return [];
  // Read CRM's own visibility so Applicable actions can still clear selected
  // issue rows and the other actions keep their existing scope.
  const issuesHidden = table.hasAttribute(CRM_LIST_HIDE_ISSUES_ATTR);
  if (issuesHidden) table.removeAttribute(CRM_LIST_HIDE_ISSUES_ATTR);
  try {
    return Array.from(table.querySelectorAll(CRM_LIST_ORDER_ROW_SELECTOR))
      .filter(row => row.getClientRects().length && crmListRowHasOrderLink(row));
  } finally {
    if (issuesHidden) table.setAttribute(CRM_LIST_HIDE_ISSUES_ATTR, "");
  }
}

function crmListRowColor(row, style) {
  // Native selection/hover paints rows gray. The inline CRM status color keeps
  // the original status available even while an order is selected.
  return row.style.backgroundColor || (style || getComputedStyle(row)).backgroundColor;
}

function crmListRowIsApplicable(row) {
  // Rush highlighting must never promote another status or a dimmed issue row.
  const style = getComputedStyle(row);
  return Number(style.opacity) >= 1 && CRM_LIST_APPLICABLE_COLORS.has(crmListRowColor(row, style));
}

function crmListRowIsSelected(row) {
  return row.classList.contains("previewPaneSelected");
}

async function crmWaitForListState(ready) {
  const deadline = performance.now() + 5000;
  while (!ready()) {
    if (!crmIsOrderListRoute()) throw new Error("The CRM list changed. Return to the list and try again.");
    if (performance.now() >= deadline) throw new Error("CRM selection is busy or could not be verified. Wait for the preview to finish, then try again.");
    await new Promise(resolve => window.setTimeout(resolve, 50));
  }
}

async function crmSetListRowSelected(row, selected, isCurrent = crmIsOrderListRoute) {
  await crmWaitForListState(() => !document.querySelector("#preview-pane.loading"));
  if (!row.isConnected || !isCurrent()) throw new Error("The CRM list changed. Try again on the updated list.");
  if (crmListRowIsSelected(row) === selected) return;
  // Let CRM update its selection model and preview together.
  row.dispatchEvent(new MouseEvent("click", {
    bubbles: true, cancelable: true, view: window, button: 0,
    ctrlKey: true, metaKey: true, shiftKey: false
  }));
  await crmWaitForListState(() => crmListRowIsSelected(row) === selected);
}

async function crmSelectApplicableRows(rows) {
  const originalIds = rows.map(row => row.getAttribute("data-id"));
  const selectedRows = new Set(rows.filter(crmListRowIsApplicable));
  // Toggle only the rows that need to change. CRM owns selection and preview
  // state; adding a CSS class alone would leave bulk actions out of sync.
  for (const row of rows) {
    const selected = selectedRows.has(row);
    if (crmListRowIsSelected(row) === selected) continue;
    await crmSetListRowSelected(row, selected);
  }
  await crmWaitForListState(() => !document.querySelector("#preview-pane.loading"));
  const currentRows = new Set(crmListSelectableRows());
  if (!crmIsOrderListRoute() || currentRows.size !== rows.length
      || rows.some((row, index) => !currentRows.has(row) || row.getAttribute("data-id") !== originalIds[index]
        || crmListRowIsApplicable(row) !== selectedRows.has(row)
        || crmListRowIsSelected(row) !== selectedRows.has(row))) {
    throw new Error("The CRM list changed or selection could not be verified. Try again on the updated list.");
  }
  return [...selectedRows];
}

function crmListHasIssueFilterTitle(title) {
  if (!title) return false;
  const label = Array.from(title.childNodes)
    .filter(node => node.id !== CRM_LIST_HIDDEN_ISSUES_COUNT_ID)
    .map(node => node.textContent).join("");
  return label.replace(/\s+/g, " ").trim() === CRM_LIST_ISSUE_FILTER_TITLE;
}

async function crmSelectListRange({ table, title, anchor, row, id, url }) {
  const isCurrent = () => window.location.href === url && table.isConnected && title.isConnected
    && crmListHasIssueFilterTitle(title) && table.contains(row) && row.getAttribute("data-id") === id;
  await crmWaitForListState(() => !document.querySelector("#preview-pane.loading"));
  if (!isCurrent() || !row.matches(CRM_LIST_ORDER_ROW_SELECTOR)) throw new Error("The CRM list changed. Try again on the updated list.");
  const rows = Array.from(table.querySelectorAll(CRM_LIST_ORDER_ROW_SELECTOR));
  const ids = new Map(rows.map(item => [item, item.getAttribute("data-id")]));
  const end = rows.indexOf(row);
  const anchorIndex = ids.get(anchor.row) === anchor.id ? rows.indexOf(anchor.row) : -1;
  const start = anchorIndex < 0 ? end : anchorIndex;
  const range = rows.slice(Math.min(start, end), Math.max(start, end) + 1);
  const isEligible = item => item.getClientRects().length && getComputedStyle(item).visibility === "visible"
    && crmListRowHasOrderLink(item) && crmListRowIsApplicable(item);
  const isCurrentRow = item => isCurrent() && table.contains(item) && item.getAttribute("data-id") === ids.get(item);
  const selected = new Set(range.filter(isEligible));

  // Clear old selections, including hidden rows, before adding anything in range.
  for (const item of rows) {
    if (!selected.has(item) && crmListRowIsSelected(item)) {
      await crmSetListRowSelected(item, false, () => isCurrentRow(item));
    }
  }
  for (const item of selected) {
    if (!crmListRowIsSelected(item)) {
      await crmSetListRowSelected(item, true, () => isCurrentRow(item) && isEligible(item));
    }
  }
  await crmWaitForListState(() => !document.querySelector("#preview-pane.loading"));
  const currentRows = Array.from(table.querySelectorAll(CRM_LIST_ORDER_ROW_SELECTOR));
  if (!isCurrent() || currentRows.length !== rows.length
      || rows.some((item, index) => item !== currentRows[index] || item.getAttribute("data-id") !== ids.get(item)
        || crmListRowIsSelected(item) !== selected.has(item))
      || range.some(item => Boolean(isEligible(item)) !== selected.has(item))) {
    throw new Error("The CRM list changed or selection could not be verified. Try again on the updated list.");
  }
  return selected.size;
}

async function crmHandleListRangeClick(event) {
  const target = event.target;
  if (!event.isTrusted || event.button !== 0 || !crmIsOrderListRoute() || !(target instanceof Element)
      || target.closest("a, button, input, select, textarea, label, [contenteditable]")) return;
  const row = target.closest(CRM_LIST_ORDER_ROW_SELECTOR);
  const table = row?.closest("#report-table");
  const title = table?.closest(".middle-pane")?.querySelector(".dashhead .dashhead-title");
  if (!crmListHasIssueFilterTitle(title)) return;

  const endpoint = { row, id: row.getAttribute("data-id"), url: window.location.href };
  if (!event.shiftKey && !crmListRangeRequest) {
    crmListRangeAnchor = endpoint;
    return;
  }
  event.preventDefault();
  event.stopImmediatePropagation();
  if (!event.shiftKey || (crmListActionBusy && !crmListRangeRequest)) return;

  // A second click during the same Shift hold starts from the first Shift-click.
  const anchor = crmListFirstShiftClick || crmListRangeAnchor;
  const validAnchor = anchor?.url === endpoint.url && table.contains(anchor.row)
    && anchor.row.getAttribute("data-id") === anchor.id;
  if (!crmListFirstShiftClick || !validAnchor) crmListFirstShiftClick = endpoint;
  crmListRangeRequest = { ...endpoint, table, title, anchor: validAnchor ? anchor : endpoint };
  if (crmListActionBusy) return;

  const status = document.querySelector("#crm-select-applicable-controls [role='status']");
  crmSetListActionBusy(true);
  try {
    while (crmListRangeRequest) {
      const request = crmListRangeRequest;
      if (status) status.textContent = "Selecting orders in range…";
      const count = await crmSelectListRange(request);
      if (status) status.textContent = count ? `${count} ${count === 1 ? "order" : "orders"} selected` : "No applicable orders in this range.";
      if (crmListRangeRequest === request) crmListRangeRequest = null;
    }
  } catch (error) {
    if (status) status.textContent = error.message;
  } finally {
    crmListRangeRequest = null;
    crmSetListActionBusy(false);
  }
}

const CRM_LIST_ACTION_GROUPS = [
  ["Issue orders", [
    { key: "stock-issues", label: "Open Stock Issues", empty: "No stock issues on this page." },
    { key: "copyrights", label: "Open Copyrights", empty: "No copyright issues on this page." },
    { key: "design-issues", label: "Open Design Issues", empty: "No design issues on this page." },
    { key: "all-issues", label: "Open All Issues", title: "Open every order on this page excluded by Open Applicable.", empty: "No non-applicable orders on this page.", match: row => !crmListRowIsApplicable(row) }
  ]],
  ["Selected and applicable orders", [
    { key: "selected", label: "Open Selected", empty: "No selected orders on this page.", match: crmListRowIsSelected },
    { key: "applicable", label: "Open Applicable", title: "Select the tan, neon-green, and purple orders on this page and open them in background tabs in this window.", selectApplicable: true },
    { key: "applicable", label: "Select Applicable", title: "Select the tan, neon-green, and purple orders on this page without opening tabs.", selectApplicable: true, selectOnly: true }
  ]]
];

function crmSetListActionBusy(busy) {
  crmListActionBusy = busy;
  for (const button of document.querySelectorAll("#crm-select-applicable-controls button")) {
    button.disabled = busy;
  }
  const issueToggle = document.getElementById("crm-list-hide-issues-button");
  if (issueToggle) issueToggle.disabled = busy || crmListIssueSavePending;
  crmQueueRushListRefresh();
}

async function crmRunListAction(controls, action) {
  if (crmListActionBusy || !crmIsOrderListRoute()) return;
  crmSetListActionBusy(true);
  const status = controls.querySelector("[role='status']");
  try {
    let rows = crmListSelectableRows();
    if (action.selectApplicable) {
      crmListRangeAnchor = null;
      status.textContent = "Selecting applicable orders…";
      rows = await crmSelectApplicableRows(rows);
    } else {
      rows = rows.filter(action.match || (row => crmListRowColor(row) === CRM_LIST_ISSUE_COLORS[action.key]));
    }
    const orderIds = [...new Set(rows.map(row => row.getAttribute("data-id")))];
    if (!orderIds.length) {
      status.textContent = action.empty || "No tan, neon-green, or purple orders on this page.";
      return;
    }
    if (action.selectOnly) {
      status.textContent = `${orderIds.length} orders selected`;
      return;
    }
    status.textContent = `Opening ${orderIds.length} orders…`;
    const result = await chrome.runtime.sendMessage({ type: "crm-list:open-orders", orderIds });
    if (!result?.success) throw new Error(result?.message || "Could not confirm which tabs opened. Check the tabs before trying again.");
    const opened = result.openedOrderIds.length;
    const openedMessage = `${opened} ${opened === 1 ? "tab" : "tabs"} opened`;
    status.textContent = action.selectApplicable ? `${orderIds.length} selected · ${openedMessage}` : openedMessage;
  } catch (error) {
    status.textContent = error.message || `Could not complete ${action.label}. Refresh CRM and try again.`;
  } finally {
    crmSetListActionBusy(false);
  }
}

function crmCreateListIssueToggle() {
  const button = document.createElement("button");
  button.id = "crm-list-hide-issues-button";
  button.type = "button";
  button.className = "btn btn-primary";
  button.setAttribute("aria-label", "Hide orders with issues");
  button.setAttribute("aria-controls", "report-table");
  button.innerHTML = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path class="crm-list-eye" d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z" />
    <circle class="crm-list-eye" cx="12" cy="12" r="3" />
    <path class="crm-list-eye-off" d="m3 3 18 18M10.6 10.6a2 2 0 0 0 2.8 2.8M9.9 5.2A11 11 0 0 1 12 5c6 0 10 7 10 7a19 19 0 0 1-4.1 4.7M6.2 6.2A20 20 0 0 0 2 12s4 7 10 7a10 10 0 0 0 4.1-.9" />
  </svg>`;
  button.addEventListener("click", async () => {
    if (crmListActionBusy || crmListIssueSavePending) return;
    const hideIssues = !crmListHideIssues;
    const revision = crmListIssuePreferenceRevision;
    const status = document.querySelector("#crm-select-applicable-controls [role='status']");
    const errorMessage = "Could not save issue visibility. Click the eye to try again.";
    if (status?.textContent === errorMessage) status.textContent = "";
    crmListIssueSavePending = true;
    button.disabled = true;
    try {
      await chrome.storage.local.set({ [CRM_LIST_HIDE_ISSUES_KEY]: hideIssues });
      if (revision === crmListIssuePreferenceRevision) crmListHideIssues = hideIssues;
    } catch (_error) {
      if (status && !crmListActionBusy) status.textContent = errorMessage;
    } finally {
      crmListIssueSavePending = false;
      crmRefreshListControls();
    }
  });
  return button;
}

function crmListEmptyProductionGroups(table, issues) {
  const emptyGroups = new Set();
  const productionLabel = new RegExp(`\\b${CRM_LIST_DATE_FIELDS.production.label}\\b`, "i");
  for (const body of table.tBodies) {
    let header = null;
    for (const row of body.rows) {
      if (crmListIsGroupRow(row)) {
        header = productionLabel.test(row.textContent) ? row : null;
      } else if (header && row.matches(CRM_LIST_ORDER_ROW_SELECTOR)) {
        if (issues.has(row)) emptyGroups.add(header);
        else {
          // Keep groups containing applicable orders available to expand in CRM.
          emptyGroups.delete(header);
          header = null;
        }
      }
    }
  }
  return emptyGroups;
}

function crmRefreshListIssueFilter(table, heading) {
  const title = heading?.querySelector(".dashhead-title");
  let button = document.getElementById("crm-list-hide-issues-button");
  let count = document.getElementById(CRM_LIST_HIDDEN_ISSUES_COUNT_ID);
  const showToggle = crmListHideIssues !== null
    && crmListHasIssueFilterTitle(title);
  const filteredTable = showToggle && crmListHideIssues ? table : null;
  const issues = new Set(Array.from(filteredTable?.querySelectorAll(CRM_LIST_ORDER_ROW_SELECTOR) || [])
    .filter(row => !crmListRowHasOrderLink(row) || !crmListRowIsApplicable(row)));
  if (showToggle) {
    if (button?.parentElement !== title || count?.parentElement !== title) {
      button?.remove();
      count?.remove();
      button = crmCreateListIssueToggle();
      count = document.createElement("span");
      count.id = CRM_LIST_HIDDEN_ISSUES_COUNT_ID;
      title.append(button, count);
    }
    button.setAttribute("aria-pressed", String(crmListHideIssues));
    button.title = crmListHideIssues ? "Show orders with issues" : "Hide orders with issues";
    button.disabled = crmListActionBusy || crmListIssueSavePending;
    const hiddenCount = String(issues.size);
    if (count.textContent !== hiddenCount) count.textContent = hiddenCount;
  } else {
    button?.remove();
    count?.remove();
  }

  if (crmListFilteredTable !== filteredTable) {
    crmListFilteredTable?.removeAttribute(CRM_LIST_HIDE_ISSUES_ATTR);
    crmListFilteredTable = filteredTable;
  }
  if (!filteredTable) return;

  for (const [attribute, rows] of [
    [CRM_LIST_ISSUE_ROW_ATTR, issues],
    [CRM_LIST_EMPTY_GROUP_ATTR, crmListEmptyProductionGroups(filteredTable, issues)]
  ]) {
    for (const row of filteredTable.querySelectorAll(`[${attribute}]`)) {
      if (!rows.has(row)) row.removeAttribute(attribute);
    }
    for (const row of rows) row.toggleAttribute(attribute, true);
  }
  filteredTable.toggleAttribute(CRM_LIST_HIDE_ISSUES_ATTR, true);
}

function crmListPreviewControls(form) {
  const menu = form?.querySelector("#advanceUserOptionsList");
  const design = menu?.querySelector('input[type="checkbox"][name="designPreviews"]');
  const artwork = menu?.querySelector('input[type="checkbox"][name="customerArtwork"]');
  const apply = menu?.querySelector('a[name="apply"]');
  return design && artwork && apply ? { inputs: [design, artwork], apply } : null;
}

function crmListPreviewIsDisabled({ inputs, apply }) {
  return crmListActionBusy || Boolean(apply.closest('.disabled, [aria-disabled="true"]'))
    || inputs.some(input => input.matches(":disabled"));
}

function crmCreateListPreviewToggle(form) {
  const button = document.createElement("button");
  button.id = "crm-list-preview-button";
  button.type = "button";
  button.className = "btn btn-primary";
  button.setAttribute("aria-label", "Design previews and customer artwork");
  button.innerHTML = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
    <circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 4 4" />
  </svg>`;
  button.addEventListener("click", () => {
    if (!crmIsOrderListRoute()) return;
    const controls = crmListPreviewControls(form);
    if (!controls || crmListPreviewIsDisabled(controls)) return;
    const { inputs, apply } = controls;
    const enabled = !inputs.every(input => input.checked);
    for (const input of inputs) {
      if (input.checked === enabled) continue;
      input.checked = enabled;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
    apply.click();
    crmQueueRushListRefresh();
  });
  return button;
}

function crmRefreshListPreviewToggle(pane) {
  const form = pane?.querySelector(CRM_LIST_IMAGE_FORM);
  const controls = crmListPreviewControls(form);
  let button = document.getElementById("crm-list-preview-button");
  if (!controls) {
    button?.remove();
    return;
  }
  if (button?.parentElement !== form) {
    button?.remove();
    button = crmCreateListPreviewToggle(form);
    form.append(button);
  }
  const [design, artwork] = controls.inputs.map(input => input.checked);
  button.setAttribute("aria-pressed", design === artwork ? String(design) : "mixed");
  button.title = design && artwork ? "Turn off design previews and customer artwork" : "Turn on design previews and customer artwork";
  button.disabled = crmListPreviewIsDisabled(controls);
}

function crmRefreshListPrintNotes(table, route) {
  if (crmListPrintNotesRoute !== route) {
    crmListPrintNotesRoute = route;
    crmListPrintNotesHidden = false;
  }
  const link = table?.tHead?.querySelector('th[data-column-name="printAreaNotes"] > a');
  const header = link?.parentElement;
  if (crmListPrintNotesButton?.parentElement !== header) {
    crmListPrintNotesButton?.remove();
    crmListPrintNotesButton = null;
    if (header) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "crm-list-print-notes-toggle";
      button.textContent = link.textContent.trim();
      button.addEventListener("keydown", event => {
        if (event.key === " " || event.key === "Enter") event.stopPropagation();
      });
      button.addEventListener("click", () => {
        crmListPrintNotesHidden = !crmListPrintNotesHidden;
        crmQueueRushListRefresh();
      });
      header.append(button);
      crmListPrintNotesButton = button;
    }
  }

  const hiddenCells = new Set();
  if (header) {
    crmListPrintNotesButton.setAttribute("aria-pressed", String(crmListPrintNotesHidden));
    crmListPrintNotesButton.title = crmListPrintNotesHidden ? "Show print area notes" : "Hide print area notes";
    if (crmListPrintNotesHidden && header.colSpan === 1) {
      const column = Array.from(header.parentElement.cells).slice(0, header.cellIndex)
        .reduce((offset, cell) => offset + cell.colSpan, 0);
      for (const body of table.tBodies) {
        for (const row of body.rows) {
          if (!row.matches(CRM_LIST_ORDER_ROW_SELECTOR)) continue;
          const cell = crmListCellAtColumn(row, column);
          if (cell) {
            cell.toggleAttribute(CRM_LIST_PRINT_NOTES_CELL_ATTR, true);
            hiddenCells.add(cell);
          }
        }
      }
    }
  }
  for (const cell of crmListHiddenPrintNotesCells) {
    if (!hiddenCells.has(cell)) cell.removeAttribute(CRM_LIST_PRINT_NOTES_CELL_ATTR);
  }
  crmListHiddenPrintNotesCells = hiddenCells;
}

function crmListSalesReviewTarget(table) {
  if (!table?.querySelector(CRM_LIST_SELECTED_ORDER_ROW_SELECTOR)) return null;
  const forms = [...document.querySelectorAll(CRM_LIST_SALES_REVIEW_FORM)]
    .filter(form => form.getClientRects().length && getComputedStyle(form).visibility === "visible");
  if (forms.length !== 1) return null;
  const [form] = forms;
  const toggle = form.querySelector(":scope > .dropdown > button.dropdown-toggle");
  const input = form.querySelector(":scope > input#order-status-apply-input");
  const apply = form.querySelector(':scope > button[ng-click="orderStatusApplyController.apply()"]');
  const options = [...form.querySelectorAll(':scope > .dropdown > ul > li > [ng-click="orderStatusApplyController.handleSelection(orderStatusName)"]')]
    .filter(option => option.textContent.trim() === "Sales Reviewed");
  if (!toggle || !input || !apply || options.length !== 1) return null;
  const blocked = crmListActionBusy || crmListSalesReviewPending || form.matches(".loading") || form.closest("#preview-pane.loading") ||
    form.closest("order-status-apply").querySelector('button[ng-click="orderStatusApplyController.cancelApplyToMultiple()"]:enabled') ||
    document.querySelector(".modal.in, .modal.show") || input.disabled || toggle.disabled;
  return { form, toggle, input, apply, option: options[0], blocked: Boolean(blocked) };
}

function crmListSelectedOrderIds(table) {
  return [...new Set(Array.from(table.querySelectorAll(CRM_LIST_SELECTED_ORDER_ROW_SELECTOR), row => row.dataset.id))].sort();
}

function crmListSalesReviewResult(form) {
  const result = form.closest("order-status-apply")
    ?.querySelector('[ng-show="orderStatusApplyController.statusMessage"]:is(.text-success, .text-danger)');
  return result?.getClientRects().length ? result.textContent.trim() : "";
}

function crmConfirmListSalesReview() {
  if (!crmListSalesReviewPending) return;
  const { table, form, url, ids, earlierResult } = crmListSalesReviewPending;
  const result = crmListSalesReviewResult(form);
  if (location.href !== url || !table.isConnected || !form.isConnected || crmListSelectedOrderIds(table).join() !== ids.join() ||
      (result && result !== earlierResult)) {
    crmListSalesReviewPending = null;
    return;
  }
  const dialogs = [...document.querySelectorAll(".modal.in, .modal.show")].filter(dialog => dialog.getClientRects().length);
  if (!dialogs.length) return;
  // Consume this attempt on the first dialog. Only the CRM prompt for this status and selection may be accepted.
  crmListSalesReviewPending = null;
  const [dialog] = dialogs;
  if (dialogs.length !== 1 || !dialog.matches('[uib-modal-window][role="dialog"]') ||
      dialog.querySelector(".modal-title")?.textContent.trim() !== "Apply Status") return;
  const message = dialog.querySelector(".modal-body")?.textContent.trim().replace(/\s+/g, " ");
  const count = message?.match(/^Are you sure you want to apply the "Sales Reviewed" status to (\d+) orders?\?$/)?.[1];
  if (Number(count) !== ids.length) return;
  const matches = [...dialog.querySelectorAll('.modal-footer button[ng-click="$close()"]:enabled')]
    .filter(button => button.textContent.trim() === "OK" && button.getClientRects().length);
  if (matches.length === 1) matches[0].click();
}

function crmRefreshListSalesReview(table) {
  crmConfirmListSalesReview();
  const target = crmListSalesReviewTarget(table);
  if (crmListSalesReviewControl && crmListSalesReviewControl.form !== target?.form) {
    crmListSalesReviewControl.button.remove();
    crmListSalesReviewControl.status.remove();
    crmListSalesReviewControl = null;
  }
  if (!target) return;
  const { form, toggle, blocked } = target;
  if (!crmListSalesReviewControl) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-primary crm-order-sales-reviewed";
    button.textContent = "✓";
    button.title = "Apply Sales Reviewed to selected orders";
    button.setAttribute("aria-label", button.title);
    const status = document.createElement("div");
    status.className = "text-danger";
    status.setAttribute("role", "status");
    button.addEventListener("click", event => {
      if (!event.isTrusted || !crmIsOrderListRoute()) return;
      const table = document.getElementById("report-table");
      const current = crmListSalesReviewTarget(table);
      if (!current || current.form !== form || current.blocked) return;
      const ids = crmListSelectedOrderIds(table);
      status.textContent = "";
      current.option.click();
      if (!form.isConnected || !current.apply.isConnected || current.apply.disabled ||
          current.input.value.trim() !== "Sales Reviewed") {
        status.textContent = "CRM could not select Sales Reviewed. Check the status field before applying.";
        return;
      }
      if (crmListSelectedOrderIds(table).join() !== ids.join()) {
        status.textContent = "CRM selection changed. Check the selected orders before applying.";
        return;
      }
      const pending = { table, form, apply: current.apply, url: location.href, ids, earlierResult: crmListSalesReviewResult(form) };
      current.apply.click();
      crmListSalesReviewPending = pending;
      crmQueueRushListRefresh();
      window.setTimeout(() => {
        if (crmListSalesReviewPending !== pending) return;
        crmListSalesReviewPending = null;
        crmQueueRushListRefresh();
      }, 5000);
    });
    form.after(status);
    crmListSalesReviewControl = { form, button, status };
  }
  const { button } = crmListSalesReviewControl;
  if (toggle.previousElementSibling !== button) toggle.before(button);
  if (button.disabled !== blocked) button.disabled = blocked;
}

function crmRefreshListControls() {
  const existing = document.getElementById("crm-select-applicable-controls");
  const route = crmIsOrderListRoute() ? crmListRoute() : "";
  const table = route ? document.getElementById("report-table") : null;
  const pane = table?.closest(".middle-pane");
  const heading = pane?.querySelector(".dashhead");
  crmRefreshListIssueFilter(table, heading);
  crmRefreshListPreviewToggle(pane);
  crmRefreshListPrintNotes(table, route);
  crmRefreshListSalesReview(table);
  if (!heading) {
    existing?.remove();
    document.querySelector(".crm-list-tools-heading")?.classList.remove("crm-list-tools-heading");
    return;
  }
  if (existing?.parentElement === heading) return;
  existing?.remove();
  heading.classList.add("crm-list-tools-heading");
  const controls = document.createElement("div");
  controls.id = "crm-select-applicable-controls";
  const actions = document.createElement("div");
  actions.className = "crm-list-action-groups";
  for (const [label, groupActions] of CRM_LIST_ACTION_GROUPS) {
    const group = document.createElement("div");
    group.className = "crm-list-action-buttons";
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", label);
    for (const action of groupActions) {
      const button = document.createElement("button");
      button.id = `crm-${action.selectOnly ? "select" : "open"}-${action.key}-button`;
      button.type = "button";
      button.className = "btn btn-primary";
      button.textContent = action.label;
      if (action.title) button.title = action.title;
      button.disabled = crmListActionBusy;
      button.addEventListener("click", () => { void crmRunListAction(controls, action); });
      group.append(button);
    }
    actions.append(group);
  }
  const status = document.createElement("span");
  status.setAttribute("role", "status");
  controls.append(actions, status);
  heading.append(controls);
}

function crmQueueRushListRefresh() {
  if (crmRushListRefreshQueued) return;
  crmRushListRefreshQueued = true;
  requestAnimationFrame(() => {
    crmRushListRefreshQueued = false;
    crmRefreshRushListRows();
    crmRefreshListControls();
  });
}

async function crmLoadListIssuePreference() {
  const revision = crmListIssuePreferenceRevision;
  try {
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area !== "local" || !changes[CRM_LIST_HIDE_ISSUES_KEY]) return;
      crmListIssuePreferenceRevision++;
      crmListHideIssues = changes[CRM_LIST_HIDE_ISSUES_KEY].newValue === true;
      crmQueueRushListRefresh();
    });
    const values = await chrome.storage.local.get(CRM_LIST_HIDE_ISSUES_KEY);
    if (revision === crmListIssuePreferenceRevision) crmListHideIssues = values[CRM_LIST_HIDE_ISSUES_KEY] === true;
  } catch (_error) {
    crmListHideIssues ??= false;
  }
  crmQueueRushListRefresh();
}

function crmStartRushListTools() {
  const observer = new MutationObserver(crmQueueRushListRefresh);
  observer.observe(document.documentElement, {
    childList: true, subtree: true, characterData: true, attributes: true,
    attributeFilter: [
      "href", "class", "style", "data-id", "data-column-name", "colspan", "disabled", "hidden",
      ...Object.values(CRM_LIST_DATE_FIELDS).flatMap(field => field.attributes)
    ]
  });
  for (const event of ["hashchange", "popstate"]) {
    window.addEventListener(event, () => {
      crmListRangeAnchor = null;
      crmListFirstShiftClick = null;
      crmQueueRushListRefresh();
    });
  }
  for (const event of ["pageshow", "focus"]) {
    window.addEventListener(event, crmQueueRushListRefresh);
  }
  window.addEventListener("blur", () => { crmListFirstShiftClick = null; });
  document.addEventListener("keyup", event => {
    if (event.key === "Shift" && !event.shiftKey) crmListFirstShiftClick = null;
  }, true);
  document.addEventListener("click", crmHandleListRangeClick, true);
  document.addEventListener("click", event => {
    if (!crmListSalesReviewPending?.apply.contains(event.target)) return;
    crmListSalesReviewPending = null;
    crmQueueRushListRefresh();
  }, true);
  for (const event of ["click", "change"]) {
    document.addEventListener(event, ({ target }) => {
      if (target instanceof Element && target.closest(`${CRM_LIST_IMAGE_FORM} #advanceUserOptionsList`)) crmQueueRushListRefresh();
    }, true);
  }
  document.addEventListener("visibilitychange", crmQueueRushListRefresh);
  function refreshAtBoundary() {
    const now = new Date();
    const boundary = now.getHours() < CRM_LIST_PRODUCTION_CUTOFF_HOUR
      ? new Date(now.getFullYear(), now.getMonth(), now.getDate(), CRM_LIST_PRODUCTION_CUTOFF_HOUR)
      : new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
    window.setTimeout(() => {
      crmQueueRushListRefresh();
      refreshAtBoundary();
    }, boundary.getTime() - now.getTime() + 50);
  }
  refreshAtBoundary();
  void crmLoadListIssuePreference();
  crmQueueRushListRefresh();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", crmStartRushListTools, { once: true });
} else {
  crmStartRushListTools();
}
