(() => {
  "use strict";
  const { customScopes, customPrefix, customKey, customElementKey, readCustomRule, sections, details } = globalThis.CRMOrderSections;
  const builtInLabels = new Set(details.map(detail => detail.label.toLowerCase()));
  const pickableDetails = details.filter(detail => detail.pickSelector);
  const hideAttribute = "data-crm-order-custom-hidden";
  const previewAttribute = "data-crm-order-picker-hidden";
  const activeAttribute = "data-crm-order-picker-active";
  const editButton = '#main-header .save-btn[ng-click="saveOrder();"]:not(.ng-hide, .ng-hide *)';
  const rootSelector = "#view-orders-index";
  const controlSelector = 'a, button, label, input, select, textarea, svg, [role="button"], .btn-file-input';
  const protectedSelector = '.edit-btn, .save-btn, .cancel-btn, [ng-click^="editModeOn("], [ng-click^="editModeOff("], [ng-click^="saveOrder("], .modal, [role="dialog"], [role="alertdialog"], .ngdialog-content';
  const ignoredSelector = 'script, style, iframe, [data-crm-order-menu-control], .crm-order-section-hide, .crm-order-all-control';
  const transientClass = /^(?:ng-|crm-order-|crm-list-|previewPane(?:Active|Selected)$|active$|disabled$|selected$|open$|show$|hide$|hidden$|in$|out$|collapse$|collapsed$)/i;
  const stableName = /^[a-z][a-z-]{1,55}$/i;
  const savedRules = new Map();
  const changedWhileLoading = new Set();
  let rulesLoaded = false;
  let marked = new Set();
  let picker = null;
  let refreshFrame = 0;

  function pickerContext() {
    if (isOrderDocument() && currentOrderId()) {
      const root = document.querySelector(rootSelector);
      return { root, mode: root?.querySelector(editButton) ? "edit" : "view" };
    }
    const table = typeof crmIsOrderListRoute === "function" && crmIsOrderListRoute()
      ? document.getElementById("report-table") : null;
    return { root: table?.closest(".middle-pane") || table?.parentElement, mode: "list" };
  }

  function canPick(root) {
    if (!root?.getClientRects().length) return false;
    const frame = window.frameElement;
    return !frame || Boolean(frame.getClientRects().length);
  }

  function pickerIsCurrent({ root, mode }) {
    return root === picker.root && picker.url === location.href && picker.mode === mode && canPick(root);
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

  function findFields(root, includeDetails, mode) {
    const fields = [];
    if (includeDetails) {
      for (const { key, label, pickSelector } of pickableDetails) {
        for (const node of root.querySelectorAll(pickSelector)) {
          if (!canHideElement(root, node)) continue;
          if (mode === "edit") {
            const selector = `:scope ${pickSelector}`;
            fields.push({ key: customElementKey(selector, "", mode), label,
              value: { scope: "element", selector, fingerprint: "", label, mode }, nodes: [node] });
          } else {
            fields.push({ key, label, value: true, nodes: [node] });
          }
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
          const key = customKey(scope, label, mode);
          const rule = { scope, label, mode };
          if (!readCustomRule(key, rule)) continue;
          const nodes = fieldNodes(region, heading);
          if (nodes?.every(node => canHideElement(root, node))) fields.push({ key, label, value: rule, nodes });
        }
      }
    }
    return fields;
  }

  function canHideElement(root, node) {
    return root.contains(node) && node !== root && !node.closest(ignoredSelector)
      && !node.closest(protectedSelector) && !node.querySelector(protectedSelector);
  }

  function angularAction(node) {
    return (node.getAttribute("ng-click") || "").match(/^([a-z][a-zA-Z.]{1,50})\(/)?.[1] || "";
  }

  function elementClasses(node) {
    return [...node.classList].filter(name => /^[a-z][a-z\d-]{1,55}$/i.test(name) && !transientClass.test(name)).sort();
  }

  function elementLabel(node) {
    const words = name => name.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[^a-z\d]+/gi, " ").trim().toLowerCase();
    const id = stableName.test(node.id) ? node.id : "";
    const name = words(id || angularAction(node) || elementClasses(node)[0] || node.localName) || "element";
    const owner = node.parentElement?.closest("[id]")?.id;
    const context = owner !== "view-orders-index" && stableName.test(owner || "") && !id ? ` in ${words(owner)}` : "";
    return (name[0].toUpperCase() + name.slice(1) + context).slice(0, 120).trim();
  }

  function elementFingerprint(node, mode) {
    // A positional match must still describe the same element. Keep only a
    // digest of the visible label and row heading, never the order text.
    const label = node.getAttribute("aria-label") || node.getAttribute("title") || node.textContent;
    const row = node.closest("tr");
    const rowHeading = row?.querySelector(":scope > th")?.textContent || "";
    const listRowId = mode === "list" ? row?.getAttribute("data-id") || "" : "";
    const text = `${label} ${rowHeading} ${listRowId}`.replace(/\s+/g, " ").trim();
    let hash = 2166136261;
    for (const char of text) hash = Math.imul(hash ^ char.codePointAt(0), 16777619);
    return (hash >>> 0).toString(16).padStart(8, "0");
  }

  function elementRule(root, node, label, mode) {
    const segments = [];
    let anchor = "";
    let positional = false;
    for (let current = node; current !== root; current = current.parentElement) {
      const tag = CSS.escape(current.localName);
      const id = stableName.test(current.id) ? `#${CSS.escape(current.id)}` : "";
      if (id && root.querySelectorAll(id).length === 1) {
        anchor = ` ${tag}${id}`;
        break;
      }
      const action = angularAction(current);
      const classes = elementClasses(current).slice(0, 3).map(name => `.${CSS.escape(name)}`).join("");
      let segment = tag + (action ? `[ng-click^="${action}("]` : classes);
      const siblings = [...current.parentElement.children];
      // Each design pane is a repeated copy of the same order layout.
      if (!current.matches("#order-design-details > .tab-content > .tab-pane")
          && siblings.filter(sibling => sibling.matches(segment)).length > 1) {
        segment += `:nth-of-type(${siblings.filter(sibling => sibling.localName === current.localName).indexOf(current) + 1})`;
        positional = true;
      }
      segments.unshift(segment);
    }
    const selector = ":scope" + anchor + (segments.length ? ` > ${segments.join(" > ")}` : "");
    const fingerprint = positional || (mode === "list" && node.closest("tbody tr")) ? elementFingerprint(node, mode) : "";
    const key = customElementKey(selector, fingerprint, mode);
    const value = { scope: "element", selector, fingerprint, label, mode };
    return readCustomRule(key, value) ? { key, value } : null;
  }

  function refresh() {
    const context = pickerContext();
    if (picker && !pickerIsCurrent(context)) picker.stop();
    const { root, mode } = context;
    const rules = [...savedRules].filter(([, rule]) => (rule.mode || "view") === mode);
    const fields = root && mode !== "list" && (picker || rules.some(([, rule]) => rule.scope !== "element"))
      ? findFields(root, Boolean(picker), mode) : [];
    if (picker) picker.fields = fields;
    const hidden = new Set();
    const previews = new Map();
    function preview({ key, label, nodes }) {
      for (const node of nodes) {
        if (node.matches("br")) continue;
        const existing = previews.get(node);
        if (existing) existing.unhideKeys.push(key);
        else previews.set(node, { label, nodes, unhideKeys: [key] });
      }
    }
    for (const field of fields) {
      if (field.value.scope === "element") continue;
      if (savedRules.has(field.key)) {
        for (const node of field.nodes) hidden.add(node);
        if (picker) preview(field);
      } else if (picker && field.value === true && orderVisibilityValues.get(field.key) === true) {
        preview(field);
      }
    }
    if (root) for (const [key, rule] of rules) {
      if (rule.scope !== "element") continue;
      try {
        for (const node of root.querySelectorAll(rule.selector)) {
          if (!canHideElement(root, node) || (rule.fingerprint && rule.fingerprint !== elementFingerprint(node, mode))) continue;
          hidden.add(node);
          if (picker) preview({ key, label: rule.label, nodes: [node] });
        }
      } catch (_error) { /* An unavailable selector leaves the element visible. */ }
    }
    for (const node of marked) if (!hidden.has(node)) node.removeAttribute(hideAttribute);
    for (const node of hidden) if (node.getAttribute(hideAttribute) !== mode) node.setAttribute(hideAttribute, mode);
    marked = hidden;
    if (!picker) return;
    if (mode !== "list") for (const section of sections) {
      if (!isSectionHidden(orderVisibilityValues.get(section.key))) continue;
      for (const node of orderSectionPanels(section)) {
        if (root.contains(node) && node.hasAttribute("data-crm-order-section-hidden")) {
          preview({ ...section, nodes: [node] });
        }
      }
    }
    for (const node of picker.previews.keys()) if (!previews.has(node)) node.removeAttribute(previewAttribute);
    for (const node of previews.keys()) if (!node.hasAttribute(previewAttribute)) node.setAttribute(previewAttribute, "");
    picker.previews = previews;
  }

  function queueRefresh() {
    if (refreshFrame || (!picker && !savedRules.size && !marked.size)) return;
    refreshFrame = requestAnimationFrame(() => {
      refreshFrame = 0;
      refresh();
    });
  }

  function pointedField(event) {
    if (!(event.target instanceof Element) || !picker.root.contains(event.target) ||
        event.target.closest(`${ignoredSelector}, ${protectedSelector}`)) return null;
    for (let node = event.target; node !== picker.root; node = node.parentElement) {
      const preview = picker.previews.get(node);
      if (preview) return preview;
    }
    const specific = picker.fields.find(({ nodes }) => nodes.some(
      node => !node.matches("br") && node.contains(event.target) && node.getClientRects().length
    ));
    if (specific) return specific;
    const node = event.target.closest(controlSelector) || event.target;
    if (!canHideElement(picker.root, node) || !node.getClientRects().length) return null;
    return { label: elementLabel(node), nodes: [node], target: node };
  }

  function startPicking({ root, mode }) {
    picker = { root, mode, url: location.href, previews: new Map() };
    picker.stop = globalThis.CRMElementPicker.start({
      ariaLabel: mode === "list" ? "CRM list element picker" : "Order element picker",
      hint: "Click to hide an element or restore one marked in red. Press Esc when finished.",
      isCurrent: () => pickerIsCurrent(pickerContext()),
      pointedField,
      preference: field => field.target ? elementRule(root, field.target, field.label, mode) : field,
      onStop: () => {
        document.documentElement.removeAttribute(activeAttribute);
        for (const node of picker.previews.keys()) node.removeAttribute(previewAttribute);
        picker = null;
      }
    });
    document.documentElement.setAttribute(activeAttribute, "");
    refresh();
  }

  chrome.runtime.onMessage.addListener((message, _sender, reply) => {
    if (!["crm-order-picker:probe", "crm-order-picker:set-active"].includes(message?.type)) return false;
    const context = pickerContext();
    const url = location.href;
    if (picker && !pickerIsCurrent(context)) picker.stop();
    const ready = canPick(context.root) && (message.type === "crm-order-picker:probe" || message.url === url);
    if (ready && message.type === "crm-order-picker:set-active") {
      if (message.active === false) picker?.stop();
      if (message.active === true && !picker) startPicking(context);
    }
    reply({ ready, url, active: Boolean(picker) });
    return false;
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    for (const key of Object.keys(changes)) {
      if (!key.startsWith(customPrefix)) continue;
      if (!rulesLoaded) changedWhileLoading.add(key);
      const rule = readCustomRule(key, changes[key].newValue);
      if (rule) savedRules.set(key, rule);
      else savedRules.delete(key);
    }
    queueRefresh();
  });
  chrome.storage.local.get(null).then(values => {
    for (const [key, value] of Object.entries(values)) {
      const rule = readCustomRule(key, value);
      if (!changedWhileLoading.has(key) && rule) savedRules.set(key, rule);
    }
    queueRefresh();
  }).catch(() => {}).finally(() => {
    rulesLoaded = true;
    changedWhileLoading.clear();
  });
  new MutationObserver(queueRefresh).observe(document.documentElement, {
    subtree: true, childList: true, characterData: true, attributes: true,
    attributeFilter: ["class", "id", "data-id", "ng-click", "role", "aria-label", "title",
      "data-crm-order-hidden-details", "data-crm-order-section-hidden"]
  });
  window.addEventListener("hashchange", queueRefresh);
  window.addEventListener("popstate", queueRefresh);
  window.addEventListener("pagehide", () => picker?.stop());
})();
