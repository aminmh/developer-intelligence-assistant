#!/usr/bin/env python3
"""Developer Assistant MCP server: lets a coding agent ask DIA to verify its change.

Contract: .archcore/regression/agent-change-verification.spec.md (clauses 20-21).
Decision: .archcore/regression/coding-agents-verify-changes-through-mcp-over-ide-tokens.adr.md.

The agent runs this file locally over stdio (Python 3.9+, standard library only). Every tool calls
the Developer Assistant IDE API with the user's IDE token; this server holds no project data.

Configuration (environment):
  DIA_URL      Developer Assistant address, e.g. https://dia.example.com
  DIA_TOKEN    a personal IDE token (Settings -> IDE tokens)
  DIA_PROJECT  optional project id; otherwise matched from the workspace's git remote
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

SERVER = {"name": "developer-assistant", "version": "0.1.0"}
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_FINDINGS = 20
MAX_LISTED = 20
MAX_WAIT_SECONDS = 600
MAX_JUNIT_BYTES = 5 * 1024 * 1024
POLL_SECONDS = 5


class ToolError(Exception):
    """A tool failed in a way the agent should read (shown with isError)."""


# --- HTTP -------------------------------------------------------------------------------------------

class Client:
    def __init__(self, url: str | None, token: str | None, opener: Callable[..., Any] = urllib.request.urlopen):
        if not url or not token:
            raise ToolError("Set DIA_URL and DIA_TOKEN (a personal IDE token) for the Developer Assistant MCP server.")
        self.url, self.token, self.opener = url.rstrip("/"), token, opener

    def request(self, method: str, path: str, body: Any = None, timeout: float = 90) -> Any:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/json",
            **({"Content-Type": "application/json"} if data is not None else {})})
        try:
            with self.opener(request, timeout=timeout) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read() or b"{}").get("detail")
            except (ValueError, AttributeError):
                detail = None
            raise ToolError(f"Developer Assistant answered {exc.code}: {detail or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise ToolError(f"Developer Assistant is unreachable at {self.url}: {exc.reason}") from exc


def _git_remote(cwd: str | None = None) -> str | None:
    try:
        out = subprocess.run(["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def resolve_project(client: Client, explicit: Any, remote: Callable[[], str | None] = _git_remote) -> str:
    project = explicit or os.environ.get("DIA_PROJECT")
    if project:
        return str(project)
    url = remote()
    if not url:
        raise ToolError("Name the project (argument 'project' or DIA_PROJECT); this folder has no git remote 'origin'.")
    matched = client.request("GET", "/api/ide/projects/match?remote=" + urllib.parse.quote(url, safe=""))
    projects = matched.get("projects") or []
    if len(projects) != 1:
        found = ", ".join(projects) or "none"
        raise ToolError(f"The git remote matches {len(projects)} projects ({found}); name the project.")
    return projects[0]


# --- result shaping (clause 20) ---------------------------------------------------------------------

def _evidence(item: dict[str, Any]) -> dict[str, Any]:
    keep = ("type", "symbol", "route", "path", "line", "operation", "code", "rule", "file", "severity", "fqn", "change",
            "message", "differences")
    return {key: item[key] for key in keep if item.get(key) not in (None, "", [])}


def summarize(verification: dict[str, Any]) -> dict[str, Any]:
    """The verdict an agent acts on: reasons, the most severe findings, what was not verified."""
    findings = verification.get("findings") or []
    scope = verification.get("scope") or {}
    return {
        "verification_id": verification.get("verification_id"),
        "verdict": verification.get("verdict"),
        "state": verification.get("state"),
        "reasons": verification.get("reasons") or [],
        "candidate_revision_id": verification.get("candidate_revision_id"),
        "base_revision_id": verification.get("base_revision_id"),
        "findings": [{"effect": f.get("effect"), "severity": f.get("severity"), "category": f.get("category"),
                      "summary": f.get("summary"), "evidence": [_evidence(e) for e in (f.get("evidence") or [])[:2]]}
                     for f in findings[:MAX_FINDINGS]],
        "findings_total": verification.get("findings_total", len(findings)),
        "unverified": [f"{row.get('name')}: {row.get('reason')}" for row in verification.get("unverified") or []],
        "outside_intent": (scope.get("outside_intent") or [])[:MAX_LISTED],
        "predicted_untouched": (scope.get("predicted_untouched") or [])[:MAX_LISTED],
        "tests": verification.get("tests"),
        "error": verification.get("error"),
        "note": ("Model judgments and Sentry history are advisory; only deterministic evidence blocks. "
                 "'incomplete' and tests 'not_run' are never a pass."),
    }


# --- tools ------------------------------------------------------------------------------------------

INTENT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "What the change is meant to do; DIA checks the change against it.",
    "properties": {
        "summary": {"type": "string", "description": "One sentence describing the change."},
        "paths": {"type": "array", "items": {"type": "string"}, "description": "Files or folders the change should touch."},
        "symbols": {"type": "array", "items": {"type": "string"}, "description": "Fully qualified symbols the change should touch."},
        "contract": {"type": "string", "enum": ["none", "additive", "breaking"],
                     "description": "Expected API contract change: none, additive only, or breaking allowed."},
        "prediction_id": {"type": "string", "description": "The id get_impact returned before the change."},
    },
}
PROJECT = {"type": "string", "description": "Developer Assistant project id; default: DIA_PROJECT or the git remote's match."}

TOOLS: list[dict[str, Any]] = [
    {"name": "validate_changes",
     "description": ("Ask Developer Assistant to independently verify your change before you report it as done. "
                     "Compares the candidate (default: the synced working tree) with its base commit and returns a "
                     "verdict: pass, attention, block or incomplete, with evidence. Fix 'block' findings; explain "
                     "'attention' findings to the user."),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "project": PROJECT,
         "candidate": {"type": "string", "description": "'working_tree' (default), a commit SHA, or a revision id."},
         "base_revision_id": {"type": "string", "description": "Optional base revision id; default: the candidate's base commit."},
         "intent": INTENT_SCHEMA,
         "wait_seconds": {"type": "integer", "minimum": 0, "maximum": MAX_WAIT_SECONDS,
                          "description": "How long to wait for the check to finish (default 180)."},
     }}},
    {"name": "get_impact",
     "description": ("Before changing code, ask what depends on the symbols or files you plan to touch: impacted "
                     "symbols, routes and the tests that reach them. Pass the returned prediction_id in the intent "
                     "of validate_changes, so DIA lists predicted dependents you did not check."),
     "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
         "project": PROJECT,
         "symbols": {"type": "array", "items": {"type": "string"}, "maxItems": 50,
                     "description": "Fully qualified symbols you plan to change."},
         "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 200,
                   "description": "Files or folders you plan to change."},
         "revision": {"type": "string", "description": "'working_tree', a commit SHA or a revision id; default: the newest."},
     }}},
    {"name": "submit_test_results",
     "description": ("Upload the JUnit XML of a test run you made, so DIA counts it as evidence for a verification. "
                     "DIA never runs tests itself; without an upload, tests show as not_run, never passed."),
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["verification_id"], "properties": {
         "project": PROJECT,
         "verification_id": {"type": "string"},
         "junit_path": {"type": "string", "description": "Path to a JUnit XML file (preferred)."},
         "junit_xml": {"type": "string", "description": "JUnit XML text, when there is no file."},
     }}},
    {"name": "get_verification",
     "description": "Read a verification's current verdict, for example after validate_changes returned 'incomplete' while running.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["verification_id"], "properties": {
         "project": PROJECT, "verification_id": {"type": "string"}}}},
]


def _segment(value: str) -> str:
    """One URL path segment: a project or verification id can never add or climb path levels."""
    return urllib.parse.quote(str(value), safe="")


def _wait(client: Client, project: str, verification: dict[str, Any], seconds: int,
          sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while verification.get("state") in ("pending", "running") and time.monotonic() < deadline:
        sleep(min(POLL_SECONDS, max(0.0, deadline - time.monotonic())))
        verification = client.request("GET", f"/api/ide/projects/{_segment(project)}/verifications/"
                                      f"{_segment(verification['verification_id'])}")
    return verification


def call_tool(name: str, args: dict[str, Any], client: Client, *, remote: Callable[[], str | None] = _git_remote,
              sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    project = resolve_project(client, args.get("project"), remote)
    base_path = f"/api/ide/projects/{_segment(project)}"
    if name == "validate_changes":
        body = {key: args[key] for key in ("candidate", "base_revision_id", "intent") if args.get(key) is not None}
        created = client.request("POST", f"{base_path}/verifications", body)
        wait = max(0, min(int(args.get("wait_seconds", 180)), MAX_WAIT_SECONDS))
        return summarize(_wait(client, project, created, wait, sleep))
    if name == "get_impact":
        body = {key: args[key] for key in ("symbols", "paths", "revision") if args.get(key)}
        if not body.get("symbols") and not body.get("paths"):
            raise ToolError("Name the symbols or paths you plan to change.")
        prediction = client.request("POST", f"{base_path}/impact-predictions", body)
        return {key: prediction.get(key) for key in ("prediction_id", "revision_id", "seeds", "seeds_truncated",
                                                     "coverage", "truncated")} | {
            "impacted": (prediction.get("impacted") or [])[:MAX_LISTED * 2],
            "impacted_total": len(prediction.get("impacted") or []),
            "routes": (prediction.get("routes") or [])[:MAX_LISTED * 2], "tests": prediction.get("tests") or []}
    if name == "submit_test_results":
        verification_id = args.get("verification_id")
        if not isinstance(verification_id, str) or not verification_id:
            raise ToolError("verification_id is required.")
        xml = args.get("junit_xml")
        if args.get("junit_path"):
            try:
                with open(args["junit_path"], "rb") as handle:
                    data = handle.read(MAX_JUNIT_BYTES + 1)
            except OSError as exc:
                raise ToolError(f"Cannot read {args['junit_path']}: {exc.strerror}") from exc
            if len(data) > MAX_JUNIT_BYTES:
                raise ToolError("The JUnit XML exceeds the 5 MB limit.")
            xml = data.decode("utf-8", errors="replace")
        if not isinstance(xml, str) or not xml.strip():
            raise ToolError("Pass junit_path or junit_xml.")
        return summarize(client.request("POST", f"{base_path}/verifications/{_segment(verification_id)}/test-results",
                                        {"junit_xml": xml}))
    if name == "get_verification":
        verification_id = args.get("verification_id")
        if not isinstance(verification_id, str) or not verification_id:
            raise ToolError("verification_id is required.")
        return summarize(client.request("GET", f"{base_path}/verifications/{_segment(verification_id)}"))
    raise ToolError(f"Unknown tool {name}.")


# --- MCP over stdio (JSON-RPC 2.0, one message per line) --------------------------------------------

def handle(message: dict[str, Any], client_factory: Callable[[], Client], **tool_options: Any) -> dict[str, Any] | None:
    method, request_id = message.get("method"), message.get("id")
    if request_id is None:  # a notification, e.g. notifications/initialized: never answered
        return None
    if method == "initialize":
        asked = (message.get("params") or {}).get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        result: Any = {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": SERVER,
                       "instructions": ("Call validate_changes before telling the user a change is finished. "
                                        "Only DIA's verdict counts as independent verification.")}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = message.get("params") or {}
        try:
            payload = call_tool(params.get("name", ""), params.get("arguments") or {}, client_factory(), **tool_options)
            result = {"content": [{"type": "text", "text": json.dumps(payload, indent=1)}], "structuredContent": payload,
                      "isError": False}
        except ToolError as exc:
            result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(stdin: Any = sys.stdin, stdout: Any = sys.stdout) -> None:
    factory = lambda: Client(os.environ.get("DIA_URL"), os.environ.get("DIA_TOKEN"))  # noqa: E731
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply: dict[str, Any] | None = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = handle(message, factory) if isinstance(message, dict) else {
                "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
