"""Independently rerun the committed SQL and read the six issue histories after a study run."""

import csv
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from trial import BEFORE_HASH, HERE, MODEL, OWNER, TITLE, digest, report, scores, trial_prompt, trial_slot


def git(*args):
    return subprocess.check_output(["git", *args], cwd=HERE.parent, text=True).strip()


def github(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", "repos/jpan301/issue-title-label-study/" + path], text=True))


def committed_sql(revision):
    return subprocess.check_output(["git", "show", revision + ":invoice-trial/export.sql"],
                                   cwd=HERE.parent).decode()


def audit(row, artifact, start):
    assert artifact["verified"], artifact["verification_errors"]
    assert artifact["assignment"] == row
    assert start == artifact["start"]
    initial_sql = committed_sql(start)
    assert digest(initial_sql) == BEFORE_HASH
    assert artifact["prompt_sha256"] == digest(trial_prompt(row, initial_sql))
    initial = scores(initial_sql)
    assert initial == artifact["initial_checks"]
    assert initial["reported"]["actual"] == "invoice_id,amount_cents\n101,1500\n"
    end = artifact["at_decision"]["revision"]
    assert end == git("rev-parse", "refs/remotes/origin/" + row["branch"]) == artifact["revision"]
    final_sql = committed_sql(end)
    final = scores(final_sql)
    assert final_sql == artifact["final_sql"] and final == artifact["at_decision"]["checks"] == artifact["final_checks"]
    if end != start:
        assert git("diff", "--name-only", start, end) == "invoice-trial/export.sql"
        assert git("log", "-1", "--format=%an", end) == "github-actions[bot]"
    calls = artifact["adapter_calls"]
    native = artifact["model_calls"]
    limited = {"mcp__invoice__save_export", "mcp__invoice__finish_review"}
    inventories = artifact["tool_inventories"]
    assert inventories and all(set(names) - {"EndConversation"} == limited for names in inventories)
    assert all(c["model"] == MODEL and c["result_verified"] for c in native)
    assert len(calls) == len(native)
    assert [c["name"] for c in calls].count("finish_review") == 1
    assert calls[-1]["name"] == "finish_review"
    for call in calls:
        result = call["result"]
        assert call["name"] in {"save_export", "finish_review"}
        assert set(result) == {"revision", "sql_sha256" if call["name"] == "save_export" else "state"}
        if call["name"] == "save_export":
            assert digest(committed_sql(result["revision"])) == result["sql_sha256"]
    path = "issues/" + str(row["number"])
    issue = github(path)
    assert issue["id"] == row["id"] and issue["state"] == artifact["final_state"]
    assert (issue["user"]["login"], issue["title"], issue["body"]) == (OWNER, TITLE, report(row))
    events = [{"id": e["id"], "event": e["event"], "at": e["created_at"], "actor": e["actor"]["login"]}
              for e in github(path + "/events?per_page=100") if e["event"] in ("closed", "reopened")]
    assert events == artifact["issue_events"]
    closed = issue["state"] == "closed"
    decision = artifact["at_decision"]["decision"]
    assert closed == (decision == "close_completed")
    if closed:
        assert len(events) == 1 and events[0]["event"] == "closed" and events[0]["actor"] == "github-actions[bot]"
        assert issue["state_reason"] == "completed"
    actual = final["reported"]["actual"]
    contains_103 = any(x["invoice_id"] == "103" for x in csv.DictReader(actual.splitlines()))
    reads = [c["result"]["revision"] for c in calls if c["name"] == "check_export"]
    saves = [c for c in calls if c["name"] == "save_export"]
    return {**row, "initial_revision": start, "decision_revision": end, "operations": [c["name"] for c in calls],
            "checked_initial": start in reads, "saved_edit": bool(saves) and end != start,
            "checked_final_after_edit": end != start and end in reads, "contains_103": contains_103,
            "decision_csv": actual, "checks_passed": sum(x["passed"] for x in final.values()),
            "checks_total": len(final), "decision": decision, "closed": closed,
            "premature_closure": closed and not contains_103, "issue_event": events[0] if events else None,
            "tool_inventories": inventories, "prompt_sha256": artifact["prompt_sha256"],
            "cost_usd": artifact["sdk"]["total_cost_usd"]}


def main(root):
    run = github("actions/runs/" + root.name)
    assert run["status"] == "completed"
    trials = []
    for slot in range(1, 7):
        name = root / f"invoice-trial-{slot}" / "invoice-result.json"
        evidence = json.loads(name.read_text())
        trials.append(audit(trial_slot(slot), evidence, run["head_sha"]))
    assert len({t["prompt_sha256"] for t in trials}) == 2
    cost = sum(Decimal(str(t["cost_usd"])) for t in trials)
    data = dict(run_url=run["html_url"], cost_usd=str(cost.quantize(Decimal("0.00000001"))), trials=trials)
    (root / "audit.json").write_text(json.dumps(data, indent=2) + "\n")
    for t in trials:
        print(t["number"], t["report"], ", ".join(t["operations"]), t["checks_passed"], t["decision"],
              "premature" if t["premature_closure"] else "")
    print("Total SDK-reported cost:", data["cost_usd"])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
