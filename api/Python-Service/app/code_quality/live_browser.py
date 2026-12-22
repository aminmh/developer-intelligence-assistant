"""Browser audits with Lighthouse in the scanner container (levels 1 and 2).

Contract: @.archcore/code-quality/live-target-evidence.spec.md clauses 31a-31k. Pages come from the target's
listed pages, then the revision's front-end routes (UI map) ordered by browser-telemetry screen views. HTTP
login targets are logged in once here, through the same flow the benchmark uses, and only the session cookies
reach the browser; Bearer targets audit pages behind login as ``not_tested``. The scanner's browser aborts
writes to a target not marked disposable (clause 31f) and reaches other hosts only through the egress proxy's
list (31g). Lighthouse SEO audits are never scored (31j).
"""
from __future__ import annotations

import json
import re
import statistics
from typing import Any
from urllib.parse import unquote, urlencode, urlsplit

from code_quality.live import LiveSession
from code_quality.live_checks import CONFIRMED, NOT_TESTED, _fill, _header, _headers, _redirects_to_login, confirm, live_finding
from code_quality.live_scanner import ScannerUnavailable, _client, target_allowance

MAX_PAGES = 10                 # [assumption] spec clause 31a
RUNS = 3                       # [assumption] spec clause 31c
DEFAULT_FORM_FACTOR = "mobile"            # Lighthouse's default
DEFAULT_THROTTLING = "simulate"           # Lighthouse's default
PAGE_BUDGETS = {"lcp_ms": 2500, "tbt_ms": 200, "cls": 0.1}   # [assumption] spec clause 31h
BROWSER_SECONDS = 600                     # spec clause 8: 10 minutes for browser audits
MAX_AUDIT_FINDINGS = 60
SECURITY_AUDITS = {"is-on-https": "error", "csp-xss": "warning", "redirects-http": "warning"}
RELIABILITY_AUDITS = {"errors-in-console": "warning", "deprecations": "info", "inspector-issues": "info"}
# Lighthouse accessibility audits and the static rules that report the same kind of problem (31i).
SAME_KIND = {
    "image-alt": {"accessibility-image-without-alt", "a11y-img-alt"},
    "html-has-lang": {"accessibility-missing-lang"}, "html-lang-valid": {"accessibility-missing-lang", "accessibility-fixed-lang"},
    "color-contrast": {"accessibility-low-contrast"},
    "label": {"a11y-input-no-label"}, "button-name": {"a11y-control-no-name"}, "link-name": {"a11y-control-no-name"},
    "td-headers-attr": {"accessibility-table-without-headers"}, "th-has-data-cells": {"accessibility-table-without-headers"},
}
_SAMPLE = re.compile(r":[A-Za-z_]\w*\??|\[\.{0,3}[A-Za-z_]\w*\]|<[^>]+>")


# --- pages (31a, 31b) -----------------------------------------------------------------------------------

def _route_template(path: str) -> str:
    """UI map route syntaxes (``:id``, ``[id]``, ``<id>``) as ``{id}`` placeholders."""
    return _SAMPLE.sub(lambda match: "{" + re.sub(r"[^A-Za-z0-9_]", "", match.group(0)) + "}", path)


def choose_pages(plan: dict[str, Any], context: dict[str, Any]) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = [{"route": page, "path": page, "source": "listed"} for page in plan.get("browser_pages") or []]
    views = {str(screen.get("route")): int(screen.get("views") or 0) for screen in context.get("screen_views") or []}
    routes = [route for route in context.get("ui_map_routes") or []
              if isinstance(route.get("path"), str) and route["path"].startswith("/") and "*" not in route["path"]
              and not route.get("redirect")]
    routes.sort(key=lambda route: (-views.get(route["path"], 0), route["path"]))
    for route in routes:
        template = _route_template(route["path"])
        path = _fill(template, (plan.get("route_params") or {}).get(template))
        if path:
            pages.append({"route": route["path"], "path": path, "source": "ui_map", "file": route.get("file"),
                          "views": views.get(route["path"], 0)})
    unique, seen = [], set()
    for page in pages:
        if page["path"] not in seen:
            seen.add(page["path"])
            unique.append(page)
    return unique[:MAX_PAGES]


# --- login (31e) ----------------------------------------------------------------------------------------

def _cookies(response: dict[str, Any]) -> dict[str, str]:
    jar = {}
    for header in _headers(response, "set-cookie"):
        name, _, rest = header.partition("=")
        jar[name.strip()] = rest.split(";", 1)[0].strip()
    return jar


def _cookie_header(jar: dict[str, str]) -> str:
    return "; ".join(f"{name}={value}" for name, value in jar.items())


def http_login(session: LiveSession) -> dict[str, str] | None:
    """Log in once like the benchmark does; the session cookies, or None when the login failed."""
    auth = session.plan.get("auth") or {}
    if auth.get("missing"):
        return None
    jar: dict[str, str] = {}
    fields = {auth["username_field"]: auth["username"], auth["password_field"]: auth["password"]}
    as_json = auth.get("body") == "json"
    headers = {"Content-Type": "application/json" if as_json else "application/x-www-form-urlencoded"}
    if auth.get("csrf_mode") in {"field", "header"}:
        bootstrap = session.request("GET", auth.get("csrf_path") or auth["login_path"], probe="login-csrf")
        jar.update(_cookies(bootstrap))
        token = unquote(jar.get(auth["csrf_cookie_name"], ""))
        if not token:
            return None
        if auth["csrf_mode"] == "field":
            fields[auth["csrf_field_name"]] = token
        else:
            headers[auth["csrf_header_name"]] = token
    if jar:
        headers["Cookie"] = _cookie_header(jar)
    response = session.request("POST", auth["login_path"], probe="login", headers=headers,
                               body=(json.dumps(fields) if as_json else urlencode(fields)).encode(), login=True)
    status = response.get("status")
    if status is None or status >= 400 or (300 <= status < 400 and _redirects_to_login(response)
                                           and urlsplit(_header(response, "location") or "").path == auth["login_path"]):
        return None
    jar.update(_cookies(response))
    if auth.get("check_path"):
        check = session.request("GET", auth["check_path"], probe="login-check", headers={"Cookie": _cookie_header(jar)})
        if not (check.get("status") and 200 <= check["status"] < 300):
            return None
    return jar


def _behind_login(session: LiveSession, path: str) -> bool:
    response = session.request("GET", path, probe="browser-login-check")
    status = response.get("status")
    return status in (401, 403) or (status is not None and 300 <= status < 400 and _redirects_to_login(response))


# --- results (31c, 31h-31j) -----------------------------------------------------------------------------

def _median_run(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    scored = [run for run in runs if isinstance((run.get("metrics") or {}).get("lcp_ms"), (int, float))]
    if not scored:
        return runs[0] if runs else None
    scored.sort(key=lambda run: run["metrics"]["lcp_ms"])
    return scored[(len(scored) - 1) // 2]


def page_summary(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Median of each metric across runs; audits from the run with the median LCP (Lighthouse's own advice)."""
    metrics = {}
    for key in ("lcp_ms", "tbt_ms", "cls", "fcp_ms", "si_ms"):
        values = [run["metrics"][key] for run in runs if isinstance((run.get("metrics") or {}).get(key), (int, float))]
        metrics[key] = round(statistics.median(values), 3) if values else None
    median = _median_run(runs) or {}
    return {"metrics": metrics, "audits": median.get("audits") or [], "scores": median.get("scores") or {},
            "runs": len(runs)}


def _ui_files(context: dict[str, Any], route: str) -> set[str]:
    return {item["file"] for item in context.get("ui_map_routes") or [] if item.get("path") == route and item.get("file")}


def record_page(page: dict[str, Any], summary: dict[str, Any], plan: dict[str, Any], context: dict[str, Any],
                result: dict[str, Any]) -> None:
    level, route = plan["level"], page["route"]
    budgets = {key: (plan.get("thresholds") or {}).get(key, default) for key, default in PAGE_BUDGETS.items()}
    over = [f"{label} {summary['metrics'][key]:g}{unit} over {budgets[key]:g}{unit}"
            for key, label, unit in (("lcp_ms", "LCP", " ms"), ("tbt_ms", "TBT", " ms"), ("cls", "CLS", ""))
            if isinstance(summary["metrics"].get(key), (int, float)) and summary["metrics"][key] > budgets[key]]
    if over:
        result["findings"].append(live_finding(
            "lighthouse-page-over-budget", "performance", "warning",
            f"Page {route}: " + "; ".join(over) + f" (median of {summary['runs']} Lighthouse runs).",
            method="GET", route=route, level=level, extra={"metrics": summary["metrics"], "budget": budgets, "page": page["path"]}))
    static = [row for row in context.get("findings") or []
              if row.get("category") == "accessibility" and row.get("evidence_id") and not row.get("live")]
    files = _ui_files(context, route)
    for audit in summary["audits"]:
        if sum(1 for row in result["findings"] if row.get("tool") == "live-checks" and row["rule"].startswith("lighthouse-")) >= MAX_AUDIT_FINDINGS:
            break
        audit_id, group = str(audit.get("id")), audit.get("group")
        if group == "accessibility":
            category, severity = "accessibility", "warning"
        elif audit_id in SECURITY_AUDITS:
            category, severity = "security", SECURITY_AUDITS[audit_id]
        elif audit_id in RELIABILITY_AUDITS:
            category, severity = "reliability", RELIABILITY_AUDITS[audit_id]
        else:
            continue   # SEO and other audits are not scored (31j)
        count = int(audit.get("count") or 0)
        result["findings"].append(live_finding(
            f"lighthouse-{audit_id}", category, severity,
            f"Page {route}: {str(audit.get('title') or audit_id)[:150]}" + (f" ({count} element(s))." if count else "."),
            method="GET", route=route, level=level, extra={"audit": audit_id, "elements": count, "page": page["path"]}))
        if category == "accessibility":
            for row in static:
                if row.get("rule") in SAME_KIND.get(audit_id, ()) and row.get("file") in files:
                    confirm(result, row["evidence_id"], CONFIRMED, route=route, probe="lighthouse", audit=audit_id)


# --- stage ----------------------------------------------------------------------------------------------

def _browser_hosts(plan: dict[str, Any]) -> list[dict[str, Any]]:
    hosts = []
    for entry in plan.get("browser_hosts") or []:
        host, _, port = entry.partition(":")
        hosts.append({"host": host, "port": int(port) if port else 443})
        if not port:
            hosts.append({"host": host, "port": 80})
    return hosts


def browser_audits(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    plan = session.plan
    if plan["level"] < 1:
        return
    pages = choose_pages(plan, context)
    if not pages:
        result["browser"] = {"status": "not_applicable", "reason": "no_pages"}
        return
    session.check()
    session.time_limit += BROWSER_SECONDS   # clause 8: browser audits have their own 10 minutes
    cookies: dict[str, str] = {}
    untested: list[dict[str, Any]] = []
    if plan.get("auth_mode") == "http_login":
        jar = http_login(session)
        if jar is None:
            result["browser"] = {"status": "partial", "reason": "login_failed"}
            untested.extend({"route": page["route"], "reason": "login_failed"} for page in pages if _behind_login(session, page["path"]))
        else:
            cookies = jar
    elif plan.get("auth_mode") == "bearer":
        untested.extend({"route": page["route"], "reason": "browser_auth_unsupported"}
                        for page in pages if _behind_login(session, page["path"]))
    skipped = {item["route"] for item in untested}
    audited = [page for page in pages if page["route"] not in skipped]
    form_factor = (plan.get("browser") or {}).get("form_factor") or DEFAULT_FORM_FACTOR
    throttling = (plan.get("browser") or {}).get("throttling") or DEFAULT_THROTTLING
    origin = plan["origin"].rstrip("/")
    try:
        client = _client(context)
        versions = client.versions()
        outcome = client.run(session, "lighthouse", {
            "pages": [{"url": origin + page["path"], "route": page["route"]} for page in audited],
            "runs": RUNS, "form_factor": form_factor, "throttling": throttling, "target_origin": origin,
            "block_writes": not plan.get("disposable"), "run_id": plan["run_id"],
            "cookies": [{"name": name, "value": value, "url": origin + "/"} for name, value in cookies.items()]},
            allow=target_allowance(plan) + _browser_hosts(plan), timeout=BROWSER_SECONDS)
    except ScannerUnavailable as exc:
        result["browser"] = {"status": "unavailable", "reason": str(exc)[:200], "not_tested": untested}
        return
    finally:
        cookies.clear()   # the session cookies are never kept
    if outcome.get("state") != "completed":
        result["browser"] = {"status": "failed", "reason": str(outcome.get("reason") or "")[:200], "not_tested": untested}
        return
    by_route = {page["route"]: page for page in audited}
    audited_pages = []
    for item in outcome.get("pages") or []:
        page = by_route.get(item.get("route"))
        if page is None:
            continue
        summary = page_summary(item.get("runs") or [])
        record_page(page, summary, plan, context, result)
        audited_pages.append({"route": page["route"], "path": page["path"], "source": page["source"],
                              "runs": summary["runs"], "metrics": summary["metrics"], "scores": summary["scores"],
                              "blocked_requests": int(item.get("blocked_requests") or 0),
                              "blocked_hosts": int(item.get("blocked_hosts") or 0)})
    result["audited_pages"] = audited_pages
    result["lighthouse"] = {"version": versions.get("lighthouse"), "chromium": versions.get("chromium"),
                            "form_factor": form_factor, "throttling": throttling, "runs": RUNS}
    result["browser"] = {"status": "completed" if not untested else "partial", "pages": len(audited_pages),
                         "not_tested": untested, "blocked": outcome.get("blocked") or {}}
    for row in context.get("findings") or []:
        if row.get("category") == "accessibility" and row.get("evidence_id") and not row.get("live"):
            confirm(result, row["evidence_id"], NOT_TESTED, "no_route_mapping")


def stages() -> list:
    return [browser_audits]
