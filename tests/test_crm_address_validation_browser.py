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
    def test_rejected_validation_popup_keeps_original_address_for_review(self):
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
            (["108 W EXAMPLE ST MESA AZ 85201-1234", "108 W EXAMPLE ST MESA AZ 85201-1235"], "validated_candidate_mismatch"),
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

                with mock.patch.object(worker, "_open_target_order", return_value="5000043"), \
                     mock.patch.object(worker, "safe_get_with_partial_load", side_effect=AssertionError("Unexpected navigation")):
                    result = worker._evaluate_and_resolve_order(driver, "5000043")

                self.assertEqual(result["outcome"], expected)
                self.assertTrue(result["manual_review_required"])
                self.assertFalse(result["success"])
                self.assertEqual(result["final_address"], result["original_address"])
                self.assertEqual(result["final_address"]["address"], "Example Trace")
                self.assertEqual(result["final_address"]["address_cont"], "#108")
                self.assertEqual(driver.execute_script("return window.actions"), ["verify", "cancel-validation"])


if __name__ == "__main__":
    unittest.main()
