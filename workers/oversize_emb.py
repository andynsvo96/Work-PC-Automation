"""Shared print-area validation and email wording for embroidery reachouts."""
from pathlib import Path
import re

try:
    from .complicated_emb import normalize_designs as normalize_design_names, replace_email_body_pattern
except ImportError:
    from complicated_emb import normalize_designs as normalize_design_names, replace_email_body_pattern


PRINT_METHODS = {"hd_digital": "HD Digital", "screen_printing": "Screen Printing"}


def normalize_print_method(value):
    if not isinstance(value, str) or value not in PRINT_METHODS:
        raise ValueError("Choose either HD Digital or Screen Printing.")
    return value


_DESIGN_TOKEN = r"\[\s*DESIGN\s*\]"
# Keep the capture compatible with both Python re and JavaScript RegExp.
# Salesforce templates may wrap the Design Name in straight or smart quotes.
PRINT_DESIGN_PATTERN = (
    rf"\[\s*PRINT\s*\]\s+for\s+({_DESIGN_TOKEN}"
    rf'|"\s*{_DESIGN_TOKEN}\s*"|“\s*{_DESIGN_TOKEN}\s*”'
    rf"|'\s*{_DESIGN_TOKEN}\s*'|‘\s*{_DESIGN_TOKEN}\s*’)"
)
PLACEHOLDER_PATTERN = re.compile(r"\[\s*(?:PRINT|DESIGN|REASON|ORDER[\s_-]*NUMBER)\s*\]|XXXXXX", re.I)


def normalize_designs(designs, workflow="Oversize EMB"):
    if not isinstance(designs, list) or not designs:
        raise ValueError(f"Select at least one design and print area for {workflow}.")
    names = normalize_design_names(designs)
    by_tab = {row["tab_number"]: row for row in designs}
    for row in names:
        areas = by_tab[row["tab_number"]].get("print_areas")
        if not isinstance(areas, list) or not areas or len(areas) > 100:
            raise ValueError(f"Select at least one print area for each {workflow} design.")
        cleaned = []
        for area in areas:
            if not isinstance(area, str):
                raise ValueError(f"Invalid {workflow} print area.")
            area = " ".join(area.split())
            if not area or len(area) > 500 or PLACEHOLDER_PATTERN.search(area):
                raise ValueError("Each print area needs a readable name without email placeholders.")
            if area.casefold() in {value.casefold() for value in cleaned}:
                raise ValueError("Select each print area only once per design.")
            cleaned.append(area)
        if PLACEHOLDER_PATTERN.search(row["design_name"]):
            raise ValueError("Design Name contains an unresolved email placeholder.")
        row["print_areas"] = cleaned
    return names


def _embroidery_reader_script():
    folder = Path(__file__).resolve().parents[1] / "crm-order-dark-mode-extension"
    return "\n".join((folder / name).read_text(encoding="utf-8")
                     for name in ("order-scan-reader.js", "emb-design-reader.js"))


def _read_methods(driver):
    return driver.execute_script(_embroidery_reader_script() + "\nreturn readEmbDesignMethods();") or []


def print_method_state(driver, order_id, designs, print_method, *, original=None):
    """Inspect the saved areas, or apply the same plan to the verified edit resource."""
    import crm_product_separator as separator

    return separator._order_scope(driver, _embroidery_reader_script() + r"""
        const [orderId, selections, target, original] = arguments;
        if (String(r.id) !== orderId || !Array.isArray(r.designs) || s.saving || s.savingOrder ||
            Boolean(s.editMode) !== Boolean(original)) {
          throw new Error('Could not verify the CRM order and its edit state for the print-method change.');
        }
        const methodKey = label => {
          const cleaned = label.trim().toLowerCase();
          const key = cleaned.replace(/[\s_-]+/g, '');
          if (key === 'hdd' || key === 'hddigital') return 'hd_digital';
          if (key === 'screenprint' || key === 'screenprinting') return 'screen_printing';
          return cleaned;
        };
        function collect() {
          return r.designs.map((design, index) => {
            if (!design || design.crudAction === 'd') return null;
            const tab = index + 1;
            const name = CRMOrderScanReader.designName(design);
            const areas = readEmbPrintAreas(s, design);
            const selection = selections.find(row => row.tab_number === tab);
            if (selection) {
              if (name && name !== selection.design_name) throw new Error(`Design Name changed on tab ${tab}.`);
              for (const location of selection.print_areas) {
                const matching = areas.filter(area => area.description.toLowerCase() === location.toLowerCase());
                if (matching.length !== 1 || matching[0].description !== location || !matching[0].method) {
                  throw new Error(`Print area ${location} changed or is ambiguous on tab ${tab}.`);
                }
              }
            }
            return { id: String(design.id ?? ''), name, areas: areas.map(({area, description, method}) => ({
              area, description, selected: Boolean(selection?.print_areas.includes(description)),
              id: String(area.id ?? ''), method: methodKey(method),
              methodId: String(area.printMethodId ?? area.printMethod?.id ?? area.printMethodTemplate?.id ?? '')
            })) };
          });
        }
        const snapshot = entries => entries.map(row => row && ({...row, areas: row.areas.map(({area, ...state}) => state)}));
        // WebDriver may reorder object keys when passing a snapshot back to JavaScript.
        const fingerprint = rows => JSON.stringify(rows, ['id', 'name', 'areas', 'description', 'selected', 'method', 'methodId']);
        const entries = collect();
        if (selections.some(row => !entries[row.tab_number - 1])) throw new Error('A selected design tab is unavailable.');
        const before = snapshot(entries);
        let statics = s;
        while (statics && !statics.STATICS) statics = statics.$parent;
        const methods = (statics?.STATICS || window.STATICS)?.printMethods || [];
        const matches = methods.filter(method => methodKey(String(method?.description || '')) === target);
        const method = matches.length === 1 ? matches[0] : null;
        const methodId = String(method?.id ?? '');
        const needsChange = area => area.selected && (area.method !== target ||
          (methodId && area.methodId && area.methodId !== methodId));
        const changes = entries.flatMap(row => row?.areas || []).filter(needsChange);
        if (!original) return { areas: before, change_count: changes.length };
        if (fingerprint(before) !== fingerprint(original)) {
          throw new Error('CRM design tabs or print areas changed while opening Edit Order.');
        }
        const update = embDesignScopeFunction(s, 'updateAreaMethod');
        if (!update || !methodId) {
          throw new Error('CRM does not expose a unique option for the selected print method.');
        }
        for (const row of before) {
          for (const area of row?.areas || []) {
            if (!needsChange(area)) continue;
            area.method = target;
            area.methodId = methodId;
          }
        }
        runInAngular(s, () => {
          for (const {area} of changes) update(area, method);
        });
        const after = snapshot(collect());
        if (fingerprint(after) !== fingerprint(before)) {
          throw new Error('CRM did not stage the selected print-method changes as expected.');
        }
        return { areas: after, change_count: changes.length };
    """, order_id, designs, normalize_print_method(print_method), original)


def resolve_designs(driver, selections=None, workflow="Oversize EMB", allow_legacy=False):
    try:
        from .complicated_emb import resolve_designs as resolve_design_names
    except ImportError:
        from complicated_emb import resolve_designs as resolve_design_names

    menu = "Oversize EMB to HDD" if workflow == "Oversize EMB" else workflow
    if selections is None:
        eligible = [row for row in _read_methods(driver) if row.get("eligible")]
        if len(eligible) != 1 or len(eligible[0].get("print_areas", [])) != 1:
            raise ValueError(f"Choose the applicable designs and print areas in Reachout > {menu}.")
        row = eligible[0]
        # Resolve the name through the existing stable, visible-tab scan.
        names = resolve_design_names(driver)
        if names[0]["tab_number"] != row["tab_number"]:
            raise ValueError(f"Available design tabs changed. Reopen {workflow} and select the areas again.")
        selections = [{**names[0], "print_areas": [row["print_areas"][0]["description"]]}]
    else:
        if allow_legacy:
            names = normalize_design_names(selections)
            by_tab = {row["tab_number"]: row for row in selections}
            selections = []
            for name in names:
                source = by_tab[name["tab_number"]]
                if "print_areas" in source:
                    name["print_areas"] = normalize_designs([source], workflow=workflow)[0]["print_areas"]
                selections.append(name)
        else:
            selections = normalize_designs(selections, workflow=workflow)
        resolve_design_names(driver, selections)
    methods = {row["tab_number"]: row for row in _read_methods(driver)}
    resolved = []
    for selected in selections:
        number = selected["tab_number"]
        metadata = methods.get(number, {})
        areas = [area.get("description", "") for area in metadata.get("print_areas", [])]
        if (not metadata.get("eligible") or not areas or any(not area for area in areas)
                or len({area.casefold() for area in areas}) != len(areas)):
            raise ValueError(f"Could not read print areas and methods for design tab {number}.")
        if "print_areas" not in selected:
            if len(areas) != 1:
                raise ValueError(f"Choose the applicable print areas for tab {number} in Reachout > {menu}.")
            selected["print_areas"] = areas
        selected = normalize_designs([selected], workflow=workflow)[0]
        for area in selected["print_areas"]:
            if areas.count(area) != 1:
                raise ValueError(f"Print area {area} changed or is ambiguous on tab {number}. Reopen {workflow} and select the areas again.")
        # Preserve CRM area order when the request's checkbox order differs.
        selected["print_areas"] = [area for area in areas if area in selected["print_areas"]]
        resolved.append(selected)
    return resolved


def _join(values):
    if len(values) < 3:
        return " and ".join(values)
    return ", ".join(values[:-1]) + ", and " + values[-1]


def _print_area_text(area):
    name = area.lower()
    return name if name.endswith(" print") else f"{name} print"


def print_design_text(designs, design_quotes=("", ""), workflow="Oversize EMB"):
    opening, closing = design_quotes
    pairs = [f"{_join([_print_area_text(area) for area in row['print_areas']])} for {opening}{row['design_name']}{closing}"
             for row in normalize_designs(designs, workflow=workflow)]
    # The template already supplies "the" before [PRINT]. Repeat it for each
    # following design so different designs retain their own selected areas.
    return _join([pairs[0]] + [f"the {pair}" for pair in pairs[1:]])


def replace_print_design_placeholder(driver, replacement):
    return replace_email_body_pattern(driver, replacement, PRINT_DESIGN_PATTERN)
