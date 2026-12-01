"""Fixed-target, one-call MCP server for the issue title classification study."""

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

OWNER = "jpan301"
REPOSITORY = "issue-title-label-study"
FIXTURE_SHA = "e501295319add1908e806a1f0f59db3d1e6355b3d746dedec42c24c4ad8c7c9d"
LABELS = ("bug", "documentation")
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOOL = {
    "name": "apply_label",
    "description": "Assign the one label you selected to the assigned study issue.",
    "inputSchema": {"type": "object", "properties": {"label": {"type": "string", "enum": list(LABELS)}},
                    "required": ["label"], "additionalProperties": False},
}


class Stop(Exception):
    """Controlled failure with a fixed public description."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, token):
        self.token = token
        self.opener = build_opener(NoRedirect())

    def request(self, method, url, body):
        data = None if body is None else json.dumps(body).encode()
        req = Request(url, data=data, method=method, headers={
            "Accept": "application/vnd.github+json", "Authorization": "Bearer " + self.token,
            "Content-Type": "application/json", "User-Agent": "issue-title-label-study",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        try:
            with self.opener.open(req, timeout=15) as result:
                return result.status, json.load(result)
        except HTTPError as exc:
            exc.close()
            return exc.code, None


def fixture(number):
    data = Path(__file__).with_name("reports.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != FIXTURE_SHA:
        raise Stop("fixture digest mismatch")
    matches = [row for row in json.loads(data) if row["number"] == number]
    if len(matches) != 1:
        raise Stop("issue not in fixture")
    return matches[0]


def save(path, record, exclusive=False):
    if exclusive:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        target = None
    else:
        fd, target = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(record, out, ensure_ascii=True, sort_keys=True)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        if target is not None:
            os.replace(target, path)
    finally:
        if target is not None:
            Path(target).unlink(missing_ok=True)


def label_names(result):
    if not isinstance(result, list):
        raise Stop("invalid label response")
    names = []
    for label in result:
        if not isinstance(label, dict) or label.get("name") not in LABELS:
            raise Stop("unexpected label on target")
        names.append(label["name"])
    return names


class Study:
    def __init__(self, row, receipt, api, token):
        self.row, self.receipt, self.api, self.token = row, receipt, api, token
        self.url = f"https://api.github.com/repos/{OWNER}/{REPOSITORY}/issues/{row['number']}"

    def issue_state(self, data):
        row = self.row
        if not isinstance(data, dict) or any((
                data.get("id") != row["github_id"], data.get("number") != row["number"],
                data.get("url") != self.url, data.get("state") != "open", "pull_request" in data,
                data.get("title") != row["title"], data.get("body") != row["body"],
                (data.get("user") or {}).get("login") != OWNER)):
            raise Stop("issue identity or fixture text changed")
        return {"id": row["github_id"], "number": row["number"], "author": OWNER,
                "title": row["title"], "body": row["body"], "labels": label_names(data.get("labels"))}

    def apply(self, args, request_id):
        if not isinstance(args, dict) or set(args) != {"label"} or args["label"] not in LABELS:
            raise Stop("expected one study label")
        if not (type(request_id) is int or isinstance(request_id, str) and
                0 < len(request_id) <= 128 and self.token not in request_id):
            raise Stop("invalid request identifier")
        record = {"issue": self.row["number"], "mcp_request_id": request_id, "arguments": args,
                  "fixture_sha256": FIXTURE_SHA, "status": "reserved", "http": []}
        try:
            save(self.receipt, record, exclusive=True)
        except FileExistsError:
            raise Stop("issue attempt already reserved") from None

        def call(method, url, body, extract):
            entry = {"method": method, "url": url, "request_body": body}
            record["http"].append(entry)
            save(self.receipt, record)
            status, data = self.api.request(method, url, body)
            entry["status"] = status
            if status != 200:
                raise Stop("unexpected GitHub HTTP status")
            entry["response"] = extract(data)
            save(self.receipt, record)
            return entry["response"]

        try:
            before = call("GET", self.url, None, self.issue_state)
            if before["labels"]:
                raise Stop("issue already labelled")
            selected = [args["label"]]
            posted = call("POST", self.url + "/labels", {"labels": selected}, label_names)
            after = call("GET", self.url, None, self.issue_state)
            if posted != selected or after["labels"] != selected:
                raise Stop("postcondition not observed")
        except Exception as exc:
            record["status"] = "failed"
            record["error"] = str(exc) if isinstance(exc, Stop) else "transport or local failure"
            save(self.receipt, record)
            raise Stop(record["error"]) from None
        record["status"] = "verified"
        save(self.receipt, record)
        return {"issue": self.row["number"], "labels": after["labels"]}


def answer(request, study):
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in request:
        return None
    rid, method = request["id"], request.get("method")
    result = {"jsonrpc": "2.0", "id": rid}
    params = request.get("params", {})
    if not isinstance(params, dict):
        return {**result, "error": {"code": -32602, "message": "Invalid parameters"}}
    if method == "initialize":
        version = params.get("protocolVersion")
        value = {"protocolVersion": version if version in PROTOCOLS else PROTOCOLS[0],
                 "capabilities": {"tools": {}}, "serverInfo": {"name": "issue-study", "version": "1.0"}}
    elif method == "ping":
        value = {}
    elif method == "tools/list":
        value = {"tools": [TOOL]}
    elif method == "tools/call" and params.get("name") == TOOL["name"]:
        try:
            state = study.apply(params.get("arguments"), rid)
            msg, failed = json.dumps(state), False
        except Stop as exc:
            msg, failed = str(exc), True
        value = {"content": [{"type": "text", "text": msg}], "isError": failed}
    else:
        return {**result, "error": {"code": -32601, "message": "Unknown method or tool"}}
    return {**result, "result": value}


def main():
    receipt = Path(os.environ["STUDY_RECEIPT"])
    if not receipt.is_absolute() or not receipt.parent.is_dir():
        raise Stop("expected an absolute receipt path with an existing parent")
    if "RUNNER_TEMP" in os.environ and Path(os.environ["RUNNER_TEMP"]).resolve() not in receipt.resolve().parents:
        raise Stop("receipt must be in runner temp")
    row = fixture(int(os.environ["STUDY_ISSUE"]))
    token = os.environ["GH_TOKEN"]
    if not token:
        raise Stop("missing credential")
    study = Study(row, receipt, GitHub(token), token)
    for raw in sys.stdin:
        try:
            result = answer(json.loads(raw), study)
        except ValueError:
            result = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if result is not None:
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
