// MAIN world, CRM only. The popup coordinator invokes execute via chrome.scripting.
// Other order-page controls can read whether All Orders owns the editor.
var CRMAllOrdersPage = (() => {
  "use strict";
  if (window.CRMAllOrdersPage) return window.CRMAllOrdersPage;
  const model = CRMAllTabsModel;
  const kinds = ["sales", "production", "art"];
  const dateFields = { due: "fulfillmentDate", production: "scheduledPrintDate" };
  const dateLabels = { due: "Due Date", production: "Production Date" };
  const dateSelectors = {
    due: 'input[type="date"][ng-model="order.getResource().fulfillmentDate"]',
    production: 'input[ng-model="scheduledPrintDate"]:is([custom-class-datepicker-popup], [datepicker-popup], [uib-datepicker-popup])'
  };
  const quickEditRowSelector = '#order-design-details .tab-pane.active [ng-repeat="(areaIndex, area) in design.printAreas"]';
  const artworkFields = { halftones: "Halftones", flatten: "Flatten" };
  const artworkPanelSelector = ":scope > .panel > .printarea";
  const artworkEditRow = '[ng-show="editMode && !transfersOnly"]';
  const approvalSelector = "#order-notes-art-notes artwork-auto-approval .auto-artwork-approval";
  const statusSelector = '#order-info-panel [orders-status-apply="order"] #status-menu-inputs';
  const salesReviewed = "sales reviewed";
  const dialogSelector = '.modal, [role="dialog"], [role="alertdialog"], .modal-dialog, .modal-content, .ngdialog-content';
  const errorSelector = '.alert-danger, .alert-error, .toast-error, .validation-summary-errors, .field-validation-error, .has-error .help-block';
  const errorText = /^(?:error\b|validation (?:error|failed)\b|(?:unable|failed) to save\b|(?:cannot|could not) save\b|save failed\b)/i;
  const field = kind => "add" + kind[0].toUpperCase() + kind.slice(1) + "Notes";
  const active = values => (values || []).filter(value => value && model.key(value.crudAction) !== "d");
  const serialize = value => JSON.stringify(value, (name, item) => {
    if (name.startsWith("$$")) return undefined;
    if (item && typeof item === "object" && !Array.isArray(item)) {
      return Object.fromEntries(Object.keys(item).filter(key => !key.startsWith("$$")).sort().map(key => [key, item[key]]));
    }
    return item;
  });
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const quickEditsToReview = new Set();
  const statusToReview = new Set();
  let session = null;
  let writing = false;

  function routeId() {
    const route = /^\/app\/?$/.test(location.pathname) ? location.hash.replace(/^#!?\/?/, "/").split("?")[0] : location.pathname;
    return route.match(/^\/order\/(\d{7})\/?$/)?.[1] || "";
  }
  function helper(scope, name) {
    for (let current = scope, hops = 0; current && hops < 12; current = current.$parent, hops++) {
      if (typeof current[name] === "function") return current[name].bind(current);
    }
    return null;
  }
  function context(orderId = routeId()) {
    if (!orderId || routeId() !== orderId || !window.angular?.element || !document.getElementById("order-design-details")) return null;
    for (const element of document.querySelectorAll('#view-orders-index, #order-design-details, [ng-click="saveOrder();"]')) {
      let scope = window.angular.element(element).scope();
      for (let hops = 0; scope && hops < 12; scope = scope.$parent, hops++) {
        if (scope.order?.getResource && typeof scope.saveOrder === "function" && String(scope.order.getResource()?.id) === orderId) {
          const resource = scope.order.getResource();
          if (!Array.isArray(resource.designs) || !active(resource.designs).length) return null;
          let statics = scope;
          while (statics && !statics.STATICS) statics = statics.$parent;
          return { orderId, scope, resource, statics: statics?.STATICS || window.STATICS || {} };
        }
      }
    }
    return null;
  }
  const busy = ctx => Boolean(ctx.scope.saving || ctx.scope.savingOrder || ctx.scope.fileUploading || helper(ctx.scope, "isGettingShippingMethods")?.());
  const visible = node => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== "hidden";
  const enabled = node => !node.matches(':disabled, [disabled], [aria-disabled="true"]');
  const hasDialog = () => [...document.querySelectorAll(dialogSelector)].some(visible);
  function visibleDialogRoots() {
    const dialogs = [...document.querySelectorAll(dialogSelector)].filter(visible);
    return dialogs.filter(dialog => !dialogs.some(other => other !== dialog && other.contains(dialog)));
  }
  function nativeButton(name) {
    const found = [...document.querySelectorAll("button, a, input[type=button], input[type=submit]")]
      .filter(node => visible(node) && new RegExp(`^\\s*${name}\\s*\\(\\s*\\)\\s*;?\\s*$`).test(node.getAttribute("ng-click") || ""));
    if (found.length !== 1 || found[0].disabled || found[0].getAttribute("aria-disabled") === "true") throw Error("CRM's native " + name + " control is unavailable or disabled.");
    return found[0];
  }
  function discardWarning() {
    const roots = visibleDialogRoots();
    if (!roots.length) return null;
    if (roots.length !== 1) throw Error("Multiple CRM dialogs are open. Review them before discarding this order's edits.");
    const dialog = roots[0];
    const message = model.clean((dialog.querySelector(".modal-body") || dialog).textContent);
    if (!/some changes were made to the form,\s*do you want to review and save them\?/i.test(message)) {
      throw Error("An unrelated CRM dialog is open. It was left unchanged for review.");
    }
    const buttons = [...dialog.querySelectorAll('button, a, input[type="button"], input[type="submit"]')].filter(visible);
    const named = name => buttons.filter(button => model.key(button.textContent || button.value) === name);
    const no = named("no"), yes = named("yes");
    if (no.length !== 1 || yes.length !== 1 || no[0].disabled || no[0].hasAttribute("disabled") ||
        no[0].classList.contains("disabled") || no[0].getAttribute("aria-disabled") === "true") {
      throw Error("CRM's discard warning is ambiguous or its No button is disabled. Review this order.");
    }
    return no[0];
  }
  function acknowledgeDateWarning() {
    const dialogs = visibleDialogRoots();
    if (dialogs.length !== 1) return false;
    const dialog = dialogs[0];
    const title = dialog.querySelector(".modal-title") || dialog.querySelector(".modal-header");
    const body = dialog.querySelector(".modal-body");
    if (model.key(title?.textContent).replace(/(?:^×\s*|\s*×$)/g, "") !== "warning" ||
        !/^ground shipping is not available for this date\. choosing another production date will give you these shipping options\b/i.test(model.clean(body?.innerText || body?.textContent))) return false;
    const actions = [...dialog.querySelectorAll('.modal-footer button, .modal-footer input[type="button"]')].filter(visible);
    if (actions.length !== 1 || model.key(actions[0].textContent || actions[0].value) !== "ok" ||
        !enabled(actions[0]) || actions[0].classList.contains("disabled")) return false;
    session.acknowledgedWarnings ||= new WeakSet();
    if (session.acknowledgedWarnings.has(dialog)) return false;
    session.acknowledgedWarnings.add(dialog);
    actions[0].click();
    return true;
  }
  function noteInput(kind) {
    const inputs = [...document.querySelectorAll(`#order-notes-${kind}-notes textarea`)]
      .filter(node => node.getAttribute("ng-model") === `order.getResource().${field(kind)}` && visible(node) && !node.disabled && !node.readOnly);
    if (inputs.length !== 1) throw Error(`CRM's native Add ${kind[0].toUpperCase() + kind.slice(1)} Note input is unavailable. Existing notes cannot be edited here.`);
    return inputs[0];
  }
  function text(value) {
    if (typeof value !== "string") throw Error("The saved note history could not be read.");
    const template = document.createElement("template");
    template.innerHTML = value.replace(/<[^>]*>/g, " ");
    return model.clean(template.content.textContent);
  }
  function histories(resource) {
    return Object.fromEntries(kinds.map(kind => [kind, text(resource[kind + "Notes"] || resource["filtered" + kind[0].toUpperCase() + kind.slice(1) + "Notes"] || "")]));
  }
  function savedNoteFields(resource) {
    return Object.fromEntries(kinds.flatMap(kind => [kind + "Notes", "filtered" + kind[0].toUpperCase() + kind.slice(1) + "Notes"])
      .map(name => [name, resource[name]]));
  }
  const count = (value, fragment) => fragment ? value.split(fragment).length - 1 : 0;
  function assertNoDrafts(ctx) {
    if (kinds.some(kind => String(ctx.resource[field(kind)] || "").trim()) || window.__crmAllTabsHasPendingChanges?.()) {
      throw Error("This order has pending notes or All Tabs edits. Resolve them on the order page first.");
    }
  }
  function angularRun(ctx, fn) {
    let result;
    let failure;
    const run = () => { try { result = fn(); } catch (error) { failure = error; } };
    if (ctx.scope.$root?.$$phase) run(); else ctx.scope.$apply(run);
    if (failure) throw failure;
    return result;
  }
  function calendarDate(value) {
    if (value instanceof Date && Number.isFinite(+value)) {
      return [String(value.getFullYear()).padStart(4, "0"), String(value.getMonth() + 1).padStart(2, "0"),
        String(value.getDate()).padStart(2, "0")].join("-");
    }
    // CRM's date service renders the zero-date sentinel as an empty field.
    if (value === undefined || value === null || value === "" || value === "0000-00-00") return "";
    const date = typeof value === "string" && value.match(/^(\d{4}-\d{2}-\d{2})(?:$|T\d{2}:\d{2})/)?.[1];
    const parsed = date && new Date(date + "T00:00:00Z");
    return parsed && Number.isFinite(+parsed) && parsed.toISOString().slice(0, 10) === date ? date : null;
  }
  function readDates(ctx) {
    return Object.fromEntries(Object.entries(dateFields).map(([kind, name]) => [kind, calendarDate(ctx.resource[name])]));
  }
  function dateInput(kind) {
    const inputs = [...document.querySelectorAll(dateSelectors[kind])].filter(visible);
    if (inputs.length !== 1) return null;
    const [input] = inputs;
    if (input.matches(':disabled, [aria-disabled="true"]') || (kind === "due" && input.readOnly)) return null;
    return input;
  }
  function dateLimit(input, kind, bound) {
    if (!input) return null;
    return calendarDate(kind === "due" ? input.getAttribute(bound) :
      window.angular.element(input).scope()?.$eval(input.getAttribute(bound + "-date")));
  }
  function productionModel(input) {
    const nativeModel = input && window.angular.element(input).data("$ngModelController");
    return typeof nativeModel?.$setViewValue === "function" && typeof nativeModel.$render === "function" ? nativeModel : null;
  }
  function dateEditorPlan(ctx, requested = {}) {
    const original = readDates(ctx);
    const target = { ...original };
    const changes = [];
    const unreadable = kind => Error(`CRM's current ${dateLabels[kind]} could not be read. Review this order.`);
    for (const kind of Object.keys(dateFields).filter(kind => requested[kind])) {
      const date = requested[kind];
      if (calendarDate(date) !== date) throw Error(`Choose a valid ${dateLabels[kind]}.`);
      if (original[kind] === null) throw unreadable(kind);
      if (original[kind] >= date) continue;
      target[kind] = date;
      changes.push(kind);
    }
    if (!changes.length) return { target, changes };
    for (const kind of Object.keys(dateFields)) {
      if (original[kind] === null) throw unreadable(kind);
    }
    if (hasDialog()) throw Error("Review the open CRM dialog before applying dates.");
    const dueChanges = changes.includes("due");
    // CRM clears its production date when the due date changes. If there is
    // a production date to retain, select it again through the native picker.
    const selectProduction = Boolean(target.production);
    if (selectProduction && !target.due) throw Error("Choose a Due Date before selecting a Production Date.");
    if (selectProduction && target.production >= target.due) {
      throw Error(`Order #${ctx.orderId} has Due Date ${target.due}. Move its Due Date after ${target.production} to allow that Production Date.`);
    }
    for (const kind of Object.keys(dateFields)) {
      if (kind === "due" ? !dueChanges : !selectProduction) continue;
      const input = dateInput(kind);
      if (!input) throw Error(`CRM's ${dateLabels[kind]} field is missing, disabled, or ambiguous in Edit Order.`);
      if (kind === "production" && !productionModel(input)) throw Error("CRM's Production Date field is visible, but its calendar binding is unavailable.");
      const min = dateLimit(input, kind, "min");
      const max = kind === "production" && dueChanges ? target.due : dateLimit(input, kind, "max");
      if ((min && target[kind] < min) || (max && target[kind] > max)) {
        if (kind === "production" && !changes.includes("production")) {
          throw Error("CRM clears Production Date when Due Date changes. Choose a valid new Production Date to apply both.");
        }
        throw Error(`${dateLabels[kind]} is outside this order's CRM calendar range.`);
      }
    }
    return { target, changes, selectProduction };
  }
  function verifyDates(ctx, target) {
    const actual = readDates(ctx);
    for (const kind of Object.keys(dateFields)) {
      if (typeof target?.[kind] === "string" && target[kind] !== actual[kind]) {
        throw Error(`${dateLabels[kind]} should be ${target[kind] || "blank"} but CRM shows ${actual[kind] === null ? "an unreadable date" : actual[kind] || "a blank date"}. Review this order.`);
      }
    }
  }
  function applyDates(ctx, plan) {
    if (plan.changes.includes("due")) {
      const input = dateInput("due");
      if (!input) throw Error("CRM's native Due Date control became unavailable.");
      input.value = plan.target.due;
      if (input.value !== plan.target.due || !input.validity.valid) throw Error("CRM's native Due Date control rejected the date.");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
      verifyDates(ctx, { due: plan.target.due });
    }
    if (plan.selectProduction && readDates(ctx).production !== plan.target.production) {
      const nativeModel = productionModel(dateInput("production"));
      if (!nativeModel) throw Error("CRM's Production Date calendar binding became unavailable.");
      const [year, month, day] = plan.target.production.split("-").map(Number);
      const date = new Date(0);
      date.setFullYear(year, month - 1, day);
      date.setHours(0, 0, 0, 0);
      // CRM's datepicker commits a Date to this model, which runs its native
      // parsers and printDateChange even when the calendar is outside the input.
      angularRun(ctx, () => {
        nativeModel.$setViewValue(date);
        nativeModel.$commitViewValue?.();
        nativeModel.$render();
      });
    }
    if (!plan.changes.length || !busy(ctx)) verifyDates(ctx, plan.target);
  }
  function describe(ctx, area) {
    return model.clean(area.description || area.printAreaDescription || area.printArea?.description || area.printAreaTemplate?.description || helper(ctx.scope, "setPrintAreaTemplateDescription")?.(area));
  }
  function method(ctx, area) {
    return model.clean(area.printMethodDescription || area.methodDescription || area.printMethod?.description || area.printMethodTemplate?.description || helper(ctx.scope, "setPrintMethodDescription")?.(area));
  }
  function createModel(ctx) { return model.createSession(ctx.resource, area => describe(ctx, area), area => method(ctx, area)); }
  function applyPrintAreas(ctx, plan) {
    return angularRun(ctx, () => model.apply(plan, { updateAreaTemplate: helper(ctx.scope, "updateAreaTemplate"),
      updateAreaMethod: helper(ctx.scope, "updateAreaMethod"), addPrintArea: helper(ctx.scope, "addPrintArea"),
      removePrintArea: helper(ctx.scope, "removePrintArea"), copy: value => window.angular.copy(value), equals: window.angular.equals }, ctx.resource));
  }
  function snapshot(ctx) {
    const value = createModel(ctx);
    return { tabCount: value.designs.length, groups: value.groups.map(group => ({ sourceKey: group.sourceKey, label: group.label,
      tabs: [...new Set(group.members.map(member => member.record.tab))], methods: [...new Set(group.members.map(member => member.method))] })),
      locations: model.choices(ctx.statics.printAreaTemplates, true).map(value => value.description),
      methods: model.choices(ctx.statics.printMethods).map(value => value.description),
      dates: readDates(ctx), dateMinimums: Object.fromEntries(Object.keys(dateFields).map(kind => [kind, dateLimit(dateInput(kind), kind, "min")])) };
  }
  function hasPendingEdits(ctx) {
    return kinds.some(kind => String(ctx.resource[field(kind)] || "").trim()) || Boolean(window.__crmAllTabsHasPendingChanges?.());
  }
  function inspect(orderId) {
    const ctx = context(orderId);
    if (!ctx) return null;
    return { success: true, adapterVersion: 10, orderId: ctx.orderId, editMode: Boolean(ctx.scope.editMode), busy: busy(ctx),
      pending: hasPendingEdits(ctx), snapshot: snapshot(ctx) };
  }
  async function stable(orderId, predicate, timeout = 15000) {
    const until = Date.now() + timeout;
    let last = null;
    while (Date.now() < until) {
      const ctx = context(orderId);
      if (ctx && predicate(ctx) && ctx.resource === last) return ctx;
      last = ctx && predicate(ctx) ? ctx.resource : null;
      await wait(150);
    }
    throw Error("CRM did not become ready. Check this order's validation messages or dialogs; no action is retried automatically.");
  }
  function saveErrors() {
    const errors = new Map();
    for (const node of document.querySelectorAll(`${errorSelector}, [role="alert"], ${dialogSelector}`)) {
      if (!visible(node)) continue;
      const detail = node.querySelector(".modal-body");
      const message = model.clean(detail?.innerText || node.innerText);
      const title = model.clean(node.querySelector(".modal-title, .modal-header")?.innerText);
      const dangerHeader = node.querySelector(".modal-header:is(.bg-danger, .alert-danger, .text-danger)");
      if (message && (node.matches(errorSelector) || errorText.test(message) || errorText.test(title) ||
          (dangerHeader && visible(dangerHeader)))) errors.set(node, message);
    }
    return errors;
  }
  function checkQuickActionFeedback(before, action) {
    if (hasDialog() || [...saveErrors()].some(([node, message]) => before.get(node) !== message)) {
      throw Error(`CRM showed a dialog or error after ${action}.`);
    }
  }
  function checkSaveErrors() {
    const errors = saveErrors();
    for (const [node, message] of errors) {
      if (session.saveErrorsBefore.get(node) !== message) throw Error(message);
    }
    session.saveErrorsBefore = errors;
  }
  function saveStatus(command) {
    if (routeId() !== command.orderId || session?.batchId !== command.batchId || session.phase !== "saving") {
      throw Error("The original CRM save is no longer available on this page. Use Check save status to review the current order.");
    }
    checkSaveErrors();
    const ctx = context(command.orderId);
    const ready = ctx && !ctx.scope.editMode && !busy(ctx) && !hasDialog();
    if (!ready || session.saveResource !== ctx.resource) {
      session.saveResource = ready ? ctx.resource : null;
      return { success: true, pending: true };
    }
    if (session.changedDates) verify(ctx, session.expected);
    session.phase = "saved";
    delete session.saveErrorsBefore;
    delete session.saveResource;
    return { success: true };
  }
  function owned(command, phase) {
    const ctx = context(command.orderId);
    if (!ctx || !session || session.batchId !== command.batchId || !ctx.scope.editMode || busy(ctx) || ctx.resource !== session.model.resource) {
      throw Error("The order editor changed or is busy. Review this order before continuing.");
    }
    if (phase && session.phase !== phase) throw Error("This order is not ready for that action.");
    if (serialize(ctx.resource) !== session.version) throw Error("The order changed after it was read. Review its native editor before continuing.");
    if (window.__crmAllTabsHasPendingChanges?.()) throw Error("Apply or discard the order page's pending All Tabs edits first.");
    return ctx;
  }
  function planned(ctx, draft) {
    const changes = Object.fromEntries(session.model.groups.map(group => [group.id, draft.changes[group.sourceKey] || {}]));
    const hasAreaEdits = draft.additions.length > 0 || Object.values(changes).some(change => change.location || change.method || change.remove);
    // Existing layouts can have repeated locations, such as two Front areas on a zip hoodie.
    const plan = hasAreaEdits ? model.plan(session.model, changes, draft.additions, ctx.statics, ctx.resource) : null;
    for (const kind of kinds) {
      const note = draft.notes[kind];
      if (!note.trim()) continue;
      const input = noteInput(kind);
      if (input.maxLength >= 0 && note.length > input.maxLength) throw Error(`The ${kind} note exceeds CRM's native length limit.`);
    }
    return plan;
  }
  function summary(plan, draft, dates) {
    return { changed: plan?.edits.length ?? 0, removed: plan?.removes.length ?? 0, added: plan?.creates.length ?? 0,
      tabs: plan?.affectedTabs ?? [], notes: kinds.filter(kind => draft.notes[kind].trim()),
      additions: Object.fromEntries(plan?.additionTargets ?? []),
      dates: dates.changes.map(kind => dateLabels[kind]) };
  }
  function checkpoint(root) {
    const saved = new Map();
    function visit(value) {
      if (!value || typeof value !== "object" || saved.has(value)) return;
      const entries = Object.entries(value);
      saved.set(value, { entries, length: Array.isArray(value) ? value.length : null });
      entries.forEach(([, child]) => visit(child));
    }
    visit(root);
    return () => { for (const [value, savedValue] of saved) {
      for (const name of Object.keys(value)) delete value[name];
      if (savedValue.length !== null) value.length = savedValue.length;
      for (const [name, item] of savedValue.entries) value[name] = item;
    } };
  }
  function protectedArea(area) {
    return Object.fromEntries(Object.entries(area).filter(([name]) => /note|file|upload|artwork|width|height/i.test(name)));
  }
  function expected(ctx, notes, before, dates = readDates(ctx)) {
    return { orderId: ctx.orderId, notes, before, dates, designs: active(ctx.resource.designs).map(design => ({ id: String(design.id),
      items: serialize(design.designItems), areas: active(design.printAreas).map(area => ({ location: describe(ctx, area), method: method(ctx, area),
        protected: serialize(protectedArea(area)) })) })) };
  }
  function finishApply(ctx, target, summary, changedDates) {
    if (serialize(savedNoteFields(ctx.resource)) !== session.savedNotes) throw Error("CRM changed existing notes while adding a draft.");
    session.expected = target;
    session.changedDates = changedDates;
    session.phase = "applied";
    session.version = serialize(ctx.resource);
    delete session.pendingApply;
    return { success: true, expected: target, summary, dateWarning: changedDates && hasDialog() };
  }
  function applyStatus(command) {
    const ctx = context(command.orderId);
    if (!ctx || session?.batchId !== command.batchId || session.phase !== "applying" ||
        !ctx.scope.editMode || ctx.resource !== session.model.resource) {
      throw Error("The original CRM editor is no longer available. Review this order.");
    }
    if (acknowledgeDateWarning() || busy(ctx)) return { success: true, pending: true };
    const { target, designs, summary } = session.pendingApply;
    verifyDates(ctx, target.dates);
    if (serialize(ctx.resource.designs) !== designs ||
        kinds.some(kind => String(ctx.resource[field(kind)] || "") !== (target.notes[kind].trim() ? target.notes[kind] : "")) ||
        window.__crmAllTabsHasPendingChanges?.()) {
      throw Error("Products, print areas, or notes changed while CRM was checking shipping. Review this order.");
    }
    return finishApply(ctx, target, summary, true);
  }
  function verify(ctx, target) {
    if (ctx.scope.editMode || busy(ctx)) throw Error("The order still has an open editor or save in progress. Its page has not been refreshed.");
    const actual = expected(ctx, target.notes, target.before);
    if (serialize(actual.designs) !== serialize(target.designs)) throw Error("Saved print areas, artwork, products, or quantities do not match the applied changes. Review this order.");
    verifyDates(ctx, target.dates);
    const saved = histories(ctx.resource);
    for (const kind of kinds) {
      const before = target.before[kind], after = saved[kind], note = text(target.notes[kind]);
      if ((before && !after.includes(before)) || (note ? count(after, note) !== count(before, note) + 1 : after !== before)) {
        throw Error(`Saved ${kind} notes could not be verified. Review this order; no note was submitted again.`);
      }
    }
    return { success: true, orderId: ctx.orderId };
  }

  function quickEditArea(row) {
    if (!row.isConnected || !row.matches(quickEditRowSelector) || !visible(row)) return null;
    const ctx = context();
    if (!ctx) return null;
    const { design, area } = window.angular.element(row).scope() || {};
    if (!active(ctx.resource.designs).includes(design) || !active(design.printAreas).includes(area)) return null;
    return { ctx, design, area };
  }

  function quickEditTarget(row) {
    const selection = quickEditArea(row);
    if (!selection) return null;
    const location = model.frontLocation(describe(selection.ctx, selection.area));
    return location ? { ...selection, location } : null;
  }

  function artworkValue(value) {
    if (value === 1 || value === "1" || value === true) return true;
    if (value == null || value === "" || value === 0 || value === "0" || value === false) return false;
    return null;
  }

  function artworkInput(panel, area, name, eligible) {
    return [...panel.querySelectorAll(`input[type="checkbox"][ng-model="area.${name}"]`)]
      .find(input => eligible(input) && window.angular.element(input).scope()?.area === area);
  }

  function artworkQuickEditTarget(row) {
    const selection = quickEditArea(row);
    if (!selection || selection.ctx.scope.editMode || selection.ctx.scope.transfersOnly) return null;
    const { area } = selection;
    const panel = [...row.querySelectorAll(artworkPanelSelector)].find(visible);
    if (!panel) return null;
    const values = {};
    let anchor;
    for (const name of Object.keys(artworkFields)) {
      const value = artworkValue(area[name]);
      if (value === null) continue;
      const input = artworkInput(panel, area, name, input =>
        input.closest(artworkEditRow) && !input.closest(`.ng-hide:not(${artworkEditRow}), [hidden]`));
      if (!input) continue;
      const nativeRow = input.closest(artworkEditRow);
      if (!anchor || (anchor.compareDocumentPosition(nativeRow) & Node.DOCUMENT_POSITION_PRECEDING)) {
        anchor = nativeRow;
      }
      values[name] = value;
    }
    return anchor ? { ...selection, anchor, values } : null;
  }

  function applyArtwork(design, area, name, checked) {
    const rows = [...document.querySelectorAll(quickEditRowSelector)].filter(row => {
      const scope = window.angular.element(row).scope();
      return scope?.design === design && scope.area === area && visible(row);
    });
    const panel = rows.length === 1 && [...rows[0].querySelectorAll(artworkPanelSelector)].find(visible);
    const input = panel && artworkInput(panel, area, name, input => visible(input) &&
      !input.matches(':disabled, [aria-disabled="true"]'));
    if (!input || input.checked !== artworkValue(area[name])) {
      throw Error(`CRM's native ${artworkFields[name]} checkbox is unavailable or changed in Edit Order.`);
    }
    if (input.checked !== checked) input.click();
  }

  function verifyArtwork(area, values) {
    for (const [name, checked] of Object.entries(values)) {
      if (artworkValue(area[name]) !== checked) {
        throw Error(`CRM did not confirm ${artworkFields[name]} as ${checked ? "checked" : "unchecked"}.`);
      }
    }
  }

  function artworkApproval() {
    const panels = [...document.querySelectorAll(approvalSelector)].filter(visible);
    if (panels.length !== 1) return null;
    const panel = panels[0];
    const inputs = panel.querySelectorAll('input[type="checkbox"][ng-model$=".artworkAutoApproval"]');
    const labels = [...panel.querySelectorAll(":scope > div > strong[ng-show]")].filter(visible);
    const label = labels.length === 1 && model.clean(labels[0].textContent);
    if (inputs.length !== 1 || (label !== "YES" && label !== "NO")) return null;
    return { input: inputs[0], checked: label === "YES" };
  }

  function verifyArtworkApproval(checked) {
    const approval = artworkApproval();
    if (approval?.checked !== checked) {
      throw Error(`CRM did not confirm Artwork Auto Approved as ${checked ? "YES" : "NO"}.`);
    }
    return approval.input;
  }

  function editAvailable() {
    const buttons = [...document.querySelectorAll('[ng-click="editModeOn();"]')].filter(visible);
    return buttons.length === 1 && enabled(buttons[0]);
  }

  function checkQuickEdit(ctx) {
    if (busy(ctx) || ctx.scope.UIBlocked || window.__crmOrderReorderIsSaving?.() ||
        sessionStorage.getItem(`crm-order-process-active:${ctx.orderId}`) ||
        sessionStorage.getItem(`crm-order-all-request:${ctx.orderId}`)) {
      throw Error("Wait for the active CRM action to finish.");
    }
    if (hasDialog()) throw Error("Review the open CRM dialog before using Quick Edits.");
    if ((ctx.scope.editMode && ctx.resource === session?.model.resource && session.phase !== "saved") ||
        window.__crmAllTabsHasPendingChanges?.()) throw Error("Finish the pending All Orders or All Tabs edits first.");
  }

  function sameEditorItem(items, original) {
    const matches = active(items).filter(item => item === original ||
      (original.id != null && original.id !== "" && String(item.id) === String(original.id)));
    if (matches.length !== 1) throw Error("The selected design or print area could not be identified in CRM.");
    return matches[0];
  }

  async function quickEdit(row, action, checked) {
    if (writing) throw Error("A native order action is already in progress.");
    const approval = action === "artworkApproval";
    const artwork = Object.hasOwn(artworkFields, action);
    const selection = approval ? artworkApprovalTarget() : artwork ? artworkQuickEditTarget(row) : quickEditTarget(row);
    if (!selection || ((approval || artwork) && typeof checked !== "boolean") ||
        (artwork && !Object.hasOwn(selection.values, action))) {
      throw Error("The selected Quick Edit is no longer available.");
    }
    let { ctx, design, area } = selection;
    const { orderId } = ctx;
    if (quickEditsToReview.has(orderId)) throw Error("Review the previous Save Order in CRM and refresh this tab before trying again.");
    checkQuickEdit(ctx);
    writing = true;
    let submitted = false;
    let restore;
    let approvalChanged = false;
    try {
      const planFor = () => model.planQuickEdit(createModel(ctx), design, area, action, ctx.statics);
      let plan = artwork || approval ? null : planFor();
      if (approval && selection.checked === checked) return "Artwork approval is already up to date.";
      if (artwork ? selection.values[action] === checked : plan && !plan.affectedTabs.length) {
        return artwork ? `${artworkFields[action]} is already ${checked ? "checked" : "unchecked"}.` :
          "This preset is already applied to the design.";
      }
      const autoSave = !ctx.scope.editMode;
      const notes = { sales: "", production: "", art: "" };
      const before = histories(ctx.resource);
      const original = autoSave && serialize(expected(ctx, notes, before));
      const artworkTarget = artwork && { ...selection.values, [action]: checked };
      if (autoSave) {
        assertNoDrafts(ctx);
        nativeButton("editModeOn").click();
        ctx = await stable(orderId, value => value.scope.editMode && !busy(value));
        checkQuickEdit(ctx);
        assertNoDrafts(ctx);
        if (serialize(expected(ctx, notes, histories(ctx.resource))) !== original) {
          throw Error("Order details changed while opening Edit Order. Review this order.");
        }
        if (!approval) {
          design = sameEditorItem(ctx.resource.designs, design);
          area = sameEditorItem(design.printAreas, area);
          if (artwork) verifyArtwork(area, selection.values);
          else plan = planFor();
        }
      }
      const originalNotes = serialize(savedNoteFields(ctx.resource));
      restore = checkpoint(ctx.resource);
      if (approval) {
        nativeButton("saveOrder");
        const input = verifyArtworkApproval(selection.checked);
        if (!visible(input) || !enabled(input) || input.checked !== selection.checked) {
          throw Error("CRM's native Artwork Auto Approved checkbox is unavailable in Edit Order.");
        }
        approvalChanged = true;
        input.click();
      } else if (artwork) applyArtwork(design, area, action, checked);
      else applyPrintAreas(ctx, plan);
      const latest = context(orderId);
      if (latest?.resource !== ctx.resource || !latest.scope.editMode) throw Error("The CRM editor changed. Review this order.");
      if (serialize(savedNoteFields(ctx.resource)) !== originalNotes) throw Error("CRM changed existing notes while applying the Quick Edit.");
      if (!autoSave) return "Quick Edit applied. Use Save Order to keep it.";
      checkQuickEdit(latest);
      assertNoDrafts(latest);
      const target = expected(latest, notes, before);
      if (approval || artwork) {
        if (approval) verifyArtworkApproval(checked);
        else verifyArtwork(area, artworkTarget);
        if (serialize(target) !== original) throw Error("Order details changed while applying the artwork option. Review this order.");
      }
      const save = nativeButton("saveOrder");
      const earlierErrors = saveErrors();
      submitted = true;
      save.click();
      const saved = await stable(orderId, value => {
        checkQuickActionFeedback(earlierErrors, "Save Order");
        return !value.scope.editMode && !value.scope.UIBlocked && !busy(value) &&
          (!approval || Boolean(artworkApproval()));
      });
      verify(saved, target);
      if (approval) {
        verifyArtworkApproval(checked);
        return `Artwork Auto Approved saved as ${checked ? "YES" : "NO"}.`;
      }
      if (artwork) {
        const savedDesign = sameEditorItem(saved.resource.designs, design);
        verifyArtwork(sameEditorItem(savedDesign.printAreas, area), artworkTarget);
      }
      return "Quick Edit saved.";
    } catch (error) {
      if (submitted) {
        quickEditsToReview.add(orderId);
        throw Error(`${error.message} Review this order in CRM before trying again.`);
      }
      const latest = context(orderId);
      if (restore && latest?.resource === ctx.resource && latest.scope.editMode && !busy(latest)) {
        const input = approvalChanged && artworkApproval()?.input;
        if (input && visible(input) && enabled(input) && input.checked !== selection.checked) input.click();
        angularRun(latest, restore);
      }
      throw error;
    } finally {
      writing = false;
    }
  }

  function artworkApprovalTarget() {
    const ctx = context();
    if (!ctx || ctx.scope.editMode || !editAvailable()) return null;
    const approval = artworkApproval();
    return approval && enabled(approval.input) ? { ctx, ...approval } : null;
  }

  function statusSaving(menu) {
    const directive = menu?.closest("[orders-status-apply]");
    const scope = directive && window.angular.element(directive).isolateScope?.();
    return Boolean(scope?.orderStatusSaving || scope?.form?.orderStatusSaving);
  }

  function salesReviewedTarget() {
    const ctx = context();
    if (!ctx || ctx.scope.editMode) return null;
    const menus = [...document.querySelectorAll(statusSelector)].filter(visible);
    if (menus.length !== 1) return null;
    const menu = menus[0];
    const toggle = menu.querySelector(":scope > .input-group-btn > button.dropdown-toggle");
    const input = menu.querySelector(':scope > input[ng-model="orderStatusName"]');
    const apply = menu.querySelector('button[ng-click="updateOrderStatus();"]');
    const options = [...menu.querySelectorAll(':scope > .input-group-btn > ul > li > [ng-click="updateOrderStatusName(status.name)"]')]
      .filter(option => model.key(option.textContent) === salesReviewed);
    if (!toggle || !visible(toggle.parentElement) || !input || !apply || options.length !== 1) return null;
    const disabled = busy(ctx) || ctx.scope.UIBlocked || statusSaving(menu) ||
      !enabled(input) || !enabled(toggle) || !enabled(options[0]);
    return { ctx, toggle, input, apply, option: options[0], disabled: Boolean(disabled) };
  }

  const isSalesReviewed = status => model.key(status?.statusName || status?.name) === salesReviewed;

  async function applySalesReviewed(toggle) {
    if (writing) throw Error("A native order action is already in progress.");
    const target = salesReviewedTarget();
    if (!target || target.toggle !== toggle || target.disabled) throw Error("CRM's Sales Reviewed action is unavailable.");
    const { ctx, input, apply, option } = target;
    const { orderId } = ctx;
    if (statusToReview.has(orderId)) throw Error("Review the saved CRM status and refresh this tab before trying again.");
    checkQuickEdit(ctx);
    assertNoDrafts(ctx);
    const before = ctx.resource.orderStatuses;
    if (!Array.isArray(before)) throw Error("CRM's saved order statuses are unavailable.");
    if (isSalesReviewed(before[0])) return "Sales Reviewed is already applied.";
    const previousCount = before.filter(isSalesReviewed).length;
    writing = true;
    let submitted = false;
    try {
      option.click();
      const latest = context(orderId);
      if (latest?.resource !== ctx.resource || latest.scope.editMode || !visible(apply) || !enabled(apply) ||
          !visible(input) || model.key(input.value) !== salesReviewed) throw Error("CRM did not select Sales Reviewed.");
      checkQuickEdit(latest);
      const earlierErrors = saveErrors();
      submitted = true;
      apply.click();
      await stable(orderId, value => {
        checkQuickActionFeedback(earlierErrors, "Apply");
        const statuses = value.resource.orderStatuses;
        return !value.scope.editMode && !value.scope.UIBlocked && !busy(value) && !statusSaving(document.querySelector(statusSelector)) &&
          Array.isArray(statuses) && statuses.filter(isSalesReviewed).length > previousCount;
      });
      return "Sales Reviewed applied.";
    } catch (error) {
      if (!submitted) throw error;
      statusToReview.add(orderId);
      throw Error(`${error.message} Review the saved CRM status before trying again.`);
    } finally {
      writing = false;
    }
  }

  async function execute(command) {
    if (command.op === "inspect") return inspect(command.orderId);
    if (writing) throw Error("A native order action is already in progress.");
    writing = true;
    try {
      if (command.op === "begin") {
        let ctx = context(command.orderId);
        if (!ctx || ctx.scope.editMode || busy(ctx)) throw Error("This order is already editing, busy, or not ready. Resolve it on the order page first.");
        assertNoDrafts(ctx);
        nativeButton("editModeOn").click();
        ctx = await stable(command.orderId, value => value.scope.editMode && !busy(value));
        assertNoDrafts(ctx);
        session = { batchId: command.batchId, model: createModel(ctx), phase: "prepared", version: serialize(ctx.resource),
          before: histories(ctx.resource), savedNotes: serialize(savedNoteFields(ctx.resource)) };
        return { success: true, snapshot: snapshot(ctx), original: expected(ctx, { sales: "", production: "", art: "" }, session.before) };
      }
      if (command.op === "preview" || command.op === "apply") {
        const ctx = owned(command, "prepared");
        const plan = planned(ctx, command.draft);
        const dates = dateEditorPlan(ctx, command.draft.dates);
        const details = summary(plan, command.draft, dates);
        const skipSave = Object.keys(command.draft.dates || {}).length > 0 &&
          !details.dates.length && !details.notes.length && !details.changed && !details.added && !details.removed;
        if (command.op === "preview") return { success: true, summary: details, skipSave };
        if (skipSave) {
          session.phase = "applied";
          session.skipSave = true;
          return { success: true, skipSave };
        }
        const restore = checkpoint(ctx.resource);
        const productionScope = dates.selectProduction ? window.angular.element(dateInput("production")).scope() : null;
        const productionBefore = productionScope?.scheduledPrintDate;
        try {
          if (plan) applyPrintAreas(ctx, plan);
          for (const kind of kinds) {
            const note = command.draft.notes[kind];
            if (!note.trim()) continue;
            const input = noteInput(kind);
            input.value = note;
            input.dispatchEvent(new Event("input", { bubbles: true }));
            input.dispatchEvent(new Event("change", { bubbles: true }));
            if (ctx.resource[field(kind)] !== note) throw Error(`CRM did not accept the new ${kind} note.`);
          }
          applyDates(ctx, dates);
          const target = expected(ctx, command.draft.notes, session.before, dates.target);
          if (dates.changes.length) {
            session.pendingApply = { target, designs: serialize(ctx.resource.designs), summary: details };
            session.version = serialize(ctx.resource);
            session.phase = "applying";
            return { success: true, pending: true };
          }
          return finishApply(ctx, target, details, false);
        } catch (error) {
          if (context(command.orderId)?.resource !== ctx.resource || busy(ctx)) throw error;
          angularRun(ctx, () => {
            restore();
            if (productionScope) productionScope.scheduledPrintDate = productionBefore;
          });
          if (dates.changes.length) {
            for (const kind of Object.keys(dateFields)) {
              const input = dateInput(kind);
              if (input) window.angular.element(input).controller("ngModel")?.$render();
            }
          }
          for (const kind of kinds) { try { noteInput(kind).value = ctx.resource[field(kind)] || ""; } catch (_) {} }
          throw Error(`${error.message} This order's unsaved batch changes were rolled back.`);
        }
      }
      if (command.op === "apply-status") return applyStatus(command);
      if (command.op === "save") {
        owned(command, "applied");
        if (session.skipSave) throw Error("This order has no changes to save.");
        if (session.changedDates && hasDialog()) {
          throw Error("Review the open CRM date or shipping dialog before saving this order.");
        }
        // Mark before clicking: a lost response can never trigger a second save.
        session.phase = "saving";
        // Messages already visible belong to an earlier CRM action.
        session.saveErrorsBefore = saveErrors();
        nativeButton("saveOrder").click();
        return saveStatus(command);
      }
      if (command.op === "save-status") return saveStatus(command);
      if (command.op === "check") {
        owned(command, "applied");
        if (session.changedDates && acknowledgeDateWarning()) owned(command, "applied");
        return { success: true, dateWarning: session.changedDates && hasDialog() };
      }
      if (command.op === "verify") {
        const ctx = context(command.orderId);
        if (!ctx) throw Error("The saved CRM order is not ready.");
        if (command.allowPending) {
          if (session?.batchId === command.batchId && session.phase === "saving") checkSaveErrors();
          if (ctx.scope.editMode || busy(ctx) || hasPendingEdits(ctx) || hasDialog()) return { success: true, pending: true };
        }
        return verify(ctx, command.expected);
      }
      if (command.op === "cancel") {
        owned(command, command.unchangedOnly ? "applied" : undefined);
        if (command.unchangedOnly && !session.skipSave) throw Error("This editor has changes. Review the order before closing it.");
        // Dismiss only CRM's exact discard warning for a batch-owned editor.
        const existing = discardWarning();
        session.phase = "canceling";
        if (existing) { existing.click(); return { success: true }; }
        nativeButton("editModeOff").click();
        const until = Date.now() + 15000;
        while (Date.now() < until) {
          const ctx = context(command.orderId);
          if (ctx && !ctx.scope.editMode && !busy(ctx)) return { success: true };
          owned(command);
          const no = discardWarning();
          if (no) { no.click(); return { success: true }; }
          await wait(100);
        }
        throw Error("CRM did not confirm discarding the edits. Review this order; no save was submitted.");
      }
      throw Error("Unknown All Orders action.");
    } finally { writing = false; }
  }
  return {
    quickEdit,
    applySalesReviewed,
    salesReviewedControl() {
      const target = salesReviewedTarget();
      return target && { toggle: target.toggle, disabled: target.disabled || writing };
    },
    artworkApprovalControl() {
      const target = artworkApprovalTarget();
      if (!target) return null;
      const { ctx, input, checked } = target;
      return { anchor: input.parentElement, checked, disabled: writing || busy(ctx) || ctx.scope.UIBlocked };
    },
    quickEditRowSelector,
    quickEditLocation: row => quickEditTarget(row)?.location,
    artworkQuickEditState(row) {
      const target = artworkQuickEditTarget(row);
      if (!target) return null;
      const { ctx, anchor, values } = target;
      return editAvailable() ? { anchor, values, disabled: busy(ctx) || ctx.scope.UIBlocked } : null;
    },
    artworkFields,
    ownsEditor(orderId) {
      const ctx = context(orderId);
      return Boolean(ctx && (writing ||
        (ctx.scope.editMode && ctx.resource === session?.model.resource && session.phase !== "saved")));
    },
    async execute(command) {
      try { return await execute(command); }
      catch (error) { return { success: false, orderId: command.orderId, message: error.message }; }
    }
  };
})();
