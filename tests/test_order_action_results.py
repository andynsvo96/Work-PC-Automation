import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "workers"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import crm_copyright_cancel as worker  # noqa: E402


class OrderActionEmailResultTests(unittest.TestCase):
    def setUp(self):
        audit = mock.patch("automation_runtime.log_automation_result")
        audit.start()
        self.addCleanup(audit.stop)
        artifacts = ROOT / "runtime" / "debug"
        artifacts.mkdir(parents=True, exist_ok=True)
        self.temp_dir = tempfile.TemporaryDirectory(dir=artifacts)
        self.addCleanup(self.temp_dir.cleanup)
        self.args = SimpleNamespace(
            order_id="5408963",
            order_url="",
            process="oversize_emb_to_hdd",
            reason="",
            emb_designs_json="",
            dry_run=False,
            visible=False,
            attach_browser=False,
            debugger_address="127.0.0.1:9222",
            login_wait_seconds=0,
            skip_refund_click=False,
            skip_from_selection=False,
            skip_ready_verify=False,
            keep_browser_open=False,
            keep_browser_open_on_error=False,
            result_file=str(Path(self.temp_dir.name) / "result.json"),
        )
        self.details = {
            "order_id": self.args.order_id,
            "process": self.args.process,
            "dry_run": False,
            "crm_action": {"sales_note": {"updated": True}},
            # An older worker result must still fail safely on recovery.
            "salesforce": {
                "sent": False,
                "skipped": True,
                "skip_reason": "salesforce_contact",
                "message": "Salesforce Contact email was skipped by an older worker.",
            },
        }

    def read_result(self):
        return json.loads(Path(self.args.result_file).read_text(encoding="utf-8"))

    def test_contact_skip_fails_order_and_preserves_crm_details(self):
        with mock.patch.object(worker, "process_single_order", return_value=self.details):
            exit_code = worker.run_process_order(self.args)

        payload = self.read_result()
        self.assertEqual(exit_code, 1)
        self.assertFalse(payload["success"])
        self.assertEqual(payload["message"], "Order failed: " + self.details["salesforce"]["message"])
        self.assertEqual(payload["order_id"], "5408963")
        self.assertEqual(payload["crm_action"], self.details["crm_action"])
        self.assertEqual(payload["salesforce"], self.details["salesforce"])

    def test_contact_skip_fails_email_recovery(self):
        with mock.patch.object(worker, "send_salesforce_email_single_order", return_value=self.details):
            exit_code = worker.run_send_email_order(self.args)

        payload = self.read_result()
        self.assertEqual(exit_code, 1)
        self.assertFalse(payload["success"])
        self.assertIn(self.details["salesforce"]["message"], payload["message"])
        self.assertFalse(payload["salesforce"]["sent"])
        self.assertEqual(payload["order_id"], "5408963")

    def test_contact_skip_fails_dry_run_and_preserves_failure(self):
        self.args.dry_run = True
        self.details["dry_run"] = True
        self.details["salesforce"]["dry_run"] = True
        with mock.patch.object(worker, "process_single_order", return_value=self.details):
            exit_code = worker.run_process_order(self.args)

        self.assertEqual(exit_code, 1)
        self.assertFalse(self.read_result()["success"])

    def test_supported_outcomes_still_complete_successfully(self):
        cases = [
            (False, {"sent": True, "activity_verified": True}),
            (False, {"sent": False, "skipped": True, "skip_reason": "matching_email_already_sent"}),
            (True, {"sent": False, "dry_run": True}),
            (False, None),  # Non-email workflows retain their existing success.
        ]
        for dry_run, salesforce in cases:
            with self.subTest(dry_run=dry_run, salesforce=salesforce):
                self.args.dry_run = dry_run
                details = {"order_id": "5408963", "dry_run": dry_run, "salesforce": salesforce}
                with mock.patch.object(worker, "process_single_order", return_value=details):
                    exit_code = worker.run_process_order(self.args)

                self.assertEqual(exit_code, 0)
                self.assertTrue(self.read_result()["success"])


if __name__ == "__main__":
    unittest.main()
