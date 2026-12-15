"""Exercise the real dashboard controls against local copyright fixtures."""

import os
from pathlib import Path
import tempfile
import unittest

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import Select, WebDriverWait


ROOT = Path(__file__).resolve().parents[1]


class CopyrightDashboardBrowserTests(unittest.TestCase):
    def test_shared_data_tab_dates_report_and_group_correction(self):
        driver_path = os.environ.get("CHROMEDRIVER")
        if not driver_path:
            self.skipTest("Set CHROMEDRIVER to run the offline Copyright Data browser check.")
        artifacts = ROOT / "runtime" / "debug"
        artifacts.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="copyright-dashboard-", dir=artifacts) as folder:
            fixture = Path(folder) / "dashboard.html"
            html = (ROOT / "ui_panel.html").read_text(encoding="utf-8")
            html = html.replace("window.location.replace(LOCAL_SERVER_ORIGIN + '/ui');", "", 1)
            fixture.write_text(html, encoding="utf-8")
            options = webdriver.ChromeOptions()
            options.add_experimental_option("prefs", {"download.default_directory": folder})
            for option in ("--headless=new", "--disable-background-networking", "--disable-gpu", "--no-sandbox",
                           "--window-size=1100,1000", f"--user-data-dir={Path(folder) / 'profile'}"):
                options.add_argument(option)
            with webdriver.Chrome(service=Service(driver_path), options=options) as driver:
                self.verify_dashboard(driver, fixture.as_uri(), Path(folder))

    def verify_dashboard(self, driver, fixture_url, download_dir):
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": """
            const first = new Date(2026, 11, 13, 12, 0).toISOString();
            const second = new Date(2026, 11, 14, 12, 0).toISOString();
            const latest = new Date(2026, 11, 14, 13, 0).toISOString();
            const one = {order_id:'1234567', method:'reachout', names:['Disney'], input:'Disney, WWE', completed_at:second};
            const two = {order_id:'1234567', method:'partial', names:['Walt Disney'], input:'Walt Disney', completed_at:first};
            const three = {order_id:'1234568', method:'full', names:['Disney'], input:'Disney <em> Studios', completed_at:first};
            const variants = [{key:'disney',name:'Disney'}, {key:'walt disney',name:'Walt Disney'}];
            const disney = {id:'disney',name:'Disney',variants,runs:[one,two,three]};
            const groups = [disney, {id:'wwe',name:'WWE',variants:[{key:'wwe',name:'WWE'}],
              runs:[{...one,names:['WWE'],completed_at:latest}]}];
            window.fetch = async (path, options) => {
              const data = {success:true, groups, rows:[], csrf_token:'fixture'};
              if (path === '/api/copyright-data/export') {
                return new Response('fixture workbook', {
                  headers: {'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'},
                });
              }
              if (path === '/api/copyright-data/groups/move') {
                window.fixtureMove = JSON.parse(options.body);
                disney.runs = [one, three];
                disney.variants = [variants[0]];
                groups.push({id:'new-id',name:'Walt Disney',variants:[variants[1]],runs:[two]});
              }
              return {ok:true,status:200,json:async()=>data};
            };
        """})
        driver.get(fixture_url)
        wait = WebDriverWait(driver, 6)

        def element(selector):
            return driver.find_element(By.CSS_SELECTOR, selector)

        element("#tabBtnProcessing").click()
        element("#processingDataTab").click()
        self.assertTrue(element("#stockIssueScan").is_displayed())
        self.assertTrue(element("#stockIssueExport").is_displayed())
        self.assertFalse(element("#copyrightDataExport").is_displayed())
        self.assertFalse(element("#processingDataMenu").is_displayed())
        element("#processingDataTab").click()
        wait.until(lambda _: element("#processingDataMenu").is_displayed())
        element("#processingDataTab").click()
        wait.until(lambda _: not element("#processingDataMenu").is_displayed())
        element("#processingDataTab").click()
        element("[data-processing-data=copyright-data]").click()
        wait.until(lambda _: "Disney" in element("#copyrightDataRows").text)
        driver.refresh()
        wait.until(lambda _: element("#copyrightDataTitle").is_displayed() and "Disney" in element("#copyrightDataRows").text)
        element("#tabBtnAutomation").click()
        driver.refresh()
        self.assertTrue(element("#tabAutomation").is_displayed())
        element("#tabBtnProcessing").click()
        self.assertEqual(element("#processingDataTab").text, "Copyright Data")
        element("#processingDataTab").click()
        wait.until(lambda _: "Disney" in element("#copyrightDataRows").text)
        self.assertEqual(element("#processingDataTab").text, "Copyright Data")
        self.assertFalse(element("#stockIssueScan").is_displayed())
        self.assertFalse(element("#stockIssueExport").is_displayed())
        self.assertTrue(element("#copyrightDataExport").is_displayed())
        self.assertTrue(element("#copyrightDataFilter").is_displayed())
        self.assertFalse(element("#copyrightDateFrom").is_displayed())
        self.assertFalse(element("#copyrightDateThrough").is_displayed())
        self.assertEqual(element("#copyrightDataRows tr:first-child button").text, "WWE")
        element("[data-copyright-sort=latest]").click()
        self.assertEqual(element("#copyrightDataRows tr:first-child button").text, "Disney")
        self.assertEqual(element("#copyrightDataRows tr:first-child td:nth-child(2)").text, "2")
        element("[data-copyright-sort=name]").click()
        element("[data-copyright-sort=name]").click()
        self.assertEqual(element("#copyrightDataRows tr:first-child button").text, "WWE")
        element("[data-copyright-sort=orderCount]").click()
        self.assertEqual(element("#copyrightDataRows tr:first-child button").text, "Disney")

        def enter_day(day):
            driver.execute_script("""
              const from = document.getElementById('copyrightDateFrom');
              const through = document.getElementById('copyrightDateThrough');
              from.value = through.value = arguments[0];
              through.dispatchEvent(new Event('input', {bubbles: true}));
            """, day)

        def filter_button(label):
            return driver.find_element(By.XPATH, f"//dialog[@id='copyrightDataFilterDialog']//button[text()='{label}']")

        def filter_day(day):
            element("#copyrightDataFilter").click()
            enter_day(day)
            filter_button("Apply filters").click()

        filter_day("2026-12-14")
        self.assertEqual(element("#copyrightDataRows tr:first-child td:nth-child(2)").text, "1")
        self.assertIn("active", element("#copyrightDataFilter").get_attribute("aria-label"))
        element("#copyrightDataFilter").click()
        self.assertEqual(element("#copyrightDateFrom").get_property("value"), "2026-12-14")
        enter_day("2026-12-13")
        filter_button("Cancel").click()
        self.assertIn("WWE", element("#copyrightDataRows").text)
        element("#copyrightDataFilter").click()
        filter_button("Clear filters").click()
        self.assertEqual(element("#copyrightDataRows tr:first-child td:nth-child(2)").text, "2")
        self.assertEqual(element("#copyrightDataFilter").get_attribute("aria-label"), "Filter copyright dates")
        filter_day("2026-12-13")
        self.assertNotIn("WWE", element("#copyrightDataRows").text)
        element("#copyrightDataExport").click()
        export = download_dir / "copyright-data.xlsx"
        wait.until(lambda _: export.is_file())
        self.assertEqual(export.read_text(encoding="utf-8"), "fixture workbook")
        element("#copyrightDataRows button").click()
        self.assertIn("Partial", element("#copyrightReportRows").text)
        self.assertIn("Full Cancel", element("#copyrightReportRows").text)
        self.assertNotIn("Reachout", element("#copyrightReportRows").text)
        self.assertIn("Disney <em> Studios", element("#copyrightReportRows").text)
        self.assertFalse(driver.find_elements(By.CSS_SELECTOR, "#copyrightReportRows em"))
        self.assertTrue(element("#copyrightReportRows a").text.startswith("#123456"))
        element("#copyrightGroupEditor summary").click()
        Select(element("#copyrightGroupEditor select[name=variants]")).select_by_visible_text("Walt Disney")
        Select(element("#copyrightGroupEditor select[name=destination]")).select_by_visible_text("New group")
        element("#copyrightGroupEditor button[type=submit]").click()
        wait.until(lambda _: not element("#copyrightReport").is_displayed() and "Walt Disney" in element("#copyrightDataRows").text)
        self.assertEqual(driver.execute_script("return window.fixtureMove"),
                         {"source": "disney", "variants": ["walt disney"], "destination": None})
        element("#processingDataTab").click()
        element("[data-processing-data=stock-issues]").click()
        driver.refresh()
        wait.until(lambda _: element("#stockIssueScan").is_displayed())
        self.assertTrue(element("#stockIssueScan").is_displayed())
        self.assertFalse(element("#copyrightDataTitle").is_displayed())
        driver.set_window_size(440, 850)
        element("#processingDataTab").click()
        wait.until(lambda _: element("#processingDataMenu").is_displayed())
        self.assertTrue(element("[data-processing-data=copyright-data]").is_displayed())
