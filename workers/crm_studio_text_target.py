"""Reuse the operator's selected position on comparable Design Studio artwork."""

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.actions.action_builder import ActionBuilder
from selenium.webdriver.support.ui import WebDriverWait


RECORD_REFERENCE = """
window.addEventListener('click', event => {
    if (!event.isTrusted || event.button !== 0) return;
    const surface = event.target.closest?.('canvas,svg');
    const rect = surface?.getBoundingClientRect();
    if (!rect || rect.width < 200 || rect.height < 200) return;
    window.__crmConsolidateTarget = {
        tag: surface.localName,
        x: (event.clientX - rect.left) / rect.width,
        y: (event.clientY - rect.top) / rect.height,
        aspect: rect.width / rect.height
    };
}, true);
"""

MATCH_REFERENCE = """
const reference = arguments[0];
const positions = [];
for (const surface of document.querySelectorAll(reference.tag)) {
    const rect = surface.getBoundingClientRect();
    if (rect.width < 200 || rect.height < 200 ||
        Math.abs(rect.width / rect.height / reference.aspect - 1) > 0.02) continue;
    const x = Math.round(rect.left + reference.x * rect.width);
    const y = Math.round(rect.top + reference.y * rect.height);
    const hit = document.elementFromPoint(x, y);
    if (surface.contains(hit)) positions.push([x, y]);
}
return positions.length === 1 ? positions[0] : null;
"""

ACTIVE_ORDER_NOTICE = r"""
const buttons = Array.from(document.querySelectorAll('button')).filter(button => {
    if (button.innerText.trim() !== 'Continue' || button.disabled || !button.getClientRects().length) return false;
    for (let panel = button.parentElement, i = 0; panel && i < 6 && panel !== document.body; panel = panel.parentElement, i++) {
        const text = panel.innerText.replace(/\s+/g, ' ');
        if (text.includes('has an ACTIVE ORDER in progress') && text.includes('this design cannot be changed')) return true;
    }
    return false;
});
return buttons.length === 1 ? buttons[0] : null;
"""


def dismiss_active_order_notice(driver):
    notice = driver.execute_script(ACTIVE_ORDER_NOTICE)
    if notice:
        notice.click()
        return True
    return False


def select_reference_position(driver, reference, correct_page):
    """Select an unambiguous artwork position while leaving Studio text intact."""
    if (
        not reference
        or reference.get("tag") not in {"canvas", "svg"}
        or not (0 <= reference["x"] <= 1 and 0 <= reference["y"] <= 1)
    ):
        return False
    notice_dismissed = False

    def find_position(browser):
        nonlocal notice_dismissed
        if not correct_page(browser):
            return None
        if not notice_dismissed:
            notice_dismissed = dismiss_active_order_notice(browser)
        return browser.execute_script(MATCH_REFERENCE, reference)

    try:
        x, y = WebDriverWait(driver, 8).until(find_position)
    except TimeoutException:
        return False
    pointer = ActionBuilder(driver)
    pointer.pointer_action.move_to_location(x, y)
    pointer.pointer_action.click()
    pointer.perform()
    return True
