(() => {
  const detailsSelector = "#order-design-details";
  const viewStockSelector = '.info.edit-mode-off .style a:is([href*="alphabroder.com/product/" i], [data-crm-native-stock-link])';
  const editHeadingSelector = ".info.edit-mode-on .style";
  const editStockSelector = `${editHeadingSelector} > span > a:is([href*="alphabroder.com/cgi-bin/online/webshr/prod-detail.w" i], [data-crm-native-stock-link])`;
  const editLabelSelector = `${editHeadingSelector} > div[ng-if^="formItem.selectedCatalogItem.label"]`;
  const productLabelSelector = `.info.edit-mode-off .style > a, ${editLabelSelector}`;
  const stockSelector = `${viewStockSelector}, ${editStockSelector}`;
  const orderRoute = /^\/order\/\d{7}\/?$/;
  const appRoute = /^\/app\/?$/;
  const styles = globalThis.CRMVendorStockStyles;
  const linkGroups = new WeakMap();
  let pending = false;

  function onOrderPage() {
    return orderRoute.test(location.pathname) || (
      appRoute.test(location.pathname) && orderRoute.test(location.hash.replace(/^#!?\/?/, "/").split("?")[0])
    );
  }

  if (!styles) return;

  function supplierStyle(productId, productName) {
    const exactId = productId.toUpperCase();
    const override = Object.hasOwn(styles.overrides, exactId) && styles.overrides[exactId];
    if (override) return override;

    const style = exactId.replace(/[^A-Z0-9]+/g, "");
    if (/\bcomfort\s+colors\b/i.test(productName)) {
      const comfort = style.replace(/C/g, "");
      if (comfort) return comfort;
    }
    if (/\bA4\b/i.test(`${productId} ${productName}`) || /^N[BW]\d{4}[A-Z]?$/.test(exactId)) return `a4${exactId}`;
    if (/\bjerzees\b/i.test(productName)) {
      const jerzees = [style, `${style}M`].find(candidate => styles.jerzees.includes(candidate));
      if (jerzees) return jerzees;
    }
    if (style.startsWith("NL")) return style;
    const nextLevel = style.match(/^N(\d{4,})$|^(\d{4,})NL$/);
    if (nextLevel) return `NL${nextLevel[1] || nextLevel[2]}`;
    if (/^\d{4,}$/.test(style) && /\bnext\s+level\b/i.test(productName)) return `NL${style}`;

    if (styles.gildan.includes(style)) return style;
    const gildan = style.match(/^G([0-9]+)([A-Z0-9]*)$/);
    if (gildan) {
      const [, number, suffix] = gildan;
      const candidates = [`${number}${suffix}`, `${number}0${suffix}`, `${number}00${suffix}`];
      if (number === "500") candidates.unshift(`5000${suffix}`);
      if (number === "640") candidates.unshift(`64000${suffix}`);
      const mapped = candidates.find(candidate => styles.gildan.includes(candidate));
      if (mapped) return mapped;
    }

    const bella = style.startsWith("BC") ? [style] : style.startsWith("B")
      ? [`BC${style.slice(1)}`, style] : [`BC${style}`];
    if (style.endsWith("C")) bella.push(bella[0].slice(0, -1));
    return bella.find(candidate => styles.bella.includes(candidate))
      || [style, `RS${style}`].find(candidate => styles.rabbitSkins.includes(candidate))
      || productId;
  }

  function supplierSearch(productId, productName) {
    const style = supplierStyle(productId, productName);
    const isBella = styles.bella.includes(style) || /\bbella\s*(?:[+&-]\s*)?canvas\b/i.test(productName);
    const ssStyle = isBella ? style.replace(/^BC?(?=\d)/i, "").replace(/^(\d+)C$/i, "$1") : style;
    return {
      style,
      ss: "https://www.ssactivewear.com/ps/?q=" + encodeURIComponent(ssStyle),
      sanmar: "https://www.sanmar.com/search?text=" + encodeURIComponent(style),
    };
  }

  globalThis.CRMVendorStockSearch = supplierSearch;
  if (!onOrderPage() && !appRoute.test(location.pathname)) return;

  function makeLink(label, href) {
    const link = document.createElement("a");
    link.textContent = label;
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  }

  function readProduct(original) {
    const label = original.textContent.trim();
    const heading = original.closest(".style");
    if (original.matches(editStockSelector)) {
      if (label !== "Alpha" ||
          !/^https?:\/\/(?:www\.)?alphabroder\.com\/cgi-bin\/online\/webshr\/prod-detail\.w\?/i.test(original.href)) return null;
      const id = new URL(original.href).searchParams.get("sr")?.trim();
      return id ? [id, heading.querySelector(editLabelSelector)?.textContent.trim() || ""] : null;
    }

    if (label !== "Alpha Stock" || !/^https?:\/\/(?:www\.)?alphabroder\.com\/product\/[^/?#]+/i.test(original.href)) return null;
    const product = heading.querySelector(":scope > a")?.textContent.trim().match(/^([\w.+/-]+)(?:\s+([\s\S]+))?$/);
    return product ? [product[1], product[2] || ""] : null;
  }

  function updateLink(original) {
    const existingGroup = linkGroups.get(original);
    const product = readProduct(original);
    if (!product) {
      if (existingGroup) {
        existingGroup.remove();
        original.hidden = false;
        original.removeAttribute("data-crm-native-stock-link");
        linkGroups.delete(original);
      }
      return;
    }

    const {ss, sanmar} = supplierSearch(...product);
    if (existingGroup?.previousElementSibling === original) {
      const ssLink = existingGroup.firstElementChild;
      const sanmarLink = existingGroup.lastElementChild;
      if (ssLink.getAttribute("href") !== ss) ssLink.href = ss;
      if (sanmarLink.getAttribute("href") !== sanmar) sanmarLink.href = sanmar;
      return;
    }
    existingGroup?.remove();
    const group = document.createElement("span");
    group.setAttribute("data-crm-vendor-stock-links", "");
    group.append(
      makeLink("S&S", ss), " / ", makeLink("Sanmar", sanmar)
    );
    // Keep Angular's native ng-href binding as the source for future renders.
    original.setAttribute("data-crm-native-stock-link", "");
    original.hidden = true;
    original.after(group);
    linkGroups.set(original, group);
  }

  function queueUpdate() {
    if (pending || !onOrderPage()) return;
    pending = true;
    requestIdleCallback(() => {
      pending = false;
      if (!onOrderPage()) return;
      const details = document.querySelector(detailsSelector);
      details?.querySelectorAll(stockSelector).forEach(updateLink);
    }, { timeout: 300 });
  }

  const observer = new MutationObserver(records => {
    if (!onOrderPage()) return;
    for (const record of records) {
      const target = record.type === "characterData" ? record.target.parentElement : record.target;
      if (target?.closest(detailsSelector) && (target.matches(stockSelector) || target.closest(productLabelSelector) ||
          (record.type === "childList" && target.matches(editHeadingSelector)))) {
        queueUpdate();
        return;
      }
      for (const node of record.addedNodes) {
        if (node.nodeType !== Node.ELEMENT_NODE) continue;
        if ((node.closest(detailsSelector) && (node.matches(stockSelector) || node.querySelector(stockSelector))) ||
            node.querySelector(detailsSelector)) {
          queueUpdate();
          return;
        }
      }
    }
  });
  observer.observe(document.documentElement, {
    childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["href"]
  });
  window.addEventListener("hashchange", queueUpdate);
  window.addEventListener("popstate", queueUpdate);
  queueUpdate();
})();
