"""What the back end did for one request of a page: the stored request with its queries and, for one that failed, the Sentry
issues of the code that answers it. It reads what Runtime and the Sentry import already keep, and collects nothing itself.
Spec: @.archcore/frontend-assist/back-end-evidence-for-page-problems.spec.md
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.error import URLError

BEFORE_MS, AFTER_MS = 1_000, 2_000                     # the browser and the back end may read slightly different clocks
MAX_WAIT_MS = 10 * 60 * 1000
MAX_CANDIDATES, MAX_ISSUES, MAX_REPEATED = 5, 3, 3
_PARAMETER = re.compile(r"\{[^{}/]*\}")
TRACE_ID = re.compile(r"[0-9a-f]{32}")
TRACE_SLACK_MS = 60 * 60 * 1000                        # a trace ID is exact; the time only keeps the search small
NOT_IMPORTED = "ResourceAttributes['indexer.source'] != 'sentry'"   # imported traces come from other environments


def route_key(route: Any) -> str:
    """One spelling of a route for the code and the stored request: parameter names and outer slashes do not count."""
    return _PARAMETER.sub("{}", str(route or "")).strip("/").lower()


def stored_requests(project_id: str, *, method: str, route: str, status: int, at: int, ms: int, runtime: Any) -> list[dict[str, Any]]:
    """The stored requests that can be the page's one, oldest first, whichever revision they were stored under: a local
    container often runs with an older revision than the newest index. ``status`` 0 means the page got no answer."""
    table = f"`{runtime.database}`.`{runtime.table}`"
    rows = runtime.rows(
        "SELECT TraceId AS trace_id, RevisionId AS revision_id, HttpRoute AS route, "
        "toInt32OrNull(SpanAttributes['http.response.status_code']) AS status_code, "
        f"toUnixTimestamp64Milli(Timestamp) AS started FROM {table} "
        "WHERE ProjectId = {project_id:String} AND Eligible AND SpanKind = 'Server' "
        f"AND {NOT_IMPORTED} "
        "AND upper(SpanAttributes['http.request.method']) = {method:String} "
        "AND Timestamp >= fromUnixTimestamp64Milli({since:Int64}) AND Timestamp <= fromUnixTimestamp64Milli({until:Int64}) "
        "ORDER BY Timestamp LIMIT 500",
        project_id, "", {"param_method": method, "param_since": str(at - BEFORE_MS),
                         "param_until": str(at + min(max(ms, 0), MAX_WAIT_MS) + AFTER_MS)})
    wanted, found = route_key(route), {}
    for row in rows:
        trace_id = str(row.get("trace_id") or "").lower()
        if (TRACE_ID.fullmatch(trace_id) and route_key(row.get("route")) == wanted
                and (not status or row.get("status_code") == status)):
            found.setdefault(trace_id, {"trace_id": trace_id, "revision_id": str(row.get("revision_id") or ""),
                                        "status_code": row.get("status_code"), "started": int(row.get("started") or 0)})
    return list(found.values())


def request_of_trace(project_id: str, trace: str, *, at: int, runtime: Any) -> dict[str, Any] | None:
    """The one stored request with this trace ID, which the back end gave to the page; None when it is not stored (yet)."""
    rows = runtime.rows(
        "SELECT TraceId AS trace_id, RevisionId AS revision_id, HttpRoute AS route, upper(SpanAttributes['http.request.method']) AS method, "
        "toInt32OrNull(SpanAttributes['http.response.status_code']) AS status_code, toUnixTimestamp64Milli(Timestamp) AS started "
        f"FROM `{runtime.database}`.`{runtime.table}` "
        "WHERE ProjectId = {project_id:String} AND Eligible AND SpanKind = 'Server' "
        f"AND {NOT_IMPORTED} AND TraceId = {{trace:String}} "
        "AND Timestamp >= fromUnixTimestamp64Milli({since:Int64}) AND Timestamp <= fromUnixTimestamp64Milli({until:Int64}) "
        "ORDER BY Timestamp LIMIT 1",
        project_id, "", {"param_trace": trace, "param_since": str(at - TRACE_SLACK_MS), "param_until": str(at + TRACE_SLACK_MS)})
    if not rows or str(rows[0].get("trace_id") or "").lower() != trace:
        return None
    row = rows[0]
    return {"trace_id": trace, "revision_id": str(row.get("revision_id") or ""), "status_code": row.get("status_code"),
            "started": int(row.get("started") or 0), "method": str(row.get("method") or ""), "route": str(row.get("route") or "")}


def _group(group: dict[str, Any]) -> dict[str, Any]:
    shapes = group.get("shapes") or []
    return {"operation": group.get("operation"), "tables": [str(name).rsplit(".", 1)[-1] for name in group.get("table_ids") or []][:5],
            "issued_by": group.get("symbol_id"), "shape": shapes[0] if len(shapes) == 1 else None}


def _request(project_id: str, stored: dict[str, Any], runtime: Any, matched_by: str = "time") -> dict[str, Any] | None:
    """The one stored request: its time and its queries, without any value."""
    detail = runtime.request_detail(project_id, stored["revision_id"], stored["trace_id"])
    if not detail.get("available"):
        return None
    summary, request = detail["database_summary"], detail["request"]
    calls = {call["span_id"]: call for call in detail["database_calls"]}
    slowest = summary.get("slowest")
    return {
        **{key: stored[key] for key in ("trace_id", "revision_id", "status_code", "started")}, "matched_by": matched_by, "duration_ms": request.get("duration_ms"), "error_type": request.get("error_type"),
        "queries": summary["query_count"], "queries_ms": summary["total_ms"], "incomplete": bool(detail.get("truncated")),
        "slowest": slowest and {**_group({**slowest, "shapes": [shape] if (shape := calls.get(slowest["span_id"], {}).get("shape")) else []}),
                                "duration_ms": slowest["duration_ms"]},
        "repeated": [{**_group(group), "count": group["count"], "total_ms": group["total_ms"]}
                     for group in summary["groups"] if group["repeated"] and not group["framework"]][:MAX_REPEATED]}


def handler_issues(issues: list[dict[str, Any]], symbols: list[str], exception: str) -> list[dict[str, Any]]:
    """The Sentry issues that name the handler or have it in their frames: the same exception first, then the newest."""
    wanted, thrown = {symbol.lower() for symbol in symbols}, exception.lstrip("\\").lower()
    found = []
    for issue in issues:
        places = [issue.get("handler_symbol_id"), issue.get("symbol_id"), *(frame.get("symbol_id") for frame in issue.get("frames") or [])]
        if not wanted.intersection(str(place).lower() for place in places if place):
            continue
        slow = str(issue.get("issue_type") or "error").startswith("performance")
        same = bool(thrown) and not slow and str(issue.get("exception_type") or "").lstrip("\\").lower() == thrown
        link = str(issue.get("permalink") or "")
        found.append({"type": issue["issue_type"].removeprefix("performance_").replace("_", " ") if slow else issue.get("exception_type"),
                      "message": issue.get("normalized_message"), "count": issue.get("count"), "last_seen": issue.get("last_seen"),
                      "environment": issue.get("environment"), "link": link if link.startswith("https://") else None,
                      "same_error": same, "other_code": bool(issue.get("release_unmatched"))})
    found.sort(key=lambda item: str(item["last_seen"] or ""), reverse=True)
    found.sort(key=lambda item: not item["same_error"])
    return found[:MAX_ISSUES]


def evidence_of(project_id: str, handler: dict[str, Any], *, status: int, at: int, ms: int, exception: str = "",
                runtime: Any = None, issue_store: Any = None, issues: bool = True, trace: str = "",
                exact: dict[str, Any] | None = None) -> dict[str, Any]:
    """The evidence in one back end, without Sentry when ``issues`` is false. With a ``trace``, only its request counts:
    ``exact``, or none when it is not stored. ``handler`` has ``route`` ("METHOD path") and ``symbols``. ``missing`` says what gave nothing, and why."""
    from modules.registry import why_off

    runtime_off = why_off("runtime") if runtime is None else None
    issues_off = why_off("check-ins") if issues and issue_store is None else None
    if runtime is None and not runtime_off:
        from telemetry.runtime import ClickHouseRuntime
        runtime = ClickHouseRuntime()
    result: dict[str, Any] = {"project_id": project_id, "handler": handler["handler"], "route": handler["route"],
                              "file": handler.get("file"), "line": handler.get("line"),
                              "request": None, "candidates": [], "fits": 0, "issues": [], "missing": []}
    method, _, path = handler["route"].partition(" ")
    if runtime_off:
        result["missing"].append(f"The request's queries are not known. {runtime_off}")
    elif not runtime.configured:
        result["missing"].append("Runtime telemetry is not connected, so the request's queries are not known.")
    else:
        try:
            stored = ([exact] if exact else []) if trace else stored_requests(
                project_id, method=handler.get("method") or method, route=path, status=status, at=at, ms=ms, runtime=runtime)
            nearest = sorted(stored, key=lambda item: abs(item["started"] - at))[:MAX_CANDIDATES]
            read = [found for item in nearest if (found := _request(project_id, item, runtime, "trace" if trace else "time"))]
            if len(stored) == 1 and read:
                result["request"] = read[0]
            else:
                result["candidates"], result["fits"] = read, len(stored)
            if stored and not read:
                result["missing"].append("A stored request matches it, but its details could not be read.")
            if not stored:
                result["missing"].append("No stored request matches it yet.")
                result["retry"] = True                                      # the collector writes in batches
        except (URLError, OSError, ValueError, KeyError):
            result["missing"].append("Runtime telemetry could not be read.")
    if not issues:
        return result
    if issues_off:
        result["missing"].append(f"The Sentry issues are not known. {issues_off}")
        return result
    try:
        if issue_store is None:
            from telemetry.sentry.store import SentryIssueStore
            issue_store = SentryIssueStore()
        stored_issues = issue_store.issues(project_id, limit=1000)
        result["issues"] = handler_issues(stored_issues, handler.get("symbols") or [], exception)
        if not stored_issues:
            result["missing"].append("Sentry is not connected, or has no issues.")
        elif not result["issues"]:
            result["missing"].append("Sentry has no issue for this code.")
    except Exception:  # noqa: BLE001 — a store that cannot be read must not hide what Runtime found
        result["missing"].append("The Sentry issues could not be read.")
    return result


def _exact(project_id: str, trace: str, at: int, runtime: Any) -> dict[str, Any] | None:
    """The request with this trace ID; None also when Runtime cannot be read, which ``evidence_of`` then says."""
    from modules.registry import why_off

    if runtime is None:
        if why_off("runtime"):
            return None
        from telemetry.runtime import ClickHouseRuntime
        runtime = ClickHouseRuntime()
    try:
        return request_of_trace(project_id, trace, at=at, runtime=runtime) if runtime.configured else None
    except (URLError, OSError, ValueError, KeyError):
        return None


def _handler_of(stored: dict[str, Any], routes: list[dict[str, Any]]) -> dict[str, Any]:
    """The code of the route that was recorded, or the route alone when the newest index does not have it."""
    wanted = route_key(stored["route"])
    for route in routes:
        if route_key(route["path"]) == wanted and route["method"] in (stored["method"], "ANY", "*"):
            return {**route, "route": f"{route['method']} {route['path']}", "method": stored["method"]}
    name = f"{stored['method']} {stored['route']}".strip()
    return {"handler": name, "route": name, "symbols": []}


def request_evidence(project_id: str, *, method: str, url: str, status: int, at: int, ms: int = 0, exception: str = "",
                     store: Any = None, registry: Any = None, source_resolver: Any = None, cache_dir: Path | None = None,
                     runtime: Any = None, issue_store: Any = None, only: str | None = None, issues: bool = True, trace: str = "") -> dict[str, Any]:
    """The evidence in each back end that answers ``method url``, an address of the front end's UI map. ``only`` names the
    one back end to look in. ``trace`` is the trace ID the back end gave the page: it finds the request itself, whichever
    route the code would expect. The web server drops the back ends the caller cannot read."""
    from projects.backend_routes import RoutesUnavailable
    from projects.frontend.handlers import back_ends, defaults, match_handlers, routes_of

    store, registry, source_resolver, cache_dir = defaults(store, registry, source_resolver, cache_dir)
    rows = []
    for other, _matched_by in back_ends(project_id, store):
        if only and other != only:
            continue
        try:
            routes = routes_of(other, registry=registry, source_resolver=source_resolver, cache_dir=cache_dir)["routes"]
        except RoutesUnavailable as exc:
            rows.append({"project_id": other, "missing": [str(exc)]})
            continue
        exact = _exact(other, trace, at, runtime) if trace else None
        if exact:                                                           # no other back end can have it
            row = evidence_of(other, _handler_of(exact, routes), status=status, at=at, ms=ms, exception=exception, runtime=runtime,
                              issue_store=issue_store, issues=issues, trace=trace, exact=exact)
            return {"project_id": project_id, "back_ends": [row]}
        found = match_handlers(method, url, routes, with_symbols=True)
        if not found:
            continue
        if len(found) > 1 or found[0].get("possible"):
            rows.append({"project_id": other, "missing": ["Which route answers it is not certain, so its stored requests are not shown."],
                         **({"retry": True} if trace else {})})
            continue
        rows.append(evidence_of(other, {**found[0], "method": method}, status=status, at=at, ms=ms, exception=exception,
                                runtime=runtime, issue_store=issue_store, issues=issues, trace=trace))
    return {"project_id": project_id, "back_ends": rows}


def as_lines(evidence: dict[str, Any]) -> list[str]:
    """The evidence for the model: counts, times, names and query shapes. Never a value, and nothing of a message Sentry keeps
    beyond its cleaned text."""
    lines: list[str] = []
    ms = lambda value: f"{float(value or 0):.0f} ms"  # noqa: E731
    place = lambda item: (f"{item.get('operation') or 'query'} on {', '.join(item['tables']) or 'unknown tables'}"  # noqa: E731
                          + (f", issued by {item['issued_by']}" if item.get("issued_by") else "") + (f": {item['shape']}" if item.get("shape") else ""))

    def request_lines(request: dict[str, Any], name: str) -> None:
        lines.append(f"{name}: {request.get('status_code')} in {ms(request.get('duration_ms'))}, "
                     f"{request['queries']} queries in {ms(request['queries_ms'])}"
                     + (f", error type {request['error_type']}" if request.get("error_type") else "") + (" (the trace is incomplete)" if request["incomplete"] else ""))
        if request.get("slowest"):
            lines.append(f"Slowest query, {ms(request['slowest']['duration_ms'])}: {place(request['slowest'])}")
        lines.extend(f"Same query {item['count']} times, {ms(item['total_ms'])} together: {place(item)}" for item in request["repeated"])

    if evidence.get("request"):
        request_lines(evidence["request"], "The stored request, " + ("found by its trace ID" if evidence["request"].get("matched_by") == "trace" else "matched by route, status and time"))
    elif evidence.get("candidates"):
        lines.append(f"{evidence['fits']} stored requests fit by route, status and time. It is not known which one the page sent; the nearest in time come first.")
        for number, request in enumerate(evidence["candidates"], 1):
            request_lines(request, f"Possible request {number}")
    for item in evidence.get("issues") or []:
        lines.append(f"Sentry: {item['type']}{' (the same error)' if item['same_error'] else ''}, {item['count']} times, last {item['last_seen']}"
                     f" in {item.get('environment') or 'an unknown environment'}: {item['message']}")
    return lines
