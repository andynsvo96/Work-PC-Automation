"""Verify extension estimates against a local SanMar inventory drawer fixture."""
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait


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
GRID = '<form id="inventory-grid-form"><table class="inventory-grid"><tbody>' + "".join(
    f'<tr data-testid="inventory-warehouse-row"><th data-testid="inventory-warehouse-title-cell">'
    f'<button type="button" data-testid="inventory-warehouse-show-cutoff-modal-button" '
    f'data-code="{code}">{name}</button><br>{"<span>(Primary)</span>" if code == "5" else ""}</th>'
    '<td><input type="number" value="7" data-testid="inventory-warehouse-input-cell"></td></tr>'
    for code, name in WAREHOUSES.items()
) + '</tbody></table></form>'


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

    def start(self, instant):
        self.driver.get("data:text/html;charset=utf-8," + quote("<!doctype html><body><main></main></body>"))
        self.driver.execute_script("""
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
        """, instant)
        self.driver.execute_script(self.source)
        self.assertEqual(self.rows(), {})
        self.replace_drawer()

    def replace_drawer(self):
        self.driver.execute_script("document.querySelector('main').innerHTML = arguments[0];", GRID)
        WebDriverWait(self.driver, 3).until(lambda _: len(self.rows()) == 9)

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
            "5": ["Est. Pickup: Today", "Order By: 1:00 p.m. ET"],
            "31": ["Est. Delivery: Wed 12/9", "Order By: 4:00 p.m. ET"],
            "2": ["Est. Delivery: Thu 12/10", "Order By: 4:00 p.m. ET"],
            "6": ["Est. Delivery: Fri 12/11", "Order By: 4:00 p.m. ET"],
            "7": ["Est. Delivery: Fri 12/11", "Order By: 4:00 p.m. CT"],
            "3": ["Est. Delivery: Fri 12/11", "Order By: 4:00 p.m. CT"],
            "12": ["Est. Delivery: Mon 12/14", "Order By: 4:00 p.m. MST"],
            "4": ["Est. Delivery: Mon 12/14", "Order By: 3:00 p.m. PT"],
            "1": ["Est. Delivery: Mon 12/14", "Order By: 3:00 p.m. PT"],
        })
        self.assertEqual(self.driver.execute_script("return window.fixtureDelay;"), 1000)
        self.replace_drawer()
        self.assertEqual(self.driver.execute_script("""
            const primary = document.querySelector('[data-code="5"]').parentElement;
            const button = primary.querySelector('button');
            let clicks = 0;
            button.onclick = () => clicks++;
            button.click();
            return [primary.querySelector('span').textContent, primary.querySelectorAll('.crm-sanmar-delivery').length,
                primary.nextElementSibling.querySelector('input').value, clicks];
        """), ["(Primary)", 1, "7", 1])

    def test_updates_at_cutoffs_and_after_eastern_midnight(self):
        self.start("2026-12-07T17:59:59Z")
        self.assertEqual(self.tick("2026-12-07T18:00:00Z"), 60_000)
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Tue 12/8", "Pickup next business day"])
        self.tick("2026-12-07T21:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Thu 12/10", "Ships next business day"])
        self.assertEqual(self.rows()["6"], ["Est. Delivery: Mon 12/14", "Ships next business day"])
        self.assertEqual(self.rows()["3"][1], "Order By: 4:00 p.m. CT")
        self.tick("2026-12-07T22:00:00Z")
        self.assertEqual(self.rows()["3"], ["Est. Delivery: Mon 12/14", "Ships next business day"])
        self.assertEqual(self.rows()["4"][1], "Order By: 3:00 p.m. PT")
        self.tick("2026-12-07T23:00:00Z")
        self.assertEqual(self.rows()["4"], ["Est. Delivery: Tue 12/15", "Ships next business day"])
        self.tick("2026-12-08T05:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Thu 12/10", "Order By: 4:00 p.m. ET"])
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Today", "Order By: 1:00 p.m. ET"])
        self.assertEqual(self.rows()["3"][1], "Ships next business day")

    def test_phoenix_stays_on_arizona_time_during_daylight_saving(self):
        self.start("2026-06-08T22:59:59Z")
        self.assertEqual(self.rows()["12"][1], "Order By: 4:00 p.m. MST")
        self.assertEqual(self.rows()["4"][1], "Ships next business day")
        self.tick("2026-06-08T23:00:00Z")
        self.assertEqual(self.rows()["12"], ["Est. Delivery: Tue 6/16", "Ships next business day"])

    def test_weekends_and_holiday_rollovers(self):
        self.start("2026-05-22T21:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Tue 5/26", "Pickup next business day"])
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Thu 5/28", "Ships next business day"])
        self.tick("2026-07-03T14:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Mon 7/6", "Pickup next business day"])
        self.tick("2026-12-22T16:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Thu 12/24", "Order By: 4:00 p.m. ET"])
        self.tick("2026-12-24T16:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Mon 12/28", "Pickup next business day"])
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Wed 12/30", "Ships next business day"])
        self.tick("2026-12-30T16:00:00Z")
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Tue 1/5", "Order By: 4:00 p.m. ET"])
        self.tick("2026-12-31T16:00:00Z")
        self.assertEqual(self.rows()["5"], ["Est. Pickup: Mon 1/4", "Pickup next business day"])
        self.assertEqual(self.rows()["31"], ["Est. Delivery: Wed 1/6", "Ships next business day"])
