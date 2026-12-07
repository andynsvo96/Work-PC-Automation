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

  // UPS Ground business days from the Estimated ETA column of the warehouse shipping reference.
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
    return { date, status, sameDay };
  }

  const detailClass = "crm-sanmar-delivery";
  const titleSelector = '[data-testid="inventory-warehouse-title-cell"]';
  const buttonSelector = '[data-testid="inventory-warehouse-show-cutoff-modal-button"]';

  function render() {
    const grid = document.getElementById("inventory-grid-form");
    if (!grid) return;

    const now = new Date();
    for (const cell of grid.querySelectorAll(titleSelector)) {
      const warehouse = warehouses.get(cell.querySelector(buttonSelector)?.dataset.code);
      let details = cell.querySelector(`.${detailClass}`);
      if (!warehouse) {
        details?.remove();
        continue;
      }
      if (!details) {
        details = document.createElement("div");
        details.className = detailClass;
        details.append(document.createElement("span"), document.createElement("span"));
        cell.append(details);
      }

      const { date, status, sameDay } = estimate(warehouse, now);
      const label = warehouse.pickup ? `Est. Pickup: ${date}` : `Est. Delivery: ${date}`;
      if (details.firstElementChild.textContent !== label) details.firstElementChild.textContent = label;
      if (details.lastElementChild.textContent !== status) details.lastElementChild.textContent = status;
      details.classList.toggle("crm-sanmar-order-by", sameDay);
      details.title = warehouse.pickup ? "Pickup only in Robbinsville, NJ" :
        "UPS Ground estimate for the usual delivery route. Confirm the date for your address at checkout.";
    }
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
    childList: true, subtree: true, attributeFilter: ["data-code"],
  });
  document.addEventListener("visibilitychange", scheduleRender);
  window.addEventListener("pageshow", scheduleRender);
  refreshOnMinute();
})();
