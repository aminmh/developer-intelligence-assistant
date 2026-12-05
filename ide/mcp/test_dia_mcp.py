"""Developer Assistant MCP server.

Contract: .archcore/regression/agent-change-verification.spec.md, clauses 20-21.
Run: python3 -m unittest ide/mcp/test_dia_mcp.py
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).parent))
import dia_mcp  # noqa: E402

VER = "ver_" + "a" * 32


class Stub:
    """The Developer Assistant IDE API: project matching and verifications."""

    def __init__(self):
        self.requests: list[dict] = []
        self.states = ["pending", "running", "done"]
        self.findings = [{"effect": "blocks", "severity": "blocker", "category": "api_compatibility",
                          "summary": f"finding {i}", "evidence": [{"type": "contract_diff", "operation": "GET /a",
                                                                   "pointer": "/x", "ignored": "x"}] * 3}
                         for i in range(25)]
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence
                pass

            def do_POST(self):  # noqa: N802
                self.do_GET()

            def do_GET(self):  # noqa: N802
                url = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                stub.requests.append({"method": self.command, "path": url.path, "auth": self.headers.get("Authorization"),
                                      "query": {k: v[0] for k, v in parse_qs(url.query).items()},
                                      "body": json.loads(self.rfile.read(length)) if length else None})
                remote = parse_qs(url.query).get("remote", [""])[0]
                if url.path == "/api/ide/projects/match":
                    body, status = {"projects": ["shop"] if "acme/shop" in remote else ["a", "b"]}, 200
                elif not url.path.startswith("/api/ide/projects/shop/"):
                    body, status = {"detail": "Project access denied."}, 403
                elif url.path.endswith("/impact-predictions"):
                    body, status = {"prediction_id": "prd_1", "revision_id": "rev_wt", "seeds": ["A::b"],
                                    "impacted": [{"fqn": f"C{i}::d"} for i in range(60)], "routes": [],
                                    "tests": [{"fqn": "T::t"}], "coverage": "complete"}, 201
                elif url.path.endswith("/test-results"):
                    body, status = {**stub.verification("done"), "tests": {"state": "failed"}}, 200
                elif url.path.endswith("/verifications") and self.command == "POST":
                    body, status = stub.verification("pending"), 202
                elif "/verifications/" in url.path:
                    state = stub.states.pop(0) if len(stub.states) > 1 else stub.states[0]
                    body, status = stub.verification(state), 200
                else:
                    body, status = {"detail": "Project access denied."}, 403
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def verification(self, state):
        done = state == "done"
        return {"verification_id": VER, "state": state, "verdict": "block" if done else "incomplete",
                "reasons": ["blocking_findings"] if done else ["check_running"], "findings": self.findings if done else [],
                "findings_total": 25 if done else 0, "unverified": [{"name": "replay", "reason": "No replay ran."}],
                "scope": {"outside_intent": [{"fqn": "App\\X::y"}] * 30, "predicted_untouched": []},
                "tests": {"state": "not_run", "to_run": [], "results": None}}

    def close(self):
        self.server.shutdown()


class McpServerTest(unittest.TestCase):
    def setUp(self):
        self.stub = Stub()
        self.client = dia_mcp.Client(self.stub.url, "ide_secret")
        self.addCleanup(self.stub.close)

    def call(self, name, args, remote=lambda: None):
        message = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": args}}
        return dia_mcp.handle(message, lambda: self.client, remote=remote, sleep=lambda _s: None)["result"]

    def test_protocol_handshake_and_tool_list(self):
        init = dia_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                               "params": {"protocolVersion": "2024-11-05"}}, lambda: self.client)
        self.assertEqual(init["result"]["protocolVersion"], "2024-11-05")
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertIsNone(dia_mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, lambda: self.client))
        names = [t["name"] for t in dia_mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                                                   lambda: self.client)["result"]["tools"]]
        self.assertEqual(names, ["validate_changes", "get_impact", "submit_test_results", "get_verification"])
        unknown = dia_mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "resources/list"}, lambda: self.client)
        self.assertEqual(unknown["error"]["code"], -32601)

    def test_validate_changes_waits_for_the_verdict_and_caps_output(self):
        result = self.call("validate_changes", {"project": "shop", "intent": {"contract": "none"}})
        self.assertFalse(result["isError"])
        verdict = result["structuredContent"]
        self.assertEqual(verdict["verdict"], "block")
        # Clause 20: at most 20 findings, most severe first as the server sent them, with trimmed evidence.
        self.assertEqual(len(verdict["findings"]), 20)
        self.assertEqual(verdict["findings_total"], 25)
        self.assertEqual(len(verdict["findings"][0]["evidence"]), 2)
        self.assertNotIn("ignored", verdict["findings"][0]["evidence"][0])
        self.assertEqual(len(verdict["outside_intent"]), 20)
        self.assertEqual(verdict["unverified"], ["replay: No replay ran."])
        post = self.stub.requests[0]
        self.assertEqual((post["method"], post["path"]), ("POST", "/api/ide/projects/shop/verifications"))
        self.assertEqual(post["body"], {"intent": {"contract": "none"}})
        self.assertEqual(post["auth"], "Bearer ide_secret")
        self.assertEqual(len(self.stub.requests), 4)  # create, then polls while pending and running, until done

    def test_project_from_git_remote(self):
        self.call("get_verification", {"verification_id": VER}, remote=lambda: "git@github.com:acme/shop.git")
        self.assertEqual(self.stub.requests[0]["path"], "/api/ide/projects/match")
        self.assertEqual(self.stub.requests[1]["path"], f"/api/ide/projects/shop/verifications/{VER}")
        ambiguous = self.call("get_verification", {"verification_id": VER}, remote=lambda: "https://x/other.git")
        self.assertTrue(ambiguous["isError"])
        self.assertIn("matches 2 projects", ambiguous["content"][0]["text"])

    def test_errors_reach_the_agent_as_tool_errors(self):
        denied = self.call("get_verification", {"project": "shop/../x", "verification_id": VER})
        self.assertTrue(denied["isError"])
        self.assertIn("403", denied["content"][0]["text"])
        self.assertEqual(self.stub.requests[-1]["path"], f"/api/ide/projects/shop%2F..%2Fx/verifications/{VER}")
        missing = dia_mcp.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                  "params": {"name": "validate_changes", "arguments": {}}},
                                 lambda: dia_mcp.Client(None, None))["result"]
        self.assertTrue(missing["isError"])
        self.assertIn("DIA_URL", missing["content"][0]["text"])

    def test_get_impact_and_submit_test_results(self):
        impact = self.call("get_impact", {"project": "shop", "paths": ["src/Order.php"]})["structuredContent"]
        self.assertEqual((impact["prediction_id"], impact["impacted_total"], len(impact["impacted"])), ("prd_1", 60, 40))
        self.assertEqual(self.stub.requests[-1]["body"], {"paths": ["src/Order.php"]})
        self.assertTrue(self.call("get_impact", {"project": "shop"})["isError"])
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False) as handle:
            handle.write("<testsuite><testcase name='t'/></testsuite>")
        result = self.call("submit_test_results", {"project": "shop", "verification_id": VER, "junit_path": handle.name})
        self.assertEqual(result["structuredContent"]["tests"], {"state": "failed"})
        self.assertEqual(self.stub.requests[-1]["path"], f"/api/ide/projects/shop/verifications/{VER}/test-results")
        self.assertIn("<testcase", self.stub.requests[-1]["body"]["junit_xml"])
        missing = self.call("submit_test_results", {"project": "shop", "verification_id": VER, "junit_path": "/no/such.xml"})
        self.assertTrue(missing["isError"])

    def test_stdio_loop_answers_requests_only(self):
        lines = "\n".join([json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                           json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}), "not json", ""])
        out = io.StringIO()
        dia_mcp.serve(io.StringIO(lines), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r.get("id") for r in replies], [1, None])
        self.assertEqual(replies[1]["error"]["code"], -32700)

    def test_runs_as_a_script(self):
        script = Path(dia_mcp.__file__)
        done = subprocess.run([sys.executable, str(script)], input=json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n", capture_output=True, text=True, timeout=20)
        self.assertEqual(json.loads(done.stdout)["result"]["tools"][0]["name"], "validate_changes")


if __name__ == "__main__":
    unittest.main()
