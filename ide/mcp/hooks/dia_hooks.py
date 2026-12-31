#!/usr/bin/env python3
"""Optional Claude Code hooks for the Developer Assistant MCP server (see ../README.md).

    dia_hooks.py pre-edit        PreToolUse: pauses the first code edit of a session once when test_readiness was
                                 not called, so Claude checks for tests before it changes code.
    dia_hooks.py session-start   SessionStart: tells Claude the catch-up, API change and work-log tools exist.
    dia_hooks.py stop            Stop: when code was edited after the last work-log entry of this session,
                                 asks Claude once to call record_work_log before it stops.

Reads the hook's JSON on stdin and prints the hook's JSON on stdout (Claude Code hooks reference:
https://code.claude.com/docs/en/hooks). Never fails the session: on any error it prints nothing and exits 0.
The server name defaults to ``developer-assistant``; set DIA_MCP_SERVER if you registered it under another name.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from typing import Any, Iterator

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# Files whose behavior tests describe. Anything else (documents, configuration, styles, data) is never paused.
CODE = re.compile(r"\.(php|py|[cm]?[jt]sx?|vue|svelte|go|rb|java|kt|cs|rs|swift|scala|c|cc|cpp|h|hpp)$", re.IGNORECASE)
TEST = re.compile(r"(^|/)(tests?|spec|specs|__tests__|e2e|cypress)/|(^|/)test_[^/]*$|_(test|spec)\.[^/.]+$|\.(test|spec)\.[^/]+$"
                  r"|Tests?\.(php|java|kt|cs|swift)$")
CONFIG = re.compile(r"(^|/)([^/]+\.config\.[cm]?[jt]s|\.[^/]*rc\.[cm]?js|config/[^/]+\.php)$")


def _tool(name: str) -> str:
    return f"mcp__{os.environ.get('DIA_MCP_SERVER', 'developer-assistant')}__{name}"


def session_start() -> dict[str, Any]:
    # Factual wording: the hooks reference warns that imperative, system-style text can look like prompt injection.
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": (
        f"Developer Assistant MCP tools are available in this project. {_tool('get_reentry_brief')} returns what "
        "changed since the user was last on the project; it fits requests to catch up. "
        f"{_tool('get_api_changes')} returns what changed in the APIs this project uses; it fits the moment before code "
        "that calls an API is changed, and the moment before that work is reported as done. "
        f"{_tool('record_work_log')} records one work-log entry when a task that changed code is finished.")}}


def _tool_uses(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        if value.get("type") == "tool_use" and isinstance(value.get("name"), str):
            yield value
        for child in value.values():
            yield from _tool_uses(child)
    elif isinstance(value, list):
        for child in value:
            yield from _tool_uses(child)


def needs_work_log(transcript: str) -> bool:
    """True when the last code edit of the session comes after the last record_work_log call (or there is none)."""
    record = _tool("record_work_log")
    last_edit = last_record = -1
    seen: set[str] = set()
    with open(transcript, encoding="utf-8", errors="replace") as lines:
        for index, line in enumerate(lines):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            for use in _tool_uses(entry):
                if use.get("id") in seen:  # a tool call can be logged more than once
                    continue
                seen.add(str(use.get("id")))
                if use["name"] in EDIT_TOOLS:
                    last_edit = index
                elif use["name"] == record:
                    last_record = index
    return last_edit > last_record


def stop(event: dict[str, Any]) -> dict[str, Any] | None:
    if event.get("stop_hook_active"):  # already continuing because of a Stop hook: ask only once
        return None
    transcript = event.get("transcript_path")
    if not isinstance(transcript, str) or not os.path.isfile(transcript) or not needs_work_log(transcript):
        return None
    return {"decision": "block", "reason": (
        f"Code was changed since the last work-log entry. Call {_tool('record_work_log')} once with the goal, what "
        "you did, decisions, what you tried and dropped, what is still open, verification ids and commits, then "
        "finish. If the change is not finished or the user asked not to record it, say so and finish.")}


def _called(transcript: Any, tool: str) -> bool:
    if not isinstance(transcript, str) or not os.path.isfile(transcript):
        return False
    with open(transcript, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if tool in line:   # cheap check first: a transcript can be long
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if any(use["name"] == tool for use in _tool_uses(entry)):
                    return True
    return False


def _first_time(session: str) -> bool:
    """True once per session. The marker is an empty file in the user's temporary folder; when it cannot be
    written the answer is False, so a broken folder never blocks an edit twice."""
    name = "dia-pre-edit-" + hashlib.sha256(session.encode()).hexdigest()[:32]
    try:
        os.close(os.open(os.path.join(tempfile.gettempdir(), name), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except OSError:
        return False
    return True


def pre_edit(event: dict[str, Any]) -> dict[str, Any] | None:
    values = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    path = str(values.get("file_path") or values.get("notebook_path") or "").replace("\\", "/")
    root = str(event.get("cwd") or "").replace("\\", "/").rstrip("/")
    if root and path.startswith(root + "/"):   # a project kept in a folder named "test" is not a test
        path = path[len(root) + 1:]
    session = event.get("session_id")
    if event.get("tool_name") not in EDIT_TOOLS or not isinstance(session, str) or not session:
        return None
    if not CODE.search(path) or TEST.search(path) or CONFIG.search(path):
        return None
    tool = _tool("test_readiness")
    if _called(event.get("transcript_path"), tool) or not _first_time(session):
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": (
        f"Not edited yet: this session has not checked whether tests cover the code. {tool} answers that for the files you "
        "plan to change. If it finds none, ask the user whether they want tests written first. This pause happens once "
        "per session: when the tool is unavailable or the user already decided, repeat the edit.")}}


def main(argv: list[str]) -> int:
    try:
        event = json.load(sys.stdin) if not sys.stdin.isatty() else {}
        if not isinstance(event, dict):
            event = {}
        mode = argv[1] if len(argv) > 1 else ""
        output = (session_start() if mode == "session-start" else stop(event) if mode == "stop"
                  else pre_edit(event) if mode == "pre-edit" else None)
    except Exception:  # noqa: BLE001 — a reminder must never break the session
        output = None
    if output:
        sys.stdout.write(json.dumps(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
