"""Scanner job service: runs ZAP, Schemathesis and (Phase 5) Lighthouse for python-api's live part.

Contract: @.archcore/code-quality/live-target-evidence.spec.md clauses 23-25. The container sits on an internal
network whose only exit is the egress proxy, so every tool is pointed at that proxy; the tools never receive
credentials. One job runs at a time; each works in its own directory under /work, removed afterwards.
Results go back as JSON summaries. Standard library only.

  GET  /versions                 tool versions baked into the image
  POST /jobs                     {"job_id", "tool": "zap" | "schemathesis", ...}
  GET  /jobs/{job_id}            {"state": "running" | "completed" | "failed", ...}
  POST /jobs/{job_id}/cancel
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import xml.etree.ElementTree as ElementTree
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

PORT = int(os.environ.get("LIVE_SCANNER_PORT", "8090"))
WORK = Path(os.environ.get("LIVE_SCANNER_WORK", "/work"))
PROXY_HOST = os.environ.get("LIVE_EGRESS_HOST", "live-egress")
PROXY_PORT = os.environ.get("LIVE_EGRESS_PROXY_PORT", "3128")
PROXY = f"http://{PROXY_HOST}:{PROXY_PORT}"
try:   # written at image build time (Dockerfile)
    VERSIONS = json.loads(Path("/opt/scanner-versions.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    VERSIONS = {}
_JOB_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LOCK = threading.Lock()
JOBS: dict[str, dict[str, Any]] = {}


def _env() -> dict[str, str]:
    """Tool environment: the proxy for every scheme, no host credentials, no inherited tokens."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(WORK), "LANG": "C.UTF-8",
            "CHROME_PATH": os.environ.get("CHROME_PATH", "/usr/bin/chromium"),
            # Python tools ship their own CA list; a local target's certificate is only in the system store.
            "REQUESTS_CA_BUNDLE": "/etc/ssl/certs/ca-certificates.crt",
            "HTTP_PROXY": PROXY, "HTTPS_PROXY": PROXY, "http_proxy": PROXY, "https_proxy": PROXY, "NO_PROXY": ""}


def _run(job: dict[str, Any], command: list[str], cwd: Path, timeout: int) -> int:
    with (cwd / "tool.log").open("wb") as log:
        process = subprocess.Popen(command, cwd=cwd, env=_env(), stdout=log, stderr=subprocess.PIPE,
                                   start_new_session=True)
    job["process"] = process
    try:
        _, stderr = process.communicate(timeout=timeout)
        job["stderr"] = (stderr or b"")[-2000:].decode("utf-8", "replace")
        return process.returncode
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise


def run_zap(job: dict[str, Any], directory: Path) -> dict[str, Any]:
    plan = json.loads(json.dumps(job["plan"]).replace('"/work"', json.dumps(str(directory))))
    (directory / "plan.yaml").write_text(json.dumps(plan), encoding="utf-8")   # JSON is valid YAML
    host, port = PROXY_HOST, PROXY_PORT
    _run(job, ["zap.sh", "-cmd", "-dir", str(directory / "home"), "-autorun", str(directory / "plan.yaml"),
               "-config", "network.connection.httpProxy.enabled=true",
               "-config", f"network.connection.httpProxy.host={host}",
               "-config", f"network.connection.httpProxy.port={port}"], directory, 900)
    report = directory / "zap-report.json"
    if not report.is_file():
        errors = [line.strip() for line in (directory / "tool.log").read_text("utf-8", "replace").splitlines()
                  if line.strip().startswith("Job ")]
        raise RuntimeError("ZAP wrote no report." + (f" {errors[-1]}" if errors else ""))
    return {"report": json.loads(report.read_text(encoding="utf-8"))}


# Schemathesis names each failed check by title ("- Server error") inside one block per test case.
_CHECK_TITLES = {"Server error": "not_a_server_error",
                 "Undocumented HTTP status code": "status_code_conformance",
                 "Undocumented Content-Type": "content_type_conformance",
                 "Missing Content-Type header": "content_type_conformance",
                 "Response violates schema": "response_schema_conformance",
                 "Response header does not conform": "response_headers_conformance",
                 "API accepted schema-violating request": "negative_data_rejection",
                 "API rejected schema-compliant request": "positive_data_acceptance"}


def junit_failures(path: Path) -> list[dict[str, Any]]:
    """Schemathesis JUnit cases as {method, path, check, status}; one entry per failed check.

    Only ``<failure>`` elements are answers from the target. ``<error>`` elements (network, TLS,
    schema problems) say nothing about it and are never findings."""
    failures = []
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        method, _, route = (case.get("name") or "").partition(" ")
        for failure in case.iter("failure"):
            text = f"{failure.get('message') or ''}\n{failure.text or ''}"
            # Line breaks in an XML attribute are read back as spaces, so nothing here depends on them.
            for block in re.split(r"\d+\. Test Case ID: ", text):
                found = re.search(r"\[([1-5]\d\d)\] [^\[\]`]*?:", block)
                status = int(found.group(1)) if found else None
                verdict = block[:found.start()] if found else ""   # the response body follows the status line
                for title, check in _CHECK_TITLES.items():
                    if f"- {title}" not in verdict:
                        continue
                    # A 501 for a method the route does not offer is the server saying so, not a crash.
                    if check == "not_a_server_error" and (status < 500 or (status == 501 and "Unsupported method" in verdict)):
                        continue
                    entry = {"method": method.upper(), "path": route or "/", "check": check, "status": status}
                    if entry not in failures:
                        failures.append(entry)
    return failures[:500]


def unreachable(path: Path) -> str | None:
    """Why nothing was tested: every case errored and none got an answer to judge."""
    cases = list(ElementTree.parse(path).getroot().iter("testcase"))
    if not cases or any(case.find("error") is None or case.find("failure") is not None for case in cases):
        return None
    text = cases[0].find("error")
    lines = [line.strip() for line in f"{text.text or text.get('message') or ''}".splitlines() if line.strip()]
    return " ".join(lines[:3])[:160]


def run_schemathesis(job: dict[str, Any], directory: Path) -> dict[str, Any]:
    (directory / "schema.json").write_text(json.dumps(job["schema"]), encoding="utf-8")
    command = ["schemathesis", "run", str(directory / "schema.json"), "--url", str(job["target"]), "--checks", "all",
               "--max-examples", "20", "--report", "junit", "--report-dir", str(directory),
               "--max-response-time", "10000"]
    for name, value in (job.get("headers") or {}).items():
        command += ["--header", f"{name}: {value}"]
    _run(job, command, directory, int(job.get("max_seconds") or 240) + 30)
    reports = sorted(directory.glob("*.xml"))
    if not reports:
        raise RuntimeError("Schemathesis wrote no report.")
    reason = unreachable(reports[0])
    if reason:
        raise RuntimeError(f"Schemathesis tested nothing: {reason}")
    return {"output": {"failures": junit_failures(reports[0])}}


def run_lighthouse(job: dict[str, Any], directory: Path) -> dict[str, Any]:
    """Browser audits through audit.mjs; the session cookies live only in this job's directory, removed after."""
    (directory / "job.json").write_text(json.dumps({key: job.get(key) for key in (
        "pages", "runs", "form_factor", "throttling", "target_origin", "block_writes", "run_id", "cookies")}),
        encoding="utf-8")
    _run(job, ["node", str(Path(__file__).with_name("audit.mjs")), str(directory / "job.json"),
               str(directory / "result.json")], directory, 600)
    result = directory / "result.json"
    if not result.is_file():
        raise RuntimeError("Lighthouse wrote no result.")
    return {"pages": json.loads(result.read_text(encoding="utf-8"))["pages"]}


RUNNERS = {"zap": run_zap, "schemathesis": run_schemathesis, "lighthouse": run_lighthouse}


def _work(job_id: str) -> None:
    job = JOBS[job_id]
    directory = WORK / job_id
    try:
        directory.mkdir(parents=True, exist_ok=False)
        job.update(RUNNERS[job["tool"]](job, directory), state="completed")
    except Exception as exc:  # noqa: BLE001 — every failure is reported to python-api
        job.update(state="failed", reason=f"{type(exc).__name__}: {str(exc)[:200]}")
    finally:
        job.pop("process", None)
        job.pop("cookies", None)   # the target's session cookies never outlive the job
        shutil.rmtree(directory, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args: Any) -> None:   # no request logs: URLs may name the target
        pass

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/versions":
            return self._send(200, VERSIONS)
        job = JOBS.get(self.path.removeprefix("/jobs/"))
        if not self.path.startswith("/jobs/") or job is None:
            return self._send(404, {"error": "not found"})
        return self._send(200, {key: value for key, value in job.items()
                                if key in {"state", "reason", "report", "output", "pages"}})

    def do_POST(self) -> None:  # noqa: N802
        length = min(int(self.headers.get("Content-Length") or 0), 4_000_000)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        if self.path == "/jobs":
            job_id, tool = str(payload.get("job_id") or ""), payload.get("tool")
            if not _JOB_ID.match(job_id) or tool not in RUNNERS:
                return self._send(422, {"error": "unknown tool or job id"})
            with _LOCK:
                if any(job["state"] == "running" for job in JOBS.values()):
                    return self._send(409, {"error": "a job is running"})
                JOBS.clear()   # keep only the newest job's result
                JOBS[job_id] = {**payload, "state": "running"}
            payload.pop("cookies", None)   # the job keeps its own copy; nothing else holds the cookies
            threading.Thread(target=_work, args=(job_id,), daemon=True).start()
            return self._send(202, {"job_id": job_id})
        if self.path.startswith("/jobs/") and self.path.endswith("/cancel"):
            job = JOBS.get(self.path.removeprefix("/jobs/").removesuffix("/cancel"))
            process = (job or {}).get("process")
            if process is not None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})


if __name__ == "__main__":
    WORK.mkdir(parents=True, exist_ok=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
