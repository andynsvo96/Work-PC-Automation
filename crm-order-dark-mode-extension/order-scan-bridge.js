// Read-only transport. No work is performed until a picker requests order data.
for (const [name, read] of [
  ["products", CRMOrderScanReader.stockProducts],
  ["due-date", CRMOrderScanReader.stockDueDate],
]) {
  document.addEventListener(`crm-stock-${name}-request`, event => {
    if (!CRMOrderScanReader.routeOrderId()) return;
    let result;
    try { result = { scan: read() }; }
    catch (error) { result = { error: error.message }; }
    document.dispatchEvent(new CustomEvent(`crm-stock-${name}-response`, {
      detail: JSON.stringify({ id: event.detail, ...result })
    }));
  });
}
