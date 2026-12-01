// Shared by the order content script and toolbar popup. Store each preference
// separately so changes made in different order tabs cannot overwrite each other.
(() => {
  "use strict";
  const sections = [
    ["contact-panel", "Contact Info and Send Options"],
    // Match the native title when a stable panel ID is unavailable; ignore its count.
    ["order-associations", "Associations", /^Associations(?:\s*\(\s*\d+\s*\))?$/i],
    ["design-assignments-panel", "Design Assignments"],
    ["status-history", "Status History and Art Changes"],
    ["access-history", "Access Log"],
    ["station-assignments-panel", "Station Assignments"],
    ["subcontractor-assignments-panel", "Subcontractor Assignments"],
    ["order-totals", "Order Totals"],
    ["order-payments-credits", "Payments and Credits"],
    ["order-shipping", "Shipping Info"],
    ["order-vendor-po-panel", "Vendor Purchase Order"],
    ["order-purchase-orders", "Purchase Orders"],
    ["order-promos", "Promos"],
    ["order-cartons", "Carton Tracking"],
    ["sales-tax-transactions", "Sales Tax Transactions"]
  ].map(([id, label, headingPattern]) => Object.freeze({ id, label, key: `crmOrderHiddenSection:${id}`, headingPattern }));
  const details = [
    ["event-date", "Event Date"],
    ["stock-checked", "Stock Checked"],
    ["design-tags", "Design Tags"],
    ["art-points", "Art Points"],
    ["related-design-orders", "Related Design Studio Orders"],
    ["production-art", "Production Art (Testing)", '#order-design-details .tab-pane .content > .row > .col-md-3 > a.btn[href*="/production-art/"]'],
    ["upload-names-and-numbers", "Upload Names and Numbers", '#order-design-details .tab-pane .content > .row > .col-md-3 > .btn-file-input:has(> input[type="file"][ezt-on-change^="namesAndNumbersCSVUpload("])']
  ].map(([id, label, pickSelector]) => Object.freeze({ id, label, pickSelector, key: `crmOrderHiddenDetail:${id}` }));
  const customScopes = Object.freeze({
    notes: "#order-notes > .col-md-4",
    design: "#order-design-details > .tab-content > .tab-pane > .content > .row > .col-md-9 > .col-md-6"
  });
  const customPrefix = "crmOrderCustomHide:";
  function customKey(scope, label) {
    return `${customPrefix}${scope}:${label.toLowerCase()}`;
  }
  function readCustomRule(key, value) {
    if (!key.startsWith(customPrefix) || !value || !Object.hasOwn(customScopes, value.scope)
        || typeof value.label !== "string" || !/^[a-z][a-z &'?()/-]{1,59}$/i.test(value.label)
        || key !== customKey(value.scope, value.label)) return null;
    return value;
  }
  globalThis.CRMOrderSections = Object.freeze({
    sections: Object.freeze(sections),
    details: Object.freeze(details),
    lockKey: "crmOrderSectionControlsLocked",
    customScopes, customPrefix, customKey, readCustomRule
  });
})();
