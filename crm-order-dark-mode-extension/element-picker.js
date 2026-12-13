(() => {
  "use strict";
  function start({ ariaLabel, hint = "Click elements to hide them. Press Esc when finished.",
    isCurrent, pointedField, preference, onStop, keyboardPick = false }) {
    const listeners = new AbortController();
    const toolbar = document.createElement("div");
    toolbar.className = "crm-order-picker-toolbar";
    toolbar.setAttribute("role", "region");
    toolbar.setAttribute("aria-label", ariaLabel);
    const caption = document.createElement("span");
    caption.textContent = hint;
    const done = document.createElement("button");
    done.type = "button";
    done.textContent = "Done";
    const outline = document.createElement("div");
    outline.className = "crm-order-picker-outline";
    outline.hidden = true;
    toolbar.append(caption, done);
    document.body.append(toolbar, outline);
    done.focus();
    let saving = false;

    function stop() {
      listeners.abort();
      toolbar.remove();
      outline.remove();
      onStop();
    }

    function highlight(event) {
      const field = pointedField(event);
      const rects = field?.nodes.filter(node => !node.matches("br")).flatMap(node => [...node.getClientRects()]) || [];
      outline.hidden = !rects.length;
      outline.classList.toggle("crm-order-picker-outline-unhide", Boolean(field?.unhideKeys));
      const message = field ? `Click to ${field.unhideKeys ? "unhide" : "hide"} ${field.label}` : hint;
      if (caption.textContent !== message) caption.textContent = message;
      if (!rects.length) return;
      const left = Math.min(...rects.map(rect => rect.left));
      const top = Math.min(...rects.map(rect => rect.top));
      const right = Math.max(...rects.map(rect => rect.right));
      const bottom = Math.max(...rects.map(rect => rect.bottom));
      Object.assign(outline.style, {
        left: `${left}px`, top: `${top}px`, width: `${right - left}px`, height: `${bottom - top}px`
      });
    }

    const options = { capture: true, signal: listeners.signal };
    const swallow = event => {
      event.preventDefault();
      event.stopImmediatePropagation();
    };
    async function select(event) {
      if (event.target === done || !isCurrent()) {
        stop();
        return;
      }
      if (saving) return;
      const field = pointedField(event);
      if (!field) return;
      const rule = field.unhideKeys ? null : preference(field);
      if (!field.unhideKeys && !rule) {
        caption.textContent = "Point at a smaller element to pick it.";
        return;
      }
      saving = true;
      try {
        if (field.unhideKeys) {
          await chrome.storage.local.remove(field.unhideKeys);
        } else {
          const { key, value } = rule;
          await chrome.storage.local.set({ [key]: value === true ? true : { ...value, hiddenAt: Date.now() } });
        }
        if (listeners.signal.aborted) return;
        outline.hidden = true;
        caption.textContent = hint;
      } catch (_error) {
        if (!listeners.signal.aborted) caption.textContent = "Could not save visibility. Click to retry or press Esc.";
      } finally {
        saving = false;
      }
    }

    for (const type of ["pointerdown", "pointerup", "mousedown", "mouseup", "auxclick", "contextmenu"]) {
      window.addEventListener(type, swallow, options);
    }
    window.addEventListener("pointermove", event => {
      if (!saving) highlight(event);
    }, options);
    window.addEventListener("scroll", () => { outline.hidden = true; }, options);
    const activationKey = event => event.key === "Enter" || event.key === " ";
    window.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        swallow(event);
        stop();
      } else if (keyboardPick && activationKey(event)) {
        swallow(event);
        if (!event.repeat) void select(event);
      }
    }, options);
    if (keyboardPick) window.addEventListener("keyup", event => {
      if (activationKey(event)) swallow(event);
    }, options);
    window.addEventListener("click", event => {
      swallow(event);
      if (event.button === 0) void select(event);
    }, options);
    return stop;
  }

  globalThis.CRMElementPicker = Object.freeze({ start });
})();
