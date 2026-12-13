// Report 967 exposes some preview image URLs before their tiles enter the pane.
// Use those directly and let CRM handle previews that require visibility.
const CRM_REPORT_PRELOAD_KEY = "crmReport967Preload";
const CRM_REPORT_PREVIEW_BATCH_SIZE = 12;
const CRM_REPORT_PREVIEW_SCROLL_DELAY = 80;
const CRM_REPORT_PREVIEW_SETTLE_TIME = 10000;
const CRM_REPORT_PREVIEW_LOADING = '[aria-busy="true"], .loading-overlay, .lazyloading';
const CRM_REPORT_PREVIEW_DEFERRED = ["data-src", "data-original", "data-lazy-src"];

function crmReportPreviewRows(order) {
  const previews = [];
  for (let row = order.nextElementSibling; row?.matches("tr.image-preview"); row = row.nextElementSibling) {
    previews.push(row);
  }
  return previews;
}

function crmReportPreviewImages(preview) {
  return [...preview.querySelectorAll("img")].filter(image =>
    !image.closest('.loading-overlay, .spinner, [role="progressbar"]'));
}

function crmReportPreviewSource(image) {
  for (const attribute of CRM_REPORT_PREVIEW_DEFERRED) {
    const value = image.getAttribute(attribute)?.trim();
    if (!value) continue;
    try {
      const url = new URL(value, image.baseURI);
      if (["http:", "https:", "data:", "blob:"].includes(url.protocol)) return url.href;
    } catch (_error) {
      // A native tile can fill in its source later.
    }
  }
  return "";
}

function crmStartReportPreviewImages(order) {
  const previews = crmReportPreviewRows(order);
  let needsViewport = !previews.length;
  let inFlight = false;
  let updated = false;
  for (const preview of previews) {
    const images = crmReportPreviewImages(preview);
    if (!images.length) needsViewport = true;
    for (const image of images) {
      if (image.loading === "lazy") {
        image.loading = "eager";
        updated = true;
      }
      const source = crmReportPreviewSource(image);
      if (source && source !== image.src) {
        image.src = source;
        updated = true;
      }
      const picture = image.closest("picture");
      const sources = picture?.querySelectorAll("source[data-srcset]") ?? [];
      for (const responsive of [...sources, image]) {
        const srcset = responsive.getAttribute("data-srcset")?.trim();
        if (srcset && responsive.srcset !== srcset) {
          responsive.srcset = srcset;
          updated = true;
        }
      }
      if (!image.getAttribute("src") && !image.srcset &&
        !picture?.querySelector("source[srcset]")) needsViewport = true;
      else if (!image.complete) inFlight = true;
    }
  }
  return { needsViewport, inFlight, updated };
}

function crmReportPreviewTileState(preview) {
  const images = crmReportPreviewImages(preview);
  const loading = [...preview.querySelectorAll(CRM_REPORT_PREVIEW_LOADING)].some(element => {
    const style = getComputedStyle(element);
    return style.visibility !== "hidden" && Number(style.opacity) > 0 && element.getClientRects().length;
  });
  if (!images.length || loading) return "pending";

  let failed = false;
  for (const image of images) {
    const deferred = crmReportPreviewSource(image);
    if ((deferred && image.src !== deferred) || !image.complete ||
      !(image.currentSrc || image.getAttribute("src") || image.srcset)) return "pending";
    const srcset = image.getAttribute("data-srcset")?.trim();
    if (srcset && image.srcset !== srcset) return "pending";
    if (image.naturalWidth === 1) return "pending";
    if (!image.naturalWidth) failed = true;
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

function crmReportPreviewScrollers(table) {
  const scrollers = [];
  for (let parent = table.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
    // CRM can use a custom scrollbar with a programmatically scrollable
    // overflow:hidden pane nested inside the normal page viewport.
    if (parent.clientHeight && /^(auto|scroll|overlay|hidden)$/.test(getComputedStyle(parent).overflowY)
      && parent.scrollHeight > parent.clientHeight) scrollers.push(parent);
  }
  if (document.scrollingElement) scrollers.push(document.scrollingElement);
  return scrollers;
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

async function crmSweepReportPreviews(run, orders, onProgress) {
  const firstOrder = orders[0];
  const lastOrder = orders.at(-1);
  const first = crmReportPreviewRows(firstOrder)[0] ?? firstOrder;
  const last = () => crmReportPreviewRows(lastOrder).at(-1) ?? lastOrder;
  const { signal, scrollers } = run;
  const scroller = scrollers[0];
  if (!scroller || !first.isConnected || signal.aborted) return;
  const viewport = () => {
    let top = 0;
    let bottom = document.documentElement.clientHeight;
    for (const element of scrollers) {
      if (element === document.scrollingElement) continue;
      const edge = element.getBoundingClientRect().top + element.clientTop;
      top = Math.max(top, edge);
      bottom = Math.min(bottom, edge + element.clientHeight);
    }
    return { top, bottom };
  };
  let { top, bottom } = viewport();
  if (first.getBoundingClientRect().top >= top && last().getBoundingClientRect().bottom <= bottom) return;
  run.startScroll ??= scrollers.map(element => [element, element.scrollTop, element.scrollLeft]);
  first.scrollIntoView({ block: "start", inline: "nearest", behavior: "instant" });
  await crmReportPreviewDelay(signal, CRM_REPORT_PREVIEW_SCROLL_DELAY);
  ({ top, bottom } = viewport());
  const step = Math.floor((bottom - top) * 0.85);
  // Pass each viewport once with overlap. Wait for network requests after the
  // sweep so an early unresolved preview cannot hold the report near the top.
  while (step >= 25 && !signal.aborted && lastOrder.isConnected && last().getBoundingClientRect().bottom > bottom + 1) {
    const before = scroller.scrollTop;
    const lastBottom = last().getBoundingClientRect().bottom;
    scroller.scrollBy({ top: step, behavior: "instant" });
    if (scroller.scrollTop === before) return;
    await crmReportPreviewDelay(signal, CRM_REPORT_PREVIEW_SCROLL_DELAY);
    if (last().getBoundingClientRect().bottom >= lastBottom - 1) return;
    onProgress();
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
    this.jump.textContent = "Next unresolved order";
    this.jump.addEventListener("click", () => {
      const run = this.run;
      if (!run?.unresolved.length) return;
      const order = run.unresolved[run.nextFailure++ % run.unresolved.length];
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
    const scrollers = crmReportPreviewScrollers(table);
    const controller = new AbortController();
    const run = {
      controller, signal: controller.signal, scrollers, href: this.href,
      total: orders.length, failed: new Set(), unresolved: [], nextFailure: 0,
      ready: new Set(), startedAt: performance.now()
    };
    this.run = run;
    this.render();
    void this.preload(run, orders);
  }

  restoreScroll(run) {
    if (run.startScroll && run.href === location.href) {
      for (const [element, top, left] of run.startScroll) {
        if (element.isConnected) element.scrollTo({ top, left, behavior: "instant" });
      }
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
      const pending = new Set();
      const scan = (candidates = pending) => {
        for (const order of candidates) {
          const state = crmReportPreviewOrderState(order);
          if (state === "ready") run.ready.add(order);
          else if (state === "failed") run.failed.add(order);
          else continue;
          pending.delete(order);
        }
        this.render();
      };
      // Pace the starts without reserving a batch slot until each image loads.
      for (let offset = 0; offset < orders.length && !run.signal.aborted; offset += CRM_REPORT_PREVIEW_BATCH_SIZE) {
        const batch = orders.slice(offset, offset + CRM_REPORT_PREVIEW_BATCH_SIZE);
        for (const order of batch) {
          crmStartReportPreviewImages(order);
          pending.add(order);
        }
        await crmReportPreviewDelay(run.signal, 50);
        if (!run.signal.aborted) scan(batch);
      }
      if (run.signal.aborted) return;

      const native = [...pending].filter(order => {
        const { needsViewport, inFlight, updated } = crmStartReportPreviewImages(order);
        return needsViewport || !inFlight && !updated;
      });
      if (native.length) {
        run.sweeping = true;
        let lastScan = performance.now();
        await crmSweepReportPreviews(run, native, () => {
          if (performance.now() - lastScan < 500) return;
          lastScan = performance.now();
          scan();
        });
        this.restoreScroll(run);
        run.sweeping = false;
      }

      const maxWait = performance.now() + 40000;
      run.deadline = performance.now() + CRM_REPORT_PREVIEW_SETTLE_TIME;
      while (pending.size && !run.signal.aborted) {
        const previous = pending.size;
        scan();
        if (pending.size < previous) {
          run.deadline = Math.min(maxWait, performance.now() + CRM_REPORT_PREVIEW_SETTLE_TIME);
        }
        if (!pending.size || performance.now() >= run.deadline) break;
        await crmReportPreviewDelay(run.signal, 240);
      }
      if (run.signal.aborted) return;
      // A slow tile may have finished or replaced an earlier failed image
      // while the rest of the report was loading.
      run.ready.clear();
      run.failed.clear();
      for (const order of orders) {
        const state = crmReportPreviewOrderState(order);
        if (state === "ready") run.ready.add(order);
        else {
          run.unresolved.push(order);
          if (state === "failed") run.failed.add(order);
        }
      }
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
    this.jump.hidden = !run?.done || !run.unresolved.length;
    if (run) {
      const ready = run.ready.size;
      const checked = ready + run.failed.size;
      const remaining = run.total - checked;
      this.progress.max = run.total;
      this.progress.value = run.done ? run.total : checked;
      const elapsed = (performance.now() - run.startedAt) / 1000;
      const waitSeconds = run.deadline ? (run.deadline - performance.now()) / 1000 : Infinity;
      const seconds = Math.max(1, Math.ceil(Math.min(waitSeconds, remaining * elapsed / checked)));
      const eta = run.sweeping ? "Scanning report" : checked < 3 || elapsed < 1 || seconds > 60
        ? "Estimating…" : `~${seconds} sec left`;
      const errors = run.failed.size ? ` · ${run.failed.size} with image errors` : "";
      if (run.done) {
        const unverified = run.unresolved.length - run.failed.size;
        message = run.unresolved.length
          ? `${ready} of ${run.total} orders ready${errors}${unverified ? ` · ${unverified} unverified` : ""}`
          : `All ${run.total} orders ready`;
      } else if (remaining) {
        message = `Loading previews · ${ready} of ${run.total} ready${errors} · ${remaining} remaining · ${eta}`;
      } else {
        message = "Checking loaded previews…";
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
