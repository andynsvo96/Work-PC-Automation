import { SESSION_PREFIX, emptyDraft, normalizeDraft, hasChanges, orderIdFromUrl, canChangeOrderSelection, canPushBack, canDeselectOrderError, orderSortModes, closedEditorStatuses, ownsUnfinishedEditor } from "./all-orders-model.mjs";
import { assertStockIdle, runWindowOrderAll } from "./window-order-all.mjs";
import { canRefreshOrderPage } from "./order-refresh.mjs";

export const EDITOR_PREFIX = "crm-all-orders-editor:";
const nativeWaitMs = 120000;
const nativePollMs = 1000;
const frameRefreshLimit = 2;
const pendingApplyMessage = "CRM is still checking shipping. Select Recheck orders when it finishes.";
const pendingSaveMessage = "Waiting for CRM to confirm this save. Select Check save status to see the latest result.";
const pendingBatchMessage = "Some saves are still unconfirmed. Select Check save status to see the latest results.";

function productTabCount(snapshot) {
  return `${snapshot.tabCount} product tab${snapshot.tabCount === 1 ? "" : "s"}`;
}

function nextProductionDate(snapshot) {
  const { production, due } = snapshot?.dates || {};
  if (!production || !due) throw Error("Push Back skipped. A readable Production Date and Due Date are required.");
  const next = new Date(production + "T00:00:00Z");
  next.setUTCDate(next.getUTCDate() + 1);
  const target = next.toISOString().split("T")[0];
  if (next >= new Date(due + "T00:00:00Z")) throw Error(`Push Back skipped. Production Date ${target} must be before Due Date ${due}.`);
  return target;
}

function draftForOrder(draft, order) {
  if (!draft.pushBack) return draft;
  return { ...draft, dates: { ...draft.dates, production: nextProductionDate(order.snapshot) } };
}

function excludeOrder(order, error) {
  order.selected = false;
  order.validationError = true;
  order.message = error.message;
  delete order.preview;
}

function uncheckedMessage(count) {
  return count ? ` ${count} order${count === 1 ? " was" : "s were"} unchecked for review.` : "";
}

function savePhase(orders) {
  if (orders.every(order => ["saved", "verified", "skipped"].includes(order.status))) return "complete";
  return orders.every(order => ["saved", "verified", "skipped", "save-pending"].includes(order.status)) ? "save-pending" : "review";
}

export function editorBounds(screen = {}, source = {}) {
  const number = (value, fallback) => Number.isFinite(value) ? Math.round(value) : fallback;
  const availableWidth = Math.max(240, Math.min(16384, number(screen.width, source.width || 960)));
  const availableHeight = Math.max(240, Math.min(16384, number(screen.height, source.height || 900)));
  const width = Math.min(920, availableWidth - 32), height = availableHeight - 32;
  return { width, height, left: number(screen.left, source.left || 0) + Math.round((availableWidth - width) / 2),
    top: number(screen.top, source.top || 0) + 16 };
}

// A popup action owns a bounded, journaled operation in the extension worker.
// There is no worker subprocess, Flask queue, CRM HTTP write, or automatic retry.
export class AllOrdersController {
  constructor(api, { sleep = ms => new Promise(resolve => setTimeout(resolve, ms)), id = () => crypto.randomUUID() } = {}) {
    this.api = api;
    this.sleep = sleep;
    this.id = id;
    this.states = new Map();
    this.running = new Map();
    this.commands = Promise.resolve();
    this.writes = Promise.resolve();
  }

  authorized(sender) {
    return sender?.id === this.api.runtime.id && sender.url === this.api.runtime.getURL("popup.html") && !sender.tab;
  }

  async sourceWindow(message, sender) {
    if (this.authorized(sender)) return message.windowId;
    const denied = () => Error("All Orders actions are available only from this extension's popup or its bound expanded editor.");
    if (sender?.id !== this.api.runtime.id) throw denied();
    let url;
    try { url = new URL(sender.url); } catch (_) { throw denied(); }
    const editor = url.searchParams.get("editor");
    if (!editor || !/^[a-zA-Z0-9-]+$/.test(editor)) throw denied();
    const values = await this.api.storage.session.get(EDITOR_PREFIX + editor);
    const binding = values[EDITOR_PREFIX + editor];
    if (!binding || binding.url !== sender.url || (message.action !== "editor-source" && message.windowId !== binding.sourceWindowId) ||
        (sender.tab && sender.tab.id !== binding.tabId)) throw denied();
    const tab = await this.api.tabs.get(binding.tabId);
    if (tab.windowId !== binding.windowId || tab.url !== binding.url) throw denied();
    return binding.sourceWindowId;
  }

  async expand(state, screen) {
    const stored = await this.api.storage.session.get(null);
    for (const [key, binding] of Object.entries(stored)) {
      if (!key.startsWith(EDITOR_PREFIX) || binding.sourceWindowId !== state.windowId) continue;
      try {
        const tab = await this.api.tabs.get(binding.tabId);
        if (tab.windowId !== binding.windowId || tab.url !== binding.url) continue;
        const window = await this.api.windows.get(binding.windowId);
        await this.api.windows.update(binding.windowId, { focused: true, ...(window.state === "minimized" ? { state: "normal" } : {}) });
        return structuredClone(state);
      } catch (_) { /* A closed expanded editor can be replaced. */ }
    }
    const source = await this.api.windows.get(state.windowId);
    const editor = `${state.windowId}-${this.id()}`;
    const url = this.api.runtime.getURL(`popup.html?editor=${editor}&sourceWindow=${state.windowId}`);
    const window = await this.api.windows.create({ url: "about:blank", type: "popup", focused: true,
      incognito: source.incognito === true, ...editorBounds(screen, source) });
    try {
      const [tab] = window.tabs?.length ? window.tabs : await this.api.tabs.query({ windowId: window.id });
      if (!Number.isInteger(tab?.id)) throw Error("Chrome did not create an editor tab.");
      // Bind the new window before loading its UI, so it cannot accidentally
      // scan its own window or accept a different source-window parameter.
      await this.api.storage.session.set({ [EDITOR_PREFIX + editor]: { sourceWindowId: state.windowId, windowId: window.id, tabId: tab.id, url } });
      await this.api.tabs.update(tab.id, { url });
      return structuredClone(state);
    } catch (error) {
      await this.api.storage.session.remove(EDITOR_PREFIX + editor).catch(() => {});
      await this.api.windows.remove(window.id).catch(() => {});
      throw error;
    }
  }

  async persist(state) {
    const saved = structuredClone(state);
    const write = this.writes.then(() => this.api.storage.session.set({ [SESSION_PREFIX + state.windowId]: saved }));
    this.writes = write.catch(() => {});
    await write;
  }

  async load(windowId) {
    if (!this.states.has(windowId)) {
      const name = SESSION_PREFIX + windowId;
      const values = await this.api.storage.session.get(name);
      const state = values[name] || { windowId, phase: "idle", busy: false, orders: [], draft: emptyDraft(), revision: 0, message: "Scan this window to choose orders." };
      // A restarted service worker must never resume a write whose response was lost.
      if (state.busy) {
        state.busy = false;
        if (state.operation === "order-all") {
          state.stock.phase = "review";
          state.stock.message = "Window stock ordering was interrupted. Review CRM stock before retrying; no requests will be repeated automatically.";
          for (const order of state.stock.orders.filter(order => ["reading", "ready", "submitting"].includes(order.status))) {
            order.status = "review";
            order.message = "Interrupted; check this order's stock in CRM.";
          }
        } else if (state.operation === "refresh") {
          state.message = "Refresh was interrupted. Check the selected tabs before refreshing again.";
        } else {
          state.phase = "review";
          state.message = "The batch was interrupted. Review the order pages or use Check save status. No edits or saves will be repeated automatically.";
          for (const order of state.orders.filter(order => order.selected && !closedEditorStatuses.includes(order.status))) {
            order.status = "review";
            order.message = "Interrupted; review this order before starting another batch.";
          }
        }
        delete state.operation;
        await this.persist(state);
      }
      this.states.set(windowId, state);
    }
    return this.states.get(windowId);
  }

  handle(message, sender) {
    const pending = this.commands.then(() => this.dispatch(message, sender));
    this.commands = pending.catch(() => {});
    return pending;
  }

  async dispatch(message, sender) {
    const windowId = await this.sourceWindow(message, sender);
    if (!Number.isInteger(windowId) || windowId < 0) throw Error("The source Chrome window is unavailable.");
    await this.api.windows.get(windowId);
    const state = await this.load(windowId);
    const action = message.action;
    if (action === "get" || action === "editor-source") return structuredClone(state);
    if (action === "expand") return this.expand(state, message.screen);
    if (state.busy) throw Error("Wait for the current All Orders action to finish.");
    if (action === "sort") {
      if (!orderSortModes.includes(message.mode)) throw Error("Choose an available order sort.");
      state.sortMode = message.mode;
      await this.persist(state);
      return structuredClone(state);
    }
    if (action === "draft") {
      if (!["scanned", "prepared", "previewed"].includes(state.phase)) throw Error("Read the orders before editing the draft.");
      if (!Number.isSafeInteger(message.revision) || message.revision <= state.revision) return structuredClone(state);
      state.draft = normalizeDraft(message.draft);
      delete state.stock;
      state.revision = message.revision;
      if (state.phase === "previewed") state.phase = "prepared";
      delete state.preview;
      await this.persist(state);
      return structuredClone(state);
    }
    if (action === "select" || action === "deselect-errors") {
      let changed;
      if (action === "select") {
        const order = state.orders.find(order => order.orderId === message.orderId);
        if (!canChangeOrderSelection(state, order, message.selected)) {
          throw Error("Orders can only be excluded after editing starts. Resolve their native editors and scan again to include them in a new batch.");
        }
        changed = [order];
      } else {
        const stock = new Map((state.stock?.orders || []).map(order => [order.orderId, order]));
        changed = state.orders.filter(order => canDeselectOrderError(state, order, stock.get(order.orderId)));
        if (!changed.length) return structuredClone(state);
      }
      for (const order of changed) order.selected = action === "select" && message.selected === true;
      const excluded = action === "select" ? `Order ${changed[0].orderId} excluded.` :
        `${changed.length} ${changed.length === 1 ? "order" : "orders"} with errors deselected.`;
      if (state.phase !== "scanned") {
        const included = this.selected(state);
        // Only known, unsubmitted editors may continue. Interrupted or mixed
        // apply/save outcomes remain for review; no write is replayed here.
        if (state.phase === "previewed") state.phase = "prepared";
        if (state.phase === "review" && included.length) {
          if (included.every(row => ["prepared", "error"].includes(row.status))) state.phase = "prepared";
          else if (included.every(row => row.status === "applied")) state.phase = "applied";
          else if (!state.batchId && included.every(row => ["scanned", "error"].includes(row.status))) state.phase = "scanned";
          else if (included.every(row => closedEditorStatuses.includes(row.status))) state.phase = "complete";
        }
        delete state.preview;
        for (const row of state.orders) delete row.preview;
        state.validationError = included.some(row => row.validationError === true);
        state.message = `${excluded} ` +
          (!included.length ? "No orders are included." : state.phase === "review" ? "Review the remaining order errors in CRM." : "Continue with the remaining included orders.");
      } else if (action === "deselect-errors") state.message = excluded;
      await this.persist(state);
      return structuredClone(state);
    }
    if (!["scan", "prepare", "preview", "apply", "recheck", "save", "verify", "cancel", "order-all", "push-back", "refresh"].includes(action)) throw Error("Unknown All Orders action.");
    const selected = this.selected(state);
    if (action !== "scan" && !selected.length) throw Error("Select at least one CRM order.");
    if (action === "order-all") {
      await assertStockIdle(this, state);
      state.stock = { id: this.id(), phase: "ordering", message: "Reading stock on selected orders…",
        orders: selected.map(({ orderId, tabId }) => ({ orderId, tabId, duplicates: [], status: "reading", message: "Checking stock…", targets: [] })) };
    }
    if (action === "prepare" && !["scanned", "prepared"].includes(state.phase)) {
      throw Error("Scan this window before entering Edit Order.");
    }
    if (action === "push-back" && !canPushBack(state)) {
      throw Error("Push Back needs selected orders and an unstaged Production Date. Resolve any pending edits first.");
    }
    if (action === "prepare" || action === "push-back") {
      await assertStockIdle(this, state);
      await this.checkOtherBatches(state);
      if (state.phase === "complete" || !state.batchId) state.batchId = this.id();
    }
    if (["preview", "apply"].includes(action) && !["prepared", "previewed"].includes(state.phase)) throw Error("Enter Edit Order on every included order first.");
    if (["preview", "apply"].includes(action) && !hasChanges(state.draft)) throw Error("Choose a date or print-area change, or enter a new note.");
    const pendingApply = this.selected(state).some(order => order.status === "apply-pending");
    if (action === "recheck" && !pendingApply) throw Error("No included orders are waiting for a CRM shipping check.");
    if (action === "verify" && pendingApply) throw Error("Recheck the pending edits before checking saves.");
    if (action === "save" && state.phase !== "applied") throw Error("Apply and review the changes before Save All.");
    if (!["scan", "order-all", "refresh"].includes(action)) delete state.stock;
    if (action !== "refresh") for (const order of state.orders) delete order.refreshError;
    state.busy = true;
    state.operation = action;
    if (action !== "order-all") state.message = ({ scan: "Reading orders in this window…", prepare: "Opening native Edit Order on the included orders…",
      preview: "Validating every order…", apply: "Applying changes to the native editors…",
      recheck: "Rechecking pending CRM shipping checks…", save: "Saving orders through CRM…",
      verify: "Checking saved orders without submitting any changes…", cancel: "Canceling unsaved edits through CRM…",
      "push-back": "Checking which orders can move by one day…", refresh: "Refreshing tabs for the selected orders…" })[action];
    await this.persist(state);
    const task = Promise.resolve().then(() => this.run(state, action)).catch(error => {
      if (action === "order-all") { state.stock.phase = "review"; state.stock.message = error.message; }
      else if (action === "refresh") state.message = error.message;
      else { state.phase = "review"; state.message = error.message; }
    }).finally(async () => {
      state.busy = false;
      delete state.operation;
      try { await this.persist(state); } finally { this.running.delete(state.windowId); }
    }).catch(error => {
      const message = `The batch needs review because its status could not be retained: ${error.message}`;
      if (action === "order-all") { state.stock.phase = "review"; state.stock.message = message; }
      else if (action === "refresh") state.message = message;
      else { state.phase = "review"; state.message = message; }
    });
    this.running.set(state.windowId, task);
    // Reply now: the operation belongs to the service worker, not the popup.
    return structuredClone(state);
  }

  selected(state) { return state.orders.filter(order => order.selected); }

  async checkOtherBatches(state) {
    const stored = await this.api.storage.session.get(null);
    for (const [name, other] of Object.entries(stored)) {
      if (!name.startsWith(SESSION_PREFIX) || other.windowId === state.windowId) continue;
      if (other.busy && other.operation === "order-all") throw Error("Wait for Order All in the other Chrome window to finish before editing orders.");
      try { await this.api.windows.get(other.windowId); } catch (_) { continue; }
      const overlap = this.selected(state).find(order => other.orders.some(row => row.orderId === order.orderId &&
        (ownsUnfinishedEditor(row) || (row.selected && other.phase !== "complete" &&
          (other.busy || ["entering", "prepared", "applying", "applied", "saving", "saved", "refreshing", "review"].includes(row.status))))));
      if (overlap) throw Error(`Order ${overlap.orderId} has an unfinished All Orders batch in another window. Resolve that batch first.`);
    }
  }

  async tab(order, windowId, allowLoading = false) {
    const tab = await this.api.tabs.get(order.tabId);
    if (tab.windowId !== windowId || orderIdFromUrl(tab.url) !== order.orderId ||
        (tab.pendingUrl && orderIdFromUrl(tab.pendingUrl) !== order.orderId)) {
      throw Error("This tab was closed, moved to another window, or navigated away from its order.");
    }
    if (tab.discarded || tab.frozen || (!allowLoading && tab.status === "loading")) {
      throw Error("Activate this order tab and let CRM finish loading, then scan again.");
    }
    return tab;
  }

  async execute(order, state, command, discover = false, oldDocuments = []) {
    await this.tab(order, state.windowId, command.op === "save-status");
    const target = { tabId: order.tabId };
    if (discover) target.allFrames = true;
    else if (order.documentId) target.documentIds = [order.documentId];
    else target.frameIds = [order.frameId];
    let results;
    try {
      results = await this.api.scripting.executeScript({ target, world: "MAIN",
        func: command => globalThis.CRMAllOrdersPage?.execute(command) ?? null,
        args: [{ ...command, orderId: order.orderId, batchId: state.batchId }] });
    } catch (error) { error.transportLost = true; throw error; }
    const matches = results.filter(result => result.result?.orderId === order.orderId && !oldDocuments.includes(result.documentId));
    // begin/apply results may omit orderId; the document has already been pinned.
    const found = discover ? matches : results.filter(result => result.result);
    if (found.length !== 1) {
      const error = Error("The CRM order frame is missing or ambiguous. Refresh the order page and scan again.");
      error.frameUnavailable = discover;
      throw error;
    }
    const response = found[0].result;
    if (response.success !== true) throw Error(response.message || "CRM rejected the action. Review this order.");
    if (discover && response.adapterVersion !== 10) throw Error("Refresh this CRM order page to load the updated All Orders controls, then scan again.");
    if (discover) { order.frameId = found[0].frameId; order.documentId = found[0].documentId; }
    return response;
  }

  async inspect(order, state, oldDocuments) { return this.execute(order, state, { op: "inspect" }, true, oldDocuments); }

  async inspectWithFrameRecovery(order, state, recovery = { remaining: frameRefreshLimit }) {
    try { return await this.inspect(order, state); }
    catch (error) { if (!error.frameUnavailable) throw error; }
    const missingFrame = "The CRM order frame is missing or ambiguous.";
    const unsafe = `${missingFrame} Check for unsaved edits, open dialogs, or pending work before refreshing this order.`;
    if (ownsUnfinishedEditor(order) || (state.phase !== "scanned" && order.status === "error")) {
      throw Error(`${unsafe} Manual review required.`);
    }
    while (recovery.remaining > 0) {
      recovery.remaining--;
      try { return await this.reloadOrderTab(order, state, unsafe); }
      catch (error) {
        if (!error.frameUnavailable) throw Error(`${error.message} Manual review required.`, { cause: error });
      }
    }
    throw Error(`${missingFrame} Still unavailable after ${frameRefreshLimit} refresh attempts. Manual review required.`);
  }

  async reloadOrderTab(order, state, unsafeMessage) {
    const tab = await this.tab(order, state.windowId);
    const frames = await this.api.scripting.executeScript({ target: { tabId: order.tabId, allFrames: true },
      world: "MAIN", func: canRefreshOrderPage, args: [order.orderId, true] });
    if (!frames.some(frame => frame.frameId === 0 && frame.documentId) || frames.some(frame => frame.result !== true)) {
      throw Error(unsafeMessage);
    }
    const current = await this.tab(order, state.windowId);
    if (current.pendingUrl || current.url !== tab.url) throw Error("This order navigated while its CRM frame was being checked.");
    await this.api.tabs.reload(order.tabId);
    const oldDocuments = frames.map(frame => frame.documentId).filter(Boolean);
    const until = Date.now() + 15000;
    do {
      const current = await this.tab(order, state.windowId, true);
      if (current.status !== "loading") {
        try { return await this.inspect(order, state, oldDocuments); }
        catch (error) { if (!error.frameUnavailable && !error.transportLost) throw error; }
      }
      await this.sleep(250);
    } while (Date.now() < until);
    const error = Error("The CRM order frame is still missing or ambiguous after refresh. Review this order and scan again.");
    error.frameUnavailable = true;
    throw error;
  }

  async refresh(state) {
    const tabs = await this.api.tabs.query({ windowId: state.windowId });
    let refreshed = 0, issues = 0;
    await Promise.all(this.selected(state).map(async order => {
      delete order.refreshError;
      const copies = tabs.filter(tab => tab.windowId === state.windowId && orderIdFromUrl(tab.url) === order.orderId);
      if (!copies.length) {
        order.refreshError = "No matching tabs remain in this window.";
        issues++;
        return;
      }
      const outcomes = await Promise.allSettled(copies.map(async ({ id: tabId }) => {
        const primary = tabId === order.tabId;
        const unsafe = "Check for unsaved edits, open dialogs, or pending work in CRM.";
        if (primary && ownsUnfinishedEditor(order)) throw Error(unsafe);
        const read = await this.reloadOrderTab(primary ? order : { orderId: order.orderId, tabId }, state, unsafe);
        if (primary && order.status === "scanned") {
          order.snapshot = read.snapshot;
          order.message = productTabCount(read.snapshot);
        }
        refreshed++;
      }));
      const failures = outcomes.filter(outcome => outcome.status === "rejected");
      if (failures.length) {
        issues += failures.length;
        order.refreshError = failures[0].reason.message;
      }
    }));
    state.message = `Refreshed ${refreshed} ${refreshed === 1 ? "tab" : "tabs"}.` +
      (issues ? ` ${issues} ${issues === 1 ? "refresh needs" : "refreshes need"} review.` : "");
  }

  async assertClosedEditors(state) {
    for (const order of state.orders.filter(order => order.selected || ownsUnfinishedEditor(order))) {
      let tab;
      try { tab = await this.api.tabs.get(order.tabId); } catch (_) { continue; }
      if (tab.windowId !== state.windowId || orderIdFromUrl(tab.url) !== order.orderId) continue;
      let read;
      try { read = await this.inspect(order, state); }
      catch (error) {
        if (error.frameUnavailable && !ownsUnfinishedEditor(order) && !(state.batchId && order.status === "error")) continue;
        throw error;
      }
      if (read.editMode || read.busy || read.pending) throw Error(`Order ${order.orderId} has unsaved edits. Use Cancel unsaved edits or resolve its native editor before scanning again.`);
    }
  }

  async scan(state) {
    await this.assertClosedEditors(state);
    const tabs = (await this.api.tabs.query({ windowId: state.windowId }))
      .filter(tab => orderIdFromUrl(tab.url)).sort((a, b) => Number(b.active) - Number(a.active) || a.index - b.index);
    const orders = new Map();
    for (const tab of tabs) {
      const orderId = orderIdFromUrl(tab.url);
      if (orders.has(orderId)) { orders.get(orderId).duplicates.push(tab.id); continue; }
      orders.set(orderId, { orderId, tabId: tab.id, selected: true, status: "scanned", duplicates: [], message: "" });
    }
    state.orders = [...orders.values()];
    if (state.stock) state.stock.orders = state.stock.orders.filter(order => !order.closed && orders.has(order.orderId));
    state.draft = emptyDraft();
    state.revision++;
    delete state.validationError;
    delete state.batchId;
    await Promise.all(state.orders.map(async order => {
      try {
        const read = await this.inspectWithFrameRecovery(order, state);
        order.snapshot = read.snapshot;
        if (read.editMode || read.busy || read.pending) throw Error("Already editing or busy. Resolve this order's native editor before including it.");
        order.message = productTabCount(read.snapshot);
      } catch (error) { order.status = "error"; order.selected = false; order.message = error.message; }
    }));
    state.phase = "scanned";
    state.message = `${state.orders.length} unique CRM order${state.orders.length === 1 ? "" : "s"} found in this window. Choose orders, then Edit Selected.`;
  }

  async validate(state, draft = state.draft) {
    await Promise.all(this.selected(state).map(async order => {
      try {
        if (order.status !== "prepared") throw Error("This order has not entered Edit Order successfully.");
        const nativeDraft = draftForOrder(draft, order);
        const result = await this.execute(order, state, { op: "preview", draft: nativeDraft });
        order.preview = result.summary;
        delete order.validationError;
        if (draft.pushBack) {
          order.message = `Production Date will move to ${nativeDraft.dates.production}.`;
          return;
        }
        order.message = `${result.summary.changed} area change${result.summary.changed === 1 ? "" : "s"}, ${result.summary.added} additions, ${result.summary.removed} removals; tabs ${result.summary.tabs.join(", ") || "unchanged"}; ${result.summary.notes.length} new note categories.`;
        if (result.summary.dates?.length) order.message += " Changing " + result.summary.dates.join(" and ") + ".";
        if (result.skipSave) order.message = "No changes needed for this order.";
      } catch (error) {
        excludeOrder(order, error);
      }
    }));
  }

  async checkSaveStatus(order, state) {
    const allowPending = order.status === "save-pending";
    const read = await this.inspect(order, state);
    if (!allowPending && (read.editMode || read.busy || read.pending)) throw Error("The native editor is still open or busy. Review this order's save status in CRM.");
    const result = await this.execute(order, state, { op: "verify", expected: order.expected, allowPending });
    if (result.pending) return;
    order.status = "verified";
    order.message = "Current page values match the applied changes. No refresh was requested.";
  }

  async waitForNativeStatus(order, state, command) {
    const until = Date.now() + nativeWaitMs;
    let result = await this.execute(order, state, command);
    // Short status checks let the service worker monitor slow tabs after the popup closes.
    while (result.pending) {
      const remaining = until - Date.now();
      if (remaining <= 0) break;
      await this.sleep(Math.min(nativePollMs, remaining));
      result = await this.execute(order, state, { op: command.op + "-status" });
    }
    return result;
  }

  async waitForSave(order, state) {
    const result = await this.waitForNativeStatus(order, state, { op: "save" });
    if (result.pending) {
      order.status = "save-pending";
      order.message = pendingSaveMessage;
    } else {
      order.status = "saved";
      order.message = state.draft.pushBack ? `Production Date saved as ${order.expected.dates.production}.` :
        "Native Save Order completed. Inspect the order page.";
    }
  }

  async confirmCanceled(order, state) {
    const until = Date.now() + 15000;
    let lastError;
    while (Date.now() < until) {
      try {
        const read = await this.inspect(order, state);
        if (read.editMode || read.busy || read.pending) throw Error("CRM has not finished discarding this order's edits.");
        if (!order.original) throw Error("This older batch has no discard baseline. Check the order manually before starting a new batch.");
        await this.execute(order, state, { op: "verify", expected: order.original });
        return;
      } catch (error) {
        if (/moved to another window|navigated away|older batch/.test(error.message)) throw error;
        lastError = error;
        await this.sleep(150);
      }
    }
    throw lastError || Error("CRM could not confirm discarding the unsaved edits.");
  }

  async closeNativeEditor(order, state, unchangedOnly = false) {
    try { await this.execute(order, state, { op: "cancel", unchangedOnly }); }
    catch (error) { if (!error.transportLost) throw error; }
    await this.confirmCanceled(order, state);
  }

  async applyOrder(order, state, recheck = false) {
    try {
      const result = recheck ? await this.execute(order, state, { op: "apply-status" }) :
        await this.waitForNativeStatus(order, state, { op: "apply", draft: draftForOrder(state.draft, order) });
      if (result.pending) {
        order.status = "apply-pending";
        order.message = pendingApplyMessage;
      } else {
        order.expected = result.expected;
        order.skipSave = result.skipSave === true;
        order.status = "applied";
        order.message = order.skipSave ? "No changes needed. This order will be skipped." :
          result.dateWarning ? "Dates applied. Review this order's CRM date or shipping dialog before Save All." :
          state.draft.pushBack ? `Production Date ${result.expected.dates.production} is ready for Save All.` :
            "Applied to the native editor; not saved yet.";
      }
    } catch (error) {
      order.status = "review";
      order.selected = false;
      order.message = error.message;
    }
    await this.persist(state);
  }

  finishApplying(state, excluded) {
    const orders = this.selected(state);
    const exclusions = uncheckedMessage(excluded);
    if (orders.some(order => order.status === "apply-pending")) {
      state.phase = "review";
      state.message = "Some shipping checks are still pending. Select Recheck orders to see the latest results." + exclusions;
    } else if (!orders.length) {
      state.phase = "review";
      state.message = "No included orders could be applied." + exclusions;
    } else {
      state.phase = "applied";
      state.message = (orders.every(order => order.skipSave) ? "No included orders need changes. Choose Save All to close their editors." :
        "Changes are applied to the native editors. Save All to keep them.") + exclusions;
    }
  }

  async prepare(state, pushBack = false) {
    const orders = this.selected(state);
    await Promise.all(orders.map(async order => {
      if (order.status === "prepared") return;
      try {
        const recovery = { remaining: frameRefreshLimit };
        const read = await this.inspectWithFrameRecovery(order, state, recovery);
        if (read.editMode || read.busy || read.pending) throw Error("This order is already editing or busy.");
        if (pushBack) {
          try { nextProductionDate(read.snapshot); }
          catch (error) { excludeOrder(order, error); return; }
        }
        for (const tabId of order.duplicates) {
          const duplicate = await this.inspectWithFrameRecovery({ ...order, tabId }, state, recovery);
          if (duplicate.editMode || duplicate.busy || duplicate.pending) throw Error("A duplicate tab for this order has unsaved edits. Resolve it first.");
        }
        order.status = "entering";
        await this.persist(state);
        const result = await this.execute(order, state, { op: "begin" });
        order.snapshot = result.snapshot;
        order.original = result.original;
        order.status = "prepared";
        order.message = productTabCount(result.snapshot);
        delete order.validationError;
      } catch (error) { order.status = "error"; order.message = error.message; }
    }));
    state.phase = "prepared";
    state.message = orders.every(order => !order.selected || order.status === "prepared") ? "All included orders are in Edit Order. Choose your shared edits." :
      "Some orders could not enter Edit Order. Resolve them or uncheck the failed orders before applying changes.";
  }

  async pushBack(state) {
    const startingPhase = state.phase;
    const opensEditors = ["scanned", "complete"].includes(startingPhase);
    const includedBefore = this.selected(state).length;
    if (startingPhase === "complete") {
      state.draft = emptyDraft();
      state.revision++;
      for (const order of this.selected(state)) {
        delete order.original;
        delete order.expected;
        delete order.skipSave;
        delete order.preview;
      }
    }
    if (opensEditors) {
      await this.prepare(state, true);
      if (!this.selected(state).length) {
        state.phase = startingPhase;
        delete state.batchId;
        state.message = "Push Back skipped every selected order. See the order rows for details.";
        return;
      }
    }
    const hasSharedEdits = hasChanges(state.draft);
    state.draft.pushBack = true;
    state.revision++;
    delete state.preview;
    if (hasSharedEdits) {
      await this.validate(state, { ...emptyDraft(), pushBack: true });
      const remaining = this.selected(state).length;
      state.phase = remaining ? "prepared" : "review";
      state.message = (remaining ? "Push Back staged. Select Apply changes to apply it with your pending edits." :
        "Push Back skipped every selected order. See the order rows for details.") + uncheckedMessage(includedBefore - remaining);
      return;
    }
    await this.run(state, "apply", includedBefore);
    if (opensEditors && state.phase === "applied") {
      state.message = "Saving updated Production Dates through CRM…";
      await this.run(state, "save");
      state.message += uncheckedMessage(includedBefore - this.selected(state).length);
    }
  }

  async run(state, action, includedBefore = this.selected(state).length) {
    if (action === "order-all") return runWindowOrderAll(this, state);
    if (action === "refresh") return this.refresh(state);
    if (action === "scan") return this.scan(state);
    if (action === "prepare") return this.prepare(state);
    if (action === "push-back") return this.pushBack(state);
    let orders = this.selected(state);
    if (action === "preview" || action === "apply") {
      await this.validate(state);
      orders = this.selected(state);
      const excluded = includedBefore - orders.length;
      delete state.validationError;
      if (!orders.length) {
        state.phase = "review";
        state.message = "All included orders were unchecked for review. Open the listed orders to resolve their errors.";
        return;
      }
      if (action === "preview") {
        state.phase = "previewed";
        state.message = excluded ? "Orders with validation errors were unchecked. Apply changes to the remaining orders." :
          "Every included order validates. Review the affected orders and tabs, then Apply changes.";
        return;
      }
      if (state.draft.pushBack || state.draft.dates?.due || state.draft.dates?.production) {
        // Record every intent before starting native edits. A production date
        // can trigger a shipping-method check, including when restored after a due date change.
        for (const order of orders) order.status = "applying";
        state.message = "Applying dates and waiting for CRM shipping checks…";
        await this.persist(state);
        const outcomes = await Promise.allSettled(orders.map(order => this.applyOrder(order, state)));
        const recordingFailure = outcomes.find(outcome => outcome.status === "rejected");
        if (recordingFailure) throw recordingFailure.reason;
      } else {
        for (const order of orders) {
          order.status = "applying";
          await this.persist(state);
          await this.applyOrder(order, state);
        }
      }
      this.finishApplying(state, includedBefore - this.selected(state).length);
      return;
    }
    if (action === "recheck") {
      const pending = orders.filter(order => order.status === "apply-pending");
      const outcomes = await Promise.allSettled(pending.map(order => this.applyOrder(order, state, true)));
      const recordingFailure = outcomes.find(outcome => outcome.status === "rejected");
      if (recordingFailure) throw recordingFailure.reason;
      this.finishApplying(state, orders.length - this.selected(state).length);
      return;
    }
    if (action === "save") {
      // Check every page again before the first save, including window membership.
      const checks = await Promise.all(orders.map(order => this.execute(order, state, { op: "check" })));
      if (checks.some(check => check.dateWarning)) {
        checks.forEach((check, i) => {
          if (check.dateWarning) orders[i].message = "Review this order's CRM date or shipping dialog before Save All.";
        });
        state.message = "Review the listed CRM dialogs, then choose Save All again.";
        return;
      }
      // Journal the whole batch before any save, then start every native action
      // without waiting for another order's response. Never replay a lost save.
      for (const order of orders) {
        order.status = order.skipSave ? "canceling" : "saving";
        order.message = order.skipSave ? "Closing the unchanged CRM editor…" : "Saving through CRM's native Save Order…";
      }
      await this.persist(state);
      const outcomes = await Promise.allSettled(orders.map(async order => {
        try {
          if (order.skipSave) {
            await this.closeNativeEditor(order, state, true);
            order.status = "skipped";
            order.message = "Skipped. No changes needed.";
          } else await this.waitForSave(order, state);
        } catch (error) { order.status = "review"; order.message = error.message; }
        await this.persist(state);
      }));
      const recordingFailure = outcomes.find(outcome => outcome.status === "rejected");
      if (recordingFailure) throw recordingFailure.reason;
      state.phase = savePhase(orders);
      const skipped = orders.filter(order => order.status === "skipped").length;
      if (state.phase === "complete") state.message = skipped ? `${orders.length - skipped} saved, ${skipped} skipped.` :
        "All included orders completed native Save Order. No refresh was requested.";
      else if (state.phase === "save-pending") state.message = pendingBatchMessage;
      else state.message = "Some orders need review. Check the affected pages in CRM. No saves were retried and no refreshes were requested.";
      return;
    }
    if (action === "verify") {
      for (const order of orders.filter(order => order.expected && order.status !== "verified")) {
        try { await this.checkSaveStatus(order, state); }
        catch (error) { order.status = "review"; order.message = error.message; }
        await this.persist(state);
      }
      state.phase = savePhase(orders);
      if (state.phase === "complete") state.message = "Current order pages checked. No saves or refreshes were requested.";
      else if (state.phase === "save-pending") state.message = pendingBatchMessage;
      else state.message = "Some orders need review in CRM. Check save status only reads the current pages; it never saves or refreshes them.";
      return;
    }
    if (action === "cancel") {
      for (const order of orders.filter(order => !closedEditorStatuses.includes(order.status) && order.status !== "save-pending")) {
        try {
          const read = await this.inspect(order, state);
          if (read.busy && order.status === "apply-pending") continue;
          if (read.busy) throw Error("CRM is still saving. Wait and review this order.");
          if (read.editMode) {
            order.status = "canceling";
            await this.persist(state);
            await this.closeNativeEditor(order, state);
          }
          order.status = "canceled";
          order.message = "Native editor closed. Previously saved changes are retained.";
        } catch (error) { order.status = "review"; order.message = error.message; }
      }
      const unfinished = orders.filter(order => !closedEditorStatuses.includes(order.status));
      state.phase = unfinished.length ? savePhase(unfinished) : "complete";
      state.message = unfinished.some(order => order.status === "apply-pending") ? pendingApplyMessage :
        state.phase === "save-pending" ? pendingBatchMessage :
        "Unsaved batch edits were canceled where CRM could confirm ownership. Review any remaining order errors.";
    }
  }
}
