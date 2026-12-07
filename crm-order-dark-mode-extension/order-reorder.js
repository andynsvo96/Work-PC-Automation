// MAIN world so the native editor and saved order can be checked in the CRM frame.
(() => {
  "use strict";
  const statsSelector = "#order-info-panel research-prior-orders-button";
  const historyPanelSelector = "#order-form-prior-orders";
  const historyCardSelector = `${historyPanelSelector} .research-prior-orders-list-order`;
  const relatedSelector = "#order-design-details .relatedOrders a[href]";
  const historySelector = `${historyCardSelector} > div:first-child > div > strong > a[href]`;
  const oppositePrintMethods = new Map([
    ["/img/printMethods/scr.png", "HD Digital"],
    ["/img/printMethods/hdd.png", "Screenprinting"],
  ]);
  const historyMethodSelector = `${historyCardSelector} > div:first-child > div > span[ng-repeat="method in STATICS.printMethods;"] > img:is(${
    [...oppositePrintMethods.keys()].map(path => `[ng-src="${path}"]`).join(", ")
  })`;
  const historyDesignRow = ".research-prior-orders-list-design";
  const historyDesignSelector = `${historyCardSelector} ${historyDesignRow} > div:first-child > strong`;
  const historyDesignCount = 'ng-pluralize[count="order.orderDesigns.length"]';
  const historyRetryMs = 500;
  const historyStartupMs = 30000;
  const artSelector = "#order-notes-art-notes";
  const approvalSelector = `${artSelector} artwork-auto-approval`;
  const addNoteField = 'textarea[ng-model="order.getResource().addArtNotes"]';
  const dialogSelector = '.modal, [role="dialog"], [role="alertdialog"], .modal-dialog, .ngdialog-content';
  const visible = node => Boolean(node?.getClientRects().length && getComputedStyle(node).visibility === "visible");
  const enabled = node => node && !node.disabled && !node.hasAttribute("disabled") && node.getAttribute("aria-disabled") !== "true";
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const clean = text => String(text || "").replace(/\s+/g, " ").trim();
  let current;
  let timer;

  function orderId(url) {
    const path = /^\/app\/?$/.test(url.pathname) ? url.hash.replace(/^#!?\/?/, "/").split("?")[0] : url.pathname;
    return path.match(/^\/order\/(\d{7})\/?$/)?.[1] || "";
  }

  function linkedOrder(link) {
    const id = clean(link.textContent).match(/^#(\d{7})$/)?.[1];
    if (!id) return "";
    try {
      const url = new URL(link.href, location.href);
      return url.origin === location.origin && orderId(url) === id ? id : "";
    } catch (_) { return ""; }
  }

  function historyCardOrder(card) {
    const links = [...card.querySelectorAll(historySelector)].filter(visible);
    return links.length === 1 ? linkedOrder(links[0]) : "";
  }

  function historyDesignSource(heading) {
    const row = heading.closest(historyDesignRow);
    const card = row.closest(historyCardSelector);
    const counts = card.querySelectorAll(historyDesignCount);
    const rows = [...card.querySelectorAll(historyDesignRow)];
    const count = clean(counts[0]?.textContent).match(/^(\d+) Design Tabs?$/)?.[1];
    if (counts.length !== 1 || Number(count) !== rows.length ||
        rows.some(candidate => candidate.parentElement !== row.parentElement)) return null;
    const id = historyCardOrder(card);
    return id ? { id, tabNumber: rows.indexOf(row) + 1 } : null;
  }

  function view(needsEditor = true) {
    const id = orderId(location);
    if (current?.id !== id) {
      current?.status?.remove();
      current = id ? { id, historyStartupUntil: Date.now() + historyStartupMs } : null;
    }
    const root = document.getElementById("view-orders-index");
    if (!current || !root || !window.angular?.element) return null;
    let scope;
    try { scope = window.angular.element(root).scope(); } catch (_) { return null; }
    for (let hops = 0; scope && hops < 12; hops++, scope = scope.$parent) {
      const resource = scope.order?.getResource?.();
      if (String(resource?.id) === id && (!needsEditor || typeof scope.saveOrder === "function")) {
        return { state: current, root, scope, resource };
      }
    }
    return null;
  }

  function status(state, message, tone) {
    const ctx = view(false);
    if (ctx?.state !== state) return;
    if (!state.status?.isConnected) {
      state.status = document.createElement("div");
      state.status.className = "crm-order-reorder-status";
      state.status.setAttribute("role", "status");
      ctx.root.append(state.status);
    }
    if (state.status.textContent !== message) state.status.textContent = message;
    state.status.dataset.tone = tone;
  }

  function historyRequested(ctx) {
    return ctx.scope.showPriorOrders === true || ctx.root.classList.contains("showPriorOrders") ||
      visible(ctx.root.querySelector(historyPanelSelector));
  }

  function requestHistory(ctx) {
    if (historyRequested(ctx)) return true;
    const stats = ctx.root.querySelector(statsSelector);
    if (!visible(stats) || !enabled(stats)) return false;
    if (document.querySelector(".crm-order-picker-toolbar")) return true;
    const now = Date.now();
    if (now >= (ctx.state.nextHistoryClick || 0)) {
      ctx.state.nextHistoryClick = now + historyRetryMs;
      stats.click();
    }
    return true;
  }

  function sync() {
    timer = null;
    const ctx = view(false);
    if (!current || current.autoOpened) return;
    if (ctx) {
      if (visible(ctx.root.querySelector(historyPanelSelector))) {
        current.autoOpened = true;
        return;
      }
      requestHistory(ctx);
    }
    // CRM can finish linking the control without changing the DOM. A click
    // only counts after the panel is visible, and a native open in progress
    // must settle before another toggle.
    if (Date.now() < current.historyStartupUntil) timer = setTimeout(sync, historyRetryMs);
  }

  function schedule() {
    if (timer == null) timer = setTimeout(sync, 60);
  }

  async function copyOrderNumber(id) {
    try {
      await navigator.clipboard.writeText(id);
      return true;
    } catch (_) {
      // Embedded order pages can have clipboard access restricted by the frame.
      const focused = document.activeElement;
      const input = document.createElement("textarea");
      input.value = id;
      input.setAttribute("readonly", "");
      input.style.cssText = "position:fixed;left:-9999px;top:0";
      document.body.append(input);
      try {
        input.select();
        return document.execCommand("copy");
      } catch (_) {
        return false;
      } finally {
        input.remove();
        focused?.focus({ preventScroll: true });
      }
    }
  }

  async function findInHistory(ctx, link, previousId, copied) {
    const { state } = ctx;
    const search = state.search = {};
    ctx.root.querySelectorAll(".crm-order-reorder-match").forEach(node => node.classList.remove("crm-order-reorder-match"));
    if (!requestHistory(ctx)) {
      status(state, "Customer order history is unavailable for this order.", "review");
      return;
    }
    status(state, `Finding #${previousId} in customer history…`, "working");
    const until = Date.now() + 12000;
    while (Date.now() < until) {
      const latest = view(false);
      if (latest?.state !== state || state.search !== search) return;
      requestHistory(latest);
      const matches = [...latest.root.querySelectorAll(historySelector)]
        .filter(candidate => visible(candidate) && linkedOrder(candidate) === previousId);
      if (matches.length === 1) {
        state.autoOpened = true;
        const [match] = matches;
        link.classList.add("crm-order-reorder-match");
        match.classList.add("crm-order-reorder-match");
        match.scrollIntoView({ block: "center", inline: "nearest" });
        match.focus({ preventScroll: true });
        const didCopy = await copied;
        if (state.search === search && !state.saving) {
          const feedback = didCopy ? "Copied to clipboard." : "Clipboard copy failed.";
          const action = view(false)?.scope.editMode ? "draft a reorder note for the selected tab" : "save an exact reorder";
          status(state, `Found #${previousId}. ${feedback} Select it in customer history to ${action}.`, "success");
        }
        return;
      }
      await wait(150);
    }
    if (state.search === search) status(state, `Couldn't locate a unique #${previousId} in customer history.`, "review");
  }

  function nativeButton(ctx, action) {
    const controls = [...ctx.root.querySelectorAll(`#main-header button[ng-click="${action}();"]`)].filter(visible);
    return controls.length === 1 && enabled(controls[0]) ? controls[0] : null;
  }

  function approved(ctx) {
    return [...ctx.root.querySelectorAll(`${approvalSelector} .approval-success[ng-show]`)]
      .some(node => visible(node) && clean(node.textContent) === "YES");
  }

  function artHistory(ctx) {
    const template = document.createElement("template");
    template.innerHTML = String(ctx.resource.artNotes || "").replace(/<br\b[^>]*>/gi, "\n").replace(/<[^>]*>/g, " ");
    return template.content.textContent;
  }

  function busy(ctx) {
    const { scope } = ctx;
    return scope.UIBlocked || scope.saving || scope.savingOrder || scope.fileUploading || scope.isGettingShippingMethods?.();
  }

  function checkEditor(ctx) {
    if ([...document.querySelectorAll(dialogSelector)].some(visible)) throw Error("Review the open CRM dialog.");
    if (window.CRMAllOrdersPage?.ownsEditor(ctx.state.id) || window.__crmAllTabsHasPendingChanges?.()) {
      throw Error("Finish the pending All Orders or All Tabs edits first.");
    }
    if (sessionStorage.getItem(`crm-order-process-active:${ctx.state.id}`) ||
        sessionStorage.getItem(`crm-order-all-request:${ctx.state.id}`)) {
      throw Error("Wait for the active order automation to finish.");
    }
  }

  async function waitForOrder(state, ready, timeoutMessage) {
    const until = Date.now() + 20000;
    while (Date.now() < until) {
      const ctx = view();
      if (current !== state) throw Error("The current order changed.");
      if (ctx && ready(ctx)) return ctx;
      await wait(150);
    }
    throw Error(timeoutMessage);
  }

  function setNote(input, value) {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function editableArtNote(ctx) {
    const inputs = [...ctx.root.querySelectorAll(`${artSelector} ${addNoteField}`)].filter(visible);
    return inputs.length === 1 && enabled(inputs[0]) && !inputs[0].readOnly ? inputs[0] : null;
  }

  function draftReorder(ctx, { id, tabNumber: sourceTab }) {
    const { scope, resource, state } = ctx;
    state.search = null;
    try {
      checkEditor(ctx);
      if (busy(ctx)) throw Error("CRM is busy. Wait for the current action to finish.");
      const index = scope.activeDesignIndex;
      const design = Number.isInteger(index) && resource.designs?.[index];
      if (!design || String(design.crudAction).toLowerCase() === "d") {
        throw Error("Select a design tab on the current order before drafting a reorder note.");
      }
      const input = editableArtNote(ctx);
      const draft = input?.value;
      const modelDraft = String(resource.addArtNotes || "");
      // Angular trims the ends of textarea input before updating the model.
      if (!input || (draft !== modelDraft && draft.trim() !== modelDraft)) {
        throw Error("Review the Art Notes draft and choose an editable Art Notes option.");
      }

      const source = sourceTab ? `${id} tab ${sourceTab}` : id;
      const exact = `Tab ${index + 1} is an EXACT reorder of ${source}`;
      const similar = `Tab ${index + 1} is a SIMILAR reorder of ${source}`;
      const lines = draft.split("\n");
      const existing = lines.findIndex(line => line === exact || line === similar);
      const note = lines[existing] === exact ? similar : exact;
      let next;
      if (existing >= 0) {
        lines[existing] = note;
        next = lines.join("\n");
      } else {
        const separator = draft && !draft.endsWith("\n") ? "\n" : "";
        next = `${draft}${separator}${note}`;
      }
      setNote(input, next);
      const updatedDraft = String(resource.addArtNotes || "");
      if (input.value !== next || (updatedDraft !== next && updatedDraft !== next.trim())) {
        if (input.isConnected && input.value === next) setNote(input, draft);
        throw Error("CRM did not accept the Art Notes draft.");
      }
      status(state, `${note}. Draft updated. Click Save Order when ready.`, "success");
    } catch (error) {
      status(state, error.message, "review");
    }
  }

  function stageReorder(ctx, draft, note, needsNote, autoApprove) {
    const input = editableArtNote(ctx);
    const checkbox = ctx.root.querySelector(`${approvalSelector} input[type="checkbox"][ng-model$=".artworkAutoApproval"]`);
    const needsApproval = autoApprove && !approved(ctx);
    const save = nativeButton(ctx, "saveOrder");
    if (!save) throw Error("CRM's Save Order button is unavailable.");
    if (needsNote && (!input || input.value !== draft)) throw Error("Review the Art Notes draft and choose an editable Art Notes option.");
    if (needsApproval && (!visible(checkbox) || !enabled(checkbox) || checkbox.checked)) {
      throw Error("CRM's Artwork Auto Approved checkbox is unavailable.");
    }
    const next = needsNote ? (draft.trim() ? `${draft}\n${note}` : note) : draft;
    try {
      if (needsNote) setNote(input, next);
      if (String(ctx.resource.addArtNotes || "") !== next) throw Error("CRM did not accept the Art Notes draft.");
      if (needsApproval) checkbox.click();
      if (autoApprove && (!approved(ctx) || (visible(checkbox) && !checkbox.checked))) {
        throw Error("CRM did not show Artwork Auto Approved as YES.");
      }
      checkEditor(ctx);
      if (!enabled(save) || !visible(save) || busy(ctx) || view()?.resource !== ctx.resource) throw Error("CRM's editor changed before saving.");
    } catch (error) {
      if (needsNote && input.isConnected && input.value === next) setNote(input, draft);
      if (needsApproval && checkbox?.checked && visible(checkbox) && enabled(checkbox)) checkbox.click();
      throw error;
    }
    return save;
  }

  function saveErrors() {
    return new Map([...document.querySelectorAll(".alert-danger, .alert-error, .toast-error, .validation-summary-errors")]
      .filter(visible).map(node => [node, clean(node.textContent)]));
  }

  async function saveReorder(ctx, { id, tabNumber }, printMethod) {
    const { state } = ctx;
    const source = tabNumber ? `${id} tab ${tabNumber}` : id;
    const autoApprove = !printMethod;
    const kind = autoApprove ? "Exact" : "Similar";
    const description = `reorder of #${source}`;
    const outcome = autoApprove ? " with Artwork Auto Approved" : ` for ${printMethod}`;
    const methodChange = `1. Print method is now ${printMethod}`;
    const note = autoApprove
      ? `This is an EXACT reorder of ${source}. Please save old files in THIS order’s folder. ARTIST CAN APPROVE WHEN FINISHED. Do not send proof to customer.`
      : `This is a SIMILAR reorder of ${id}\n${methodChange}`;
    const hasNote = (text, expected = note) =>
      (autoApprove ? clean(text) : text.split(/\r?\n/).map(clean).join("\n")).includes(expected);
    state.saving = true;
    state.search = null;
    let submitted = false;
    try {
      checkEditor(ctx);
      if (busy(ctx)) throw Error("CRM is busy. Wait for the current action to finish.");
      const before = artHistory(ctx);
      const beforeText = clean(before);
      const legacyNote = `Similar to ${id}\n${methodChange}`;
      const expectedNote = printMethod && hasNote(before, legacyNote) ? legacyNote : note;
      const noteSaved = hasNote(before, expectedNote);
      if (noteSaved && (!autoApprove || approved(ctx)) && !ctx.scope.editMode) {
        status(state, `${kind} ${description} is already saved${outcome}.`, "success");
        return;
      }
      status(state, `Saving ${kind.toLowerCase()} ${description}${outcome}…`, "working");
      if (!ctx.scope.editMode) {
        const edit = nativeButton(ctx, "editModeOn");
        if (!edit) throw Error("CRM's Edit Order button is unavailable.");
        edit.click();
        ctx = await waitForOrder(state, latest => {
          checkEditor(latest);
          return latest.scope.editMode && !busy(latest) && nativeButton(latest, "saveOrder");
        }, "CRM did not open a ready order editor.");
      }
      if (clean(artHistory(ctx)) !== beforeText) throw Error("The Art Notes history changed while opening the editor.");
      const draft = String(ctx.resource.addArtNotes || "");
      const save = stageReorder(ctx, draft, note, !noteSaved && !hasNote(draft), autoApprove);
      const earlierErrors = saveErrors();
      submitted = true;
      save.click();
      let verifiedResource;
      await waitForOrder(state, latest => {
        if ([...document.querySelectorAll(dialogSelector)].some(visible) ||
            [...saveErrors()].some(([node, message]) => message && earlierErrors.get(node) !== message)) {
          throw Error("CRM showed a dialog or error after Save Order.");
        }
        if (latest.scope.editMode || busy(latest)) return false;
        const saved = artHistory(latest);
        const savedText = clean(saved);
        const verified = !latest.resource.addArtNotes && (!autoApprove || approved(latest)) && hasNote(saved, expectedNote) &&
          (!beforeText || savedText.includes(beforeText)) && (!draft.trim() || savedText.includes(clean(draft)));
        const stable = verified && latest.resource === verifiedResource;
        verifiedResource = verified ? latest.resource : null;
        return stable;
      }, autoApprove ? "CRM did not confirm both the saved Art Note and Artwork Auto Approved."
        : "CRM did not confirm the saved Art Note.");
      status(state, `Saved ${kind.toLowerCase()} ${description}${outcome}.`, "success");
    } catch (error) {
      state.needsReview = submitted;
      const suffix = submitted ? " Review this order in CRM before trying again." : "";
      status(state, error.message + suffix, "review");
    } finally {
      state.saving = false;
    }
  }

  document.addEventListener("click", event => {
    if (!event.isTrusted || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
        !(event.target instanceof Element)) return;
    const stats = event.target.closest(statsSelector);
    const control = event.target.closest(`${relatedSelector}, ${historySelector}, ${historyDesignSelector}, ${historyMethodSelector}`);
    if (!stats && !control) return;
    const related = control?.matches(relatedSelector);
    const ctx = view(!stats && !related);
    if (!ctx?.root.contains(control || stats)) return;
    if (stats) {
      if (enabled(stats) && !event.target.closest(".customer-notes-wrapper, a, button, input, textarea")) {
        if (historyRequested(ctx)) {
          ctx.state.autoOpened = true;
          ctx.state.search = null;
        }
        ctx.state.nextHistoryClick = Date.now() + historyRetryMs;
      }
      return;
    }
    const design = control.matches(historyDesignSelector);
    if (design && !/^PO:\s*\S/i.test(clean(control.textContent))) return;
    const printMethod = oppositePrintMethods.get(control.getAttribute("ng-src"));
    const card = printMethod && control.closest(historyCardSelector);
    const source = design ? historyDesignSource(control) : { id: card ? historyCardOrder(card) : linkedOrder(control) };
    if (!source?.id) {
      if (design && !ctx.state.saving) status(ctx.state, "Couldn't verify the design tab in customer history.", "review");
      if (printMethod && !ctx.state.saving) status(ctx.state, "Couldn't verify the source order in customer history.", "review");
      return;
    }
    if (source.id === ctx.state.id) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (related) {
      const copied = copyOrderNumber(source.id);
      if (!ctx.state.saving) void findInHistory(ctx, control, source.id, copied);
    } else if (!ctx.state.saving) {
      if (ctx.state.needsReview) {
        status(ctx.state, "Review the previous Save Order in CRM and refresh this tab before trying again.", "review");
      } else if (ctx.scope.editMode && !printMethod) {
        draftReorder(ctx, source);
      } else {
        void saveReorder(ctx, source, printMethod);
      }
    }
  }, true);

  window.__crmOrderReorderIsSaving = () => Boolean(current?.saving);
  new MutationObserver(schedule).observe(document, { subtree: true, childList: true,
    attributes: true, attributeFilter: ["class", "disabled", "aria-disabled", "hidden"] });
  window.addEventListener("hashchange", schedule);
  window.addEventListener("popstate", schedule);
  document.addEventListener("visibilitychange", schedule);
  schedule();
})();
