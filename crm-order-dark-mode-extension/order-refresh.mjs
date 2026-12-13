// Serialized by chrome.scripting into the order's MAIN world. Read-only.
export function canRefreshOrderPage(expectedOrderId, recoveringFrame = false) {
  const route = `${location.pathname || ""}${location.hash || ""}`.match(/\/order\/(\d{7})\b/);
  if (!recoveringFrame && (!route || route[1] !== expectedOrderId)) return false;
  if (recoveringFrame && (window.CRMOrderAllPage?.hasPendingRequest?.() ||
      (route?.[1] === expectedOrderId && [`crm-order-process-active:${expectedOrderId}`,
        `crm-order-all-request:${expectedOrderId}`].some(key => sessionStorage.getItem(key))))) return false;
  const visible = node => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== "hidden";
  if ([...document.querySelectorAll('.modal, [role="dialog"], .ngdialog-content, [role="alertdialog"], .modal-dialog, .modal-content')].some(visible)) return false;
  if (window.__crmAllTabsHasPendingChanges?.()) return false;
  const anchors = [...document.querySelectorAll('#view-orders-index, #order-design-details, [ng-click="saveOrder();"]')];
  for (const node of window.angular?.element ? anchors : []) {
    let scope;
    try { scope = window.angular.element(node).scope(); } catch (_) { continue; }
    for (let hops = 0; scope && hops < 12; scope = scope.$parent, hops++) {
      const order = scope.order?.getResource?.();
      if (!order || typeof scope.saveOrder !== "function") continue;
      if (String(order.id) !== expectedOrderId) {
        if (recoveringFrame) return false;
        continue;
      }
      return !scope.editMode && !scope.saving && !scope.savingOrder && !scope.fileUploading
        && !scope.isGettingShippingMethods?.()
        && !["addSalesNotes", "addProductionNotes", "addArtNotes"].some(key => String(order[key] || "").trim());
    }
  }
  if (!recoveringFrame || (route && route[1] !== expectedOrderId)) return false;
  const editorControls = document.querySelectorAll('[ng-click="saveOrder();"], [ng-click="editModeOff();"], [ng-model*="addSalesNotes"], [ng-model*="addProductionNotes"], [ng-model*="addArtNotes"]');
  if ([...editorControls].some(visible)) return false;
  return !anchors.length || [...document.querySelectorAll('[ng-click="editModeOn();"]')].some(visible);
}
