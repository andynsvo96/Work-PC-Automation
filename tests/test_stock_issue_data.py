import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from openpyxl import load_workbook

import server
import stock_issue_data as stock
from workers import crm_stock_issue_color as color
from workers import crm_stock_issue_extension as extension
from workers import crm_stock_issue_size as size
from workers import salesforce_activity_confirmation as confirmation


def affected(style="5040", color="Dark Black", sizes=None, suggestion="Navy or Charcoal"):
    product = {"style": style, "description": "Performance Tee", "color": color}
    return stock.affected_stock(product, suggestion, sizes=sizes)


class StockIssueDataTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        state = patch.object(confirmation, "STATE_DIR", str(self.root))
        state.start()
        self.addCleanup(state.stop)

    def add(self, order_id, solution, timestamp, *items):
        stock.record_reachout(self.root, f"{order_id}.json", {
            "order_id": order_id, "solution": solution, "confirmed_at": timestamp, "items": list(items),
        })

    def confirm(self, driver, click, **kwargs):
        return confirmation.send_and_confirm(
            driver, "1234567", "Stock issue for #1234567", "customer@example.test", click,
            timeout=0, **kwargs,
        )

    def test_style_and_color_merge_sizes_with_one_count_per_email(self):
        self.add("1234567", "Suggest different color", "2026-11-26T19:00:00+00:00",
                 affected(sizes=["L"]), affected(" 5040 ", " dark  black ", ["XL"]),
                 affected(color="Red", sizes=["M"]))
        self.add("7654321", "Extension required", "2026-11-27T19:00:00+00:00",
                 affected(sizes=["L"], suggestion="5-day extension"))

        black, red = stock.load_rows(self.root)
        self.assertEqual((black["style"], black["color"]), ("5040", "Dark Black"))
        self.assertEqual(black["sizes"], ["L", "XL"])
        self.assertEqual(black["reachout_count"], 2)
        self.assertEqual((black["solution"], black["suggestion"]), ("Varies", "Varies"))
        self.assertEqual(black["last_reached_at"], "2026-11-27T19:00:00+00:00")
        self.assertEqual([row["order_id"] for row in black["reachouts"]], ["7654321", "1234567"])
        self.assertEqual(black["reachouts"][1]["details"], [{"sizes": ["L", "XL"], "suggestion": "Navy or Charcoal"}])
        self.assertEqual((red["reachout_count"], red["suggestion"]), (1, "Navy or Charcoal"))

    def test_report_keeps_replacement_pairings_and_unknown_sizes(self):
        self.add("1234567", "Stock swap", "2026-11-27T19:00:00+00:00",
                 affected(sizes=["L"], suggestion="PC54 Red"),
                 affected(sizes=["XL"], suggestion="PC55 Blue"),
                 affected(style="5000", suggestion="PC56 Black"))

        swapped, unsized = stock.load_rows(self.root)
        self.assertEqual(swapped["reachout_count"], 1)
        self.assertEqual((swapped["solution"], swapped["suggestion"]), ("Stock swap", "Varies"))
        self.assertEqual(swapped["reachouts"][0]["details"], [
            {"sizes": ["L"], "suggestion": "PC54 Red"},
            {"sizes": ["XL"], "suggestion": "PC55 Blue"},
        ])
        self.assertEqual(unsized["sizes"], [])
        self.assertEqual(unsized["reachouts"][0]["sizes"], [])

    def test_combined_email_exposes_each_solution_for_dashboard_filters(self):
        self.add("1234567", "Combined stock reachout", "2026-11-27T19:00:00+00:00",
                 {**affected(sizes=["L"], suggestion="5-day extension"), "solution": "Extension required"},
                 {**affected(sizes=["XL"]), "solution": "Suggest different color"})

        row, = stock.load_rows(self.root)
        self.assertEqual(row["solution"], "Varies")
        self.assertEqual(row["solutions"], ["Extension required", "Suggest different color"])
        self.assertEqual(row["reachout_count"], 1)
        self.assertEqual(row["reachouts"][0]["solution"], "Combined stock reachout")

    def test_interrupted_history_write_recovers_from_saved_confirmation(self):
        driver = Mock()
        driver.execute_script.side_effect = [[], [{"recipient": "Private customer"}]]
        click = Mock(return_value=True)
        issue = {"solution": "Suggest different size", "items": [affected(sizes=["M"], suggestion="Large")]}
        with (patch.object(confirmation, "record_reachout", side_effect=PermissionError("history file busy")),
              self.assertLogs(confirmation.logger, level="WARNING")):
            result = self.confirm(driver, click, stock_issue=issue)
        self.assertTrue(result["activity_verified"])
        history_path = self.root / stock.HISTORY_FILENAME
        self.assertFalse(history_path.exists())

        receipt, = (self.root / stock.EMAIL_CONFIRMATION_DIRECTORY).glob("*.json")
        confirmed_at = json.loads(receipt.read_text())[stock.REACHOUT_RECEIPT_FIELD]["confirmed_at"]
        row, = stock.load_rows(self.root)
        self.assertEqual(row["last_reached_at"], confirmed_at)
        self.assertEqual(row["reachout_count"], 1)
        self.assertTrue(self.confirm(driver, click, stock_issue=issue)["skipped"])
        self.assertEqual(stock.load_rows(self.root), [row])
        self.assertNotIn("Private customer", history_path.read_text())
        click.assert_called_once_with(driver)

    def test_legacy_receipts_and_unconfirmed_sends_are_ignored(self):
        driver = Mock()
        driver.execute_script.side_effect = [[], [{"subject": "Stock issue for #1234567"}]]
        click = Mock(return_value=True)
        issue = {"solution": "Extension required", "items": [affected()]}
        self.assertTrue(self.confirm(driver, click)["activity_verified"])
        self.assertTrue(self.confirm(driver, click, stock_issue=issue)["skipped"])
        driver.execute_script.side_effect = None
        driver.execute_script.return_value = []
        with self.assertRaises(confirmation.UnconfirmedEmailError):
            self.confirm(driver, click, stock_issue=issue, receipt_scope="stock_issue_color")
        self.assertEqual(stock.load_rows(self.root), [])

    def test_extension_color_and_size_record_only_the_confirmed_selections(self):
        product = {"style": "5040", "description": "Performance Tee", "color": "Black",
                   "affected_sizes": ["M"], "available_sizes": ["M", "L"]}
        subject = "Stock issue for #1234567"
        workflows = [
            (extension, "_insert_exact_stock_extension_template", "_replace_stock_body_placeholders",
             "[DAYS]", 5, "Extension required", "5-day extension", nullcontext()),
            (color, "_insert_exact_stock_color_template", "_replace_stock_color_placeholders",
             "[COLOR]", "Navy or Charcoal", "Suggest different color", "Navy or Charcoal", nullcontext()),
            (color, "_insert_exact_stock_color_template", "_replace_stock_color_placeholders",
             "[SIZE]", "Large", "Suggest different size", "Large", size._size_workflow()),
        ]
        for worker, insert_template, replace_placeholders, placeholder, value, solution, suggestion, settings in workflows:
            with self.subTest(solution=solution), settings, ExitStack() as stack:
                activity = iter([[], [{"subject": subject}]])
                driver = Mock()
                driver.execute_script.side_effect = lambda script, *_: (
                    next(activity) if script == confirmation.ACTIVITY_SCRIPT else False)
                for name in ("_open_salesforce_account", "_verify_salesforce_email", "_click_salesforce_email",
                             "_wait_for_email_composer", "_set_salesforce_from_orders", "_click_salesforce_send_button"):
                    stack.enter_context(patch.object(worker.shared, name, return_value=True))
                stack.enter_context(patch.object(worker.shared, "_read_salesforce_email_state", return_value={
                    "subject": subject, "body": f"[STOCK] {placeholder}"}))
                stack.enter_context(patch.object(worker, insert_template))
                stack.enter_context(patch.object(worker, replace_placeholders))
                stack.enter_context(patch.object(worker, "_verify_email_content", return_value={
                    "subject": subject, "body": "Verified body"}))
                stack.enter_context(patch.object(getattr(worker, "extension", worker), "_verify_final_recipients"))
                stack.enter_context(patch.object(worker.time, "sleep"))
                result = worker._prepare_and_send_salesforce_email(
                    driver, "crm", "1234567", "customer@example.test",
                    "5040 Black Performance Tee", value, [product], {},
                )
                self.assertTrue(result["activity_verified"])
                row, = stock.load_rows(self.root)
                entry, = [entry for entry in row["reachouts"] if entry["solution"] == solution]
                self.assertEqual(entry["details"], [{"sizes": ["M"], "suggestion": suggestion}])
        self.assertEqual(stock.load_rows(self.root)[0]["reachout_count"], 3)

    def test_concurrent_writes_retain_each_unique_receipt(self):
        def write(order_id):
            self.add(str(order_id), "Suggest different color", "2026-11-27T19:00:00+00:00", affected())

        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(write, [1234561, 1234562, 1234563, 1234564, 1234564]))
        row, = stock.load_rows(self.root)
        self.assertEqual(row["reachout_count"], 4)
        self.assertEqual({entry["order_id"] for entry in row["reachouts"]},
                         {"1234561", "1234562", "1234563", "1234564"})

    def test_dashboard_endpoint_requires_the_existing_pin_session(self):
        self.add("1234567", "Suggest different color", "2026-11-27T19:00:00+00:00", affected())
        with (patch.object(server, "STATE_DIR", str(self.root)),
              patch.object(server, "APP_PIN_REQUIRED", True),
              patch.object(server, "app_security_config", object()),
              patch.dict(server.app.config, {"SECRET_KEY": "test-fixture-session-key"})):
            client = server.app.test_client()
            url = "/api/stock-issue-data"
            self.assertEqual(client.get(url).status_code, 401)
            with client.session_transaction() as session:
                session["app_authenticated"] = True
            response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.get_json()["rows"][0]["reachout_count"], 1)

    def test_scans_merge_sizes_without_adding_reachouts(self):
        stamp = "2026-12-06T20:00:00+00:00"
        legacy = self.root / stock.HISTORY_FILENAME
        legacy.write_text(json.dumps({"version": 1, "reachouts": {}}), encoding="utf-8")
        neon_pink = affected("ST350", "Neon Pink", ["S"], stock.CRM_SCAN_SUGGESTION)
        self.assertEqual(stock.record_scan(self.root, "5758933", [neon_pink, neon_pink], stamp), 1)
        self.assertEqual(stock.record_scan(self.root, "5758933", [{**neon_pink, "sizes": ["Small"]}], stamp), 0)
        row, = stock.load_rows(self.root)
        self.assertEqual((row["solution"], row["suggestion"], row["reachout_count"]), ("", stock.CRM_SCAN_SUGGESTION, 0))
        self.assertEqual(row["scans"], [{"order_id": "5758933", "sizes": ["S"], "scanned_at": stamp}])
        self.add("1234567", "Suggest different color", stamp, affected("ST350", "Neon Pink", ["L"]))
        row, = stock.load_rows(self.root)
        self.assertEqual(row["sizes"], ["L", "S"])
        self.assertEqual(row["reachout_count"], 1)
        self.assertEqual(row["last_reached_at"], stamp)
        self.assertEqual(row["reachouts"][0]["order_id"], "1234567")

    def test_export_includes_the_entire_table_as_excel_values(self):
        stamp = "2026-12-06T20:00:00+00:00"
        self.add("1234567", "Suggest different color", stamp,
                 affected("00123", sizes=["M"], suggestion="=1+1"))
        self.add("1234568", "Combined stock reachout", stamp,
                 {**affected(sizes=["L"], suggestion="Navy"), "solution": "Suggest different color"},
                 {**affected(sizes=["XL"], suggestion="5-day extension"), "solution": "Extension required"})
        stock.record_scan(self.root, "5758933", [affected("ST350", "Neon Pink", ["S"], stock.CRM_SCAN_SUGGESTION)], stamp)
        url = "/api/stock-issue-data/export"
        with (patch.object(server, "STATE_DIR", str(self.root)), patch.object(server, "APP_PIN_REQUIRED", True),
              patch.object(server, "app_security_config", object()),
              patch.dict(server.app.config, {"SECRET_KEY": "test-fixture-session-key"})):
            client = server.app.test_client()
            self.assertEqual(client.get(url).status_code, 401)
            with client.session_transaction() as session:
                session["app_authenticated"] = True
            response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("stock-issue-data.xlsx", response.headers["Content-Disposition"])
        with BytesIO(response.data) as file:
            workbook = load_workbook(file)
            self.assertEqual(workbook.sheetnames, ["Summary", "Details"])
            sheet = workbook.active
            self.assertEqual(sheet.title, "Summary")
            self.assertEqual(sheet.auto_filter.ref, "A1:H4")
            self.assertEqual(sheet.freeze_panes, "A2")
            self.assertEqual((sheet["A2"].value, sheet["F2"].value, sheet["F2"].data_type), ("00123", "=1+1", "s"))
            self.assertEqual((sheet["E3"].value, sheet["G3"].value), ("Varies", 1))
            self.assertEqual((sheet["A4"].value, sheet["D4"].value, sheet["E4"].value, sheet["F4"].value, sheet["G4"].value),
                             ("ST350", "S", None, stock.CRM_SCAN_SUGGESTION, 0))
            self.assertEqual([sheet[f"A{row}"].hyperlink.location for row in range(2, 5)],
                             ["'Details'!A2", "'Details'!A3", "'Details'!A5"])

            details = workbook["Details"]
            self.assertEqual(details.freeze_panes, "A2")
            self.assertEqual(details.auto_filter.ref, "A1:G5")
            self.assertEqual(list(details.values), [
                ("Style", "Affected Color", "CRM Order", "Affected Sizes", "Activity", "Suggestion", "Recorded"),
                ("00123", "Dark Black", "1234567", "M", "Suggest different color", "=1+1", stamp),
                ("5040", "Dark Black", "1234568", "XL", "Extension required", "5-day extension", stamp),
                ("5040", "Dark Black", "1234568", "L", "Suggest different color", "Navy", stamp),
                ("ST350", "Neon Pink", "5758933", "S", "CRM Scan", None, stamp),
            ])
            self.assertEqual(details["F2"].data_type, "s")
            for row, order in enumerate(("1234567", "1234568", "1234568", "5758933"), 2):
                self.assertEqual(details[f"C{row}"].hyperlink.target, server._crm_order_url_for_id(order))

    def test_scan_endpoint_requires_csrf_and_queues_one_restorable_batch(self):
        url = "/api/stock-issue-data/scan"
        with (patch.object(server, "APP_PIN_REQUIRED", True), patch.object(server, "app_security_config", object()),
              patch.dict(server.app.config, {"SECRET_KEY": "test-fixture-session-key"}),
              patch.object(server, "_automation_version_block_reason", return_value=None),
              patch.object(server, "automation_queue_tasks", []), patch.object(server, "_ensure_automation_queue_worker"),
              patch.object(server, "_persist_automation_queue_locked", return_value=True), patch.object(server, "log_automation_event")):
            client = server.app.test_client()
            self.assertEqual(client.post(url).status_code, 401)
            with client.session_transaction() as session:
                session.update(app_authenticated=True, csrf_token="test-token")
            self.assertEqual(client.post(url).status_code, 403)
            first = client.post(url, headers={"X-CSRF-Token": "test-token"})
            second = client.post(url, headers={"X-CSRF-Token": "test-token"})
            self.assertEqual((first.status_code, second.status_code), (202, 202))
            self.assertEqual(first.json["queue_task"]["id"], second.json["queue_task"]["id"])
            task, = server.automation_queue_tasks
            self.assertIs(server._restore_automation_queue_callables(task)[0].func, server.run_crm_stock_issue_scan_queued)
            task.update(status="failed", result_context={"report": {"order_details": [
                {"order_id": "5000001", "success": True},
                {"order_id": "5000002", "success": False},
                {"order_id": "5000002", "success": False},
                {"order_id": "5000003", "success": False},
            ]}})
            retry_url = f"/api/queue/{task['id']}/retry"
            self.assertTrue(server._automation_queue_task_payload(task)["retryable"])
            self.assertEqual(client.post(retry_url).status_code, 403)
            headers = {"X-CSRF-Token": "test-token"}
            other = client.post(url, headers=headers).json["queue_task"]
            self.assertEqual(client.post(retry_url, headers=headers).status_code, 400)
            self.assertEqual(task["status"], "failed")
            self.assertTrue(server.cancel_automation_queue_task(other["id"])[0])
            self.assertEqual(client.post(retry_url, headers=headers).status_code, 200)
            self.assertEqual(task["status"], "queued")
            self.assertEqual(task["task_arguments"], {"order_ids": ["5000002", "5000003"]})
            self.assertEqual(client.post(url, headers=headers).json["queue_task"]["id"], task["id"])

    def test_scan_completion_persists_counts_for_initial_runs_and_retries(self):
        task = {"task_type": "crm.stock_issue_scan", "worker_result_payload": {
            "scanned_count": 0, "added_count": 0, "order_details": [],
        }}
        for retrying in (False, True):
            with self.subTest(retrying=retrying):
                task["result_context"] = {"retrying": retrying}
                context = server._automation_queue_result_context(task, True, "Scanned 0 of 0 CRM orders.")
                self.assertEqual(context["retry_completed"], retrying)
                self.assertEqual(context["report"]["scanned_count"], 0)
                self.assertEqual(context["report"]["added_count"], 0)
