import io
import os
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import server


class ServerLifecycleTests(unittest.TestCase):
    def test_openrgb_startup_uses_only_the_local_service_and_selected_profile(self):
        with TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            executable = folder / "OpenRGB" / "OpenRGB.exe"
            executable.parent.mkdir()
            executable.touch()
            profile_file = folder / "Lights Off.orp"
            profile_file.write_bytes(b"test profile")
            connection = mock.MagicMock()
            packet = server.struct.pack("<4sIIII", b"ORGB", 0, 0, 4, 2)
            connection.__enter__.return_value.makefile.return_value = io.BytesIO(packet)

            def check_command(args, **options):
                config_folder = Path(args[2])
                self.assertEqual(
                    args,
                    [str(executable), "--config", str(config_folder), "--nodetect", "--profile", "startup"],
                )
                self.assertEqual(list(config_folder.iterdir()), [config_folder / "startup.orp"])
                self.assertEqual((config_folder / "startup.orp").read_bytes(), b"test profile")
                self.assertTrue(options["check"])
                self.assertEqual(options["timeout"], 15)

            with (
                mock.patch.dict(os.environ, {"ProgramW6432": str(folder)}),
                mock.patch.object(server, "DEBUG_DIR", folder),
                mock.patch.object(server.subprocess, "CREATE_NO_WINDOW", 0, create=True),
                mock.patch.object(server.subprocess, "run", side_effect=check_command) as run,
                mock.patch.object(server.socket, "create_connection", side_effect=[OSError(), connection]) as connect,
                mock.patch.object(server.time, "sleep") as sleep,
            ):
                server._apply_openrgb_startup_profile(str(profile_file))

            self.assertEqual(connect.call_args_list, [mock.call(("127.0.0.1", 6742), timeout=1)] * 2)
            sleep.assert_called_once_with(2)
            run.assert_called_once()
            self.assertFalse(Path(run.call_args.args[0][2]).exists())

    def test_openrgb_startup_is_windows_only_and_opt_in(self):
        with mock.patch.object(server.threading, "Thread") as start:
            for system, profile in (("macos", "Stealth.orp"), ("windows", "")):
                with (
                    self.subTest(system=system),
                    mock.patch.object(server, "normalize_os_name", return_value=system),
                    mock.patch.object(server.config_module, "AUTOMATION_OPENRGB_STARTUP_PROFILE", profile, create=True),
                ):
                    server._start_openrgb_lighting()
            start.assert_not_called()

    def test_retired_supplier_setup_is_rejected_without_opening_a_browser(self):
        with server.app.test_request_context(json={'profile': 'ssactivewear'}), mock.patch.object(
            server, 'open_and_prefill_setup_profile'
        ) as webdriver_setup, mock.patch.object(server, 'open_native_setup_profile') as native:
            response, status = server.automation_chrome_profile_setup()
        self.assertEqual(status, 400)
        self.assertFalse(response.get_json()['success'])
        webdriver_setup.assert_not_called()
        native.assert_not_called()

    def test_retired_supplier_bridge_routes_are_not_registered(self):
        routes = {rule.rule for rule in server.app.url_map.iter_rules()}
        for action in ('connect', 'poll', 'result'):
            self.assertNotIn('/api/extension/bridge/ssactivewear/' + action, routes)
        self.assertIn('/api/extension/bridge/status', routes)
        self.assertIn('/crm/reorder', routes)

    def test_windows_paycom_setup_uses_native_chrome_for_device_verification(self):
        target = {
            "label": "Paycom",
            "profile_path": r"C:\Automation\chrome_profile",
            "url": "https://example.test/paycom",
        }
        result = types.SimpleNamespace(
            fields_filled=(),
        )
        with (
            server.app.test_request_context(json={"profile": "paycom"}),
            mock.patch.object(server, "_chrome_profile_setup_targets", return_value={"paycom": target}),
            mock.patch.object(server.os, "makedirs"),
            mock.patch.object(server, "normalize_os_name", return_value="windows"),
            mock.patch.object(server, "_resolve_chrome_executable", return_value="chrome.exe"),
            mock.patch.object(server, "open_native_setup_profile", return_value=result) as native,
            mock.patch.object(server, "open_and_prefill_setup_profile") as webdriver_setup,
        ):
            response = server.automation_chrome_profile_setup()

        payload = response.get_json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["fields_filled"], [])
        native.assert_called_once_with(
            "paycom",
            target["profile_path"],
            target["url"],
            "chrome.exe",
        )
        webdriver_setup.assert_not_called()

    def test_macos_paycom_setup_keeps_native_chrome_for_device_verification(self):
        target = {
            "label": "Paycom",
            "profile_path": "/tmp/paycom-profile",
            "url": "https://example.test/paycom",
        }
        result = types.SimpleNamespace(fields_filled=())
        with (
            server.app.test_request_context(json={"profile": "paycom"}),
            mock.patch.object(server, "_chrome_profile_setup_targets", return_value={"paycom": target}),
            mock.patch.object(server.os, "makedirs"),
            mock.patch.object(server, "normalize_os_name", return_value="macos"),
            mock.patch.object(server, "_resolve_chrome_executable", return_value="/Applications/Google Chrome"),
            mock.patch.object(server, "open_native_setup_profile", return_value=result) as native,
            mock.patch.object(server, "open_and_prefill_setup_profile") as webdriver_setup,
        ):
            response = server.automation_chrome_profile_setup()

        self.assertTrue(response.get_json()["success"])
        native.assert_called_once_with(
            "paycom",
            target["profile_path"],
            target["url"],
            "/Applications/Google Chrome",
        )
        webdriver_setup.assert_not_called()

    def test_windows_existing_server_termination_preserves_replacement_descendants(self):
        connection = types.SimpleNamespace(
            pid=123,
            status="LISTEN",
            laddr=types.SimpleNamespace(port=5123),
        )
        process = mock.Mock(pid=123)
        process.cmdline.return_value = ["pythonw.exe", "server.py"]
        process.cwd.return_value = server.SCRIPT_DIR
        fake_psutil = types.SimpleNamespace(
            CONN_LISTEN="LISTEN",
            net_connections=mock.Mock(side_effect=[[connection], []]),
            Process=mock.Mock(return_value=process),
            pid_exists=mock.Mock(return_value=False),
        )
        completed = types.SimpleNamespace(returncode=0, stdout="", stderr="")

        with (
            mock.patch.object(server.os, "name", "nt"),
            mock.patch.object(server.os, "getpid", return_value=999),
            mock.patch.object(server.subprocess, "run", return_value=completed) as run,
            mock.patch.dict(server.sys.modules, {"psutil": fake_psutil}),
        ):
            stopped = server.kill_existing_server(5123)

        self.assertTrue(stopped)
        run.assert_called_once_with(
            ["taskkill", "/F", "/PID", "123"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(server.subprocess, "CREATE_NO_WINDOW", 0),
        )

    def test_existing_server_failure_is_fail_closed(self):
        connection = types.SimpleNamespace(
            pid=123,
            status="LISTEN",
            laddr=types.SimpleNamespace(port=5123),
        )
        process = mock.Mock(pid=123)
        process.cmdline.return_value = ["pythonw.exe", "server.py"]
        process.cwd.return_value = server.SCRIPT_DIR
        fake_psutil = types.SimpleNamespace(
            CONN_LISTEN="LISTEN",
            net_connections=mock.Mock(return_value=[connection]),
            Process=mock.Mock(return_value=process),
            pid_exists=mock.Mock(return_value=True),
        )
        failed = types.SimpleNamespace(returncode=1, stdout="", stderr="access denied")

        with (
            mock.patch.object(server.os, "name", "nt"),
            mock.patch.object(server.os, "getpid", return_value=999),
            mock.patch.object(server.subprocess, "run", return_value=failed),
            mock.patch.dict(server.sys.modules, {"psutil": fake_psutil}),
        ):
            stopped = server.kill_existing_server(5123)

        self.assertFalse(stopped)

    def test_server_identity_rejects_same_filename_from_another_workspace(self):
        process = mock.Mock()
        process.cmdline.return_value = ["pythonw.exe", "server.py"]
        process.cwd.return_value = os.path.join(server.SCRIPT_DIR, "unrelated")

        self.assertFalse(server._process_runs_this_server(process))

    def test_macos_restart_uses_loaded_launch_agent(self):
        probe = types.SimpleNamespace(returncode=0)
        with (
            mock.patch.object(server.os, "name", "posix"),
            mock.patch.object(server.sys, "platform", "darwin"),
            mock.patch.object(server.os, "getuid", return_value=501, create=True),
            mock.patch.object(server.subprocess, "run", return_value=probe) as run,
            mock.patch.object(server.subprocess, "Popen") as popen,
        ):
            ok, message = server._restart_server_process()

        self.assertTrue(ok)
        self.assertIn("LaunchAgent", message)
        run.assert_called_once_with(
            ["launchctl", "print", "gui/501/com.workautomation.server"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(
            popen.call_args.args[0],
            ["launchctl", "kickstart", "-k", "gui/501/com.workautomation.server"],
        )

    def test_macos_orphan_cleanup_targets_only_matching_server_processes(self):
        matching = mock.Mock(pid=100, info={"cmdline": ["python", server.__file__]})
        unrelated = mock.Mock(pid=101, info={"cmdline": ["python", "/tmp/server.py"]})
        fake_psutil = types.SimpleNamespace(
            process_iter=mock.Mock(return_value=[matching, unrelated]),
            wait_procs=mock.Mock(return_value=([matching], [])),
        )
        with (
            mock.patch.object(server.sys, "platform", "darwin"),
            mock.patch.object(server.os, "getpid", return_value=999),
            mock.patch.dict(server.sys.modules, {"psutil": fake_psutil}),
        ):
            stopped = server._stop_orphan_mac_server_processes()

        self.assertEqual(stopped, 1)
        matching.terminate.assert_called_once_with()
        unrelated.terminate.assert_not_called()



if __name__ == "__main__":
    unittest.main()
