import json
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import server
from runtime_paths import DEBUG_DIR


class RoutineTestClock(datetime):
    current = datetime(2026, 12, 4, 12)

    @classmethod
    def now(cls, tz=None):
        return cls.current if tz is None else cls.current.astimezone(tz)


class QueuePersistenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="queue-persistence-", dir=DEBUG_DIR)
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "automation_queue.json"
        patches = ExitStack()
        self.addCleanup(patches.close)
        for name, value in {
            "AUTOMATION_QUEUE_STATE_FILE": str(self.path),
            "automation_queue_tasks": [],
            "automation_queue_current_task_id": None,
            "automation_queue_persistence_enabled": False,
            "automation_queue_persistence_error": None,
        }.items():
            patches.enter_context(mock.patch.object(server, name, value))
        patches.enter_context(mock.patch.object(server, "_ensure_automation_queue_worker"))
        patches.enter_context(mock.patch.object(server, "_automation_version_block_reason", return_value=""))
        patches.enter_context(mock.patch.object(server, "log_automation_event"))
        patches.enter_context(mock.patch.object(server, "_automation_queue_result_context", return_value={"report": {"message": "Saved result"}}))
        server.restore_automation_queue()

    def enqueue(self, label="Slack In", **options):
        options.setdefault("task_type", "communications.slack")
        options.setdefault("task_arguments", {"action": "in"})
        ok, message, payload = server.enqueue_automation(label, "Automation", lambda: (True, "Done"), **options)
        self.assertTrue(ok, message)
        return next(task for task in server.automation_queue_tasks if task["id"] == payload["id"])

    def restart(self):
        server.automation_queue_persistence_enabled = False
        server.automation_queue_tasks = []
        server.automation_queue_current_task_id = None
        server.restore_automation_queue()
        return server.automation_queue_tasks

    def saved(self):
        return json.loads(self.path.read_text(encoding="utf-8"))["tasks"]

    @staticmethod
    def stop_after_run(_name, status, *_args, **_kwargs):
        if status in {"COMPLETED", "FAILED", "CANCELED"}:
            raise StopIteration("One queue iteration completed")

    def run_once(self):
        with (
            mock.patch.object(server, "log_automation_event", side_effect=self.stop_after_run),
            self.assertRaises(StopIteration),
        ):
            server._automation_queue_worker_loop()

    def test_enqueue_and_restore_preserve_order_identity_and_arguments(self):
        first = self.enqueue()
        second = self.enqueue("Work Out", task_type="communications.work", task_arguments={"action": "out", "automatic": False})
        first["non_persisted_private_value"] = "must not be saved"
        self.assertTrue(server.reorder_automation_queue([second["id"], first["id"]])[0])
        saved = self.saved()
        self.assertEqual([row["id"] for row in saved], [second["id"], first["id"]])
        for row in saved:
            self.assertNotIn("fn", row)
            self.assertNotIn("status_fn", row)
            self.assertNotIn("non_persisted_private_value", row)
        with mock.patch.object(server, "run_work", return_value=(True, "Clocked out")) as run:
            restored = self.restart()
            self.assertEqual([task["id"] for task in restored], [second["id"], first["id"]])
            run.assert_not_called()
            self.assertEqual(restored[0]["fn"](), (True, "Clocked out"))
            run.assert_called_once_with(action="out", automatic=False)
        self.assertEqual(server.get_automation_queue_payload()["mode"], "local")
        self.assertEqual(server.restore_automation_queue(), 2)

    def test_history_retains_more_than_old_limits_until_manually_cleared(self):
        task = self.enqueue()
        server.automation_queue_tasks[:] = [
            {**task, "id": f"finished-{index}", "status": "completed", "message": f"Result {index}"}
            for index in range(65)
        ]
        waiting = self.enqueue("Waiting")
        scheduled = self.enqueue("Scheduled", queue_mode="scheduled", scheduled_for=(datetime.now() + timedelta(hours=1)).isoformat())
        self.restart()
        payload = server.get_automation_queue_payload()
        self.assertEqual(len(payload["history"]), 65)
        self.assertEqual(len(payload["tasks"]), 67)
        self.assertEqual(payload["history"][-1]["message"], "Result 64")
        self.assertTrue(server.delete_automation_queue_task("finished-0")[0])
        self.assertNotIn("finished-0", {row["id"] for row in self.restart()})
        self.assertTrue(server.clear_finished_automation_queue_tasks()[0])
        self.assertEqual({row["id"] for row in self.restart()}, {waiting["id"], scheduled["id"]})

    def test_cancel_and_retry_survive_restarts_in_same_entry(self):
        task = self.enqueue()
        self.assertTrue(server.cancel_automation_queue_task(task["id"])[0])
        restored = self.restart()[0]
        self.assertEqual(restored["status"], "canceled")
        self.assertTrue(server.get_automation_queue_payload()["tasks"][0]["retryable"])
        self.assertTrue(server.retry_automation_queue_task(task["id"])[0])
        restored = self.restart()[0]
        self.assertEqual(restored["id"], task["id"])
        self.assertEqual(restored["status"], "queued")
        self.assertEqual(restored["result_context"]["retry_count"], 1)
        self.assertTrue(server.cancel_all_automation_queue_tasks()[0])
        self.assertEqual(self.restart()[0]["status"], "canceled")

    def test_scan_retry_restores_failed_order_scope_and_reuses_it_after_an_interruption(self):
        task = self.enqueue("Stock Issue Scan", task_type="crm.stock_issue_scan", task_arguments={})
        task.update(status="failed", result_context={"report": {"order_details": [
            {"order_id": "5000003", "success": False},
        ]}})
        server._persist_automation_queue_locked()
        task, = self.restart()
        self.assertTrue(server.retry_automation_queue_task(task["id"])[0])
        task, = self.restart()
        self.assertEqual(task["task_arguments"], {"order_ids": ["5000003"]})

        task.update(status="running", started_at=datetime.now().isoformat())
        server._persist_automation_queue_locked()
        task, = self.restart()
        self.assertEqual(task["status"], "failed")
        self.assertTrue(server.retry_automation_queue_task(task["id"])[0])
        task, = self.restart()
        self.assertEqual(task["task_arguments"], {"order_ids": ["5000003"]})
        with mock.patch.object(server, "_run_script", return_value=(True, "Done", {})) as run:
            self.run_once()
        self.assertEqual(run.call_args.args[:2], (server.CRM_STOCK_ISSUE_SCAN_SCRIPT, ["5000003"]))
        self.assertTrue(run.call_args.kwargs["result_path"].endswith(f"stock_issue_scan_{task['id']}_retry_2.json"))

    def test_scan_canceled_before_start_retries_the_original_report(self):
        task = self.enqueue("Stock Issue Scan", task_type="crm.stock_issue_scan", task_arguments={})
        self.assertTrue(server.cancel_automation_queue_task(task["id"])[0])
        self.assertTrue(server.retry_automation_queue_task(task["id"])[0])
        task, = self.restart()
        self.assertEqual(task["task_arguments"], {})
        with mock.patch.object(server, "_run_script", return_value=(True, "Done", {})) as run:
            self.run_once()
        self.assertEqual(run.call_args.args[:2], (server.CRM_STOCK_ISSUE_SCAN_SCRIPT, []))

    def test_schedules_repeat_timing_and_run_history_survive(self):
        due = (datetime.now() + timedelta(hours=2)).isoformat()
        scheduled = self.enqueue("Scheduled", queue_mode="scheduled", scheduled_for=due)
        repeated = self.enqueue("Repeated", queue_mode="repeat", repeat_interval_minutes=0, automation_signature={"action": "in"}, advanced_summary="Repeat immediately")
        repeated.update(status="idle", next_run_at=due, idle_reason="repeat_wait", run_count=3, run_history=[{"run_number": 3, "message": "Last result"}])
        server._persist_automation_queue_locked()
        restored = self.restart()
        self.assertEqual(restored[0]["scheduled_for"], scheduled["scheduled_for"])
        self.assertEqual(restored[0]["next_run_at"], due)
        self.assertEqual(restored[1]["run_history"], repeated["run_history"])
        self.assertEqual(restored[1]["run_count"], 3)
        self.assertEqual(restored[1]["repeat_interval_minutes"], 0)
        self.assertEqual(restored[1]["automation_signature"], {"action": "in"})
        self.assertEqual(restored[1]["advanced_summary"], "Repeat immediately")
        self.assertEqual(server._automation_queue_promote_due_idle_locked(), [])

    def test_interrupted_tasks_are_retained_without_automatic_replay(self):
        communication = self.enqueue()
        crm = self.enqueue("Order Goods Order 5010529", task_type="crm.order_goods", task_arguments={"order_id": "5010529", "dry_run": False}, queue_mode="repeat")
        for task in (communication, crm):
            task.update(status="running", started_at=(datetime.now() - timedelta(minutes=2)).isoformat(), message="Previous progress", result_context={"report": {"message": "Original details"}})
        communication["result_context"] = None
        server._persist_automation_queue_locked()
        restored = self.restart()
        self.assertTrue(all(task["status"] == "failed" for task in restored))
        self.assertTrue(all(task["restart_interrupted"] for task in restored))
        self.assertTrue(all("Interrupted by server restart" in task["message"] for task in restored))
        self.assertEqual(restored[1]["result_context"]["report"]["message"], "Original details")
        self.assertFalse(server._automation_queue_task_is_retryable_order(restored[0]))
        self.assertFalse(server.retry_automation_queue_task(communication["id"])[0])
        self.assertEqual(server.get_automation_queue_payload()["queued_count"], 0)
        self.assertTrue(all(task["status"] == "failed" for task in self.restart()))

    def test_initial_scheduled_repeat_wait_survives_restart(self):
        due = (datetime.now() + timedelta(hours=2)).isoformat()
        task = self.enqueue("Scheduled repeating scan", queue_mode="repeat", scheduled_for=due, repeat_interval_minutes=30)
        restored = self.restart()[0]
        self.assertEqual(restored["id"], task["id"])
        self.assertEqual(restored["status"], "idle")
        self.assertEqual(restored["idle_reason"], "scheduled_wait")
        self.assertEqual(restored["next_run_at"], due)
        self.assertEqual(restored["scheduled_for"], due)
        self.assertEqual(restored["repeat_interval_minutes"], 30)
        self.assertEqual(server._automation_queue_promote_due_idle_locked(), [])

    def test_every_manual_extension_request_restores_exact_runner_and_selections(self):
        request = {
            "days": 5, "products": [{"design_item_ids": ["123"], "affected_sizes": ["XL"]}],
            "sleeves": [{"tab_number": 2, "quantity": 25, "left": "ink", "reverse": True}],
            "ink_price": "2.66", "embroidery_price": None, "reverse_price": "5.00",
            "colors": ["Red", "Navy"], "sizes": ["L", "XL"],
            "designs": {"selected_design_ids": ["order-design:901"], "all_designs": [{"order_design_id": "901"}]},
        }
        expected = []
        with mock.patch.object(server, "run_crm_extension_manual_order_run_queued", return_value=(True, "Done")) as run:
            for key, automation in server.CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS.items():
                with self.subTest(automation=key), mock.patch.dict(automation, {"request_validator": lambda _data: request}):
                    ok, message, payload = server.queue_crm_extension_manual_order_run("5010529", key, reason="Original reason", request_payload=request)
                    self.assertTrue(ok, message)
                    expected.append((payload["id"], key, request if automation.get("structured_request") else None))
            original_arguments = {task["id"]: task["task_arguments"] for task in server.automation_queue_tasks}
            restored = self.restart()
            run.assert_not_called()
            for task, (task_id, key, request_data) in zip(restored, expected):
                with self.subTest(automation=key):
                    self.assertEqual(task["id"], task_id)
                    self.assertEqual(task["task_arguments"], original_arguments[task_id])
                    self.assertNotIn("restore_error", task)
                    task["fn"]()
                    run.assert_called_with(order_id="5010529", automation_key=key, reason="Original reason", request_data=request_data)

    def test_processing_retry_preserves_targeted_plan_and_custom_orders(self):
        arguments = {"processing_filter": "custom", "custom_input_type": "order_ids", "custom_order_ids": ["5010529", "5010526"], "order_goods_enabled": True}
        task = self.enqueue("Main Automation", task_type="crm.processing", task_arguments=arguments)
        task.update(status="failed", result_context={"report": {"step_results": [{"key": "order_goods", "success": False, "errors": [{"order_id": "5010529", "message": "Timed out"}]}]}})
        server._persist_automation_queue_locked()
        self.restart()
        self.assertTrue(server.retry_automation_queue_task(task["id"])[0])
        with mock.patch.object(server, "run_crm_processing_run_queued", return_value=(True, "Done")) as run:
            restored = self.restart()[0]
            restored["fn"]()
            run.assert_called_once_with(**arguments, retry_plan={"order_goods": ["5010529"]})
        self.assertEqual(restored["result_context"]["retry_count"], 1)

    def test_standard_task_types_restore_their_original_arguments(self):
        cases = [
            ("communications.paycom_clock", "run_clock", {"action": "in", "dry_run": True}),
            ("communications.slack", "run_slack", {"action": "out"}),
            ("communications.slack_lunch", "start_slack_lunch_break", {"force_test_url": True}),
            ("communications.work", "run_work", {"action": "in", "automatic": False}),
            ("communications.work_sync", "run_work_sync", {}),
            ("communications.automatic_work_out", "_run_automatic_work_clock_out_queued", {}),
            ("communications.slack_lunch_return", "_run_slack_lunch_return_queued", {"return_message": "back", "force_test_url": True, "scheduled_at": "2026-10-23T13:00:00", "day_name": "Friday"}),
            ("system.power", "_run_system_power_task", {"action": "sleep"}),
            ("crm.stock_unlocker", "run_crm_run_queued", {"dry_run": True}),
            ("crm.address_validator", "run_crm_address_run_queued", {"dry_run": False, "order_id": "5010529", "parallel_workers": 1}),
            ("crm.product_separator", "run_crm_product_separator_run_queued", {"dry_run": True, "list_mode": "all", "parallel_workers": 2}),
            ("crm.order_goods", "run_crm_order_goods_run_queued", {"dry_run": False, "order_id": "5010529"}),
            ("crm.shipping_bypasser", "run_crm_shipping_bypasser_run_queued", {"dry_run": False, "order_id": "5010529", "allow_low_stock_buffer": True}),
            ("crm.reorder", "run_crm_reorder_order_queued", {"order_id": "5010529"}),
            ("crm.push_back", "run_crm_push_back_run_queued", {"dry_run": True, "processing_filter": "rush"}),
            ("crm.auto_splitter", "run_crm_auto_splitter_run_queued", {"dry_run": False, "order_target": "5010529", "minimum_tabs": 10}),
            ("crm.processing", "run_crm_processing_run_queued", {"processing_filter": "custom", "custom_list_url": "https://crm.test/report", "address_validator_enabled": True}),
            ("crm.extension_order", "run_crm_extension_order_run_queued", {"order_id": "5010529", "shipping_too_expensive": True}),
            ("crm.order_action", "run_crm_order_action_queued", {"order_id": "5010529", "process": "copyright_cancel", "reason": "Original reason", "designs": {"selected_design_ids": ["order-design:901"]}}),
        ]
        for task_type, name, arguments in cases:
            with self.subTest(task_type=task_type), mock.patch.object(server, name, autospec=True, return_value=(True, "Done")) as run:
                self.enqueue(task_type, task_type=task_type, task_arguments=arguments)
                restored = self.restart()[-1]
                self.assertNotIn("restore_error", restored)
                run.assert_not_called()
                self.assertEqual(restored["fn"](), (True, "Done"))
                run.assert_called_once_with(**arguments)

    def test_hours_target_and_development_requests_restore_without_changing_scope(self):
        self.enqueue("Hours target", task_type="communications.work_hours_target", task_arguments={"scope": "weekly", "target_hours": 40, "expected_clock_in_at": "2026-10-23T07:00:00"})
        self.enqueue("Test suite", task_type="development.test_suite", task_arguments={"selected_tests": ["slack_in"]})
        with (
            mock.patch.object(server, "run_work", return_value=(True, "Done")) as work,
            mock.patch.object(server, "run_automation_test_suite", return_value=(True, "Done", {"results": []})) as development,
        ):
            restored = self.restart()
            restored[0]["fn"]()
            self.assertEqual(restored[1]["fn"](), (True, "Done"))
            work.assert_called_once_with("out", automatic=False, expected_clock_in_at="2026-10-23T07:00:00")
            development.assert_called_once_with(["slack_in"])

    def test_canceling_scheduled_power_does_not_resurrect_it(self):
        power = self.enqueue("Sleep", task_type="system.power", task_arguments={"action": "sleep"}, queue_mode="scheduled", scheduled_for=(datetime.now() + timedelta(hours=1)).isoformat())
        power["category"] = "System Power"
        waiting = self.enqueue("Waiting")
        with mock.patch.object(server, "cancel_power_countdown"):
            self.assertTrue(server.cancel_scheduled_power_tasks()[0])
        self.assertEqual([task["id"] for task in self.restart()], [waiting["id"]])

    def test_worker_checkpoints_before_execution_and_after_completion(self):
        task = self.enqueue()

        def run():
            self.assertEqual(self.saved()[0]["status"], "running")
            self.assertEqual(self.saved()[0]["run_count"], 1)
            return True, "Confirmed completion"

        task["fn"] = run
        self.run_once()
        self.assertEqual(self.saved()[0]["status"], "completed")
        self.assertEqual(self.saved()[0]["message"], "Confirmed completion")
        self.assertEqual(self.restart()[0]["result_context"]["report"]["message"], "Saved result")

    def test_completed_clock_out_without_result_context_survives_restart(self):
        task = self.enqueue("Automatic Work Clock Out", task_type="communications.automatic_work_out", task_arguments={})
        state = server._new_work_state()
        clock_in = datetime.now() - timedelta(hours=1)
        state["active_shift"] = {"date": clock_in.date().isoformat(), "clock_in_at": clock_in.isoformat()}
        with (
            mock.patch.object(server, "load_work_state", return_value=state),
            mock.patch.object(server, "_automation_queue_result_context", return_value=None),
        ):
            self.run_once()
        self.assertIsNone(self.saved()[0]["result_context"])
        with mock.patch.object(server, "_run_automatic_work_clock_out_queued") as run:
            restored = self.restart()[0]
            self.assertEqual(restored["id"], task["id"])
            self.assertEqual(restored["status"], "completed")
            self.assertEqual(restored["message"], "Done")
            self.assertTrue(restored["success"])
            self.assertEqual(restored["run_count"], 1)
            self.assertIsNone(restored["result_context"])
            self.assertEqual(server.get_automation_queue_payload()["queued_count"], 0)
            run.assert_not_called()

    def test_restored_lunch_routine_skips_after_clock_out_then_runs_on_the_next_shift(self):
        initial_time = datetime(2026, 12, 4, 12)
        with (
            mock.patch.object(server, "datetime", RoutineTestClock),
            mock.patch.object(RoutineTestClock, "current", initial_time),
            mock.patch.object(server, "load_work_state", return_value=server._new_work_state(initial_time.date())) as work_state,
            mock.patch.object(server, "start_slack_lunch_break", return_value=(True, "Lunch started")) as lunch,
        ):
            self.enqueue("Slack Lunch Start", task_type="communications.slack_lunch", task_arguments={},
                         queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
            task, = self.restart()
            RoutineTestClock.current = datetime(2026, 12, 4, 13)
            self.run_once()
            lunch.assert_not_called()
            self.assertEqual(task["status"], "idle")
            self.assertEqual(task["next_run_at"], "2026-12-05T13:00:00")
            self.assertIn("no confirmed active shift", self.saved()[0]["run_history"][0]["shift_skip"])
            RoutineTestClock.current = datetime(2026, 12, 5, 13)
            work_state.return_value["active_shift"] = {"date": "2026-12-05", "clock_in_at": "2026-12-05T08:00:00"}
            self.run_once()
            lunch.assert_called_once_with()
            self.assertEqual(task["next_run_at"], "2026-12-06T13:00:00")
            self.assertNotIn("shift_skip", task)

    def test_off_shift_occurrence_does_not_run_after_a_later_clock_in(self):
        task = self.enqueue("Processing", task_type="crm.processing", task_arguments={},
                            queue_mode="scheduled", scheduled_for=(datetime.now() + timedelta(minutes=1)).isoformat())
        now = datetime.now()
        task["next_run_at"] = (now - timedelta(minutes=20)).isoformat()
        state = server._new_work_state()
        state["active_shift"] = {"clock_in_at": (now - timedelta(minutes=10)).isoformat()}
        task["fn"] = mock.Mock()
        with mock.patch.object(server, "load_work_state", return_value=state):
            self.run_once()
        task["fn"].assert_not_called()
        self.assertIn("scheduled time was before the active shift", task["shift_skip"])

    def test_zero_interval_repeat_stops_when_clocked_out(self):
        task = self.enqueue("Processing", task_type="crm.processing", task_arguments={},
                            queue_mode="repeat", repeat_interval_minutes=0)
        task["fn"] = mock.Mock()
        with mock.patch.object(server, "load_work_state", return_value=server._new_work_state()):
            self.run_once()
        task["fn"].assert_not_called()
        self.assertEqual(task["status"], "failed")
        self.assertIsNone(task["next_run_at"])
        self.assertEqual(len(task["run_history"]), 1)

    def test_system_power_and_clock_in_do_not_read_shift_state(self):
        self.enqueue("Sleep PC", task_type="system.power", task_arguments={"action": "sleep"})
        self.enqueue("Work In", task_type="communications.work", task_arguments={"action": "in"})
        self.enqueue("Sync Paycom Hours", task_type="communications.work_sync", task_arguments={})
        self.enqueue("Slack Out", task_type="communications.slack", task_arguments={"action": "out"})
        with mock.patch.object(server, "load_work_state") as work_state:
            for _ in range(4):
                self.run_once()
            work_state.assert_not_called()
        self.assertTrue(all(task["status"] == "completed" for task in self.saved()))

    def test_worker_restores_due_task_and_persists_repeat_wait(self):
        task = self.enqueue(queue_mode="scheduled", scheduled_for=(datetime.now() + timedelta(minutes=1)).isoformat())
        # Simulate a schedule that elapsed while the application was stopped.
        task["next_run_at"] = (datetime.now() - timedelta(minutes=1)).isoformat()
        server._persist_automation_queue_locked()
        with mock.patch.object(server, "run_slack", return_value=(True, "Confirmed")) as run:
            self.restart()
            self.run_once()
            run.assert_called_once_with(action="in")
        self.assertEqual(self.restart()[0]["status"], "completed")
        self.assertEqual(server.automation_queue_tasks[0]["id"], task["id"])
        repeated = self.enqueue("Repeated", queue_mode="repeat", repeat_interval_minutes=7)
        self.run_once()
        restored = self.restart()[1]
        self.assertEqual(restored["id"], repeated["id"])
        self.assertEqual(restored["status"], "idle")
        self.assertEqual(restored["run_count"], 1)
        self.assertEqual(restored["run_history"][0]["message"], "Done")
        self.assertGreater(datetime.fromisoformat(restored["next_run_at"]), datetime.now())

    def test_restored_queue_respects_safe_sync_startup_lock(self):
        self.enqueue()
        self.restart()
        with (
            mock.patch.object(server, "_automation_version_block_reason", return_value="Update required"),
            mock.patch.object(server.automation_queue_condition, "wait", side_effect=StopIteration),
            mock.patch.object(server, "run_slack") as run,
            self.assertRaises(StopIteration),
        ):
            server._automation_queue_worker_loop()
        run.assert_not_called()
        self.assertEqual(self.saved()[0]["status"], "queued")

    def test_unknown_or_invalid_runner_stays_visible_for_review(self):
        self.enqueue("Unsupported", task_type="unknown.runner")
        self.enqueue("Missing action", task_type="communications.work", task_arguments={})
        for task in self.restart():
            self.assertEqual(task["status"], "failed")
            self.assertIsNone(task["fn"])
            self.assertIn("cannot be restored safely", task["restore_error"])
            self.assertFalse(server.retry_automation_queue_task(task["id"])[0])

    def test_corrupt_or_incompatible_state_is_preserved(self):
        for contents in ("{broken", '{"version":2,"tasks":[]}', '{"version":1,"tasks":[{}]}'):
            with self.subTest(contents=contents):
                self.path.write_text(contents, encoding="utf-8")
                server.automation_queue_persistence_enabled = False
                with self.assertRaisesRegex(RuntimeError, "preserved for recovery"):
                    server.restore_automation_queue()
                self.assertEqual(self.path.read_text(encoding="utf-8"), contents)

    def test_invalid_result_context_is_preserved_for_recovery(self):
        self.enqueue()
        document = json.loads(self.path.read_text(encoding="utf-8"))
        for context in ([], "", False, 0, "invalid"):
            with self.subTest(context=context):
                document["tasks"][0]["result_context"] = context
                contents = json.dumps(document)
                self.path.write_text(contents, encoding="utf-8")
                server.automation_queue_persistence_enabled = False
                with self.assertRaisesRegex(RuntimeError, "preserved for recovery"):
                    server.restore_automation_queue()
                self.assertEqual(self.path.read_text(encoding="utf-8"), contents)

    def test_failed_atomic_save_preserves_previous_state_and_does_not_start_work(self):
        task = self.enqueue()
        before = self.path.read_text(encoding="utf-8")
        task["fn"] = mock.Mock()
        with (
            mock.patch.object(server.os, "replace", side_effect=OSError("Disk unavailable")),
            mock.patch.object(server.automation_queue_condition, "wait", side_effect=StopIteration),
            self.assertLogs(server.logger, level="ERROR"),
            self.assertRaises(StopIteration),
        ):
            server._automation_queue_worker_loop()
        task["fn"].assert_not_called()
        self.assertEqual(task["status"], "queued")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertIn("Check disk space", server.get_automation_queue_payload()["persistence_error"])

    def test_weekly_and_daily_routines_follow_the_server_clock(self):
        with mock.patch.object(server, "datetime", RoutineTestClock), mock.patch.object(
            RoutineTestClock, "current", datetime(2026, 12, 4, 12)
        ):
            lunch = self.enqueue("Slack Lunch Start", queue_mode="routine", task_type="communications.slack_lunch",
                                 task_arguments={"force_test_url": False},
                                 routine_schedule={"frequency": "weekly", "time": "13:00", "weekdays": [1, 2, 3, 4, 5]})
            rush = self.enqueue("Rush", queue_mode="routine", task_type="crm.processing", task_arguments={"processing_filter": "rush"},
                                routine_schedule={"frequency": "weekly", "time": "11:00", "weekdays": [7, 1, 2, 3, 4, 5]})
            daily = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "11:00"})
            self.assertEqual(lunch["next_run_at"], "2026-12-04T13:00:00")
            self.assertEqual(rush["next_run_at"], "2026-12-06T11:00:00")
            self.assertEqual(daily["next_run_at"], "2026-12-05T11:00:00")
            self.assertEqual(server._automation_queue_promote_due_idle_locked(), [])

            RoutineTestClock.current = datetime(2026, 12, 4, 13, 15)
            self.run_once()
            self.assertEqual(lunch["status"], "idle")
            self.assertEqual(lunch["next_run_at"], "2026-12-07T13:00:00")
            self.assertEqual(lunch["run_history"][0]["run_number"], 1)
            restored = self.restart()
            self.assertEqual({row["id"]: row["next_run_at"] for row in restored}, {
                row["id"]: row["next_run_at"] for row in (lunch, rush, daily)
            })

    def test_routine_skips_missed_occurrences_after_restart_and_long_runs(self):
        with mock.patch.object(server, "datetime", RoutineTestClock), mock.patch.object(
            RoutineTestClock, "current", datetime(2026, 12, 4, 12)
        ):
            self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
            RoutineTestClock.current = datetime(2026, 12, 7, 14)
            routine, = self.restart()
            self.assertEqual(routine["next_run_at"], "2026-12-08T13:00:00")
            self.assertEqual(routine["run_count"], 0)
            RoutineTestClock.current = datetime(2026, 12, 8, 13)
            with server.automation_queue_condition:
                server._automation_queue_promote_due_idle_locked()
                self.assertTrue(server._start_automation_queue_task_locked(routine))
            RoutineTestClock.current = datetime(2026, 12, 10, 15)
            server._finish_automation_queue_task(routine, True, "Done")
            self.assertEqual(routine["next_run_at"], "2026-12-11T13:00:00")
            self.assertEqual(routine["run_count"], 1)

    def test_removing_a_running_routine_stops_future_occurrences_after_completion(self):
        with mock.patch.object(server, "datetime", RoutineTestClock), mock.patch.object(
            RoutineTestClock, "current", datetime(2026, 12, 4, 12)
        ):
            routine = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
            manual = self.enqueue("Manual")
            RoutineTestClock.current = datetime(2026, 12, 4, 13)
            with server.automation_queue_condition:
                server._automation_queue_promote_due_idle_locked()
                self.assertTrue(server._start_automation_queue_task_locked(routine))
            self.assertFalse(server.delete_automation_queue_task(routine["id"], view="manual")[0])
            self.assertTrue(server.delete_automation_queue_task(routine["id"], view="routine")[0])
            self.assertTrue(next(row for row in self.saved() if row["id"] == routine["id"])["remove_after_run"])
            self.assertEqual(routine["status"], "running")
            server._finish_automation_queue_task(routine, True, "Done")
            self.assertEqual([row["id"] for row in self.restart()], [manual["id"]])

    def test_cancel_routine_stops_only_its_worker_then_restores_next_occurrence(self):
        with mock.patch.object(server, "datetime", RoutineTestClock), mock.patch.object(
            RoutineTestClock, "current", datetime(2026, 12, 4, 12)
        ):
            routine = self.enqueue(queue_mode="routine", routine_schedule={
                "frequency": "weekly", "time": "13:00", "weekdays": [1, 2, 3, 4, 5],
            })
            RoutineTestClock.current = datetime(2026, 12, 4, 13)
            with server.automation_queue_condition:
                server._automation_queue_promote_due_idle_locked()
                self.assertTrue(server._start_automation_queue_task_locked(routine))
            workers = {101: {"task_id": routine["id"]}, 102: {"task_id": "another-task"}}
            with (
                mock.patch.object(server, "active_automation_processes", workers),
                mock.patch.object(server, "force_stopped_process_pids", set()),
                mock.patch.object(server, "_kill_process_tree") as stop_process,
                mock.patch.object(server, "force_stop_automation") as force_stop,
            ):
                self.assertTrue(server.cancel_automation_queue_task(routine["id"])[0])
                self.assertTrue(server.cancel_automation_queue_task(routine["id"])[0])
                stop_process.assert_called_once_with(101)
                force_stop.assert_not_called()
            self.assertTrue(routine["routine_stop_event"].is_set())
            self.assertTrue(self.saved()[0]["cancel_requested"])
            self.assertEqual(routine["status"], "running")
            server._finish_automation_queue_task(routine, False, "Worker stopped.")
            with mock.patch.object(server, "run_slack", return_value=(True, "Done")) as run:
                restored, = self.restart()
                self.assertEqual(restored["id"], routine["id"])
                self.assertEqual(restored["status"], "idle")
                self.assertEqual(restored["next_run_at"], "2026-12-07T13:00:00")
                self.assertFalse(restored["cancel_requested"])
                self.assertTrue(restored["run_history"][0]["canceled"])
                self.assertFalse(server.cancel_automation_queue_task(restored["id"])[0])
                run.assert_not_called()
                RoutineTestClock.current = datetime(2026, 12, 7, 13)
                self.run_once()
                run.assert_called_once_with(action="in")
                self.assertEqual(restored["next_run_at"], "2026-12-08T13:00:00")

    def test_manual_clear_cancels_only_running_routines_and_keeps_their_schedules(self):
        with mock.patch.object(server, "datetime", RoutineTestClock), mock.patch.object(
            RoutineTestClock, "current", datetime(2026, 12, 4, 12)
        ):
            running = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
            waiting = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "15:00"})
            manual = self.enqueue()
            RoutineTestClock.current = datetime(2026, 12, 4, 13)
            with server.automation_queue_condition:
                server._automation_queue_promote_due_idle_locked()
                self.assertTrue(server._start_automation_queue_task_locked(running))
            with (
                mock.patch.object(server, "_stop_queue_task_processes") as stop,
                mock.patch.object(server, "_write_json_file_atomic", side_effect=OSError("Disk unavailable")),
            ):
                self.assertFalse(server.clear_automation_queue("manual")[0])
                self.assertFalse(running["cancel_requested"])
                self.assertFalse(running["routine_stop_event"].is_set())
                self.assertIn(manual, server.automation_queue_tasks)
                stop.assert_not_called()
            with mock.patch.object(server, "_stop_queue_task_processes") as stop:
                self.assertTrue(server.clear_automation_queue("manual")[0])
                stop.assert_called_once_with(running["id"])
            self.assertTrue(running["cancel_requested"])
            self.assertFalse(running.get("remove_after_run"))
            self.assertFalse(waiting["cancel_requested"])
            self.assertEqual(waiting["next_run_at"], "2026-12-04T15:00:00")
            self.assertNotIn(manual, server.automation_queue_tasks)
            server._finish_automation_queue_task(running, False, "Worker stopped.")
            restored = {row["id"]: row for row in self.restart()}
            self.assertEqual(set(restored), {running["id"], waiting["id"]})
            self.assertEqual(restored[running["id"]]["next_run_at"], "2026-12-05T13:00:00")

    def test_routine_cancellation_waits_for_processing_cleanup_and_blocks_late_launch(self):
        routine = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
        with server.automation_queue_condition:
            self.assertTrue(server._start_automation_queue_task_locked(routine))
        with mock.patch.object(server, "_stop_queue_task_processes"):
            self.assertTrue(server.cancel_automation_queue_task(routine["id"])[0])
        token = server._automation_routine_run.set((routine["id"], routine["routine_stop_event"]))
        try:
            with mock.patch.object(server.subprocess, "Popen") as launch:
                ok, _message, payload = server._run_script("fixture.py", [], "Routine fixture")
                self.assertFalse(ok)
                self.assertTrue(payload["stopped"])
                launch.assert_not_called()
            status = mock.Mock(side_effect=[
                {"running": True},
                {"running": False, "runtime": {"lastSuccess": False, "lastMessage": "Worker stopped."}},
            ])
            with mock.patch.object(server.time, "sleep"):
                self.assertEqual(server._wait_for_queued_run_result(status, "Queued"), (False, "Worker stopped.", {}))
            self.assertEqual(status.call_count, 2)
        finally:
            server._automation_routine_run.reset(token)

    def test_worker_that_registers_during_routine_cancellation_is_stopped(self):
        routine = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
        with server.automation_queue_condition:
            self.assertTrue(server._start_automation_queue_task_locked(routine))
        proc = mock.Mock(pid=101)

        def launch_worker(*args, **kwargs):
            self.assertTrue(server.cancel_automation_queue_task(routine["id"])[0])
            return proc

        token = server._automation_routine_run.set((routine["id"], routine["routine_stop_event"]))
        try:
            with (
                mock.patch.object(server, "active_automation_processes", {102: {"task_id": "other-task"}}),
                mock.patch.object(server, "force_stopped_process_pids", set()),
                mock.patch.object(server, "_kill_process_tree") as stop,
                mock.patch.object(server, "_resolve_console_python", return_value="python"),
                mock.patch.object(server, "load_node_preferences", return_value={"headless": True}),
                mock.patch.object(server.os.path, "exists", return_value=False),
                mock.patch.object(server.subprocess, "Popen", side_effect=launch_worker),
            ):
                ok, _message, payload = server._run_script("fixture.py", [], "Routine fixture", show_terminal=True)
                self.assertFalse(ok)
                self.assertTrue(payload["stopped"])
                stop.assert_called_once_with(101)
        finally:
            server._automation_routine_run.reset(token)

    def test_clear_only_removes_the_selected_view_and_rolls_back_if_saving_fails(self):
        routine = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
        first = self.enqueue("Manual One")
        second = self.enqueue("Manual Two")
        with mock.patch.object(server, "_write_json_file_atomic", side_effect=OSError("Disk unavailable")):
            self.assertFalse(server.clear_automation_queue("manual")[0])
        self.assertEqual(server.automation_queue_tasks, [routine, first, second])
        self.assertTrue(server.clear_automation_queue("manual")[0])
        self.assertEqual([row["id"] for row in self.restart()], [routine["id"]])
        remaining = self.enqueue("Manual Three")
        self.assertTrue(server.clear_automation_queue("routine")[0])
        self.assertEqual([row["id"] for row in self.restart()], [remaining["id"]])

    def test_clear_keeps_running_entries_and_persists_their_results(self):
        routine_schedule = {"frequency": "daily", "time": "13:00"}
        cases = (
            ("manual", {"queue_mode": "normal"}, "completed"),
            ("manual", {"queue_mode": "repeat", "repeat_interval_minutes": 5}, "idle"),
            ("routine", {"queue_mode": "routine", "routine_schedule": routine_schedule}, "idle"),
        )
        for view, options, expected_status in cases:
            with self.subTest(mode=options["queue_mode"]):
                task = self.enqueue(**options)
                with server.automation_queue_condition:
                    self.assertTrue(server._start_automation_queue_task_locked(task))
                self.assertTrue(server.clear_automation_queue(view)[0])
                self.assertEqual(task["status"], "running")
                self.assertFalse(task.get("remove_after_run"))
                self.assertFalse(task["cancel_requested"])

                server._finish_automation_queue_task(task, True, "Done")
                restored = {row["id"]: row for row in self.restart()}[task["id"]]
                self.assertEqual(restored["status"], expected_status)
                self.assertEqual(restored["result_context"]["report"]["message"], "Saved result")
                if expected_status == "idle":
                    self.assertIsNotNone(restored["next_run_at"])
                    self.assertEqual(restored["run_history"][0]["message"], "Done")

    def test_interrupted_and_uncertain_routines_pause_without_retry(self):
        first = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
        second = self.enqueue(queue_mode="routine", routine_schedule={"frequency": "daily", "time": "13:00"})
        with server.automation_queue_condition:
            self.assertTrue(server._start_automation_queue_task_locked(first))
            self.assertTrue(server._start_automation_queue_task_locked(second))
        server._finish_automation_queue_task(first, False, "Slack delivery unconfirmed")
        for row in self.restart():
            self.assertEqual(row["status"], "failed")
            self.assertIsNone(row["next_run_at"])
            self.assertFalse(server.retry_automation_queue_task(row["id"])[0])

    def test_removed_scanner_jobs_stop_and_existing_extension_actions_restore(self):
        arguments = {"order_id": "5010529", "process": "copyright_reachout", "reason": "Original reason"}
        self.enqueue("Old Sheet Scan", task_type="crm.mass_emailer", task_arguments={})
        self.enqueue("Old Sheet Row Retry", task_type="crm.sheet_scanner_order",
                     task_arguments={**arguments, "delete_sheet_row": True, "sheet_row_number": 8})
        self.enqueue("Old Extension Reachout", task_type="crm.sheet_scanner_order",
                     task_arguments={**arguments, "delete_sheet_row": False},
                     execution_descriptor={"kind": "crm.extension_manual", "arguments": {
                         "order_id": arguments["order_id"], "automation_key": arguments["process"],
                         "reason": arguments["reason"],
                     }})
        with mock.patch.object(server, "run_crm_extension_manual_order_run_queued") as run:
            batch, sheet_row, extension = self.restart()
            for row in (batch, sheet_row):
                self.assertEqual(row["status"], "failed")
                self.assertIn("was removed", row["restore_error"])
                self.assertIsNone(row["fn"])
            self.assertEqual(extension["task_type"], "crm.order_action")
            self.assertEqual(extension["task_arguments"], arguments)
            extension["fn"]()
            run.assert_called_once_with(order_id=arguments["order_id"], automation_key=arguments["process"], reason=arguments["reason"])

if __name__ == "__main__":
    unittest.main()
