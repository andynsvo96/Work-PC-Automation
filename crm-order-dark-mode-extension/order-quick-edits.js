// MAIN world, so the shortcuts can use the native Angular order controls.
(() => {
  "use strict";
  const editor = CRMAllOrdersPage;
  const options = { left: "Left Chest", right: "Right Chest", zipper: "Zipper", pants: "Pants" };
  let controls = new Map();
  const artworkControls = new Map();
  let openMenu;
  let status;
  let approvalCheckbox;
  let salesReviewedButton;
  let applying = false;
  let queued = false;
  let sequence = 0;

  function closeMenu(restoreFocus = false) {
    if (!openMenu) return;
    openMenu.menu.hidden = true;
    openMenu.toggle.setAttribute("aria-expanded", "false");
    if (restoreFocus) openMenu.toggle.focus();
    openMenu = null;
  }

  function setStatus(node, message, tone) {
    if (!node.isConnected) return;
    node.textContent = message;
    node.dataset.tone = tone;
  }

  async function apply(run, message = "Applying Quick Edit…") {
    if (applying) return;
    applying = true;
    closeMenu(true);
    schedule();
    status?.remove();
    const node = status = document.createElement("div");
    node.className = "crm-order-quick-status";
    node.setAttribute("role", "status");
    document.querySelector("#view-orders-index")?.append(node);
    setStatus(node, message, "working");
    try {
      setStatus(node, await run(), "success");
    } catch (error) {
      setStatus(node, error.message, "review");
    } finally {
      applying = false;
      schedule();
    }
  }

  function createControl(row, heading) {
    const wrapper = document.createElement("div");
    wrapper.className = "crm-order-quick-edits";
    wrapper.setAttribute("data-crm-order-menu-control", "");
    const toggle = document.createElement("button");
    toggle.className = "crm-order-quick-toggle";
    toggle.type = "button";
    toggle.textContent = "↓";
    toggle.title = "Quick Edits";
    toggle.setAttribute("aria-label", "Quick Edits");
    toggle.setAttribute("aria-expanded", "false");
    const menu = document.createElement("div");
    menu.className = "crm-order-quick-options";
    menu.id = `crm-order-quick-options-${++sequence}`;
    menu.hidden = true;
    toggle.setAttribute("aria-controls", menu.id);
    const buttons = {};
    for (const [action, label] of Object.entries(options)) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.addEventListener("click", event => {
        if (event.isTrusted) void apply(() => editor.quickEdit(row, action));
      });
      menu.append(button);
      buttons[action] = button;
    }
    const control = { heading, wrapper, toggle, menu, buttons };
    toggle.addEventListener("click", () => {
      const wasOpen = openMenu === control;
      closeMenu();
      if (wasOpen) return;
      openMenu = control;
      menu.hidden = false;
      toggle.setAttribute("aria-expanded", "true");
    });
    wrapper.append(toggle, menu);
    heading.prepend(wrapper);
    return control;
  }

  function createArtworkControl(row, anchor) {
    const wrapper = document.createElement("div");
    wrapper.className = "crm-order-artwork-quick-edits";
    wrapper.setAttribute("data-crm-order-menu-control", "");
    wrapper.setAttribute("role", "group");
    wrapper.setAttribute("aria-label", "Artwork instructions");
    const control = { wrapper, inputs: {} };
    for (const [name, title] of Object.entries(editor.artworkFields)) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.addEventListener("click", event => {
        // Keep the displayed value tied to CRM until the native save completes.
        event.preventDefault();
        if (event.isTrusted) void apply(() => editor.quickEdit(row, name, input.checked));
      });
      label.append(input, title);
      wrapper.append(label);
      control.inputs[name] = input;
    }
    anchor.before(wrapper);
    return control;
  }

  function syncArtwork(row) {
    const state = editor.artworkQuickEditState(row);
    if (!state) return false;
    let control = artworkControls.get(row);
    if (!control) {
      control = createArtworkControl(row, state.anchor);
      artworkControls.set(row, control);
    } else if (control.wrapper.nextElementSibling !== state.anchor) {
      state.anchor.before(control.wrapper);
    }
    for (const [name, input] of Object.entries(control.inputs)) {
      const available = Object.hasOwn(state.values, name);
      const disabled = !available || applying || state.disabled;
      if (input.parentElement.hidden === available) input.parentElement.hidden = !available;
      if (input.disabled !== disabled) input.disabled = disabled;
      input.checked = available && state.values[name];
    }
    return true;
  }

  function syncArtworkApproval() {
    const state = editor.artworkApprovalControl();
    if (!state) {
      approvalCheckbox?.remove();
      return;
    }
    if (!approvalCheckbox) {
      approvalCheckbox = document.createElement("input");
      approvalCheckbox.type = "checkbox";
      approvalCheckbox.className = "crm-order-artwork-approval";
      approvalCheckbox.setAttribute("aria-label", "Artwork Auto Approved");
      approvalCheckbox.setAttribute("data-crm-order-menu-control", "");
      approvalCheckbox.addEventListener("click", event => {
        event.preventDefault();
        if (event.isTrusted) void apply(() => editor.quickEdit(null, "artworkApproval", approvalCheckbox.checked),
          "Saving artwork approval…");
      });
    }
    if (state.anchor.previousElementSibling !== approvalCheckbox) state.anchor.before(approvalCheckbox);
    const disabled = applying || state.disabled;
    if (approvalCheckbox.disabled !== disabled) approvalCheckbox.disabled = disabled;
    approvalCheckbox.checked = state.checked;
  }

  function syncSalesReviewed() {
    const state = editor.salesReviewedControl();
    if (!state) {
      salesReviewedButton?.remove();
      return;
    }
    if (!salesReviewedButton) {
      salesReviewedButton = document.createElement("button");
      salesReviewedButton.type = "button";
      salesReviewedButton.className = "btn btn-primary crm-order-sales-reviewed";
      salesReviewedButton.textContent = "✓";
      salesReviewedButton.title = "Apply Sales Reviewed";
      salesReviewedButton.setAttribute("aria-label", salesReviewedButton.title);
      salesReviewedButton.setAttribute("data-crm-order-menu-control", "");
      salesReviewedButton.addEventListener("click", event => {
        if (event.isTrusted) void apply(() => editor.applySalesReviewed(salesReviewedButton.nextElementSibling),
          "Applying Sales Reviewed…");
      });
    }
    if (state.toggle.previousElementSibling !== salesReviewedButton) state.toggle.before(salesReviewedButton);
    const disabled = applying || state.disabled;
    if (salesReviewedButton.disabled !== disabled) salesReviewedButton.disabled = disabled;
  }

  function sync() {
    queued = false;
    syncArtworkApproval();
    syncSalesReviewed();
    const next = new Map();
    const artworkRows = new Set();
    for (const row of document.querySelectorAll(editor.quickEditRowSelector)) {
      if (syncArtwork(row)) artworkRows.add(row);
      const location = editor.quickEditLocation(row);
      if (!location) continue;
      // CRM renders a transfer-only card and a regular card for the same area.
      const heading = [...row.querySelectorAll(":scope > .panel > :has(+ .printarea)")]
        .find(node => node.getClientRects().length);
      if (!heading) continue;
      let control = controls.get(row);
      if (control?.heading !== heading || !control.wrapper.isConnected) control = createControl(row, heading);
      const disabled = { left: location === "left", right: location === "right", pants: location !== "front" };
      if (control.toggle.disabled !== applying) control.toggle.disabled = applying;
      for (const [action, button] of Object.entries(control.buttons)) {
        if (button.disabled !== Boolean(disabled[action])) button.disabled = Boolean(disabled[action]);
      }
      next.set(row, control);
    }
    for (const [row, control] of controls) {
      if (next.get(row) === control) continue;
      if (openMenu === control) closeMenu();
      control.wrapper.remove();
    }
    controls = next;
    for (const [row, control] of artworkControls) {
      if (artworkRows.has(row)) continue;
      control.wrapper.remove();
      artworkControls.delete(row);
    }
  }

  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(sync);
  }

  document.addEventListener("click", event => {
    if (openMenu && !openMenu.wrapper.contains(event.target)) closeMenu();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && openMenu) {
      event.preventDefault();
      closeMenu(true);
    }
  });
  function routeChanged() {
    status?.remove();
    closeMenu();
    schedule();
  }
  window.addEventListener("hashchange", routeChanged);
  window.addEventListener("popstate", routeChanged);
  new MutationObserver(schedule).observe(document, { subtree: true, childList: true, characterData: true,
    attributes: true, attributeFilter: ["class", "hidden", "disabled", "aria-disabled"] });
  schedule();
})();
