"""The one-line CI step of the release gate.

Contract: .archcore/release/release-readiness-gate.spec.md, clauses 21-22 and F10.
Run: python3 -m unittest ide/ci/release-gate/test_release_gate_step.py
The script under test needs bash, curl and jq.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCRIPT = Path(__file__).with_name("release-gate.sh")
SHA = "b" * 40
CI_VARIABLES = ("GITHUB_ACTIONS", "GITHUB_SHA", "GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_OUTPUT",
                "GITHUB_TOKEN", "GITHUB_API_URL", "GITLAB_CI", "CI_COMMIT_SHA", "CI_PROJECT_URL",
                "CI_ENVIRONMENT_NAME", "CI_API_V4_URL", "CI_PROJECT_ID", "DIA_GITLAB_TOKEN", "DIA_APP_URL")


class Stub:
    """A Developer Assistant web server: project matching and the IDE gate route."""

    def __init__(self):
        self.requests: list[dict] = []
        self.matches: dict[str, list[str]] = {}
        self.gates: list[dict] = [{"outcome": "pass", "reason": "no_blocking_findings", "findings": []}]
        self.off = False   # the Release gate module is switched off
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_PUT(self):  # noqa: N802 - http.server API
                self.do_GET()

            def do_POST(self):  # noqa: N802 - http.server API
                self.do_GET()

            def do_GET(self):  # noqa: N802 - http.server API
                url = urlparse(self.path)
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                length = int(self.headers.get("Content-Length") or 0)
                sent = json.loads(self.rfile.read(length) or b"null") if length else None
                stub.requests.append({"method": self.command, "path": url.path, "query": query, "body": sent,
                                      "auth": self.headers.get("Authorization"),
                                      "private_token": self.headers.get("PRIVATE-TOKEN")})
                if url.path.startswith("/api/ide/projects/missing/"):
                    self.send_response(403)
                    self.end_headers()
                    return
                off = stub.off and re.search(r"/release-(gate|baselines/[^/]+)$", url.path)
                if off:
                    body = {"code": "module_disabled", "module": "release-gate", "title": "Release gate",
                            "detail": "The module Release gate is switched off. DIA_MODULES does not select it."}
                elif self.command in ("PUT", "POST"):
                    body = {"ok": True, **(sent or {})}
                elif url.path == "/api/ide/projects/match":
                    body = {"repository": query.get("remote"), "projects": stub.matches.get(query.get("remote", ""), [])}
                elif url.path.endswith("/release-gate"):
                    body = stub.gates.pop(0) if len(stub.gates) > 1 else stub.gates[0]
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(body).encode()
                self.send_response(404 if off else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def gate_requests(self):
        return [r for r in self.requests if r["path"].endswith("/release-gate")]

    def writes(self):
        return [r for r in self.requests if r["method"] in ("PUT", "POST")]


class ReleaseGateStepTest(unittest.TestCase):
    def setUp(self):
        self.stub = Stub()
        self.addCleanup(self.stub.server.shutdown)

    def run_step(self, **env):
        base = {key: value for key, value in os.environ.items() if key not in CI_VARIABLES}
        base.update({"DIA_URL": self.stub.url, "DIA_TOKEN": "ide_ci_token", "DIA_POLL_SECONDS": "0"})
        base.update(env)
        return subprocess.run(["bash", str(SCRIPT)], env=base, capture_output=True, text=True, timeout=60)

    def test_github_actions_needs_only_url_and_token(self):
        # Clauses 21-22: project from the repository, commit from the CI, environment defaults to production.
        self.stub.matches["https://github.com/acme/shop-api"] = ["shop-api"]
        done = self.run_step(GITHUB_ACTIONS="true", GITHUB_SHA=SHA, GITHUB_SERVER_URL="https://github.com",
                             GITHUB_REPOSITORY="acme/shop-api")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        [gate] = self.stub.gate_requests()
        self.assertEqual(gate["path"], "/api/ide/projects/shop-api/release-gate")
        self.assertEqual(gate["query"], {"candidate": SHA, "environment": "production"})
        self.assertEqual(gate["auth"], "Bearer ide_ci_token")
        self.assertIn("pass", done.stdout)

    def test_gitlab_uses_its_environment_and_commit(self):
        self.stub.matches["https://gitlab.example.test/shop/api"] = ["shop-api"]
        done = self.run_step(GITLAB_CI="true", CI_COMMIT_SHA=SHA, CI_PROJECT_URL="https://gitlab.example.test/shop/api",
                             CI_ENVIRONMENT_NAME="staging")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.stub.gate_requests()[0]["query"]["environment"], "staging")

    def test_named_inputs_win_and_skip_matching(self):
        done = self.run_step(DIA_PROJECT="named", CANDIDATE_SHA="c" * 40, DEPLOY_ENV="qa", GITHUB_SHA=SHA)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertFalse([r for r in self.stub.requests if r["path"].endswith("/match")])
        self.assertEqual(self.stub.gate_requests()[0]["path"], "/api/ide/projects/named/release-gate")
        self.assertEqual(self.stub.gate_requests()[0]["query"], {"candidate": "c" * 40, "environment": "qa"})

    def test_repository_must_match_exactly_one_project(self):
        # F10: no match or several matches fail, naming what matched.
        url = dict(GITHUB_ACTIONS="true", GITHUB_SHA=SHA, GITHUB_SERVER_URL="https://github.com", GITHUB_REPOSITORY="acme/x")
        none = self.run_step(**url)
        self.assertEqual(none.returncode, 3)
        self.assertIn("no project", (none.stdout + none.stderr).lower())
        self.stub.matches["https://github.com/acme/x"] = ["x-api", "x-legacy"]
        several = self.run_step(**url)
        self.assertEqual(several.returncode, 3)
        self.assertIn("x-api", several.stderr)
        self.assertIn("x-legacy", several.stderr)
        self.assertFalse(self.stub.gate_requests())

    def test_outcomes_map_to_exit_codes(self):
        cases = [({"outcome": "block", "reason": "blocking_findings",
                   "findings": [{"effect": "blocks", "summary": "GET /orders: paymentStatus was removed."}]}, {}, 1),
                 ({"outcome": "conditional", "reason": "awaiting_acceptance", "findings": []}, {}, 2),
                 ({"outcome": "conditional", "reason": "awaiting_acceptance", "findings": []},
                  {"DIA_ALLOW_CONDITIONAL": "true"}, 0),
                 ({"outcome": "incomplete", "reason": "baseline_unknown", "findings": []}, {}, 1)]
        for gate, env, code in cases:
            with self.subTest(gate=gate["outcome"], env=env):
                self.stub.gates = [gate]
                done = self.run_step(DIA_PROJECT="p", CANDIDATE_SHA=SHA, **env)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                if gate["outcome"] == "block":
                    self.assertIn("paymentStatus was removed", done.stdout)  # what blocks is printed

    def test_waits_while_a_check_runs(self):
        self.stub.gates = [{"outcome": "incomplete", "reason": "check_running", "findings": []},
                           {"outcome": "pass", "reason": "no_blocking_findings", "findings": []}]
        done = self.run_step(DIA_PROJECT="p", CANDIDATE_SHA=SHA)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(self.stub.gate_requests()), 2)

    def test_reports_outcome_to_github_output(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        output = Path(folder.name) / "out"
        done = self.run_step(DIA_PROJECT="p", CANDIDATE_SHA=SHA, GITHUB_OUTPUT=str(output))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("outcome=pass", output.read_text())

    def test_missing_settings_fail_with_a_message(self):
        done = self.run_step(DIA_TOKEN="", DIA_PROJECT="p", CANDIDATE_SHA=SHA)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("DIA_TOKEN", done.stderr)
        bad = self.run_step(DIA_PROJECT="p", CANDIDATE_SHA="main")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("commit", bad.stderr.lower())

    def test_module_that_is_off(self):
        # Modules spec clauses 5 and 28: the gate is incomplete and fails the job; a deploy that happened stays green.
        self.stub.off = True
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "out"
            gate = self.run_step(DIA_PROJECT="shop", GITHUB_SHA=SHA, GITHUB_OUTPUT=str(output), GITHUB_REPOSITORY="acme/shop-api",
                                 GITHUB_TOKEN="gh_token", GITHUB_API_URL=self.stub.url + "/github")
            self.assertEqual(gate.returncode, 1, gate.stdout + gate.stderr)
            self.assertIn("incomplete (module_disabled)", gate.stdout)
            self.assertIn("The module Release gate is switched off.", gate.stdout)
            self.assertIn("outcome=incomplete\nreason=module_disabled\n", output.read_text())
        [status] = self.stub.writes()
        self.assertEqual((status["body"]["state"], status["body"]["description"]), ("error", "incomplete (module_disabled)"))
        recorded = self.run_step(DIA_MODE="record-baseline", DIA_PROJECT="shop", CANDIDATE_SHA=SHA, DEPLOY_ENV="staging")
        self.assertEqual(recorded.returncode, 0, recorded.stdout + recorded.stderr)
        self.assertIn("nothing was recorded for staging", recorded.stdout)
        self.assertIn("The module Release gate is switched off.", recorded.stdout)
        self.assertNotIn("Recorded", recorded.stdout)
        self.assertTrue(self.run_step(DIA_MODE="record-baseline", DIA_PROJECT="shop", CANDIDATE_SHA=SHA,
                                      GITHUB_ACTIONS="true").stdout.startswith("::warning::"), "shown on the run's page")

    def test_any_other_refusal_still_fails_the_job(self):
        for mode in ("gate", "record-baseline"):
            done = self.run_step(DIA_MODE=mode, DIA_PROJECT="missing", CANDIDATE_SHA=SHA)
            self.assertEqual(done.returncode, 22, done.stdout + done.stderr)
            self.assertIn("HTTP 403", done.stderr)
            self.assertNotIn("ide_ci_token", done.stdout + done.stderr)

    # --- T14: record the deployed commit after a deploy (clause 23) ----------------------------------------

    def test_records_the_deployed_commit_after_a_deploy(self):
        done = self.run_step(DIA_MODE="record-baseline", DIA_PROJECT="shop", CANDIDATE_SHA=SHA, DEPLOY_ENV="staging")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        [write] = self.stub.writes()
        self.assertEqual((write["method"], write["path"]), ("PUT", "/api/ide/projects/shop/release-baselines/staging"))
        self.assertEqual(write["body"], {"commit_sha": SHA})
        self.assertEqual(write["auth"], "Bearer ide_ci_token")
        self.assertFalse(self.stub.gate_requests(), "recording never reads the gate")
        self.assertIn("staging", done.stdout)

    # --- T15: publish the outcome as a commit status (clause 26) -------------------------------------------

    def test_commit_status_on_github(self):
        github = dict(GITHUB_ACTIONS="true", GITHUB_SHA=SHA, GITHUB_REPOSITORY="acme/shop-api", GITHUB_TOKEN="gh_token",
                      GITHUB_API_URL=self.stub.url + "/github", DIA_PROJECT="shop", DIA_APP_URL="https://dia.example.com")
        for gate, env, state in [({"outcome": "pass", "reason": "no_blocking_findings", "findings": []}, {}, "success"),
                                 ({"outcome": "block", "reason": "blocking_findings", "findings": []}, {}, "failure"),
                                 ({"outcome": "conditional", "reason": "awaiting_acceptance", "findings": []}, {}, "pending"),
                                 ({"outcome": "conditional", "reason": "awaiting_acceptance", "findings": []},
                                  {"DIA_ALLOW_CONDITIONAL": "true"}, "success"),
                                 ({"outcome": "incomplete", "reason": "baseline_unknown", "findings": []}, {}, "error")]:
            with self.subTest(outcome=gate["outcome"], env=env):
                self.stub.requests.clear()
                self.stub.gates = [gate]
                self.run_step(**github, **env)
                [status] = self.stub.writes()
                self.assertEqual((status["method"], status["path"]), ("POST", f"/github/repos/acme/shop-api/statuses/{SHA}"))
                self.assertEqual(status["auth"], "Bearer gh_token")
                self.assertEqual(status["body"]["state"], state)
                self.assertEqual(status["body"]["context"], "release-gate/production")
                self.assertTrue(status["body"]["target_url"].startswith("https://dia.example.com/"))
                self.assertIn(gate["reason"], status["body"]["description"])

    def test_commit_status_on_gitlab(self):
        done = self.run_step(GITLAB_CI="true", CI_COMMIT_SHA=SHA, CI_API_V4_URL=self.stub.url + "/gitlab", CI_PROJECT_ID="42",
                             DIA_GITLAB_TOKEN="gl_token", DIA_PROJECT="shop")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        [status] = self.stub.writes()
        self.assertEqual((status["method"], status["path"]), ("POST", f"/gitlab/projects/42/statuses/{SHA}"))
        self.assertEqual(status["private_token"], "gl_token")
        self.assertEqual((status["body"]["state"], status["body"]["name"]), ("success", "release-gate/production"))

    def test_commit_status_skipped_without_a_token_and_never_fails_the_step(self):
        done = self.run_step(GITHUB_ACTIONS="true", GITHUB_SHA=SHA, GITHUB_REPOSITORY="acme/shop-api", DIA_PROJECT="shop")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertFalse(self.stub.writes())
        broken = self.run_step(GITHUB_ACTIONS="true", GITHUB_SHA=SHA, GITHUB_REPOSITORY="acme/shop-api", DIA_PROJECT="shop",
                               GITHUB_TOKEN="gh_token", GITHUB_API_URL="http://127.0.0.1:9")
        self.assertEqual(broken.returncode, 0, "a status that cannot be posted is reported, not fatal")
        self.assertIn("status", broken.stderr.lower())


if __name__ == "__main__":
    unittest.main()


class ToolReportUploadTest(ReleaseGateStepTest):
    """Front-end tool reports uploaded by the CI step (.archcore/frontend-assist/frontend-tool-reports.spec.md, 11)."""

    def uploads(self):
        return [r for r in self.stub.requests if r["path"].endswith("/tool-reports")]

    def test_reports_are_uploaded_for_the_commit_and_missing_ones_skipped(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "eslint.json").write_text(json.dumps([{"filePath": "src/a.ts", "messages": []}]))
        (folder / "tsc.txt").write_text("src/a.ts(1,1): error TS2304: Cannot find name 'x'.\n")
        done = self.run_step(DIA_PROJECT="web", CANDIDATE_SHA=SHA, DIA_MODE="upload-reports",
                             DIA_ESLINT_REPORT=str(folder / "eslint.json"), DIA_TSC_REPORT=str(folder / "tsc.txt"),
                             DIA_BUNDLE_STATS=str(folder / "missing-stats.json"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        sent = {r["body"]["kind"]: r for r in self.uploads()}
        self.assertEqual(sorted(sent), ["eslint", "tsc"])
        self.assertEqual(sent["eslint"]["path"], "/api/ide/projects/web/tool-reports")
        self.assertEqual(sent["eslint"]["body"]["commit"], SHA)
        self.assertEqual(sent["eslint"]["body"]["report"], [{"filePath": "src/a.ts", "messages": []}])
        self.assertIn("TS2304", sent["tsc"]["body"]["report"])                   # text reports go as text
        self.assertIn("missing-stats.json", done.stdout + done.stderr)            # named as skipped
        self.assertFalse(self.stub.gate_requests())                               # upload-reports reads no gate

    def test_coverage_goes_as_json_or_as_text(self):
        for name, content, expected in (("coverage-summary.json", json.dumps({"src/a.ts": {"lines": {"total": 2, "covered": 1}}}),
                                         {"src/a.ts": {"lines": {"total": 2, "covered": 1}}}),
                                        ("lcov.info", "SF:src/a.ts\nLF:2\nLH:1\nend_of_record\n",
                                         "SF:src/a.ts\nLF:2\nLH:1\nend_of_record\n")):
            self.stub.requests.clear()
            folder = Path(tempfile.mkdtemp())
            (folder / name).write_text(content)
            done = self.run_step(DIA_PROJECT="web", CANDIDATE_SHA=SHA, DIA_MODE="upload-reports",
                                 DIA_COVERAGE_REPORT=str(folder / name))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual([(r["body"]["kind"], r["body"]["report"]) for r in self.uploads()], [("coverage", expected)])

    def test_the_gate_mode_uploads_first_then_reads_the_gate(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "audit.json").write_text(json.dumps({"vulnerabilities": {}}))
        (folder / "broken.json").write_text("{not json")
        done = self.run_step(DIA_PROJECT="web", CANDIDATE_SHA=SHA, DIA_AUDIT_REPORT=str(folder / "audit.json"),
                             DIA_AXE_REPORT=str(folder / "broken.json"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)            # a bad report never fails the gate
        self.assertEqual([r["body"]["kind"] for r in self.uploads()], ["npm-audit"])
        self.assertIn("broken.json", done.stderr)
        upload_at = self.stub.requests.index(self.uploads()[0])
        self.assertLess(upload_at, self.stub.requests.index(self.stub.gate_requests()[0]))
