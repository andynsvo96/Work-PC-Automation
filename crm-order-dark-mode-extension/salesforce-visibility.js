(() => {
  "use strict";
  const prefix = "crmSalesforceAccountVisibility:";

  function accountHost(value) {
    try {
      const url = new URL(value);
      return url.protocol === "https:" && /\.(salesforce|force)\.com$/.test(url.hostname)
        && /^\/lightning\/r\/Account\/[a-z\d]{15}(?:[a-z\d]{3})?\/view\/?$/i.test(url.pathname) ? url.hostname : "";
    } catch (_error) {
      return "";
    }
  }

  function visibilityKey(host, kind, label = "") {
    return `${prefix}${host}:${kind}${label ? ":" + label.toLowerCase() : ""}`;
  }

  function readRule(host, key, value) {
    if (!value || !["field", "section", "control"].includes(value.kind) || typeof value.label !== "string"
        || !/^[\p{L}\p{N}][\p{L}\p{N} &'’()./?%:_–-]{0,119}$/u.test(value.label)) return null;
    return key === visibilityKey(host, value.kind, value.label) ? value : null;
  }

  globalThis.CRMSalesforceVisibility = Object.freeze({ accountHost, prefix, visibilityKey, readRule });
})();
