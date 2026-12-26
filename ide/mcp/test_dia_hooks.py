"""Optional Claude Code hooks (ide/mcp/hooks/dia_hooks.py). Run: python3 -m unittest ide/mcp/test_dia_hooks.py"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parent / "hooks" / "dia_hooks.py"
RECORD = "mcp__developer-assistant__record_work_log"


def _use(name: str, use_id: str) -> str:
    return json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "x"}, {"type": "tool_use", "id": use_id, "name": name, "input": {}}]}})


class HooksTest(unittest.TestCase):
    def run_hook(self, mode: str, event: dict | None = None, env: dict | None = None) -> str:
        return subprocess.run([sys.executable, str(SCRIPT), mode], input=json.dumps(event or {}), text=True,
                              capture_output=True, check=True, env={**os.environ, **(env or {})}).stdout

    def transcript(self, *lines: str) -> str:
        handle = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        handle.write("\n".join(lines) + "\n")
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_session_start_adds_context_in_the_documented_shape(self):
        out = json.loads(self.run_hook("session-start"))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("mcp__developer-assistant__get_reentry_brief", out["hookSpecificOutput"]["additionalContext"])
        self.assertIn("mcp__developer-assistant__get_api_changes", out["hookSpecificOutput"]["additionalContext"])
        renamed = json.loads(self.run_hook("session-start", env={"DIA_MCP_SERVER": "dia"}))
        self.assertIn("mcp__dia__record_work_log", renamed["hookSpecificOutput"]["additionalContext"])

    def test_stop_asks_once_when_code_changed_after_the_last_entry(self):
        path = self.transcript(_use("Read", "t1"), _use("Edit", "t2"), "not json")
        blocked = json.loads(self.run_hook("stop", {"transcript_path": path, "stop_hook_active": False}))
        self.assertEqual(blocked["decision"], "block")
        self.assertIn(RECORD, blocked["reason"])
        self.assertEqual(self.run_hook("stop", {"transcript_path": path, "stop_hook_active": True}), "")

    def test_stop_passes_when_logged_after_the_edit_or_nothing_changed(self):
        logged = self.transcript(_use("Write", "t1"), _use(RECORD, "t2"))
        self.assertEqual(self.run_hook("stop", {"transcript_path": logged}), "")
        edited_again = self.transcript(_use("Write", "t1"), _use(RECORD, "t2"), _use("MultiEdit", "t3"))
        self.assertIn("block", self.run_hook("stop", {"transcript_path": edited_again}))
        read_only = self.transcript(_use("Read", "t1"), _use("Bash", "t2"))
        self.assertEqual(self.run_hook("stop", {"transcript_path": read_only}), "")

    def test_bad_input_never_fails_the_session(self):
        self.assertEqual(self.run_hook("stop", {"transcript_path": "/no/such/file"}), "")
        result = subprocess.run([sys.executable, str(SCRIPT), "stop"], input="not json", text=True, capture_output=True)
        self.assertEqual((result.returncode, result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
