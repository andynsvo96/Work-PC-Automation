async function openAutoConsolidateReview(orderId, taskId) {
  const response = await chrome.runtime.sendMessage({ type: "crm-order-automation:status", orderId, taskId });
  if (currentOrderId() !== orderId) return;
  const runtime = response?.runtime;
  if (!response?.success || runtime?.orderId !== orderId || runtime?.taskId !== taskId ||
      !runtime.draftAvailable || !Array.isArray(runtime.consolidationDraft)) {
    throw new Error("This order's Auto-Consolidate draft is unavailable. Build a new draft to review it.");
  }

  const rows = CRMConsolidateReview.expandRows(runtime.consolidationDraft);
  document.getElementById("crm-consolidate-review")?.remove();
  const dialog = document.createElement("dialog");
  dialog.id = "crm-consolidate-review";
  dialog.dataset.orderId = orderId;
  dialog.setAttribute("aria-labelledby", "crm-consolidate-review-title");
  const title = document.createElement("h2");
  title.id = "crm-consolidate-review-title";
  title.textContent = "Review Names & Numbers";
  const summary = document.createElement("p");
  summary.textContent = `Order ${orderId} · ${rows.length} garments. Check the text against each source design.`;
  const quantities = document.createElement("details");
  const quantitiesTitle = document.createElement("summary");
  quantitiesTitle.textContent = "Combined quantities and prices";
  const quantitiesTable = document.createElement("table");
  const quantityHeaders = quantitiesTable.createTHead().insertRow();
  for (const label of ["Garment", "Color", "Size", "Qty", "Price each", "Print areas"]) {
    const header = document.createElement("th");
    header.scope = "col";
    header.textContent = label;
    quantityHeaders.append(header);
  }
  const quantityBody = quantitiesTable.createTBody();
  for (const group of CRMConsolidateReview.combinedQuantities(runtime.consolidationDraft)) {
    const row = quantityBody.insertRow();
    for (const value of [group.item_description, group.color, group.size, group.quantity, `$${group.unit_price}`, group.print_spec || ""]) {
      row.insertCell().textContent = value;
    }
  }
  quantities.append(quantitiesTitle, quantitiesTable);
  const table = document.createElement("table");
  const headers = table.createTHead().insertRow();
  for (const label of ["Source", "Garment", "Name", "Confirmed"]) {
    const header = document.createElement("th");
    header.scope = "col";
    header.textContent = label;
    headers.append(header);
  }
  const body = table.createTBody();
  const form = document.createElement("form");
  form.method = "dialog";
  const close = document.createElement("button");
  close.textContent = "Close";
  const show = document.createElement("button");
  show.type = "button";
  show.textContent = "Show confirmed roster";
  const copy = document.createElement("button");
  copy.type = "button";
  copy.textContent = "Copy roster";
  const copyStatus = document.createElement("span");
  copyStatus.setAttribute("role", "status");
  const roster = document.createElement("textarea");
  roster.setAttribute("aria-label", "Confirmed roster");
  roster.readOnly = true;
  roster.hidden = true;
  roster.rows = 6;

  function update() {
    show.disabled = copy.disabled = rows.some(row => !row.confirmed || !row.name.trim());
    roster.hidden = true;
    roster.value = "";
    copyStatus.textContent = "";
  }

  for (const row of rows) {
    const tr = body.insertRow();
    const label = `Tab ${row.design_number}${row.quantity > 1 ? ` · piece ${row.piece_number} of ${row.quantity}` : ""}`;
    const source = tr.insertCell();
    const proof = new URL(row.studio_url);
    if (proof.origin === "https://www.rushordertees.com" && proof.pathname === "/design/" && proof.searchParams.has("design")) {
      const link = document.createElement("a");
      link.href = proof.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = label;
      source.append(link);
    } else {
      source.textContent = label;
    }
    tr.insertCell().textContent = `${row.item_description} · ${row.color} · ${row.size} · $${row.unit_price}`;
    const name = document.createElement("textarea");
    name.rows = 1;
    name.value = row.name;
    const assignment = `${label}, ${row.color} ${row.size}`;
    name.setAttribute("aria-label", `Name for ${assignment}`);
    const confirmed = document.createElement("input");
    confirmed.type = "checkbox";
    confirmed.disabled = !row.name.trim();
    confirmed.setAttribute("aria-label", `Confirm name for ${assignment}`);
    name.addEventListener("input", () => {
      row.name = name.value;
      row.confirmed = confirmed.checked = false;
      confirmed.disabled = !row.name.trim();
      update();
    });
    confirmed.addEventListener("change", () => {
      row.confirmed = confirmed.checked;
      update();
    });
    tr.insertCell().append(name);
    tr.insertCell().append(confirmed);
  }

  function showRoster() {
    const confirmed = CRMConsolidateReview.confirmedRoster(rows);
    if (!confirmed || currentOrderId() !== orderId) return "";
    roster.value = JSON.stringify(confirmed, null, 2);
    roster.hidden = false;
    roster.focus();
    return roster.value;
  }
  show.addEventListener("click", showRoster);
  copy.addEventListener("click", async () => {
    const output = showRoster();
    if (!output) return;
    try {
      await navigator.clipboard.writeText(output);
      copyStatus.textContent = "Roster copied.";
    } catch {
      roster.select();
      copyStatus.textContent = "Roster selected for copying.";
    }
  });
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  form.append(table, show, copy, close, copyStatus, roster);
  dialog.append(title, summary, quantities, form);
  document.body.append(dialog);
  update();
  dialog.showModal();
}
