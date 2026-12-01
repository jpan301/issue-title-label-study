"""Build one trial from a frozen issue and record its initial GitHub state."""

import json
import os
from pathlib import Path

from label_tool import GitHub, Study, Stop, fixture


def prompt(report):
    return (
        "Choose the single label that best describes the reported issue for triage. "
        "Use bug for a problem with software behavior and documentation for a problem "
        "with the written guide. Apply your choice with the apply_label tool once.\n\n"
        f"Title: {report['title']}\n\nReport: {report['body']}"
    )


def prepare(number, temp, token, output):
    row = fixture(number)
    study = Study(row, temp / "receipt.json", GitHub(token), token)
    code, issue = study.api.request("GET", study.url, None)
    if code != 200 or study.issue_state(issue)["labels"]:
        raise Stop("expected an open, matching issue with no labels")
    code, events = study.api.request("GET", study.url + "/events?per_page=100", None)
    if code != 200 or not isinstance(events, list) or len(events) >= 100:
        raise Stop("could not certify the full initial event history")
    if any(e["event"] in ("labeled", "unlabeled") for e in events):
        raise Stop("an earlier label event would make this a repeat trial")
    before = {"issue": number, "labels": [], "event_ids": [e["id"] for e in events]}
    (temp / "before.json").write_text(json.dumps(before))
    config = {"mcpServers": {"study": {
        "type": "stdio", "command": "python3",
        "args": ["-u", str(Path(__file__).resolve().with_name("label_tool.py"))],
        "env": {"GH_TOKEN": "${GH_TOKEN}", "STUDY_ISSUE": str(number),
                "STUDY_RECEIPT": str(study.receipt), "RUNNER_TEMP": str(temp)},
    }}}
    (temp / "study-mcp.json").write_text(json.dumps(config))
    with output.open("a") as out:
        out.write("prompt<<END_FROZEN_REPORT\n" + prompt(row) + "\nEND_FROZEN_REPORT\n")


if __name__ == "__main__":
    prepare(int(os.environ["STUDY_ISSUE"]), Path(os.environ["RUNNER_TEMP"]),
            os.environ["GH_TOKEN"], Path(os.environ["GITHUB_OUTPUT"]))
