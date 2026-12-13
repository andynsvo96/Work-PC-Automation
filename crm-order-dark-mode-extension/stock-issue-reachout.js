function stockReachoutSizeKey(value) {
  const label = stockIssueCleanText(value).toLowerCase();
  const names = { s: "small", m: "medium", l: "large", os: "one size", osfa: "one size fits all" };
  const extended = label.match(/^(x+|[1-9]\d*x)(s|l)$/);
  if (!extended) return names[label] || label;
  const count = extended[1][0] === "x" ? extended[1].length : Number(extended[1].slice(0, -1));
  return (count === 1 ? "" : count) + "x-" + names[extended[2]];
}

function stockReachoutAssignment(product, sizes) {
  return {
    product: JSON.stringify([product.style, product.color].map(value => stockIssueCleanText(value).toLowerCase())),
    sizes: sizes.map(stockReachoutSizeKey)
  };
}

function stockReachoutProductName(product) {
  return [product.style, product.color, product.description].join(" ");
}

function stockReachoutCalendarDay(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return null;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(+date) && date.getUTCFullYear() > 0 && date.toISOString().slice(0, 10) === value ? date : null;
}

function stockReachoutExtensionDays(dueDate, stockArrival) {
  const fulfillment = stockReachoutCalendarDay(stockArrival);
  if (!fulfillment) throw new Error("Enter a valid estimated stock delivery date.");
  const isWeekday = date => date.getUTCDay() > 0 && date.getUTCDay() < 6;
  // The order needs through the first business day after stock arrives.
  do { fulfillment.setUTCDate(fulfillment.getUTCDate() + 1); } while (!isWeekday(fulfillment));

  let days = 0;
  const date = new Date(dueDate);
  while (date < fulfillment) {
    date.setUTCDate(date.getUTCDate() + 1);
    if (isWeekday(date) && ++days > 365) throw new Error("Extension days cannot exceed 365.");
  }
  if (!days) throw new Error("This stock delivery date does not require an extension to the CRM Due Date.");
  return days;
}

function showStockIssueReachout(triggerButton, statusButton) {
  const existing = document.getElementById("crm-stock-issue-dialog");
  if (existing) {
    existing.querySelector("button")?.focus();
    return;
  }
  const orderId = currentOrderId();
  if (!orderId) return;
  const { overlay, dialog } = createStockIssueDialogShell("Stock Issue");
  overlay.dataset.orderId = orderId;
  dialog.classList.add("crm-stock-reachout");
  dialog.innerHTML = "<h2>Stock Issue</h2><div class='crm-stock-reachout-issues'></div>"
    + "<p class='crm-stock-reachout-status' role='status' aria-live='polite'></p>"
    + "<div class='crm-stock-reachout-preview' hidden></div><div class='crm-stock-reachout-actions'></div>";
  const issuesPanel = dialog.querySelector(".crm-stock-reachout-issues");
  const message = dialog.querySelector(".crm-stock-reachout-status");
  const previewPanel = dialog.querySelector(".crm-stock-reachout-preview");
  const actions = dialog.querySelector(".crm-stock-reachout-actions");
  const sections = new Map();
  const automation = { key: "stock_issue_reachout", label: "Stock Issue Reachout" };
  const swapAutomation = STOCK_ISSUE_AUTOMATIONS.find(({ key }) => key === "stock_swap");
  const standaloneSwapInfo = document.createElement("div");
  standaloneSwapInfo.className = "crm-stock-reachout-section";
  standaloneSwapInfo.textContent = "The queued task compares the saved order with the original quote and emails the verified swaps.";
  let products;
  let productError = "";
  let extensionDueDate = "";
  let extensionDueDateError = "";
  let dueDateRequest;
  let draft;
  let busy = false;
  let swapsLoading = false;

  const validOrder = () => overlay.isConnected && currentOrderId() === orderId;
  const issueCount = () => [...sections.values()].filter(section => section.toggle.checked).length;
  const addButton = (text, parent, click) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    button.addEventListener("click", click);
    parent.append(button);
    return button;
  };

  function close() {
    if (busy) return;
    overlay.remove();
    triggerButton?.focus();
  }

  function clearDraft() {
    draft = null;
    previewPanel.replaceChildren();
  }

  const back = addButton("Back", actions, close);
  const edit = addButton("Edit selections", actions, () => {
    clearDraft();
    onChange();
    issuesPanel.querySelector("input:checked")?.focus();
  });
  const preview = addButton("Preview email", actions, async () => {
    if (busy || issueCount() < 2 || !validOrder()) return;
    busy = true;
    message.textContent = "Preparing the email preview…";
    refresh();
    try {
      await verifyExtensionDueDate();
      if (!validOrder()) return;
      const issues = readSelections();
      const response = await bridge("preview", { issues });
      if (!validOrder()) return;
      draft = { issues, preview_id: response.preview_id };
      const heading = document.createElement("h3");
      heading.textContent = response.subject;
      const frame = document.createElement("iframe");
      frame.title = "Customer email preview";
      frame.tabIndex = -1;
      frame.setAttribute("sandbox", "");
      frame.referrerPolicy = "no-referrer";
      frame.srcdoc = "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; "
        + "img-src https://printfly.file.force.com/file-asset-public/\">"
        + "<style>a{pointer-events:none!important}</style>"
        + response.body_html;
      previewPanel.replaceChildren(heading, frame);
      message.textContent = "";
    } catch (error) {
      if (validOrder()) message.textContent = error.message;
    } finally {
      busy = false;
      if (validOrder()) {
        refresh();
        if (draft) queue.focus();
      }
    }
  });
  const queue = addButton("Queue reachout", actions, async () => {
    if (busy || (!draft && issueCount() !== 1) || !validOrder()) return;
    const standaloneSwap = !draft && sections.get("swap").toggle.checked;
    busy = true;
    message.textContent = "Sending this reachout to the Automation queue…";
    refresh();
    try {
      await verifyExtensionDueDate();
      if (!validOrder()) return;
      const request = draft || (standaloneSwap ? {} : { issues: readSelections() });
      const response = await queueManualOrderAutomation(
        standaloneSwap ? swapAutomation : automation, triggerButton, statusButton, "", request,
        { surfacePageErrors: false });
      if (!validOrder()) return;
      if (!response?.success) throw new Error(response?.message || "Could not queue the stock reachout.");
      busy = false;
      close();
    } catch (error) {
      if (validOrder()) message.textContent = error.message;
    } finally {
      busy = false;
      if (validOrder()) refresh();
    }
  });
  preview.classList.add("crm-stock-reachout-primary");
  queue.classList.add("crm-stock-reachout-primary");

  async function bridge(operation, fields = {}) {
    const result = await chrome.runtime.sendMessage({
      type: "crm-order-automation:stock-issue", orderId, operation, ...fields
    });
    if (!result?.success) throw new Error(result?.message || "Could not reach the local Automation app.");
    return result;
  }

  function onChange() {
    message.textContent = "";
    refresh();
  }

  function loadExtensionDueDate() {
    if (!dueDateRequest) {
      dueDateRequest = readStockIssueSnapshot("due-date").then(snapshot => {
        const date = snapshot?.order_id === orderId && stockReachoutCalendarDay(snapshot.due_date);
        if (!date) throw new Error("The saved CRM Due Date is unavailable. Check the order and try again.");
        extensionDueDate = snapshot.due_date;
        extensionDueDateError = "";
      }).catch(error => {
        extensionDueDate = "";
        extensionDueDateError = error.message;
      }).finally(() => { dueDateRequest = null; });
    }
    return dueDateRequest;
  }

  async function verifyExtensionDueDate() {
    if (!sections.get("extension").toggle.checked) return;
    const previousDueDate = extensionDueDate;
    await loadExtensionDueDate();
    if (!validOrder()) return;
    if (previousDueDate && previousDueDate !== extensionDueDate) {
      clearDraft();
      if (extensionDueDate) throw new Error("The saved CRM Due Date changed. Review the updated extension and try again.");
    }
    if (!extensionDueDate) throw new Error(extensionDueDateError);
  }

  function checkbox(text, parent, changed) {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.addEventListener("change", changed);
    label.append(input, document.createTextNode(" " + text));
    parent.append(label);
    return input;
  }

  function detailInput(text, parent, type = "text") {
    const label = document.createElement("label");
    label.className = "crm-stock-reachout-detail";
    const input = document.createElement("input");
    input.type = type;
    if (type === "text") {
      input.maxLength = 500;
      input.autocomplete = "off";
    }
    input.addEventListener("input", onChange);
    label.append(document.createTextNode(text), input);
    parent.append(label);
    return input;
  }

  function addProductChoices(section) {
    const body = section.body;
    body.replaceChildren();
    section.rows = [];
    if (!products?.length) {
      body.textContent = productError || "Reading the order’s saved products and sizes…";
      return;
    }
    if (section.kind !== "item") {
      const label = {
        extension: "Estimated stock delivery date",
        color: "Suggested colors (separate alternatives with commas)",
        size: "Suggested sizes (separate alternatives with commas)"
      }[section.kind];
      section.detail = detailInput(label, body, section.kind === "extension" ? "date" : "text");
      if (section.kind === "extension") {
        section.summary = document.createElement("p");
        section.summary.id = "crm-stock-extension-summary";
        section.summary.setAttribute("aria-live", "polite");
        section.detail.setAttribute("aria-describedby", section.summary.id);
        body.append(section.summary);
      }
    }
    for (const product of products) {
      const group = document.createElement("fieldset");
      group.className = "crm-stock-reachout-product";
      const legend = document.createElement("legend");
      legend.textContent = stockReachoutProductName(product);
      const choices = document.createElement("div");
      choices.className = "crm-stock-reachout-sizes";
      group.append(legend, choices);
      body.append(group);
      const affected = [];
      const row = { product, affected, sizeToggle: null, replacement: null };
      section.rows.push(row);
      if (!product.available_sizes?.length || !product.design_item_ids?.length || !product.total_quantity) {
        choices.textContent = "CRM did not provide the saved product and size details.";
        continue;
      }
      const seen = new Set();
      for (const label of product.available_sizes) {
        const size = stockReachoutSizeKey(label);
        if (seen.has(size)) continue;
        seen.add(size);
        const input = checkbox(label, choices, onChange);
        affected.push({ input, label, assignments: [stockReachoutAssignment(product, [label])] });
      }
      row.sizeToggle = addButton("Select All", choices, () => {
        const selectAll = !affected.some(({ input }) => input.checked);
        for (const { input } of affected) input.checked = selectAll && !input.disabled;
        onChange();
      });
      row.sizeToggle.className = "crm-stock-reachout-size-toggle";
      if (section.kind === "item") {
        row.replacement = detailInput("Suggested replacement product", group);
        row.replacement.parentElement.hidden = true;
      }
    }
  }

  async function scanSwaps(section) {
    if (swapsLoading || !validOrder()) return;
    swapsLoading = true;
    section.swaps = [];
    section.body.textContent = "Comparing the saved order with its original quote…";
    refresh();
    try {
      let result = await bridge("scan");
      while (result.pending && validOrder()) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        if (!validOrder()) return;
        result = await bridge("scan-status", { scan_id: result.scan_id });
      }
      if (!validOrder()) return;
      section.body.replaceChildren();
      if (!result.swaps?.length) throw new Error("No saved Stock Swaps were found.");
      const seen = new Set();
      for (const record of result.swaps) {
        const fingerprint = JSON.stringify(record);
        if (seen.has(fingerprint)) continue;
        seen.add(fingerprint);
        const input = checkbox(stockReachoutProductName(record.stock), section.body, onChange);
        const arrow = document.createElement("span");
        arrow.className = "crm-stock-reachout-swap-arrow";
        arrow.textContent = "→";
        input.parentElement.append(" ", arrow, " " + stockReachoutProductName(record.product));
        const assignments = [record.stock, record.product].map(product =>
          stockReachoutAssignment(product, Object.keys(product.quantities).filter(Boolean)));
        section.swaps.push({ input, record, assignments });
      }
      if (section.toggle.checked) selectAvailableSwaps(section);
    } catch (error) {
      if (!validOrder()) return;
      section.body.textContent = error.message;
      addButton("Scan again", section.body, () => { void scanSwaps(section); });
    } finally {
      swapsLoading = false;
      if (validOrder()) refresh();
    }
  }

  function readSelections() {
    const issues = [];
    for (const section of sections.values()) {
      if (!section.toggle.checked) continue;
      const { kind, label } = section;
      if (kind === "swap") {
        const swaps = section.swaps.filter(choice => choice.input.checked).map(choice => choice.record);
        if (!swaps.length) throw new Error("Include at least one verified swap or uncheck Stock Swap.");
        issues.push({ kind, swaps });
        continue;
      }
      if (!products?.length) throw new Error(productError || "Wait for the order products to load.");
      const selected = [];
      for (const row of section.rows) {
        const affected_sizes = row.affected.filter(choice => choice.input.checked).map(choice => choice.label);
        if (!affected_sizes.length) continue;
        const product = { ...row.product, affected_sizes };
        if (kind === "item") {
          const validation = validateStockIssueSuggestedProduct(row.replacement.value);
          if (!validation.valid) throw new Error(stockReachoutProductName(product) + ". " + validation.message);
          product.replacement_product = validation.product;
        }
        selected.push(product);
      }
      if (!selected.length) throw new Error(label + ". Select at least one affected size.");
      const issue = { kind, products: selected };
      if (kind === "extension") {
        issue.days = stockReachoutExtensionDays(extensionDueDate, section.detail.value);
      } else if (kind !== "item") {
        const validate = { color: validateStockIssueSuggestedColors, size: validateStockIssueSuggestedSizes }[kind];
        const result = validate(section.detail.value);
        if (!result.valid) throw new Error(result.message);
        const name = { color: "colors", size: "sizes" }[kind];
        issue[name] = result[name];
      }
      issues.push(issue);
    }
    if (!issues.length) throw new Error("Choose at least one stock issue.");
    return issues;
  }

  function choices(section) {
    return section.kind === "swap" ? section.swaps : section.rows.flatMap(row => row.affected);
  }

  function selectedAssignments() {
    const reservations = new Map();
    for (const section of sections.values()) {
      if (!section.toggle.checked) continue;
      for (const choice of choices(section)) {
        if (!choice.input.checked) continue;
        for (const { product, sizes } of choice.assignments) {
          if (!reservations.has(product)) reservations.set(product, []);
          reservations.get(product).push({ sizes, section });
        }
      }
    }
    return reservations;
  }

  function assignmentOwner(choice, section, reservations) {
    for (const { product, sizes } of choice.assignments) {
      const owner = reservations.get(product)?.find(other => other.section !== section
        && (!sizes.length || !other.sizes.length || sizes.some(size => other.sizes.includes(size))));
      if (owner) return owner.section;
    }
    return null;
  }

  function selectAvailableSwaps(section) {
    const reservations = selectedAssignments();
    for (const choice of section.swaps) {
      choice.input.checked = !assignmentOwner(choice, section, reservations);
    }
  }

  const dueDateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });

  function extensionSummary(arrival) {
    if (!extensionDueDate) return extensionDueDateError || "Reading the saved CRM Due Date…";
    const due = `CRM due ${dueDateFormat.format(new Date(extensionDueDate))}.`;
    if (!arrival) return due;
    try {
      const days = stockReachoutExtensionDays(extensionDueDate, arrival);
      return `${due} Request ${days} business ${days === 1 ? "day" : "days"}.`;
    } catch (error) {
      return `${due} ${error.message}`;
    }
  }

  function refresh() {
    const reservations = selectedAssignments();
    const selected = issueCount();
    const swap = sections.get("swap");
    standaloneSwapInfo.hidden = !swap.toggle.checked || selected !== 1;
    for (const section of sections.values()) {
      section.toggle.disabled = busy;
      section.body.hidden = !section.toggle.checked || (section === swap && selected === 1);
      for (const choice of choices(section)) {
        const owner = assignmentOwner(choice, section, reservations);
        choice.input.disabled = busy || Boolean(owner);
        choice.input.parentElement.classList.toggle("crm-stock-reachout-assigned", Boolean(owner));
        choice.input.parentElement.title = owner ? "Assigned to " + owner.label : "";
      }
      for (const row of section.rows) {
        if (!row.sizeToggle) continue;
        const hasSelection = row.affected.some(({ input }) => input.checked);
        row.sizeToggle.textContent = hasSelection ? "Clear all" : "Select All";
        row.sizeToggle.disabled = busy || (!hasSelection && row.affected.every(({ input }) => input.disabled));
        if (!row.replacement) continue;
        row.replacement.disabled = busy;
        row.replacement.parentElement.hidden = !hasSelection;
      }
      if (section.detail) section.detail.disabled = busy;
      if (section.summary && section.toggle.checked) {
        const summary = extensionSummary(section.detail.value);
        if (section.summary.textContent !== summary) section.summary.textContent = summary;
      }
    }
    issuesPanel.hidden = Boolean(draft);
    previewPanel.hidden = !draft;
    preview.hidden = Boolean(draft) || selected < 2;
    edit.hidden = !draft;
    queue.hidden = !draft && selected !== 1;
    preview.disabled = busy || (swapsLoading && swap.toggle.checked) || selected < 2;
    queue.disabled = edit.disabled = back.disabled = busy;
  }

  for (const { key, label } of STOCK_ISSUE_AUTOMATIONS) {
    const kind = key === "stock_swap" ? "swap" : key.slice("stock_issue_".length);
    const field = document.createElement("fieldset");
    const legend = document.createElement("legend");
    const body = document.createElement("div");
    field.append(legend, body);
    issuesPanel.append(field);
    body.className = "crm-stock-reachout-section";
    const section = { kind, label, body, rows: [], swaps: [], detail: null };
    section.toggle = checkbox(label, legend, () => {
      if (!section.toggle.checked) {
        for (const choice of choices(section)) choice.input.checked = false;
      } else if (kind === "swap" && section.swaps.length) {
        selectAvailableSwaps(section);
      }
      if (kind === "extension" && section.toggle.checked) {
        void loadExtensionDueDate().then(() => { if (validOrder()) refresh(); });
      }
      const swap = sections.get("swap");
      if (swap.toggle.checked && issueCount() > 1 && !swap.body.hasChildNodes()) void scanSwaps(swap);
      onChange();
    });
    sections.set(kind, section);
    if (kind === "swap") field.append(standaloneSwapInfo);
    else addProductChoices(section);
  }
  overlay.addEventListener("keydown", event => {
    if (event.key !== "Tab") return;
    const focusable = [...overlay.querySelectorAll("button:not(:disabled), input:not(:disabled)")]
      .filter(element => element.getClientRects().length);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if ((event.shiftKey && document.activeElement === first) || (!event.shiftKey && document.activeElement === last)) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  });
  refresh();
  sections.values().next().value.toggle.focus();
  void scanAllStockIssueProducts(() => {}, () => currentOrderId() === orderId).then(result => {
    products = result;
    if (!result.length) productError = "No products are available for stock issue selection on this order.";
  }).catch(error => {
    productError = error.message || "The order’s products could not be read.";
  }).finally(() => {
    if (!validOrder()) return;
    for (const section of sections.values()) if (section.kind !== "swap") addProductChoices(section);
    refresh();
  });
}
