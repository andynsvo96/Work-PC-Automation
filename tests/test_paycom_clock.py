import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

WORKERS_DIR = Path(__file__).resolve().parents[1] / "workers"
if str(WORKERS_DIR) not in sys.path:
    sys.path.insert(0, str(WORKERS_DIR))
import paycom_clock


class PaycomPunchConfirmationTests(unittest.TestCase):
    def test_click_requires_paycom_to_show_the_requested_punch(self):
        for last_punch in ("in", "out"):
            with self.subTest(last_punch=last_punch), ExitStack() as stack:
                driver = mock.Mock(current_url="https://example.test/timeclock")
                button = mock.Mock()
                for name, value in {
                    "kill_stale_chrome": None,
                    "build_chrome_driver": driver,
                    "safe_get_with_partial_load": None,
                    "find_paycom_login_fields": (None, None, None),
                    "submit_paycom_login": False,
                    "is_paycom_interactive_verification_page": False,
                    "is_paycom_login_page": False,
                    "detect_ip_block": None,
                    "find_punch_button": button,
                    "safe_take_screenshot": None,
                    "safe_driver_quit": None,
                }.items():
                    stack.enter_context(mock.patch.object(paycom_clock, name, return_value=value))
                stack.enter_context(mock.patch.object(paycom_clock, "detect_clock_state",
                                                      side_effect=[("in", ""), (last_punch, "")]))

                def wait_for_condition(condition):
                    result = condition(driver)
                    if not result:
                        raise paycom_clock.TimeoutException()
                    return result

                wait = mock.Mock()
                wait.until.side_effect = wait_for_condition
                confirmation_dialog = mock.Mock()
                confirmation_dialog.until.side_effect = paycom_clock.TimeoutException
                stack.enter_context(mock.patch.object(paycom_clock, "WebDriverWait",
                                                      side_effect=[wait, confirmation_dialog, wait]))
                ok, message, retry = paycom_clock._run_once("out", False, "fixture-profile", True)
                button.click.assert_called_once()
                self.assertEqual(ok, last_punch == "out", message)
                self.assertFalse(retry)
                if not ok:
                    self.assertIn("Paycom punch unconfirmed", message)
