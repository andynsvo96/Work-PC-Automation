import os
import unittest
from unittest import mock

import server


class VersionMonitorTests(unittest.TestCase):
    def test_automatic_updates_default_to_enabled_and_honor_opt_out(self):
        with mock.patch.object(server.config_module, "AUTOMATION_AUTO_UPDATE_ENABLED", True, create=True):
            self.assertTrue(server._automatic_app_updates_enabled())
        with mock.patch.object(server.config_module, "AUTOMATION_AUTO_UPDATE_ENABLED", "off", create=True):
            self.assertFalse(server._automatic_app_updates_enabled())

    def test_start_version_monitor_starts_one_daemon_thread(self):
        monitor = mock.Mock()
        monitor.is_alive.return_value = False
        stop_event = mock.Mock()
        with (
            mock.patch.object(server.config_module, "AUTOMATION_AUTO_UPDATE_ENABLED", False, create=True),
            mock.patch.object(server, "version_monitor_thread", None),
            mock.patch.object(server, "version_monitor_stop", stop_event),
            mock.patch.object(server.threading, "Thread", return_value=monitor) as thread,
        ):
            self.assertIs(server.start_version_monitor(), monitor)

        stop_event.clear.assert_called_once_with()
        thread.assert_called_once_with(
            target=server._version_monitor_loop,
            name="automation-version-monitor",
            daemon=True,
        )
        monitor.start.assert_called_once_with()

    def test_start_version_monitor_does_not_duplicate_a_live_monitor(self):
        monitor = mock.Mock()
        monitor.is_alive.return_value = True
        with (
            mock.patch.object(server.config_module, "AUTOMATION_AUTO_UPDATE_ENABLED", True, create=True),
            mock.patch.object(server, "version_monitor_thread", monitor),
            mock.patch.object(server.threading, "Thread") as thread,
        ):
            self.assertIs(server.start_version_monitor(), monitor)

        thread.assert_not_called()

    def test_local_changes_publish_only_when_opted_in_and_idle(self):
        dirty = {"available": True, "dirty": True, "branch": "main", "relation": "current"}
        clean = {**dirty, "dirty": False, "commit": "abcd1234", "origin_commit": "abcd1234"}
        preferences = {"automatic_updates": False}
        with (
            mock.patch.dict(os.environ, {"AUTOMATION_VERSION_BLOCK_REASON": "Local edits"}),
            mock.patch.object(server, "load_node_preferences", return_value=preferences),
            mock.patch.object(server, "version_monitor_state", {}),
            mock.patch.object(server, "_app_update_safety_block_reason", return_value="Automation running") as safety,
            mock.patch.object(server, "publish_repository_update", return_value={"success": True, "state": clean}) as publish,
            mock.patch.object(server, "_schedule_app_update_restart") as restart,
        ):
            self.assertFalse(server._maybe_schedule_automatic_app_update(dirty))
            preferences["automatic_updates"] = True
            self.assertFalse(server._maybe_schedule_automatic_app_update(dirty))
            self.assertEqual(server.get_version_monitor_state()["automatic_wait_reason"], "Automation running")
            self.assertFalse(server._maybe_schedule_automatic_app_update(dirty, refresh_error="Fetch failed"))
            publish.assert_not_called()
            restart.assert_not_called()

            safety.return_value = None
            self.assertTrue(server._maybe_schedule_automatic_app_update(dirty))
            publish.assert_called_once_with(server.SCRIPT_DIR, unattended=True)
            restart.assert_called_once_with(delay_seconds=2.0)
            self.assertFalse(server.app_update_in_progress)

    def test_failed_automatic_publish_pauses_subsequent_attempts(self):
        dirty = {"available": True, "dirty": True, "branch": "main", "relation": "current"}

        def fail_publish(*_args, **_kwargs):
            self.assertTrue(server._app_update_activity_reason())
            self.assertFalse(server._maybe_schedule_automatic_app_update(dirty))
            return {"success": False, "message": "Git needs review."}

        with (
            mock.patch.object(server, "load_node_preferences", return_value={"automatic_updates": True}),
            mock.patch.object(server, "version_monitor_state", {}),
            mock.patch.object(server, "_app_update_safety_block_reason", return_value=None),
            mock.patch.object(server, "publish_repository_update", side_effect=fail_publish) as publish,
            mock.patch.object(server, "_schedule_app_update_restart") as restart,
        ):
            self.assertFalse(server._maybe_schedule_automatic_app_update(dirty))
            self.assertFalse(server._maybe_schedule_automatic_app_update(dirty))
            self.assertEqual(server.get_app_update_payload(dirty)["automatic_update_error"], "Git needs review.")
            publish.assert_called_once()
            restart.assert_not_called()
            self.assertFalse(server.app_update_in_progress)

    def test_clean_checkout_can_still_auto_sync_with_publishing_off(self):
        behind = {"available": True, "dirty": False, "branch": "main", "relation": "behind"}
        with (
            mock.patch.object(server.config_module, "AUTOMATION_AUTO_UPDATE_ENABLED", True, create=True),
            mock.patch.object(server, "load_node_preferences", return_value={"automatic_updates": False}),
            mock.patch.object(server, "version_monitor_state", {}),
            mock.patch.object(server, "_app_update_safety_block_reason", return_value=None),
            mock.patch.object(server, "publish_repository_update") as publish,
            mock.patch.object(server, "_schedule_app_update_restart") as restart,
        ):
            self.assertTrue(server._maybe_schedule_automatic_app_update(behind))
            publish.assert_not_called()
            restart.assert_called_once_with(delay_seconds=2.0)

    def test_failed_restart_releases_the_queue_gate(self):
        with (
            mock.patch.object(server, "app_update_restart_scheduled", False),
            mock.patch.object(server, "version_monitor_state", {}),
            mock.patch.object(server, "_app_update_safety_block_reason", return_value=None),
            mock.patch.object(server, "_restart_server_process", return_value=(False, "Launcher failed.")),
            mock.patch.object(server.threading, "Thread") as thread,
            mock.patch.object(server.time, "sleep"),
        ):
            server._schedule_app_update_restart()
            self.assertTrue(server._app_update_activity_reason())
            thread.call_args.kwargs["target"]()
            self.assertIsNone(server._app_update_activity_reason())
            self.assertEqual(server.get_version_monitor_state()["automatic_update_error"], "Launcher failed.")


if __name__ == "__main__":
    unittest.main()
