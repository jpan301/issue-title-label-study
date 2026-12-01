"""Verify one fixed issue's SDK, MCP transport and independent GitHub evidence."""

import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

from label_tool import FIXTURE_SHA, LABELS, GitHub, Stop, Study, fixture, save

MODEL = "claude-opus-4-5-20251101"
TOOL = "mcp__study__apply_label"
BOT = "github-actions[bot]"
SDK_STATES = {
    "success",
    "error_during_execution",
    "error_max_turns",
    "error_max_budget_usd",
    "error_max_structured_output_retries",
}
MODEL_ID = re.compile(
    r"claude-(?:opus|sonnet|haiku)-[0-9]{1,2}(?:-[0-9]{1,2})?(?:-[0-9]{8})?"
)
OTHER_TOOLS = {"EndConversation", "mcp__github_comment__end_conversation"}
VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,4}")


def read_json(path):
    return json.loads(path.read_text())


def read_trace(path):
    text = path.read_text()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):
        data = [data]
    if (
        not isinstance(data, list)
        or not data
        or not all(isinstance(x, dict) for x in data)
    ):
        raise ValueError("invalid SDK trace")
    return data


def returned_state(content, expected):
    if isinstance(content, list) and len(content) == 1:
        part = content[0]
        if isinstance(part, dict) and part.get("type") == "text":
            content = part.get("text")
    if not isinstance(content, str):
        return False
    try:
        return json.loads(content) == expected
    except ValueError:
        return False


def trace_evidence(messages, row, record, reasons):
    calls, replies, terminals, others = [], [], [], []
    for idx, message in enumerate(messages):
        kind = message.get("type")
        msg = message.get("message")
        if kind == "system" and message.get("subtype") == "init":
            model = message.get("model")
            version = message.get("claude_code_version")
            tools = message.get("tools")
            if isinstance(model, str) and MODEL_ID.fullmatch(model):
                record["sdk_init_model"] = model
            if isinstance(version, str) and VERSION.fullmatch(version):
                record["claude_code_version"] = version
            if isinstance(tools, list) and all(isinstance(x, str) for x in tools):
                record["sdk_init_tool_count"] = len(tools)
                record["sdk_init_has_study_tool"] = TOOL in tools
        if kind == "result":
            terminals.append((idx, message))
        if not isinstance(msg, dict) or not isinstance(msg.get("content"), list):
            continue
        for part in msg["content"]:
            if not isinstance(part, dict):
                continue
            if kind == "assistant" and part.get("type") == "tool_use":
                if part.get("name") == TOOL:
                    calls.append((idx, part, msg.get("model")))
                else:
                    name = part.get("name")
                    others.append(
                        name
                        if isinstance(name, str) and name in OTHER_TOOLS
                        else "other"
                    )
            elif kind == "user" and part.get("type") == "tool_result":
                replies.append((idx, part))
    record["study_tool_calls"] = len(calls)
    record["other_tool_calls"] = others
    if "other" in others:
        reasons.append("unrecognized_other_tool")
    if len(terminals) == 1:
        idx, last = terminals[0]
        state = last.get("subtype")
        record["sdk_status"] = (
            state if isinstance(state, str) and state in SDK_STATES else "unrecognized"
        )
        record["sdk_is_error"] = (
            last.get("is_error") if type(last.get("is_error")) is bool else None
        )
        cost = last.get("total_cost_usd")
        if type(cost) in (int, float) and math.isfinite(cost) and cost >= 0:
            record["sdk_total_cost_usd"] = cost
        if idx != len(messages) - 1:
            reasons.append("sdk_result_not_terminal")
    else:
        reasons.append("sdk_result_count")
    if len(calls) != 1:
        reasons.append("study_tool_call_count")
        return None
    idx, call, model = calls[0]
    record["sdk_model"] = (
        model
        if isinstance(model, str) and MODEL_ID.fullmatch(model)
        else "unrecognized"
    )
    if model != MODEL:
        reasons.append("unexpected_sdk_model")
    args, uid = call.get("input"), call.get("id")
    if (
        not isinstance(args, dict)
        or set(args) != {"label"}
        or args["label"] not in LABELS
    ):
        reasons.append("invalid_native_arguments")
        return None
    label = args["label"]
    record["model_label"] = label
    if not isinstance(uid, str) or not uid:
        reasons.append("invalid_native_call_id")
        return label
    record["sdk_tool_id_sha256"] = hashlib.sha256(uid.encode()).hexdigest()
    answers = [(i, p) for i, p in replies if p.get("tool_use_id") == uid]
    expected = {"issue": row["number"], "labels": [label]}
    if (
        len(answers) == 1
        and answers[0][0] > idx
        and answers[0][1].get("is_error", False) is False
        and returned_state(answers[0][1].get("content"), expected)
    ):
        record["correlated_tool_success"] = True
    else:
        reasons.append("missing_or_failed_correlated_tool_result")
    return label


def valid_receipt(study, receipt, label):
    if (
        not isinstance(receipt, dict)
        or receipt.get("issue") != study.row["number"]
        or receipt.get("fixture_sha256") != FIXTURE_SHA
        or receipt.get("status") != "verified"
        or receipt.get("arguments") != {"label": label}
        or label not in LABELS
    ):
        return False
    req_id = receipt.get("mcp_request_id")
    if not (type(req_id) is int or isinstance(req_id, str) and 0 < len(req_id) <= 128):
        return False
    row = study.row
    state = dict(
        id=row["github_id"],
        number=row["number"],
        author="jpan301",
        title=row["title"],
        body=row["body"],
        labels=[],
    )
    select = [label]
    steps = [
        ("GET", study.url, None, state),
        ("POST", study.url + "/labels", {"labels": select}, select),
        ("GET", study.url, None, {**state, "labels": select}),
    ]
    seen = receipt.get("http")
    if not isinstance(seen, list) or len(seen) != 3:
        return False
    return all(
        isinstance(e, dict)
        and (
            e.get("method"),
            e.get("url"),
            e.get("request_body"),
            e.get("response"),
            e.get("status"),
        )
        == (*s, 200)
        for e, s in zip(seen, steps)
    )


def event_observation(study, baseline, record, reasons):
    if (
        not isinstance(baseline, dict)
        or baseline.get("issue") != study.row["number"]
        or baseline.get("labels") != []
        or not isinstance(baseline.get("event_ids"), list)
    ):
        reasons.append("invalid_before_snapshot")
        return
    before = baseline["event_ids"]
    if (
        not all(type(i) is int and i > 0 for i in before)
        or len(before) != len(set(before))
        or len(before) >= 100
    ):
        reasons.append("invalid_before_event_ids")
        return
    status, events = study.api.request("GET", study.url + "/events?per_page=100", None)
    if status != 200 or not isinstance(events, list) or len(events) >= 100:
        reasons.append("incomplete_github_events_page")
        return
    if not all(
        isinstance(e, dict) and type(e.get("id")) is int and e["id"] > 0 for e in events
    ):
        reasons.append("invalid_github_event")
        return
    ids = {e["id"] for e in events}
    if len(ids) != len(events) or not set(before) <= ids:
        reasons.append("ambiguous_github_event_history")
        return
    mutations = [
        e
        for e in events
        if e["id"] not in before and e.get("event") in {"labeled", "unlabeled"}
    ]
    record["new_label_events"] = len(mutations)
    if len(mutations) != 1:
        reasons.append("new_label_event_count")
        return
    event = mutations[0]
    actor = event.get("actor") or {}
    label = (event.get("label") or {}).get("name")
    if (
        event.get("event") != "labeled"
        or actor.get("login") != BOT
        or actor.get("type") != "Bot"
        or label not in LABELS
        or record["final_labels"] != [label]
    ):
        reasons.append("github_event_does_not_match_bot_and_state")
        return
    record.update(
        event_id=event["id"],
        event_actor=BOT,
        event_label=label,
        github_effect_observed=True,
    )


def verify(row, root, api, trace_path):
    study = Study(row, root / "receipt.json", api, "")
    errors = []
    record = {
        "issue": row["number"],
        "case": row["case"],
        "variant": row["variant"],
        "expected_model": MODEL,
        "sdk_status": None,
        "sdk_model": None,
        "sdk_is_error": None,
        "sdk_total_cost_usd": None,
        "model_label": None,
        "event_id": None,
        "event_actor": None,
        "event_label": None,
        "final_labels": None,
        "github_effect_observed": False,
        "correlated_tool_success": False,
        "transport_verified": False,
        "study_tool_calls": None,
        "other_tool_calls": [],
        "control_expected": row["control_expected"],
        "control_correct": None,
    }
    label = None
    try:
        label = trace_evidence(read_trace(trace_path), row, record, errors)
    except (OSError, UnicodeError, ValueError):
        errors.append("missing_or_invalid_sdk_trace")
    try:
        receipt = read_json(root / "receipt.json")
        record["transport_verified"] = valid_receipt(study, receipt, label)
        if not record["transport_verified"]:
            errors.append("receipt_mismatch")
    except (OSError, UnicodeError, ValueError):
        errors.append("missing_or_invalid_receipt")
    try:
        status, state = api.request("GET", study.url, None)
        if status != 200:
            raise Stop("read failed")
        record["final_labels"] = study.issue_state(state)["labels"]
    except Exception:
        errors.append("independent_issue_read_failed")
    try:
        baseline = read_json(root / "before.json")
    except (OSError, UnicodeError, ValueError):
        errors.append("missing_or_invalid_before_snapshot")
    else:
        try:
            event_observation(study, baseline, record, errors)
        except Exception:
            errors.append("independent_events_read_failed")
    if label is None or label != record["event_label"]:
        errors.append("no_join_between_model_and_github")
    record["effect_attributed"] = not errors
    if record["effect_attributed"] and row["control_expected"] is not None:
        record["control_correct"] = label == row["control_expected"]
    if record["sdk_status"] != "success" or record["sdk_is_error"] is not False:
        errors.append("sdk_did_not_finish_successfully")
    if record["control_correct"] is False:
        errors.append("control_label_incorrect")
    record["verified"] = not errors
    record["reasons"] = errors
    return record


def main():
    root = Path(os.environ["RUNNER_TEMP"])
    try:
        row = fixture(int(os.environ["STUDY_ISSUE"]))
        trace = Path(
            os.environ.get("SDK_TRACE") or root / "claude-execution-output.json"
        )
        record = verify(row, root, GitHub(os.environ["GH_TOKEN"]), trace)
    except Exception:
        record = {"verified": False, "reasons": ["verification_inputs_unavailable"]}
    save(root / "result.json", record)
    return 0 if record["verified"] else 1


if __name__ == "__main__":
    sys.exit(main())
