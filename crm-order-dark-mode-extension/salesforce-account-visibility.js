(() => {
  "use strict";
  const { accountHost, visibilityKey, readRule } = globalThis.CRMSalesforceVisibility;
  const host = location.hostname;
  const lockKey = visibilityKey(host, "lock");
  const sitePrefix = visibilityKey(host, "");
  const accountLayout = "flexipage-record-home-template-desktop2";
  const relatedList = "lst-related-list-single-container";
  const summaryField = "records-highlights-details-item";
  const hiddenAttribute = "data-crm-salesforce-hidden";
  const preferences = new Map();
  const buttons = new Map();
  let marked = new Set();
  let loaded = false;
  let refreshFrame = 0;
  let picker = null;

  function currentLayout() {
    if (!accountHost(location.href)) return null;
    const layouts = [...document.querySelectorAll(accountLayout)].filter(layout =>
      layout.getClientRects().length && !layout.closest('[hidden], [aria-hidden="true"]'));
    return layouts.length === 1 ? layouts[0] : null;
  }

  function findSections(layout) {
    const sections = [];
    for (const list of layout.querySelectorAll(relatedList)) {
      const heading = list.querySelector("h2.slds-card__header-title");
      const link = heading?.querySelector("a.slds-card__header-link");
      const title = link?.querySelector(".slds-truncate") || link;
      const label = title?.textContent.trim().replace(/\s*\([\d,.+\s]+\)$/, "").replace(/\s+/g, " ");
      if (!label) continue;
      const key = visibilityKey(host, "section", label);
      const value = { kind: "section", label };
      if (!readRule(host, key, value)) continue;
      const node = list.parentElement.matches(".listWrapper") ? list.parentElement : list;
      sections.push({ node, heading, key, value });
    }
    return sections;
  }

  function findFields(layout) {
    const fields = new Map();
    for (const node of layout.querySelectorAll(summaryField)) {
      const title = node.querySelector("p.slds-text-title");
      const label = title?.textContent.trim().replace(/\s+/g, " ");
      if (!label) continue;
      const key = visibilityKey(host, "field", label);
      const value = { kind: "field", label };
      if (readRule(host, key, value)) fields.set(node, { key, value, label, nodes: [node] });
    }
    return fields;
  }

  function addHideButton({ heading, key, value }) {
    const button = document.createElement("button");
    button.className = "crm-salesforce-section-hide";
    button.type = "button";
    button.textContent = "×";
    const actionLabel = `Hide ${value.label} on Salesforce Accounts`;
    button.title = actionLabel;
    button.setAttribute("aria-label", actionLabel);
    button.addEventListener("click", async event => {
      event.preventDefault();
      event.stopPropagation();
      if (!currentLayout()?.contains(button) || preferences.get(lockKey) === true) return;
      button.disabled = true;
      try {
        await chrome.storage.local.set({ [key]: { ...value, hiddenAt: Date.now() } });
        button.title = actionLabel;
      } catch (_error) {
        button.title = "Could not save this preference. Click to retry.";
      } finally {
        button.disabled = false;
      }
    });
    heading.append(button);
    buttons.set(heading, { button, key });
  }

  function pickerIsCurrent(layout) {
    return picker.layout === layout && picker.url === location.href;
  }

  function refresh() {
    const layout = currentLayout();
    if (picker && !pickerIsCurrent(layout)) picker.stop();
    const hidden = new Set();
    const controls = new Map();
    if (layout && loaded) {
      const unlocked = preferences.get(lockKey) !== true;
      for (const section of findSections(layout)) {
        if (preferences.get(section.key)) hidden.add(section.node);
        else if (unlocked) controls.set(section.heading, section);
      }
      if (picker || [...preferences.values()].some(value => value?.kind === "field")) {
        const fields = findFields(layout);
        if (picker) picker.fields = fields;
        for (const [node, field] of fields) {
          if (preferences.get(field.key)) hidden.add(node);
        }
      }
    }
    for (const node of marked) if (!hidden.has(node)) node.removeAttribute(hiddenAttribute);
    for (const node of hidden) if (!node.hasAttribute(hiddenAttribute)) node.setAttribute(hiddenAttribute, "");
    marked = hidden;
    for (const [heading, { button, key }] of buttons) {
      if (controls.get(heading)?.key === key && button.parentElement === heading) continue;
      button.remove();
      buttons.delete(heading);
    }
    for (const [heading, section] of controls) {
      if (!buttons.has(heading)) addHideButton(section);
    }
  }

  function queueRefresh() {
    if (refreshFrame || (!picker && !buttons.size && !marked.size && !accountHost(location.href))) return;
    refreshFrame = requestAnimationFrame(() => {
      refreshFrame = 0;
      refresh();
    });
  }

  function startPicking(layout) {
    picker = { layout, url: location.href, fields: findFields(layout) };
    picker.stop = globalThis.CRMElementPicker.start({
      ariaLabel: "Salesforce Account element picker",
      hint: "Click an Account field to hide it. Press Esc when finished.",
      isCurrent: () => pickerIsCurrent(currentLayout()),
      pointedField(event) {
        for (const node of event.composedPath()) {
          const field = picker.fields.get(node);
          if (field && node.getClientRects().length) return field;
        }
        return null;
      },
      preference: field => field,
      onStop: () => { picker = null; }
    });
  }

  chrome.runtime.onMessage.addListener((message, _sender, reply) => {
    if (!["crm-order-picker:probe", "crm-order-picker:set-active"].includes(message?.type)) return false;
    const layout = currentLayout();
    if (picker && !pickerIsCurrent(layout)) picker.stop();
    const url = location.href;
    const ready = Boolean(loaded && layout && (picker || findFields(layout).size))
      && (message.type === "crm-order-picker:probe" || message.url === url);
    if (ready && message.type === "crm-order-picker:set-active") {
      if (message.active === false) picker?.stop();
      if (message.active === true && !picker) startPicking(layout);
    }
    reply({ ready, url, active: Boolean(picker) });
    return false;
  });

  function storePreference(key, value) {
    if (key === lockKey) preferences.set(key, value === true);
    else if (readRule(host, key, value)) preferences.set(key, value);
    else if (!loaded) preferences.set(key, null);
    else preferences.delete(key);
  }

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    const keys = Object.keys(changes).filter(key => key.startsWith(sitePrefix));
    for (const key of keys) storePreference(key, changes[key].newValue);
    if (keys.length) queueRefresh();
  });
  chrome.storage.local.get(null).then(values => {
    for (const [key, value] of Object.entries(values)) {
      if (!preferences.has(key) && (key === lockKey || readRule(host, key, value))) {
        storePreference(key, value);
      }
    }
  }).catch(() => {}).finally(() => {
    loaded = true;
    for (const [key, value] of preferences) if (value === null) preferences.delete(key);
    queueRefresh();
  });
  new MutationObserver(queueRefresh).observe(document.documentElement, {
    subtree: true, childList: true, characterData: true, attributes: true,
    attributeFilter: ["aria-hidden", "class", "hidden", "style"]
  });
  window.navigation?.addEventListener("currententrychange", queueRefresh);
  window.addEventListener("popstate", queueRefresh);
  window.addEventListener("pagehide", () => picker?.stop());
})();
