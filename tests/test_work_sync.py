import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

import server


class WorkSyncTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(server, "paycom_bypass_enabled", False)
        patch.start()
        self.addCleanup(patch.stop)

    def test_auto_clock_out_uses_a_local_timer(self):
        auto_out_at = datetime.now() + timedelta(hours=1)
        timer = mock.Mock()
        with (
            mock.patch.object(server, "auto_clock_timer", None),
            mock.patch.object(server.threading, "Timer", return_value=timer) as timer_factory,
        ):
            server.schedule_auto_clock_out(auto_out_at)

        delay = timer_factory.call_args.args[0]
        self.assertGreater(delay, 0)
        self.assertLessEqual(delay, 3600)
        self.assertIs(timer_factory.call_args.args[1], server._auto_clock_out_timer_callback)
        self.assertTrue(timer.daemon)
        timer.start.assert_called_once_with()

    def test_split_shift_replaces_stale_morning_timer(self):
        now = datetime(2026, 9, 7, 13)
        state = server._new_work_state(now.date())
        state["total_paid_hours"] = 12.18
        state["days"]["2026-09-07"] = {"clock_out_at": "2026-09-07T09:37:00", "paid_hours": 99}
        state["active_shift"] = {"date": "2026-09-07", "clock_in_at": "2026-09-07T07:04:00"}
        server._merge_paycom_day_rows_into_state(state, [{
            "date_label": "Mon 09/07", "hours": 2.55,
            "clock_in": "07:04 AM", "clock_out": "09:37 AM",
            "segments": [{"clock_in": "07:04 AM", "clock_out": "09:37 AM"},
                         {"clock_in": "12:11 PM", "clock_out": None}],
        }])
        changed, _ = server._infer_active_shift_from_paycom_rows(state, now)
        self.assertTrue(changed)
        self.assertEqual(state["active_shift"]["clock_in_at"], "2026-09-07T12:11:00")
        self.assertEqual(state["days"]["2026-09-07"]["paid_hours"], 2.55)
        self.assertIsNone(state["days"]["2026-09-07"]["clock_out_at"])
        self.assertTrue(server._active_shift_open_status(state, state["active_shift"], now=now)[0])
        self.assertFalse(server._infer_active_shift_from_paycom_rows(state, now)[0])

    def test_manual_sync_imports_open_paycom_punch_and_recomputes_cap_schedule(self):
        today = datetime.now().date()
        day_label = today.strftime("%a %m/%d")
        fd, state_path = tempfile.mkstemp(prefix="work-sync-", suffix=".json")
        os.close(fd)
        try:
            with (
                mock.patch.object(server, "WORK_STATE_FILE", state_path),
                mock.patch.object(server, "WORK_CLOCK_SYNC_FROM_PAYCOM", True),
                mock.patch.object(server, "WORK_CLOCK_CAPPED", True),
                mock.patch.object(
                    server,
                    "sync_week_hours_from_paycom",
                    return_value=(
                        True,
                        "Paycom sync succeeded.",
                        38.46,
                        [
                            {
                                "date_label": day_label,
                                "hours": None,
                                "clock_in": "07:41 AM",
                                "clock_out": None,
                            }
                        ],
                    ),
                ),
                mock.patch.object(
                    server,
                    "ensure_auto_clock_out_schedule_if_needed",
                    return_value=(True, "Auto clock-out is now scheduled for today 2:43 PM."),
                ) as schedule,
            ):
                server.save_work_state(server._new_work_state(today))

                ok, message = server.run_work_sync()

                state = server.load_work_state(datetime.combine(today, datetime.min.time()))

            self.assertTrue(ok)
            self.assertEqual(state["total_paid_hours"], 38.46)
            self.assertEqual(state["active_shift"]["source"], "paycom-sync")
            self.assertIn("Detected active Paycom clock-in", message)
            schedule.assert_called_once_with(force_recompute=True)
        finally:
            if os.path.exists(state_path):
                os.remove(state_path)

    def test_direct_clock_out_closes_the_shift_even_when_paycom_hours_cannot_sync(self):
        now = datetime(2026, 12, 16, 14)
        state = server._new_work_state(now.date())
        state["active_shift"] = {"clock_in_at": "2026-12-16T08:00:00", "date": "2026-12-16"}
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(server, "WORK_STATE_FILE", os.path.join(directory, "work.json")),
            mock.patch.object(server, "datetime", wraps=datetime) as clock,
            mock.patch.object(server, "_run_clock_action_with_retry", return_value=(True, "Clock-out confirmed.")),
            mock.patch.object(server, "WORK_CLOCK_SYNC_FROM_PAYCOM", True),
            mock.patch.object(server, "sync_week_hours_from_paycom", return_value=(False, "Offline", None, [])),
            mock.patch.object(server, "_cancel_auto_clock_timer_locked"),
            mock.patch.object(server, "cancel_slack_lunch_break") as cancel_lunch,
            mock.patch.object(server, "refresh_tray_status_from_state"),
            mock.patch.object(server, "_audit_result"),
        ):
            clock.now.return_value = now
            server.save_work_state(state)
            self.assertFalse(server._automation_queue_shift_skip({"task_type": "communications.slack_lunch"}))
            ok, message = server.run_clock("out")
            self.assertTrue(ok, message)
            self.assertIn("Paycom sync after clock-out failed", message)
            saved = server.load_work_state()
            self.assertIsNone(saved["active_shift"])
            self.assertEqual(saved["days"]["2026-12-16"]["clock_out_at"], now.isoformat())
            self.assertIn("no confirmed active shift", server._automation_queue_shift_skip({"task_type": "crm.processing"}))
            cancel_lunch.assert_called_once_with()

    def test_unconfirmed_clock_out_blocks_work_and_old_timecard_rows_cannot_reopen_it(self):
        now = datetime(2026, 12, 16, 14)
        day = now.date().isoformat()
        state = server._new_work_state(now.date())
        state["active_shift"] = {"clock_in_at": f"{day}T08:00:00", "date": day}
        state["days"][day] = {"paycom_clock_in": "08:00 AM"}
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(server, "WORK_STATE_FILE", os.path.join(directory, "work.json")),
            mock.patch.object(server, "datetime", wraps=datetime) as clock,
            mock.patch.object(server, "_run_clock_action_with_retry", return_value=(False, "Paycom punch unconfirmed.")),
            mock.patch.object(server, "_audit_result"),
        ):
            clock.now.return_value = now
            server.save_work_state(state)
            self.assertFalse(server.run_clock("out")[0])
            saved = server.load_work_state()
            self.assertEqual(saved["clock_out_pending"], now.isoformat())
            self.assertIn("clock-out is unconfirmed", server._automation_queue_shift_skip({"task_type": "crm.processing"}))
            self.assertFalse(server._infer_active_shift_from_paycom_rows(saved, now)[0])
            self.assertIn("clock_out_pending", saved)

    def test_lunch_return_cannot_send_on_a_different_shift(self):
        now = datetime(2026, 12, 16, 14)
        state = server._new_work_state(now.date())
        state["active_shift"] = {"clock_in_at": "2026-12-16T13:30:00"}
        with (
            mock.patch.object(server, "datetime", wraps=datetime) as clock,
            mock.patch.object(server, "load_work_state", return_value=state),
        ):
            clock.now.return_value = now
            task = {"task_type": "communications.slack_lunch_return", "task_arguments": {
                "expected_clock_in_at": "2026-12-16T08:00:00",
            }}
            self.assertIn("original shift is no longer active", server._automation_queue_shift_skip(task))
            task["task_arguments"]["expected_clock_in_at"] = state["active_shift"]["clock_in_at"]
            self.assertEqual(server._automation_queue_shift_skip(task), "")

    def test_paycom_bypass_allows_off_shift_lunch_and_its_return(self):
        with (
            mock.patch.object(server, "load_work_state", return_value=server._new_work_state()),
            mock.patch.object(server, "lunch_break_state", {}),
            mock.patch.object(server, "lunch_return_timer", None),
            mock.patch.object(server.threading, "Timer"),
            mock.patch.object(server, "_resolve_slack_lunch_messages", return_value=("monday", "break", "back")),
            mock.patch.object(server, "_run_slack_custom_action_with_retry", return_value=(True, "Sent")) as send,
            mock.patch.object(server, "enqueue_automation") as enqueue,
        ):
            self.assertFalse(server._start_slack_lunch_break_locked()[0])
            send.assert_not_called()
            server.paycom_bypass_enabled = True
            self.assertTrue(server._start_slack_lunch_break_locked()[0])
            send.assert_called_once_with("break", retries=1, delay_seconds=3, force_test_url=False)
            server._slack_lunch_return_timer_callback(server.lunch_break_state["return_at"])
            task = enqueue.call_args.kwargs
            self.assertIsNone(task["task_arguments"]["expected_clock_in_at"])
            self.assertEqual(server._automation_queue_shift_skip(task), "")
            server.paycom_bypass_enabled = False
            self.assertIn("no confirmed active shift", server._automation_queue_shift_skip(task))


if __name__ == "__main__":
    unittest.main()
