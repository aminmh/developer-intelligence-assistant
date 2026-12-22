"""ZAP and Schemathesis through the isolated scanner container (level 2).

Contract: @.archcore/code-quality/live-target-evidence.spec.md clauses 23-26. The scanner container
(@api/scanner/service.py) has no network exit but the egress proxy (@api/scanner/egress_proxy.py); before each
job this module allows the target's pinned address on the proxy, with a control token only python-api holds,
and clears it after. The scanner never receives the target's credentials: scans run unauthenticated.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from code_quality.live import LiveCancelled, LiveSession
from code_quality.live_checks import CONFIRMED, NOT_TESTED, confirm, live_finding

POLL_SECONDS = 2.0
ZAP_MAX_MINUTES = 8           # within the level 2 time limit (900 s)
SCHEMATHESIS_MAX_SECONDS = 240
MAX_ALERT_FINDINGS = 60
MAX_SCHEMA_FINDINGS = 40
MAX_OPENAPI_BYTES = 1_000_000
_RISK = {3: "error", 2: "warning", 1: "info"}
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\??\}")
_CWE = re.compile(r"CWE-(\d+)")
_SCHEMA_CHECKS = {"response_schema_conformance", "status_code_conformance", "content_type_conformance",
                  "response_headers_conformance", "negative_data_rejection", "positive_data_acceptance"}


class ScannerUnavailable(RuntimeError):
    """The scanner profile is not running or did not answer."""


# --- client ---------------------------------------------------------------------------------------------

def _json(url: str, payload: dict | None = None, *, token: str | None = None, method: str | None = None,
          timeout: float = 10) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, data=data, method=method or ("POST" if data else "GET"), headers=headers)
    try:
        with urlopen(request, timeout=timeout) as response:   # noqa: S310 — fixed internal service URLs
            return json.loads(response.read() or b"{}")
    except HTTPError as exc:
        raise ScannerUnavailable(f"The scanner answered {exc.code}.") from exc
    except (URLError, OSError, ValueError) as exc:
        raise ScannerUnavailable("The scanner profile is not running.") from exc


class ScannerClient:
    """Runs one job at a time on the scanner container, with the egress proxy opened to the target only."""

    def __init__(self, scanner_url: str | None = None, egress_url: str | None = None, token: str | None = None):
        self.scanner_url = (scanner_url or os.environ.get("LIVE_SCANNER_URL") or "http://live-scanner:8090").rstrip("/")
        self.egress_url = (egress_url or os.environ.get("LIVE_EGRESS_CONTROL_URL") or "http://live-egress:8091").rstrip("/")
        self.token = token if token is not None else os.environ.get("LIVE_EGRESS_CONTROL_TOKEN", "")

    def versions(self) -> dict[str, str]:
        return {key: str(value) for key, value in (_json(f"{self.scanner_url}/versions") or {}).items()}

    def run(self, session: LiveSession, tool: str, job: dict[str, Any], *, allow: list[dict[str, Any]],
            timeout: float) -> dict[str, Any]:
        if not self.token:
            raise ScannerUnavailable("LIVE_EGRESS_CONTROL_TOKEN is not set, so the egress proxy cannot be opened.")
        job_id = session.run_id.replace("-", "")[:16] + tool[:3]
        _json(f"{self.egress_url}/allow", {"job_id": job_id, "hosts": allow}, token=self.token)
        try:
            _json(f"{self.scanner_url}/jobs", {"job_id": job_id, "tool": tool, **job})
            deadline = session.clock() + timeout
            while True:
                if session.cancel_requested():
                    _json(f"{self.scanner_url}/jobs/{job_id}/cancel", {})
                    raise LiveCancelled()
                state = _json(f"{self.scanner_url}/jobs/{job_id}")
                if state.get("state") in {"completed", "failed"}:
                    blocked = _json(f"{self.egress_url}/stats/{job_id}", token=self.token)
                    return {**state, "blocked": blocked}
                if session.clock() >= deadline:
                    _json(f"{self.scanner_url}/jobs/{job_id}/cancel", {})
                    return {"state": "failed", "reason": "time_limit", "blocked": {}}
                session.sleep(POLL_SECONDS)
        finally:
            try:
                _json(f"{self.egress_url}/clear", {"job_id": job_id}, token=self.token)
            except ScannerUnavailable:
                pass


def target_allowance(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The egress allowlist entry for the target: its host and port, connected only at the pinned address."""
    parts = urlsplit(plan["origin"])
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return [{"host": parts.hostname, "port": port, "address": plan.get("pinned") or parts.hostname}]


# --- routes ---------------------------------------------------------------------------------------------

_INLINE_RULE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?:<.*?>)?(\?)?[^{}/<>]*\}")


def _known_routes(context: dict[str, Any]) -> list[dict[str, Any]]:
    """Routes with plain ``{name}`` placeholders: Symfony's ``{id<\\d+>}`` or ``{page?1}`` is not a URL."""
    return [{**decision, "path": _INLINE_RULE.sub(r"{\1\2}", decision["path"])}
            for decision in (context.get("planning") or {}).get("routes") or []
            if isinstance(decision.get("path"), str) and decision["path"].startswith("/")]


def _route_regex(template: str) -> str:
    pieces = _PLACEHOLDER.split(template)
    out = []
    for index, piece in enumerate(pieces):
        out.append("[^/]+" if index % 2 else re.escape(piece))
    return "".join(out)


def match_route(path: str, routes: list[dict[str, Any]]) -> str:
    """The known route template a concrete path belongs to, or the path itself."""
    path = path.split("?", 1)[0] or "/"
    for decision in sorted(routes, key=lambda row: row["path"].count("{")):
        if re.fullmatch(_route_regex(decision["path"]), path):
            return decision["path"]
    return path


def _sample(template: str, params: dict[str, Any] | None) -> str:
    def fill(match: re.Match) -> str:
        value = (params or {}).get(match.group(1))
        return str(value) if isinstance(value, (str, int)) and re.fullmatch(r"[A-Za-z0-9._~-]{1,100}", str(value)) else "1"

    return _PLACEHOLDER.sub(fill, template)


# --- ZAP (clauses 23, 26) -------------------------------------------------------------------------------

def zap_plan(plan: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """A ZAP automation framework plan limited to the target origin and the project's known routes."""
    origin = plan["origin"].rstrip("/")
    routes = _known_routes(context)
    include = [re.escape(origin) + "/?"] + [re.escape(origin) + _route_regex(row["path"]) + r"(\?.*)?"
                                             for row in routes]
    seeds = list(dict.fromkeys(["/", *(_sample(row["path"], (plan.get("route_params") or {}).get(row["path"]))
                                       for row in routes if row.get("method") in {"GET", "ANY"})]))[:200]
    return {
        "env": {"contexts": [{"name": "live", "urls": [origin + "/"], "includePaths": include}],
                "parameters": {"failOnError": False, "failOnWarning": False, "progressToStdout": False}},
        "jobs": [
            # Clause 10: every request ZAP sends carries the live run id.
            {"type": "replacer", "rules": [{"description": "live run id", "matchType": "req_header",
                                             "matchString": "X-DevAssistant-Benchmark", "matchRegex": False,
                                             "replacementString": plan["run_id"]}]},
            {"type": "requestor", "requests": [{"url": origin + seed, "method": "GET"} for seed in seeds]},
            {"type": "passiveScan-wait", "parameters": {"maxDuration": 2}},
            {"type": "activeScan", "parameters": {"context": "live", "maxScanDurationInMins": ZAP_MAX_MINUTES,
                                                  "maxRuleDurationInMins": 2, "threadPerHost": 2,
                                                  "delayInMs": 100}},
            {"type": "report", "parameters": {"template": "traditional-json", "reportDir": "/work",
                                              "reportFile": "zap-report"}},
        ],
    }


def _taint_by_cwe(context: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for row in context.get("findings") or []:
        match = _CWE.search(str(row.get("rule") or ""))
        if match and row.get("evidence_id") and row.get("category") == "security" and not row.get("live"):
            found.setdefault(match.group(1), []).append(row)
    return found


def _route_files(context: dict[str, Any], template: str) -> set[str]:
    return {row["file"] for row in _known_routes(context) if row["path"] == template and row.get("file")}


def normalize_zap(report: dict[str, Any], plan: dict[str, Any], context: dict[str, Any],
                  result: dict[str, Any]) -> int:
    """One finding per alert and route, with CWE and risk; matching taint findings become confirmed."""
    routes = _known_routes(context)
    taint = _taint_by_cwe(context)
    seen: set[tuple[str, str]] = set()
    emitted = 0
    for site in report.get("site") or []:
        for alert in site.get("alerts") or []:
            severity = _RISK.get(int(alert.get("riskcode") or 0))
            if severity is None:
                continue
            cwe = str(alert.get("cweid") or "").strip()
            cwe = cwe if cwe.isdigit() and cwe != "0" and cwe != "-1" else ""
            for instance in alert.get("instances") or []:
                method = str(instance.get("method") or "GET").upper()
                route = match_route(urlsplit(str(instance.get("uri") or "/")).path, routes)
                key = (str(alert.get("pluginid")), route)
                if key in seen or emitted >= MAX_ALERT_FINDINGS:
                    continue
                seen.add(key)
                emitted += 1
                result["findings"].append(live_finding(
                    f"zap-{alert.get('pluginid')}", "security", severity,
                    f"{alert.get('alert') or 'ZAP alert'} on {method} {route}" + (f" (CWE-{cwe})." if cwe else "."),
                    method=method, route=route, level=plan["level"],
                    extra={"cwe": f"CWE-{cwe}" if cwe else None, "risk": int(alert.get("riskcode") or 0),
                           "confidence": alert.get("confidence"), "param": str(instance.get("param") or "")[:80],
                           "tool": "zap"}))
                files = _route_files(context, route)
                for row in taint.get(cwe, []):
                    trace_files = {step.get("file") for step in row.get("trace") or []}
                    if files & ({row.get("file")} | trace_files):
                        confirm(result, row["evidence_id"], CONFIRMED, method=method, route=route, probe="zap",
                                cwe=f"CWE-{cwe}")
    return emitted


# --- Schemathesis (clause 24) ---------------------------------------------------------------------------

def openapi_document(plan: dict[str, Any], context: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The revision's OpenAPI document, or one built from the known routes; the source says which."""
    supplied = context.get("openapi")
    if isinstance(supplied, dict) and supplied.get("paths"):
        return supplied, "revision"
    routes = _known_routes(context)
    if not routes:
        return None, "none"
    paths: dict[str, dict[str, Any]] = {}
    for row in routes:
        methods = ["get", "post", "put", "patch", "delete"] if row.get("method") == "ANY" else [row["method"].lower()]
        parameters = [{"name": name, "in": "path", "required": True, "schema": {"type": "string"},
                       "example": str(((plan.get("route_params") or {}).get(row["path"]) or {}).get(name, "1"))}
                      for name in _PLACEHOLDER.findall(row["path"])]
        template = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\?\}", r"{\1}", row["path"])
        for method in methods:
            if method not in {"get", "head", "options", "post", "put", "patch", "delete"}:
                continue
            paths.setdefault(template, {})[method] = {
                "operationId": f"{method}_{re.sub(r'[^A-Za-z0-9]+', '_', template).strip('_') or 'root'}",
                "parameters": parameters, "responses": {"default": {"description": "Any response"}}}
    return {"openapi": "3.0.3", "info": {"title": plan.get("name") or "target", "version": "live"},
            "servers": [{"url": plan["origin"]}], "paths": paths}, "routes"


def normalize_schemathesis(output: dict[str, Any], plan: dict[str, Any], context: dict[str, Any],
                           result: dict[str, Any]) -> int:
    """Server errors become Reliability errors; schema violations Reliability warnings; one per check and route."""
    routes = _known_routes(context)
    seen: set[tuple[str, str, str]] = set()
    for failure in output.get("failures") or []:
        if len(seen) >= MAX_SCHEMA_FINDINGS:
            break
        method = str(failure.get("method") or "GET").upper()
        route = match_route(str(failure.get("path") or "/"), routes) if "{" not in str(failure.get("path")) else str(failure["path"])
        check = str(failure.get("check") or "")
        key = (check, method, route)
        if key in seen:
            continue
        seen.add(key)
        if check == "not_a_server_error":
            result["findings"].append(live_finding(
                "schemathesis-server-error", "reliability", "error",
                f"{method} {route} answered with a server error to generated input"
                + (f" (status {failure.get('status')})." if failure.get("status") else "."),
                method=method, route=route, level=plan["level"], extra={"check": check, "status": failure.get("status"),
                                                                        "tool": "schemathesis"}))
        elif check in _SCHEMA_CHECKS:
            result["findings"].append(live_finding(
                f"schemathesis-{check.replace('_', '-')}", "reliability", "warning",
                f"{method} {route} does not conform to its API schema ({check.replace('_', ' ')}).",
                method=method, route=route, level=plan["level"], extra={"check": check, "status": failure.get("status"),
                                                                        "tool": "schemathesis"}))
    return len(seen)


# --- stages ---------------------------------------------------------------------------------------------

def _client(context: dict[str, Any]) -> Any:
    return context.get("scanner") or ScannerClient()


def _record(result: dict[str, Any], tool: str, entry: dict[str, Any]) -> None:
    result.setdefault("scanners", {})[tool] = entry


def zap(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    plan = session.plan
    if plan["level"] < 2:
        return
    session.check()
    client = _client(context)
    try:
        versions = client.versions()
        outcome = client.run(session, "zap", {"plan": zap_plan(plan, context), "target": plan["origin"]},
                             allow=target_allowance(plan), timeout=ZAP_MAX_MINUTES * 60 + 120)
    except ScannerUnavailable as exc:
        _record(result, "zap", {"status": "unavailable", "reason": str(exc)[:200]})
        _untested_taint(context, result, "scanner_unavailable")
        return
    if outcome.get("state") != "completed":
        _record(result, "zap", {"status": "failed", "reason": str(outcome.get("reason") or "")[:200],
                                "blocked": outcome.get("blocked") or {}})
        _untested_taint(context, result, "scanner_failed")
        return
    count = normalize_zap(outcome.get("report") or {}, plan, context, result)
    _record(result, "zap", {"status": "completed", "version": versions.get("zap"), "alerts": count,
                            "requests": outcome.get("requests"), "blocked": outcome.get("blocked") or {}})
    _untested_taint(context, result, "scan_found_no_match")   # absence in a scan proves nothing


def _untested_taint(context: dict[str, Any], result: dict[str, Any], reason: str) -> None:
    for rows in _taint_by_cwe(context).values():
        for row in rows:
            confirm(result, row["evidence_id"], NOT_TESTED, reason)


def schemathesis(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    plan = session.plan
    if plan["level"] < 2:
        return
    document, source = openapi_document(plan, context)
    if document is None:
        _record(result, "schemathesis", {"status": "not_run", "reason": "no_api_schema"})
        return
    if len(json.dumps(document)) > MAX_OPENAPI_BYTES:
        _record(result, "schemathesis", {"status": "not_run", "reason": "schema_too_large"})
        return
    session.check()
    client = _client(context)
    try:
        versions = client.versions()
        outcome = client.run(session, "schemathesis",
                             {"schema": document, "target": plan["origin"], "max_seconds": SCHEMATHESIS_MAX_SECONDS,
                              "headers": {"X-DevAssistant-Benchmark": plan["run_id"]}},
                             allow=target_allowance(plan), timeout=SCHEMATHESIS_MAX_SECONDS + 60)
    except ScannerUnavailable as exc:
        _record(result, "schemathesis", {"status": "unavailable", "reason": str(exc)[:200], "schema": source})
        return
    if outcome.get("state") != "completed":
        _record(result, "schemathesis", {"status": "failed", "reason": str(outcome.get("reason") or "")[:200],
                                         "schema": source})
        return
    count = normalize_schemathesis(outcome.get("output") or {}, plan, context, result)
    _record(result, "schemathesis", {"status": "completed", "version": versions.get("schemathesis"), "schema": source,
                                     "findings": count, "blocked": outcome.get("blocked") or {}})


def stages() -> list[Callable[[LiveSession, dict[str, Any], dict[str, Any]], None]]:
    return [zap, schemathesis]

