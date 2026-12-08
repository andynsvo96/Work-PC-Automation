const CRMConsolidateReview = (() => {
  function expandRows(rows) {
    const out = [];
    for (const row of rows) {
      const quantity = row.quantity;
      if (!Number.isSafeInteger(quantity) || quantity <= 0) throw new Error("The draft has an invalid quantity.");
      const prefill = quantity === 1 && row.review_status === "name_unconfirmed" &&
        typeof row.name_suggestion === "string" ? row.name_suggestion : "";
      for (let piece = 1; piece <= quantity; piece++) {
        out.push({
          design_number: row.design_number,
          order_design_id: row.order_design_id,
          item_description: row.item_description,
          color: row.color,
          size: row.size,
          quantity,
          unit_price: row.unit_price,
          studio_url: row.studio_url,
          piece_number: piece,
          name: prefill,
          confirmed: false
        });
      }
    }
    return out;
  }
  function confirmedRoster(rows) {
    if (!rows.length || rows.some(row => !row.confirmed || !row.name.trim())) return null;
    return rows.map(({ name, design_number, order_design_id, item_description, color, size, unit_price }) =>
      ({ name, design_number, order_design_id, item_description, color, size, unit_price }));
  }

  function combinedQuantities(rows) {
    const groups = new Map();
    for (const { item_description, color, size, print_spec, unit_price, quantity } of rows) {
      const key = JSON.stringify([item_description, color, size, print_spec, unit_price]);
      const group = groups.get(key);
      if (group) group.quantity += quantity;
      else groups.set(key, { item_description, color, size, print_spec, unit_price, quantity });
    }
    return [...groups.values()];
  }

  return { expandRows, confirmedRoster, combinedQuantities };
})();
