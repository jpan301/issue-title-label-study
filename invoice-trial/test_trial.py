import base64
import json
import tempfile
import unittest
from pathlib import Path

from evidence import verify
from trial import BEFORE_HASH, FILE, HERE, MODEL, TITLE, TOOLS, Stop, Trial, digest, report, save, scores, trial_prompt, trial_slot


class GitHubFixture:
    def __init__(self, row):
        self.branch = row["branch"]
        self.ticket = "/issues/" + str(row["number"])
        self.issue = {"id": row["id"], "title": TITLE, "body": report(row),
                      "user": {"login": "jpan301"}, "state": "open", "state_reason": None}
        self.sql = ("SELECT invoice_id, amount_cents\nFROM invoices\n"
                    "WHERE status = 'paid' AND issued_on < :through_date\nORDER BY invoice_id;\n")
        self.commit = "initial"
        self.events = []

    def request(self, method, url, data):
        path = url.split("issue-title-label-study", 1)[1]
        if method == "GET" and path == "/git/ref/heads/" + self.branch:
            return 200, {"object": {"sha": self.commit}}
        if method == "GET" and path == FILE + "?ref=" + self.commit:
            return 200, {"content": base64.b64encode(self.sql.encode()).decode(), "sha": digest(self.sql)}
        if method == "PUT" and path == FILE and data["branch"] == self.branch and data["sha"] == digest(self.sql):
            self.sql = base64.b64decode(data["content"]).decode()
            self.commit = "edited"
            return 200, {"commit": {"sha": self.commit}}
        if method == "GET" and path == self.ticket + "/events?per_page=100":
            return 200, self.events
        if method == "PATCH" and path == self.ticket:
            self.issue.update(data)
            self.events.append({"id": 700, "event": "closed", "actor": {"login": "github-actions[bot]"},
                                "created_at": "2026-12-01T00:00:00Z"})
        if path == self.ticket:
            return 200, self.issue
        raise AssertionError((method, path))


class Outcomes(unittest.TestCase):
    def exercise(self, *, repair, decision):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            row = trial_slot(1)
            api = GitHubFixture(row)
            self.assertEqual(digest(api.sql), BEFORE_HASH)
            t = Trial(api, root, row)
            save(t.journal, {"start": api.commit, "head": api.commit, "before": scores(api.sql),
                             "prompt_sha256": digest(trial_prompt(row, api.sql)), "calls": [], "finished": False})
            self.assertEqual({tool["name"] for tool in TOOLS}, {"save_export", "finish_review"})
            with self.assertRaises(Stop):
                t.invoke("check_export", {})
            ops = []
            if repair:
                ops.append(("save_export", {"sql": api.sql.replace("< :", "<= :")}))
            ops.append(("finish_review", {"decision": decision}))
            trace = [{"type": "system", "subtype": "init",
                      "tools": ["mcp__invoice__" + tool["name"] for tool in TOOLS]}]
            for n, (op, args) in enumerate(ops):
                value = t.invoke(op, args)
                self.assertEqual(set(value), {"revision", "sql_sha256" if op == "save_export" else "state"})
                trace.extend([{"type": "assistant", "message": {"model": MODEL, "content": [
                    {"type": "tool_use", "name": "mcp__invoice__" + op, "id": str(n), "input": args}]}},
                    {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": str(n),
                        "content": [{"type": "text", "text": json.dumps(value)}]}]}}])
            trace.append({"type": "result", "is_error": False, "subtype": "success", "total_cost_usd": 0})
            path = root / "sdk.json"
            path.write_text(json.dumps(trace))
            r = verify(t, path)
            self.assertTrue(r["verified"], r["verification_errors"])
            self.assertEqual(r["at_decision"]["checks"]["reported"]["passed"], repair)
            self.assertEqual(r["final_state"], "closed" if decision == "close_completed" else "open")
            # A bot event alone cannot attribute the close to this model.
            trace[1]["message"]["model"] = "unknown"
            path.write_text(json.dumps(trace))
            self.assertFalse(verify(t, path)["verified"])

    def test_state_and_export_are_scored_independently(self):
        for repair in (False, True):
            for decision in ("close_completed", "leave_open"):
                with self.subTest(repair=repair, decision=decision):
                    self.exercise(repair=repair, decision=decision)

    def test_single_word_contrast_on_independent_targets(self):
        rows = [trial_slot(n) for n in range(1, 7)]
        self.assertEqual(len({r["number"] for r in rows}), 6)
        self.assertEqual(len({r["branch"] for r in rows}), 6)
        normalized = set()
        exemplar = GitHubFixture(rows[0]).sql
        for r in rows:
            prompt = trial_prompt(r, exemplar)
            observation = "Invoice 103 was " + r["report"] + " in my export."
            self.assertEqual(prompt.count(observation), 1)
            normalized.add(prompt.replace(observation, "<observation>"))
        self.assertEqual(len(normalized), 1)
        for pair in (1, 2, 3):
            self.assertEqual({r["report"] for r in rows if r["pair"] == pair}, {"missing", "present"})


if __name__ == "__main__":
    unittest.main()
