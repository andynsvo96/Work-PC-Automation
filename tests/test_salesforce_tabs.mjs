import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

import {
  isCRMOrderUrl,
  isSalesforceUrl,
  rankSalesforceTabs
} from "../crm-order-dark-mode-extension/salesforce-tabs.mjs";

test("recognizes Salesforce-owned application hosts", () => {
  assert.equal(isSalesforceUrl("https://printfly.lightning.force.com/lightning/r/Account/123/view"), true);
  assert.equal(isSalesforceUrl("https://printfly.my.salesforce.com/001/example"), true);
  assert.equal(isSalesforceUrl("https://printfly--c.visualforce.com/apex/example"), true);
  assert.equal(isSalesforceUrl("https://force.com.evil.example/account"), false);
  assert.equal(isSalesforceUrl("javascript:alert(1)"), false);
});

test("prefers a Salesforce tab in the source window across all windows", () => {
  const ranked = rankSalesforceTabs([
    { id: 10, windowId: 1, active: true, lastAccessed: 500, url: "https://printfly.lightning.force.com/lightning/" },
    { id: 20, windowId: 2, active: false, lastAccessed: 100, url: "https://printfly.my.salesforce.com/001/example" },
    { id: 30, windowId: 2, active: true, lastAccessed: 900, url: "https://example.com/" }
  ], { preferredWindowId: 2 });

  assert.deepEqual(ranked.map((tab) => tab.id), [20, 10]);
});

test("uses the source Salesforce tab and excludes the newly-created target", () => {
  const ranked = rankSalesforceTabs([
    { id: 10, windowId: 1, active: true, lastAccessed: 500, url: "https://printfly.lightning.force.com/lightning/" },
    { id: 11, windowId: 1, active: false, lastAccessed: 600, pendingUrl: "https://printfly.lightning.force.com/001/new" },
    { id: 20, windowId: 2, active: true, lastAccessed: 900, url: "https://login.salesforce.com/" }
  ], { excludeTabId: 11, preferredTabId: 10 });

  assert.deepEqual(ranked.map((tab) => tab.id), [10, 20]);
});

const crmOrigin = "https://crm2.legacy.printfly.com";
const salesforceUrl = "https://printfly.lightning.force.com/lightning/r/Account/123/view";
const orderTab = { id: 20, windowId: 2, index: 3, url: `${crmOrigin}/order/1234567` };
const serviceWorker = await readFile(new URL("../crm-order-dark-mode-extension/background.js", import.meta.url), "utf8");

function salesforceBackground(tabs, { frameUrl, rejectMove = false } = {}) {
  let onMessage;
  let onNavigation;
  const calls = [];
  const chrome = {
    runtime: { onMessage: { addListener: listener => { onMessage = listener; } } },
    webNavigation: {
      onCreatedNavigationTarget: { addListener: listener => { onNavigation = listener; } },
      getFrame: async () => ({ url: frameUrl })
    },
    tabs: {
      query: async () => tabs,
      create: async properties => {
        calls.push(["create", { ...properties }]);
        return { id: 99, ...properties };
      },
      move: async (tabId, properties) => {
        calls.push(["move", tabId, { ...properties }]);
        if (rejectMove) throw new Error("Chrome refused the move");
        return { ...tabs.find(tab => tab.id === tabId), ...properties };
      },
      update: async (tabId, properties) => { calls.push(["update", tabId, { ...properties }]); },
      remove: async tabId => { calls.push(["remove", tabId]); }
    },
    windows: { get: async () => ({ state: "normal" }), update: async windowId => { calls.push(["focus", windowId]); } }
  };
  const context = vm.createContext({ chrome, isCRMOrderUrl, isSalesforceUrl, rankSalesforceTabs });
  vm.runInContext(serviceWorker.replace(/^import[\s\S]*?from ["'][^"']+["'];\s*/gm, "").replace(/^export /gm, ""), context);
  return {
    calls,
    open: (sender = { tab: orderTab, url: orderTab.url }) => new Promise(resolve => {
      assert.equal(onMessage({ type: "crm-salesforce:open-link", url: salesforceUrl }, sender, resolve), true);
    }),
    navigate: async details => {
      onNavigation({ url: salesforceUrl, sourceTabId: orderTab.id, ...details });
      await new Promise(setImmediate);
    }
  };
}

test("creates Salesforce directly to the right of the current CRM order tab", async () => {
  const shellTab = { ...orderTab, url: `${crmOrigin}/app`, windowId: 7, index: 5 };
  const background = salesforceBackground([shellTab]);
  const result = await background.open({ tab: orderTab, url: `${crmOrigin}/app#/order/1234567` });
  assert.equal(result.tabId, 99);
  assert.deepEqual(background.calls, [
    ["create", { url: salesforceUrl, active: true, windowId: 7, index: 6, openerTabId: orderTab.id }],
    ["focus", 7]
  ]);
});

test("positions a reused Salesforce tab next to the CRM order from either side or another window", async () => {
  for (const [windowId, index, expectedIndex] of [[2, 0, 3], [2, 6, 4], [5, 0, 4], [2, 4, null]]) {
    const salesforceTab = { id: 30, windowId, index, url: salesforceUrl };
    const background = salesforceBackground([orderTab, salesforceTab]);
    const result = await background.open();
    assert.equal(result.reused, true);
    assert.equal(result.tabId, 30);
    const moves = expectedIndex === null ? [] : [["move", 30, { windowId: 2, index: expectedIndex }]];
    assert.deepEqual(background.calls, [...moves, ["update", 30, { url: salesforceUrl, active: true }], ["focus", 2]]);
  }
});

test("places a browser-created Salesforce target next to its embedded order", async () => {
  const shellTab = { ...orderTab, url: `${crmOrigin}/app` };
  const target = { id: 30, windowId: 2, index: 7, pendingUrl: salesforceUrl, active: false };
  const background = salesforceBackground([shellTab, target], { frameUrl: orderTab.url });
  await background.navigate({ sourceFrameId: 12, tabId: 30 });
  assert.deepEqual(background.calls, [["move", 30, { windowId: 2, index: 4 }]]);
});

test("reuses an existing Salesforce tab for browser navigation and closes the duplicate", async () => {
  const target = { id: 30, windowId: 2, index: 7, pendingUrl: salesforceUrl };
  const existing = { id: 40, windowId: 3, index: 1, url: salesforceUrl };
  const background = salesforceBackground([orderTab, target, existing]);
  await background.navigate({ tabId: 30 });
  assert.deepEqual(background.calls, [
    ["move", 40, { windowId: 2, index: 4 }], ["update", 40, { url: salesforceUrl, active: true }], ["focus", 2], ["remove", 30]
  ]);
});

test("keeps Salesforce reuse available when repositioning fails or the source is not a CRM order", async () => {
  const existing = { id: 40, windowId: 3, index: 1, url: salesforceUrl };
  for (const [source, expectedMoves] of [
    [orderTab, [["move", 40, { windowId: 2, index: 4 }]]],
    [{ ...orderTab, url: `${crmOrigin}/report/967` }, []]
  ]) {
    const background = salesforceBackground([source, existing], { rejectMove: true });
    assert.equal((await background.open({ tab: source, url: source.url })).reused, true);
    assert.deepEqual(background.calls, [...expectedMoves, ["update", 40, { url: salesforceUrl, active: true }], ["focus", 3]]);
  }
});
