"""The CI step that uploads front-end tool reports.

Contract: .archcore/frontend-assist/frontend-tool-reports.spec.md, clause 11.
Run: python3 -m unittest ide/ci/tool-reports/test_upload_reports.py
The script under test needs bash, curl and jq.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCRIPT = Path(__file__).with_name("upload-reports.sh")
SHA = "b" * 40
CI_VARIABLES = ("GITHUB_ACTIONS", "GITHUB_SHA", "GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITLAB_CI", "CI_COMMIT_SHA",
                "CI_PROJECT_URL")


class Stub:
    """A Developer Assistant web server: project matching and the tool report route."""

    def __init__(self):
        self.requests: list[dict] = []
        self.matches: dict[str, list[str]] = {}
        self.refuse = False   # every upload is refused
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server API
                self.do_GET()

            def do_GET(self):  # noqa: N802 - http.server API
                url = urlparse(self.path)
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                length = int(self.headers.get("Content-Length") or 0)
                sent = json.loads(self.rfile.read(length)) if length else None
                stub.requests.append({"path": url.path, "body": sent, "auth": self.headers.get("Authorization")})
                data = json.dumps({"projects": stub.matches.get(query.get("remote", ""), [])}).encode()
                self.send_response(403 if self.command == "POST" and stub.refuse else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class ToolReportUploadTest(unittest.TestCase):
    def setUp(self):
        self.stub = Stub()
        self.addCleanup(self.stub.server.shutdown)

    def run_step(self, **env):
        base = {key: value for key, value in os.environ.items() if key not in CI_VARIABLES and not key.startswith("DIA_")}
        base.update({"DIA_URL": self.stub.url, "DIA_TOKEN": "ide_ci_token", **env})
        return subprocess.run(["bash", str(SCRIPT)], env=base, capture_output=True, text=True, timeout=60)

    def audit(self):
        path = Path(tempfile.mkdtemp()) / "audit.json"
        path.write_text(json.dumps({"vulnerabilities": {}}))
        return str(path)

    def uploads(self):
        return [r for r in self.stub.requests if r["path"].endswith("/tool-reports")]

    def test_reports_are_uploaded_for_the_commit_and_missing_ones_skipped(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "eslint.json").write_text(json.dumps([{"filePath": "src/a.ts", "messages": []}]))
        (folder / "tsc.txt").write_text("src/a.ts(1,1): error TS2304: Cannot find name 'x'.\n")
        done = self.run_step(DIA_PROJECT="web", CANDIDATE_SHA=SHA,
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

    def test_coverage_goes_as_json_or_as_text(self):
        for name, content, expected in (("coverage-summary.json", json.dumps({"src/a.ts": {"lines": {"total": 2, "covered": 1}}}),
                                         {"src/a.ts": {"lines": {"total": 2, "covered": 1}}}),
                                        ("lcov.info", "SF:src/a.ts\nLF:2\nLH:1\nend_of_record\n",
                                         "SF:src/a.ts\nLF:2\nLH:1\nend_of_record\n")):
            self.stub.requests.clear()
            folder = Path(tempfile.mkdtemp())
            (folder / name).write_text(content)
            done = self.run_step(DIA_PROJECT="web", CANDIDATE_SHA=SHA,
                                 DIA_COVERAGE_REPORT=str(folder / name))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual([(r["body"]["kind"], r["body"]["report"]) for r in self.uploads()], [("coverage", expected)])

    def test_a_broken_or_refused_report_never_fails_the_job(self):
        broken = Path(tempfile.mkdtemp()) / "broken.json"
        broken.write_text("{not json")
        done = self.run_step(DIA_PROJECT="web", CANDIDATE_SHA=SHA, DIA_AUDIT_REPORT=self.audit(), DIA_AXE_REPORT=str(broken))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([r["body"]["kind"] for r in self.uploads()], ["npm-audit"])
        self.assertIn("broken.json", done.stderr)
        self.stub.refuse = True
        refused = self.run_step(DIA_PROJECT="web", CANDIDATE_SHA=SHA, DIA_AUDIT_REPORT=self.audit())
        self.assertEqual(refused.returncode, 0, refused.stdout + refused.stderr)
        self.assertIn("could not be uploaded", refused.stderr)

    def test_the_ci_run_names_the_project_and_the_commit(self):
        self.stub.matches = {"https://github.com/acme/shop-api": ["shop-api"], "https://gitlab.example.test/shop/api": ["api"]}
        for env, project in ((dict(GITHUB_ACTIONS="true", GITHUB_SHA=SHA, GITHUB_SERVER_URL="https://github.com",
                                   GITHUB_REPOSITORY="acme/shop-api"), "shop-api"),
                             (dict(GITLAB_CI="true", CI_COMMIT_SHA=SHA, CI_PROJECT_URL="https://gitlab.example.test/shop/api"), "api")):
            self.stub.requests.clear()
            done = self.run_step(DIA_AUDIT_REPORT=self.audit(), **env)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            [upload] = self.uploads()
            self.assertEqual(upload["path"], f"/api/ide/projects/{project}/tool-reports")
            self.assertEqual((upload["body"]["commit"], upload["auth"]), (SHA, "Bearer ide_ci_token"))

    def test_the_repository_must_match_exactly_one_project(self):
        url = "https://github.com/acme/x"
        for projects, said in (([], "no project"), (["a", "b"], "a, b")):
            self.stub.matches = {url: projects}
            done = self.run_step(DIA_REPOSITORY=url, CANDIDATE_SHA=SHA, DIA_AUDIT_REPORT=self.audit())
            self.assertEqual(done.returncode, 3)
            self.assertIn(said, done.stderr)
        self.assertFalse(self.uploads())

    def test_missing_settings_fail_with_a_message(self):
        for env, said in (({"DIA_URL": ""}, "DIA_URL"), ({"DIA_TOKEN": ""}, "DIA_TOKEN"), ({"CANDIDATE_SHA": "main"}, "full lowercase SHA")):
            done = self.run_step(**{"CANDIDATE_SHA": SHA, "DIA_PROJECT": "web", **env})
            self.assertEqual(done.returncode, 4)
            self.assertIn(said, done.stderr)


if __name__ == "__main__":
    unittest.main()
