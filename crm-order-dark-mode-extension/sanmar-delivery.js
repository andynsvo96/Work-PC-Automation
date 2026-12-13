(() => {
  "use strict";

  function warehouseClock(timeZone) {
    return new Intl.DateTimeFormat("en-US", {
      timeZone, year: "numeric", month: "numeric", day: "numeric", hour: "numeric", hourCycle: "h23",
    });
  }

  const easternTimeZone = "America/New_York";
  const eastern = warehouseClock(easternTimeZone);
  const central = warehouseClock("America/Chicago");
  const arizona = warehouseClock("America/Phoenix");
  const pacific = warehouseClock("America/Los_Angeles");
  const easternCutoffFormat = new Intl.DateTimeFormat("en-US", {
    timeZone: easternTimeZone, hour: "numeric", minute: "2-digit", timeZoneName: "short",
  });

  // Rush Order Tees uses the Estimated ETA column of the warehouse shipping reference.
  const warehouses = new Map([
    ["5", { clock: eastern, cutoffHour: 13, transitDays: 0, pickup: true }], // Robbinsville, NJ
    ["31", { clock: eastern, cutoffHour: 16, transitDays: 1 }], // Richmond, VA
    ["2", { clock: eastern, cutoffHour: 16, transitDays: 2 }], // Cincinnati, OH
    ["6", { clock: eastern, cutoffHour: 16, transitDays: 3 }], // Jacksonville, FL
    ["7", { clock: central, cutoffHour: 16, transitDays: 3 }], // Minneapolis, MN
    ["3", { clock: central, cutoffHour: 16, transitDays: 3 }], // Dallas, TX
    ["12", { clock: arizona, cutoffHour: 16, transitDays: 4 }], // Phoenix, AZ
    ["4", { clock: pacific, cutoffHour: 15, transitDays: 5 }], // Reno, NV
    ["1", { clock: pacific, cutoffHour: 15, transitDays: 5 }], // Seattle, WA
  ]);

  // Planning estimates for standard UPS Ground to San Diego, CA 92154, in proximity order.
  const mach6Routes = new Map([
    ["12", 2], // Phoenix, AZ
    ["4", 2], // Reno, NV
    ["1", 3], // Seattle, WA
    ["3", 3], // Dallas, TX
    ["7", 4], // Minneapolis, MN
    ["2", 4], // Cincinnati, OH
    ["6", 5], // Jacksonville, FL
    ["31", 5], // Richmond, VA
    ["5", 4], // Robbinsville, NJ
  ].map(([code, transitDays], proximity) => [code, { transitDays, proximity }]));

  // SanMar lists 4 p.m. warehouse local time for standard UPS Ground at all nine locations.
  const mach6CutoffHour = 16;

  // Use UTC for date-only arithmetic after reading each warehouse's local clock.
  const dateFormat = new Intl.DateTimeFormat("en-US", {
    timeZone: "UTC", weekday: "short", month: "numeric", day: "numeric",
  });
  const fixedHolidays = new Set(["1/1", "7/4", "12/25"]);

  function addDays(date, days) {
    return new Date(date.getTime() + days * 86_400_000);
  }

  function isFixedHoliday(date) {
    return fixedHolidays.has(`${date.getUTCMonth() + 1}/${date.getUTCDate()}`);
  }

  function isRegularBusinessDay(date) {
    const month = date.getUTCMonth() + 1;
    const day = date.getUTCDate();
    const weekday = date.getUTCDay();
    const memorialDay = month === 5 && weekday === 1 && day >= 25;
    const laborDay = month === 9 && weekday === 1 && day <= 7;
    const thanksgiving = month === 11 && weekday === 4 && day >= 22 && day <= 28;
    return weekday !== 0 && weekday !== 6 && !isFixedHoliday(date) && !memorialDay && !laborDay && !thanksgiving;
  }

  function isWarehouseBusinessDay(date) {
    const weekday = date.getUTCDay();
    const day = date.getUTCDate();
    const yearEndEve = date.getUTCMonth() === 11 && (day === 24 || day === 31);
    const observedHoliday = (weekday === 5 && isFixedHoliday(addDays(date, 1))) ||
      (weekday === 1 && isFixedHoliday(addDays(date, -1)));
    return isRegularBusinessDay(date) && !yearEndEve && !observedHoliday;
  }

  function isUpsGroundDeliveryDay(date) {
    const month = date.getUTCMonth() + 1;
    const day = date.getUTCDate();
    const mlkDay = month === 1 && date.getUTCDay() === 1 && day >= 15 && day <= 21;
    const newYearsEve = month === 12 && day === 31;
    // Ground packages already in transit can be delivered on Christmas Eve.
    return isRegularBusinessDay(date) && !mlkDay && !newYearsEve;
  }

  function isShippingDay(date) {
    return isWarehouseBusinessDay(date) && isUpsGroundDeliveryDay(date);
  }

  function addBusinessDays(date, days, isBusinessDay) {
    while (days > 0) {
      date = addDays(date, 1);
      if (isBusinessDay(date)) days--;
    }
    return date;
  }

  function estimate(warehouse, now) {
    const { clock, cutoffHour, pickup, transitDays } = warehouse;
    const { year, month, day, hour } = Object.fromEntries(
      clock.formatToParts(now).map(({ type, value }) => [type, Number(value)]),
    );
    const today = new Date(Date.UTC(year, month - 1, day));
    const isServiceDay = pickup ? isWarehouseBusinessDay : isShippingDay;
    const sameDay = hour < cutoffHour && isServiceDay(today);
    const readyDate = sameDay ? today : addBusinessDays(today, 1, isServiceDay);
    const eta = addBusinessDays(readyDate, transitDays, isUpsGroundDeliveryDay);
    const date = pickup && sameDay ? "Today" : dateFormat.format(eta).replace(",", "");
    let status = pickup ? "Pickup next business day" : "Ships next business day";
    if (sameDay) {
      const cutoff = new Date(now);
      // The warehouse zones have whole-hour offsets and their DST changes fall on closed days.
      cutoff.setUTCHours(cutoff.getUTCHours() + cutoffHour - hour, 0, 0, 0);
      status = `Order By: ${easternCutoffFormat.format(cutoff)}`;
    }
    return { eta, date, status, sameDay };
  }

  const detailClass = "crm-sanmar-delivery";
  const titleSelector = '[data-testid="inventory-warehouse-title-cell"]';
  const buttonSelector = '[data-testid="inventory-warehouse-show-cutoff-modal-button"]';
  const rowSelector = '[data-testid="inventory-warehouse-row"]';
  const companionsSelector = '[data-testid="drawer-companions-select"]';
  const viewClass = "crm-sanmar-view-as";
  const nativeRows = new WeakMap();
  const mach6Summary = "Estimated UPS Ground delivery to Mach6 in San Diego, CA 92154. Confirm at checkout.";
  let view = "rush-order-tees";

  function renderView(drawer) {
    const companions = drawer?.querySelector(companionsSelector);
    if (!companions) return;

    const header = companions.querySelector(".vs__dropdown-header") ?? companions;
    const replacesCompanions = /^no companions available$/i.test(header.textContent.trim());
    const slot = companions.parentElement;
    let control = slot.querySelector(`:scope > .${viewClass}`);
    if (!control) {
      control = document.createElement("label");
      control.className = viewClass;
      const caption = document.createElement("span");
      caption.textContent = "View as";
      const select = document.createElement("select");
      select.add(new Option("Rush Order Tees", "rush-order-tees"));
      select.add(new Option("Mach6", "mach6"));
      select.value = view;
      select.addEventListener("change", () => {
        view = select.value;
        scheduleRender();
      });
      control.append(caption, select);
      slot.append(control);
    }
    control.toggleAttribute("data-replaces-companions", replacesCompanions);
  }

  function renderDetails(cell, delivery, now, mach6) {
    let details = cell.querySelector(`.${detailClass}`);
    if (!delivery && !mach6) {
      details?.remove();
      return null;
    }
    if (!details) {
      details = document.createElement("div");
      details.className = detailClass;
      details.append(document.createElement("span"), document.createElement("span"));
      cell.append(details);
    }

    const result = delivery && estimate(delivery, now);
    const label = `Est. ${delivery?.pickup ? "Pickup" : "Delivery"}: ${result?.date ?? "Unavailable"}`;
    const status = result?.status ?? "";
    if (details.firstElementChild.textContent !== label) details.firstElementChild.textContent = label;
    if (details.lastElementChild.textContent !== status) details.lastElementChild.textContent = status;
    details.classList.toggle("crm-sanmar-order-by", result?.sameDay === true);
    details.title = mach6 ? mach6Summary : delivery.pickup ? "Pickup only in Robbinsville, NJ" :
      "UPS Ground estimate for the usual delivery route. Confirm the date for your address at checkout.";
    return result?.eta.getTime() ?? null;
  }

  function sortWarehouseRows(body, estimates, mach6) {
    const rows = Array.from(body.rows);
    if (!rows.length || rows.some((row) => !row.matches(rowSelector))) return;
    if (!mach6 && !nativeRows.has(body)) return;

    const original = (nativeRows.get(body) ?? []).filter((row) => row.parentElement === body);
    const seen = new Set(original);
    original.push(...rows.filter((row) => !seen.has(row)));
    nativeRows.set(body, original);
    const sorted = mach6 ? [...original].sort((first, second) => {
      const a = estimates.get(first);
      const b = estimates.get(second);
      return (a?.eta ?? Infinity) - (b?.eta ?? Infinity) || (a?.proximity ?? 0) - (b?.proximity ?? 0);
    }) : original;

    // Older Chrome moves can blur an input and trigger SanMar quantity validation.
    if (!body.moveBefore && body.contains(document.activeElement)) return;
    if (!mach6) nativeRows.delete(body);
    if (rows.every((row, index) => row === sorted[index])) return;

    // Move the existing rows, including their stock inputs and event handlers.
    let next = rows.at(-1).nextSibling;
    for (let index = sorted.length - 1; index >= 0; index--) {
      const row = sorted[index];
      if (row.nextSibling !== next) {
        if (body.moveBefore) body.moveBefore(row, next);
        else body.insertBefore(row, next);
      }
      next = row;
    }
  }

  function render() {
    const drawer = document.getElementById("offcanvas-drawer");
    renderView(drawer);
    const drawerGrid = drawer?.querySelector("#inventory-grid-form");
    const grid = drawerGrid ?? document.getElementById("inventory-grid-form");
    if (!grid) return;

    const now = new Date();
    const mach6 = Boolean(drawerGrid) && view === "mach6";
    const estimates = new Map();
    for (const cell of grid.querySelectorAll(titleSelector)) {
      const code = cell.querySelector(buttonSelector)?.dataset.code;
      const warehouse = warehouses.get(code);
      const route = mach6 && warehouse && mach6Routes.get(code);
      const delivery = mach6 ? route && {
        clock: warehouse.clock, cutoffHour: mach6CutoffHour, transitDays: route.transitDays,
      } : warehouse;
      const eta = renderDetails(cell, delivery, now, mach6);
      if (route) estimates.set(cell.closest(rowSelector), { eta, proximity: route.proximity });
    }
    for (const body of grid.querySelectorAll("tbody")) sortWarehouseRows(body, estimates, mach6);
  }

  let renderPending = false;
  function scheduleRender() {
    if (renderPending) return;
    renderPending = true;
    requestAnimationFrame(() => {
      renderPending = false;
      render();
    });
  }

  function refreshOnMinute() {
    scheduleRender();
    setTimeout(refreshOnMinute, 60_000 - Date.now() % 60_000);
  }

  new MutationObserver(scheduleRender).observe(document.body, {
    childList: true, characterData: true, subtree: true, attributeFilter: ["data-code"],
  });
  document.addEventListener("visibilitychange", scheduleRender);
  document.addEventListener("focusout", (event) => {
    if (event.target.closest?.(rowSelector)) scheduleRender();
  });
  window.addEventListener("pageshow", scheduleRender);
  refreshOnMinute();
})();
