// Report 967 uses native CRM preview tiles. Let CRM initiate its own image
// requests, including tiles that only start loading when they enter the pane.
const CRM_REPORT_PRELOAD_KEY = "crmReport967Preload";
const CRM_REPORT_PREVIEW_BATCH_SIZE = 6;
const CRM_REPORT_PREVIEW_TIMEOUT = 12000;
const CRM_REPORT_PREVIEW_LOADING = '[aria-busy="true"], .loading, .loading-overlay, .lazyloading';
const CRM_REPORT_PREVIEW_DEFERRED = ["data-src", "data-original", "data-lazy-src", "data-srcset"];

function crmReportPreviewRows(order) {
  const previews = [];
  for (let row = order.nextElementSibling; row?.matches("tr.image-preview"); row = row.nextElementSibling) {
    previews.push(row);
  }
  return previews;
}

function crmReportPreviewTileState(preview) {
  const images = [...preview.querySelectorAll("img")].filter(image =>
    !image.closest('.loading-overlay, .spinner, [role="progressbar"]'));
  const loading = [...preview.querySelectorAll(CRM_REPORT_PREVIEW_LOADING)].some(element => {
    const style = getComputedStyle(element);
    return style.visibility !== "hidden" && Number(style.opacity) > 0 && element.getClientRects().length;
  });
  if (!images.length || loading) return "pending";

  let failed = false;
  for (const image of images) {
    const source = image.currentSrc || image.getAttribute("src");
    if (!source || !image.complete) return "pending";
    for (const attribute of CRM_REPORT_PREVIEW_DEFERRED) {
      const deferred = image.getAttribute(attribute);
      if (!deferred) continue;
      try {
        if (attribute === "data-srcset" ? image.getAttribute("srcset") !== deferred
          : image.src !== new URL(deferred, image.baseURI).href) return "pending";
      } catch (_error) {
        return "failed";
      }
    }
    if (image.naturalWidth <= 1) failed = true;
  }
  return failed ? "failed" : "ready";
}

function crmReportPreviewOrderState(order) {
  const previews = crmReportPreviewRows(order);
  if (!previews.length) return "pending";
  const states = previews.map(crmReportPreviewTileState);
  if (states.includes("pending")) return "pending";
  return states.includes("failed") ? "failed" : "ready";
}

function crmReportPreviewScroller(table) {
  for (let parent = table.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
    if (parent.clientHeight && /^(auto|scroll|overlay)$/.test(getComputedStyle(parent).overflowY)
      && parent.scrollHeight > parent.clientHeight) return parent;
  }
  return document.scrollingElement;
}

function crmReportPreviewDelay(signal, delay) {
  return new Promise(resolve => {
    if (signal.aborted) return resolve();
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      resolve();
    };
    const timer = setTimeout(finish, delay);
    signal.addEventListener("abort", finish, { once: true });
  });
}

async function crmExposeReportPreview(run, order) {
  const previews = crmReportPreviewRows(order);
  const deferred = previews.flatMap(preview => [...preview.querySelectorAll('img[loading="lazy"]')]);
  for (const image of deferred) image.loading = "eager";

  const { scroller, signal } = run;
  const viewportHeight = scroller.clientHeight;
  if (viewportHeight < 40) return;
  const top = scroller === document.scrollingElement ? 0 : scroller.getBoundingClientRect().top;
  const margin = Math.min(64, Math.floor(viewportHeight / 5));
  const end = () => (crmReportPreviewRows(order).at(-1) ?? order).getBoundingClientRect().bottom;
  const orderTop = order.getBoundingClientRect().top;
  if (orderTop >= top + margin && end() <= top + viewportHeight - 12) return;
  const first = Math.max(0, scroller.scrollTop + orderTop - top - margin);
  const step = Math.floor(viewportHeight * 0.7);
  run.startScroll ??= scroller.scrollTop;
  for (let position = first; position < scroller.scrollHeight && !signal.aborted && order.isConnected; position += step) {
    scroller.scrollTo({ top: position, behavior: "instant" });
    // Give native scroll and intersection handlers time to discover this part
    // of the preview, including extra design tabs below a tall first tab.
    await crmReportPreviewDelay(signal, 120);
    if (end() <= top + viewportHeight - 12 ||
      scroller.scrollTop >= scroller.scrollHeight - viewportHeight - 1) return;
  }
}

class CrmReportPreviewPreload {
  constructor() {
    this.enabled = null;
    this.revision = 0;
    this.orders = [];
  }

  async loadPreference() {
    this.loadingPreference = true;
    try {
      chrome.storage.onChanged.addListener((changes, area) => {
        if (area !== "local" || !changes[CRM_REPORT_PRELOAD_KEY]) return;
        this.revision++;
        this.enabled = changes[CRM_REPORT_PRELOAD_KEY].newValue !== false;
        if (!this.enabled) this.stop();
        crmQueueRushListRefresh();
      });
      const revision = this.revision;
      const values = await chrome.storage.local.get(CRM_REPORT_PRELOAD_KEY);
      if (revision === this.revision) this.enabled = values[CRM_REPORT_PRELOAD_KEY] !== false;
    } catch (_error) {
      this.enabled ??= true;
    }
    crmQueueRushListRefresh();
  }

  createControls(eye, heading) {
    this.button = document.createElement("button");
    this.button.type = "button";
    this.button.id = "crm-list-preload-button";
    this.button.className = "btn btn-primary";
    this.button.setAttribute("aria-label", "Preload all previews");
    this.button.setAttribute("aria-controls", "crm-list-preload-status");
    this.button.innerHTML = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12m-4-4 4 4 4-4M4 16v4h16v-4"/></svg>';
    this.button.addEventListener("click", async () => {
      this.enabled = !this.enabled;
      this.optionAttempted = false;
      this.preferenceFailed = false;
      this.stop();
      this.render();
      crmQueueRushListRefresh();
      try {
        await chrome.storage.local.set({ [CRM_REPORT_PRELOAD_KEY]: this.enabled });
      } catch (_error) {
        this.preferenceFailed = true;
        this.render();
      }
    });
    this.panel = document.createElement("div");
    this.panel.id = "crm-list-preload-status";
    this.progress = document.createElement("progress");
    this.progress.setAttribute("aria-label", "Preview preload progress");
    this.status = document.createElement("span");
    this.jump = document.createElement("button");
    this.jump.type = "button";
    this.jump.textContent = "Next order needing attention";
    this.jump.addEventListener("click", () => {
      const run = this.run;
      if (!run?.failed.length) return;
      const order = run.failed[run.nextFailure++ % run.failed.length];
      order.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    });
    this.panel.append(this.progress, this.status, this.jump);
    eye.after(this.button);
    (eye.closest(".dashhead-titles") || heading).append(this.panel);
  }

  refresh(route, table, pane, heading) {
    const eye = heading?.querySelector("#crm-list-hide-issues-button");
    if (!/^\/report\/967\/?$/i.test(route) || !table || !eye) {
      this.stop();
      this.href = "";
      this.button?.remove();
      this.panel?.remove();
      return;
    }
    if (!this.loadingPreference) void this.loadPreference();
    if (this.enabled === null) return;
    if (this.button?.previousElementSibling !== eye) {
      this.button?.remove();
      this.panel?.remove();
      this.createControls(eye, heading);
    }
    if (this.href !== location.href) {
      this.stop();
      this.href = location.href;
      this.optionAttempted = false;
    }
    if (!this.enabled) return this.render();

    const controls = crmListPreviewControls(pane?.querySelector(CRM_LIST_IMAGE_FORM));
    if (!controls || !controls.inputs.every(input => input.checked)) {
      this.stop();
      this.render("Waiting for Design Previews and Customer Artwork");
      if (controls && !this.optionAttempted && !crmListPreviewIsDisabled(controls)) {
        this.optionAttempted = true;
        // Apply can reload the document. Avoid a reload loop if CRM declines
        // the preference change or the user turns previews off in this view.
        const guard = "crmReport967PreviewApply";
        try {
          if (Date.now() - Number(sessionStorage.getItem(guard)) < 30000) return;
          sessionStorage.setItem(guard, String(Date.now()));
          crmApplyListPreviewOptions(controls, true);
        } catch (_error) {
          this.render("Enable both preview types in Show Images & Sizes to continue");
        }
      }
      return;
    }
    this.optionAttempted = true;
    const orders = [...table.querySelectorAll(CRM_LIST_ORDER_ROW_SELECTOR)].filter(row => row.getClientRects().length);
    if (this.run && orders.length === this.orders.length &&
      orders.every((row, index) => row === this.orders[index])) return;
    this.stop();
    this.orders = orders;
    if (!orders.length) return this.render("Waiting for report orders");
    const scroller = crmReportPreviewScroller(table);
    if (!scroller) return this.render("Waiting for the report pane");
    const controller = new AbortController();
    const run = {
      controller, signal: controller.signal, scroller, href: this.href,
      total: orders.length, failed: [], nextFailure: 0, ready: new Set(), startedAt: performance.now()
    };
    this.run = run;
    this.render();
    void this.preload(run, orders);
  }

  restoreScroll(run) {
    if (run.startScroll !== undefined && run.href === location.href && run.scroller.isConnected) {
      run.scroller.scrollTo({ top: run.startScroll, behavior: "instant" });
    }
    delete run.startScroll;
  }

  stop() {
    if (!this.run) return;
    this.run.controller.abort();
    this.restoreScroll(this.run);
    this.run = null;
  }

  async preload(run, orders) {
    try {
      // Allow the initial report and native Apply to populate their rows.
      await crmReportPreviewDelay(run.signal, 350);
      for (let offset = 0; offset < orders.length && !run.signal.aborted; offset += CRM_REPORT_PREVIEW_BATCH_SIZE) {
        const batch = orders.slice(offset, offset + CRM_REPORT_PREVIEW_BATCH_SIZE);
        for (const order of batch) {
          if (run.signal.aborted) return;
          await crmExposeReportPreview(run, order);
        }
        const pending = new Set(batch);
        const deadline = performance.now() + CRM_REPORT_PREVIEW_TIMEOUT;
        while (pending.size && !run.signal.aborted) {
          for (const order of pending) {
            const state = crmReportPreviewOrderState(order);
            if (state === "ready") run.ready.add(order);
            else if (state === "failed" || performance.now() >= deadline) run.failed.push(order);
            else continue;
            pending.delete(order);
          }
          this.render();
          if (pending.size) await crmReportPreviewDelay(run.signal, 160);
        }
        if (this.run === run) this.render();
        await crmReportPreviewDelay(run.signal, 80);
      }
      if (run.signal.aborted) return;
      for (const order of run.ready) {
        if (crmReportPreviewOrderState(order) === "ready") continue;
        run.ready.delete(order);
        run.failed.push(order);
      }
      run.failed.sort((left, right) =>
        left.compareDocumentPosition(right) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1);
      this.restoreScroll(run);
      run.done = true;
      this.render();
    } catch (error) {
      if (this.run === run) {
        console.warn("CRM preview preload stopped", error.name);
        this.stop();
        this.render("Preload stopped · switch it off and on to retry");
      }
    } finally {
      this.restoreScroll(run);
    }
  }

  render(message = "") {
    if (!this.button) return;
    this.button.setAttribute("aria-pressed", String(this.enabled));
    this.button.title = this.enabled ? "Turn off preview preload" : "Turn on preview preload";
    const run = this.run;
    this.panel.hidden = !this.enabled && !this.preferenceFailed;
    this.progress.hidden = !run;
    this.jump.hidden = !run?.done || !run.failed.length;
    if (run) {
      const ready = run.ready.size;
      const checked = ready + run.failed.length;
      const remaining = run.total - checked;
      this.progress.max = run.total;
      this.progress.value = checked;
      const elapsed = (performance.now() - run.startedAt) / 1000;
      const seconds = Math.ceil(remaining * elapsed / checked);
      const eta = checked < 3 || elapsed < 1 ? "Estimating…"
        : seconds < 60 ? `~${seconds} sec left` : `~${Math.ceil(seconds / 60)} min left`;
      const review = run.failed.length ? ` · ${run.failed.length} need attention` : "";
      if (remaining) {
        message = `Loading previews · ${ready} of ${run.total} ready${review} · ${remaining} remaining · ${eta}`;
      } else if (!run.done) {
        message = "Checking loaded previews…";
      } else {
        message = review ? `${ready} of ${run.total} orders ready${review}` : `All ${run.total} orders ready`;
      }
    }
    if (this.preferenceFailed) message = `${message ? `${message} · ` : ""}Preference could not be saved`;
    if (this.status.textContent !== message) this.status.textContent = message;
  }
}

const crmReportPreviewPreload = new CrmReportPreviewPreload();

function crmRefreshReportPreviewPreload(route, table, pane, heading) {
  crmReportPreviewPreload.refresh(route, table, pane, heading);
}
