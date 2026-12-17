import unittest
from unittest import mock

import server
from app_security import create_app_security


class AppAuthRouteTests(unittest.TestCase):
    def setUp(self):
        self.previous_required = server.APP_PIN_REQUIRED
        self.previous_config = server.app_security_config
        self.previous_error = server.app_security_initialization_error
        self.previous_secret = server.app.secret_key
        server.APP_PIN_REQUIRED = True
        server.app_security_config = create_app_security("123456")
        server.app_security_initialization_error = None
        server.app.secret_key = server.app_security_config.session_secret
        server.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        server.app_login_attempts.clear()
        self.client = server.app.test_client()

    def tearDown(self):
        server.APP_PIN_REQUIRED = self.previous_required
        server.app_security_config = self.previous_config
        server.app_security_initialization_error = self.previous_error
        server.app.secret_key = self.previous_secret

    def test_pin_login_and_csrf_protection(self):
        response = self.client.get("/api/node-runtime")
        self.assertEqual(response.status_code, 401)

        response = self.client.post("/api/auth/login", json={"pin": "123456"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Expires=", response.headers.get("Set-Cookie", ""))
        self.assertEqual(
            server.app.config["PERMANENT_SESSION_LIFETIME"],
            server.timedelta(days=server.APP_TRUSTED_DEVICE_DAYS),
        )
        token = response.get_json()["csrf_token"]

        response = self.client.post("/api/queue/cancel-all")
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/api/queue/cancel-all", headers={"X-CSRF-Token": token})
        self.assertEqual(response.status_code, 200)

    def test_legacy_get_actions_are_blocked_after_login(self):
        self.client.post("/api/auth/login", json={"pin": "123456"})
        response = self.client.get("/work/in")
        self.assertEqual(response.status_code, 405)

    def test_clipboard_peer_endpoint_requires_valid_machine_signature(self):
        response = self.client.get("/api/clipboard/peer/status")
        self.assertEqual(response.status_code, 401)

        path = "/api/clipboard/peer/status"
        headers = server.clipboard_peer_authenticator.headers("GET", path, b"")
        response = self.client.get(path, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["success"])

    def test_app_update_requires_login_and_csrf(self):
        response = self.client.post("/api/app/update")
        self.assertEqual(response.status_code, 401)

        login = self.client.post("/api/auth/login", json={"pin": "123456"})
        self.assertEqual(login.status_code, 200)
        response = self.client.post("/api/app/update")
        self.assertEqual(response.status_code, 403)

    def test_automatic_updates_setting_requires_login_and_csrf_even_when_version_locked(self):
        path = "/api/app/automatic-updates"
        with (
            mock.patch.dict(server.os.environ, {"AUTOMATION_VERSION_BLOCK_REASON": "Local edits"}),
            mock.patch.object(server, "update_node_preferences") as save,
            mock.patch.object(server, "_set_automatic_update_status"),
            mock.patch.object(server, "get_app_update_payload", return_value={"automatic_publish_enabled": True}),
        ):
            self.assertEqual(self.client.post(path, json={"enabled": True}).status_code, 401)
            login = self.client.post("/api/auth/login", json={"pin": "123456"})
            self.assertEqual(self.client.post(path, json={"enabled": True}).status_code, 403)
            headers = {"X-CSRF-Token": login.get_json()["csrf_token"]}
            self.assertEqual(self.client.post(path, json={"enabled": "true"}, headers=headers).status_code, 400)
            save.assert_not_called()
            response = self.client.post(path, json={"enabled": True}, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.get_json()["app_update"]["automatic_publish_enabled"])
            save.assert_called_once_with({"automatic_updates": True})

    def test_paycom_bypass_requires_login_and_csrf_and_applies_to_dispatch(self):
        path = "/api/work/paycom-bypass"
        routine = {"task_type": "communications.slack_lunch", "queue_mode": "routine"}
        processing = {"task_type": "crm.processing"}
        with (
            mock.patch.object(server, "_app_update_activity_reason", return_value=""),
            mock.patch.object(server, "_automation_version_block_reason", return_value=""),
            mock.patch.object(server, "paycom_bypass_enabled", False),
            mock.patch.object(server, "update_node_preferences") as save,
            mock.patch.object(server, "load_work_state", return_value=server._new_work_state()) as work_state,
            mock.patch.object(server, "log_automation_event"),
        ):
            self.assertEqual(self.client.post(path, json={"enabled": True}).status_code, 401)
            login = self.client.post("/api/auth/login", json={"pin": "123456"})
            self.assertEqual(self.client.post(path, json={"enabled": True}).status_code, 403)
            headers = {"X-CSRF-Token": login.get_json()["csrf_token"]}
            self.assertEqual(self.client.post(path, json={"enabled": "true"}, headers=headers).status_code, 400)
            save.assert_not_called()

            self.assertIn("no confirmed active shift", server._automation_queue_shift_skip(routine))
            response = self.client.post(path, json={"enabled": True}, headers=headers)
            self.assertEqual(response.get_json(), {"success": True, "enabled": True})
            work_state.reset_mock()
            self.assertEqual(server._automation_queue_shift_skip(routine), "")
            self.assertEqual(server._automation_queue_shift_skip(processing), "")
            work_state.assert_not_called()

            save.side_effect = OSError("Disk unavailable")
            with self.assertLogs(server.logger, level="ERROR"):
                self.assertEqual(self.client.post(path, json={"enabled": False}, headers=headers).status_code, 500)
            self.assertEqual(server._automation_queue_shift_skip(processing), "")
            save.side_effect = None
            response = self.client.post(path, json={"enabled": False}, headers=headers)
            self.assertEqual(response.get_json(), {"success": True, "enabled": False})
            self.assertIn("no confirmed active shift", server._automation_queue_shift_skip(processing))

if __name__ == "__main__":
    unittest.main()
