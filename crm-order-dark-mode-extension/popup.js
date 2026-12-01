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
const { sections: sectionPreferences, details: detailPreferences, lockKey: sectionControlsLockKey,
  customPrefix, readCustomRule, isSectionHidden, readHiddenAt } = globalThis.CRMOrderSections;
const visibilityKeys = [...sectionPreferences, ...detailPreferences].map(item => item.key);
visibilityKeys.push(sectionControlsLockKey);
const detailCheckboxes = new Map();
let sectionControlsLocked = false;
let savingSectionLock = false;
let sectionPreferencesReadVersion = 0;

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
  hiddenSectionsLock.setAttribute("aria-pressed", String(sectionControlsLocked));
  hiddenSectionsLock.setAttribute("aria-label", sectionControlsLocked ? "Unlock section hide buttons" : "Lock section hide buttons");
  hiddenSectionsLock.title = sectionControlsLocked
    ? "Unlock to show the red × buttons on CRM orders"
    : "Lock to hide the red × buttons on CRM orders";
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
    const values = await chrome.storage.local.get(null);
    if (readVersion !== sectionPreferencesReadVersion) return;
    const scrollTop = hiddenSectionsPanel.scrollTop;
    sectionControlsLocked = values[sectionControlsLockKey] === true;
    renderSectionControlsLock();
    hiddenSectionsLock.disabled = savingSectionLock;
    hiddenOrderDetails.disabled = false;
    for (const [key, checkbox] of detailCheckboxes) {
      checkbox.defaultChecked = checkbox.checked = values[key] === true;
    }
    const hidden = sectionPreferences.filter(section => isSectionHidden(values[section.key]));
    for (const [key, value] of Object.entries(values)) {
      const rule = readCustomRule(key, value);
      if (rule) hidden.push({ key, label: rule.label, custom: true });
    }
    hidden.sort((a, b) => readHiddenAt(values[b.key]) - readHiddenAt(values[a.key]));
    hiddenSectionsStatus.classList.remove("error");
    hiddenSectionsStatus.textContent = hidden.length ? "Applies to matching elements on CRM orders in this Chrome profile." : "";
    const hiddenCount = hidden.length + detailPreferences.filter(detail => values[detail.key] === true).length;
    hiddenSectionsToggle.title = `Order visibility (${hiddenCount} hidden)`;
    renderHiddenSectionRows(new Map(hidden.map(section => [section.key, section])));
    hiddenSectionsPanel.scrollTop = scrollTop;
  } catch (_error) {
    if (readVersion !== sectionPreferencesReadVersion) return;
    hiddenSectionsLock.disabled = true;
    hiddenOrderDetails.disabled = true;
    hiddenSectionsStatus.classList.add("error");
    hiddenSectionsStatus.textContent = "Could not read order visibility. Reopen the extension and try again.";
  }
}

hiddenSectionsLock.addEventListener("click", async () => {
  if (savingSectionLock || hiddenSectionsLock.disabled) return;
  const locked = !sectionControlsLocked;
  savingSectionLock = true;
  hiddenSectionsLock.disabled = true;
  try {
    await chrome.storage.local.set({ [sectionControlsLockKey]: locked });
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
  if (opening) void refreshHiddenSections();
});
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
  if (area === "local" && Object.keys(changes).some(key => visibilityKeys.includes(key) || key.startsWith(customPrefix))) void refreshHiddenSections();
});

function setStatus(message) { toggle.closest(".toggle").title = `${message} Print output stays light.`; }

async function getActiveTab() {
  const source = new URLSearchParams(location.search).get("sourceWindow");
  const tabs = await chrome.tabs.query({ active: true, ...(source !== null && /^\d+$/.test(source) ? { windowId: Number(source) } : { currentWindow: true }) });
  return tabs[0];
}

pickElement.addEventListener("click", async () => {
  pickElement.disabled = true;
  try {
    const tab = await getActiveTab();
    const frames = tab?.id ? await chrome.webNavigation.getAllFrames({ tabId: tab.id }) : [];
    const matches = (await Promise.all((frames || []).map(async frame => {
      const target = frame.documentId ? { documentId: frame.documentId } : { frameId: frame.frameId };
      const state = await chrome.tabs.sendMessage(tab.id, { type: "crm-order-picker:probe" }, target).catch(() => null);
      return state?.ready ? { target, orderId: state.orderId } : null;
    }))).filter(Boolean);
    if (matches.length !== 1) {
      throw Error(matches.length ? "More than one CRM order is visible in this tab." : "Open a CRM order in view mode to pick an element.");
    }
    const [{ target, orderId }] = matches;
    if (new URLSearchParams(location.search).has("sourceWindow")) await chrome.windows.update(tab.windowId, { focused: true });
    const result = await chrome.tabs.sendMessage(tab.id, { type: "crm-order-picker:start", orderId }, target);
    if (!result?.ready) throw Error("The CRM order changed. Try again.");
    if (window.top === window && !new URLSearchParams(location.search).has("sourceWindow")) window.close();
  } catch (error) {
    hiddenSectionsStatus.classList.add("error");
    hiddenSectionsStatus.textContent = error.message || "Could not open the element picker.";
  } finally {
    pickElement.disabled = false;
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
