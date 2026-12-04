// Selenium adapter for the same native service and batch receipts as Order All.
// CRMOrderAllBatch is loaded immediately before this script by the worker.
const [action, expectedOrderId, options = {}] = arguments;
return (() => {
  const batch = CRMOrderAllBatch;
  const key = `crm-order-all-native:${expectedOrderId}`;
  const text = value => String(value || '').replace(/\s+/g, ' ').trim();
  const removed = entry => String(entry?.crudAction || '').toLowerCase() === 'd';
  const fail = (message, details) => ({
    ready: false, error: message,
    ...(options.submissionOnly && action === 'start' && !details?.blocked ? { notSubmitted: true, skipped: true } : {}),
    ...details
  });
  const orderFailure = (message, blocked = false) => fail(message, { orderMatched: true, blocked });
  function readReceipt() {
    try {
      const saved = sessionStorage.getItem(key);
      const record = saved ? JSON.parse(saved) : null;
      if (record && !batch.valid(record, expectedOrderId)) return orderFailure('The existing Order All receipt needs manual stock review.', true);
      return { ready: true, record };
    } catch (_) { return orderFailure('The existing Order All receipt cannot be read. Check CRM stock before retrying.', true); }
  }
  function readStatus(receipt) {
    if (!receipt.ready) return receipt;
    return receipt.record && receipt.record.automationId === options.automationId ? receipt
      : fail('The native stock result receipt was lost. Check CRM stock before retrying.');
  }
  // A matching receipt in this tab survives an inventory re-render. Poll it
  // independently of order UI readiness after the requests have started.
  if (options.submissionOnly && action === 'status') return readStatus(readReceipt());

  const root = document.getElementById('view-orders-index');
  if (!root || !window.angular?.element) return fail('The CRM order page is not ready.');
  let scope = angular.element(root).scope();
  for (let hops = 0; scope && hops < 12; scope = scope.$parent, hops++) {
    if (String(scope.order?.getResource?.()?.id) === String(expectedOrderId) && typeof scope.saveOrder === 'function') break;
  }
  if (!scope || String(scope.order?.getResource?.()?.id) !== String(expectedOrderId) || typeof scope.saveOrder !== 'function') return fail('The expected CRM order is not loaded.');
  if (scope.editMode || scope.transfersOnly || scope.savingOrder) return options.submissionOnly && action === 'inspect'
    ? { ready: true, designs: [], skipReason: scope.transfersOnly ? 'Transfers-only order; stock was skipped.' : 'Order is editing or saving; stock was skipped.' }
    : orderFailure('CRM must finish editing or saving before ordering stock.');
  const resource = scope.order.getResource();
  const details = document.getElementById('order-design-details');
  if (!details || !Array.isArray(resource.designs)) return orderFailure('CRM design inventory is not ready.');

  const receipt = readReceipt();
  if (action === 'status') return readStatus(receipt);
  if (!receipt.ready) return receipt;
  const prior = receipt.record;
  if (action !== 'verify' && (sessionStorage.getItem(`crm-order-process-active:${expectedOrderId}`) ||
      sessionStorage.getItem(`crm-order-all-request:${expectedOrderId}`) ||
      prior?.entries.some(entry => ['prepared', 'submitted'].includes(entry.state) ||
        (entry.state === 'review' && !entry.failureConfirmed)))) {
    return orderFailure('An earlier stock request is pending or uncertain. Check its results before ordering again.', true);
  }

  // Inactive tab panes are intentionally included. Hidden native controls and
  // hidden provider rows inside those panes retain their normal exclusions.
  function hidden(button) {
    for (let node = button; node && node !== details; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (node.hidden || node.classList.contains('ng-hide') || style.visibility === 'hidden' ||
          style.visibility === 'collapse' || (style.display === 'none' && !node.classList.contains('tab-pane'))) return true;
    }
    return false;
  }
  function savedStock(node) {
    return [...node.querySelectorAll('tr,[role="row"],.row')].some(row => {
      if (row.closest('.modal,[role="dialog"]') || hidden(row)) return false;
      const value = text([...row.children].map(cell => cell.textContent).join(' ') || row.textContent);
      return /^(sanmar(?:\s*\(bulk\))?|s\s*&\s*s(?:\s+activewear)?|s\s+and\s+s(?:\s+activewear)?|ssactivewear|local\s+inventory)\s*:?\s+[a-z0-9][a-z0-9._/-]{1,89}(?:\s|$)/i.test(value) &&
        /\b\d{1,2}\/\d{1,2}\/\d{2,4}\b/.test(value) &&
        /vendor\s+order\s*#/i.test(node.textContent) && /order\s+date/i.test(node.textContent);
    });
  }
  const designs = resource.designs.filter(design => design && !removed(design));
  if (options.submissionOnly && action === 'inspect' && resource.designs.every(removed)) {
    return { ready: true, designs: [], skipReason: 'Order has no active designs; stock was skipped.' };
  }
  if (!designs.length || designs.some(design => !/^\d+$/.test(String(design.id))) ||
      new Set(designs.map(design => String(design.id))).size !== designs.length) return orderFailure('CRM stock tab IDs are missing or ambiguous.');
  const inventoryOwners = [...details.querySelectorAll('[order-inventory]')].map(node => {
    try {
      let owner = angular.element(node).isolateScope?.();
      if (!owner) {
        let candidate = angular.element(node.querySelector('button[ng-click="orderGoods(provider);"]') || node).scope();
        for (let hops = 0; candidate && hops < 12; candidate = candidate.$parent, hops++) {
          if (Object.hasOwn(candidate, 'orderGoods') && typeof candidate.orderGoods === 'function') { owner = candidate; break; }
        }
      }
      return { node, owner };
    } catch (_) { return {}; }
  });
  const targets = new Map();
  const states = designs.map((design, index) => {
    const state = { id: String(design.id), tab: index + 1, fingerprint: batch.fingerprint(design), eligible: false, stockRecorded: false, kind: 'unavailable' };
    if (options.submissionOnly && Array.isArray(design.designItems) && design.designItems.every(removed)) {
      state.kind = 'empty';
      return state;
    }
    const owners = inventoryOwners.filter(({ owner }) => owner?.design?.() === design && owner.order?.()?.getResource?.() === resource);
    if (owners.length !== 1) { state.kind = 'initializing'; return state; }
    const { node, owner } = owners[0];
    if (!Array.isArray(owner.providers) || (!owner.providers.length && Number(owner.itemCount) > 0) ||
        typeof owner.isOrderingLocked !== 'function' || typeof owner.orderGoods !== 'function') {
      state.kind = 'initializing'; return state;
    }
    const automatic = owner.providers.filter(provider => provider.id === null);
    state.stockRecorded = automatic.some(provider => provider.goodsPreviouslyOrdered || provider.stockOrdered || provider.allStockOrdered) ||
      ((!options.submissionOnly || options.verifySavedStock) && savedStock(node));
    state.kind = state.stockRecorded ? 'ordered' : automatic.length ? 'unavailable' : 'manual';
    if (owner.placingOrder) { state.kind = 'busy'; return state; }
    for (const button of node.querySelectorAll('button[ng-click="orderGoods(provider);"]')) {
      const row = button.closest('tr[ng-repeat="provider in providers"]');
      const label = row?.querySelector(':scope > th') || row?.querySelector(':scope > td');
      if (!/sanmar\s*\/\s*s\s*&\s*s\s+activewear/i.test(label?.textContent || '')) continue;
      const provider = angular.element(button).scope()?.provider;
      if (!provider || !owner.providers.includes(provider) || provider.id !== null || hidden(button) ||
          provider.goodsPreviouslyOrdered || provider.stockOrdered || owner.pullStock ||
          (provider.allStockOrdered && !provider.forceDisplay) || !(Number(owner.itemCount) > 0)) continue;
      if (button.disabled || button.getAttribute('aria-disabled') === 'true' || owner.isOrderingLocked(provider)) {
        state.kind = 'locked'; continue;
      }
      state.kind = 'eligible';
      state.eligible = true;
      targets.set(state.id, { ...state, design, owner });
    }
    return state;
  });
  const initializingTabs = states.filter(state => state.kind === 'initializing').map(state => state.tab);
  if (initializingTabs.length && !(options.submissionOnly && options.allowIncomplete)) {
    return orderFailure(`CRM design inventory is not ready on stock tab(s) ${initializingTabs.join(', ')}.`);
  }
  const history = [...(prior?.history || []), ...(prior?.entries || []).filter(entry => entry.state === 'confirmed')]
    .map(({ id, fingerprint }) => ({ id, fingerprint }));
  if (action === 'inspect' || action === 'verify') {
    const activeDesignId = String(resource.designs[scope.activeDesignIndex]?.id ?? '');
    return { ready: true, designs: states, history, activeDesignId };
  }
  if (action !== 'start') return fail('Unknown native stock action.');

  // Revalidate all IDs and quantities immediately before the first request.
  const selected = options.entries?.map(entry => targets.get(entry.id));
  if (!selected?.length || selected.some((target, index) => !target || target.fingerprint !== options.entries[index].fingerprint) ||
      JSON.stringify(states.map(({ id, fingerprint }) => [id, fingerprint])) !== JSON.stringify(options.designs.map(({ id, fingerprint }) => [id, fingerprint]))) {
    return { ...fail('CRM stock changed before submission. Recheck the order.'), notSubmitted: true };
  }
  let service;
  try {
    service = (angular.element(root).injector?.() || angular.element(document.body).injector?.())?.get('orders/inventory/InventorySrv');
    if (typeof service?.orderGoodsSupplynet !== 'function') throw new Error();
  } catch (_) { return fail('CRM native Order Goods service is not ready.', { notSubmitted: true, skipped: false }); }
  const record = batch.create(String(expectedOrderId), selected, options.previous);
  record.automationId = options.automationId;
  if (options.submissionOnly) record.submissionOnly = true;
  function inAngular(owner, fn) {
    let result;
    const run = () => { result = fn(); };
    if (owner.$root?.$$phase) run();
    else owner.$apply(run);
    return result;
  }
  batch.run(record, selected, {
    timeoutMs: options.timeoutMs,
    save: value => sessionStorage.setItem(key, JSON.stringify(value)),
    changed() {},
    submit(target) {
      const entry = record.entries.find(entry => entry.id === target.id);
      let request;
      try {
        request = inAngular(target.owner, () => {
          target.owner.placingOrder = true;
          return service.orderGoodsSupplynet(target.design.id);
        });
      } catch (error) {
        if (options.submissionOnly) entry.dispatchFailed = true;
        throw error;
      }
      return Promise.resolve(request).then(response => {
        entry.failureConfirmed = response?.succeeded === false && !response.supplier;
        // Ordering-only runs retain submission receipts without reading supplier
        // error messages, CRM dialogs, notes, or post-purchase stock records.
        return options.submissionOnly ? { succeeded: response?.succeeded, supplier: response?.supplier } : response;
      });
    },
    finished(target, entry) {
      if (entry.state !== 'confirmed') inAngular(target.owner, () => { target.owner.placingOrder = false; });
    }
  }).catch(() => {
    record.phase = 'review';
    record.message = 'Could not save the native stock receipt. Check CRM stock before retrying.';
    try { sessionStorage.setItem(key, JSON.stringify(record)); } catch (_) { /* The durable worker reservation still blocks resubmission. */ }
  });
  return { ready: true, record };
})();
