import { SESSION_PREFIX, CRM_ORIGIN, noteKinds, dateLabels, emptyDraft, editorGroups, commonChoices, hasChanges, orderIdFromUrl, canChangeOrderSelection, canPushBack, hasOrderError, canDeselectOrderError, sortOrderRows } from "./all-orders-model.mjs";

const byId = id => document.getElementById("orders-" + id);
const colors = { "hd digital": "#ff5686", "screen printing": "#5bbad3", embroidery: "#69bd45", "direct to garment": "#7e51a1" };
const expanded = new URLSearchParams(location.search).has("editor");
document.documentElement.classList.toggle("expanded-editor", expanded);
function fitPopup() {
  document.documentElement.style.setProperty("--popup-height", Math.max(200, Math.min(600, screen.availHeight - 140)) + "px");
  document.documentElement.style.setProperty("--popup-width", Math.max(240, Math.min(760, screen.availWidth - 32)) + "px");
}
fitPopup();
window.addEventListener("resize", fitPopup);
let windowId;
let state;
let revision = 0;
let pendingDraft = Promise.resolve();
let localRequest = false;
let openDate;
let calendarMonth;
const displayDate = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeZone: "UTC" });
const displayMonth = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
const weekdays = new Intl.DateTimeFormat(undefined, { weekday: "short", timeZone: "UTC" });
const dateAt = date => new Date(date + "T00:00:00Z");

function node(tag, text, className) {
  const value = document.createElement(tag);
  if (text !== undefined) value.textContent = text;
  if (className) value.className = className;
  return value;
}
function error(message) {
  byId("status").textContent = message;
  byId("status").classList.add("error");
}
async function send(action, extra = {}) {
  const response = await chrome.runtime.sendMessage({ type: "crm-all-orders", windowId, action, ...extra });
  if (!response?.success) throw Error(response?.message || "The extension could not complete this action.");
  return response.state;
}
function receive(next) {
  if (!next || next.windowId !== windowId) return;
  // An older storage notification must not overwrite a new keystroke.
  if (state && next.revision < revision) next = { ...next, draft: state.draft, revision };
  state = next;
  revision = Math.max(revision, state.revision);
  render();
}
function persistDraft() {
  const draft = structuredClone(state.draft);
  const nextRevision = ++revision;
  state.revision = nextRevision;
  if (state.phase === "previewed") state.phase = "prepared";
  // Send immediately, even on the last keystroke before the popup closes.
  pendingDraft = send("draft", { draft, revision: nextRevision }).then(next => {
    if (next.revision >= revision) receive(next);
  });
  // Keep the rejection for dependent actions, so an undelivered draft cannot
  // silently apply an older set of edits. Also handle it when no action follows.
  void pendingDraft.catch(cause => error(cause.message));
}
async function action(name, extra = {}) {
  if (localRequest) return;
  localRequest = true;
  render();
  let failure;
  try {
    await pendingDraft;
    receive(await send(name, name === "expand" ? { screen: { left: screen.availLeft, top: screen.availTop, width: screen.availWidth, height: screen.availHeight } } : extra));
  } catch (cause) { failure = cause.message; }
  finally {
    localRequest = false;
    render();
    if (failure) error(failure);
  }
}
function field(card, label, id, options, selected, placeholder, change) {
  const row = node("label", label);
  row.htmlFor = id;
  const select = node("select");
  select.id = id;
  select.append(new Option(placeholder, ""));
  options.forEach(value => select.append(new Option(value, value)));
  select.value = selected || "";
  select.addEventListener("change", () => { change(select.value); persistDraft(); renderAreas(); renderButtons(); });
  row.append(select);
  card.append(row);
  return select;
}
function renderAreas() {
  const active = document.activeElement;
  const focusId = active?.id;
  const wrapper = byId("areas");
  wrapper.replaceChildren();
  const editable = ["prepared", "previewed"].includes(state.phase) && !state.busy && !localRequest;
  const locations = commonChoices(state.orders, "locations");
  const methods = commonChoices(state.orders, "methods");
  for (const [i, group] of editorGroups(state.orders).entries()) {
    const change = state.draft.changes[group.sourceKey] || {};
    const card = node("article", undefined, "area-card" + (change.remove ? " removed" : ""));
    const title = node("div", undefined, "area-title");
    title.append(node("span", group.label));
    const chosenMethods = change.method ? [change.method] : group.methods;
    if (chosenMethods.length === 1 && colors[chosenMethods[0].toLowerCase()]) title.style.backgroundColor = colors[chosenMethods[0].toLowerCase()];
    const remove = node("button", change.remove ? "Undo" : "×");
    remove.type = "button";
    remove.title = change.remove ? "Undo removal" : "Remove this location from its listed tabs";
    remove.disabled = !editable;
    remove.addEventListener("click", () => {
      state.draft.changes[group.sourceKey] = { ...change, remove: !change.remove };
      persistDraft(); renderAreas(); renderButtons();
    });
    title.append(remove);
    const body = node("div", undefined, "area-body");
    body.append(node("p", group.targets.map(target => `#${target.orderId}: tab${target.tabs.length === 1 ? "" : "s"} ${target.tabs.join(", ")}`).join(" · ")));
    const update = (name, value) => { state.draft.changes[group.sourceKey] = { ...change, [name]: value }; };
    const location = field(body, "Location", `orders-location-${i}`, locations, change.location, `Keep ${group.label}`, value => update("location", value));
    const method = field(body, "Method", `orders-method-${i}`, methods, change.method,
      group.methods.length === 1 ? `Keep ${group.methods[0]}` : "Keep each method", value => update("method", value));
    location.disabled = method.disabled = !editable || change.remove;
    if (change.remove) body.append(node("p", "This original location will be removed from the listed tabs."));
    card.append(title, body);
    wrapper.append(card);
  }
  state.draft.additions.forEach((addition, i) => {
    const card = node("article", undefined, "area-card");
    const title = node("div", undefined, "area-title");
    title.append(node("span", "New print area"));
    if (colors[addition.method.toLowerCase()]) title.style.backgroundColor = colors[addition.method.toLowerCase()];
    const remove = node("button", "×");
    remove.type = "button"; remove.disabled = !editable; remove.title = "Discard this new area";
    remove.addEventListener("click", () => { state.draft.additions.splice(i, 1); persistDraft(); renderAreas(); renderButtons(); });
    title.append(remove);
    const body = node("div", undefined, "area-body");
    body.append(node("p", "Added only to product tabs missing this location after the planned changes."));
    const targets = state.orders.filter(order => order.selected && order.preview?.additions?.[`a${i}`]?.length)
      .map(order => `#${order.orderId}: tabs ${order.preview.additions[`a${i}`].join(", ")}`);
    if (targets.length) body.append(node("p", targets.join(" · ")));
    field(body, "Location", `orders-add-location-${i}`, locations, addition.location, "Choose location", value => { addition.location = value; }).disabled = !editable;
    field(body, "Method", `orders-add-method-${i}`, methods, addition.method, "Choose method", value => { addition.method = value; }).disabled = !editable;
    card.append(title, body); wrapper.append(card);
  });
  if (focusId?.startsWith("orders-location-") || focusId?.startsWith("orders-method-") || focusId?.startsWith("orders-add-")) {
    document.getElementById(focusId)?.focus({ preventScroll: true });
  }
}
function currentDates(orders, kind) {
  const dates = new Map();
  for (const order of orders) {
    const date = order.snapshot?.dates?.[kind];
    if (!date) continue;
    if (!dates.has(date)) dates.set(date, []);
    dates.get(date).push("#" + order.orderId);
  }
  return dates;
}
function setDate(kind, date) {
  state.draft.dates ||= {};
  if (kind === "production") delete state.draft.pushBack;
  if (date) state.draft.dates[kind] = date;
  else delete state.draft.dates[kind];
  openDate = undefined;
  persistDraft();
  renderDates();
  renderButtons();
  byId("date-" + kind).focus();
}
function renderDates() {
  const orders = state.orders.filter(order => order.selected);
  const editable = orders.length && orders.every(order => order.status === "prepared") &&
    ["prepared", "previewed"].includes(state.phase) && !state.busy && !localRequest;
  if (!editable || state.draft.dates?.[openDate] || (openDate === "production" && state.draft.pushBack)) openDate = undefined;
  for (const [kind, label] of Object.entries(dateLabels)) {
    const current = currentDates(orders, kind);
    const draft = state.draft.dates?.[kind];
    const pushBack = kind === "production" && state.draft.pushBack;
    const trigger = byId("date-" + kind);
    const [common] = current.keys();
    const allMatch = common && current.get(common).length === orders.length;
    const value = pushBack ? "+1 day" : draft ? "Minimum " + displayDate.format(dateAt(draft)) : allMatch ? displayDate.format(dateAt(common)) :
      current.size ? "Mixed dates" : "No current date";
    trigger.textContent = label + " · " + value;
    trigger.classList.toggle("new-date", Boolean(draft || pushBack));
    trigger.disabled = !editable;
    trigger.title = editable ? (draft || pushBack ? `Clear staged ${label}` : `Open ${label} calendar`) : "";
    trigger.setAttribute("aria-expanded", String(openDate === kind));
  }
  const calendar = byId("date-calendar");
  calendar.hidden = !openDate;
  if (!openDate) return;
  const kind = openDate;
  const focused = calendar.contains(document.activeElement) ? document.activeElement.dataset.calendarKey : null;
  calendar.replaceChildren();
  calendar.setAttribute("aria-label", dateLabels[kind] + " calendar");
  const heading = node("div", undefined, "calendar-heading");
  const month = node("strong", displayMonth.format(calendarMonth));
  month.setAttribute("aria-live", "polite");
  function navigation(offset, label, glyph) {
    const button = node("button", glyph);
    button.type = "button";
    button.setAttribute("aria-label", label);
    button.dataset.calendarKey = label;
    button.addEventListener("click", () => {
      calendarMonth.setUTCMonth(calendarMonth.getUTCMonth() + offset);
      renderDates();
    });
    return button;
  }
  heading.append(navigation(-1, "Previous month", "‹"), month, navigation(1, "Next month", "›"));
  const days = node("div", undefined, "calendar-days");
  const start = new Date(calendarMonth);
  start.setUTCDate(1 - start.getUTCDay());
  for (let i = 0; i < 7; i++) {
    const day = new Date(start);
    day.setUTCDate(start.getUTCDate() + i);
    days.append(node("span", weekdays.format(day)));
  }
  const current = currentDates(orders, kind);
  const now = new Date();
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  for (let day = new Date(start), i = 0; i < 42; i++, day.setUTCDate(day.getUTCDate() + 1)) {
    const date = day.toISOString().slice(0, 10);
    const isToday = day.getTime() === today;
    const button = node("button", day.getUTCDate());
    button.type = "button";
    button.dataset.calendarKey = date;
    button.classList.toggle("outside-month", day.getUTCMonth() !== calendarMonth.getUTCMonth());
    button.classList.toggle("current-date", current.has(date));
    button.classList.toggle("calendar-today", isToday);
    if (isToday) button.setAttribute("aria-current", "date");
    button.disabled = orders.some(order => {
      const existing = order.snapshot?.dates?.[kind];
      const minimum = order.snapshot?.dateMinimums?.[kind];
      return typeof existing === "string" && existing < date && minimum && date < minimum;
    });
    const labels = [displayDate.format(day)];
    if (current.has(date)) labels.push("Current on " + current.get(date).join(", "));
    if (button.disabled) labels.push("Outside the CRM date range");
    const label = labels.join(" · ");
    button.title = isToday ? "Today · " + label : label;
    button.setAttribute("aria-label", label);
    button.addEventListener("click", () => setDate(kind, date));
    days.append(button);
  }
  const legend = node("div", undefined, "calendar-legend");
  legend.append(node("span", "Current dates", "current-date"), node("span", "Today", "calendar-today"));
  calendar.append(heading, days, legend);
  if (focused) [...calendar.querySelectorAll("button")].find(button => button.dataset.calendarKey === focused)?.focus({ preventScroll: true });
}
function showQuickEdits(open, focus = false) {
  byId("quick-options").hidden = !open;
  byId("quick-toggle").setAttribute("aria-expanded", String(open));
  if (focus) {
    const target = open ? byId("quick-options").querySelector("button:enabled") : byId("quick-toggle");
    target?.focus();
  }
}
function stockResults() {
  return new Map((state.stock?.orders || []).map(order => [order.orderId, order]));
}
function renderButtons(stock = stockResults()) {
  if (!state) return;
  const busy = state.busy || localRequest;
  const selected = state.orders.filter(order => order.selected);
  const editable = ["prepared", "previewed"].includes(state.phase);
  const pendingApply = selected.some(order => order.status === "apply-pending");
  byId("scan").disabled = busy;
  byId("order-all").disabled = busy || !selected.length;
  byId("refresh").disabled = busy || !selected.length;
  const pushBack = byId("push-back");
  pushBack.disabled = localRequest || !canPushBack(state);
  pushBack.title = state.phase !== "complete" && state.draft.dates?.production ?
    "Clear the staged Production Date to use Push Back." : "Move each selected Production Date one calendar day later, before its Due Date.";
  const quickToggle = byId("quick-toggle");
  quickToggle.disabled = busy || !selected.length;
  if (quickToggle.disabled) showQuickEdits(false);
  byId("deselect-errors").disabled = busy || !selected.some(order => canDeselectOrderError(state, order, stock.get(order.orderId)));
  byId("sort").disabled = busy;
  byId("edit").disabled = busy || !selected.length || !["scanned", "prepared"].includes(state.phase) || selected.every(order => order.status === "prepared");
  byId("apply").disabled = busy || !selected.length || !editable || !hasChanges(state.draft) || selected.some(order => order.status !== "prepared");
  byId("apply").hidden = pendingApply;
  byId("recheck").hidden = !pendingApply;
  byId("recheck").disabled = busy || !pendingApply;
  byId("save").disabled = busy || !selected.length || state.phase !== "applied";
  byId("discard").disabled = busy || !editable || !hasChanges(state.draft);
  byId("cancel").disabled = busy || !selected.length || !["prepared", "previewed", "applied", "review"].includes(state.phase);
  byId("verify").disabled = busy || pendingApply || !selected.some(order => order.expected && order.status !== "verified");
  byId("add").disabled = busy || !selected.length || !editable;
  byId("expand").disabled = localRequest;
  for (const kind of noteKinds) byId("note-" + kind).disabled = busy || !selected.length || !editable;
}
function orderLink(order) {
  const link = node("a", "#" + order.orderId);
  link.href = `${CRM_ORIGIN}/order/${order.orderId}`;
  link.addEventListener("click", async event => {
    event.preventDefault();
    try {
      const tab = await chrome.tabs.get(order.tabId);
      if (tab.windowId !== windowId || orderIdFromUrl(tab.url) !== order.orderId) throw Error("This order tab moved or navigated away. Review the order in its current window.");
      await chrome.tabs.update(order.tabId, { active: true });
      if (expanded) {
        const source = await chrome.windows.get(windowId);
        await chrome.windows.update(windowId, { focused: true, ...(source.state === "minimized" ? { state: "normal" } : {}) });
      }
    } catch (cause) { error(cause.message); }
  });
  return link;
}
function stockResult(stock, order) {
  if (!stock) return node("span", order.status === "stock-closed" ? "Tab closed" :
    order.selected ? "Not ordered" : "Not selected", "stock-result");
  const entries = stock.entries || [];
  const labels = { reading: "Checking stock…", ready: "Checking stock…", submitting: "Ordering stock…",
    confirmed: stock.alreadyOrdered ? "Already ordered" : "Stock ordered", skipped: "Skipped", review: "Needs review" };
  let label = labels[stock.status] || stock.message;
  if (stock.status === "confirmed" && stock.closed === false) label += " · Tab open";
  if (stock.status === "review") {
    if (entries.some(entry => entry.state === "confirmed")) label = "Partially ordered";
    label += " · " + (entries.find(entry => entry.state === "review")?.message || stock.message);
  }
  const result = node("span", label, "stock-result " + stock.status);
  result.title = [stock.message, ...entries.map(entry => `Tab ${entry.tab}: ${entry.message}`)].join("\n");
  return result;
}
function render() {
  if (!state) return;
  const scroll = document.querySelector(".orders-scroll").scrollTop;
  byId("status").textContent = state.message;
  byId("status").classList.toggle("error", state.phase === "review" || state.validationError === true);
  byId("count").textContent = `${state.orders.filter(order => order.selected).length} of ${state.orders.length} orders included`;
  const stockStatus = byId("stock-status");
  stockStatus.hidden = !state.stock;
  stockStatus.textContent = state.stock?.message || "";
  stockStatus.classList.toggle("error", state.stock?.phase === "review");
  const stockOrders = stockResults();
  byId("sort").value = state.sortMode || "errors";
  const list = byId("list"); list.replaceChildren();
  for (const order of sortOrderRows(state.orders, stockOrders, state.sortMode)) {
    const { orderId } = order;
    const closed = order.status === "stock-closed";
    const stock = stockOrders.get(orderId);
    const row = node("div", undefined, "order-row " + (state.stock ? "stock-mode" : order.status));
    row.classList.toggle("error", hasOrderError(order, stock));
    const check = node("input");
    check.type = "checkbox"; check.checked = order.selected;
    check.setAttribute("aria-label", "Include order " + orderId);
    check.disabled = localRequest || !canChangeOrderSelection(state, order, !order.selected);
    check.addEventListener("change", () => action("select", { orderId, selected: check.checked }));
    const link = closed ? node("span", "#" + orderId) : orderLink(order);
    if (!state.stock && order.duplicates.length) link.append(node("span", `${order.duplicates.length} duplicate tab${order.duplicates.length === 1 ? "" : "s"}`, "duplicate-label"));
    let details = state.stock ? stockResult(stock, order) : node("span", order.message);
    if (order.refreshError) {
      const result = node("div");
      result.append(details, node("div", `Refresh needs review. ${order.refreshError}`, "refresh-error"));
      details = result;
    }
    row.append(check, link, details); list.append(row);
  }
  byId("editor").hidden = !["prepared", "previewed", "applied", "review"].includes(state.phase) || !state.orders.some(order => order.snapshot && order.selected);
  renderDates();
  renderAreas();
  for (const kind of noteKinds) {
    const input = byId("note-" + kind);
    if (input.value !== state.draft.notes[kind]) input.value = state.draft.notes[kind];
  }
  renderButtons(stockOrders);
  document.querySelector(".orders-scroll").scrollTop = scroll;
}

for (const [id, name] of Object.entries({ scan: "scan", edit: "prepare", "deselect-errors": "deselect-errors", expand: "expand", apply: "apply", recheck: "recheck", save: "save", cancel: "cancel", verify: "verify" })) {
  byId(id).addEventListener("click", () => action(name));
}
byId("sort").addEventListener("change", event => action("sort", { mode: event.target.value }));
byId("quick-toggle").addEventListener("click", () => showQuickEdits(byId("quick-options").hidden, true));
for (const name of ["push-back", "order-all", "refresh"]) {
  byId(name).addEventListener("click", () => {
    showQuickEdits(false, true);
    action(name);
  });
}
document.addEventListener("click", event => {
  if (!byId("quick-edits").contains(event.target)) showQuickEdits(false);
});
byId("quick-edits").addEventListener("keydown", event => {
  if (event.key !== "Escape" || byId("quick-options").hidden) return;
  event.preventDefault();
  showQuickEdits(false, true);
});
byId("add").addEventListener("click", () => {
  state.draft.additions.push({ location: "", method: "" }); persistDraft(); renderAreas(); renderButtons();
});
byId("discard").addEventListener("click", () => { state.draft = emptyDraft(); persistDraft(); render(); });
for (const kind of Object.keys(dateLabels)) {
  byId("date-" + kind).addEventListener("click", () => {
    if (state.draft.dates?.[kind] || (kind === "production" && state.draft.pushBack)) {
      setDate(kind, "");
      return;
    }
    openDate = openDate === kind ? undefined : kind;
    if (openDate) {
      const current = currentDates(state.orders.filter(order => order.selected), kind);
      const initial = [...current.keys()].sort()[0];
      const today = new Date();
      calendarMonth = initial ? dateAt(initial.slice(0, 7) + "-01") : new Date(Date.UTC(today.getFullYear(), today.getMonth(), 1));
    }
    renderDates();
    if (openDate) byId("date-calendar").scrollIntoView({ block: "nearest" });
  });
}
byId("date-calendar").addEventListener("keydown", event => {
  if (event.key !== "Escape" || !openDate) return;
  event.preventDefault();
  const trigger = byId("date-" + openDate);
  openDate = undefined;
  renderDates();
  trigger.focus();
});
for (const kind of noteKinds) byId("note-" + kind).addEventListener("input", event => {
  state.draft.notes[kind] = event.target.value; persistDraft(); renderButtons();
});
chrome.storage.onChanged.addListener((values, area) => {
  if (area === "session" && windowId !== undefined && values[SESSION_PREFIX + windowId]?.newValue) receive(values[SESSION_PREFIX + windowId].newValue);
});
try {
  if (expanded) {
    const response = await chrome.runtime.sendMessage({ type: "crm-all-orders", action: "editor-source" });
    if (!response?.success) throw Error(response?.message || "The original Chrome window is unavailable.");
    windowId = response.state.windowId;
    receive(response.state);
  } else {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !Number.isInteger(tab.windowId)) throw Error("No Chrome window is available.");
    windowId = tab.windowId;
    receive(await send("get"));
  }
  if (state.phase === "idle") await action("scan");
} catch (cause) { error(cause.message); }
