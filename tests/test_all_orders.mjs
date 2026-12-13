import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { AllOrdersController, EDITOR_PREFIX, editorBounds } from "../crm-order-dark-mode-extension/all-orders.mjs";
import { CRM_ORIGIN, SESSION_PREFIX, emptyDraft, orderIdFromUrl, editorGroups, normalizeDraft } from "../crm-order-dark-mode-extension/all-orders-model.mjs";

function fixture(options = {}) {
  const storage = {};
  const events = [];
  const pages = new Map();
  const windows = new Map([[11, { id: 11, width: 1200, height: 900 }], [22, { id: 22 }]]);
  for (const [id, windowId, orderId] of [[1, 11, "1000001"], [2, 11, "1000002"], [3, 22, "1000003"], [4, 11, "1000001"]]) {
    pages.set(id, { id, windowId, orderId, url: `${CRM_ORIGIN}/order/${orderId}`, status: "complete", index: id, active: id === 1,
      editMode: false, doc: `doc-${id}`, saved: 0, reloads: 0, snapshot: { tabCount: id === 2 ? 3 : 1,
        locations: ["Front", "Front-Left Chest", "Back"], methods: ["HD Digital", "Embroidery"],
        groups: [{ sourceKey: "front", label: "Front", tabs: id === 2 ? [1, 2, 3] : [1], methods: ["HD Digital"] }] } });
  }
  pages.set(5, { id: 5, windowId: 11, url: `${CRM_ORIGIN}/reports/1234567`, index: 5, status: "complete" });
  const api = {
    runtime: { id: "fixture", getURL: path => "chrome-extension://fixture/" + path },
    windows: {
      async get(id) { if (!windows.has(id)) throw Error("Closed window"); return { ...windows.get(id) }; },
      async create(options) {
        const id = 33 + windows.size, tabId = 100 + pages.size;
        const tab = { id: tabId, windowId: id, url: options.url };
        pages.set(tabId, tab); windows.set(id, { ...options, id });
        events.push(["createWindow", options]); return { ...options, id, tabs: [tab] };
      },
      async update(id, options) { Object.assign(windows.get(id), options); events.push(["focusWindow", id]); },
      async remove(id) { windows.delete(id); for (const [tabId, tab] of pages) if (tab.windowId === id) pages.delete(tabId); }
    },
    storage: { session: {
      async get(name) { return structuredClone(name === null ? storage : { [name]: storage[name] }); },
      async set(values) { Object.assign(storage, structuredClone(values)); },
      async remove(name) { delete storage[name]; }
    } },
    tabs: {
      async query(options) { events.push(["query", options]); return [...pages.values()].filter(page => page.windowId === options.windowId).map(page => ({ ...page })); },
      async get(id) { if (!pages.has(id)) throw Error("Closed tab"); return { ...pages.get(id) }; },
      async update(id, values) { Object.assign(pages.get(id), values); return { ...pages.get(id) }; },
      async reload(id) {
        const page = pages.get(id);
        assert.equal(page.editMode, false, "never refresh an unsaved editor");
        page.reloads++; page.doc += "-reload"; events.push(["reload", id]);
        if (page.reloads >= page.recoverOnReload) page.missingFrame = false;
      },
      async remove(ids) {
        for (const id of ids) {
          const page = pages.get(id);
          assert.ok(Object.values(storage).some(state => state.stockReceipts?.some(entry =>
            entry.orderId === page.orderId && entry.state === "confirmed") || state.stock?.orders?.some(order =>
            order.orderId === page.orderId && order.status === "confirmed" && order.alreadyOrdered)), "record confirmation before closing tabs");
          pages.delete(id); events.push(["close", id]);
        }
      }
    },
    scripting: { async executeScript({ target, world, args: [command], func }) {
      assert.equal(world, "MAIN");
      assert.equal(typeof func, "function");
      const page = pages.get(target.tabId);
      if (target.documentIds) assert.deepEqual(target.documentIds, [page.doc]);
      if (func.name === "canRefreshOrderPage") {
        return [{ frameId: 0, documentId: page.doc, result: !page.editMode && !page.unsafeReload && !page.ambiguous }];
      }
      if (func.toString().includes("CRMOrderAllPage")) {
        events.push(["stock-" + command.op, page.id]);
        const skipReason = page.editMode ? "In Edit Order; stock was skipped." : page.stockSkipReason || "";
        const targets = page.stockTargets || Array.from({ length: page.snapshot.tabCount }, (_, i) => ({ id: String(100 + i), tab: i + 1, fingerprint: "stock-" + i }));
        if (command.op === "order") {
          assert.ok(command.targets.every(target => Object.values(storage).some(state => state.stockReceipts?.some(entry =>
            entry.orderId === page.orderId && entry.id === target.id && entry.fingerprint === target.fingerprint && entry.state === "submitted"))), "journal every stock intent before native submission");
          if (page.stockWait) await page.stockWait;
          if (page.stockLostResponse) throw Error("Stock response lost");
          if (skipReason || command.targets.some(expected => !targets.some(target => target.id === expected.id && target.fingerprint === expected.fingerprint))) {
            return [{ frameId: 0, documentId: page.doc, result: { success: false, orderId: page.orderId, notSubmitted: true, message: skipReason || "Stock changed" } }];
          }
          page.stockCalls = (page.stockCalls || 0) + 1;
        }
        const result = { success: true, adapterVersion: 2, orderId: page.orderId, skipReason, targets, confirmed: page.stockConfirmed || [],
          designs: (page.stockDesigns || targets).map(({ id, fingerprint, ordered }) => ({ id, fingerprint, ordered })),
          phase: page.stockFailure ? "review" : "confirmed", entries: command.targets?.map(target => ({ ...target,
            state: page.stockFailure && target.tab === 1 ? "review" : "confirmed", message: page.stockFailure && target.tab === 1 ? page.stockFailureMessage || "No confirmed CRM response." : "CRM confirmed stock ordered." })) };
        const reply = { frameId: page.frameId || 0, documentId: page.doc, result: page.stockAdapterMissing ? null : result };
        return page.ambiguous && target.allFrames ? [reply, { ...reply, frameId: 9 }] : [reply];
      }
      events.push([command.op, page.id]);
      let result;
      if (command.op === "inspect" && !page.missingFrame) result = { success: true, adapterVersion: page.legacy ? 9 : 10, orderId: page.orderId, editMode: page.editMode, pending: false, busy: !!page.savePending, snapshot: page.snapshot };
      if (command.op === "begin") {
        if (page.beginWait) await page.beginWait;
        if (page.failBegin) throw Error("Edit unavailable");
        page.editMode = true; result = { success: true, snapshot: page.snapshot, original: { orderId: page.orderId } };
      }
      if (command.op === "preview") {
        if (page.failPreview) throw Error("Duplicate Front-Left Chest on tabs 2");
        page.previewedDraft = command.draft;
        result = { success: true, summary: { changed: 1, added: 0, removed: 0, tabs: [1], notes: Object.keys(command.draft.notes).filter(kind => command.draft.notes[kind]) } };
      }
      if (command.op === "apply") {
        if (page.failApply) throw Error("CRM rejected the change");
        page.applied = true;
        page.expected = { orderId: page.orderId, notes: command.draft.notes, dates: command.draft.dates };
      }
      if (command.op === "apply" || command.op === "apply-status") {
        result = page.shippingPending ? { success: true, pending: true } : { success: true, expected: page.expected };
      }
      if (command.op === "check") { if (page.changed) throw Error("The order changed after preview"); result = { success: true }; }
      if (command.op === "save") {
        page.saved++;
        if (page.saveWait) await page.saveWait;
        if (page.failSave) throw Error("Save rejected; inspect CRM");
        if (!page.savePending) page.editMode = false;
        if (page.lostResponse) throw Error("Response lost");
        result = { success: true, pending: page.savePending };
      }
      if (command.op === "save-status" || command.op === "verify") {
        if (command.op === "verify" && page.failVerify) throw Error("Saved art notes could not be verified");
        result = { success: true, pending: page.savePending };
      }
      if (command.op === "cancel") { page.editMode = false; if (page.lostCancelResponse) throw Error("Cancel navigated its document"); result = { success: true }; }
      const reply = { frameId: page.frameId || 0, documentId: page.doc, result };
      return page.ambiguous && target.allFrames ? [reply, { ...reply, frameId: 9 }] : [reply];
    } }
  };
  const sender = { id: "fixture", url: api.runtime.getURL("popup.html") };
  const controller = new AllOrdersController(api, { id: () => "batch-fixture", ...options });
  const request = (action, extra = {}, current = controller) => current.handle({ action, windowId: 11, ...extra }, sender);
  const run = async (action, extra = {}, current = controller) => {
    await request(action, extra, current);
    await current.running.get(extra.windowId || 11);
    return request("get", extra.windowId ? { windowId: extra.windowId } : {}, current);
  };
  const draft = async () => {
    const state = await request("get");
    const value = emptyDraft(); value.changes.front = { location: "Front-Left Chest" }; value.notes.sales = "Shared note";
    return request("draft", { revision: state.revision + 1, draft: value });
  };
  const stock = async (extra = {}, current = controller) => {
    if ((await request("get", extra, current)).phase === "idle") await run("scan", extra, current);
    return run("order-all", extra, current);
  };
  return { api, storage, pages, windows, events, controller, sender, request, run, draft, stock };
}

test("only exact CRM order routes, including embedded routes, are eligible", () => {
  for (const path of ["/order/1234567", "/order/1234567/", "/app#/order/1234567", "/app#!/order/1234567?view=x"]) {
    assert.equal(orderIdFromUrl(CRM_ORIGIN + path), "1234567");
  }
  for (const url of [CRM_ORIGIN + "/reports/1234567", CRM_ORIGIN + "/order/12345678", "https://evil.example/order/1234567", CRM_ORIGIN + ".evil.example/order/1234567"]) {
    assert.equal(orderIdFromUrl(url), "");
  }
});

test("Refresh reloads only safe tabs for selected orders in the source window", async () => {
  const f = fixture();
  await f.run("scan");
  await f.request("select", { orderId: "1000002", selected: false });
  await f.draft();
  // Include a late duplicate, but leave a duplicate in another window alone.
  f.pages.set(6, { ...f.pages.get(4), id: 6, doc: "doc-6", unsafeReload: true });
  f.pages.set(7, { ...f.pages.get(4), id: 7, doc: "doc-7", windowId: 22 });
  const state = await f.run("refresh");
  assert.deepEqual(f.events.filter(([event]) => event === "reload"), [["reload", 1], ["reload", 4]]);
  assert.match(state.message, /Refreshed 2 tabs\. 1 refresh needs review/);
  assert.match(state.orders[0].refreshError, /unsaved edits/);
  assert.equal(state.phase, "scanned");
  assert.equal(state.draft.notes.sales, "Shared note");
  assert.deepEqual(state.orders.map(order => order.selected), [true, false]);
  const deselected = await f.request("deselect-errors");
  assert.ok(deselected.orders.every(order => !order.selected));
  assert.match(deselected.orders[0].refreshError, /unsaved edits/);
  await assert.rejects(f.request("refresh"), /Select at least one CRM order/);
});

test("Deselect Errors preserves the remaining native editor and its draft", async () => {
  const f = fixture();
  await f.run("scan");
  f.pages.get(2).failBegin = true;
  await f.run("prepare");
  await f.draft();
  const after = await f.request("deselect-errors");
  assert.deepEqual(after.orders.map(({ selected, status }) => [selected, status]), [[true, "prepared"], [false, "error"]]);
  assert.equal(after.draft.notes.sales, "Shared note");
  assert.equal(f.pages.get(1).editMode, true);
  assert.equal((await f.run("apply")).phase, "applied");
});

test("only the extension popup may issue commands, including read commands", async () => {
  const f = fixture();
  for (const sender of [{}, { ...f.sender, tab: { id: 1 } }, { ...f.sender, url: CRM_ORIGIN + "/order/1000001" }, { ...f.sender, id: "other" }]) {
    await assert.rejects(f.controller.handle({ action: "scan", windowId: 11 }, sender), /only.*popup/);
  }
  assert.equal(f.events.length, 0);
});

test("scan is read-only, window-scoped, and de-duplicates orders", async () => {
  const f = fixture();
  const state = await f.run("scan");
  assert.deepEqual(f.events[0], ["query", { windowId: 11 }]);
  assert.deepEqual(state.orders.map(order => order.orderId), ["1000001", "1000002"]);
  assert.deepEqual(state.orders[0].duplicates, [4]);
  assert.ok(f.events.every(([op]) => ["query", "inspect"].includes(op)));
  assert.equal(editorGroups(state.orders)[0].targets[1].tabs.length, 3);
});

test("one action enters the native editors in parallel and waits for every response", async () => {
  const f = fixture(); await f.run("scan");
  let finish;
  f.pages.get(1).beginWait = new Promise(resolve => { finish = resolve; });
  await f.request("prepare");
  for (let i = 0; i < 20 && !f.events.some(([op, id]) => op === "begin" && id === 2); i++) await new Promise(resolve => setImmediate(resolve));
  assert.ok(f.events.some(([op, id]) => op === "begin" && id === 2));
  assert.equal((await f.request("get")).busy, true);
  finish(); await f.controller.running.get(11);
  assert.ok((await f.request("get")).orders.every(order => order.status === "prepared"));
});

test("Push Back reads current dates before editing and skips a target on its Due Date", async () => {
  const f = fixture();
  f.pages.get(1).snapshot.dates = { production: "2026-12-30", due: "2027-01-04" };
  f.pages.get(2).snapshot.dates = { production: "2026-12-18", due: "2026-12-21" };
  await f.run("scan");
  f.pages.get(1).snapshot.dates.production = "2026-12-31";
  f.pages.get(2).snapshot.dates.due = "2026-12-19";
  f.events.length = 0;

  const state = await f.run("push-back");
  assert.equal(state.phase, "complete");
  assert.deepEqual(state.orders.map(order => order.selected), [true, false]);
  assert.match(state.orders[1].message, /Production Date 2026-12-19 must be before Due Date 2026-12-19/);
  assert.deepEqual(f.pages.get(1).expected.dates, { production: "2027-01-01" });
  assert.equal(f.pages.get(1).saved, 1);
  assert.ok(f.events.every(([op, id]) => op === "inspect" || id === 1));
  assert.ok(f.events.every(([op]) => !["reload", "stock-order"].includes(op)));
});

test("Push Back applies independent calendar dates in Edit Order and waits for Save All", async () => {
  const f = fixture();
  f.pages.get(1).snapshot.dates = { production: "2026-12-18", due: "2026-12-21" };
  f.pages.get(2).snapshot.dates = { production: "2028-02-28", due: "2028-03-01" };
  await f.run("scan");
  await f.run("prepare");

  const state = await f.run("push-back");
  assert.equal(state.phase, "applied");
  assert.deepEqual(state.orders.map(order => order.expected.dates.production), ["2026-12-19", "2028-02-29"]);
  assert.equal(f.events.filter(([op]) => op === "save").length, 0);
  assert.equal((await f.run("save")).phase, "complete");
});

test("Push Back keeps shared drafts pending and uses the current Due Date for exclusions", async () => {
  const f = fixture();
  f.pages.get(1).snapshot.dates = { production: "2026-12-21", due: "2026-12-24" };
  f.pages.get(2).snapshot.dates = { production: "2026-12-21", due: "2026-12-22" };
  await f.run("scan");
  const prepared = await f.run("prepare");
  const draft = emptyDraft();
  draft.dates.due = "2026-12-28";
  draft.notes.sales = "Keep this draft";
  await f.request("draft", { draft, revision: prepared.revision + 1 });

  const state = await f.run("push-back");
  assert.equal(state.phase, "prepared");
  assert.deepEqual(state.draft, { ...draft, pushBack: true });
  assert.equal(state.orders[1].selected, false);
  assert.equal(f.pages.get(1).previewedDraft.notes.sales, "");
  assert.ok(f.events.every(([op]) => !["apply", "save"].includes(op)));
  const restored = new AllOrdersController(f.api);
  assert.equal((await f.run("apply", {}, restored)).phase, "applied");
  assert.deepEqual(f.pages.get(1).expected.dates, { production: "2026-12-22", due: "2026-12-28" });
  assert.equal(f.pages.get(1).expected.notes.sales, "Keep this draft");
  assert.equal(f.pages.get(2).applied, undefined);
});

test("Push Back leaves the scanned list editable when every checked order is skipped", async () => {
  const f = fixture();
  f.pages.get(1).snapshot.dates = { production: "", due: "2026-12-24" };
  f.pages.get(2).snapshot.dates = { production: "2026-12-22", due: "2026-12-22" };
  await f.run("scan");
  const state = await f.run("push-back");
  assert.equal(state.phase, "scanned");
  assert.ok(state.orders.every(order => !order.selected));
  assert.match(state.orders[0].message, /readable Production Date and Due Date/);
  assert.ok(f.events.every(([op]) => ["query", "inspect"].includes(op)));
});

test("Save All keeps native save results without refreshing orders or duplicates", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  await f.run("preview"); await f.run("apply");
  assert.equal(f.events.filter(([op]) => op === "save").length, 0);
  const state = await f.run("save");
  assert.equal(state.phase, "complete");
  assert.ok(state.orders.every(order => order.status === "saved"));
  assert.equal(f.pages.get(4).saved, 0); assert.equal(f.pages.get(4).reloads, 0);
  assert.equal(f.pages.get(3).saved + f.pages.get(3).reloads, 0);
  assert.equal(f.events.filter(([op]) => ["reload", "verify"].includes(op)).length, 0);
});

test("all native saves start before waiting for any order, with every intent recorded first", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  let finish;
  f.pages.get(1).saveWait = new Promise(resolve => { finish = resolve; });
  const execute = f.api.scripting.executeScript;
  f.api.scripting.executeScript = async options => {
    if (options.args[0].op === "save" && options.target.tabId === 1) {
      assert.ok(f.storage[SESSION_PREFIX + 11].orders.every(order => order.status === "saving"));
    }
    return execute(options);
  };
  await f.request("save");
  for (let i = 0; i < 30 && !f.events.some(([op, id]) => op === "save" && id === 2); i++) await new Promise(resolve => setImmediate(resolve));
  assert.ok(f.events.some(([op, id]) => op === "save" && id === 2), "the second order must not wait for the first save response");
  assert.equal((await f.request("get")).busy, true);
  finish(); await f.controller.running.get(11);
  assert.equal((await f.request("get")).phase, "complete");
  assert.ok([...f.pages.values()].every(page => !page.reloads));
});

test("all validation conflicts are unchecked before entering any native apply", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  f.pages.get(1).failPreview = f.pages.get(2).failPreview = true;
  const state = await f.run("apply");
  assert.equal(state.phase, "review");
  assert.ok(state.orders.every(order => !order.selected));
  assert.match(state.orders[1].message, /Duplicate/);
  assert.equal(f.events.filter(([op]) => ["apply", "save"].includes(op)).length, 0);
});

test("a validation conflict is unchecked and the remaining orders apply and save", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  f.pages.get(2).failPreview = true;
  const state = await f.run("apply");
  const before = f.events.length;
  assert.equal(state.phase, "applied");
  assert.equal(state.orders[1].validationError, true);
  assert.equal(state.draft.notes.sales, "Shared note");
  assert.deepEqual(editorGroups(state.orders)[0].targets.map(target => target.orderId), ["1000001"]);
  const restarted = new AllOrdersController(f.api);
  const restored = await f.request("get", {}, restarted);
  assert.equal(restored.orders[1].selected, false);
  assert.deepEqual(restored.draft, state.draft);
  assert.equal((await f.run("save", {}, restarted)).phase, "complete");
  assert.equal(f.pages.get(1).saved, 1);
  assert.equal(f.pages.get(2).applied, undefined);
  assert.equal(f.pages.get(2).saved, 0);
  assert.equal(f.pages.get(2).editMode, true);
  assert.ok(f.events.slice(before).every(([, id]) => id !== 2));
});

test("an apply error leaves that editor open and does not stop the following order", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  f.pages.get(1).failApply = true;
  const state = await f.run("apply");
  assert.equal(state.phase, "applied");
  assert.equal(state.orders[0].selected, false);
  assert.equal(state.orders[0].message, "CRM rejected the change");
  assert.equal((await f.run("save")).phase, "complete");
  assert.equal(f.pages.get(1).editMode, true);
  assert.equal(f.pages.get(1).saved, 0);
  assert.equal(f.pages.get(2).saved, 1);
});

test("an order can be excluded after a failed rescan without losing the editable batch", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  const blocked = await f.run("scan");
  assert.equal(blocked.phase, "review");
  assert.match(blocked.message, /unsaved edits/);
  const state = await f.request("select", { orderId: "1000002", selected: false });
  assert.equal(state.phase, "prepared");
  assert.deepEqual(state.draft, blocked.draft);
  assert.equal((await f.run("apply")).phase, "applied");
  await f.run("cancel");
  assert.equal(f.pages.get(1).editMode, false);
  assert.equal(f.pages.get(2).editMode, true, "Cancel must leave an excluded editor untouched");
});

test("excluding a prepared order invalidates previews and cannot add it back to an active batch", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("preview");
  const state = await f.request("select", { orderId: "1000002", selected: false });
  assert.equal(state.phase, "prepared");
  assert.ok(state.orders.every(order => !order.preview));
  await assert.rejects(f.request("select", { orderId: "1000002", selected: true }), /only be excluded/);
  await f.request("select", { orderId: "1000001", selected: false });
  await assert.rejects(f.request("apply"), /Select at least one/);
  assert.equal(f.events.filter(([op]) => ["apply", "save", "cancel"].includes(op)).length, 0);
});

test("orders cannot be unticked while an action is running", async () => {
  const f = fixture(); await f.run("scan");
  let finish;
  f.pages.get(1).beginWait = new Promise(resolve => { finish = resolve; });
  await f.request("prepare");
  try {
    await assert.rejects(f.request("select", { orderId: "1000002", selected: false }), /Wait for the current/);
    assert.equal((await f.request("get")).orders[1].selected, true);
  } finally { finish(); await f.controller.running.get(11); }
});

test("moved tabs and changed native editors stop saves before the first submission", async () => {
  for (const change of [page => { page.windowId = 22; }, page => { page.changed = true; }]) {
    const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
    change(f.pages.get(2));
    assert.equal((await f.run("save")).phase, "review");
    assert.equal(f.events.filter(([op]) => op === "save").length, 0);
  }
});

test("a pre-save conflict can be excluded without reapplying notes or saving the excluded order", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  f.pages.get(2).changed = true;
  assert.equal((await f.run("save")).phase, "review");
  const state = await f.request("select", { orderId: "1000002", selected: false });
  assert.equal(state.phase, "applied");
  assert.equal((await f.run("save")).phase, "complete");
  assert.equal(f.pages.get(1).saved, 1); assert.equal(f.pages.get(2).saved, 0);
  assert.equal(f.events.filter(([op, id]) => op === "apply" && id === 1).length, 1);
  assert.equal(f.pages.get(2).editMode, true);
});

test("excluding an order cannot resume an interrupted or uncertain save", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  f.storage[SESSION_PREFIX + 11].busy = true;
  const restarted = new AllOrdersController(f.api);
  await f.request("get", {}, restarted);
  const state = await f.request("select", { orderId: "1000002", selected: false }, restarted);
  assert.equal(state.phase, "review");
  await assert.rejects(f.request("save", {}, restarted), /Apply and review/);
  await assert.rejects(f.request("apply", {}, restarted), /Enter Edit Order/);
  assert.equal(f.events.filter(([op]) => op === "save").length, 0);
});

test("a rejected save preserves its editor while other native saves finish without refreshing", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  f.pages.get(2).failSave = true;
  const state = await f.run("save");
  assert.equal(state.orders[0].status, "saved"); assert.equal(state.orders[1].status, "review");
  assert.equal(f.pages.get(2).reloads, 0); assert.equal(f.pages.get(2).editMode, true);
  await f.run("verify");
  assert.equal(f.pages.get(2).saved, 1); assert.equal(f.pages.get(2).reloads, 0);
  assert.ok([...f.pages.values()].every(page => !page.reloads));
});

test("an unconfirmed save stays pending at the deadline and can be verified later without resubmitting", async t => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const f = fixture({ sleep: async ms => { now += ms; } });
  await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  const slow = f.pages.get(1);
  slow.savePending = true;
  const state = await f.run("save");
  assert.equal(now, 120000);
  assert.equal(state.phase, "save-pending");
  assert.equal(state.busy, false);
  assert.deepEqual(state.orders.map(order => order.status), ["save-pending", "saved"]);
  assert.match(state.orders[0].message, /Waiting for CRM/);
  assert.equal((await f.run("verify")).phase, "save-pending");
  await assert.rejects(f.request("save"), /Apply and review/);
  slow.savePending = false;
  slow.editMode = false;
  assert.equal((await f.run("verify")).phase, "complete");
  assert.equal(slow.saved, 1);
  assert.ok(!f.events.some(([op]) => ["cancel", "reload"].includes(op)));
});

test("date edits wait beyond 15 seconds and pending shipping checks can be rechecked without repeating edits", async t => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const f = fixture({ sleep: async ms => {
    now += ms;
    if (now >= 31000) f.pages.get(1).shippingPending = false;
  } });
  await f.run("scan"); await f.run("prepare");
  const draft = emptyDraft();
  draft.dates.production = "2026-12-03";
  draft.notes.sales = "Shared note";
  await f.request("draft", { revision: (await f.request("get")).revision + 1, draft });
  f.pages.get(1).shippingPending = f.pages.get(2).shippingPending = true;

  const state = await f.run("apply");
  assert.equal(now, 120000);
  assert.deepEqual(state.orders.map(order => order.status), ["applied", "apply-pending"]);
  await assert.rejects(f.request("save"), /Apply and review/);
  await assert.rejects(f.request("verify"), /Recheck/);
  const before = f.events.length;
  assert.equal((await f.run("recheck")).orders[1].status, "apply-pending");
  f.pages.get(2).shippingPending = false;
  assert.equal((await f.run("recheck")).phase, "applied");
  assert.deepEqual(f.events.slice(before), [["apply-status", 2], ["apply-status", 2]]);
  assert.deepEqual(f.events.filter(([op]) => op === "apply"), [["apply", 1], ["apply", 2]]);
  assert.equal((await f.run("save")).phase, "complete");
  assert.equal(f.pages.get(1).saved, 1);
  assert.equal(f.pages.get(2).saved, 1);
  assert.ok(!f.events.some(([op]) => ["cancel", "reload"].includes(op)));
});

test("lost save responses recover through read-only verification without adding notes or saving twice", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  f.pages.get(1).lostResponse = true;
  assert.equal((await f.run("save")).phase, "review");
  assert.equal((await f.run("verify")).phase, "complete");
  assert.equal(f.pages.get(1).saved, 1);
  assert.equal(f.events.filter(([op, id]) => op === "apply" && id === 1).length, 1);
});

test("Check save status reads the existing documents without refresh or repeated submission", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  const originalDoc = f.pages.get(1).doc;
  f.api.tabs.reload = async () => { assert.fail("All Orders must not request a tab refresh"); };
  assert.equal((await f.run("save")).phase, "complete");
  assert.equal((await f.run("verify")).phase, "complete");
  assert.equal(f.pages.get(1).doc, originalDoc);
  assert.equal(f.pages.get(1).saved, 1); assert.equal(f.pages.get(2).saved, 1);
});

test("closing/reopening the popup retains literal note drafts and rejects stale revisions", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare");
  const draft = emptyDraft(); draft.notes.production = "Keep trailing space ";
  await f.request("draft", { revision: 20, draft });
  await f.request("draft", { revision: 19, draft: emptyDraft() });
  const restarted = new AllOrdersController(f.api);
  assert.equal((await f.request("get", {}, restarted)).draft.notes.production, draft.notes.production);
  assert.equal(normalizeDraft(draft).notes.production, draft.notes.production);
});

test("an interrupted service worker leaves a review receipt and never resumes mutations", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  const name = SESSION_PREFIX + 11;
  f.storage[name].busy = true; f.storage[name].orders[0].status = "saving";
  f.pages.get(1).editMode = false;
  const restarted = new AllOrdersController(f.api);
  const before = f.events.length;
  const state = await f.request("get", {}, restarted);
  assert.equal(state.phase, "review"); assert.equal(state.busy, false);
  assert.equal(f.events.length, before);
  await f.run("verify", {}, restarted);
  assert.equal(f.pages.get(1).saved, 0);
});

test("an ambiguous frame or sleeping tab is excluded before any native write", async () => {
  const f = fixture(); f.pages.get(1).ambiguous = true; f.pages.get(2).frozen = true;
  const state = await f.run("scan");
  assert.ok(state.orders.every(order => !order.selected && order.status === "error"));
  assert.equal(f.events.filter(([op]) => op === "begin").length, 0);
});

test("scan stops refreshing as soon as the frame returns and leaves an unsafe editor untouched", async () => {
  const f = fixture();
  Object.assign(f.pages.get(1), { missingFrame: true, recoverOnReload: 1 });
  Object.assign(f.pages.get(2), { missingFrame: true, unsafeReload: true });
  const state = await f.run("scan");
  assert.equal(state.orders[0].selected, true);
  assert.equal(state.orders[0].documentId, "doc-1-reload");
  assert.equal(state.orders[1].selected, false);
  assert.match(state.orders[1].message, /Manual review required/);
  assert.deepEqual(f.events.filter(([op]) => op === "reload"), [["reload", 1]]);
});

test("scan retries a missing CRM frame twice before requiring manual review", async t => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const f = fixture({ sleep: async ms => { now += ms; } });
  Object.assign(f.pages.get(1), { missingFrame: true, recoverOnReload: 2 });
  f.pages.get(2).missingFrame = true;
  const state = await f.run("scan");
  assert.deepEqual([f.pages.get(1).reloads, f.pages.get(2).reloads], [2, 2]);
  assert.equal(state.orders[0].selected, true);
  assert.equal(state.orders[0].documentId, "doc-1-reload-reload");
  assert.equal(state.orders[1].selected, false);
  assert.match(state.orders[1].message, /after 2 refresh attempts\. Manual review required/);
  assert.ok(!f.events.some(([op]) => ["begin", "apply", "save"].includes(op)));
});

test("a native editor opened after the first refresh blocks the second refresh", async t => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const f = fixture({ sleep: async ms => { now += ms; } });
  const page = f.pages.get(1);
  page.missingFrame = true;
  const reload = f.api.tabs.reload;
  f.api.tabs.reload = async id => {
    await reload(id);
    page.editMode = true;
  };
  const state = await f.run("scan");
  assert.equal(page.reloads, 1);
  assert.equal(page.editMode, true);
  assert.match(state.orders[0].message, /Check for unsaved edits.*Manual review required/);
});

test("Edit Selected shares an order's refresh limit across its primary and duplicate tabs", async t => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const f = fixture({ sleep: async ms => { now += ms; } });
  await f.run("scan");
  Object.assign(f.pages.get(1), { missingFrame: true, recoverOnReload: 2 });
  Object.assign(f.pages.get(2), { missingFrame: true, recoverOnReload: 1 });
  f.pages.get(4).missingFrame = true;
  const state = await f.run("prepare");
  assert.deepEqual([f.pages.get(1).reloads, f.pages.get(2).reloads, f.pages.get(4).reloads], [2, 1, 0]);
  assert.equal(state.orders[0].status, "error");
  assert.match(state.orders[0].message, /after 2 refresh attempts\. Manual review required/);
  assert.deepEqual(f.events.filter(([op]) => op === "begin"), [["begin", 2]]);
});

test("a CRM page retaining the previous adapter must refresh before any native edit", async () => {
  const f = fixture(); f.pages.get(1).legacy = true;
  const state = await f.run("scan");
  assert.equal(state.orders[0].selected, false);
  assert.match(state.orders[0].message, /Refresh this CRM order page/);
  assert.equal(f.events.filter(([op]) => op === "begin").length, 0);
});

test("duplicate tabs with an open editor block entry instead of overwriting their draft", async () => {
  const f = fixture(); f.pages.get(4).editMode = true;
  await f.run("scan"); const state = await f.run("prepare");
  assert.equal(state.orders[0].status, "error");
  assert.equal(f.pages.get(1).editMode, false);
  assert.match(state.orders[0].message, /duplicate tab/);
});

test("unfinished batches in other windows reserve the same order", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare");
  const page = f.pages.get(3); page.orderId = "1000001"; page.url = CRM_ORIGIN + "/order/1000001";
  await f.run("scan", { windowId: 22 });
  await assert.rejects(f.request("prepare", { windowId: 22 }), /unfinished.*another window/);
});

test("excluded native editors retain their reservation after the included orders finish", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  await f.request("select", { orderId: "1000002", selected: false });
  await f.run("apply"); assert.equal((await f.run("save")).phase, "complete");
  const duplicate = f.pages.get(3); duplicate.orderId = "1000002"; duplicate.url = CRM_ORIGIN + "/order/1000002";
  await f.run("scan", { windowId: 22 });
  await assert.rejects(f.request("prepare", { windowId: 22 }), /unfinished.*another window/);
  assert.match((await f.run("scan")).message, /Order 1000002 has unsaved edits/);
  assert.equal((await f.request("get")).orders[1].selected, false);
  f.pages.get(2).editMode = false; // User resolves the excluded editor in CRM.
  await f.run("scan");
  assert.equal((await f.run("prepare", { windowId: 22 })).phase, "prepared");
});

test("cancel uses only native cancel and protects previously saved work", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  const state = await f.run("cancel");
  assert.equal(state.phase, "complete");
  assert.ok(state.orders.every(order => order.status === "canceled"));
  assert.equal(f.events.filter(([op]) => op === "save").length, 0);
});

test("cancel after a partial save leaves confirmed saved orders untouched", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  f.pages.get(2).failSave = true;
  await f.run("save");
  const state = await f.run("cancel");
  assert.equal(state.orders[0].status, "saved"); assert.equal(state.orders[1].status, "canceled");
  assert.equal(f.events.filter(([op, id]) => op === "cancel" && id === 1).length, 0);
  assert.equal(f.pages.get(1).saved, 1);
});

test("cancel confirms original values even when the native No button navigates and loses its response", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft(); await f.run("apply");
  f.pages.get(1).lostCancelResponse = true;
  const state = await f.run("cancel");
  assert.equal(state.phase, "complete");
  assert.ok(f.events.some(([op]) => op === "verify"));
  assert.equal(f.events.filter(([op, id]) => op === "cancel" && id === 1).length, 1);
  assert.equal(f.events.filter(([op]) => op === "save").length, 0);
});

test("expanded editor uses available monitor space, including monitors with negative coordinates", () => {
  assert.deepEqual(editorBounds({ left: -1920, top: 0, width: 1920, height: 1040 }), { left: -1420, top: 16, width: 920, height: 1008 });
  const small = editorBounds({ width: 600, height: 500 });
  assert.equal(small.width, 568); assert.equal(small.height, 468);
});

test("expanded editor stays bound to the original batch and reuses its existing window", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  f.windows.get(11).incognito = true;
  const create = f.api.windows.create;
  f.api.windows.create = async options => { const result = await create(options); delete result.tabs; return result; };
  await f.request("expand", { screen: { width: 1600, height: 1000 } });
  const binding = Object.entries(f.storage).find(([key]) => key.startsWith(EDITOR_PREFIX))[1];
  const sender = { id: f.sender.id, url: binding.url, tab: { id: binding.tabId, windowId: binding.windowId } };
  const state = await f.controller.handle({ action: "editor-source" }, sender);
  assert.equal(state.windowId, 11); assert.equal(state.draft.notes.sales, "Shared note");
  await f.controller.handle({ action: "apply", windowId: 11 }, sender);
  await f.controller.running.get(11);
  assert.equal(f.pages.get(1).applied, true); assert.equal(f.pages.get(3).applied, undefined);
  await f.request("expand");
  assert.equal(f.events.filter(([op]) => op === "createWindow").length, 1);
  assert.equal(f.events.find(([op]) => op === "createWindow")[1].incognito, true);
  assert.ok(f.events.some(([op]) => op === "focusWindow"));
});

test("unbound expanded pages and tampered source-window IDs cannot issue commands", async () => {
  const f = fixture(); await f.run("scan"); await f.request("expand");
  const binding = Object.entries(f.storage).find(([key]) => key.startsWith(EDITOR_PREFIX))[1];
  const sender = { id: f.sender.id, url: binding.url, tab: { id: binding.tabId } };
  for (const badSender of [{ ...sender, url: binding.url.replace("sourceWindow=11", "sourceWindow=22") },
    { ...sender, tab: { id: 1 } }, { ...sender, id: "other-extension" }, { ...sender, url: f.api.runtime.getURL("popup.html?editor=missing") }]) {
    await assert.rejects(f.controller.handle({ action: "prepare", windowId: 11 }, badSender), /only.*popup/);
  }
  await assert.rejects(f.controller.handle({ action: "prepare", windowId: 22 }, sender), /only.*popup/);
  assert.equal(f.events.filter(([op]) => op === "begin").length, 0);
});

test("the new adapter is CRM-scoped and exposes no page-event or local-app command channel", async () => {
  const base = new URL("../crm-order-dark-mode-extension/", import.meta.url);
  const manifest = JSON.parse(await readFile(new URL("manifest.json", base), "utf8"));
  const adapter = manifest.content_scripts.find(entry => entry.js.includes("all-orders-page.js"));
  assert.deepEqual(adapter.matches, [CRM_ORIGIN + "/*"]);
  assert.equal(adapter.world, "MAIN"); assert.equal(adapter.all_frames, true);
  const sources = await Promise.all(["all-orders-page.js", "all-orders.mjs", "window-order-all.mjs", "order-all.js"].map(name => readFile(new URL(name, base), "utf8")));
  assert.doesNotMatch(sources.join("\n"), /(?:fetch\s*\(|XMLHttpRequest|addEventListener\s*\(\s*["']message|127\.0\.0\.1|startLocalManualOrderProcessing)/);
});

test("Order All Selected orders only the checked order and closes its duplicates", async () => {
  const f = fixture(); await f.run("scan");
  await f.request("select", { orderId: "1000002", selected: false });
  await f.draft();
  const before = await f.request("get");
  const [primary, multi, other, duplicate] = [1, 2, 3, 4].map(id => f.pages.get(id));
  const state = await f.run("order-all");
  assert.equal(state.stock.phase, "complete");
  assert.deepEqual(state.stock.orders.map(order => order.orderId), ["1000001"]);
  assert.equal(primary.stockCalls, 1); assert.equal(multi.stockCalls, undefined);
  assert.equal(other.stockCalls, undefined); assert.equal(duplicate.stockCalls, undefined);
  for (const field of ["phase", "draft", "revision", "message"]) assert.deepEqual(state[field], before[field]);
  assert.deepEqual(f.events.filter(([op]) => op === "close").map(([, id]) => id), [1, 4]);
  assert.ok(f.events.filter(([op]) => op.startsWith("stock-")).every(([, id]) => id === 1 || id === 4));
  assert.equal((await f.run("scan")).stock.orders.length, 0);
  assert.equal(state.stockReceipts.length, 1);
  assert.equal(f.events.filter(([op]) => ["save", "begin", "reload"].includes(op)).length, 0);
});

test("Order All Selected requires a selection and respects automatic apply exclusions", async () => {
  const f = fixture();
  await assert.rejects(f.request("order-all"), /Select at least one/);
  await f.run("scan"); await f.run("prepare"); await f.draft();
  f.pages.get(2).failPreview = true;
  const applied = await f.run("apply");
  assert.equal(applied.orders[1].selected, false);
  const state = await f.run("order-all");
  assert.deepEqual(state.stock.orders.map(order => order.orderId), ["1000001"]);
  assert.equal(state.stock.orders[0].status, "skipped");
  assert.ok(f.events.filter(([op]) => op.startsWith("stock-")).every(([, id]) => id !== 2));
});

test("Push Back starts a fresh edit after Save All and a stock rejection", async () => {
  let id = 0;
  const f = fixture({ id: () => `operation-${++id}` });
  const order = f.pages.get(2);
  order.snapshot.dates = { production: "2026-12-21", due: "2026-12-28" };
  order.stockFailure = true;
  order.stockFailureMessage = "No purchase plan available for products";
  await f.run("scan");
  await f.request("select", { orderId: "1000001", selected: false });
  const prepared = await f.run("prepare");
  const draft = emptyDraft();
  draft.dates.production = "2026-12-22";
  draft.notes.sales = "Save this once";
  await f.request("draft", { draft, revision: prepared.revision + 1 });
  await f.run("apply");
  const firstSave = await f.run("save");
  order.snapshot.dates.production = "2026-12-22";
  const stock = await f.run("order-all");
  assert.equal(stock.phase, "complete");
  assert.equal(stock.stock.phase, "review");
  const operationStart = f.events.length;

  const state = await f.run("push-back");
  assert.equal(state.phase, "complete");
  assert.notEqual(state.batchId, firstSave.batchId);
  assert.deepEqual(state.orders.map(row => row.selected), [false, true]);
  assert.deepEqual(order.expected.dates, { production: "2026-12-23" });
  assert.deepEqual(order.expected.notes, emptyDraft().notes);
  assert.equal(order.stockCalls, 1);
  assert.equal(order.saved, 2);
  assert.deepEqual(state.stockReceipts, stock.stockReceipts);
  assert.ok(f.events.slice(operationStart).every(([, tabId]) => tabId === 2));
});

test("window stock skips primary and duplicate editors while preserving an active editing batch", async () => {
  for (const editingTab of [1, 4]) {
    const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
    f.pages.get(1).editMode = false; f.pages.get(2).editMode = false; f.pages.get(editingTab).editMode = true;
    const before = await f.request("get");
    const state = await f.run("order-all");
    assert.equal(state.stock.orders[0].status, "skipped");
    assert.match(state.stock.orders[0].message, /Edit Order/);
    assert.equal(state.stock.orders[1].status, "confirmed");
    assert.equal(f.pages.get(editingTab).editMode, true);
    assert.deepEqual(state.draft, before.draft); assert.deepEqual(state.orders[0], before.orders[0]);
    assert.equal(state.phase, "prepared");
  }
});

test("window stock starts every ready order before waiting and journals the whole batch first", async () => {
  const f = fixture();
  await f.run("scan"); await f.run("scan", { windowId: 22 });
  const otherReady = f.pages.get(2);
  let finish;
  f.pages.get(1).stockWait = new Promise(resolve => { finish = resolve; });
  await f.request("order-all");
  for (let i = 0; i < 30 && f.pages.has(2); i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(otherReady.stockCalls, 1);
  assert.equal(f.pages.has(2), false, "close the confirmed order while another stock request is still waiting");
  const state = await f.request("get");
  assert.equal(state.busy, true); assert.equal(state.stockReceipts.length, 4);
  await assert.rejects(f.request("order-all"), /Wait for/);
  await assert.rejects(f.request("push-back"), /Wait for/);
  await assert.rejects(f.request("order-all", { windowId: 22 }), /other Chrome window/);
  finish(); await f.controller.running.get(11);
  assert.equal((await f.request("get")).stock.phase, "complete");
});

test("confirmed window stock closes matching late duplicates only in the source window", async () => {
  const f = fixture();
  await f.run("scan");
  await f.request("select", { orderId: "1000002", selected: false });
  const save = f.api.storage.session.set;
  let opened = false;
  f.api.storage.session.set = async values => {
    await save(values);
    if (opened || !values[SESSION_PREFIX + 11]?.stockReceipts?.some(entry => entry.state === "confirmed")) return;
    opened = true;
    const primary = f.pages.get(1);
    f.pages.get(4).windowId = 22;
    f.pages.set(6, { ...primary, id: 6, doc: "late-duplicate", stockCalls: 0 });
  };

  const state = await f.run("order-all");
  assert.deepEqual(f.events.filter(([op]) => op === "close").map(([, id]) => id), [1, 6]);
  assert.equal(f.pages.has(4), true);
  assert.equal(f.pages.has(2), true);
  assert.equal(state.orders[0].selected, false);
  assert.equal(state.orders[0].status, "stock-closed");
  assert.equal(state.stock.orders[0].closed, true);
  assert.deepEqual(f.events.filter(([op]) => op === "stock-order"), [["stock-order", 1]]);
});

test("window receipts protect changed duplicate-tab choices, other windows, and allow newly added quantities", async () => {
  const f = fixture();
  f.api.tabs.remove = async () => { throw Error("Chrome left the tab open"); };
  await f.stock();
  f.pages.get(1).active = false; f.pages.get(4).active = true;
  await f.run("scan");
  assert.ok((await f.run("order-all")).stock.orders.every(order => order.alreadyOrdered && !order.closed));
  assert.equal(f.pages.get(4).stockCalls, undefined);
  const other = f.pages.get(3); other.orderId = "1000001"; other.url = CRM_ORIGIN + "/order/1000001";
  assert.equal((await f.stock({ windowId: 22 })).stock.orders[0].alreadyOrdered, true);
  f.pages.get(4).stockTargets = [{ id: "100", tab: 1, fingerprint: "new-quantity" }];
  f.pages.get(1).stockTargets = structuredClone(f.pages.get(4).stockTargets);
  await f.run("scan");
  const state = await f.stock();
  assert.equal(state.stock.orders[0].status, "confirmed");
  assert.equal(f.pages.get(4).stockCalls, 1);
});

test("window stock honors an earlier per-order purchase recorded in another duplicate tab", async () => {
  const f = fixture();
  const multi = f.pages.get(2);
  f.pages.get(4).stockConfirmed = [{ id: "100", fingerprint: "stock-0" }];
  const state = await f.stock();
  assert.equal(state.stock.orders[0].alreadyOrdered, true);
  assert.equal(f.pages.has(1), false);
  assert.equal(f.pages.has(4), false);
  assert.equal(multi.stockCalls, 1);
  const other = f.pages.get(3); other.orderId = "1000001"; other.url = CRM_ORIGIN + "/order/1000001";
  assert.equal((await f.stock({ windowId: 22 })).stock.orders[0].alreadyOrdered, true);
  assert.equal(other.stockCalls, undefined);
});

test("window stock closes orders with positive stock evidence across every design and duplicate", async () => {
  const f = fixture();
  const ordered = { id: "100", fingerprint: "stock-0", ordered: true };
  for (const id of [1, 4]) Object.assign(f.pages.get(id), { stockDesigns: [ordered], stockTargets: [] });
  Object.assign(f.pages.get(2), { stockDesigns: [ordered, { id: "101", fingerprint: "locked-stock" }], stockTargets: [] });
  const other = f.pages.get(3);
  other.orderId = "1000001";
  other.url = CRM_ORIGIN + "/order/1000001";

  const state = await f.stock();
  assert.equal(state.stock.orders[0].alreadyOrdered, true);
  assert.equal(state.orders[0].selected, false);
  assert.equal(state.stock.orders[1].status, "skipped");
  assert.equal(state.orders[1].selected, true);
  assert.deepEqual(f.events.filter(([op]) => op === "close"), [["close", 1], ["close", 4]]);
  assert.ok(f.pages.has(3));
  assert.deepEqual(state.stockReceipts, []);
  assert.ok(!f.events.some(([op]) => op === "stock-order"));
});

test("an already ordered tab stays open if a duplicate loses stock confirmation before closure", async () => {
  const f = fixture();
  for (const id of [1, 4]) Object.assign(f.pages.get(id), {
    stockDesigns: [{ id: "100", fingerprint: "stock-0", ordered: true }], stockTargets: []
  });
  const save = f.api.storage.session.set;
  f.api.storage.session.set = async values => {
    await save(values);
    if (values[SESSION_PREFIX + 11]?.stock?.orders[0]?.alreadyOrdered) f.pages.get(4).stockDesigns[0].ordered = false;
  };
  const state = await f.stock();
  assert.equal(state.stock.orders[0].closed, false);
  assert.match(state.stock.orders[0].message, /no longer shows all stock as ordered/);
  assert.ok(f.pages.has(1) && f.pages.has(4));
});

test("an uncertain stock receipt keeps the order open even when native stock shows ordered", async () => {
  const f = fixture();
  f.pages.get(1).stockLostResponse = true;
  await f.stock();
  for (const id of [1, 4]) Object.assign(f.pages.get(id), {
    stockDesigns: [{ id: "100", fingerprint: "stock-0", ordered: true }], stockTargets: []
  });
  const state = await f.stock();
  assert.equal(state.stock.orders[0].status, "review");
  assert.equal(state.orders[0].selected, true);
  assert.ok(f.pages.has(1) && f.pages.has(4));
  assert.equal(state.stockReceipts.find(entry => entry.orderId === "1000001").state, "review");
  assert.deepEqual(f.events.filter(([op, id]) => op === "stock-order" && id === 1), [["stock-order", 1]]);
});

test("conflicting duplicate stock and a purchase completed after scanning stop before submission", async () => {
  const f = fixture();
  f.pages.get(4).stockTargets = [{ id: "100", tab: 1, fingerprint: "different-quantity" }];
  assert.match((await f.stock()).stock.orders[0].message, /Stock differs between duplicate tabs/);
  assert.equal(f.pages.get(1).stockCalls, undefined);
  const g = fixture(); const save = g.api.storage.session.set;
  g.api.storage.session.set = async values => {
    await save(values);
    if (values[SESSION_PREFIX + 11]?.stockReceipts?.length) g.pages.get(4).stockConfirmed = [{ id: "100", fingerprint: "stock-0" }];
  };
  const state = await g.stock();
  assert.equal(g.pages.get(1).stockCalls, undefined);
  assert.equal(state.stockReceipts[0].state, "not_sent");
  assert.match(state.stock.orders[0].message, /ordered after the scan/);
});

test("lost window stock responses retain review receipts across reopening and never resubmit", async () => {
  const f = fixture(); f.pages.get(1).stockLostResponse = true;
  const state = await f.stock();
  assert.equal(state.stock.orders[0].status, "review");
  assert.equal(state.stock.orders[1].status, "confirmed");
  const restarted = new AllOrdersController(f.api);
  await f.run("scan", {}, restarted);
  const before = f.events.filter(([op]) => op === "stock-order").length;
  const next = await f.run("order-all", {}, restarted);
  assert.match(next.stock.orders[0].message, /unconfirmed stock request/);
  assert.equal(f.events.filter(([op]) => op === "stock-order").length, before);
});

test("interrupted window stock preserves shared edits and never resumes requests on service-worker restart", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare"); await f.draft();
  const saved = f.storage[SESSION_PREFIX + 11];
  saved.busy = true; saved.operation = "order-all";
  saved.stock = { id: "interrupted", phase: "ordering", orders: [{ orderId: "1000001", status: "submitting" }] };
  saved.stockReceipts = [{ orderId: "1000001", id: "100", fingerprint: "stock-0", state: "submitted" }];
  const before = f.events.length;
  const restarted = new AllOrdersController(f.api);
  const state = await f.request("get", {}, restarted);
  assert.equal(state.busy, false); assert.equal(state.phase, "prepared");
  assert.equal(state.stock.phase, "review"); assert.equal(state.stock.orders[0].status, "review");
  assert.equal(state.draft.notes.sales, "Shared note");
  assert.equal(state.stockReceipts[0].state, "submitted");
  assert.equal(f.events.length, before);
});

test("sleeping, ambiguous, missing-adapter and moved order tabs cannot submit stock", async () => {
  for (const flag of ["frozen", "ambiguous", "stockAdapterMissing"]) {
    const f = fixture(); await f.run("scan"); f.pages.get(1)[flag] = true;
    const multi = f.pages.get(2);
    const state = await f.run("order-all");
    assert.equal(state.stock.orders[0].status, "review", flag);
    assert.equal(f.pages.get(1).stockCalls, undefined);
    assert.equal(multi.stockCalls, 1);
  }
  const f = fixture();
  const save = f.api.storage.session.set;
  f.api.storage.session.set = async values => {
    await save(values);
    if (values[SESSION_PREFIX + 11]?.stockReceipts?.length) f.pages.get(1).windowId = 22;
  };
  const state = await f.stock();
  assert.equal(state.stock.orders[0].status, "review");
  assert.equal(state.stockReceipts[0].state, "not_sent");
  assert.equal(f.pages.get(1).stockCalls, undefined);
});

test("a duplicate entering edit mode after the scan blocks that order before native submission", async () => {
  const f = fixture(); const save = f.api.storage.session.set;
  const multi = f.pages.get(2);
  f.api.storage.session.set = async values => {
    await save(values);
    if (values[SESSION_PREFIX + 11]?.stockReceipts?.length) f.pages.get(4).editMode = true;
  };
  const state = await f.stock();
  assert.equal(state.stock.orders[0].status, "review");
  assert.equal(state.stockReceipts[0].state, "not_sent");
  assert.equal(f.pages.get(1).stockCalls, undefined);
  assert.equal(multi.stockCalls, 1);
});

test("window stock preserves partial confirmations and refuses retries of orders needing review", async () => {
  const f = fixture(); f.pages.get(2).stockFailure = true;
  const primary = f.pages.get(1);
  const state = await f.stock();
  assert.equal(state.stock.orders[1].status, "review");
  assert.deepEqual(state.stock.orders[1].entries.map(entry => entry.state), ["review", "confirmed", "confirmed"]);
  await f.stock();
  assert.equal(primary.stockCalls, 1); assert.equal(f.pages.get(2).stockCalls, 1);
});

test("an explicit no-purchase-plan response permits a later window request and keeps the earlier receipt", async () => {
  const f = fixture();
  const multi = f.pages.get(2);
  multi.stockFailure = true;
  multi.stockFailureMessage = "Failed to auto order stock: No purchase plan available for products";
  await f.stock();
  assert.equal(f.pages.has(2), true);
  multi.stockFailure = false;
  const next = await f.run("order-all");
  assert.equal(multi.stockCalls, 2);
  assert.deepEqual(next.stock.orders[0].targets.map(target => target.tab), [1]);
  assert.equal(next.stockReceipts.filter(entry => entry.orderId === "1000002" && entry.id === "100").length, 2);
  assert.equal(f.pages.has(2), false);
});

test("an unconfirmed design does not block new designs but keeps the order open", async () => {
  const f = fixture();
  const multi = f.pages.get(2);
  multi.stockFailure = true;
  await f.stock();
  multi.stockFailure = false;
  multi.stockTargets = [{ id: "100", tab: 1, fingerprint: "changed-quantity" }, { id: "103", tab: 4, fingerprint: "new-design" }];
  const next = await f.run("order-all");
  assert.deepEqual(next.stock.orders[0].targets.map(target => target.id), ["103"]);
  assert.equal(next.stock.orders[0].status, "review");
  assert.equal(f.pages.has(2), true);
});

test("a confirmed tab that starts editing before closure stays open", async () => {
  const f = fixture(); const save = f.api.storage.session.set;
  f.api.storage.session.set = async values => {
    await save(values);
    if (values[SESSION_PREFIX + 11]?.stockReceipts?.some(entry => entry.orderId === "1000001" && entry.state === "confirmed")) {
      f.pages.get(4).editMode = true;
    }
  };
  const state = await f.stock();
  assert.match(state.stock.orders[0].message, /stayed open/);
  assert.equal(state.stock.orders[0].closed, false);
  assert.equal(state.orders[0].selected, false);
  assert.equal(f.pages.has(1), true);
  assert.equal(f.pages.get(4).editMode, true);
  assert.equal(f.pages.has(2), false);
});

test("window stock cannot bypass unfinished editor ownership or journal-storage failures", async () => {
  const f = fixture(); await f.run("scan"); await f.run("prepare");
  const other = f.pages.get(3); other.orderId = "1000001"; other.url = CRM_ORIGIN + "/order/1000001";
  assert.match((await f.stock({ windowId: 22 })).stock.orders[0].message, /unfinished All Orders editor/);
  assert.equal(other.stockCalls, undefined);
  f.windows.delete(11);
  assert.equal((await f.run("order-all", { windowId: 22 })).stock.orders[0].status, "confirmed", "closed editor windows no longer reserve orders");
  const g = fixture(); const save = g.api.storage.session.set;
  g.api.storage.session.set = async values => {
    if (values[SESSION_PREFIX + 11]?.stockReceipts?.length) throw Error("Storage unavailable");
    await save(values);
  };
  const state = await g.stock();
  assert.equal(state.stock.phase, "review");
  assert.equal(g.events.filter(([op]) => op === "stock-order").length, 0);
});
