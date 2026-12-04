from itertools import combinations
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import server
from salesforce_templates import STOCK_ISSUE_COMBINED_TEMPLATE_NAME, STOCK_ISSUE_COMBINED_TEMPLATE
from workers import crm_stock_issue_reachout as reachout


ORDER = "1234567"


def product(sizes, *, ordered=("S", "M", "L", "XL", "XXL"), color="Black"):
    return {"style": "5040", "description": "Performance Tee", "color": color,
            "available_sizes": list(ordered), "affected_sizes": list(sizes),
            "design_item_ids": ["design-item-101"], "total_quantity": 10}


def saved_swap(selection=1, size="XXL"):
    return {"selection": selection, "design": "PO 103",
            "stock": {"style": "5040", "description": "Performance Tee", "color": "Black",
                      "quantities": {size: 2}, "ordered_sizes": ["S", "M", "L", "XL", "XXL"]},
            "product": {"style": "5000", "description": "Cotton Tee", "color": "Navy",
                        "quantities": {size: 2}, "ordered_sizes": [size]}}


class StockIssueReachoutTests(unittest.TestCase):
    def setUp(self):
        self.sections = [
            {"kind": "extension", "days": 5, "products": [product(["XL"])]},
            {"kind": "color", "colors": ["Red"], "products": [product(["M"])]},
            {"kind": "size", "sizes": ["M"], "products": [product(["S"])]},
            {"kind": "item", "products": [{**product(["L"]), "replacement_product": "Royal Cotton Tee"}]},
            {"kind": "swap", "swaps": [saved_swap()]},
        ]
        self.store = Mock()
        single_bodies = {
            "extension": "<p>The [STOCK] needs a [DAYS]-business day(s) extension.</p>",
            "color": "<p>The <b>[STOCK]</b> is currently out of stock. We can offer [COLOR].</p>",
            "size": "<p>The [STOCK] is currently out of stock. We can offer [SIZE].</p>",
            "item": "<p>Please consider [PRODUCT] for [STOCK].</p>",
            "swap": "<p>We replaced [STOCK] with [PRODUCT].</p>",
        }
        bodies = {reachout.TEMPLATE_NAMES[key]: value for key, value in single_bodies.items()}
        self.store.get_template.side_effect = lambda name: {
            **(STOCK_ISSUE_COMBINED_TEMPLATE if name == STOCK_ISSUE_COMBINED_TEMPLATE_NAME
               else {"name": name, "subject": "Order #[ORDER-NUMBER]", "body_html": bodies[name]}),
            "revision": "test",
        }

    def test_all_twenty_six_combinations_use_one_template(self):
        count = 0
        for length in range(2, 6):
            for issues in combinations(self.sections, length):
                with self.subTest(kinds=[entry["kind"] for entry in issues]):
                    request = reachout.normalize_request({"issues": list(issues)})
                    draft = reachout.render_preview(ORDER, request, store=self.store)
                    self.store.get_template.assert_called_with(STOCK_ISSUE_COMBINED_TEMPLATE_NAME)
                    body = draft["body_html"]
                    sections = reachout._combined_sections(request["issues"], customer_facing=True)
                    self.assertEqual(sum(map(len, sections.values())), length)
                    self.assertEqual(body.count("<p>"), STOCK_ISSUE_COMBINED_TEMPLATE["body_html"].count("<p>")
                                     - 1 + len(sections) + length)
                    self.assertEqual(body.count("reply to this email or call us"), 1)
                    self.assertEqual(body.count("(800) 620-1233"), 1)
                    self.assertIn("We’re sorry for the inconvenience", body)
                    self.assertIn('alt="RushOrderTees"', body)
                    self.assertIn(ORDER, draft["subject"])
                    count += 1
        self.assertEqual(count, 26)

    def test_single_issue_keeps_its_template_and_business_day_grammar(self):
        for issue in self.sections:
            kind = issue["kind"]
            with self.subTest(kind=kind):
                request = reachout.normalize_request({"issues": [issue]})
                draft = reachout.render_preview(ORDER, request, store=self.store)
                self.assertEqual(draft["name"], reachout.TEMPLATE_NAMES[kind])
                self.assertNotIn("[STOCK]", draft["body_html"])
                if kind == "extension":
                    self.assertIn("an extension of 5 business days", draft["body_html"])
                    self.assertIn("in size x-large", draft["body_html"])

    def test_extension_names_exact_scope_and_only_uses_other_when_all_remaining_are_selected(self):
        for delayed, blocked, ordered, expected in (
            (["M"], ["S"], ["S", "M", "L"], "in size medium"),
            (["M", "L"], ["S"], ["S", "M", "L"], "in all other ordered sizes"),
            (["L"], ["S"], ["S", "L"], "in the remaining size, large"),
        ):
            with self.subTest(delayed=delayed, blocked=blocked, ordered=ordered):
                request = reachout.normalize_request({"issues": [
                    {"kind": "extension", "days": 1, "products": [product(delayed, ordered=ordered)]},
                    {"kind": "size", "sizes": ["XL"], "products": [product(blocked, ordered=ordered)]},
                ]})
                draft = reachout.render_preview(ORDER, request, store=self.store)
                self.assertIn(f"1 additional business day to fulfill this item {expected}.", draft["body_html"])
                self.assertNotIn("in in", draft["body_html"])

    def test_copy_update_keeps_existing_sales_note_text_for_retry(self):
        request = reachout.normalize_request({"issues": [self.sections[0], self.sections[2]]})
        note_sections = reachout._combined_sections(request["issues"])
        self.assertEqual(next(iter(note_sections.values())), [
            "This item is unavailable in size small. We can offer medium as an alternative size.",
            "We need 5 additional business days to fulfill this item in size x-large.",
        ])
        body = reachout.render_preview(ORDER, request, store=self.store)["body_html"]
        self.assertIn("We can offer medium in the same style and color.", body)
        self.assertIn("We’d like to ask for 5 additional business days", body)

    def test_combined_preview_uses_saved_copy_for_selected_issues_and_reply(self):
        request = reachout.normalize_request({"issues": [self.sections[0], self.sections[2]]})
        original = reachout.render_preview(ORDER, request, store=self.store)
        self.store.get_template.side_effect = None
        self.store.get_template.return_value = {
            **STOCK_ISSUE_COMBINED_TEMPLATE, "stock_reachout_copy": {
                "size": "This item is sold out [AFFECTED-SIZES]. We can offer [SUGGESTION].",
                "reply_mixed": "Would these options work for your schedule?\nWe can help with questions & concerns.",
                "reply_suggestions": "This wording only applies without an extension.",
            },
        }
        updated = reachout.render_preview(ORDER, request, store=self.store)
        self.assertIn("This item is sold out in size small. We can offer medium.", updated["body_html"])
        self.assertIn("schedule?<br>We can help with questions &amp; concerns.", updated["body_html"])
        self.assertNotIn("only applies without an extension", updated["body_html"])
        self.assertNotEqual(updated["preview_id"], original["preview_id"])

    def test_rejects_overlapping_size_aliases_and_allows_different_colors(self):
        issue = {"kind": "extension", "days": 1,
                 "products": [product(["2XL"], ordered=("S", "2XL"))]}
        with self.assertRaisesRegex(ValueError, "assigned to both"):
            reachout.normalize_request({"issues": [issue, self.sections[-1]]})
        issue["products"][0]["color"] = "White"
        reachout.normalize_request({"issues": [issue, self.sections[-1]]})

    def test_preview_fingerprint_changes_when_selection_or_template_changes(self):
        first = reachout.normalize_request({"issues": self.sections[:2]})
        second = reachout.normalize_request({"issues": [{**self.sections[0], "days": 6}, self.sections[1]]})
        original = reachout.render_preview(ORDER, first, store=self.store)
        updated = reachout.render_preview(ORDER, second, store=self.store)
        self.assertNotEqual(original["preview_id"], updated["preview_id"])
        self.assertNotEqual(original["preview_id"], reachout.render_preview("7654321", first, store=self.store)["preview_id"])

    def test_bridge_rejects_web_origins_and_requires_approval_before_enqueuing(self):
        root = "/api/extension/bridge/process-order/manual"
        headers = {"Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop"}
        client = server.app.test_client()
        data = {"order_id": ORDER, "issues": self.sections[:2]}
        with patch.object(reachout, "default_template_store", return_value=self.store), \
                patch.object(server, "APP_PIN_REQUIRED", True), \
                patch.object(server, "initialize_app_security"), \
                patch.object(server, "enqueue_automation",
                             return_value=(True, "Queued.", {"id": "task-id", "status": "queued"})) as enqueue:
            rejected = client.post(root + "/stock-issue", json={**data, "operation": "preview"},
                                   headers={"Origin": "https://example.com"})
            self.assertEqual(rejected.status_code, 403)
            preview = client.post(root + "/stock-issue", json={**data, "operation": "preview"}, headers=headers)
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(preview.headers["Cache-Control"], "no-store")
            self.assertIn("5 additional business days", preview.get_json()["body_html"])
            altered = {**data, "issues": [{**self.sections[0], "days": 7}, self.sections[1]]}
            blocked = client.post(root, json={
                **altered, "automation": reachout.AUTOMATION_KEY, "preview_id": preview.get_json()["preview_id"],
            }, headers=headers)
            self.assertEqual(blocked.status_code, 409)
            enqueue.assert_not_called()
            queued = client.post(root, json={
                **data, "automation": reachout.AUTOMATION_KEY, "preview_id": preview.get_json()["preview_id"],
            }, headers=headers)
            self.assertEqual(queued.status_code, 202)
            descriptor = enqueue.call_args.kwargs["execution_descriptor"]
            self.assertEqual(descriptor["arguments"]["request_data"]["issues"], reachout.normalize_request(data)["issues"])

    def test_bridge_queues_single_issue_without_preview_and_requires_it_for_multiple_issues(self):
        root = "/api/extension/bridge/process-order/manual"
        headers = {"Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop"}
        client = server.app.test_client()
        request = {"order_id": ORDER, "automation": reachout.AUTOMATION_KEY, "issues": self.sections[:1]}
        with patch.object(reachout, "default_template_store", return_value=self.store), \
                patch.object(server, "APP_PIN_REQUIRED", True), \
                patch.object(server, "initialize_app_security"), \
                patch.object(server, "enqueue_automation",
                             return_value=(True, "Queued.", {"id": "task-id", "status": "queued"})) as enqueue:
            no_preview = client.post(root + "/stock-issue", json={**request, "operation": "preview"}, headers=headers)
            self.assertEqual(no_preview.status_code, 409)
            combined = client.post(root, json={**request, "issues": self.sections[:2]}, headers=headers)
            self.assertEqual(combined.status_code, 409)
            enqueue.assert_not_called()
            self.assertEqual(client.post(root, json=request, headers=headers).status_code, 202)
            data = enqueue.call_args.kwargs["execution_descriptor"]["arguments"]["request_data"]
            self.assertRegex(data["preview_id"], "^[a-f0-9]{64}$")
            self.assertEqual(len(data["issues"]), 1)

    def test_retry_reuses_confirmation_and_changed_offer_can_send(self):
        request = reachout.normalize_request({"issues": self.sections[:2]})
        approved = reachout.render_preview(ORDER, request, store=self.store)
        driver = Mock()
        recipient = "customer@example.test"

        def finish(_driver, order_id, subject, to, _click, *, receipt_scope, stock_issue, **kwargs):
            path = reachout.confirmation._receipt_path(order_id, subject, to, receipt_scope)
            path.parent.mkdir(parents=True, exist_ok=True)
            result = {"order_id": order_id, "activity_verified": True}
            reachout.confirmation._write_receipt(path, {**result, "stock_issue_reachout": stock_issue})
            return result

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(reachout, "STATE_DIR", folder), \
                patch.object(reachout.confirmation, "STATE_DIR", folder), \
                patch.object(reachout, "default_template_store", return_value=self.store), \
                patch.object(reachout, "_prepare_email", side_effect=lambda _driver, _crm, _order, _to, preview: {
                    "subject": preview["subject"], "body": preview["body_html"],
                }) as prepare, \
                patch.object(reachout.confirmation, "send_and_confirm", side_effect=finish) as send:
            first = reachout._send_email(driver, "crm", ORDER, recipient, request, approved["preview_id"])
            second = reachout._send_email(driver, "crm", ORDER, recipient, request, approved["preview_id"])
            self.assertTrue(first["activity_verified"])
            self.assertTrue(second["skipped"])
            same_offer = reachout.normalize_request({"issues": [self.sections[0]]})
            same_preview = reachout.render_preview(ORDER, same_offer, store=self.store)
            with self.assertRaisesRegex(ValueError, "previous stock email already covers this update"):
                reachout._send_email(driver, "crm", ORDER, recipient, same_offer, same_preview["preview_id"])
            updated = reachout.normalize_request({"issues": [{**self.sections[0], "days": 6}]})
            updated_preview = reachout.render_preview(ORDER, updated, store=self.store)
            self.assertTrue(reachout._send_email(driver, "crm", ORDER, recipient, updated,
                                                updated_preview["preview_id"])["activity_verified"])
            self.assertEqual(prepare.call_count, 2)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(len(list((Path(folder) / "stock_issue_reachouts" / ORDER).glob("*.json"))), 2)


if __name__ == "__main__":
    unittest.main()
