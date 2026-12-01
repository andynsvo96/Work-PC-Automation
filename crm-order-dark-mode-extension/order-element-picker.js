(() => {
  "use strict";
  const { customScopes, customPrefix, customKey, readCustomRule, details } = globalThis.CRMOrderSections;
  const builtInLabels = new Set(details.map(detail => detail.label.toLowerCase()));
  const pickableButtons = details.filter(detail => detail.pickSelector);
  const hideAttribute = "data-crm-order-custom-hidden";
  const editButton = '#main-header .save-btn[ng-click="saveOrder();"]:not(.ng-hide, .ng-hide *)';
  const rootSelector = "#view-orders-index";
  const pickerHint = "Point at a supported detail or button in the order notes or design summary. Esc cancels.";
  const savedRules = new Set();
  const changedWhileLoading = new Set();
  let rulesLoaded = false;
  let marked = new Set();
  let picker = null;
  let refreshFrame = 0;

  function orderRoot() {
    return isOrderDocument() && currentOrderId() ? document.querySelector(rootSelector) : null;
  }

  function canPick(root) {
    if (!root?.getClientRects().length || root.querySelector(editButton)) return false;
    const frame = window.frameElement;
    return !frame || Boolean(frame.getClientRects().length);
  }

  function fieldNodes(region, heading) {
    const row = heading.parentElement;
    if (row === region) {
      // CRM puts Design ID and Design Name in a shared column, separated by
      // line breaks. Keep each line's labels, values, and links together.
      const nodes = [heading];
      for (let next = heading.nextSibling; next; next = next.nextSibling) {
        if (next.nodeType === Node.TEXT_NODE && !next.textContent.trim()) continue;
        if (next.nodeType === Node.COMMENT_NODE) continue;
        if (next.nodeType !== Node.ELEMENT_NODE) return null;
        if (next.matches("br")) return [...nodes, next];
        if (!next.matches("a, span, small, medium, em, i, code")) return null;
        nodes.push(next);
      }
      return null;
    }
    // A label starting a dedicated block can carry its inline value and
    // nested markup. Keep neighboring labeled fields and actions independent.
    if (row.localName !== "div" || row.firstElementChild !== heading
        || row.querySelectorAll("b, strong").length !== 1
        || row.querySelector("button, [role='button'], [contenteditable]")) return null;
    return row.nextElementSibling?.matches("br") ? [row, row.nextElementSibling] : [row];
  }

  function findFields(root, includeButtons) {
    const fields = [];
    if (includeButtons) {
      for (const { key, label, pickSelector } of pickableButtons) {
        for (const node of root.querySelectorAll(pickSelector)) {
          fields.push({ key, label, value: true, nodes: [node] });
        }
      }
    }
    for (const [scope, selector] of Object.entries(customScopes)) {
      for (const region of root.querySelectorAll(selector)) {
        for (const heading of region.querySelectorAll("b, strong")) {
          if (heading.closest(".ng-binding, [ng-bind], [ng-bind-html], .printarea")) continue;
          const text = heading.textContent.replace(/\s+/g, " ").trim();
          if (!text.endsWith(":")) continue;
          const label = text.slice(0, -1).trim();
          if (builtInLabels.has(label.toLowerCase())) continue;
          const key = customKey(scope, label);
          const rule = { scope, label };
          if (!readCustomRule(key, rule)) continue;
          const nodes = fieldNodes(region, heading);
          if (nodes) fields.push({ key, label, value: rule, nodes });
        }
      }
    }
    return fields;
  }

  function refresh() {
    const root = orderRoot();
    if (picker && (root !== picker.root || picker.url !== location.href || !canPick(root))) stopPicking();
    const fields = root && (picker || savedRules.size) ? findFields(root, Boolean(picker)) : [];
    if (picker) picker.fields = fields;
    const hidden = new Set();
    for (const field of fields) {
      if (savedRules.has(field.key)) for (const node of field.nodes) hidden.add(node);
    }
    for (const node of marked) if (!hidden.has(node)) node.removeAttribute(hideAttribute);
    for (const node of hidden) if (!marked.has(node)) node.setAttribute(hideAttribute, "");
    marked = hidden;
  }

  function queueRefresh() {
    if (refreshFrame || (!picker && !savedRules.size && !marked.size)) return;
    refreshFrame = requestAnimationFrame(() => {
      refreshFrame = 0;
      refresh();
    });
  }

  function stopPicking() {
    if (!picker) return;
    picker.listeners.abort();
    picker.toolbar.remove();
    picker.outline.remove();
    picker = null;
  }

  function pointedField(event) {
    if (!(event.target instanceof Element)) return null;
    return picker.fields.find(({ nodes }) => nodes.some(
      node => !node.matches("br") && node.contains(event.target) && node.getClientRects().length
    ));
  }

  function highlight(event) {
    const field = pointedField(event);
    picker.outline.hidden = !field;
    const caption = field ? `Click to hide ${field.label}` : pickerHint;
    if (picker.caption.textContent !== caption) picker.caption.textContent = caption;
    if (!field) return;
    const rects = field.nodes.filter(node => !node.matches("br")).flatMap(node => [...node.getClientRects()]);
    const left = Math.min(...rects.map(rect => rect.left));
    const top = Math.min(...rects.map(rect => rect.top));
    const right = Math.max(...rects.map(rect => rect.right));
    const bottom = Math.max(...rects.map(rect => rect.bottom));
    Object.assign(picker.outline.style, {
      left: `${left}px`, top: `${top}px`, width: `${right - left}px`, height: `${bottom - top}px`
    });
  }

  function startPicking(root) {
    stopPicking();
    const listeners = new AbortController();
    const toolbar = document.createElement("div");
    toolbar.className = "crm-order-picker-toolbar";
    const caption = document.createElement("span");
    caption.textContent = pickerHint;
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = "Cancel";
    const outline = document.createElement("div");
    outline.className = "crm-order-picker-outline";
    outline.hidden = true;
    toolbar.append(caption, cancel);
    toolbar.setAttribute("role", "region");
    toolbar.setAttribute("aria-label", "Order element picker");
    document.body.append(toolbar, outline);
    picker = { root, url: location.href, listeners, toolbar, caption, outline, fields: findFields(root, true), saving: false };
    cancel.focus();
    const options = { capture: true, signal: listeners.signal };
    const swallow = event => {
      event.preventDefault();
      event.stopImmediatePropagation();
    };
    for (const type of ["pointerdown", "pointerup", "mousedown", "mouseup", "auxclick", "contextmenu"]) {
      window.addEventListener(type, swallow, options);
    }
    window.addEventListener("pointermove", event => {
      if (!picker.saving) highlight(event);
    }, options);
    window.addEventListener("scroll", () => { picker.outline.hidden = true; }, options);
    window.addEventListener("keydown", event => {
      if (event.key === "Escape") { swallow(event); stopPicking(); }
    }, options);
    window.addEventListener("click", async event => {
      swallow(event);
      if (event.target === cancel || orderRoot() !== root || picker.url !== location.href || !canPick(root)) {
        stopPicking();
        return;
      }
      if (event.button !== 0 || picker.saving) return;
      const field = pointedField(event);
      if (!field) return;
      const current = picker;
      current.saving = true;
      try {
        await chrome.storage.local.set({ [field.key]: field.value });
        if (picker === current) stopPicking();
      } catch (_error) {
        if (picker !== current) return;
        current.caption.textContent = "Could not save the hide rule. Click to retry or press Esc.";
        current.saving = false;
      }
    }, options);
  }

  chrome.runtime.onMessage.addListener((message, _sender, reply) => {
    if (!["crm-order-picker:probe", "crm-order-picker:start"].includes(message?.type)) return false;
    const root = orderRoot();
    const orderId = currentOrderId();
    const ready = canPick(root) && (message.type === "crm-order-picker:probe" || message.orderId === orderId);
    if (ready && message.type === "crm-order-picker:start") startPicking(root);
    reply({ ready, orderId });
    return false;
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    const customChanges = Object.keys(changes).filter(key => key.startsWith(customPrefix));
    if (!customChanges.length) return;
    for (const key of customChanges) {
      if (!rulesLoaded) changedWhileLoading.add(key);
      if (readCustomRule(key, changes[key].newValue)) savedRules.add(key);
      else savedRules.delete(key);
    }
    queueRefresh();
  });
  chrome.storage.local.get(null).then(values => {
    for (const [key, value] of Object.entries(values)) {
      if (!changedWhileLoading.has(key) && readCustomRule(key, value)) savedRules.add(key);
    }
    queueRefresh();
  }).catch(() => {}).finally(() => {
    rulesLoaded = true;
    changedWhileLoading.clear();
  });
  new MutationObserver(queueRefresh).observe(document.documentElement, {
    subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["class"]
  });
  window.addEventListener("hashchange", queueRefresh);
  window.addEventListener("popstate", queueRefresh);
  window.addEventListener("pagehide", stopPicking);
})();
