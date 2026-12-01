import {
  getLocalBridgeStatus,
  getLocalOrderProcessingStatus,
  readLocalStockIssue,
  startLocalManualOrderProcessing
} from "./bridge.js";
import { isCRMOrderUrl, isSalesforceUrl, rankSalesforceTabs } from "./salesforce-tabs.mjs";
import { openCRMListOrders } from "./crm-list-tabs.mjs";
import { AllOrdersController } from "./all-orders.mjs";
import { canRefreshOrderPage } from "./order-refresh.mjs";

let allOrders = null;

export const THEME_STORAGE_KEY = "crmOrderDarkModeEnabled";

async function focusTabWindow(tab) {
  if (!tab || !Number.isInteger(tab.windowId)) return;
  try {
    const currentWindow = await chrome.windows.get(tab.windowId);
    const update = { focused: true };
    if (currentWindow && currentWindow.state === "minimized") update.state = "normal";
    await chrome.windows.update(tab.windowId, update);
  } catch (_error) {
    // The tab was still reused even if Chrome refused to focus its window.
  }
}

async function placeSalesforceTabNextToOrder(tab, orderTab) {
  if (!orderTab || tab.id === orderTab.id) return tab;
  const sameWindow = tab.windowId === orderTab.windowId;
  if (sameWindow && tab.index === orderTab.index + 1) return tab;
  // Removing a tab to the left shifts the order tab one position left.
  const index = sameWindow && tab.index < orderTab.index ? orderTab.index : orderTab.index + 1;
  try {
    return await chrome.tabs.move(tab.id, { windowId: orderTab.windowId, index }) || tab;
  } catch (_error) {
    // Chrome can refuse moves involving special windows or a tab being dragged.
    return tab;
  }
}

async function openSalesforceLink(url, options) {
  if (!isSalesforceUrl(url)) {
    return { success: false, message: "The requested link is not a Salesforce URL." };
  }

  const tabs = await chrome.tabs.query({});
  const source = tabs.find(tab => tab.id === options.preferredTabId);
  const sourceOrderTab = source && (isCRMOrderUrl(source.url) || isCRMOrderUrl(options.sourceFrameUrl)) ? source : null;
  const windowId = source?.windowId ?? options.preferredWindowId;
  const candidates = rankSalesforceTabs(tabs, { ...options, preferredWindowId: windowId });
  for (const candidate of candidates) {
    try {
      const placed = await placeSalesforceTabNextToOrder(candidate, sourceOrderTab);
      const updated = await chrome.tabs.update(candidate.id, { url, active: true });
      await focusTabWindow(updated || placed);
      return { success: true, reused: true, tabId: candidate.id };
    } catch (_error) {
      // A tab can disappear between query and update. Try the next match.
    }
  }

  if (options.createIfMissing !== true) {
    const target = tabs.find(tab => tab.id === options.excludeTabId);
    if (target && sourceOrderTab) {
      const placed = await placeSalesforceTabNextToOrder(target, sourceOrderTab);
      if (target.active && placed.windowId !== target.windowId) {
        await chrome.tabs.update(target.id, { active: true });
        await focusTabWindow(placed);
      }
    }
    return { success: true, reused: false };
  }

  const createOptions = { url, active: true };
  if (Number.isInteger(windowId)) createOptions.windowId = windowId;
  if (sourceOrderTab) {
    createOptions.index = sourceOrderTab.index + 1;
    createOptions.openerTabId = sourceOrderTab.id;
  }
  const created = await chrome.tabs.create(createOptions);
  await focusTabWindow(created);
  return { success: true, reused: false, tabId: created && created.id };
}

async function replaceCreatedSalesforceTarget(details) {
  if (!details || !isSalesforceUrl(details.url)) return;
  let sourceFrameUrl;
  if (details.sourceFrameId > 0) {
    try {
      const frame = await chrome.webNavigation.getFrame({ tabId: details.sourceTabId, frameId: details.sourceFrameId });
      sourceFrameUrl = frame?.url;
    } catch (_error) {
      // The frame can disappear after opening a tab. Placement can use the top-level URL.
    }
  }
  const result = await openSalesforceLink(details.url, {
    excludeTabId: details.tabId,
    preferredTabId: details.sourceTabId,
    sourceFrameUrl,
    createIfMissing: false
  });
  if (!result.reused) return;
  try {
    await chrome.tabs.remove(details.tabId);
  } catch (_error) {
    // The short-lived target may already have been closed by Chrome or the user.
  }
}

chrome.webNavigation.onCreatedNavigationTarget.addListener((details) => {
  void replaceCreatedSalesforceTarget(details).catch(() => {
    // Leave the newly-created target alone if tab discovery is unavailable.
  });
}, {
  url: [
    { hostSuffix: "salesforce.com" },
    { hostSuffix: "force.com" },
    { hostSuffix: "visualforce.com" }
  ]
});

async function getThemeEnabled() {
  const values = await chrome.storage.local.get(THEME_STORAGE_KEY);
  return values[THEME_STORAGE_KEY] === true;
}

async function setThemeEnabled(enabled) {
  const value = enabled === true;
  await chrome.storage.local.set({ [THEME_STORAGE_KEY]: value });
  return value;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message.type !== "string") return false;
  if (message.type === "crm-all-orders") {
    allOrders ||= new AllOrdersController(chrome);
    allOrders.handle(message, _sender).then(state => sendResponse({ success: true, state }))
      .catch(error => sendResponse({ success: false, message: error.message || "Could not update All Orders." }));
    return true;
  }
  if (message.type === "crm-list:open-orders") {
    openCRMListOrders(message.orderIds, _sender)
      .then(sendResponse)
      .catch(() => sendResponse({ success: false, message: "Could not open the order tabs. Selection remains in the CRM list." }));
    return true;
  }
  if (message.type === "crm-dark-mode:get-theme") {
    getThemeEnabled().then((enabled) => sendResponse({ enabled }));
    return true;
  }
  if (message.type === "crm-dark-mode:set-theme") {
    setThemeEnabled(message.enabled).then((enabled) => sendResponse({ enabled }));
    return true;
  }
  if (message.type === "crm-dark-mode:get-bridge-status") {
    getLocalBridgeStatus().then(sendResponse);
    return true;
  }
  if (message.type === "crm-order-automation:manual-start") {
    startLocalManualOrderProcessing(message.orderId, message.automation, message.reason, {
        days: message.days,
        colors: message.colors,
        sizes: message.sizes,
        product: message.product,
        products: message.products,
        designs: message.designs,
        print_method: message.print_method,
        sleeves: message.sleeves,
        ink_price: message.ink_price,
        embroidery_price: message.embroidery_price,
        reverse_price: message.reverse_price,
        issues: message.issues,
        preview_id: message.preview_id
      })
      .then(sendResponse)
      .catch((error) => sendResponse({ success: false, message: error.message || "Could not queue manual processing." }));
    return true;
  }
  if (message.type === "crm-order-automation:stock-issue") {
    readLocalStockIssue(message.orderId, message.operation, message)
      .then(sendResponse)
      .catch(error => sendResponse({ success: false, message: error.message || "Could not load Stock Issue." }));
    return true;
  }
  if (message.type === "crm-order-automation:status") {
    getLocalOrderProcessingStatus(message.orderId, message.taskId)
      .then(sendResponse)
      .catch((error) => sendResponse({ success: false, message: error.message || "Could not load processing status." }));
    return true;
  }
  if (message.type === "crm-order-automation:can-refresh" && Number.isInteger(_sender.tab?.id)) {
    chrome.scripting.executeScript({
      target: { tabId: _sender.tab.id, frameIds: [_sender.frameId || 0] }, world: "MAIN",
      func: canRefreshOrderPage, args: [String(message.orderId || "")]
    }).then(results => sendResponse({ success: true, safe: results[0]?.result === true }))
      .catch(() => sendResponse({ success: false, safe: false }));
    return true;
  }
  if (message.type === "crm-salesforce:open-link") {
    openSalesforceLink(message.url, {
      preferredTabId: _sender.tab?.id,
      preferredWindowId: _sender.tab?.windowId,
      sourceFrameUrl: _sender.url,
      createIfMissing: true
    })
      .then(sendResponse)
      .catch((error) => sendResponse({
        success: false,
        message: error && error.message || "Could not open the Salesforce link."
      }));
    return true;
  }
  return false;
});
