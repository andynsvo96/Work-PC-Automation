import unittest
from contextlib import ExitStack
from unittest import mock

import server


class ChromeExtensionBridgeTests(unittest.TestCase):
    ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"

    def setUp(self):
        self.previous_required = server.APP_PIN_REQUIRED
        server.APP_PIN_REQUIRED = True
        server.app.config.update(TESTING=True)
        self.client = server.app.test_client()

    def tearDown(self):
        server.APP_PIN_REQUIRED = self.previous_required

    def test_status_is_available_without_app_session_to_a_chrome_extension(self):
        response = self.client.get(
            "/api/extension/bridge/status",
            headers={"Origin": self.ORIGIN},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], self.ORIGIN)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.get_json()["protocol"], server.CHROME_EXTENSION_BRIDGE_PROTOCOL)

    def test_status_allows_a_loopback_extension_fetch_without_origin(self):
        response = self.client.get(
            "/api/extension/bridge/status",
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)

    def test_status_rejects_web_origins_and_non_loopback_clients(self):
        web_response = self.client.get(
            "/api/extension/bridge/status",
            headers={"Origin": "https://example.com"},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        remote_response = self.client.get(
            "/api/extension/bridge/status",
            headers={"Origin": self.ORIGIN},
            environ_overrides={"REMOTE_ADDR": "192.0.2.1"},
        )

        self.assertEqual(web_response.status_code, 403)
        self.assertEqual(remote_response.status_code, 403)

    def test_only_valid_chrome_extension_origins_are_accepted(self):
        valid = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
        self.assertTrue(server._is_chrome_extension_origin(valid))
        self.assertFalse(server._is_chrome_extension_origin("chrome-extension://not-an-extension-id"))
        self.assertFalse(server._is_chrome_extension_origin("https://example.com"))

    def test_shipping_cost_feedback_requests_bypass(self):
        self.assertTrue(
            server._crm_extension_order_shipping_cost_detected(
                [{"payload": {"report": [{"outcome": "auto_order_shipment_cost_exceeded"}]}}]
            )
        )
        self.assertFalse(server._crm_extension_order_shipping_cost_detected([{"payload": {"success": True}}]))

    def test_no_purchase_plan_decisions_use_automated_notes_classification(self):
        decisions = server._crm_extension_order_no_purchase_plan_decisions(
            [
                {
                    "order_id": "4917538",
                    "payload": {
                        "report": [
                            {
                                "order_id": "4917538",
                                "outcome": "auto_order_no_purchase_plan",
                                "auto_order_feedback": {
                                    "automated_notes": {
                                        "classification": "push_back",
                                        "note": "The following products are unable to be delivered on time",
                                    }
                                },
                            }
                        ]
                    },
                },
                {
                    "order_id": "4918203",
                    "payload": {
                        "report": [
                            {
                                "order_id": "4918203",
                                "outcome": "auto_order_no_purchase_plan",
                                "auto_order_feedback": {
                                    "automated_notes": {
                                        "classification": "stock_issue",
                                        "note": "The following products do not have available inventory",
                                    }
                                },
                            }
                        ]
                    },
                },
            ]
        )

        self.assertEqual(decisions["4917538"]["classification"], "push_back")
        self.assertEqual(decisions["4918203"]["classification"], "stock_issue")

    def test_no_purchase_plan_decisions_preserve_every_stock_tab(self):
        decisions = server._crm_extension_order_no_purchase_plan_decisions(
            [{
                "order_id": "4924912",
                "payload": {
                    "report": [
                        {
                            "order_id": "4924912",
                            "outcome": "auto_order_no_purchase_plan",
                            "stock_tab_index": 1,
                            "stock_tab_label": "PO 1001",
                            "auto_order_feedback": {"automated_notes": {
                                "classification": "push_back",
                                "note": "The following products are unable to be delivered on time",
                            }},
                        },
                        {
                            "order_id": "4924912",
                            "outcome": "auto_order_no_purchase_plan",
                            "stock_tab_index": 2,
                            "stock_tab_label": "PO 1002",
                            "auto_order_feedback": {"automated_notes": {
                                "classification": "stock_issue",
                                "note": "The following products do not have available inventory",
                            }},
                        },
                    ]
                },
            }]
        )

        decision = decisions["4924912"]
        self.assertEqual(decision["classification"], "stock_issue")
        self.assertEqual(len(decision["tab_decisions"]), 2)
        self.assertIn("PO 1001", decision["note"])
        self.assertIn("PO 1002", decision["note"])

    def test_auto_process_report_result_uses_its_own_quick_report_row(self):
        result = server._crm_extension_order_report_result(
            ["4918203"],
            False,
            "Stock issue: order(s) 4918203 have no available inventory.",
            server.time.monotonic(),
        )

        self.assertEqual(result["key"], "auto_process")
        self.assertEqual(result["order_count"], 1)
        self.assertEqual(result["error_count"], 1)
        self.assertEqual(server._crm_processing_step_label("auto_process"), "Auto-Process")

    def test_auto_process_marks_no_change_steps_as_not_needed(self):
        self.assertTrue(
            server._crm_extension_order_step_not_needed(
                "address_validator",
                "Skipped because the order already showed a valid shipping address before opening edit.",
                {
                    "report": [
                        {
                            "success": True,
                            "outcome": "already_valid_skipped",
                            "resolution": "already_valid",
                        }
                    ]
                },
            )
        )
        self.assertTrue(
            server._crm_extension_order_step_not_needed(
                "product_separator",
                "Product Separator skipped order 4917538: no mixed product tabs detected.",
                {"resolution": "skipped_no_split_needed"},
            )
        )
        self.assertFalse(
            server._crm_extension_order_step_not_needed(
                "address_validator",
                "Address validation completed.",
                {"report": [{"success": True, "outcome": "validated", "resolution": "validated"}]},
            )
        )

    def test_auto_process_queue_message_uses_exact_order_goods_failure(self):
        detail = server._crm_extension_order_order_goods_failure_detail(
            [
                {
                    "success": False,
                    "message": "Order Goods needs attention.",
                    "payload": {
                        "report": [
                            {
                                "success": False,
                                "outcome": "stock_unlock_not_confirmed",
                                "message": "Stock Auto Ordering Unlocked was not confirmed: CRM still shows 'Locked for Auto Ordering'.",
                            }
                        ]
                    },
                }
            ]
        )

        self.assertIn("Stock Auto Ordering Unlocked was not confirmed", detail)

    def test_order_controls_do_not_require_pairing_and_validate_order_id(self):
        previous_required = server.APP_PIN_REQUIRED
        server.APP_PIN_REQUIRED = False
        try:
            status = self.client.get(
                "/api/extension/bridge/process-order/status",
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(status.status_code, 200)

            invalid_order = self.client.post(
                "/api/extension/bridge/process-order",
                json={"order_id": "not-an-order"},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(invalid_order.status_code, 409)
            self.assertFalse(invalid_order.get_json()["success"])
        finally:
            server.APP_PIN_REQUIRED = previous_required

    def test_order_controls_support_chrome_service_worker_requests_without_origin(self):
        previous_required = server.APP_PIN_REQUIRED
        server.APP_PIN_REQUIRED = False
        try:
            response = self.client.post(
                "/api/extension/bridge/process-order",
                json={"order_id": "not-an-order"},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(response.status_code, 409)
            self.assertFalse(response.get_json()["success"])
        finally:
            server.APP_PIN_REQUIRED = previous_required

    def test_manual_order_control_queues_only_the_selected_single_order_automation(self):
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Product Separator queued.", {"id": "task-1", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "4917538", "automation": "product_separator"},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.product_separator")
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"]["order_id"], "4917538")
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"]["list_mode"], "all")

    def test_stock_swap_queues_one_order_and_restores_the_same_retry_runner(self):
        with mock.patch("server.enqueue_automation", return_value=(True, "Stock Swap queued.", {"id": "stock-swap"})) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "1234567", "automation": "stock_swap"},
                headers={"Origin": self.ORIGIN}, environ_overrides={"REMOTE_ADDR": "127.0.0.1"})
        self.assertEqual(response.status_code, 202)
        saved = enqueue.call_args.kwargs
        self.assertEqual(saved["task_type"], "crm.stock_swap")
        self.assertEqual(saved["task_arguments"], {"order_id": "1234567", "dry_run": False})
        self.assertEqual(saved["execution_descriptor"]["arguments"]["automation_key"], "stock_swap")
        with mock.patch("server.run_crm_extension_manual_order_run_queued", return_value=(True, "Done")) as execute:
            # Restore again so the new callable captures the patched runner.
            runner, status = server._restore_automation_queue_callables(saved)
            self.assertEqual(runner(), (True, "Done"))
        execute.assert_called_once_with(order_id="1234567", automation_key="stock_swap", reason="", request_data={})
        self.assertEqual(status, server.get_crm_extension_order_status_payload)
        self.assertIn("crm.stock_swap", server._RETRYABLE_SINGLE_ORDER_TASK_TYPES)

    def test_stock_swap_runner_holds_and_releases_the_existing_crm_lock(self):
        with mock.patch("server.crm_lock") as lock, mock.patch("server._run_script") as worker:
            lock.acquire.return_value = True
            worker.return_value = (True, "Done", {})
            self.assertEqual(server.run_crm_stock_swap_queued("1234567"), (True, "Done", {}))
        lock.acquire.assert_called_once_with(blocking=False)
        lock.release.assert_called_once()
        worker.assert_called_once_with(server.CRM_STOCK_SWAP_SCRIPT, ["--order-id", "1234567", "--real"],
                                       "Stock Swap", timeout=900, require_result=True)
        self.assertIn("crm_stock_swap.py", server.CRM_VISIBLE_FLAG_WORKER_FILENAMES)
        with mock.patch("server.crm_lock") as lock, mock.patch("server._run_script") as worker:
            lock.acquire.return_value = True
            worker.side_effect = RuntimeError("worker failed")
            with self.assertRaises(RuntimeError):
                server.run_crm_stock_swap_queued("1234567")
            lock.release.assert_called_once()

    def test_manual_shipping_bypasser_explicitly_allows_low_sanmar_stock_buffer(self):
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Shipping Bypasser queued.", {"id": "task-shipping", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "4917538", "automation": "shipping_bypasser"},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.shipping_bypasser")
        self.assertTrue(enqueue.call_args.kwargs["task_arguments"]["allow_low_stock_buffer"])

    def test_shipping_bypasser_worker_only_gets_override_when_requested(self):
        with mock.patch(
            "server._run_script",
            return_value=(True, "Shipping Bypasser completed.", {"success": True}),
        ) as run_script:
            server._execute_crm_shipping_bypasser_worker(order_id="4917538")
            standard_args = run_script.call_args.args[1]
            server._execute_crm_shipping_bypasser_worker(
                order_id="4917538",
                allow_low_stock_buffer=True,
            )
            manual_args = run_script.call_args.args[1]

        self.assertNotIn("--allow-low-stock-buffer", standard_args)
        self.assertIn("--allow-low-stock-buffer", manual_args)
        self.assertNotIn("--allow-nj-only-pickup", manual_args)

    def test_nj_only_pickup_requires_explicit_option_and_order_or_list(self):
        list_url = "https://crm.example/report"
        with mock.patch("server._run_script", return_value=(True, "Completed", {"success": True})) as run_script:
            server._execute_crm_shipping_bypasser_worker(order_id="4917538", allow_nj_only_pickup=True)
            single_args = run_script.call_args.args[1]
            server._execute_crm_shipping_bypasser_worker(allow_nj_only_pickup=True)
            default_batch_args = run_script.call_args.args[1]
            server._execute_crm_shipping_bypasser_worker(list_url=list_url)
            report_args = run_script.call_args.args[1]
            server._execute_crm_shipping_bypasser_worker(list_url=list_url, allow_nj_only_pickup=True, allow_low_stock_buffer=True)
            custom_batch_args = run_script.call_args.args[1]
        self.assertIn("--allow-nj-only-pickup", single_args)
        self.assertNotIn("--allow-low-stock-buffer", single_args)
        self.assertNotIn("--allow-nj-only-pickup", default_batch_args)
        self.assertNotIn("--allow-nj-only-pickup", report_args)
        self.assertIn("--allow-nj-only-pickup", custom_batch_args)
        self.assertNotIn("--allow-low-stock-buffer", custom_batch_args)

    def test_standalone_single_order_and_retry_allow_nj_pickup_without_lowering_stock_buffer(self):
        for order_id in ("4917538", None):
            with self.subTest(order_id=order_id), ExitStack() as stack:
                for name in ("log_automation_event", "_audit_result", "_notify_shipping_bypasser_problem_orders", "_finish_crm_shipping_bypasser_runtime"):
                    stack.enter_context(mock.patch.object(server, name))
                stack.enter_context(mock.patch.object(server, "_persist_crm_shipping_bypasser_run_result", return_value={}))
                execute = stack.enter_context(mock.patch.object(server, "_execute_crm_shipping_bypasser_worker", return_value=(True, "Completed", {"success": True})))
                server._crm_shipping_bypasser_run_thread(order_id=order_id)
                self.assertEqual(execute.call_args.kwargs["allow_nj_only_pickup"], bool(order_id))
                self.assertFalse(execute.call_args.kwargs["allow_low_stock_buffer"])

    def test_manual_order_control_rejects_unknown_automation(self):
        response = self.client.post(
            "/api/extension/bridge/process-order/manual",
            json={"order_id": "4917538", "automation": "not-real"},
            headers={"Origin": self.ORIGIN},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.get_json()["success"])

    def test_order_action_requires_a_reason_before_queueing(self):
        with mock.patch("server.enqueue_automation") as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "4917538", "automation": "copyright_cancel", "reason": ""},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.get_json()["success"])
        self.assertIn("requires a reason", response.get_json()["message"])
        enqueue.assert_not_called()

    def test_content_violation_manual_action_requires_a_reason_before_queueing(self):
        with mock.patch("server.enqueue_automation") as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "4917538", "automation": "content_violation_cancel", "reason": ""},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.get_json()["success"])
        self.assertIn("requires a reason", response.get_json()["message"])
        enqueue.assert_not_called()

    def test_unresponsive_cancel_queues_current_order_without_reason(self):
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "CANCEL - Unresponsive queued.", {"id": "task-u", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "4917538", "automation": "unresponsive_cancel"},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"], {
            "order_id": "4917538", "process": "unresponsive_cancel", "reason": "",
        })

    def test_content_violation_manual_action_queues_with_its_reason(self):
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Content Violation - Cancel queued.", {"id": "task-3", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={
                    "order_id": "4917538",
                    "automation": "content_violation_cancel",
                    "reason": "Policy violation details",
                },
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"], {
            "order_id": "4917538",
            "process": "content_violation_cancel",
            "reason": "Policy violation details",
        })

    def test_order_action_queues_one_order_with_its_reason(self):
        designs = {
            "order_id": "4917538",
            "all_designs": [{"tab_number": 1, "design_id": "101", "design_name": "Team Logo",
                             "quantity": 1, "subtotal": "20.00"}],
            "selected_design_ids": ["101"],
        }
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Copyright - Cancel queued.", {"id": "task-2", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={
                    "order_id": "4917538",
                    "automation": "copyright_cancel",
                    "reason": "Trademarked logo",
                    "designs": designs,
                },
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.order_action")
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"], {
            "order_id": "4917538",
            "process": "copyright_cancel",
            "reason": "Trademarked logo",
            "designs": designs,
        })

    def test_copyright_cancel_rejects_missing_scan_and_scan_for_another_order(self):
        for designs in (None, {"order_id": "5451301", "all_designs": [
                {"tab_number": 1, "design_id": "101", "design_name": "Logo", "quantity": 1, "subtotal": "20.00"}],
                "selected_design_ids": ["101"]}):
            with self.subTest(designs=designs), mock.patch("server.enqueue_automation") as enqueue:
                response = self.client.post(
                    "/api/extension/bridge/process-order/manual",
                    json={"order_id": "4917538", "automation": "copyright_cancel", "reason": "Trademark", "designs": designs},
                    headers={"Origin": self.ORIGIN}, environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
                )
                self.assertEqual(response.status_code, 409)
                enqueue.assert_not_called()

    def test_copyright_reachout_validates_a_list_and_keeps_the_submitted_wording(self):
        url = "/api/extension/bridge/process-order/manual"
        request = {"order_id": "4917538", "automation": "copyright_reachout"}
        with mock.patch("server.enqueue_automation", return_value=(True, "Queued", {})) as enqueue:
            invalid = self.client.post(url, json={**request, "reason": "Disney,, WWE"}, headers={"Origin": self.ORIGIN})
            self.assertEqual(invalid.status_code, 409, invalid.get_json())
            enqueue.assert_not_called()
            valid = self.client.post(url, json={**request, "reason": "Disney,  WWE"}, headers={"Origin": self.ORIGIN})
            self.assertEqual(valid.status_code, 202, valid.get_json())
            self.assertEqual(enqueue.call_args.kwargs["execution_descriptor"]["arguments"]["reason"], "Disney,  WWE")

    def test_copyright_design_endpoint_uses_same_local_extension_and_selection_checks(self):
        endpoint = "/api/extension/bridge/process-order/manual/copyright-designs"
        designs = {"order_id": "4917538", "all_designs": [
            {"tab_number": 1, "design_id": "101", "design_name": "Logo", "quantity": 1, "subtotal": "20.00"}],
            "selected_design_ids": ["101"]}
        with mock.patch("server.enqueue_automation", return_value=(True, "Queued", {})) as enqueue:
            response = self.client.post(endpoint, json={"order_id": "4917538", "automation": "copyright_cancel",
                "reason": "Trademark", "designs": designs}, headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"})
            self.assertEqual(response.status_code, 202, response.get_json())
            self.assertEqual(enqueue.call_args.kwargs["task_arguments"]["designs"], designs)
        for address, origin, automation, scan in (
                ("203.0.113.1", self.ORIGIN, "copyright_cancel", designs),
                ("127.0.0.1", "https://example.test", "copyright_cancel", designs),
                ("127.0.0.1", self.ORIGIN, "copyright_cancel", None),
                ("127.0.0.1", self.ORIGIN, "content_violation_cancel", designs)):
            with self.subTest(address=address, origin=origin, automation=automation), mock.patch("server.enqueue_automation") as enqueue:
                response = self.client.post(endpoint, json={"order_id": "4917538", "automation": automation,
                    "reason": "Trademark", "designs": scan}, headers={"Origin": origin},
                    environ_overrides={"REMOTE_ADDR": address})
                self.assertIn(response.status_code, (403, 409))
                enqueue.assert_not_called()

    def test_embroidery_print_method_endpoint_retains_the_choice_and_rejects_invalid_requests(self):
        endpoint = "/api/extension/bridge/process-order/manual/embroidery-print-method"
        designs = [{"tab_number": 2, "design_name": "Logo", "print_areas": ["Back"]}]
        request = {"order_id": "4917538", "automation": "complicated_emb_feedback",
                   "designs": designs, "print_method": "screen_printing"}
        with mock.patch("server.enqueue_automation", return_value=(True, "Queued", {})) as enqueue:
            response = self.client.post(endpoint, json=request, headers={"Origin": self.ORIGIN},
                                        environ_overrides={"REMOTE_ADDR": "127.0.0.1"})
            self.assertEqual(response.status_code, 202, response.get_json())
            queued = enqueue.call_args.kwargs
            self.assertEqual(queued["task_arguments"]["print_method"], "screen_printing")
            self.assertEqual(queued["execution_descriptor"]["arguments"]["request_data"],
                             {"designs": designs, "print_method": "screen_printing"})
        for address, origin, change, expected in (
                ("203.0.113.1", self.ORIGIN, {}, 403),
                ("127.0.0.1", "https://example.test", {}, 403),
                ("127.0.0.1", self.ORIGIN, {"print_method": ["hd_digital", "screen_printing"]}, 409),
                ("127.0.0.1", self.ORIGIN, {"print_method": None}, 409),
                ("127.0.0.1", self.ORIGIN, {"automation": "stock_swap"}, 409)):
            with self.subTest(change=change, origin=origin, address=address), mock.patch("server.enqueue_automation") as enqueue:
                response = self.client.post(endpoint, json={**request, **change}, headers={"Origin": origin},
                                            environ_overrides={"REMOTE_ADDR": address})
                self.assertEqual(response.status_code, expected, response.get_json())
                enqueue.assert_not_called()

    def test_auto_splitter_is_available_as_a_single_order_manual_action(self):
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Auto Splitter queued.", {"id": "task-3", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "4917538", "automation": "auto_splitter"},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.auto_splitter")
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"]["order_target"], "4917538")
        self.assertFalse(enqueue.call_args.kwargs["task_arguments"]["dry_run"])

    def test_auto_consolidate_queues_one_order_and_scopes_draft_to_its_task(self):
        endpoint = "/api/extension/bridge/process-order"
        local = {"headers": {"Origin": self.ORIGIN}, "environ_overrides": {"REMOTE_ADDR": "127.0.0.1"}}
        with mock.patch("server.enqueue_automation", return_value=(True, "Draft queued.", {"id": "draft-3"})) as enqueue:
            response = self.client.post(f"{endpoint}/manual",
                                        json={"order_id": "4917538", "automation": "auto_consolidate"}, **local)
        self.assertEqual(response.status_code, 202)
        queued = enqueue.call_args.kwargs
        self.assertEqual(queued["task_type"], "crm.auto_consolidate")
        self.assertEqual(queued["task_arguments"], {"order_id": "4917538"})
        draft = [{"design_number": "1", "name_suggestion": "Fixture Name"}]
        task = {"id": "draft-3", "status": "completed", "success": True, **queued}
        task["worker_result_payload"] = {"order_id": "4917538", "report": draft}
        task["result_context"] = server._automation_queue_result_context(task, True, "Ready for review.")
        self.assertEqual(task["result_context"]["consolidation_draft"], draft)
        with mock.patch("server.automation_queue_tasks", [task]):
            for query, expected in [
                ("order_id=4917538", None),
                ("order_id=4917538&task_id=wrong", None),
                ("order_id=4917539&task_id=draft-3", None),
                ("order_id=4917538&task_id=draft-3", draft),
            ]:
                with self.subTest(query=query):
                    response = self.client.get(f"{endpoint}/status?{query}", **local)
                    self.assertEqual(response.get_json()["runtime"].get("consolidationDraft"), expected)

    def test_stock_issue_extension_queues_structured_single_order_request(self):
        products = [
            {
                "tab_number": 1,
                "design_item_id": "design-item-8206660",
                "style": "DM130",
                "description": "District Perfect Tri Tee",
                "color": "Red",
                "total_quantity": 4,
            }
        ]
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Stock Extension queued.", {"id": "stock-1", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={
                    "order_id": "5043020",
                    "automation": "stock_issue_extension",
                    "days": 5,
                    "products": products,
                },
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.stock_issue_extension")
        arguments = enqueue.call_args.kwargs["task_arguments"]
        self.assertEqual(arguments["order_id"], "5043020")
        self.assertEqual(arguments["days"], 5)
        self.assertEqual(arguments["products"][0]["style"], "DM130")
        self.assertEqual(arguments["products"][0]["color"], "Red")
        self.assertFalse(arguments["dry_run"])

    def test_stock_issue_extension_rejects_invalid_days_and_empty_products(self):
        invalid_payloads = [
            {"days": 0, "products": [{"style": "DM130", "description": "Tee", "color": "Red"}]},
            {"days": -2, "products": [{"style": "DM130", "description": "Tee", "color": "Red"}]},
            {"days": 1.5, "products": [{"style": "DM130", "description": "Tee", "color": "Red"}]},
            {"days": 5, "products": []},
            {"days": 5, "products": [{
                "style": "DM130", "description": "Tee", "color": "Red",
                "available_sizes": ["M", "XL"], "affected_sizes": [],
            }]},
            {"days": 5, "products": [{
                "style": "DM130", "description": "Tee", "color": "Red",
                "available_sizes": ["M", "XL"], "affected_sizes": ["L"],
            }]},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload), mock.patch("server.enqueue_automation") as enqueue:
                response = self.client.post(
                    "/api/extension/bridge/process-order/manual",
                    json={"order_id": "5043020", "automation": "stock_issue_extension", **payload},
                    headers={"Origin": self.ORIGIN},
                    environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
                )

                self.assertEqual(response.status_code, 409)
                self.assertFalse(response.get_json()["success"])
                enqueue.assert_not_called()

    def test_stock_issue_extension_preserves_each_products_selected_sizes_in_queue(self):
        products = [
            {
                "style": "DM130", "description": "T-Shirts", "color": "Red",
                "available_sizes": ["S", "M", "XL"], "affected_sizes": ["XL"],
            },
            {
                "style": "DM130", "description": "T-Shirts", "color": "Black",
                "available_sizes": ["S", "M", "L"], "affected_sizes": ["S", "M", "L"],
            },
        ]
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Stock Extension queued.", {"id": "stock-1", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "5043020", "automation": "stock_issue_extension", "days": 5, "products": products},
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        arguments = enqueue.call_args.kwargs["task_arguments"]
        self.assertEqual(arguments["products"][0]["affected_sizes"], ["XL"])
        self.assertEqual(arguments["products"][1]["affected_sizes"], ["S", "M", "L"])
        self.assertEqual(arguments["products"][0]["available_sizes"], ["S", "M", "XL"])

    def test_sleeve_prints_queues_per_tab_sleeve_requests_and_custom_prices(self):
        sleeves = [
            {"tab_number": 1, "quantity": 5, "left": "ink", "right": ""},
            {"tab_number": 2, "quantity": 20, "left": "ink", "right": "embroidery",
             "side_left": "ink", "side_right": "embroidery"},
        ]
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Sleeve Prints queued.", {"id": "sleeve-1", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={
                    "order_id": "5043020",
                    "automation": "sleeve_prints",
                    "sleeves": sleeves,
                    "ink_price": "5",
                    "embroidery_price": "15",
                },
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.sleeve_prints")
        arguments = enqueue.call_args.kwargs["task_arguments"]
        self.assertEqual(arguments["order_id"], "5043020")
        self.assertEqual(arguments["sleeves"], [
            {"side_left": "", "side_right": "", **selection} for selection in sleeves
        ])
        self.assertEqual(arguments["ink_price"], "5.00")
        self.assertEqual(arguments["embroidery_price"], "15.00")
        self.assertFalse(arguments["dry_run"])

    def test_reverse_prints_queues_shared_custom_price(self):
        with mock.patch("server.enqueue_automation", return_value=(True, "Queued", {"id": "reverse-1", "status": "queued"})) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={"order_id": "5043020", "automation": "sleeve_prints", "reverse_price": "4.25",
                      "sleeves": [{"tab_number": 1, "quantity": 8, "reverse": "ink"},
                                  {"tab_number": 2, "quantity": 2, "reverse": "ink"}]},
                headers={"Origin": self.ORIGIN}, environ_overrides={"REMOTE_ADDR": "127.0.0.1"})
        self.assertEqual(response.status_code, 202)
        arguments = enqueue.call_args.kwargs["task_arguments"]
        self.assertEqual(arguments["reverse_price"], "4.25")
        self.assertEqual([x["reverse"] for x in arguments["sleeves"]], ["ink", "ink"])

    def test_sleeve_prints_rejects_invalid_or_empty_sleeve_requests(self):
        invalid_payloads = [
            {"sleeves": []},
            {"sleeves": [{"tab_number": 1, "quantity": 1, "left": "", "right": ""}]},
            {"sleeves": [{"tab_number": 1, "quantity": 1, "left": "screenprint", "right": ""}]},
            {"sleeves": [{"tab_number": 1, "quantity": 1, "left": "ink", "right": ""}], "embroidery_price": "15"},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload), mock.patch("server.enqueue_automation") as enqueue:
                response = self.client.post(
                    "/api/extension/bridge/process-order/manual",
                    json={"order_id": "5043020", "automation": "sleeve_prints", **payload},
                    headers={"Origin": self.ORIGIN},
                    environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
                )

            self.assertEqual(response.status_code, 409)
            self.assertFalse(response.get_json()["success"])
            enqueue.assert_not_called()

    def test_stock_issue_color_queues_normalized_colors_and_products(self):
        products = [{
            "tab_number": 1,
            "design_item_id": "design-item-8206660",
            "style": "DM130",
            "description": "District Perfect Tri Tee",
            "color": "Red",
            "total_quantity": 4,
        }]
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Suggest Different Color queued.", {"id": "stock-color-1", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={
                    "order_id": "5043020",
                    "automation": "stock_issue_color",
                    "colors": [" Navy ", "Black", "navy"],
                    "products": products,
                },
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.stock_issue_color")
        arguments = enqueue.call_args.kwargs["task_arguments"]
        self.assertEqual(arguments["order_id"], "5043020")
        self.assertEqual(arguments["colors"], ["Navy", "Black"])
        self.assertEqual(arguments["products"][0]["style"], "DM130")
        self.assertFalse(arguments["dry_run"])

    def test_stock_issue_color_rejects_empty_or_unsafe_colors(self):
        product = [{"style": "DM130", "description": "Tee", "color": "Red"}]
        invalid_colors = [[], [""], ["Navy", ""], ["<b>Black</b>"]]
        for colors in invalid_colors:
            with self.subTest(colors=colors), mock.patch("server.enqueue_automation") as enqueue:
                response = self.client.post(
                    "/api/extension/bridge/process-order/manual",
                    json={
                        "order_id": "5043020",
                        "automation": "stock_issue_color",
                        "colors": colors,
                        "products": product,
                    },
                    headers={"Origin": self.ORIGIN},
                    environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
                )

                self.assertEqual(response.status_code, 409)
                self.assertFalse(response.get_json()["success"])
                enqueue.assert_not_called()

    def test_stock_issue_size_queues_normalized_sizes_and_products(self):
        products = [{
            "style": "DM130", "description": "District Perfect Tri Tee", "color": "Red",
            "available_sizes": ["Small", "Medium"], "affected_sizes": ["Small"],
        }]
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Suggest Different Size queued.", {"id": "stock-size-1", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={
                    "order_id": "5043020",
                    "automation": "stock_issue_size",
                    "sizes": [" Small ", "Medium", "small"],
                    "products": products,
                },
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_type"], "crm.stock_issue_size")
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"]["sizes"], ["Small", "Medium"])

    def test_stock_issue_size_accepts_one_suggested_size(self):
        products = [{
            "style": "DM130", "description": "District Perfect Tri Tee", "color": "Red",
            "available_sizes": ["Small", "Medium"], "affected_sizes": ["Small"],
        }]
        with mock.patch(
            "server.enqueue_automation",
            return_value=(True, "Suggest Different Size queued.", {"id": "stock-size-2", "status": "queued"}),
        ) as enqueue:
            response = self.client.post(
                "/api/extension/bridge/process-order/manual",
                json={
                    "order_id": "5043020",
                    "automation": "stock_issue_size",
                    "sizes": ["Medium"],
                    "products": products,
                },
                headers={"Origin": self.ORIGIN},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.get_json()["success"])
        self.assertEqual(enqueue.call_args.kwargs["task_arguments"]["sizes"], ["Medium"])


if __name__ == "__main__":
    unittest.main()
