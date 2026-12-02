"""Offline Address Validator regression for CRM replacing the shipping editor."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from selenium import webdriver
from selenium.webdriver.chrome.service import Service


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workers"))
import crm_validate_address as worker


class CrmAddressValidationBrowserTests(unittest.TestCase):
    def test_validation_popup_handles_unconfirmed_house_number_without_saving_address(self):
        driver_path = os.environ.get("CHROMEDRIVER")
        if not driver_path:
            self.skipTest("Set CHROMEDRIVER to run the offline Address Validator regression.")
        artifacts = ROOT / "runtime/debug/address_validation_tests"
        artifacts.mkdir(parents=True, exist_ok=True)
        profile = tempfile.TemporaryDirectory(prefix="chrome-", dir=artifacts)
        self.addCleanup(profile.cleanup)
        options = webdriver.ChromeOptions()
        for flag in ("--headless=new", "--disable-background-networking", "--disable-sync", "--no-sandbox", "--no-first-run"):
            options.add_argument(flag)
        options.add_argument(f"--user-data-dir={profile.name}")
        driver = webdriver.Chrome(service=Service(driver_path), options=options)
        self.addCleanup(driver.quit)

        for suggestions, expected in (
            ([], "validation_popup_empty"),
            (
                [
                    "108 W EXAMPLE ST MESA AZ 85201-1234",
                    "108 W EXAMPLE ST MESA AZ 85201-1235",
                    "1108 EXAMPLE TRCE MESA AZ 85201-1234",
                ],
                "missing_street_number_shipping_issue_ready",
            ),
        ):
            with self.subTest(outcome=expected):
                driver.get("about:blank")
                driver.execute_script("""
                    const suggestions = arguments[0];
                    window.actions = [];
                    document.body.innerHTML = `
                      <main>
                        <h3>Address Validation</h3>
                        <button id="other-cancel">cancel</button>
                        <section id="order-shipping">
                          <h4>Shipping Transaction</h4>
                          <div>Example Recipient</div><div>Example Trace</div><div>#108</div><div>Mesa, AZ, 85201</div>
                          <button ng-click="openShippingTransactionModal()">edit</button>
                        </section>
                      </main>`;
                    document.querySelector('#other-cancel').onclick = () => window.actions.push('other-cancel');
                    document.querySelector('#order-shipping button').onclick = () => {
                      document.body.insertAdjacentHTML('beforeend', `
                        <div class="modal" id="shipping-editor"><div class="modal-dialog"><div class="modal-content">
                          <h3>Shipping Transaction for Example Recipient</h3>
                          <input name="shipTo" value="Example Recipient">
                          <input name="address1" value="Example Trace">
                          <input name="address2" value="#108">
                          <input name="city" value="Mesa">
                          <select ng-model="address.stateId"><option>Arizona</option></select>
                          <input name="zip" value="85201">
                          <button id="verify">Save &amp; Verify Address</button>
                          <button id="save">save</button>
                        </div></div></div>`);
                      document.querySelector('#save').onclick = () => window.actions.push('save');
                      document.querySelector('#verify').onclick = () => {
                        window.actions.push('verify');
                        document.querySelector('#shipping-editor').remove();
                        document.querySelector('main').insertAdjacentHTML('beforeend', `
                          <div class="modal" id="validation"><div class="modal-dialog"><div class="modal-content">
                            <h3>Address Validation</h3>
                            <div>${suggestions.map(text => `<label><input type="radio" name="candidate"> ${text}</label>`).join('')}</div>
                            <button id="cancel-validation">cancel</button>
                            <button id="select-candidate">select</button>
                          </div></div></div>`);
                        document.querySelector('#cancel-validation').onclick = () => {
                          window.actions.push('cancel-validation');
                          document.querySelector('#validation').remove();
                        };
                        document.querySelector('#select-candidate').onclick = () => window.actions.push('select-candidate');
                      };
                    };
                """, suggestions)

                with (
                    mock.patch.object(worker, "_open_target_order", return_value="5000043"),
                    mock.patch.object(worker, "safe_get_with_partial_load", side_effect=AssertionError("Unexpected navigation")),
                    mock.patch.object(worker, "_reload_order_for_shipping_issue") as reload_order,
                    mock.patch.object(worker, "_add_shipping_issue_sales_note", return_value={"dry_run": True}) as note,
                    mock.patch.object(worker, "_apply_order_status", return_value={"dry_run": True}) as status,
                    mock.patch.object(worker, "_read_order_totals_shipping_value", return_value=""),
                    mock.patch.object(worker, "send_paid_rush_notification"),
                ):
                    result = worker._evaluate_and_resolve_order(driver, "5000043", dry_run=True)

                self.assertEqual(result["outcome"], expected)
                self.assertEqual(result["final_address"], result["original_address"])
                self.assertEqual(result["final_address"]["address"], "Example Trace")
                self.assertEqual(result["final_address"]["address_cont"], "#108")
                self.assertEqual(driver.execute_script("return window.actions"), ["verify", "cancel-validation"])
                if suggestions:
                    self.assertTrue(result["success"])
                    self.assertEqual(result["issue_label"], "Missing Street Number")
                    reload_order.assert_called_once_with(driver, mock.ANY, "5000043")
                    note.assert_called_once_with(driver, "Incomplete shipping address", dry_run=True)
                    status.assert_called_once_with(driver, "Issue - Shipping", dry_run=True)
                else:
                    self.assertTrue(result["manual_review_required"])
                    self.assertFalse(result["success"])
                    reload_order.assert_not_called()
                    note.assert_not_called()
                    status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
