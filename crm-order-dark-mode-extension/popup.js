const toggle = document.getElementById("theme-toggle");
const bridgeStatus = document.getElementById("bridge-status");
const hiddenSectionsToggle = document.getElementById("hidden-sections-toggle");
const hiddenSectionsControl = hiddenSectionsToggle.closest(".hidden-sections-control");
const hiddenSectionsPanel = document.getElementById("hidden-sections-panel");
const hiddenSectionsList = document.getElementById("hidden-sections-list");
const hiddenSectionsStatus = document.getElementById("hidden-sections-status");
const hiddenSectionsLock = document.getElementById("hidden-sections-lock");
const hiddenSectionsLockShackle = document.getElementById("hidden-sections-lock-shackle");
const hiddenOrderDetails = document.getElementById("hidden-order-details");
const pickElement = document.getElementById("pick-order-element");
const sourceWindow = new URLSearchParams(location.search).get("sourceWindow");
const { sections: sectionPreferences, details: detailPreferences, lockKey: sectionControlsLockKey,
  customPrefix, readCustomRule, isSectionHidden, readHiddenAt } = globalThis.CRMOrderSections;
const salesforceVisibility = globalThis.CRMSalesforceVisibility;
const visibilityKeys = [...sectionPreferences, ...detailPreferences].map(item => item.key);
visibilityKeys.push(sectionControlsLockKey);
const detailCheckboxes = new Map();
let salesforceHost = "";
let sectionControlsLocked = false;
let savingSectionLock = false;
let sectionPreferencesReadVersion = 0;
let pickerReadVersion = 0;

for (const detail of detailPreferences) {
  const label = document.createElement("label");
  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.addEventListener("change", async () => {
    const focused = document.activeElement === checkbox;
    checkbox.disabled = true;
    try {
      await chrome.storage.local.set({ [detail.key]: checkbox.checked });
      await refreshHiddenSections();
    } catch (_error) {
      checkbox.checked = checkbox.defaultChecked;
      hiddenSectionsStatus.classList.add("error");
      hiddenSectionsStatus.textContent = `Could not save visibility for ${detail.label}. Try again.`;
    } finally {
      checkbox.disabled = false;
      if (focused && document.activeElement === document.body && !hiddenSectionsPanel.hidden) checkbox.focus();
    }
  });
  label.append(checkbox, detail.label);
  hiddenOrderDetails.append(label);
  detailCheckboxes.set(detail.key, checkbox);
}

function renderSectionControlsLock() {
  const pages = salesforceHost ? "Salesforce Accounts" : "CRM orders";
  hiddenSectionsLock.setAttribute("aria-pressed", String(sectionControlsLocked));
  hiddenSectionsLock.setAttribute("aria-label", sectionControlsLocked ? "Unlock section hide buttons" : "Lock section hide buttons");
  hiddenSectionsLock.title = sectionControlsLocked
    ? `Unlock to show the red × buttons on ${pages}`
    : `Lock to hide the red × buttons on ${pages}`;
  hiddenSectionsLockShackle.setAttribute("d", sectionControlsLocked ? "M8 10V7a4 4 0 0 1 8 0v3" : "M8 10V6a4 4 0 0 1 8 0");
}

function createHiddenSectionRow(section) {
  const row = document.createElement("li");
  row.dataset.key = section.key;
  const name = document.createElement("span");
  const restore = document.createElement("button");
  restore.type = "button";
  restore.textContent = "Unhide";
  restore.addEventListener("click", async () => {
    if (restore.hasAttribute("aria-disabled")) return;
    // Keep focus on the button while the preference is saved.
    restore.setAttribute("aria-disabled", "true");
    try {
      if (section.custom) await chrome.storage.local.remove(section.key);
      else await chrome.storage.local.set({ [section.key]: false });
      await refreshHiddenSections();
    } catch (_error) {
      hiddenSectionsStatus.classList.add("error");
      hiddenSectionsStatus.textContent = "Could not restore this item. Try again.";
    } finally {
      restore.removeAttribute("aria-disabled");
    }
  });
  row.append(name, restore);
  return row;
}

function renderHiddenSectionRows(hidden) {
  const previousRows = Array.from(hiddenSectionsList.children);
  const focusedButton = document.activeElement;
  const focusedIndex = previousRows.indexOf(focusedButton?.parentElement);
  const rowsByKey = new Map();
  for (const row of previousRows) {
    if (hidden.has(row.dataset.key)) rowsByKey.set(row.dataset.key, row);
    else row.remove();
  }

  let nextRow = hiddenSectionsList.firstElementChild;
  for (const section of hidden.values()) {
    const row = rowsByKey.get(section.key) || createHiddenSectionRow(section);
    row.firstElementChild.textContent = section.label;
    row.lastElementChild.setAttribute("aria-label", `Unhide ${section.label}`);
    if (row === nextRow) nextRow = row.nextElementSibling;
    else hiddenSectionsList.insertBefore(row, nextRow);
  }

  if (focusedIndex >= 0 && focusedButton !== document.activeElement && !hiddenSectionsPanel.hidden) {
    const rows = hiddenSectionsList.children;
    const neighbor = rows[Math.min(focusedIndex, rows.length - 1)]?.lastElementChild;
    const nextButton = focusedButton.isConnected ? focusedButton : neighbor || hiddenSectionsToggle;
    nextButton.focus({ preventScroll: true });
  }
}

async function refreshHiddenSections() {
  const readVersion = ++sectionPreferencesReadVersion;
  try {
    const [values, tab] = await Promise.all([chrome.storage.local.get(null), getActiveTab()]);
    if (readVersion !== sectionPreferencesReadVersion) return;
    salesforceHost = salesforceVisibility.accountHost(tab?.url);
    const title = salesforceHost ? "Salesforce visibility" : "Order visibility";
    hiddenSectionsToggle.setAttribute("aria-label", title);
    hiddenSectionsPanel.setAttribute("aria-label", title);
    hiddenSectionsPanel.querySelector("h2").textContent = title;
    const scrollTop = hiddenSectionsPanel.scrollTop;
    const lockKey = salesforceHost ? salesforceVisibility.visibilityKey(salesforceHost, "lock") : sectionControlsLockKey;
    sectionControlsLocked = values[lockKey] === true;
    renderSectionControlsLock();
    hiddenSectionsLock.disabled = savingSectionLock;
    hiddenOrderDetails.hidden = hiddenOrderDetails.disabled = Boolean(salesforceHost);
    for (const [key, checkbox] of detailCheckboxes) {
      checkbox.defaultChecked = checkbox.checked = values[key] === true;
    }
    const hidden = salesforceHost ? [] : sectionPreferences.filter(section => isSectionHidden(values[section.key]));
    for (const [key, value] of Object.entries(values)) {
      const rule = salesforceHost ? salesforceVisibility.readRule(salesforceHost, key, value) : readCustomRule(key, value);
      if (!rule) continue;
      const context = rule.mode === "edit" ? " (Edit Order)" : rule.mode === "list" ? " (CRM list)" : "";
      hidden.push({ key, label: rule.label + context, custom: true });
    }
    hidden.sort((a, b) => readHiddenAt(values[b.key]) - readHiddenAt(values[a.key]));
    hiddenSectionsStatus.classList.remove("error");
    hiddenSectionsStatus.textContent = hidden.length ? "Applies to matching elements in this Chrome profile." : "";
    const detailCount = salesforceHost ? 0 : detailPreferences.filter(detail => values[detail.key] === true).length;
    hiddenSectionsToggle.title = `${title} (${hidden.length + detailCount} hidden)`;
    renderHiddenSectionRows(new Map(hidden.map(section => [section.key, section])));
    hiddenSectionsPanel.scrollTop = scrollTop;
  } catch (_error) {
    if (readVersion !== sectionPreferencesReadVersion) return;
    hiddenSectionsLock.disabled = true;
    hiddenOrderDetails.disabled = true;
    hiddenSectionsStatus.classList.add("error");
    hiddenSectionsStatus.textContent = "Could not read visibility settings. Reopen the extension and try again.";
  }
}

hiddenSectionsLock.addEventListener("click", async () => {
  if (savingSectionLock || hiddenSectionsLock.disabled) return;
  const locked = !sectionControlsLocked;
  savingSectionLock = true;
  hiddenSectionsLock.disabled = true;
  try {
    const lockKey = salesforceHost ? salesforceVisibility.visibilityKey(salesforceHost, "lock") : sectionControlsLockKey;
    await chrome.storage.local.set({ [lockKey]: locked });
    sectionControlsLocked = locked;
    renderSectionControlsLock();
    await refreshHiddenSections();
  } catch (_error) {
    hiddenSectionsStatus.classList.add("error");
    hiddenSectionsStatus.textContent = "Could not save the section lock. Try again.";
  } finally {
    savingSectionLock = false;
    hiddenSectionsLock.disabled = false;
  }
});

function closeHiddenSections() {
  hiddenSectionsPanel.hidden = true;
  hiddenSectionsToggle.setAttribute("aria-expanded", "false");
}

hiddenSectionsToggle.addEventListener("click", () => {
  const opening = hiddenSectionsPanel.hidden;
  hiddenSectionsPanel.hidden = !opening;
  hiddenSectionsToggle.setAttribute("aria-expanded", String(opening));
  if (opening) {
    void refreshHiddenSections();
    void refreshPickerState();
  }
});
window.addEventListener("focus", () => void refreshPickerState());
document.addEventListener("click", event => {
  // Unhide can remove the clicked row before the event reaches the document.
  if (!event.composedPath().includes(hiddenSectionsControl)) closeHiddenSections();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !hiddenSectionsPanel.hidden) {
    closeHiddenSections();
    hiddenSectionsToggle.focus();
  }
});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && Object.keys(changes).some(key =>
    visibilityKeys.includes(key) || key.startsWith(customPrefix) || key.startsWith(salesforceVisibility.prefix))) void refreshHiddenSections();
});

function setStatus(message) { toggle.closest(".toggle").title = `${message} Print output stays light.`; }

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, ...(sourceWindow !== null && /^\d+$/.test(sourceWindow) ? { windowId: Number(sourceWindow) } : { currentWindow: true }) });
  return tabs[0];
}

async function getPickerTargets() {
  const tab = await getActiveTab();
  const frames = tab?.id != null ? await chrome.webNavigation.getAllFrames({ tabId: tab.id }) : [];
  const matches = (await Promise.all((frames || []).map(async frame => {
    const target = frame.documentId ? { documentId: frame.documentId } : { frameId: frame.frameId };
    const state = await chrome.tabs.sendMessage(tab.id, { type: "crm-order-picker:probe" }, target).catch(() => null);
    return state?.ready ? { target, url: state.url, active: state.active === true } : null;
  }))).filter(Boolean);
  return { tab, matches };
}

function renderPickerState(active) {
  pickElement.setAttribute("aria-pressed", String(active));
  pickElement.title = active ? "Turn off element picker" : "Pick an element";
}

async function refreshPickerState() {
  if (hiddenSectionsPanel.hidden || pickElement.disabled) return;
  const version = ++pickerReadVersion;
  const { matches } = await getPickerTargets().catch(() => ({ matches: [] }));
  if (version === pickerReadVersion) renderPickerState(matches.some(match => match.active));
}

pickElement.addEventListener("click", async () => {
  ++pickerReadVersion;
  pickElement.disabled = true;
  try {
    const { tab, matches } = await getPickerTargets();
    const activeMatches = matches.filter(match => match.active);
    const targets = activeMatches.length ? activeMatches : matches;
    if (targets.length !== 1) {
      throw Error(targets.length ? "More than one supported view is visible in this tab."
        : "Open a CRM order or list, or a Salesforce Account, to pick an element.");
    }
    const [{ target, url, active }] = targets;
    if (!active && sourceWindow !== null) await chrome.windows.update(tab.windowId, { focused: true });
    const enabled = !active;
    const result = await chrome.tabs.sendMessage(tab.id, { type: "crm-order-picker:set-active", url, active: enabled }, target);
    if (!result?.ready || result.active !== enabled) throw Error("The page changed. Try again.");
    renderPickerState(result.active);
    if (enabled && window.top === window && sourceWindow === null) window.close();
  } catch (error) {
    hiddenSectionsStatus.classList.add("error");
    hiddenSectionsStatus.textContent = error.message || "Could not open the element picker.";
  } finally {
    pickElement.disabled = false;
    if (hiddenSectionsStatus.classList.contains("error")) void refreshPickerState();
  }
});

async function refreshPageStatus(tab) {
  if (!tab || !tab.id) return setStatus("No active tab found.");
  try {
    const state = await chrome.tabs.sendMessage(tab.id, { type: "crm-dark-mode:get-page-state" });
    if (!state.isOrderDocument) return setStatus("Open a CRM order page to apply dark mode.");
    setStatus(state.active ? "Dark mode is active on this order." : "Dark mode is off for this order.");
  } catch (_error) {
    setStatus("Open a CRM order page to apply dark mode.");
  }
}

async function initialize() {
  const response = await chrome.runtime.sendMessage({ type: "crm-dark-mode:get-theme" });
  toggle.checked = response && response.enabled === true;
  const [bridge] = await Promise.all([
    chrome.runtime.sendMessage({ type: "crm-dark-mode:get-bridge-status" }),
    refreshPageStatus(await getActiveTab())
  ]);
  bridgeStatus.textContent = bridge && bridge.connected
    ? "Local Automation app bridge connected."
    : (bridge && bridge.message) || "Local Automation app bridge is unavailable.";
}

toggle.addEventListener("change", async () => {
  const response = await chrome.runtime.sendMessage({ type: "crm-dark-mode:set-theme", enabled: toggle.checked });
  toggle.checked = response && response.enabled === true;
  await refreshPageStatus(await getActiveTab());
});

void initialize();
void refreshHiddenSections();
