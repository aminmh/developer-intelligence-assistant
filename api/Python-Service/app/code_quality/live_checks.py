"""Passive checks and safe probes of the live part (levels 0 and 1).

Contract: @.archcore/code-quality/live-target-evidence.spec.md clauses 11-19 and 32-38. Each stage runs on
one ``LiveSession`` (@api/Python-Service/app/code_quality/live.py), appends normalized live findings and
sets confirmation states on static findings. Below level 2 every request is GET, HEAD or OPTIONS and none
carries credentials. Framework knowledge (exposure probes) comes from plugin records; this module never
names a framework. Findings keep summaries only: method, route, status, matched rule, header and cookie
names; a disclosure excerpt is at most 256 characters with secret patterns redacted.
"""
from __future__ import annotations

from hashlib import sha256
import re
from typing import Any, Callable
from urllib.parse import urlsplit

from code_quality.live import LIVE_PROBES_VERSION, LiveSession

CONFIRMED, NOT_REPRODUCED, NOT_TESTED = "confirmed", "not_reproduced", "not_tested"
STATE_ORDER = {CONFIRMED: 3, NOT_REPRODUCED: 2, NOT_TESTED: 1}
ROUTE_RULE = "route-without-authorization"     # the static route authorization check's rule
MAX_EXAMPLES = 10
MAX_EXCERPT = 256
MAX_ROUTE_PROBES = 60
MAX_CORS_ROUTES = 5
SAMPLE_VALUE = "1"
FOREIGN_ORIGIN = "https://live-check.devassistant.invalid"
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\??\}")
_SAFE = {"GET", "HEAD", "OPTIONS"}

# Clause 11: error disclosure in 4xx and 5xx bodies. Generic patterns only; framework debug pages are
# confirmed by plugin exposure probes instead.
DISCLOSURE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stack-trace", re.compile(r"Stack trace:|Traceback \(most recent call last\)|#\d+ /[^\s()]+\(\d+\)|"
                               r"\bat [\w.$]+\([\w$]+\.(?:java|kt|scala):\d+\)|\bat .+ in .+:line \d+")),
    ("sql-error", re.compile(r"SQLSTATE\[|You have an error in your SQL syntax|ORA-\d{5}|PG::[A-Z]\w+Error|"
                             r"SQLite3?::|psycopg2?\.\w*Error|Unclosed quotation mark after the character string")),
    ("fatal-error", re.compile(r"(?:<b>)?(?:Fatal error|Parse error|Uncaught \w+(?:Exception|Error))(?:</b>)?:")),
)
_SECRET = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|cookie)(\W{1,3})[^\s\"'<>&]{3,}")
_VERSION = re.compile(r"\d+\.\d+")

# Clause 17: common leaked paths and the signature that shows each one is really served.
LEAKED_PATHS: tuple[tuple[str, str, Callable[[bytes, str], bool]], ...] = (
    ("/.env", "environment file", lambda body, kind: "html" not in kind
        and re.search(rb"(?m)^[A-Z][A-Z0-9_]{2,}=", body[:4096]) is not None),
    ("/.git/HEAD", "Git HEAD", lambda body, _k: re.match(rb"ref: refs/|[0-9a-f]{40}\s*$", body[:200]) is not None),
    ("/.git/config", "Git configuration", lambda body, kind: "html" not in kind and b"[core]" in body[:4096]),
    ("/.svn/wc.db", "Subversion working copy", lambda body, _k: body.startswith(b"SQLite format 3")),
    ("/.DS_Store", "Finder metadata", lambda body, _k: body[4:8] == b"Bud1"),
    ("/.htpasswd", "password file", lambda body, kind: "html" not in kind
        and re.search(rb"(?m)^[\w.-]+:(\$apr1\$|\$2[aby]\$|\{SHA\}|[./0-9A-Za-z]{13}$)", body[:4096]) is not None),
    ("/backup.zip", "backup archive", lambda body, _k: body.startswith(b"PK\x03\x04")),
    ("/backup.tar.gz", "backup archive", lambda body, _k: body.startswith(b"\x1f\x8b")),
    ("/backup.sql", "database dump", lambda body, kind: "html" not in kind
        and re.search(rb"(?i)CREATE TABLE|INSERT INTO", body[:16384]) is not None),
    ("/dump.sql", "database dump", lambda body, kind: "html" not in kind
        and re.search(rb"(?i)CREATE TABLE|INSERT INTO", body[:16384]) is not None),
    ("/database.sql", "database dump", lambda body, kind: "html" not in kind
        and re.search(rb"(?i)CREATE TABLE|INSERT INTO", body[:16384]) is not None),
    ("/.aws/credentials", "cloud credentials", lambda body, _k: b"aws_access_key_id" in body[:4096]),
    ("/phpinfo.php", "PHP information page", lambda body, _k: b"phpinfo()" in body and b"PHP Version" in body),
    ("/server-status", "web server status page", lambda body, _k: b"Server Status" in body[:4096]
        and b"Server uptime" in body),
)


# --- planning -------------------------------------------------------------------------------------------

def planning_records(archive_data: bytes, files: list[str], archive_sha256: str | None,
                     registry: Any = None) -> dict[str, Any]:
    """Route decisions and exposure probes from the revision's framework plugins (never raises)."""
    from agent.core.capability import Capability
    from agent.core.records import ExposureProbeRecord
    from code_quality import route_authorization
    from agent.core.evidence import archive_context, collect_capabilities
    from code_quality.framework_evidence import from_archive_root

    wanted = {Capability.ROUTE_ANALYSIS, Capability.ROUTE_AUTHORIZATION, Capability.EXPOSURE_PROBES}
    try:
        with archive_context(archive_data, files, archive_sha256) as context:
            collections = collect_capabilities(context, wanted, registry)
            routes = from_archive_root(route_authorization.evaluate(collections), context)
            probes = [record for record in collections[Capability.EXPOSURE_PROBES].records
                      if isinstance(record, ExposureProbeRecord)]
    except Exception as exc:  # noqa: BLE001 — probes that cannot be planned are reported as not tested
        return {"routes": [], "exposure_probes": [], "reason": f"Live probes could not be planned ({type(exc).__name__})."}
    return {"routes": routes, "exposure_probes": [_probe_dict(record) for record in probes], "reason": None}


def _probe_dict(record: Any) -> dict[str, Any]:
    return {"framework": record.framework, "probe": record.probe, "method": record.method, "path": record.path,
            "statuses": list(record.statuses), "rule": record.rule, "severity": record.severity,
            "message": record.message, "category": record.category, "risk_rules": list(record.risk_rules),
            "body_contains": list(record.body_contains), "location_contains": record.location_contains,
            "source": record.source}


# --- normalized live findings (clause 32) ---------------------------------------------------------------

def live_finding(rule: str, category: str, severity: str, message: str, *, method: str, route: str, level: int,
                 status: int | None = None, count: int | None = None, examples: list[str] | None = None,
                 file: str | None = None, line: int | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """A live finding: its evidence id depends on rule, method and route only, never on the target."""
    identifier = "lv_" + sha256(f"{rule}:{method}:{route}".encode()).hexdigest()[:16]
    detail: dict[str, Any] = {"method": method, "route": route[:300], "level": level}
    if status is not None:
        detail["status"] = status
    if count is not None:
        detail["route_count"] = count
    if examples:
        detail["examples"] = [item[:300] for item in examples[:MAX_EXAMPLES]]
    detail.update(extra or {})
    return {"evidence_id": identifier, "kind": "finding", "category": category, "rule": rule, "severity": severity,
            "file": (file or f"live:{method} {route}")[:300], "line": max(1, int(line or 1)), "message": message[:240],
            "tool": "live-checks", "tool_version": LIVE_PROBES_VERSION, "live": detail}


def confirm(result: dict[str, Any], evidence_id: str, state: str, reason: str | None = None, **detail: Any) -> None:
    """Set a static finding's confirmation, keeping the strongest state when several probes test it."""
    current = result["confirmations"].get(evidence_id)
    if current and STATE_ORDER[current["state"]] >= STATE_ORDER[state]:
        return
    entry = {"state": state, **({"reason": reason} if reason else {}),
             **{key: value for key, value in detail.items() if value is not None}}
    result["confirmations"][evidence_id] = entry


def _header(response: dict[str, Any], name: str) -> str | None:
    for key, value in response.get("headers") or []:
        if key == name:
            return value
    return None


def _headers(response: dict[str, Any], name: str) -> list[str]:
    return [value for key, value in response.get("headers") or [] if key == name]


def _content_type(response: dict[str, Any]) -> str:
    return (_header(response, "content-type") or "").lower()


def _fill(template: str, values: dict[str, Any] | None) -> str | None:
    from infra.live_targets import PerformanceError, validate_route

    def substitute(match: re.Match) -> str:
        value = (values or {}).get(match.group(1))
        return str(value) if isinstance(value, (str, int)) and re.fullmatch(r"[A-Za-z0-9._~-]{1,100}", str(value)) else SAMPLE_VALUE

    path = re.sub(r"/{2,}", "/", _PLACEHOLDER.sub(substitute, template))
    try:
        return validate_route(path if path == "/" else path.rstrip("/") or "/")
    except PerformanceError:
        return None


def redact(text: str) -> str:
    return _SECRET.sub(lambda match: f"{match.group(1)}{match.group(2)}[redacted]", text)


# --- level 1: unprotected routes (clauses 14, 15) --------------------------------------------------------

def _looks_like_login(response: dict[str, Any]) -> bool:
    body = (response.get("body") or b"")[:65536].lower()
    return b'type="password"' in body or b"type='password'" in body or b"type=password" in body


def _redirects_to_login(response: dict[str, Any]) -> bool:
    location = (_header(response, "location") or "").lower()
    return re.search(r"log-?in|sign-?in|auth|sso|session", urlsplit(location).path) is not None


def unprotected_routes(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Confirm or refute the static route authorization findings with requests that carry no credentials."""
    level = session.plan["level"]
    targets = _route_findings(context)
    sent = 0
    for decision, evidence_id in targets:
        method = decision["method"]
        route = decision["path"]
        if level == 0:
            confirm(result, evidence_id, NOT_TESTED, "level_not_selected", method=method, route=route)
            continue
        if method not in {"GET", "HEAD", "ANY"}:
            if not session.plan.get("disposable"):
                confirm(result, evidence_id, NOT_TESTED, "write_method_on_non_disposable_target", method=method,
                        route=route)
            elif level < 2:
                confirm(result, evidence_id, NOT_TESTED, "level_not_selected", method=method, route=route)
            continue  # level 2 sends writes (code_quality/live_active.py)
        if sent >= MAX_ROUTE_PROBES:
            confirm(result, evidence_id, NOT_TESTED, "budget", method=method, route=route)
            continue
        path = _fill(route, (session.plan.get("route_params") or {}).get(route))
        if path is None:
            confirm(result, evidence_id, NOT_TESTED, "no_route_mapping", method=method, route=route)
            continue
        response = session.request("GET", path, probe="unprotected-route", route=route)
        sent += 1
        status = response.get("status")
        if status is None:
            confirm(result, evidence_id, NOT_TESTED, "target_unreachable", method=method, route=route)
        elif 200 <= status < 300 and not _looks_like_login(response):
            confirm(result, evidence_id, CONFIRMED, method="GET", route=route, status=status)
        elif status in (401, 403) or (300 <= status < 400 and _redirects_to_login(response)) or (
                200 <= status < 300 and _looks_like_login(response)):
            confirm(result, evidence_id, NOT_REPRODUCED, method="GET", route=route, status=status)
        else:
            confirm(result, evidence_id, NOT_TESTED, "inconclusive_response", method="GET", route=route, status=status)


def _route_findings(context: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    """Unprotected route decisions paired with the static finding each one produced."""
    by_location: dict[tuple, list[dict[str, Any]]] = {}
    for row in context.get("findings") or []:
        if row.get("rule") == ROUTE_RULE and row.get("evidence_id"):
            by_location.setdefault((row.get("file"), row.get("line")), []).append(row)
    pairs = []
    for decision in (context.get("planning") or {}).get("routes") or []:
        if decision.get("status") != "unprotected":
            continue
        rows = by_location.get((decision.get("file"), decision.get("line")))
        if rows:  # several routes can share one handler; each finding's message starts with its own route
            prefix = f"{decision.get('method')} {decision.get('path')} "
            row = next((r for r in rows if str(r.get("message") or "").startswith(prefix)), rows[0])
            pairs.append((decision, row["evidence_id"]))
    # Read methods first so the request limit covers the routes a safe probe can test.
    return sorted(pairs, key=lambda pair: (pair[0]["method"] not in {"GET", "HEAD", "ANY"}, pair[0]["path"]))


# --- level 1: exposure probes (clause 16) ---------------------------------------------------------------

def _matches_probe(probe: dict[str, Any], response: dict[str, Any]) -> bool:
    if response.get("status") not in probe["statuses"]:
        return False
    body = (response.get("body") or b"").decode("utf-8", "replace")
    if any(text not in body for text in probe.get("body_contains") or ()):
        return False
    location = probe.get("location_contains")
    return not location or location in (_header(response, "location") or "")


def exposure_probes(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Send each plugin probe; confirm the configuration risks it is linked to, or report what it found."""
    level = session.plan["level"]
    risks: dict[str, list[str]] = {}
    for row in context.get("findings") or []:
        if row.get("evidence_id"):
            risks.setdefault(row.get("rule"), []).append(row["evidence_id"])
    for probe in (context.get("planning") or {}).get("exposure_probes") or []:
        linked = [evidence_id for rule in probe.get("risk_rules") or () for evidence_id in risks.get(rule, [])]
        if level == 0:
            for evidence_id in linked:
                confirm(result, evidence_id, NOT_TESTED, "level_not_selected", route=probe["path"])
            continue
        response = session.request(probe["method"], probe["path"], probe=f"exposure:{probe['probe']}")
        if response.get("status") is None:
            for evidence_id in linked:
                confirm(result, evidence_id, NOT_TESTED, "target_unreachable", route=probe["path"])
            continue
        matched = _matches_probe(probe, response)
        for evidence_id in linked:
            confirm(result, evidence_id, CONFIRMED if matched else NOT_REPRODUCED, method=probe["method"],
                    route=probe["path"], status=response["status"], probe=probe["probe"])
        if matched:
            message = probe.get("message") or f"{probe['method']} {probe['path']} shows a framework tool exposed."
            result["findings"].append(live_finding(
                probe["rule"], probe.get("category") or "security", probe.get("severity") or "error", message,
                method=probe["method"], route=probe["path"].split("?", 1)[0], level=level, status=response["status"],
                extra={"probe": probe["probe"], "source": probe.get("source"),
                       "confirms": sorted(linked)}))


# --- level 1: leaked paths and CORS (clauses 17, 18) ----------------------------------------------------

def leaked_paths(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    level = session.plan["level"]
    if level == 0:
        return
    for path, label, signature in LEAKED_PATHS:
        response = session.request("GET", path, probe="leaked-path")
        status = response.get("status")
        if status is None or not 200 <= status < 300:
            continue
        if signature(response.get("body") or b"", _content_type(response)):
            result["findings"].append(live_finding(
                "live-exposed-file", "security", "error",
                f"GET {path} serves a {label} to anyone. Remove it from the web root or deny the path in the web server.",
                method="GET", route=path, level=level, status=status, extra={"exposed": label}))


def _cors_routes(context: dict[str, Any]) -> list[str]:
    routes = ["/"]
    for decision in (context.get("planning") or {}).get("routes") or []:
        if decision.get("method") in {"GET", "ANY"} and "{" not in decision["path"]:
            routes.append(decision["path"])
    api_first = sorted(dict.fromkeys(routes), key=lambda route: (not route.startswith("/api"), route != "/", route))
    return api_first[:MAX_CORS_ROUTES]


def cors(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    level = session.plan["level"]
    if level == 0:
        return
    reflected, credentialed = [], []
    for route in _cors_routes(context):
        response = session.request("GET", route, probe="cors", route=route, headers={"Origin": FOREIGN_ORIGIN})
        allowed = (_header(response, "access-control-allow-origin") or "").strip()
        if allowed == FOREIGN_ORIGIN:
            reflected.append(route)
            if (_header(response, "access-control-allow-credentials") or "").strip().lower() == "true":
                credentialed.append(route)
    if credentialed:
        result["findings"].append(live_finding(
            "live-cors-credentials-any-origin", "security", "error",
            f"{len(credentialed)} route(s) allow any origin to read responses with the user's cookies "
            "(the request's Origin is echoed with Access-Control-Allow-Credentials: true). Allow only known origins.",
            method="GET", route=credentialed[0], level=level, count=len(credentialed), examples=credentialed))
    elif reflected:
        result["findings"].append(live_finding(
            "live-cors-reflects-origin", "security", "warning",
            f"{len(reflected)} route(s) echo any request Origin in Access-Control-Allow-Origin. Allow only known origins.",
            method="GET", route=reflected[0], level=level, count=len(reflected), examples=reflected))


# --- level 0: passive checks over every response (clauses 11, 12, 33) -----------------------------------

def _cookie_flags(header: str) -> tuple[str, set[str], str | None]:
    parts = [part.strip() for part in header.split(";")]
    name = parts[0].split("=", 1)[0].strip()[:80]
    flags = {part.split("=", 1)[0].strip().lower() for part in parts[1:]}
    same_site = next((part.split("=", 1)[1].strip().lower() for part in parts[1:]
                      if part.lower().startswith("samesite=")), None)
    return name, flags, same_site


def passive(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """One finding per rule with its route count and up to ten example routes (clause 12)."""
    https = session.plan["origin"].startswith("https://")
    level = session.plan["level"]
    hits: dict[str, dict[str, Any]] = {}

    def hit(rule: str, route: str, **detail: Any) -> None:
        entry = hits.setdefault(rule, {"routes": [], "detail": {}})
        if route not in entry["routes"]:
            entry["routes"].append(route)
        for key, value in detail.items():
            if isinstance(value, (set, list)):
                entry["detail"].setdefault(key, set()).update(value)
            elif value is not None:
                entry["detail"].setdefault(key, value)

    server_errors: dict[str, int] = dict(context.get("server_errors") or {})   # the benchmark's 5xx counts
    for item in session.observations:
        route, status = item["route"], item["status"]
        kind = _content_type(item)
        html = "text/html" in kind
        names = {key for key, _ in item.get("headers") or []}
        if https and "strict-transport-security" not in names:
            hit("live-missing-hsts", route)
        if html and 200 <= status < 300:
            csp = _header(item, "content-security-policy") or ""
            if not csp:
                hit("live-missing-csp", route)
            if "x-frame-options" not in names and "frame-ancestors" not in csp:
                hit("live-missing-frame-protection", route)
        if status < 400 and (_header(item, "x-content-type-options") or "").strip().lower() != "nosniff":
            hit("live-missing-nosniff", route)
        for cookie in _headers(item, "set-cookie"):
            name, flags, same_site = _cookie_flags(cookie)
            if https and "secure" not in flags:
                hit("live-cookie-without-secure", route, cookies={name})
            # A CSRF token cookie is meant to be read by page scripts, so it is not expected to be HttpOnly.
            if "httponly" not in flags and not re.search(r"(?i)xsrf|csrf", name):
                hit("live-cookie-without-httponly", route, cookies={name})
            if same_site is None:
                hit("live-cookie-without-samesite", route, cookies={name})
        for header in ("server", "x-powered-by"):
            value = _header(item, header)
            if value and _VERSION.search(value):
                hit("live-version-banner", route, headers={header})
        if status >= 400:
            text = (item.get("body") or b"").decode("utf-8", "replace")
            for name, pattern in DISCLOSURE_PATTERNS:
                match = pattern.search(text)
                if match:
                    start = max(0, match.start() - 60)
                    hit("live-error-disclosure", route, patterns={name},
                        excerpt=redact(text[start:start + MAX_EXCERPT * 2])[:MAX_EXCERPT], truncated=item.get("truncated") or None)
                    break
        if status >= 500:
            server_errors[route] = server_errors.get(route, 0) + 1
        if html and re.search(rb"<title>\s*Index of /", (item.get("body") or b"")[:4096]):
            hit("live-directory-listing", route)

    texts = {
        "live-missing-hsts": ("security", "warning", "HTTPS responses on {n} route(s) send no Strict-Transport-Security header."),
        "live-missing-csp": ("security", "warning", "HTML pages on {n} route(s) send no Content-Security-Policy."),
        "live-missing-frame-protection": ("security", "warning", "HTML pages on {n} route(s) may be framed by any site "
                                          "(no X-Frame-Options or CSP frame-ancestors)."),
        "live-missing-nosniff": ("security", "info", "Responses on {n} route(s) lack X-Content-Type-Options: nosniff."),
        "live-cookie-without-secure": ("security", "warning", "Cookies on {n} route(s) are set without Secure over HTTPS."),
        "live-cookie-without-httponly": ("security", "warning", "Cookies on {n} route(s) are readable by page scripts "
                                         "(no HttpOnly)."),
        "live-cookie-without-samesite": ("security", "info", "Cookies on {n} route(s) are set without SameSite."),
        "live-version-banner": ("security", "info", "Responses on {n} route(s) announce server software versions."),
        "live-error-disclosure": ("security", "error", "Error responses on {n} route(s) disclose internals "
                                  "(stack traces or SQL errors)."),
        "live-directory-listing": ("security", "error", "Directory listings are served on {n} route(s)."),
    }
    for rule, (category, severity, text) in texts.items():
        if rule not in hits:
            continue
        routes = hits[rule]["routes"]
        extra = {key: sorted(value) if isinstance(value, set) else value for key, value in hits[rule]["detail"].items()}
        # One finding per rule: its id names the rule only, so it stays stable across targets and runs.
        result["findings"].append(live_finding(rule, category, severity, text.format(n=len(routes)),
                                               method="ANY", route="*", level=level, count=len(routes),
                                               examples=routes, extra=extra))
    for route, count in sorted(server_errors.items()):  # clause 33
        result["findings"].append(live_finding(
            "live-server-error", "reliability", "error",
            f"{route} answered with a server error to {count} live request(s).",
            method="ANY", route=route, level=level, extra={"server_errors": count}))


# --- order and coverage ---------------------------------------------------------------------------------

def stages(level: int) -> list[Callable[[LiveSession, dict[str, Any], dict[str, Any]], None]]:
    """Safe probes, the benchmark and its spans, then level 2 (reset, writes, attempt limits, scanners);
    passive checks last, so they read every probe response. Level 2 stages return at once below level 2."""
    from code_quality import live_active, live_auth, live_browser, live_performance, live_scanner

    return [unprotected_routes, exposure_probes, leaked_paths, cors, live_auth.authenticate, *live_performance.stages(),
            *live_browser.stages(), *live_active.stages(), *live_scanner.stages(), passive]


_OUTCOME_REASON = {"unavailable": "target_unreachable", "partial": "budget", "not_run": "target_unreachable",
                   "completed": "not_probed"}


def finalize(context: dict[str, Any], result: dict[str, Any], outcome: str) -> None:
    """Clause 34: every static finding a probe could test gets a state; untested ones say why."""
    reason = result.get("not_tested_reason") or _OUTCOME_REASON.get(outcome, "not_probed")
    planning = context.get("planning") or {}
    mapped = {evidence_id for _decision, evidence_id in _route_findings(context)}
    for row in context.get("findings") or []:
        evidence_id = row.get("evidence_id")
        if not evidence_id or evidence_id in result["confirmations"]:
            continue
        if row.get("rule") == ROUTE_RULE:
            confirm(result, evidence_id, NOT_TESTED, reason if evidence_id in mapped else "no_route_mapping")
        elif any(row.get("rule") in (probe.get("risk_rules") or ()) for probe in planning.get("exposure_probes") or []):
            confirm(result, evidence_id, NOT_TESTED, reason)


def apply_confirmations(findings: list[dict[str, Any]], confirmations: dict[str, dict[str, Any]]) -> int:
    """Copy confirmation states onto the static findings they belong to; returns how many were set."""
    applied = 0
    for row in findings:
        state = confirmations.get(row.get("evidence_id"))
        if state:
            row["confirmation"] = dict(state)
            applied += 1
    return applied
