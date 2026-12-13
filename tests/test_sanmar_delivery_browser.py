"""Verify extension estimates against a local SanMar inventory drawer fixture."""
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import Select, WebDriverWait


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "crm-order-dark-mode-extension"
WAREHOUSES = {
    "5": "Robbinsville, NJ",
    "31": "Richmond, VA",
    "2": "Cincinnati, OH",
    "6": "Jacksonville, FL",
    "7": "Minneapolis, MN",
    "3": "Dallas, TX",
    "12": "Phoenix, AZ",
    "4": "Reno, NV",
    "1": "Seattle, WA",
    "99": "Unknown Warehouse",
}
DRAWER = '''<div id="offcanvas-drawer"><div><span>Companions:</span>
    <div data-testid="drawer-companions-select"><div class="vs__dropdown-header">No Companions Available</div></div>
    </div><form id="inventory-grid-form"><table class="inventory-grid">
    <thead><tr><th>Size</th><th>M</th></tr></thead><tbody>''' + "".join(
    f'<tr data-testid="inventory-warehouse-row"><th data-testid="inventory-warehouse-title-cell">'
    f'<button type="button" data-testid="inventory-warehouse-show-cutoff-modal-button" '
    f'data-code="{code}">{name}</button><br>'
    + ('<span class="d-inline-block font-size-xs">(Primary)</span>' if code == "5" else "") + '</th>'
    '<td><input type="number" value="7" data-testid="inventory-warehouse-input-cell"></td></tr>'
    for code, name in WAREHOUSES.items()
) + '</tbody><tfoot><tr><td colspan="2">Open Backorders</td></tr></tfoot></table></form></div>'
MACH6_ORDER = ["12", "4", "1", "3", "7", "2", "5", "6", "31", "99"]


@unittest.skipUnless(os.environ.get("SANMAR_FIXTURE_CHROMEDRIVER"), "Set SANMAR_FIXTURE_CHROMEDRIVER for local Chrome tests")
class SanMarDeliveryBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        profile_root = ROOT / "runtime" / "generated_profiles"
        profile_root.mkdir(parents=True, exist_ok=True)
        profile = tempfile.TemporaryDirectory(prefix="sanmar_delivery_", dir=profile_root)
        cls.addClassCleanup(profile.cleanup)
        options = webdriver.ChromeOptions()
        if os.environ.get("SANMAR_FIXTURE_CHROME"):
            options.binary_location = os.environ["SANMAR_FIXTURE_CHROME"]
        if os.name == "nt":
            options.add_argument("--no-sandbox")  # Isolated offline fixture profile only.
        for option in ("--headless=new", "--disable-background-networking", "--disable-sync", "--no-first-run"):
            options.add_argument(option)
        options.add_argument(f"--user-data-dir={profile.name}/chrome")
        service = Service(os.environ["SANMAR_FIXTURE_CHROMEDRIVER"])
        cls.driver = webdriver.Chrome(service=service, options=options)
        cls.addClassCleanup(cls.driver.quit)
        cls.source = (EXTENSION / "sanmar-delivery.js").read_text(encoding="utf-8")
        cls.styles = (EXTENSION / "sanmar-delivery.css").read_text(encoding="utf-8")

    def start(self, instant):
        page = "<!doctype html><style>.d-inline-block { display: inline-block !important; }</style><body><main></main>"
        self.driver.get("data:text/html;charset=utf-8," + quote(page))
        self.driver.execute_script("""
            const style = document.createElement('style');
            style.textContent = arguments[1];
            document.head.append(style);
            window.fixtureNow = Date.parse(arguments[0]);
            window.Date = class extends Date {
                constructor(...args) { super(...(args.length ? args : [window.fixtureNow])); }
                static now() { return window.fixtureNow; }
            };
            window.setTimeout = (callback, delay) => {
                window.fixtureTick = callback;
                window.fixtureDelay = delay;
                return 1;
            };
        """, instant, self.styles)
        self.driver.execute_script(self.source)
        self.assertEqual(self.rows(), {})
        self.replace_drawer()

    def replace_drawer(self, view="rush-order-tees"):
        self.driver.execute_script("document.querySelector('main').innerHTML = arguments[0];", DRAWER)
        WebDriverWait(self.driver, 3).until(lambda _: len(self.rows()) == (10 if view == "mach6" else 9))

    def view_picker(self):
        return Select(self.driver.find_element(By.CSS_SELECTOR, ".crm-sanmar-view-as select"))

    def warehouse_order(self):
        return self.driver.execute_script("""
            return Array.from(document.querySelectorAll('#inventory-grid-form tbody [data-code]'), button => button.dataset.code);
        """)

    def tick(self, instant):
        return self.driver.execute_async_script("""
            const [instant, done] = arguments;
            window.fixtureNow = Date.parse(instant);
            window.fixtureTick();
            requestAnimationFrame(() => done(window.fixtureDelay));
        """, instant)

    def rows(self):
        return self.driver.execute_script("""
            return Object.fromEntries(Array.from(document.querySelectorAll('.crm-sanmar-delivery'), details => [
                details.parentElement.querySelector('button').dataset.code,
                Array.from(details.children, line => line.textContent),
            ]));
        """)

    def test_baseline_estimates_and_dynamic_drawer(self):
        self.start("2026-12-07T17:59:59Z")
        self.assertEqual(self.rows(), {
            "5": ["Est. Pickup: Today", "Order By: 1:00 PM EST"],
            "31": ["Est. Delivery: Tue 12/8", "Order By: 4:00 PM EST"],
            "2": ["Est. Delivery: Wed 12/9", "Order By: 4:00 PM EST"],
            "6": ["Est. Delivery: Thu 12/10", "Order By: 4:00 PM EST"],
            "7": ["Est. Delivery: Thu 12/10", "Order By: 5:00 PM EST"],
            "3": ["Est. Delivery: Thu 12/10", "Order By: 5:00 PM EST"],
            "12": ["Est. Delivery: Fri 12/11", "Order By: 6:00 PM EST"],
            "4": ["Est. Delivery: Mon 12/14", "Order By: 6:00 PM EST"],
            "1": ["Est. Delivery: Mon 12/14", "Order By: 6:00 PM EST"],
        })
        self.assertEqual(self.driver.execute_script("return window.fixtureDelay;"), 1000)
        self.replace_drawer()
        self.assertEqual(self.driver.execute_script("""
            const primary = document.querySelector('[data-code="5"]').parentElement;
            const button = primary.querySelector('button');
            let clicks = 0;
            button.onclick = () => clicks++;
            button.click();
            const details = primary.querySelectorAll('.crm-sanmar-delivery');
            const breaks = document.querySelectorAll('th:has(> .crm-sanmar-delivery) > br');
            return {
                badgeDisplay: getComputedStyle(primary.querySelector('span.font-size-xs')).display,
                allBreaksHidden: Array.from(breaks).every(node => getComputedStyle(node).display === 'none'),
                detailMargin: getComputedStyle(details[0]).marginBlock,
                detailCount: details.length,
                quantity: primary.nextElementSibling.querySelector('input').value,
                clicks,
            };
        """), {
            "badgeDisplay": "none", "allBreaksHidden": True, "detailMargin": "0px",
            "detailCount": 1, "quantity": "7", "clicks": 1,
        })

    def test_updates_at_cutoffs_and_after_eastern_midnight(self):
        self.start("2026-12-07T17:59:59Z")
        self.assertEqual(self.tick("2026-12-07T18:00:00Z"), 60_000)
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Tue 12/8", "Pickup next business day"])
        self.tick("2026-12-07T21:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Wed 12/9", "Ships next business day"])
        self.assertEqual(self.rows()["2"], ["Est. Delivery: Thu 12/10", "Ships next business day"])
        self.assertEqual(self.rows()["6"], ["Est. Delivery: Fri 12/11", "Ships next business day"])
        self.assertEqual(self.rows()["3"][1], "Order By: 5:00 PM EST")
        self.tick("2026-12-07T22:00:00Z")
        self.assertEqual(self.rows()["3"], ["Est. Delivery: Fri 12/11", "Ships next business day"])
        self.assertEqual(self.rows()["4"][1], "Order By: 6:00 PM EST")
        self.tick("2026-12-07T23:00:00Z")
        self.assertEqual(self.rows()["12"], ["Est. Delivery: Mon 12/14", "Ships next business day"])
        self.assertEqual(self.rows()["4"], ["Est. Delivery: Tue 12/15", "Ships next business day"])
        self.tick("2026-12-08T05:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Wed 12/9", "Order By: 4:00 PM EST"])
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Today", "Order By: 1:00 PM EST"])
        self.assertEqual(self.rows()["3"][1], "Ships next business day")

    def test_phoenix_stays_on_arizona_time_during_daylight_saving(self):
        self.start("2026-06-08T22:59:59Z")
        self.assertEqual(self.rows()["12"][1], "Order By: 7:00 PM EDT")
        self.assertEqual(self.rows()["4"][1], "Ships next business day")
        self.tick("2026-06-08T23:00:00Z")
        self.assertEqual(self.rows()["12"], ["Est. Delivery: Mon 6/15", "Ships next business day"])

    def test_weekends_and_holiday_rollovers(self):
        self.start("2026-05-22T21:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Tue 5/26", "Pickup next business day"])
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Wed 5/27", "Ships next business day"])
        self.tick("2026-07-03T14:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Mon 7/6", "Pickup next business day"])
        self.tick("2026-12-23T16:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Thu 12/24", "Order By: 4:00 PM EST"])
        self.tick("2026-12-24T16:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Mon 12/28", "Pickup next business day"])
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Tue 12/29", "Ships next business day"])
        self.tick("2026-12-30T16:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Mon 1/4", "Order By: 4:00 PM EST"])
        self.tick("2026-12-31T16:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Mon 1/4", "Pickup next business day"])
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Tue 1/5", "Ships next business day"])

    def test_mach6_switch_sorts_and_preserves_the_native_stock_form(self):
        self.start("2026-12-07T17:59:59Z")
        self.assertEqual(self.view_picker().first_selected_option.text, "Rush Order Tees")
        self.assertEqual(self.warehouse_order(), list(WAREHOUSES))
        companions = self.driver.find_element(By.CSS_SELECTOR, '[data-testid="drawer-companions-select"]')
        self.assertFalse(companions.is_displayed())
        self.driver.execute_script("""
            const row = document.querySelector('[data-code="12"]').closest('tr');
            window.phoenixInput = row.querySelector('input');
            window.phoenixInput.value = '17';
            window.phoenixInput.addEventListener('input', () => window.phoenixChanged = true);
        """)

        self.view_picker().select_by_visible_text("Mach6")
        WebDriverWait(self.driver, 3).until(lambda _: self.warehouse_order() == MACH6_ORDER)
        self.assertEqual(self.rows(), {
            "12": ["Est. Delivery: Wed 12/9", "Order By: 6:00 PM EST"],
            "4": ["Est. Delivery: Wed 12/9", "Order By: 7:00 PM EST"],
            "1": ["Est. Delivery: Thu 12/10", "Order By: 7:00 PM EST"],
            "3": ["Est. Delivery: Thu 12/10", "Order By: 5:00 PM EST"],
            "7": ["Est. Delivery: Fri 12/11", "Order By: 5:00 PM EST"],
            "2": ["Est. Delivery: Fri 12/11", "Order By: 4:00 PM EST"],
            "6": ["Est. Delivery: Mon 12/14", "Order By: 4:00 PM EST"],
            "31": ["Est. Delivery: Mon 12/14", "Order By: 4:00 PM EST"],
            "5": ["Est. Delivery: Fri 12/11", "Order By: 4:00 PM EST"],
            "99": ["Est. Delivery: Unavailable", ""],
        })
        self.assertEqual(self.driver.execute_script("""
            const table = document.querySelector('#inventory-grid-form table');
            const phoenixInput = table.tBodies[0].rows[0].querySelector('input');
            phoenixInput.dispatchEvent(new Event('input', { bubbles: true }));
            return [phoenixInput === window.phoenixInput, phoenixInput.value, window.phoenixChanged,
                    table.tHead.textContent, table.tFoot.textContent];
        """), [True, "17", True, "SizeM", "Open Backorders"])

        self.view_picker().select_by_visible_text("Rush Order Tees")
        WebDriverWait(self.driver, 3).until(lambda _: self.warehouse_order() == list(WAREHOUSES))
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Today", "Order By: 1:00 PM EST"])
        self.assertNotIn("99", self.rows())
        self.assertEqual(self.driver.execute_script("return window.phoenixInput.value;"), "17")

    def test_mach6_cutoffs_and_rebuilt_drawer_with_real_companions(self):
        self.start("2026-12-07T20:59:59Z")
        self.view_picker().select_by_visible_text("Mach6")
        WebDriverWait(self.driver, 3).until(lambda _: self.warehouse_order() == MACH6_ORDER)
        self.tick("2026-12-07T21:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Delivery: Mon 12/14", "Ships next business day"])
        self.assertEqual(self.rows()["7"], ["Est. Delivery: Fri 12/11", "Order By: 5:00 PM EST"])

        phoenix = self.driver.find_element(By.CSS_SELECTOR, 'tr:has([data-code="12"]) input')
        self.driver.execute_script("arguments[0].focus();", phoenix)
        self.tick("2026-12-07T23:00:00Z")
        self.assertEqual(self.rows()["12"], ["Est. Delivery: Thu 12/10", "Ships next business day"])
        self.assertEqual(self.rows()["4"], ["Est. Delivery: Wed 12/9", "Order By: 7:00 PM EST"])
        self.assertEqual(self.driver.switch_to.active_element, phoenix)
        self.driver.execute_script("arguments[0].blur();", phoenix)
        WebDriverWait(self.driver, 3).until(lambda _: self.warehouse_order()[:2] == ["4", "12"])
        self.tick("2026-12-24T20:00:00Z")
        self.assertEqual(self.rows()["12"], ["Est. Delivery: Wed 12/30", "Ships next business day"])

        self.replace_drawer(view="mach6")
        self.assertEqual(self.view_picker().first_selected_option.text, "Mach6")
        self.assertEqual(self.warehouse_order(), MACH6_ORDER)
        self.driver.execute_script("""
            document.querySelector('.vs__dropdown-header').firstChild.data = 'Options (1)';
        """)
        companions = self.driver.find_element(By.CSS_SELECTOR, '[data-testid="drawer-companions-select"]')
        WebDriverWait(self.driver, 3).until(lambda _: companions.is_displayed())
        self.assertEqual(self.view_picker().first_selected_option.text, "Mach6")
