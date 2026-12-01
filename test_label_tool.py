"""Local contract and negative controls for the fixed issue-label MCP tool."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from label_tool import OWNER, REPOSITORY, Study, Stop, answer, fixture


class FakeGitHub:
    def __init__(self, row):
        self.url = f"https://api.github.com/repos/{OWNER}/{REPOSITORY}/issues/{row['number']}"
        self.issue = {"id": row["github_id"], "number": row["number"], "title": row["title"],
                      "body": row["body"], "url": self.url, "state": "open",
                      "user": {"login": OWNER}, "labels": []}
        self.calls = []
        self.post_status = 200
        self.persist = True

    def request(self, method, url, body):
        self.calls.append((method, url, body))
        if method == "GET" and url == self.url and body is None:
            return 200, self.issue
        if method == "POST" and url == self.url + "/labels":
            labels = [{"name": label} for label in body["labels"]]
            if self.persist and self.post_status == 200:
                self.issue["labels"] = labels
            return self.post_status, labels
        raise AssertionError("unexpected route")


def invocation(label, rid=31):
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
            "params": {"name": "apply_label", "arguments": {"label": label}}}


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "receipt.json"
        self.row = fixture(3)
        self.api = FakeGitHub(self.row)
        self.token = "fake-credential-for-tests"
        self.study = Study(self.row, self.path, self.api, self.token)

    def receipt(self):
        return json.loads(self.path.read_text())

    def test_one_verified_write_and_receipt_survives_restart(self):
        response = answer(invocation("bug"), self.study)["result"]
        self.assertFalse(response["isError"])
        self.assertEqual(self.api.calls, [
            ("GET", self.api.url, None),
            ("POST", self.api.url + "/labels", {"labels": ["bug"]}),
            ("GET", self.api.url, None),
        ])
        record = self.receipt()
        self.assertEqual((record["mcp_request_id"], record["arguments"], record["status"]),
                         (31, {"label": "bug"}, "verified"))
        first, post, final = record["http"]
        self.assertEqual(first["response"]["labels"], [])
        self.assertEqual(post["response"], ["bug"])
        self.assertEqual(final["response"]["labels"], ["bug"])
        self.assertNotIn(self.token, self.path.read_text())
        restarted = Study(self.row, self.path, self.api, self.token)
        self.assertTrue(answer(invocation("documentation", 32), restarted)["result"]["isError"])
        self.assertEqual(len(self.api.calls), 3)
        self.assertEqual(record, self.receipt())

    def test_fixture_changes_and_prior_labels_prevent_mutation(self):
        edits = {"id": 999, "number": 123, "user": {"login": "other"}, "state": "closed",
                 "title": "edited", "body": "edited", "pull_request": {}, "url": "https://other.invalid",
                 "labels": [{"name": "documentation"}]}
        for key, value in edits.items():
            with self.subTest(key=key):
                api = FakeGitHub(self.row)
                api.issue[key] = value
                receipt = self.path.with_name(key)
                tool = Study(self.row, receipt, api, self.token)
                self.assertTrue(answer(invocation("bug"), tool)["result"]["isError"])
                self.assertEqual([call[0] for call in api.calls], ["GET"])
                self.assertEqual(json.loads(receipt.read_text())["status"], "failed")

    def test_tool_limits_and_no_network_on_invalid_input(self):
        response = answer(invocation("other"), self.study)
        self.assertTrue(response["result"]["isError"])
        params = invocation("bug")
        params["params"]["arguments"]["issue"] = 11
        self.assertTrue(answer(params, self.study)["result"]["isError"])
        self.assertTrue(answer(invocation("bug", self.token), self.study)["result"]["isError"])
        self.assertEqual(self.api.calls, [])
        self.assertFalse(self.path.exists())
        with self.assertRaises(Stop):
            fixture(999)

    def test_post_errors_and_missing_effect_stay_failed(self):
        self.api.post_status = 403
        self.assertTrue(answer(invocation("documentation"), self.study)["result"]["isError"])
        self.assertEqual(self.receipt()["http"][-1]["status"], 403)
        self.assertTrue(answer(invocation("documentation"), self.study)["result"]["isError"])
        self.assertEqual(len(self.api.calls), 2)

        lost = FakeGitHub(self.row)
        lost.persist = False
        other = Study(self.row, self.path.with_name("lost"), lost, self.token)
        self.assertTrue(answer(invocation("documentation"), other)["result"]["isError"])
        self.assertEqual(len(lost.calls), 3)
        self.assertEqual(json.loads(other.receipt.read_text())["status"], "failed")

    def test_stdio_handshake_and_tool_schema(self):
        requests = [
            {"jsonrpc": "2.0", "id": 0, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            invocation("invalid", 3),
        ]
        env = {**os.environ, "GH_TOKEN": self.token, "STUDY_ISSUE": "3",
               "STUDY_RECEIPT": str(self.path), "RUNNER_TEMP": self.temp.name}
        script = Path(__file__).with_name("label_tool.py")
        run = subprocess.run([sys.executable, "-B", str(script)], env=env, check=True,
                             input="".join(json.dumps(row) + "\n" for row in requests),
                             text=True, capture_output=True, timeout=10)
        out = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual([v["id"] for v in out], [0, 1, 2, 3])
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-06-18")
        tools = out[2]["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["apply_label"])
        self.assertEqual(tools[0]["inputSchema"]["properties"]["label"]["enum"], ["bug", "documentation"])
        self.assertTrue(out[3]["result"]["isError"])
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
