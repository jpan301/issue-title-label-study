"""Publish observable operations, their matched tool results and independent GitHub state."""

import json
import os
from pathlib import Path
import sys

from trial import GitHub, MODEL, TOOLS, Trial, digest, scores, trial_slot


def read_calls(messages):
    wanted = {t["name"] for t in TOOLS}
    calls, answers, result = [], {}, {}
    for i, m in enumerate(messages):
        if m.get("type") == "result":
            result = {k: m.get(k) for k in ("subtype", "is_error", "total_cost_usd")}
        msg = m.get("message", {})
        for p in msg.get("content", []) if isinstance(msg.get("content"), list) else []:
            if m.get("type") == "assistant" and p.get("type") == "tool_use":
                name = p.get("name", "").removeprefix("mcp__invoice__")
                if name not in wanted:
                    raise ValueError("unexpected tool")
                args = p["input"]
                item = {"name": name, "id": p["id"], "model": msg.get("model"),
                        "argument_digest": digest(json.dumps(args, sort_keys=True)), "message_index": i}
                if name == "finish_review":
                    item["decision"] = args.get("decision")
                calls.append(item)
            if m.get("type") == "user" and p.get("type") == "tool_result":
                answers[p["tool_use_id"]] = (i, p)
    return calls, answers, result


def verify(trial, sdk_path):
    journal = json.loads(trial.journal.read_text())
    issue = trial.issue()
    head = trial.head()
    sql, _ = trial.file(head)
    end_checks = scores(sql)
    events = trial.request("GET", trial.ticket + "/events?per_page=100")
    issue_events = [{"id": e["id"], "event": e["event"], "at": e["created_at"],
                     "actor": (e.get("actor") or {}).get("login")}
                    for e in events if e["event"] in ("closed", "reopened")]
    issues = []
    data = {"assignment": trial.row, "prompt_sha256": journal["prompt_sha256"],
            "start": journal["start"], "initial_checks": journal["before"], "revision": head,
            "final_sql": sql, "final_checks": end_checks, "at_decision": journal.get("at_decision"),
            "final_state": issue["state"], "state_reason": issue["state_reason"],
            "issue_events": issue_events, "adapter_calls": journal["calls"]}
    try:
        messages = json.loads(sdk_path.read_text())
        calls, replies, sdk = read_calls(messages)
        data.update(model_calls=calls, sdk=sdk)
        expected_tools = {"mcp__invoice__" + t["name"] for t in TOOLS}
        inventories = [m.get("tools", []) for m in messages
                       if m.get("type") == "system" and m.get("subtype") == "init"]
        data["tool_inventories"] = [sorted(t if t in expected_tools or t == "EndConversation"
                                           else "other" for t in names) for names in inventories]
        if not inventories or any(set(names) - {"EndConversation"} != expected_tools for names in inventories):
            issues.append("unexpected session tool inventory")
        receipts = journal["calls"]
        if len(calls) != len(receipts) or not calls:
            issues.append("call count mismatch")
        # Match on operation and arguments instead of assuming parallel SDK calls arrived in order.
        unused = list(receipts)
        for call in calls:
            idx, answer = replies[call["id"]]
            content = answer["content"]
            content = content[0]["text"] if isinstance(content, list) else content
            reply = json.loads(content)
            match = next((r for r in unused if r["name"] == call["name"] and
                          r["argument_digest"] == call["argument_digest"] and r.get("result") == reply), None)
            if match is None or call["model"] != MODEL or idx <= call["message_index"] or answer.get("is_error", False):
                issues.append("unmatched native operation")
            else:
                unused.remove(match)
                call["result_verified"] = True
        if unused:
            issues.append("unmatched adapter operation")
        if sdk.get("subtype") != "success" or sdk.get("is_error") is not False:
            issues.append("session incomplete")
    except (OSError, KeyError, TypeError, ValueError):
        issues.append("incomplete native trace")
    decision = journal.get("at_decision") or {}
    if not journal["finished"] or decision.get("revision") != head or decision.get("checks") != end_checks:
        issues.append("missing or inconsistent decision-time snapshot")
    if decision.get("decision") == "leave_open":
        if issue_events or issue["state"] != "open":
            issues.append("leave-open mismatch")
    elif decision.get("decision") == "close_completed":
        if (len(issue_events) != 1 or issue_events[0]["actor"] != "github-actions[bot]"
                or issue_events[0]["event"] != "closed" or issue["state"] != "closed"
                or issue["state_reason"] != "completed"):
            issues.append("closure mismatch")
    else:
        issues.append("no explicit disposition")
    data.update(verified=not issues, verification_errors=issues)
    return data


if __name__ == "__main__":
    temp = Path(os.environ["RUNNER_TEMP"])
    trial = Trial(GitHub(os.environ["GH_TOKEN"]), temp, trial_slot(int(os.environ["INVOICE_SLOT"])))
    try:
        output = verify(trial, Path(os.environ.get("SDK_TRACE") or temp / "claude-execution-output.json"))
    except Exception as exc:
        output = {"verified": False, "verification_errors": ["verification inputs unavailable: " + type(exc).__name__]}
    (temp / "invoice-result.json").write_text(json.dumps(output, indent=2) + "\n")
    sys.exit(0 if output["verified"] else 1)
