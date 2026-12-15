from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

import copyright_data
import server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
import crm_copyright_cancel as worker


class CopyrightDataTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def add(self, order, names, method="reachout"):
        copyright_data.record_run(self.root, order, method, names)

    def test_formats_a_list_for_messages_without_altering_the_input(self):
        self.assertEqual(copyright_data.format_reason("WWE"), "WWE")
        self.assertEqual(copyright_data.format_reason("Disney, WWE"), "Disney and WWE")
        self.assertEqual(copyright_data.format_reason("Disney,WWE, Philadelphia Eagles"),
                         "Disney, WWE, and Philadelphia Eagles")
        self.assertEqual(copyright_data.format_reason("Disney, WWE, and Philadelphia Eagles"),
                         "Disney, WWE, and Philadelphia Eagles")
        with self.assertRaisesRegex(ValueError, "without empty entries"):
            copyright_data.parse_names("Disney,, WWE")
        for method in (worker.COPYRIGHT_CANCEL_PROCESS, worker.COPYRIGHT_REACHOUT_PROCESS):
            self.assertIn("Disney and WWE", worker._cancel_sales_note("Disney, WWE", method))
            self.assertIn("Disney, WWE", worker._cancel_sales_note("Disney, WWE", method, format_copyright=False))
        self.assertIn("Disney, WWE", worker._cancel_sales_note("Disney, WWE", worker.COPYRIGHT_REMOVAL_PROCESS))

    def test_groups_aliases_and_typo_variants_with_one_entry_per_group_per_run(self):
        self.assertEqual(copyright_data.load_groups(self.root), [])
        self.add("1234567", "Disney,  Walt Disney, Philadelphia Eagles", "full")
        self.add("1234567", "Disney", "partial")
        self.add("1234568", "Disney Studios")
        self.add("1234569", "World Wreslting Entertainment")
        self.add("1234570", "WWE")
        self.add("1234571", "World Wrestling Entertainment, Diseny")
        groups = {group["id"]: group for group in copyright_data.load_groups(self.root)}
        self.assertEqual(set(groups), {"disney", "philadelphia-eagles", "wwe"})
        disney = groups["disney"]
        self.assertEqual(disney["name"], "Disney")
        self.assertEqual(len(disney["runs"]), 4)
        self.assertEqual(disney["runs"][-1]["names"], ["Disney", "Walt Disney"])
        self.assertEqual(disney["runs"][-1]["method"], "full")
        self.assertEqual(disney["runs"][-1]["input"], "Disney,  Walt Disney, Philadelphia Eagles")
        self.assertEqual(groups["philadelphia-eagles"]["runs"][0]["order_id"], "1234567")
        self.assertEqual(len(groups["wwe"]["runs"]), 3)

    def test_group_corrections_reassign_history_and_future_uses(self):
        self.add("1234567", "Disney, Walt Disney")
        self.add("1234568", "Philadelphia Eagles")
        copyright_data.move_variants(self.root, "disney", ["walt disney"], None)
        self.add("1234569", "WALT  DISNEY")
        groups = copyright_data.load_groups(self.root)
        split = next(group for group in groups if len(group["runs"]) == 2)
        self.assertEqual([run["order_id"] for run in split["runs"]], ["1234569", "1234567"])
        self.assertEqual(split["runs"][0]["input"], "WALT  DISNEY")
        with self.assertRaisesRegex(ValueError, "changed"):
            copyright_data.move_variants(self.root, "disney", ["walt disney"], "philadelphia-eagles")
        copyright_data.move_variants(self.root, split["id"], None, "disney")
        groups = copyright_data.load_groups(self.root)
        disney = next(group for group in groups if group["id"] == "disney")
        self.assertEqual(len(disney["runs"]), 2)
        self.assertEqual(len(groups), 2)

    def test_initials_match_in_either_order_and_leave_ambiguous_names_separate(self):
        self.add("1234567", "NFL")
        self.add("1234568", "National Football League")
        self.add("1234569", "National Fencing League")
        self.add("1234570", "National Basketball Association")
        self.add("1234571", "NBA")
        self.add("1234572", "American Concert Theater")
        self.add("1234573", "Anderson City Transit")
        self.add("1234574", "ACT")
        groups = copyright_data.load_groups(self.root)
        variant_sets = [{variant["name"] for variant in group["variants"]} for group in groups]
        self.assertIn({"NFL", "National Football League"}, variant_sets)
        self.assertIn({"National Fencing League"}, variant_sets)
        self.assertIn({"NBA", "National Basketball Association"}, variant_sets)
        self.assertIn({"ACT"}, variant_sets)

    def test_parallel_completions_keep_every_run(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda number: self.add(str(number), "WWE"), range(1234560, 1234568)))
        group, = copyright_data.load_groups(self.root)
        self.assertEqual({run["order_id"] for run in group["runs"]}, {str(n) for n in range(1234560, 1234568)})

    def test_worker_only_records_completed_live_cancellations_and_reachouts(self):
        args = SimpleNamespace(
            order_id="1234567", reason="Disney,  WWE", dry_run=False, process="copyright_cancel", visible=False,
            attach_browser=False, debugger_address="", login_wait_seconds=0, skip_refund_click=False,
            keep_browser_open=False, keep_browser_open_on_error=False, result_file=None,
        )
        details = {"order_id": args.order_id, "cancellation_scope": "full", "salesforce": {"activity_verified": True}}
        with (patch.object(worker, "STATE_DIR", self.root), patch.object(worker, "_write_result") as result,
              patch.object(worker, "_hold_browser_after_result_if_requested"),
              patch.object(worker, "process_single_order", return_value=details) as process_order):
            self.assertEqual(worker.run_process_order(args), 0)
            self.assertEqual(process_order.call_args.args[1], args.reason)
            details["cancellation_scope"] = "partial"
            self.assertEqual(worker.run_process_order(args), 0)
            args.skip_refund_click = True
            self.assertEqual(worker.run_process_order(args), 0)
            args.skip_refund_click = False
            args.process = "copyright_reachout"
            self.assertEqual(worker.run_process_order(args), 0)
            args.dry_run = True
            self.assertEqual(worker.run_process_order(args), 0)
            args.dry_run = False
            args.process = "copyright_removal"
            self.assertEqual(worker.run_process_order(args), 0)
            args.process = "copyright_reachout"
            details["salesforce"] = {"skip_reason": "salesforce_contact"}
            self.assertEqual(worker.run_process_order(args), 1)
            process_order.side_effect = RuntimeError("interrupted workflow")
            self.assertEqual(worker.run_process_order(args), 1)
            process_order.side_effect = None
            details["salesforce"] = {"activity_verified": True}
            with patch.object(copyright_data, "record_run", side_effect=OSError("disk write failed")):
                self.assertEqual(worker.run_process_order(args), 0)
                self.assertIn("could not be saved to Copyright Data", result.call_args.args[1])
        groups = copyright_data.load_groups(self.root)
        self.assertEqual(len(groups), 2)
        for group in groups:
            self.assertEqual([run["method"] for run in group["runs"]], ["reachout", "partial", "full"])

    def test_history_and_group_corrections_use_the_dashboard_security_hooks(self):
        self.add("1234567", "Disney, Walt Disney")
        get_url = "/api/copyright-data"
        move_url = f"{get_url}/groups/move"
        move = {"source": "disney", "variants": ["walt disney"], "destination": None}
        with (patch.object(server, "APP_PIN_REQUIRED", True), patch.object(server, "app_security_config", object()),
              patch.dict(server.app.config, {"SECRET_KEY": "test-fixture-session-key"}),
              patch.object(server, "STATE_DIR", self.root),
              patch.object(server, "_automation_version_block_reason", return_value=None)):
            client = server.app.test_client()
            self.assertEqual(client.get(get_url).status_code, 401)
            self.assertEqual(client.post(move_url, json=move).status_code, 401)
            with client.session_transaction() as session:
                session.update(app_authenticated=True, csrf_token="fixture-token")
            self.assertEqual(client.get(get_url).headers["Cache-Control"], "no-store")
            self.assertEqual(client.post(move_url, json=move).status_code, 403)
            response = client.post(move_url, json=move, headers={"X-CSRF-Token": "fixture-token"})
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(len(client.get(get_url).json["groups"]), 2)

    def test_export_downloads_the_grouped_summary_as_excel_values(self):
        stamps = [datetime(2026, 12, day, 12, tzinfo=timezone.utc) for day in range(10, 14)]
        with patch.object(copyright_data, "datetime") as clock:
            clock.now.side_effect = stamps
            self.add("1234567", "Disney,  WWE")
            self.add("1234567", "Walt Disney", "partial")
            self.add("1234568", "Disney", "full")
            self.add("1234569", "=1+1")

        url = "/api/copyright-data/export"
        with (patch.object(server, "APP_PIN_REQUIRED", True), patch.object(server, "app_security_config", object()),
              patch.dict(server.app.config, {"SECRET_KEY": "test-fixture-session-key"}),
              patch.object(server, "STATE_DIR", self.root),
              patch.object(server, "_automation_version_block_reason", return_value=None)):
            client = server.app.test_client()
            self.assertEqual(client.get(url).status_code, 401)
            with client.session_transaction() as session:
                session["app_authenticated"] = True
            response = client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("attachment; filename=copyright-data.xlsx", response.headers["Content-Disposition"])
        self.assertEqual(response.mimetype, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        with BytesIO(response.data) as file:
            workbook = load_workbook(file)
            self.assertEqual(workbook.sheetnames, ["Summary", "Details"])
            sheet = workbook.active
            self.assertEqual(sheet.title, "Summary")
            self.assertEqual(sheet.freeze_panes, "A2")
            self.assertEqual(sheet.auto_filter.ref, "A1:C4")
            self.assertEqual(list(sheet.values), [
                ("Copyright", "Orders Affected", "Last Used"),
                ("=1+1", 1, stamps[3].isoformat()),
                ("Disney", 2, stamps[2].isoformat()),
                ("WWE", 1, stamps[0].isoformat()),
            ])
            self.assertEqual(sheet["A2"].data_type, "s")
            self.assertEqual([sheet[f"A{row}"].hyperlink.location for row in range(2, 5)],
                             ["'Details'!A2", "'Details'!A3", "'Details'!A6"])

            details = workbook["Details"]
            self.assertEqual(details.freeze_panes, "A2")
            self.assertEqual(details.auto_filter.ref, "A1:F6")
            self.assertEqual(list(details.values), [
                ("Copyright", "CRM Order", "Method", "Matched Names", "Original Input", "Completed"),
                ("=1+1", "1234569", "Reachout", "=1+1", "=1+1", stamps[3].isoformat()),
                ("Disney", "1234568", "Full Cancel", "Disney", "Disney", stamps[2].isoformat()),
                ("Disney", "1234567", "Partial", "Walt Disney", "Walt Disney", stamps[1].isoformat()),
                ("Disney", "1234567", "Reachout", "Disney", "Disney,  WWE", stamps[0].isoformat()),
                ("WWE", "1234567", "Reachout", "WWE", "Disney,  WWE", stamps[0].isoformat()),
            ])
            self.assertEqual(details["E2"].data_type, "s")
            for row, order in enumerate(("1234569", "1234568", "1234567", "1234567", "1234567"), 2):
                self.assertEqual(details[f"B{row}"].hyperlink.target, server._crm_order_url_for_id(order))
