// Read-only Angular metadata, shared with the queued worker's live validation.
function embDesignScopeFunction(orderScope, name) {
  for (let scope = orderScope; scope; scope = scope.$parent) {
    if (typeof scope[name] === 'function') return scope[name].bind(scope);
  }
  return null;
}

function readEmbPrintAreas(orderScope, design) {
  const describe = embDesignScopeFunction(orderScope, 'setPrintMethodDescription');
  const describeArea = embDesignScopeFunction(orderScope, 'setPrintAreaTemplateDescription');
  const clean = value => String(value || '').replace(/\s+/g, ' ').trim();
  return (design.printAreas || []).filter(area => area && area.crudAction !== 'd').map(area => {
      const method = area.printMethodDescription || area.methodDescription ||
        area.printMethod?.description || area.printMethodTemplate?.description || (describe && describe(area));
      let description = [area.description, area.printAreaDescription, area.printArea?.description,
        area.printAreaTemplate?.description].find(value => clean(value));
      if (!description && describeArea) {
        try { description = describeArea(area); } catch (_) {}
      }
      return { area, description: clean(description), method: clean(method) };
  });
}

function readEmbDesignMethods() {
  const context = CRMOrderScanReader.context();
  return context.resource.designs.map((design, index) => {
    const printAreas = readEmbPrintAreas(context.scope, design).map(({ description, method }) => ({ description, method }));
    const methods = printAreas.map(area => area.method);
    return {
      tab_number: index + 1,
      design_name: CRMOrderScanReader.designName(design),
      available: design.crudAction !== 'd',
      // Complicated EMB also applies after a design has been switched to ink.
      eligible: design.crudAction !== 'd' && methods.length > 0 && methods.every(Boolean),
      methods,
      print_areas: printAreas
    };
  });
}
