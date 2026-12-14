import subprocess
import unittest
from unittest import mock

import safe_sync


class SafeSyncTests(unittest.TestCase):
    def test_status_output_is_safe_without_a_console(self):
        with mock.patch.object(safe_sync.sys, "stdout", None):
            safe_sync._write_status("hidden launcher")

    def test_git_uses_background_creation_flags_when_available(self):
        completed = subprocess.CompletedProcess(["git"], 0, stdout="ok\n", stderr="")
        with mock.patch("safe_sync.subprocess.run", return_value=completed) as run:
            self.assertEqual(safe_sync._run(".", "status"), (0, "ok"))

        if safe_sync._GIT_CREATION_FLAGS:
            self.assertEqual(
                run.call_args.kwargs.get("creationflags"),
                safe_sync._GIT_CREATION_FLAGS,
            )
        else:
            self.assertNotIn("creationflags", run.call_args.kwargs)

    @mock.patch("safe_sync.get_git_version_state")
    def test_dirty_tree_is_blocked_without_fetch(self, mock_state):
        mock_state.return_value = {"available": True, "dirty": True, "relation": "current"}
        with mock.patch("safe_sync._run") as mock_run:
            result = safe_sync.sync_repository(".")
        self.assertTrue(result["blocked"])
        mock_run.assert_not_called()

    @mock.patch("safe_sync.get_git_version_state")
    def test_current_tree_does_not_pull(self, mock_state):
        mock_state.side_effect = [
            {"available": True, "dirty": False, "relation": "current"},
            {"available": True, "dirty": False, "relation": "current"},
        ]
        with mock.patch("safe_sync._run", return_value=(0, "")) as mock_run:
            result = safe_sync.sync_repository(".")
        self.assertTrue(result["success"])
        self.assertFalse(result["updated"])
        self.assertEqual(mock_run.call_args.args[1:], ("fetch", "origin", "main"))

    @mock.patch("safe_sync.get_git_version_state")
    def test_behind_tree_uses_fast_forward_only(self, mock_state):
        mock_state.side_effect = [
            {"available": True, "dirty": False, "relation": "behind"},
            {"available": True, "dirty": False, "relation": "behind"},
            {"available": True, "dirty": False, "relation": "current"},
        ]
        with mock.patch("safe_sync._run", side_effect=[(0, ""), (0, "updated")]) as mock_run:
            result = safe_sync.sync_repository(".")
        self.assertTrue(result["updated"])
        self.assertEqual(mock_run.call_args_list[1].args[1:], ("pull", "--ff-only", "origin", "main"))

    @mock.patch("safe_sync.get_git_version_state")
    def test_publish_update_commits_tracked_changes_pushes_main_and_verifies_clean(self, mock_state):
        dirty = {"available": True, "dirty": True, "relation": "current", "branch": "main"}
        ahead = {"available": True, "dirty": False, "relation": "ahead", "branch": "main"}
        current = {"available": True, "dirty": False, "relation": "current", "branch": "main"}
        mock_state.side_effect = [dirty, dirty, ahead, ahead, current]
        with mock.patch(
            "safe_sync._run",
            side_effect=[
                (0, " M server.py"),
                (0, "fetched"),
                (0, "staged"),
                (0, "committed"),
                (0, "pushed"),
            ],
        ) as mock_run:
            result = safe_sync.publish_repository_update(".")

        self.assertTrue(result["success"])
        calls = [call.args[1:] for call in mock_run.call_args_list]
        self.assertIn(("add", "--update", "--", "."), calls)
        self.assertIn(("commit", "-m", "Update automation app"), calls)
        self.assertIn(("push", "origin", "HEAD:main"), calls)

    @mock.patch("safe_sync.get_git_version_state")
    def test_publish_update_refuses_untracked_files(self, mock_state):
        state = {"available": True, "dirty": True, "relation": "current", "branch": "main"}
        mock_state.return_value = state
        with mock.patch("safe_sync._run", return_value=(0, "?? local-script.py")) as mock_run:
            result = safe_sync.publish_repository_update(".")

        self.assertTrue(result["blocked"])
        self.assertIn("untracked files", result["message"])
        self.assertEqual(mock_run.call_count, 1)

    @mock.patch("safe_sync.get_git_version_state")
    def test_publish_update_stages_safe_new_source_files(self, mock_state):
        dirty = {"available": True, "dirty": True, "relation": "current", "branch": "main"}
        ahead = {"available": True, "dirty": False, "relation": "ahead", "branch": "main"}
        current = {"available": True, "dirty": False, "relation": "current", "branch": "main"}
        mock_state.side_effect = [dirty, dirty, ahead, ahead, current]
        with mock.patch(
            "safe_sync._run",
            side_effect=[
                (0, "?? workers/new_worker.py\0?? tests/test_new_worker.py\0?? tests/test_all_tabs.mjs\0"),
                (0, "staged new files"),
                (0, "fetched"),
                (0, "staged tracked files"),
                (0, "committed"),
                (0, "pushed"),
            ],
        ) as mock_run:
            result = safe_sync.publish_repository_update(".")

        self.assertTrue(result["success"])
        calls = [call.args[1:] for call in mock_run.call_args_list]
        self.assertIn(
            ("add", "--", "workers/new_worker.py", "tests/test_new_worker.py", "tests/test_all_tabs.mjs"),
            calls,
        )

    def test_safe_untracked_source_path_rejects_sensitive_and_runtime_files(self):
        self.assertTrue(safe_sync._safe_untracked_source_path("queue_order_work.py"))
        self.assertTrue(safe_sync._safe_untracked_source_path("process_locks.py"))
        self.assertFalse(safe_sync._safe_untracked_source_path("queue_order_work.local.py"))
        self.assertFalse(safe_sync._safe_untracked_source_path("process_locks.backup.py"))
        self.assertTrue(safe_sync._safe_untracked_source_path("workers/new_worker.py"))
        self.assertTrue(safe_sync._safe_untracked_source_path("tests/test_new_worker.py"))
        self.assertTrue(safe_sync._safe_untracked_source_path("tests/test_all_tabs.mjs"))
        self.assertTrue(safe_sync._safe_untracked_source_path("crm-order-dark-mode-extension/new-module.mjs"))
        self.assertTrue(
            safe_sync._safe_untracked_source_path(
                "shipping_bypasser_product_color_mappings.json"
            )
        )
        self.assertFalse(safe_sync._safe_untracked_source_path("new_worker.py"))
        self.assertFalse(safe_sync._safe_untracked_source_path("other_root_file.json"))
        self.assertFalse(safe_sync._safe_untracked_source_path("workers/session-token.json"))
        self.assertFalse(safe_sync._safe_untracked_source_path("runtime/state.json"))
        for path in ("new-module.mjs", "tests/session-token.mjs", "runtime/debug/test_all_tabs.mjs"):
            with self.subTest(path=path):
                self.assertFalse(safe_sync._safe_untracked_source_path(path))

    @mock.patch("safe_sync.get_git_version_state")
    def test_publish_update_refuses_non_main_branch(self, mock_state):
        mock_state.return_value = {"available": True, "dirty": True, "relation": "current", "branch": "feature"}
        with mock.patch("safe_sync._run") as mock_run:
            result = safe_sync.publish_repository_update(".")

        self.assertTrue(result["blocked"])
        self.assertIn("main branch", result["message"])
        mock_run.assert_not_called()

    @mock.patch("safe_sync.get_git_version_state")
    def test_unattended_publish_checks_fetched_history_before_staging(self, mock_state):
        dirty = {"available": True, "dirty": True, "relation": "current", "branch": "main"}
        mock_state.side_effect = [dirty, {**dirty, "relation": "behind"}]
        with mock.patch("safe_sync._run", side_effect=[(0, ".git"), (0, ""), (0, "?? tests/test_new.py\0"), (0, "")]) as run:
            result = safe_sync.publish_repository_update(".", unattended=True)
        self.assertTrue(result["blocked"])
        self.assertEqual([call.args[1] for call in run.call_args_list], ["rev-parse", "ls-files", "status", "fetch"])

    @mock.patch("safe_sync.get_git_version_state")
    def test_unattended_publish_refuses_ignored_index_entries(self, mock_state):
        mock_state.return_value = {"available": True, "dirty": True, "relation": "current", "branch": "main"}
        with mock.patch("safe_sync._run", side_effect=[(0, ".git"), (0, "config.py\0")]) as run:
            result = safe_sync.publish_repository_update(".", unattended=True)
        self.assertTrue(result["blocked"])
        self.assertEqual(run.call_count, 2)

    def test_start_marks_safe_sync_complete_for_server(self):
        with (
            mock.patch.dict(safe_sync.os.environ, {"AUTOMATION_VERSION_BLOCK_REASON": "old error"}),
            mock.patch("safe_sync.os.execve") as execve,
        ):
            safe_sync._start_server("/automation")

        environment = execve.call_args.args[2]
        self.assertEqual(environment["AUTOMATION_SAFE_SYNC_COMPLETED"], "1")
        self.assertNotIn("AUTOMATION_VERSION_BLOCK_REASON", environment)
        self.assertEqual(
            execve.call_args.args[1],
            [safe_sync.sys.executable, safe_sync.os.path.join("/automation", "server.py")],
        )


if __name__ == "__main__":
    unittest.main()
