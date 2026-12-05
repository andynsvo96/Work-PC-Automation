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
    ["event-date", "Event Date", '#order-notes > .col-md-4 > div:has(> div > input[ng-model="order.getResource().eventDate"])'],
    ["stock-checked", "Stock Checked", '#order-notes > .col-md-4 > div:has(> select[ng-model="order.getResource().stockWarehouse_id"])'],
    ["design-tags", "Design Tags", "#order-design-details .record-design-tags"],
    ["art-points", "Art Points", "#order-notes #order-art-points"],
    ["related-design-orders", "Related Design Studio Orders", "#order-design-details .relatedOrders"],
    ["production-art", "Production Art (Testing)", '#order-design-details .tab-pane .content > .row > .col-md-3 > a.btn[href*="/production-art/"]'],
    ["upload-names-and-numbers", "Upload Names and Numbers", '#order-design-details .tab-pane .content > .row > .col-md-3 > .btn-file-input:has(> input[type="file"][ezt-on-change^="namesAndNumbersCSVUpload("])']
  ].map(([id, label, pickSelector]) => Object.freeze({ id, label, pickSelector, key: `crmOrderHiddenDetail:${id}` }));
  const customScopes = Object.freeze({
    notes: "#order-notes > .col-md-4",
    design: "#order-design-details > .tab-content > .tab-pane > .content > .row > .col-md-9 > .col-md-6"
  });
  const customPrefix = "crmOrderCustomHide:";
  function readHiddenAt(value) {
    const timestamp = value?.hiddenAt;
    return Number.isFinite(timestamp) && timestamp > 0 ? timestamp : 0;
  }
  function isSectionHidden(value) {
    return value === true || readHiddenAt(value) > 0;
  }
  function customKey(scope, label, mode) {
    return `${customPrefix}${mode === "edit" ? "edit:" : ""}${scope}:${label.toLowerCase()}`;
  }
  function customElementKey(selector, fingerprint, mode) {
    const modePrefix = mode === "edit" || mode === "list" ? `${mode}:` : "";
    return `${customPrefix}${modePrefix}element:${selector}:${fingerprint}`;
  }
  function readCustomRule(key, value) {
    if (!key.startsWith(customPrefix) || !value || typeof value.label !== "string") return null;
    if (value.scope === "element") {
      const { selector, fingerprint, label } = value;
      return typeof selector === "string" && selector.startsWith(":scope ") && selector.length <= 1400
        && !selector.includes(",") && typeof fingerprint === "string" && /^(?:[0-9a-f]{8})?$/.test(fingerprint)
        && /^[a-z][a-z\d -]{1,119}$/i.test(label) && key === customElementKey(selector, fingerprint, value.mode) ? value : null;
    }
    return Object.hasOwn(customScopes, value.scope) && /^[a-z][a-z &'?()/-]{1,59}$/i.test(value.label)
      && key === customKey(value.scope, value.label, value.mode) ? value : null;
  }
  globalThis.CRMOrderSections = Object.freeze({
    sections: Object.freeze(sections),
    details: Object.freeze(details),
    lockKey: "crmOrderSectionControlsLocked",
    isSectionHidden, readHiddenAt, customScopes, customPrefix, customKey, customElementKey, readCustomRule
  });
})();
