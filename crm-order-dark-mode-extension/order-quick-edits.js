// MAIN world, so a button can target the native Angular area that rendered it.
(() => {
  "use strict";
  const editor = CRMAllOrdersPage;
  const rowSelector = '#order-design-details .tab-pane.active [ng-repeat="(areaIndex, area) in design.printAreas"]';
  const options = { left: "Left Chest", right: "Right Chest", zipper: "Zipper", pants: "Pants" };
  let controls = new Map();
  let openMenu;
  let status;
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

  async function apply(row, action) {
    if (applying) return;
    applying = true;
    closeMenu(true);
    schedule();
    status?.remove();
    const node = status = document.createElement("div");
    node.className = "crm-order-quick-status";
    node.setAttribute("role", "status");
    document.querySelector("#view-orders-index")?.append(node);
    setStatus(node, "Applying Quick Edit…", "working");
    try {
      setStatus(node, await editor.quickEdit(row, action), "success");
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
        if (event.isTrusted) void apply(row, action);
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

  function sync() {
    queued = false;
    const next = new Map();
    for (const row of document.querySelectorAll(rowSelector)) {
      const location = editor.quickEditLocation(row);
      if (!location) continue;
      // CRM renders a transfer-only card and a regular card for the same area.
      const heading = [...row.querySelectorAll(":scope > .panel > :has(+ .printarea)")]
        .find(node => node.getClientRects().length);
      if (!heading) continue;
      let control = controls.get(row);
      if (control?.heading !== heading || !control.wrapper.isConnected) control = createControl(row, heading);
      control.toggle.disabled = applying;
      control.buttons.left.disabled = location === "left";
      control.buttons.right.disabled = location === "right";
      control.buttons.pants.disabled = location !== "front";
      next.set(row, control);
    }
    for (const [row, control] of controls) {
      if (next.get(row) === control) continue;
      if (openMenu === control) closeMenu();
      control.wrapper.remove();
    }
    controls = next;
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
    attributes: true, attributeFilter: ["class", "hidden"] });
  schedule();
})();
