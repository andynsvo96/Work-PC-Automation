// The v2 bridge is limited to the local Automation app and queues a single
// CRM order without reading or storing the app PIN.

export const LOCAL_AUTOMATION_ENDPOINT = "http://127.0.0.1:5123";
export const LOCAL_BRIDGE_STATUS_ENDPOINT = `${LOCAL_AUTOMATION_ENDPOINT}/api/extension/bridge/status`;
export const LOCAL_BRIDGE_PROTOCOL = "automation.chrome-extension.bridge/v2";
const LOCAL_ORDER_PROCESS_BASE = `${LOCAL_AUTOMATION_ENDPOINT}/api/extension/bridge/process-order`;
export const LOCAL_ORDER_PROCESS_STATUS_ENDPOINT = `${LOCAL_ORDER_PROCESS_BASE}/status`;
export const LOCAL_MANUAL_ORDER_PROCESS_ENDPOINT = `${LOCAL_ORDER_PROCESS_BASE}/manual`;
// An older app must reject selected copyright requests, never interpret them
// as the legacy whole-order cancellation action.
export const LOCAL_COPYRIGHT_DESIGNS_ENDPOINT = `${LOCAL_MANUAL_ORDER_PROCESS_ENDPOINT}/copyright-designs`;
export const LOCAL_EMBROIDERY_PRINT_METHOD_ENDPOINT = `${LOCAL_MANUAL_ORDER_PROCESS_ENDPOINT}/embroidery-print-method`;
export const LOCAL_STOCK_ISSUE_ENDPOINT = LOCAL_MANUAL_ORDER_PROCESS_ENDPOINT + "/stock-issue";
const EMBROIDERY_REACHOUTS = new Set(["oversize_emb_to_hdd", "complicated_emb_to_hdd", "complicated_emb_feedback"]);
const REQUEST_TIMEOUT_MS = 2500;
const QUEUE_REQUEST_TIMEOUT_MS = 20000;

async function bridgeFetch(endpoint, options = {}, readOnly = false) {
  const controller = new AbortController();
  const isPost = options.method === "POST";
  const isQueueRequest = isPost && !readOnly;
  const timeout = setTimeout(
    () => controller.abort(),
    isPost ? QUEUE_REQUEST_TIMEOUT_MS : REQUEST_TIMEOUT_MS
  );
  try {
    const response = await fetch(endpoint, {
      cache: "no-store",
      credentials: "omit",
      ...options,
      signal: controller.signal
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload) {
      const error = new Error((payload && payload.message) || "Local Automation app rejected the request.");
      error.status = response.status;
      throw error;
    }
    return payload;
  } catch (error) {
    if (controller.signal.aborted) {
      const timeoutError = new Error(isQueueRequest
        ? "The Automation app has not confirmed this request yet. The task may already be queued. Check the Automation queue before trying again."
        : "Could not reach the local Automation app in time.");
      timeoutError.name = "AbortError";
      throw timeoutError;
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

export async function getLocalBridgeStatus() {
  try {
    const payload = await bridgeFetch(LOCAL_BRIDGE_STATUS_ENDPOINT, { method: "GET" });
    if (payload.success !== true || payload.protocol !== LOCAL_BRIDGE_PROTOCOL) {
      throw new Error((payload && payload.message) || "Local app returned an unsupported bridge response.");
    }
    return {
      enabled: true,
      connected: true,
      endpoint: LOCAL_AUTOMATION_ENDPOINT,
      protocol: payload.protocol,
      message: payload.message
    };
  } catch (error) {
    const timedOut = error && error.name === "AbortError";
    return {
      enabled: true,
      connected: false,
      endpoint: LOCAL_AUTOMATION_ENDPOINT,
      message: timedOut
        ? "Could not reach the local Automation app in time."
        : "Local Automation app is not reachable. Start it, then try again."
    };
  }
}

export async function startLocalManualOrderProcessing(orderId, automation, reason = "", structuredData = {}) {
  const copyright = automation === "copyright_cancel";
  const embroidery = EMBROIDERY_REACHOUTS.has(automation);
  const endpoint = embroidery ? LOCAL_EMBROIDERY_PRINT_METHOD_ENDPOINT
    : copyright ? LOCAL_COPYRIGHT_DESIGNS_ENDPOINT : LOCAL_MANUAL_ORDER_PROCESS_ENDPOINT;
  try {
    return await bridgeFetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        order_id: String(orderId || ""),
        automation: String(automation || ""),
        reason: String(reason || ""),
        days: structuredData.days,
        colors: structuredData.colors,
        sizes: structuredData.sizes,
        product: structuredData.product,
        products: structuredData.products,
        designs: structuredData.designs,
        print_method: structuredData.print_method,
        sleeves: structuredData.sleeves,
        ink_price: structuredData.ink_price,
        embroidery_price: structuredData.embroidery_price,
        reverse_price: structuredData.reverse_price,
        issues: structuredData.issues,
        preview_id: structuredData.preview_id
      })
    });
  } catch (error) {
    if (embroidery && [401, 404, 405, 503].includes(error.status)) {
      throw new Error("Restart the local Automation app to load embroidery print-method changes, then try again. No embroidery task was queued.");
    }
    if (copyright && [401, 404, 405, 503].includes(error.status)) {
      throw new Error("Restart the local Automation app to load copyright design selection, then try again. No copyright task was queued.");
    }
    throw error;
  }
}

export async function readLocalStockIssue(orderId, operation, { issues, scan_id } = {}) {
  try {
    return await bridgeFetch(LOCAL_STOCK_ISSUE_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ order_id: String(orderId || ""), operation, issues, scan_id })
    }, true);
  } catch (error) {
    if ([401, 404, 405, 503].includes(error.status)) {
      throw new Error("Restart the local Automation app to load the Stock Issue popup.");
    }
    throw error;
  }
}

export async function getLocalOrderProcessingStatus(orderId = "", taskId = "") {
  const query = new URLSearchParams();
  if (orderId) query.set("order_id", String(orderId));
  if (taskId) query.set("task_id", String(taskId));
  const endpoint = LOCAL_ORDER_PROCESS_STATUS_ENDPOINT + (query.size ? `?${query}` : "");
  return bridgeFetch(endpoint, {
    method: "GET"
  });
}
