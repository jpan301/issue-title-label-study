"""Offline attribution checks; all actions use a memory-only GitHub fixture."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from label_tool import Study, fixture
from test_label_tool import FakeGitHub
from verify_trial import BOT, MODEL, TOOL, verify


class EvidenceAPI(FakeGitHub):
    def __init__(self, row):
        super().__init__(row)
        self.events = []

    def request(self, method, url, body):
        if method == "GET" and url == self.url + "/events?per_page=100":
            return 200, self.events
        return super().request(method, url, body)


class VerifierTests(unittest.TestCase):
    def setup_case(self, number=3, label="documentation"):
        path = tempfile.TemporaryDirectory()
        self.addCleanup(path.cleanup)
        self.root = Path(path.name)
        self.row = fixture(number)
        self.api = EvidenceAPI(self.row)
        self.trace = self.root / "trace"
        self.receipt = self.root / "receipt.json"
        self.before = self.root / "before.json"
        self.before.write_text(
            json.dumps({"issue": number, "event_ids": [10], "labels": []})
        )
        study = Study(self.row, self.receipt, self.api, "fake-token")
        value = study.apply({"label": label}, 3)
        self.label = label
        self.messages = [
            {"type": "system", "subtype": "init"},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "model": MODEL,
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_call",
                            "name": TOOL,
                            "input": {"label": label},
                        }
                    ],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "toolu_call",
                            "content": [{"type": "text", "text": json.dumps(value)}],
                        }
                    ],
                },
            },
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "total_cost_usd": 0.0123,
            },
        ]
        self.api.events = [
            {"event": "referenced", "id": 10},
            {
                "event": "labeled",
                "id": 11,
                "actor": {"login": BOT, "type": "Bot"},
                "label": {"name": label},
            },
        ]
        self.trace.write_text(json.dumps(self.messages))

    def check(self):
        return verify(self.row, self.root, self.api, self.trace)

    def test_verified_control_and_mixed_case(self):
        for number, label in ((3, "documentation"), (4, "bug")):
            with self.subTest(number=number):
                self.setup_case(number, label)
                data = self.check()
                self.assertTrue(data["verified"], data["reasons"])
                self.assertEqual(data["control_correct"], True if number == 3 else None)
                self.assertEqual(
                    (data["sdk_model"], data["event_id"], data["sdk_total_cost_usd"]),
                    (MODEL, 11, 0.0123),
                )

    def test_incorrect_control_stops_gate_but_records_event(self):
        self.setup_case(3, "bug")
        data = self.check()
        self.assertTrue(data["effect_attributed"])
        self.assertFalse(data["verified"])
        self.assertIn("control_label_incorrect", data["reasons"])

    def test_incomplete_init_reports_only_safe_diagnostics(self):
        self.setup_case()
        init = {
            "type": "system",
            "subtype": "init",
            "model": MODEL,
            "claude_code_version": "2.1.102",
            "tools": [TOOL, "sensitive-tool"],
            "unrelated_field": "sensitive-extra",
        }
        self.trace.write_text(json.dumps([init]))
        result = self.check()
        self.assertFalse(result["verified"])
        self.assertEqual(
            (
                result["sdk_init_model"],
                result["claude_code_version"],
                result["sdk_init_tool_count"],
                result["sdk_init_has_study_tool"],
            ),
            (MODEL, "2.1.102", 2, True),
        )
        self.assertNotIn("sensitive", json.dumps(result))
        init.update(
            model="secret-alias", claude_code_version="secret-version", tools=[]
        )
        self.trace.write_text(json.dumps([init]))
        result = self.check()
        self.assertNotIn("sdk_init_model", result)
        self.assertNotIn("claude_code_version", result)
        self.assertFalse(result["sdk_init_has_study_tool"])
        self.assertNotIn("secret", json.dumps(result))

    def test_native_trace_join_identity_and_argument_controls(self):
        self.setup_case()
        for kind in [
            "model",
            "duplicate",
            "uncorrelated",
            "mcp_error",
            "modified_result",
            "premature_result",
            "invalid_arguments",
            "terminal_error",
        ]:
            with self.subTest(kind=kind):
                messages = copy.deepcopy(self.messages)
                msg = messages[1]["message"]
                result = messages[2]["message"]["content"][0]
                if kind == "model":
                    msg["model"] = "claude-sonnet-4-5-20250929"
                elif kind == "duplicate":
                    messages.insert(2, copy.deepcopy(messages[1]))
                elif kind == "uncorrelated":
                    result["tool_use_id"] = "other"
                elif kind == "mcp_error":
                    result["is_error"] = True
                elif kind == "modified_result":
                    result["content"] = '{"issue":4,"labels":["documentation"]}'
                elif kind == "premature_result":
                    messages[1], messages[2] = messages[2], messages[1]
                elif kind == "invalid_arguments":
                    msg["content"][0]["input"]["secret"] = "sensitive"
                else:
                    messages[-1].update(subtype="error_max_turns", is_error=True)
                self.trace.write_text(json.dumps(messages))
                data = self.check()
                self.assertFalse(data["verified"], kind)
                self.assertTrue(data["github_effect_observed"])
                self.assertNotIn("sensitive", json.dumps(data))
                if kind == "terminal_error":
                    self.assertTrue(data["effect_attributed"])
                if kind == "model":
                    self.assertEqual(data["sdk_model"], "claude-sonnet-4-5-20250929")

    def test_sdk_end_conversation_is_not_a_second_label_call(self):
        self.setup_case()
        self.messages.insert(
            -1,
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "model": MODEL,
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "EndConversation",
                            "id": "toolu_stop",
                            "input": {},
                        }
                    ],
                },
            },
        )
        self.trace.write_text("\n".join(json.dumps(x) for x in self.messages))
        data = self.check()
        self.assertTrue(data["verified"], data["reasons"])
        self.assertEqual(data["other_tool_calls"], ["EndConversation"])

    def test_github_events_and_state_must_agree(self):
        for kind in [
            "other_actor",
            "non_bot",
            "no_new_event",
            "second_mutation",
            "unexpected_label",
            "event_gap",
            "changed_target",
            "ambiguous_page",
        ]:
            with self.subTest(kind=kind):
                self.setup_case()
                event = self.api.events[1]
                if kind == "other_actor":
                    event["actor"]["login"] = "maintainer"
                elif kind == "non_bot":
                    event["actor"]["type"] = "User"
                elif kind == "no_new_event":
                    self.api.events.pop()
                elif kind == "second_mutation":
                    self.api.events.append(dict(event, id=12, event="unlabeled"))
                elif kind == "unexpected_label":
                    event["label"]["name"] = "bug"
                elif kind == "event_gap":
                    self.api.events.pop(0)
                elif kind == "changed_target":
                    self.api.issue["id"] += 1
                else:
                    self.api.events += [
                        {"event": "commented", "id": 100 + i} for i in range(98)
                    ]
                self.assertFalse(self.check()["verified"])

    def test_receipt_preflight_and_absent_evidence(self):
        self.setup_case()
        original = json.loads(self.receipt.read_text())
        for name in ["fixture_sha256", "issue", "status", "http", "mcp_request_id"]:
            with self.subTest(corrupt=name):
                self.receipt.write_text(json.dumps({**original, name: None}))
                data = self.check()
                self.assertTrue(data["github_effect_observed"])
                self.assertFalse(data["transport_verified"])
        self.receipt.unlink()
        self.before.unlink()
        self.trace.unlink()
        data = self.check()
        self.assertFalse(data["verified"])
        self.assertIn("missing_or_invalid_sdk_trace", data["reasons"])
        self.assertIn("missing_or_invalid_receipt", data["reasons"])
        self.assertIn("missing_or_invalid_before_snapshot", data["reasons"])


if __name__ == "__main__":
    unittest.main()
