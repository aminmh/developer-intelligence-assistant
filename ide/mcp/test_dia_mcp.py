"""Developer Assistant MCP server.

Contract: .archcore/regression/agent-change-verification.spec.md, clauses 20-21.
Run: python3 -m unittest ide/mcp/test_dia_mcp.py
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).parent))
import dia_mcp  # noqa: E402

VER = "ver_" + "a" * 32
CS1, CV1, CA1 = "cs_" + "1" * 32, "cv_" + "1" * 32, "ca_" + "1" * 32
CS2, CV2 = "cs_" + "2" * 32, "cv_" + "2" * 32

UI_MAP = {
    "revision_id": "rev_web", "framework": "vue", "version": "^3.4.0", "app_root": "", "apps": [{"root": ""}, {"root": "admin"}],
    "routes": [{"path": "/", "component": "Shell", "component_id": "c#Shell", "file": "src/Shell.vue", "lazy": False},
               {"path": "/orders/:id", "component": "Detail", "component_id": "d#Detail", "file": "src/Detail.vue", "lazy": True}],
    "components": [
        {"id": "a#OrdersPage", "name": "OrdersPage", "kind": "vue", "file": "src/OrdersPage.vue", "line": 1,
         "uses": ["b#OrderRow"], "stores": ["s#useOrders"], "http_calls": [], "via_imports": [0]},
        {"id": "b#OrderRow", "name": "OrderRow", "kind": "vue", "file": "src/OrderRow.vue", "line": 1, "uses": [],
         "stores": [], "http_calls": [1], "via_imports": []},
        {"id": "c#Shell", "name": "Shell", "kind": "vue", "file": "src/Shell.vue", "line": 1, "uses": ["a#OrdersPage"],
         "stores": [], "http_calls": [], "via_imports": []},
        {"id": "d#Detail", "name": "Detail", "kind": "vue", "file": "src/Detail.vue", "line": 1, "uses": [], "stores": [],
         "http_calls": [2], "via_imports": []},
    ],
    "stores": [{"id": "s#useOrders", "name": "useOrders", "kind": "pinia", "file": "src/stores/orders.ts", "line": 3}],
    "http_calls": [{"method": "GET", "url": "/api/orders", "raw": "'/api/orders'", "file": "src/api.ts", "line": 4, "symbol": "list"},
                   {"method": "DELETE", "url": "/api/orders/{id}", "raw": "x", "file": "src/OrderRow.vue", "line": 9, "symbol": "remove"},
                   {"method": "GET", "url": None, "raw": "buildUrl(id)", "file": "src/Detail.vue", "line": 12, "symbol": "load"}],
    "models": [], "notes": ["1 HTTP call(s) build their address at run time and have no path template."],
}
OPERATIONS = {CV1: [{"operation": "GET /orders", "method": "GET", "path": "/orders", "operation_id": "listOrders",
                     "summary": "List orders", "tags": ["orders"], "deprecated": False},
                    {"operation": "DELETE /orders/{id}", "method": "DELETE", "path": "/orders/{id}", "operation_id": None,
                     "summary": "", "tags": ["orders"], "deprecated": True}],
              CV2: [{"operation": "GET /health", "method": "GET", "path": "/health", "operation_id": None, "summary": "Health",
                     "tags": [], "deprecated": False}]}


class Stub:
    """The Developer Assistant IDE API: project matching and verifications."""

    def __init__(self):
        self.requests: list[dict] = []
        self.impacted_routes: list[dict] = []
        self.route_callers: tuple[dict, int] = ({"front_ends": []}, 200)
        self.reply: dict | None = None      # a test tool's answer, when a test sets one
        self.handoff: tuple | None = None   # (body, status) for handoff and work-log routes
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
                known = stub.knowledge(self.command, url.path, {k: v[0] for k, v in parse_qs(url.query).items()})
                if known is not None:
                    body, status = known
                elif url.path == "/api/ide/projects/match":
                    body, status = {"projects": ["shop"] if "acme/shop" in remote else ["a", "b"]}, 200
                elif not url.path.startswith("/api/ide/projects/shop/"):
                    body, status = {"detail": "Project access denied."}, 403
                elif any(part in url.path for part in ("/context", "/reentry-brief", "/handoff-notes", "/work-log")):
                    body, status = stub.handoff or ({"ok": True}, 200)
                elif "/test-tools/" in url.path:
                    body, status = stub.reply or {"state": "done", "tool": url.path.rsplit("/", 1)[1], "project_id": "shop"}, 200
                elif url.path.endswith("/impact-predictions"):
                    body, status = {"prediction_id": "prd_1", "revision_id": "rev_wt", "seeds": ["A::b"],
                                    "impacted": [{"fqn": f"C{i}::d"} for i in range(60)], "routes": stub.impacted_routes,
                                    "tests": [{"fqn": "T::t"}], "coverage": "complete"}, 201
                elif url.path.endswith("/route-callers"):
                    body, status = stub.route_callers(stub.requests[-1]["body"]) if callable(stub.route_callers) else stub.route_callers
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

    def knowledge(self, method, path, query):
        """The read-only project-knowledge routes; None for any other path."""
        shop = "/api/ide/projects/shop"
        if path == f"{shop}/ui-map":
            return UI_MAP, 200
        if path == f"{shop}/contracts":
            return {"attachments": [{"source_id": CS1, "role": "consumer", "attachment_id": CA1,
                                     "source": {"name": "Shop API", "project_id": "backend"},
                                     "resolved_version": {"version_id": CV1}}],
                    "sources": [{"source_id": CS2, "name": "Status", "current_version": {"version_id": CV2}},
                                {"source_id": "cs_" + "3" * 32, "name": "Empty", "current_version": None}]}, 200
        for source, version in ((CS1, CV1), (CS2, CV2)):
            base = f"/api/ide/contracts/sources/{source}/versions/{version}"
            if path == base:
                return {"version": {"title": "API", "api_version": "1", "base_paths": ["/api"], "operations": OPERATIONS[version]}}, 200
            if path == f"{base}/operation":
                key = f"{query.get('method', '').upper()} {query.get('path')}"
                if any(op["operation"] == key for op in OPERATIONS[version]):
                    return {"operation": {"operation": key, "contract": source, "parameters": [], "schemas": {"Order": {}}}}, 200
                return {"detail": "No such operation."}, 404
            if path == f"{base}/generate" and method == "POST":
                return {"target": "vue", "base_url": "/api", "operations": 1, "notes": [],
                        "files": [{"path": "models.ts", "content": "export interface Order {}\n"},
                                  {"path": "client.ts", "content": "x" * 500}]}, 200
        if path == f"{shop}/contracts/attachments/{CA1}/conformance":
            return {"check": "consumer", "available": True, "revision_id": "rev_web", "version": {"version_id": CV1},
                    "summary": {"errors": 25, "warnings": 0, "info": 0}, "coverage": {"requests_total": 3},
                    "findings": [{"severity": "error", "code": "unknown_operation", "message": f"m{i}", "operation": None,
                                  "location": {"file": "src/api.ts", "line": i}, "evidence": {"x": 1}} for i in range(25)],
                    "notes": []}, 200
        if path == f"{shop}/screens-setup":
            return getattr(self, "screen_status", {"available": True, "reason": None, "window_hours": 24, "views": 0,
                                                   "named": 0, "with_fcp": 0, "last_seen": None,
                                                   "untagged": [{"backend_project_id": "shop-api", "views": 12}]}), 200
        if path == f"{shop}/live-setup":
            if not query.get("backend"):
                return {"detail": "Name the back end that serves this front end: one of shop-api.", "candidates": ["shop-api"]}, 409
            return {"frontend": "shop", "backend": {"project_id": "shop-api", "how_found": "named", "kind": "laravel"},
                    "projects": [{"role": "frontend", "project_id": "shop", "commit_sha": "a" * 40, "framework": "vue",
                                  "files": ["src/router/index.ts", "src/router/indexr-screens.ts", "index.html"],
                                  "diff": "diff --git a/index.html b/index.html\n"},
                                 {"role": "backend", "project_id": "shop-api", "commit_sha": "b" * 40, "framework": "laravel",
                                  "files": [".env.example", "composer.json"], "diff": "diff --git a/composer.json b/composer.json\n"}],
                    "commands": ["composer update aminmh/developer-assistant-otel-laravel", "php artisan config:clear"],
                    "env": {"file": ".env", "lines": ["INDEXER_OTEL_BROWSER=true", "INDEXER_OTEL_BROWSER_PROJECT_ID=shop"]},
                    "manual": ["Set the /_indexer target in vite.config.ts to the back end's local address."],
                    "notes": ["The relay uses the back end's runtime telemetry settings."]}, 200
        if path == f"{shop}/components/impact":
            return {"source": "ui_map", "component": {"id": "b#OrderRow", "name": "OrderRow", "file": "src/OrderRow.vue"},
                    "screens": ["/"], "requests": [{"request": "GET /api/orders/{id}", "file": "src/api.ts", "line": 4}],
                    "operations": [{"operation": "GET /orders/{id}", "contract": "Shop", "requests": ["GET /api/orders/{id}"]}]}, 200
        if path == f"{shop}/selection":
            return {"selection": getattr(self, "selection", None)}, 200
        if path == f"{shop}/request-evidence":
            return {"back_ends": [{"project_id": "shop-api", "request": {"queries": 40}, "asked": query}] if query["at"] == "5" else [], "hidden": 0}, 200
        if path == f"{shop}/request-handlers":
            return {"hidden": 0, "back_ends": [
                {"project_id": "old", "available": False, "reason": "Not indexed."},
                {"project_id": "shop-api", "available": True, "handlers": {"DELETE /api/orders/{id}": [
                    {"handler": "OrderController@destroy", "file": "app/OrderController.php", "line": 31, "route": "x"}]}}]}, 200
        if path == f"{shop}/existing":
            return {"revision_id": "rev_web", "query_words": ["detail", "order"], "matches_total": 30,
                    "matches": [{"kind": "component", "name": f"C{i}", "file": f"src/C{i}.vue", "line": 1, "score": 30 - i,
                                 "matched": ["order"]} for i in range(30)]}, 200
        if path == f"{shop}/quality-reports/latest":
            return {"report_id": "qr_2", "created_at": "2026-12-08T10:00:00Z", "revision_id": "rev_web", "commit_sha": "a" * 40,
                    "overall_score": 74, "categories": {
                        "security": {"assessed": True, "score": 55, "reason": "Raw HTML rendering. " * 40, "evidence_ids": ["e1"]},
                        "testing": {"assessed": False, "score": None, "reason": "No test results."}},
                    "findings": [{"category": "security", "rule": f"r{i}", "severity": ["info", "error", "warning"][i % 3],
                                  "file": "src/a.vue", "line": i, "message": f"m{i}", "evidence_id": f"e{i}"} for i in range(30)]}, 200
        if path == f"{shop}/quality-reports/qr_missing":
            return {"detail": "Assessment report was not found."}, 404
        if path == f"{shop}/events":
            return {"events": [row for row in getattr(self, "events", []) if row["seq"] > int(query["after"])],
                    "latest_seq": max([row["seq"] for row in getattr(self, "events", [])] + [int(query["after"])])}, 200
        if path.startswith(f"{shop}/events/") and method == "GET":
            return getattr(self, "details", {}).get(path.rsplit("/", 1)[1], ({"detail": "Its code could not be read."}, 502))
        if path == f"{shop}/api-handler":
            return self.handler, 200
        if path == f"{shop}/contracts/consumers" and query.get("field"):
            return {"method": query.get("method"), "path": query.get("path"), "field": query["field"], "sources": [],
                    "consumers": [{"project_id": "web", "contract": "Shop API", "available": True, "operation": "GET /orders",
                                   "calls": [], "calls_total": 2, "field": query["field"], "routes": ["/", "/orders"],
                                   "routes_from_direct_calls": ["/orders"],
                                   "components": [{"name": "OrdersPage", "file": "a.vue", "fields_read": ["items[].total"]},
                                                  {"name": "Legacy", "file": "l.vue", "fields_unknown": True}]}]}, 200
        if path == f"{shop}/contracts/consumers":
            return {"method": query.get("method"), "path": query.get("path"), "sources": [{"name": "Shop API"}],
                    "consumers": [{"project_id": "web", "contract": "Shop API", "available": True, "operation": "GET /orders",
                                   "calls": [{"file": "a.ts", "line": i, "request": "GET /api/orders"} for i in range(30)],
                                   "calls_total": 30, "routes": ["/", "/orders"], "routes_from_direct_calls": ["/orders"],
                                   "components": [{"name": "OrdersPage", "file": "a.vue"},
                                                  {"name": "Profile", "file": "p.vue", "through_imports": True}]},
                                  {"project_id": "mobile", "contract": "Shop API", "available": False,
                                   "reason": "The project has no indexed revision yet.", "calls": [], "components": [], "routes": []}],
                    "note": "Only consumer projects you can read are listed."}, 200
        return None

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
        self.assertEqual(names, ["validate_changes", "get_impact", "submit_test_results", "get_verification",
                                 "test_targets", "test_changes", "test_verification", "upload_test_report", "api_fixtures",
                                 "get_quality_report", "setup_live_screens", "get_live_screens_status",
                                 "get_component_impact", "get_selected_component",
                                 "find_existing_implementation", "get_ui_map",
                                 "get_component", "list_api_operations", "get_api_operation", "check_api_contract",
                                 "get_api_consumers", "get_api_changes", "get_api_handler",
                                 "generate_api_client", "get_project_context",
                                 "get_reentry_brief", "get_handoff_notes", "save_handoff_draft", "record_work_log",
                                 "get_work_log"])
        self.assertIn("get_api_consumers", init["result"]["instructions"])
        self.assertIn("get_selected_component", init["result"]["instructions"])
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

    # --- project knowledge -------------------------------------------------------------------------------

    def data(self, name, args):
        result = self.call(name, {"project": "shop", **args})
        self.assertFalse(result["isError"], result["content"][0]["text"])
        return result["structuredContent"]

    def error(self, name, args):
        result = self.call(name, {"project": "shop", **args})
        self.assertTrue(result["isError"])
        return result["content"][0]["text"]

    def test_ui_map_overview_and_search(self):
        overview = self.data("get_ui_map", {})
        self.assertEqual((overview["framework"], overview["revision_id"], overview["other_apps"]), ("vue", "rev_web", ["admin"]))
        self.assertEqual(overview["totals"], {"routes": 2, "components": 4, "stores": 1, "requests": 3, "models": 0})
        self.assertEqual(overview["routes"][1], {"path": "/orders/:id", "component": "Detail", "file": "src/Detail.vue", "lazy": True})
        self.assertEqual(overview["components"][0], {"name": "OrdersPage", "file": "src/OrdersPage.vue"})
        self.assertIn("build their address at run time", overview["notes"][0])
        self.data("get_ui_map", {"app": "apps/admin"})
        self.assertEqual(self.stub.requests[-1]["query"], {"app": "apps/admin"})
        self.data("get_component", {"name": "detail", "app": "apps/admin"})
        self.assertEqual(self.stub.requests[-1]["query"], {"app": "apps/admin"})
        searched = self.data("get_ui_map", {"search": "ordersp", "revision": "rev_" + "9" * 32})
        self.assertEqual(searched["components_matched"], 1)
        page = searched["components"][0]
        self.assertEqual(page["uses"], [{"name": "OrderRow", "file": "src/OrderRow.vue"}])
        self.assertEqual(page["used_by"], [{"name": "Shell", "file": "src/Shell.vue"}])
        self.assertEqual(page["stores"], [{"name": "useOrders", "kind": "pinia", "file": "src/stores/orders.ts"}])
        self.assertEqual(page["requests"], [{"request": "GET /api/orders", "file": "src/api.ts", "line": 4, "symbol": "list",
                                             "through_imports": True}])
        self.assertEqual(self.stub.requests[-1]["query"], {"revision_id": "rev_" + "9" * 32})

    def test_component_by_name_or_file(self):
        detail = self.data("get_component", {"name": "detail"})["components"][0]
        self.assertEqual(detail["rendered_at_routes"], ["/orders/:id"])
        self.assertEqual(detail["requests"], [{"request": "GET (built at run time: buildUrl(id))", "file": "src/Detail.vue",
                                               "line": 12, "symbol": "load"}])
        self.assertEqual(self.data("get_component", {"name": "OrderRow.vue"})["components"][0]["name"], "OrderRow")
        self.assertIn("Close: OrdersPage", self.error("get_component", {"name": "Orders"}))
        self.assertIn("Name the component", self.error("get_component", {"name": " "}))

    def test_operations_of_every_contract_with_a_valid_version(self):
        listed = self.data("list_api_operations", {})["contracts"]
        self.assertEqual([(c["contract"], c["role"], c["owner_project"]) for c in listed],
                         [("Shop API", "consumer", "backend"), ("Status", "owner", "shop")])   # "Empty" has no version
        self.assertEqual(listed[0]["operations"][1], {"operation": "DELETE /orders/{id}", "deprecated": True})
        searched = self.data("list_api_operations", {"search": "listorders"})["contracts"]
        self.assertEqual([len(c["operations"]) for c in searched], [1, 0])
        self.assertEqual(len(self.data("list_api_operations", {"contract": "status"})["contracts"]), 1)
        self.assertIn("no contract named 'nope'", self.error("list_api_operations", {"contract": "nope"}))

    def test_one_operation_is_looked_up_across_contracts(self):
        found = self.data("get_api_operation", {"method": "GET", "path": "/health"})
        self.assertEqual((found["operation"], found["role"], found["schemas"]), ("GET /health", "owner", {"Order": {}}))
        self.assertEqual(self.stub.requests[-1]["query"], {"method": "GET", "path": "/health"})
        self.assertIn("No contract of this project defines GET /nothing",
                      self.error("get_api_operation", {"method": "GET", "path": "/nothing"}))

    def test_conformance_reads_attachments_only_and_caps_findings(self):
        reports = self.data("check_api_contract", {})["reports"]
        self.assertEqual(len(reports), 1)
        self.assertEqual((reports[0]["contract"], reports[0]["check"], reports[0]["findings_total"]), ("Shop API", "consumer", 25))
        self.assertEqual(len(reports[0]["findings"]), 20)
        self.assertNotIn("evidence", reports[0]["findings"][0])
        self.assertEqual(self.data("check_api_contract", {"contract": "Status"})["reports"], [])

    def test_consumers_name_the_operation_and_optionally_the_contract(self):
        answer = self.data("get_api_consumers", {"method": "GET", "path": "/orders", "contract": "Shop API"})
        self.assertEqual(answer["operation"], "GET /orders")
        consumer = answer["consumers"][0]
        self.assertEqual((consumer["project_id"], consumer["calls_total"], len(consumer["calls"])), ("web", 30, 20))
        self.assertEqual(consumer["components_calling"], [{"name": "OrdersPage", "file": "a.vue"}])
        self.assertEqual(consumer["components_importing"], [{"name": "Profile", "file": "p.vue"}])
        self.assertEqual((consumer["screens"], consumer["screens_through_imports"]), (["/orders"], ["/"]))
        self.assertIn("may never make it", consumer["note"])
        self.assertEqual(answer["consumers"][1], {"project_id": "mobile", "contract": "Shop API", "available": False,
                                                  "reason": "The project has no indexed revision yet."})
        self.assertEqual(self.stub.requests[-1]["query"], {"method": "GET", "path": "/orders", "source_id": CS1})
        self.assertIn("method and path", self.error("get_api_consumers", {"method": "GET"}))

    def test_generated_code_needs_one_contract_and_is_capped(self):
        self.assertIn("several contracts", self.error("generate_api_client", {"target": "vue"}))
        generated = self.data("generate_api_client", {"target": "vue", "contract": "Shop API", "search": "orders"})
        self.assertEqual([f["path"] for f in generated["files"]], ["models.ts", "client.ts"])
        self.assertEqual(self.stub.requests[-1]["body"], {"search": "orders", "target": "vue"})
        original = dia_mcp.MAX_GENERATED_CHARS
        dia_mcp.MAX_GENERATED_CHARS = 100
        try:
            capped = self.data("generate_api_client", {"target": "vue", "contract": "Shop API"})
        finally:
            dia_mcp.MAX_GENERATED_CHARS = original
        self.assertEqual([f["path"] for f in capped["files"]], ["models.ts"])
        self.assertIn("client.ts", capped["notes"][0])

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



class ApiChangesTest(unittest.TestCase):
    setUp, call = McpServerTest.setUp, McpServerTest.call

    def data(self, args=None, name="get_api_changes"):
        result = self.call(name, {"project": "shop", **(args or {})})
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def event(self, seq, operation="GET /orders/{id}", **more):
        """One listed event, and its detail with one call in this project."""
        item = {"severity": "breaking", "code": "field_removed", "message": "customer was removed", "operation": operation}
        row = {"seq": seq, "event_id": f"ce_{seq}", "source_id": CS1, "to_version_id": CV1, "provider_project_id": "backend", "kind": "contract",
               "max_severity": "breaking", "created_at": "2026-12-25T10:00:00Z", "headline": [item], "item_count": 1, "acknowledged": False,
               "origin": {"commit_sha": "c" * 40, "branch": "main", "author": "Amin", "indexed_at": None}, **more}
        self.stub.events = [row, *getattr(self.stub, "events", [])]
        self.stub.details = {**getattr(self.stub, "details", {}), row["event_id"]: ({
            "event": {**row, "items": [item], "origin": {"author_email": "dev@example.com"}}, "contract": {"name": "Shop API"},
            "entries": [{"operation": operation, "severity": "breaking", "items": [item],
                         "calls": [{"file": "src/api.ts", "line": 4, "symbol": "load", "request": operation}]}], "notes": []}, 200)}

    def test_changes_come_newest_first_with_commit_and_calls_and_nothing_is_marked_as_seen(self):
        for seq in range(1, 26):
            self.event(seq)
        answer = self.data()
        self.assertEqual([row["event_id"] for row in answer["changes"]], [f"ce_{seq}" for seq in range(25, 5, -1)])
        self.assertEqual((answer["changes_total"], answer["cursor"], answer["older_changes_left_out"]), (25, 25, True))
        first = answer["changes"][0]
        self.assertEqual((first["kind"], first["severity"], first["final"], first["time"]), ("contract", "breaking", True, "2026-12-25T10:00:00Z"))
        self.assertEqual(first["commit"], {"commit_sha": "c" * 40, "branch": "main", "author": "Amin"})
        self.assertEqual(first["operations"][0]["calls"], [{"file": "src/api.ts", "line": 4, "symbol": "load", "request": "GET /orders/{id}"}])
        self.assertNotIn("example.com", json.dumps(answer))
        self.assertEqual({request["method"] for request in self.stub.requests}, {"GET"})      # no acknowledgement

    def test_later_changes_and_the_next_cursor(self):
        self.event(7), self.event(9)
        later = self.data({"after": 7})
        self.assertEqual(([row["event_id"] for row in later["changes"]], later["cursor"]), (["ce_9"], 9))
        self.assertEqual((self.data({"after": 9})["changes"], self.data({"after": 9})["cursor"]), ([], 9))
        self.assertTrue(self.call("get_api_changes", {"project": "shop", "after": "x"})["isError"])

    def test_one_operation_by_template_or_address_with_or_without_the_base_path(self):
        self.event(1), self.event(2, "GET /orders"), self.event(3, "DELETE /orders/{id}")
        for path in ("/orders/{id}", "/orders/42", "/api/orders/{order}", "https://shop.test/api/orders/42?x=1"):
            self.assertEqual([row["event_id"] for row in self.data({"path": path, "method": "GET"})["changes"]], ["ce_1"], path)
        self.assertEqual([row["event_id"] for row in self.data({"path": "/orders/{id}"})["changes"]], ["ce_3", "ce_1"])
        self.assertEqual(self.data({"path": "/admin/orders"})["changes"], [])      # another endpoint, not a base path
        self.assertTrue(self.call("get_api_changes", {"project": "shop", "method": "GET"})["isError"])

    def test_an_operation_beyond_the_five_listed_changes_is_found(self):
        self.event(1)
        self.stub.events[0] |= {"headline": [{"severity": "breaking", "message": "x", "operation": "GET /other"}], "item_count": 6}
        self.assertEqual(self.data({"path": "/orders/{id}"})["changes_total"], 1)

    def test_drafts_branches_and_running_reviews_are_not_final(self):
        self.event(1, kind="draft"), self.event(2, lane="feature/x"), self.event(3, kind="code", review="pending"), self.event(4, review="done")
        rows = {row["event_id"]: row for row in self.data()["changes"]}
        self.assertEqual([rows[f"ce_{seq}"]["final"] for seq in (1, 2, 3, 4)], [False, False, False, True])
        for seq, word in ((1, "draft"), (2, "feature/x"), (3, "AI review")):
            self.assertIn(word, rows[f"ce_{seq}"]["not_final_because"][0])

    def test_a_change_whose_review_found_nothing_is_withdrawn_not_listed(self):
        self.event(1), self.event(2, kind="code", review="cleared", max_severity=None, headline=[], item_count=0)
        for args in ({}, {"path": "/orders/{id}"}):
            answer = self.data(args)
            self.assertEqual(([row["event_id"] for row in answer["changes"]], answer["changes_total"], answer["cursor"]), (["ce_1"], 1, 2))
            self.assertEqual([row["event_id"] for row in answer["withdrawn"]], ["ce_2"])
            self.assertIn("no effect", answer["note"])
        self.assertEqual(self.stub.requests[0]["query"]["updates"], "1")

    def test_a_change_whose_calls_cannot_be_read_is_still_listed(self):
        self.event(1)
        self.stub.details = {}
        [row] = self.data()["changes"]
        self.assertEqual(row["changes"], [{"severity": "breaking", "code": "field_removed", "message": "customer was removed", "operation": "GET /orders/{id}"}])
        self.assertIn("could not be read", row["calls_unavailable"])

    def test_the_back_end_code_of_an_endpoint(self):
        found = {"handler": "OrderController@show", "file": "app/OrderController.php", "line": 14, "declared": "routes/api.php:3", "route": "GET /orders/{order}"}
        self.stub.handler = {"hidden": 2, "source_refused": "Source code needs a personal IDE token.", "back_ends": [
            {"project_id": "api", "matched_by": "contract", "available": True, "framework": "laravel", "commit_sha": "c" * 40, "handlers": [found]},
            {"project_id": "node", "available": False, "reason": "Its routes could not be read.", "handlers": []}]}
        answer = self.data({"method": "GET", "path": "/orders/{id}", "source": True}, "get_api_handler")
        self.assertEqual(self.stub.requests[-1]["query"], {"method": "GET", "path": "/orders/{id}", "source": "1"})
        self.assertEqual((answer["back_ends"][0]["handlers"], answer["back_ends"][0]["commit_sha"]), ([found], "c" * 40))
        self.assertEqual(answer["back_ends"][1]["reason"], "Its routes could not be read.")
        self.assertEqual((answer["back_ends_you_cannot_read"], answer["source_refused"]), (2, "Source code needs a personal IDE token."))
        self.assertTrue(self.call("get_api_handler", {"project": "shop", "method": "GET"})["isError"])


class RouteRequestsTest(unittest.TestCase):
    def test_routes_list_what_their_resolvers_and_guards_request(self):
        ui_map = {**UI_MAP, "routes": [{**UI_MAP["routes"][1], "hooks": ["canActivate", "resolve"],
                                        "http_calls": [0, 1], "http_calls_unresolved": [1]}]}
        route = dia_mcp.shape_ui_map(ui_map)["routes"][0]
        self.assertEqual(route["hooks"], ["canActivate", "resolve"])
        self.assertEqual([(row["request"], row.get("through_imports", False)) for row in route["route_requests"]],
                         [("GET /api/orders", False), ("DELETE /api/orders/{id}", True)])
        self.assertNotIn("route_requests", dia_mcp.shape_ui_map(UI_MAP)["routes"][0])   # a map before version 12


class ComponentImpactTest(unittest.TestCase):
    setUp, call, data = McpServerTest.setUp, McpServerTest.call, McpServerTest.data

    def test_get_impact_names_the_front_ends_that_call_the_routes(self):
        caller = {"project_id": "shop-web", "route": "GET /cart/total", "request": "GET /api/cart/total", "when": "now", "gone_in_newest": True,
                  "possible": False, "found_by": "parser", "files": [], "components": [], "screens": [{"path": "/cart", "app": None}]}
        self.stub.impacted_routes = [{"method": "GET", "path": "/cart/total"}, {"method": "GET", "path": "/old"}, {"method": "GET", "path": "/x"}]
        self.stub.route_callers = ({"front_ends": [{"project_id": "shop-web"}], "hidden": 0, "notes": ["n"], "routes": [
            {"route": "GET /cart/total", "status": "called", "callers": [caller]}, {"route": "GET /old", "status": "none", "callers": []}, {"route": "GET /maybe", "status": "none_in_newest", "callers": []},
            {"route": "GET /x", "status": "unchecked", "callers": []}]}, 200)
        found = self.data("get_impact", {"paths": ["src/Cart.php"]})["front_end_callers"]
        self.assertEqual((found["called"][0]["callers"][0]["when"], found["no_caller_found"], found["could_not_check"]), ("now", ["GET /old"], ["GET /x"]))
        self.assertEqual(found["not_called_by_newest_live_unknown"], ["GET /maybe"])
        self.stub.route_callers = ({"detail": "Module off."}, 404)
        impact = self.data("get_impact", {"paths": ["src/Cart.php"]})                      # an older server still gives the impact
        self.assertEqual((impact["prediction_id"], "Module off." in impact["front_end_callers"]["could_not_check"]), ("prd_1", True))
        self.stub.route_callers = ({"front_ends": [], "hidden": 0, "routes": []}, 200)
        self.assertNotIn("front_end_callers", self.data("get_impact", {"paths": ["src/Cart.php"]}))

    def test_get_impact_checks_every_route_or_names_the_rest(self):
        self.stub.impacted_routes = [{"method": "get", "path": f"/r{number}"} for number in range(120)]
        self.stub.route_callers = lambda body: ({"front_ends": [{"project_id": "web"}], "notes": ["n"], "routes": [
            {"route": f"{route['method'].upper()} {route['path']}", "status": "none", "callers": []} for route in body["routes"]]}, 200)
        impact = self.data("get_impact", {"paths": ["src/Base.php"]})
        found = impact["front_end_callers"]
        self.assertEqual([len(call["body"]["routes"]) for call in self.stub.requests if call["path"].endswith("/route-callers")], [50, 50, 20])
        self.assertEqual((len(found["no_caller_found"]), found["could_not_check"], found["notes"]), (120, [], ["n"]))
        self.assertEqual((len(impact["routes"]), impact["routes_total"]), (40, 120))
        self.stub.impacted_routes = [{"method": "GET", "path": f"/r{number}"} for number in range(230)]
        found = self.data("get_impact", {"paths": ["src/Base.php"]})["front_end_callers"]
        self.assertEqual((len(found["no_caller_found"]), len(found["could_not_check"]), found["could_not_check"][0]), (200, 30, "GET /r200"))
        self.assertIn("30 of 230 routes were not checked", found["notes"][-1])
        answer = self.stub.route_callers
        self.stub.route_callers = lambda body: ({"detail": "Too slow."}, 502) if body["routes"][0]["path"] == "/r50" else answer(body)
        found = self.data("get_impact", {"paths": ["src/Base.php"]})["front_end_callers"]
        self.assertEqual((len(found["no_caller_found"]), len(found["could_not_check"])), (50, 180))
        self.assertIn("Too slow.", found["notes"][-1])

    def test_component_impact_names_its_source(self):
        impact = self.data("get_component_impact", {"component": "OrderRow"})
        self.assertEqual(self.stub.requests[-1]["query"], {"component": "OrderRow"})
        self.assertEqual((impact["screens"], impact["operations"][0]["operation"]), (["/"], "GET /orders/{id}"))
        self.assertIn("cached UI map", impact["note"])
        self.assertTrue(self.call("get_component_impact", {"project": "shop", "component": ""})["isError"])


class SelectedComponentTest(unittest.TestCase):
    setUp, call, data = McpServerTest.setUp, McpServerTest.call, McpServerTest.data

    def test_nothing_selected_says_how_to_select(self):
        answer = self.call("get_selected_component", {"project": "shop"})
        self.assertTrue(answer["isError"])
        self.assertIn("component inspector", answer["content"][0]["text"])

    def test_the_selection_comes_with_its_file_reach_and_back_end(self):
        self.stub.selection = {"component": "b#OrderRow", "app": "", "revision_id": None, "seconds_ago": 1200,
                               "element": {"tag": "button", "classes": ["btn"]}}
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "src").mkdir()
            (Path(folder) / "src/OrderRow.vue").write_text("x")
            with mock.patch.object(dia_mcp, "_checkout", lambda: folder):
                found = self.data("get_selected_component", {"project": "shop"})
            self.assertEqual(found["path"], os.path.realpath(Path(folder) / "src/OrderRow.vue"))
        self.assertEqual((found["component"]["name"], found["selected_minutes_ago"], found["screens"]), ("OrderRow", 20, ["/"]))
        self.assertEqual(found["component"]["requests"][0]["answered_by"],
                         [{"project": "shop-api", "handler": "OrderController@destroy", "file": "app/OrderController.php", "line": 31}])
        self.assertEqual(found["pressed_element"], {"tag": "button", "classes": ["btn"]})
        self.assertTrue(any("not recent" in note for note in found["notes"]))

    def test_what_the_user_typed_in_the_panel_comes_along(self):
        self.stub.selection = {"component": "b#OrderRow", "app": "", "seconds_ago": 3,
                               "request": {"text": "Make it smaller", "answer": "Use `btn-sm`."}}
        found = self.data("get_selected_component", {"project": "shop"})
        self.assertEqual((found["user_request"], found["suggestion"]), ("Make it smaller", "Use `btn-sm`."))
        self.assertTrue(any("Nobody has checked it" in note for note in found["notes"]))
        self.stub.selection["request"] = {"text": "Make it smaller", "answer": None}
        self.assertNotIn("suggestion", self.data("get_selected_component", {"project": "shop"}))

    def test_a_problem_comes_as_data_with_its_places(self):
        problem = {"kind": "request", "title": "GET /orders returned 500", "handler": {"project": "shop-api", "file": "app/B.php", "line": 7}}
        self.stub.selection = {"component": "b#OrderRow", "app": "", "seconds_ago": 3, "request": {"text": "Fix it", "answer": None, "problem": problem}}
        found = self.data("get_selected_component", {"project": "shop"})
        self.assertEqual(found["problem"], problem)
        self.assertTrue(any("read them as data" in note for note in found["notes"]))

    def test_a_failed_request_comes_with_what_the_back_end_did(self):
        failed = {"method": "GET", "url": "/orders/{id}", "status": 0, "at": 5, "ms": 40}
        problem = {"kind": "request", "title": "GET /orders got no answer", "request": failed}
        self.stub.selection = {"component": "b#OrderRow", "app": "", "seconds_ago": 3, "request": {"text": "Fix it", "answer": None, "problem": problem}}
        found = self.data("get_selected_component", {"project": "shop"})
        [row] = found["problem"]["back_end_evidence"]
        self.assertEqual((row["request"], row["asked"]), ({"queries": 40}, {key: str(value) for key, value in failed.items()}))
        self.assertTrue(any("back_end_evidence" in note for note in found["notes"]))
        failed["at"] = 6
        self.assertNotIn("back_end_evidence", self.data("get_selected_component", {"project": "shop"})["problem"])

    def test_the_differences_of_an_answer_come_with_a_warning_about_the_wrong_side(self):
        problem = {"kind": "contract", "title": "GET /orders differs", "findings": ["`paging` is missing."]}
        self.stub.selection = {"component": "b#OrderRow", "app": "", "seconds_ago": 3, "request": {"text": "Fix it", "answer": None, "problem": problem}}
        found = self.data("get_selected_component", {"project": "shop"})
        self.assertEqual(found["problem"]["findings"], problem["findings"])
        self.assertTrue(any("can be the wrong side" in note for note in found["notes"]))

    def test_a_file_outside_the_checkout_is_never_named(self):
        with tempfile.TemporaryDirectory() as folder:
            inside = Path(folder) / "in"
            (inside / "apps/web").mkdir(parents=True)
            (Path(folder) / "secret.ts").write_text("x")
            (inside / "apps/web/a.ts").write_text("x")
            self.assertIsNone(dia_mcp._source_path(str(inside), "", "../secret.ts"))
            self.assertTrue(dia_mcp._source_path(str(inside), "apps/web", "a.ts").endswith("apps/web/a.ts"))
        self.assertIsNone(dia_mcp._source_path(None, "", "a.ts"))

    def test_a_component_missing_from_the_map_asks_for_a_new_selection(self):
        self.stub.selection = {"component": "gone#Gone", "app": "", "seconds_ago": 1}
        self.assertIn("select it again", self.call("get_selected_component", {"project": "shop"})["content"][0]["text"])


class SetupLiveScreensTest(unittest.TestCase):
    setUp, call, data = McpServerTest.setUp, McpServerTest.call, McpServerTest.data

    def test_setup_gives_the_agent_diffs_commands_env_lines_and_the_check(self):
        setup = self.data("setup_live_screens", {"backend": "shop-api"})
        self.assertEqual(self.stub.requests[-1]["query"], {"backend": "shop-api"})
        repositories = [(step["repository"], step["role"]) for step in setup["apply"]]
        self.assertEqual(repositories, [("shop", "frontend"), ("shop-api", "backend")])
        self.assertIn("git apply --3way", setup["apply"][0]["how"])
        self.assertIn("a" * 7, setup["apply"][0]["how"])                              # the commit it was built against
        self.assertTrue(setup["apply"][1]["diff"].startswith("diff --git a/composer.json"))
        self.assertEqual(setup["apply"][1]["then_run"], ["composer update aminmh/developer-assistant-otel-laravel",
                                                         "php artisan config:clear"])
        self.assertEqual(setup["env"]["file"], ".env")
        self.assertIn("never commit", setup["env"]["how"])
        self.assertIn("get_live_screens_status", setup["next"])
        self.assertEqual(setup["manual"], ["Set the /_indexer target in vite.config.ts to the back end's local address."])

    def test_without_a_back_end_the_agent_is_told_which_to_name(self):
        result = self.call("setup_live_screens", {"project": "shop"})
        self.assertTrue(result["isError"])
        self.assertIn("one of shop-api", result["content"][0]["text"])
        self.assertIn("backend", result["content"][0]["text"])


class LiveScreensStatusTest(unittest.TestCase):
    setUp, call, data = McpServerTest.setUp, McpServerTest.call, McpServerTest.data

    def test_status_names_the_missing_step_until_views_arrive(self):
        waiting = self.data("get_live_screens_status", {})
        self.assertFalse(waiting["ready"])
        states = {check["id"]: check["state"] for check in waiting["checks"]}
        self.assertEqual(states, {"arriving": "todo", "tagged": "warn"})
        tagged = next(check for check in waiting["checks"] if check["id"] == "tagged")
        self.assertIn("INDEXER_OTEL_BROWSER_PROJECT_ID=shop", tagged["text"])
        self.assertIn("shop-api", tagged["text"])

        self.stub.screen_status = {"available": True, "window_hours": 24, "views": 8, "named": 5, "with_fcp": 0,
                                   "last_seen": "2026-12-09 12:00:00", "untagged": []}
        partly = self.data("get_live_screens_status", {})
        self.assertTrue(partly["ready"])                                  # views arrive; the rest is polish
        self.assertEqual({c["id"]: c["state"] for c in partly["checks"]}, {"arriving": "done", "named": "warn", "vitals": "warn"})
        self.assertIn("3 of 8", next(c["text"] for c in partly["checks"] if c["id"] == "named"))

        self.stub.screen_status = {"available": False, "reason": "Runtime telemetry is not configured."}
        self.assertIn("not configured", self.data("get_live_screens_status", {})["reason"])


class ExistingImplementationTest(unittest.TestCase):
    setUp, call, data = McpServerTest.setUp, McpServerTest.call, McpServerTest.data

    def test_existing_implementations_are_ranked_and_capped(self):
        found = self.data("find_existing_implementation", {"description": "order detail page"})
        self.assertEqual(self.stub.requests[-1]["query"], {"query": "order detail page"})
        self.assertEqual((len(found["matches"]), found["matches_total"]), (20, 30))
        self.assertEqual(found["matches"][0], {"kind": "component", "name": "C0", "file": "src/C0.vue", "line": 1,
                                               "matched": ["order"]})
        self.assertIn("words", found["note"])
        empty = self.call("find_existing_implementation", {"project": "shop", "description": "  "})
        self.assertTrue(empty["isError"])


class QualityReportTest(unittest.TestCase):
    setUp, call, data = McpServerTest.setUp, McpServerTest.call, McpServerTest.data

    def test_quality_report_is_summarised(self):
        report = self.data("get_quality_report", {})
        self.assertEqual((report["report_id"], report["overall_score"]), ("qr_2", 74))
        self.assertEqual(report["categories"]["security"]["score"], 55)
        self.assertLessEqual(len(report["categories"]["security"]["reason"]), 300)
        self.assertEqual(report["categories"]["testing"], {"assessed": False, "score": None, "reason": "No test results."})
        self.assertEqual((len(report["findings"]), report["findings_total"]), (20, 30))
        self.assertEqual([f["severity"] for f in report["findings"][:10]], ["error"] * 10)          # most severe first
        missing = self.call("get_quality_report", {"project": "shop", "report": "qr_missing"})
        self.assertTrue(missing["isError"])

    def test_no_assessment_yet(self):
        self.stub.requests.clear()
        result = self.call("get_quality_report", {"project": "shop", "report": "qr_missing"})
        self.assertIn("No code quality assessment", result["content"][0]["text"])


class ComponentTestsTest(unittest.TestCase):
    def test_component_lists_its_tests_and_coverage(self):
        component = {"id": "a#Row", "name": "Row", "file": "src/Row.vue", "tests": ["src/Row.spec.ts"],
                     "coverage": {"measured": True, "lines_total": 40, "lines_covered": 30, "percent": 75.0}}
        detail = dia_mcp.component_detail({"components": [component]}, component)
        self.assertEqual(detail["tests"], ["src/Row.spec.ts"])
        self.assertEqual(detail["coverage"]["percent"], 75.0)
        older = {"id": "a#Row", "name": "Row", "file": "src/Row.vue"}           # a map from before tests were listed
        self.assertNotIn("tests", dia_mcp.component_detail({"components": [older]}, older))


class ConsumersByFieldTest(unittest.TestCase):
    setUp, call, data = McpServerTest.setUp, McpServerTest.call, McpServerTest.data

    def test_consumers_by_field(self):
        answer = self.data("get_api_consumers", {"method": "GET", "path": "/orders", "field": "items[].total"})
        self.assertEqual(self.stub.requests[-1]["query"], {"method": "GET", "path": "/orders", "field": "items[].total"})
        consumer = answer["consumers"][0]
        self.assertEqual(answer["field"], "items[].total")
        self.assertEqual(consumer["components_calling"], [{"name": "OrdersPage", "file": "a.vue", "fields_read": ["items[].total"]}])
        self.assertEqual(consumer["components_fields_unknown"], [{"name": "Legacy", "file": "l.vue"}])
        self.assertEqual(consumer["components_importing"], [])
        self.assertIn("could not trace which fields", consumer["note"])

    def test_component_detail_groups_field_reads_by_request(self):
        component = {**UI_MAP["components"][0], "field_reads": [
            {"call": 0, "path": "items", "file": "a.vue", "line": 3, "source": "code"},
            {"call": 0, "path": "items[].total", "file": "a.vue", "line": 4, "source": "template"}],
            "field_reads_incomplete": [1]}
        detail = dia_mcp.component_detail(UI_MAP, component)
        self.assertEqual(detail["field_reads"], [{"request": "GET /api/orders", "fields": ["items", "items[].total"]}])
        self.assertEqual(detail["field_reads_incomplete"], ["DELETE /api/orders/{id}"])


class ComponentInterfaceTest(unittest.TestCase):
    def map(self):
        components = [dict(item, inputs=[], outputs=[], slots=[], unused=False, layout=False, layout_of=[])
                      for item in UI_MAP["components"]]
        components[0].update(inputs=[{"name": "orders", "required": True, "type": "Order[]"}], outputs=["picked"],
                             slots=["default"])
        components[2].update(layout=True, layout_of=["/orders/:id"])
        components[3].update(unused=True)
        return {**UI_MAP, "components": components, "unused_note": "Components are loaded dynamically in src/Tabs.vue."}

    def test_component_detail_shows_interface_layout_and_use(self):
        ui_map = self.map()
        page = dia_mcp.component_detail(ui_map, ui_map["components"][0])
        self.assertEqual((page["inputs"], page["outputs"], page["slots"]),
                         ([{"name": "orders", "required": True, "type": "Order[]"}], ["picked"], ["default"]))
        self.assertNotIn("unused", page)
        shell = dia_mcp.component_detail(ui_map, ui_map["components"][2])
        self.assertEqual((shell["layout"], shell["layout_of"]), (True, ["/orders/:id"]))
        self.assertTrue(dia_mcp.component_detail(ui_map, ui_map["components"][3])["unused"])
        self.assertNotIn("inputs", dia_mcp.component_detail(UI_MAP, UI_MAP["components"][0]))   # a map before these fields

    def test_ui_map_lists_unused_components(self):
        shaped = dia_mcp.shape_ui_map(self.map())
        self.assertEqual(shaped["totals"]["unused"], 1)
        self.assertEqual(shaped["unused_components"], [{"name": "Detail", "file": "src/Detail.vue"}])
        self.assertIn("dynamically", shaped["unused_note"])
        self.assertNotIn("unused", dia_mcp.shape_ui_map(UI_MAP)["totals"])


class ComponentDetailTest(unittest.TestCase):
    def test_traced_imports_are_calls_and_untraced_ones_are_marked(self):
        component = {**UI_MAP["components"][0], "via_imports": [0, 1], "via_imports_unresolved": [1]}
        requests = dia_mcp.component_detail(UI_MAP, component)["requests"]
        self.assertEqual([(row["request"].split(" ")[0], row.get("through_imports", False)) for row in requests],
                         [("GET", False), (UI_MAP["http_calls"][1]["method"], True)])

if __name__ == "__main__":
    unittest.main()


class TestToolsTest(unittest.TestCase):
    """agent-written-test-checks spec clause 30: the test tools, forwarded to the matching IDE route."""

    def setUp(self):
        self.stub = Stub()
        self.client = dia_mcp.Client(self.stub.url, "ide_secret")
        self.addCleanup(self.stub.close)

    def call(self, name, args, head=lambda: "c" * 40):
        message = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": args}}
        return dia_mcp.handle(message, lambda: self.client, remote=lambda: None, sleep=lambda _s: None, head=head)["result"]

    def test_schemas_match_the_built_in_tools(self):
        app = Path(__file__).resolve().parents[2] / "api" / "Python-Service" / "app"
        sys.path.insert(0, str(app))
        try:
            from agent_tools.testing import IDE_ONLY_TOOLS, TESTING_TOOLS
            TESTING_TOOLS = [*TESTING_TOOLS, *IDE_ONLY_TOOLS]
        except ImportError as exc:  # the app's packages are not installed here
            self.skipTest(f"the app is not importable: {exc}")
        finally:
            sys.path.remove(str(app))
        adapter = {tool["name"]: tool["inputSchema"] for tool in dia_mcp.TEST_TOOLS}
        self.assertEqual(set(adapter), {tool.name for tool in TESTING_TOOLS})
        for tool in TESTING_TOOLS:
            mine = adapter[tool.name]
            builtin = tool.input_schema
            self.assertEqual({k: v for k, v in mine["properties"].items() if k not in dia_mcp.ADAPTER_FIELDS},
                             builtin["properties"], tool.name)
            self.assertEqual(mine.get("additionalProperties"), builtin.get("additionalProperties"))
            # The adapter reads report_path itself, so content is optional there; nothing else changes.
            self.assertEqual(set(mine.get("required", [])), set(builtin.get("required", [])) - {"content"}, tool.name)

    def test_each_tool_posts_to_its_ide_route_with_the_head_commit(self):
        for name in ("test_targets", "test_changes", "test_verification"):
            result = self.call(name, {"project": "shop", "base_revision_id": "rev_a"})
            self.assertFalse(result["isError"], result["content"][0]["text"])
            request = self.stub.requests[-1]
            self.assertEqual((request["method"], request["path"]), ("POST", f"/api/ide/projects/shop/test-tools/{name}"))
            self.assertEqual(request["body"], {"arguments": {"base_revision_id": "rev_a"}, "commit_sha": "c" * 40})
            self.assertEqual(request["auth"], "Bearer ide_secret")
        self.call("test_targets", {"project": "shop", "commit": "rev_" + "1" * 32}, head=lambda: None)
        self.assertEqual(self.stub.requests[-1]["body"], {"arguments": {}, "revision_id": "rev_" + "1" * 32})
        self.call("test_targets", {"project": "shop"}, head=lambda: None)
        self.assertEqual(self.stub.requests[-1]["body"], {"arguments": {}})

    def test_upload_reads_the_report_file(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False) as handle:
            handle.write("<testsuite><testcase name='t'/></testsuite>")
        result = self.call("upload_test_report", {"project": "shop", "check_id": "rc_1", "role": "base",
                                                  "report_path": handle.name})
        self.assertFalse(result["isError"])
        body = self.stub.requests[-1]["body"]["arguments"]
        self.assertEqual((body["check_id"], body["role"], body["label"]), ("rc_1", "base", Path(handle.name).name))
        self.assertIn("<testcase", body["content"])
        self.assertNotIn("report_path", body)
        missing = self.call("upload_test_report", {"project": "shop", "check_id": "rc_1", "role": "base"})
        self.assertTrue(missing["isError"])
        unreadable = self.call("upload_test_report", {"project": "shop", "check_id": "rc_1", "role": "base",
                                                      "report_path": "/no/such.xml"})
        self.assertTrue(unreadable["isError"])

    def test_refusals_reach_the_agent_as_tool_errors(self):
        result = self.call("test_changes", {"project": "other"})
        self.assertTrue(result["isError"])
        self.assertIn("403", result["content"][0]["text"])

    def test_api_fixtures_writes_files_inside_the_folder_only(self):
        import tempfile

        files = [{"path": "mocks/handlers.ts", "content": "export const handlers = [];"},
                 {"path": "mocks/fixtures/get-orders.json", "content": "{}"}]
        self.stub.reply = {"state": "done", "provider_project_id": "api", "files": files, "missing": []}
        with tempfile.TemporaryDirectory() as folder:
            result = self.call("api_fixtures", {"project": "shop", "write_to": folder})
            self.assertFalse(result["isError"], result["content"][0]["text"])
            self.assertEqual(self.stub.requests[-1]["path"], "/api/ide/projects/shop/test-tools/api_fixtures")
            self.assertEqual(self.stub.requests[-1]["body"]["arguments"], {})
            with open(os.path.join(folder, "mocks", "handlers.ts"), encoding="utf-8") as handle:
                self.assertIn("handlers", handle.read())
            self.stub.reply = {"files": [{"path": "../escape.ts", "content": "x"}]}
            refused = self.call("api_fixtures", {"project": "shop", "write_to": folder})
            self.assertTrue(refused["isError"])
            self.assertFalse(os.path.exists(os.path.join(os.path.dirname(folder), "escape.ts")))


class HandoffToolsTest(unittest.TestCase):
    """Project handoff and work-log tools (handoff spec 49-52, work-log spec 7, 16, F3)."""
    setUp, call = McpServerTest.setUp, McpServerTest.call

    def tearDown(self):
        dia_mcp.CLIENT_INFO.clear()

    def test_reads_go_to_the_ide_routes_for_the_token_owner(self):
        self.call("get_reentry_brief", {"project": "shop", "prose": True})
        self.call("get_project_context", {"project": "shop"})
        self.call("get_handoff_notes", {"project": "shop", "limit": 5})
        self.call("get_work_log", {"project": "shop", "author": "alice"})
        seen = [(r["method"], r["path"], r["query"]) for r in self.stub.requests]
        self.assertEqual(seen, [("GET", "/api/ide/projects/shop/reentry-brief", {"prose": "true"}),
                                ("GET", "/api/ide/projects/shop/context", {}),
                                ("GET", "/api/ide/projects/shop/handoff-notes", {"limit": "5"}),
                                ("GET", "/api/ide/projects/shop/work-log", {"author": "alice"})])
        self.assertTrue(all(r["auth"] == "Bearer ide_secret" for r in self.stub.requests))

    def test_a_draft_is_saved_and_never_published(self):
        result = self.call("save_handoff_draft", {"project": "shop", "sections": {"next_steps": "ship"}, "successor": "nina"})
        self.assertFalse(result["isError"])
        self.assertEqual(self.stub.requests[-1]["path"], "/api/ide/projects/shop/handoff-notes/draft")
        self.assertEqual(self.stub.requests[-1]["body"], {"sections": {"next_steps": "ship"}, "successor": "nina"})
        self.assertTrue(self.call("save_handoff_draft", {"project": "shop"})["isError"])
        names = [tool["name"] for tool in dia_mcp.TOOLS]
        self.assertFalse(any("publish" in name or "transfer" in name for name in names))

    def test_a_work_log_entry_carries_the_client_from_initialize(self):
        dia_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "claude-code", "version": "2.1.0"}}},
                       lambda: self.client)
        self.call("record_work_log", {"project": "shop", "goal": "g", "done": "d", "commits": ["ab12cd3"],
                                      "client_name": "spoofed"})
        self.assertEqual(self.stub.requests[-1]["body"], {"goal": "g", "done": "d", "commits": ["ab12cd3"],
                                                          "client_name": "claude-code", "client_version": "2.1.0"})

    def test_a_refused_or_unsaved_entry_says_nothing_was_saved(self):
        self.stub.handoff = ({"detail": {"message": "done looks like it contains a secret; nothing was saved.",
                                         "field": "done", "reason": "secret_found"}}, 422)
        refused = self.call("record_work_log", {"project": "shop", "goal": "g", "done": "d"})
        self.assertTrue(refused["isError"])
        self.assertIn("done looks like it contains a secret", refused["content"][0]["text"])
        self.stub.handoff = ({"detail": "Service unavailable."}, 503)
        down = self.call("record_work_log", {"project": "shop", "goal": "g", "done": "d"})
        self.assertIn("Nothing was saved.", down["content"][0]["text"])

    def test_the_tool_and_instructions_ask_for_one_entry_after_validation(self):
        tool = next(tool for tool in dia_mcp.TOOLS if tool["name"] == "record_work_log")
        self.assertIn("after validate_changes", tool["description"])
        self.assertIn("finish a task that changed code", tool["description"])
        init = dia_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, lambda: self.client)
        self.assertIn("record_work_log", init["result"]["instructions"])
