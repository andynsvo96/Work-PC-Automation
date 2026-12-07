(() => {
  "use strict";
  const { accountHost, visibilityKey, readRule } = globalThis.CRMSalesforceVisibility;
  const host = location.hostname;
  const lockKey = visibilityKey(host, "lock");
  const sitePrefix = visibilityKey(host, "");
  const accountLayout = "flexipage-record-home-template-desktop2";
  const relatedList = "lst-related-list-single-container";
  const summaryField = "records-highlights-details-item";
  const sidebarComponent = 'flexipage-component2[slot="sidebar"]';
  const accountActions = [
    ['[data-target-selection-name="sfdc:StandardButton.Account.Follow"]', "Follow"],
    ['li[data-target-selection-name="sfdc:QuickAction.Account.Flynet_Create_Quote"]', "Flynet Create Quote"],
    ['li[data-target-selection-name="sfdc:QuickAction.Account.Sync_Account_From_CRM2"]', "Sync Account From CRM2"],
    ['li[data-target-selection-name="sfdc:QuickAction.FeedItem.ContentNote"]', "New Note"],
    ["runtime_platform_actions-actions-ribbon li.overflow", "More Account Actions"]
  ];
  const activityControls = [
    ['lightning-button-group[data-target-selection-name="LogACallTab"]', "Log a Call"],
    ['lightning-button-group[data-target-selection-name="NewTaskTab"]', "New Task"],
    ['lightning-button-group[data-target-selection-name="NewEventTab"]', "New Event"],
    ['lightning-button-group[data-target-selection-name="SendAnEmailTab"]', "Activity Email"],
    [".insights-toggle", "Only show activities with insights"],
    ["button.filterMenuLink", "Timeline Settings"],
    ["button.testonly-refreshTimeline", "Refresh Activity"],
    ["button.testonly-expandAll", "Expand or collapse activities"],
    ['.slds-button-section__buttons a[title="Show all past activities in a new tab"]', "View All Activities"],
    [".standardTimelineUpcomingActivities", "Upcoming & Overdue"],
    [".skip-timeline-wrapper > .slds-text-align_center > button.slds-button_brand", "Show All Activities"]
  ];
  const switchLabels = ["Tax Exempt Status", "Inside Brand Tag"];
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

  function visibilityItem(node, kind, label) {
    const key = visibilityKey(host, kind, label);
    const value = { kind, label };
    return readRule(host, key, value) ? { node, label, key, value, nodes: [node] } : null;
  }

  function findSections(layout) {
    const sections = [];
    for (const list of layout.querySelectorAll(relatedList)) {
      const heading = list.querySelector("h2.slds-card__header-title");
      const link = heading?.querySelector("a.slds-card__header-link");
      const title = link?.querySelector(".slds-truncate") || link;
      const label = title?.textContent.trim().replace(/\s*\([\d,.+\s]+\)$/, "").replace(/\s+/g, " ");
      if (!label) continue;
      const node = list.parentElement.matches(".listWrapper") ? list.parentElement : list;
      const item = visibilityItem(node, "section", label);
      if (item) sections.push({ ...item, heading });
    }
    for (const node of layout.querySelectorAll(sidebarComponent)) {
      const tabset = node.querySelector("flexipage-tabset2 > .slds-tabs_card");
      if (tabset?.querySelector('[role="tab"][data-tab-value="activityTab"]')) {
        sections.push({ ...visibilityItem(node, "section", "Activity / Chatter / Settings"), heading: tabset, tabset: true });
        continue;
      }
      const messages = node.querySelector(".TwilioSFTwoWayMessages .header h2.slds-card__header-title");
      if (messages) sections.push({ ...visibilityItem(node, "section", "Messages"), heading: messages });
    }
    return sections;
  }

  function findAccountSwitches(settings, add) {
    const candidates = settings.querySelectorAll(
      'lightning-input, input[type="checkbox"], [role="switch"], [role="checkbox"], button[aria-pressed]'
    );
    const controls = [...new Set(Array.from(candidates, node => node.closest("lightning-input") || node))];
    for (const control of controls) {
      let match;
      for (let node = control; node && node !== settings; node = node.parentElement) {
        // Include the switch label and state without picking its neighboring switch.
        if (controls.some(other => other !== control && node.contains(other))) break;
        const title = [node.getAttribute("aria-label"), node.getAttribute("label"), node.textContent]
          .join(" ").replace(/\s+/g, " ").toLowerCase();
        const labels = switchLabels.filter(label => title.includes(label.toLowerCase()));
        if (labels.length > 1) break;
        if (labels.length === 1) match = { node, label: labels[0] };
      }
      if (match) add(match.node, "control", match.label);
    }
  }

  function findPickableElements(layout) {
    const elements = new Map();
    const add = (node, kind, label) => {
      const item = visibilityItem(node, kind, label);
      if (item) elements.set(node, item);
    };
    for (const node of layout.querySelectorAll(summaryField)) {
      const title = node.querySelector("p.slds-text-title");
      const label = title?.textContent.trim().replace(/\s+/g, " ");
      if (label) add(node, "field", label);
    }
    for (const header of layout.querySelectorAll("records-lwc-highlights-panel .primaryFieldRow")) {
      for (const [selector, label] of accountActions) {
        for (const node of header.querySelectorAll(selector)) add(node, "control", label);
      }
    }
    for (const sidebar of layout.querySelectorAll(sidebarComponent)) {
      if (sidebar.getAttribute("data-component-id")?.startsWith("FlynetCustomerSettings")) {
        findAccountSwitches(sidebar, add);
      }
      for (const activity of sidebar.querySelectorAll(".activityPanel")) {
        for (const [selector, label] of activityControls) {
          for (const node of activity.querySelectorAll(selector)) add(node, "control", label);
        }
      }
    }
    return elements;
  }

  function addHideButton({ heading, key, value, tabset }) {
    const button = document.createElement("button");
    button.className = "crm-salesforce-section-hide";
    if (tabset) button.classList.add("crm-salesforce-tabset-hide");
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
      if (picker || [...preferences.values()].some(value => value?.kind === "field" || value?.kind === "control")) {
        const elements = findPickableElements(layout);
        if (picker) picker.elements = elements;
        for (const [node, item] of elements) {
          if (preferences.get(item.key)) hidden.add(node);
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
    picker = { layout, url: location.href, elements: findPickableElements(layout) };
    picker.stop = globalThis.CRMElementPicker.start({
      ariaLabel: "Salesforce Account element picker",
      hint: "Click an Account field or control to hide it. Press Esc when finished.",
      keyboardPick: true,
      isCurrent: () => pickerIsCurrent(currentLayout()),
      pointedField(event) {
        for (const node of event.composedPath()) {
          const item = picker.elements.get(node);
          if (item && node.getClientRects().length) return item;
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
    const ready = Boolean(loaded && layout && (picker || findPickableElements(layout).size))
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
    attributeFilter: ["aria-hidden", "aria-label", "class", "data-component-id", "data-target-selection-name", "hidden", "label", "style"]
  });
  window.navigation?.addEventListener("currententrychange", queueRefresh);
  window.addEventListener("popstate", queueRefresh);
  window.addEventListener("pagehide", () => picker?.stop());
})();
