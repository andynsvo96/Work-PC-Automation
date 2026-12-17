import json
import os
import tempfile
import unittest

import node_preferences


class NodePreferencesTests(unittest.TestCase):
    def test_missing_file_preserves_safe_manual_default(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = node_preferences.load_node_preferences(os.path.join(folder, "missing.json"))
        self.assertEqual(
            payload,
            {
                "worker_mode": "manual",
                "manual_workers": 1,
                "headless": True,
                "clipboard_auto_sync": False,
                "automatic_updates": False,
                "paycom_bypass": False,
            },
        )

    def test_update_persists_manual_override(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "node.json")
            payload = node_preferences.update_node_preferences(
                {"worker_mode": "manual", "manual_workers": 7},
                path,
            )
            self.assertEqual(payload["manual_workers"], 7)
            with open(path, "r", encoding="utf-8") as handle:
                stored = json.load(handle)
            self.assertEqual(stored, payload)

    def test_worker_count_is_bounded(self):
        self.assertEqual(node_preferences.normalize_node_preferences({"manual_workers": 99})["manual_workers"], 8)
        self.assertEqual(node_preferences.normalize_node_preferences({"manual_workers": 0})["manual_workers"], 1)

    def test_clipboard_auto_sync_is_machine_local_and_opt_in(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "node.json")
            payload = node_preferences.update_node_preferences({"clipboard_auto_sync": True}, path)
            self.assertTrue(payload["clipboard_auto_sync"])
            self.assertTrue(node_preferences.load_node_preferences(path)["clipboard_auto_sync"])

    def test_automatic_updates_are_opt_in_and_survive_other_settings_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "node.json")
            node_preferences.update_node_preferences({"automatic_updates": "false"}, path)
            self.assertFalse(node_preferences.load_node_preferences(path)["automatic_updates"])
            node_preferences.update_node_preferences({"automatic_updates": True}, path)
            node_preferences.update_node_preferences({"headless": False}, path)
            self.assertTrue(node_preferences.load_node_preferences(path)["automatic_updates"])
            node_preferences.update_node_preferences({"automatic_updates": False}, path)
            self.assertFalse(node_preferences.load_node_preferences(path)["automatic_updates"])

    def test_headless_mode_is_machine_local_and_defaults_to_enabled(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "node.json")
            payload = node_preferences.update_node_preferences({"headless": False}, path)
            self.assertFalse(payload["headless"])
            self.assertFalse(node_preferences.load_node_preferences(path)["headless"])

    def test_paycom_bypass_is_opt_in_and_survives_other_settings_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "node.json")
            node_preferences.update_node_preferences({"paycom_bypass": "true"}, path)
            self.assertFalse(node_preferences.load_node_preferences(path)["paycom_bypass"])
            node_preferences.update_node_preferences({"paycom_bypass": True}, path)
            node_preferences.update_node_preferences({"headless": False}, path)
            self.assertTrue(node_preferences.load_node_preferences(path)["paycom_bypass"])
            node_preferences.update_node_preferences({"paycom_bypass": False}, path)
            self.assertFalse(node_preferences.load_node_preferences(path)["paycom_bypass"])


if __name__ == "__main__":
    unittest.main()
