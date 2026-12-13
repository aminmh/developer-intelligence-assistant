"""Browser screen views recorded by the snippet, and the back-end requests each one sent.

Design: @.archcore/frontend-assist/browser-telemetry-through-a-same-origin-relay.rfc.md.

A screen view is one `browser.page` span in a trace of its own, with child spans
for slow interactions and JavaScript errors. A back-end request is never part of
that trace: it stays the root of its own trace (which sampling and the Runtime
views rely on) and carries the view's IDs in `indexer.browser.trace_id` and
`indexer.browser.span_id`. Reading joins the two by those IDs.

Views are read for a project across its revisions, because a screen view is
stamped with the back-end revision that relayed it, not with the revision the
user happens to have selected.

A view is stamped with the project of the back end that relayed it (`ProjectId`).
A front end indexed as a project of its own is named in `browser.frontend.project_id`
(`INDEXER_OTEL_BROWSER_PROJECT_ID` on the back end), so a project's views are those
it relayed or those naming it, and their requests are read from the relaying back
end. Spec: @.archcore/frontend-assist/live-screens-for-front-end-projects.spec.md.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

MAX_VIEWS = 200
MAX_REQUESTS = 200
_TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
_SPAN_ID = re.compile(r"^[0-9a-f]{16}$")
_PROJECT = "ProjectId = {project_id:String} AND Eligible"
# Screen views of a project: relayed by it, or naming it as their front end.
# The setup test sends one view on this route (spec live-screens-setup-adapts, clause 11); Live never lists it.
TEST_ROUTE = "/__live_verify__"
_NOT_TEST = f"SpanAttributes['browser.route'] != '{TEST_ROUTE}'"
_VIEWS = ("(ProjectId = {project_id:String} OR SpanAttributes['browser.frontend.project_id'] = {project_id:String}) "
          f"AND Eligible AND {_NOT_TEST}")
_PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _unavailable(reason: str, **extra: Any) -> dict[str, Any]:
    return {"available": False, "reason": reason, **extra}


def _percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(fraction * len(ordered) + 0.5) - 1))]


def _quoted(ids: list[str]) -> str:
    # IDs are checked against a hex pattern before they reach SQL.
    return ", ".join(f"'{value}'" for value in ids)


# A view with no request linked by trace ID (the browser could not add a traceparent, for instance a cross-origin API
# that does not allow the header) is matched by time: back-end requests that arrived while the screen was open.
TIME_SLACK_S = 0.5
MAX_TIMED = 5000
_STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d{1,9})?$")


def _seconds(value: Any) -> float | None:
    """A ClickHouse timestamp as seconds; only the differences between two of them are used."""
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
    if not isinstance(value, str) or not _STAMP.match(value):
        return None
    whole, _, fraction = value.partition(".")
    return datetime.strptime(whole, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() + (float("0." + fraction) if fraction else 0.0)


def _failed(row: dict[str, Any]) -> bool:
    status = row.get("status_code")
    return row.get("span_status") == "Error" or (isinstance(status, int) and status >= 400)


def _timed_requests(runtime: Any, table: str, window: str, backends: list[str], project_id: str) -> list[dict[str, Any]]:
    """Back-end requests that no view claimed by trace ID, oldest first. A failed read means no time matching."""
    if not backends:
        return []
    try:
        rows = runtime.rows(
            "SELECT Timestamp AS timestamp, toFloat64(Duration) / 1000000 AS duration_ms, "
            "toInt32OrNull(SpanAttributes['http.response.status_code']) AS status_code, StatusCode AS span_status "
            f"FROM {table} WHERE ProjectId IN ({_quoted(backends)}) AND Eligible{window} AND SpanKind = 'Server' "
            "AND SpanAttributes['indexer.browser.trace_id'] = '' AND HttpRoute NOT LIKE '/_indexer%' "
            f"ORDER BY Timestamp LIMIT {MAX_TIMED}", project_id, "")
    except Exception:  # noqa: BLE001 — matching by time is a convenience; the views still list
        return []
    timed = []
    for row in rows:
        at = _seconds(row.get("timestamp"))
        if at is not None:
            timed.append({**row, "at": at})
    return timed


def _runtime(runtime: Any) -> Any:
    if runtime is not None:
        return runtime
    from telemetry.runtime import ClickHouseRuntime

    return ClickHouseRuntime()


def screen_views(project_id: str, *, runtime: Any = None) -> dict[str, Any]:
    """Recent screen views of a project, newest first, with a per-screen summary."""
    runtime = _runtime(runtime)
    if not runtime.configured:
        return _unavailable("Runtime telemetry is not configured.", views=[], screens=[])
    table = f"`{runtime.database}`.`{runtime.table}`"
    window = f" AND Timestamp >= now() - INTERVAL {int(runtime.window_hours)} HOUR"
    try:
        rows = runtime.rows(
            "SELECT TraceId AS trace_id, SpanId AS span_id, Timestamp AS timestamp, RevisionId AS revision_id, "
            "SpanAttributes['browser.route'] AS route, toFloat64(Duration) / 1000000 AS duration_ms, "
            "toInt32OrNull(SpanAttributes['browser.vital.lcp_ms']) AS lcp_ms, "
            "toInt32OrNull(SpanAttributes['browser.vital.inp_ms']) AS inp_ms, "
            "toFloat64OrNull(SpanAttributes['browser.vital.cls']) AS cls, "
            "toInt32OrNull(SpanAttributes['browser.vital.fcp_ms']) AS fcp_ms, "
            "toInt32OrNull(SpanAttributes['browser.vital.ttfb_ms']) AS ttfb_ms, "
            "SpanAttributes['browser.frontend.project_id'] AS frontend_project_id, ProjectId AS backend_project_id "
            f"FROM {table} WHERE {_VIEWS}{window} AND SpanName = 'browser.page' "
            f"ORDER BY Timestamp DESC LIMIT {MAX_VIEWS}", project_id, "")
        views = [row for row in rows if _TRACE_ID.match(str(row.get("trace_id", ""))) and _SPAN_ID.match(str(row.get("span_id", "")))]
        children: dict[str, dict[str, int]] = {}
        requests: dict[str, dict[str, Any]] = {}
        backends: list[str] = []
        if views:
            traces = _quoted([row["trace_id"] for row in views])
            for row in runtime.rows(
                    "SELECT TraceId AS trace_id, countIf(SpanName = 'browser.error') AS errors, "
                    "countIf(SpanName = 'browser.interaction') AS slow_interactions "
                    f"FROM {table} WHERE {_VIEWS}{window} AND SpanName IN ('browser.error', 'browser.interaction') "
                    f"AND TraceId IN ({traces}) GROUP BY TraceId", project_id, ""):
                children[row["trace_id"]] = {"errors": int(row["errors"]), "slow_interactions": int(row["slow_interactions"])}
            # Requests are server spans of the back ends that relayed the views; IDs are checked before they reach SQL.
            backends = sorted({backend for backend in (str(row.get("backend_project_id") or project_id) for row in views)
                               if _PROJECT_ID.match(backend)})
            for row in [] if not backends else runtime.rows(
                    "SELECT SpanAttributes['indexer.browser.trace_id'] AS view, count() AS requests, "
                    "sum(toFloat64(Duration)) / 1000000 AS request_ms, "
                    "countIf(toInt32OrNull(SpanAttributes['http.response.status_code']) >= 400) AS failed "
                    f"FROM {table} WHERE ProjectId IN ({_quoted(backends)}) AND Eligible{window} AND SpanKind = 'Server' "
                    f"AND SpanAttributes['indexer.browser.trace_id'] IN ({traces}) GROUP BY view", project_id, ""):
                requests[row["view"]] = row
    except Exception:  # noqa: BLE001 — network, auth, and query errors all mean "not available now"
        return _unavailable("Screen views could not be read. Check the Runtime page and retry.", views=[], screens=[])

    timed = _timed_requests(runtime, table, window, backends, project_id) if any(row["trace_id"] not in requests for row in views) else []
    clean = []
    for row in views:
        linked = requests.get(row["trace_id"])
        match = "trace" if linked else None
        if not linked:
            start = _seconds(row.get("timestamp"))
            if start is not None and timed:
                end = start + min(float(row.get("duration_ms") or 0), 1_800_000) / 1000
                inside = [r for r in timed if start - TIME_SLACK_S <= r["at"] <= end]
                if inside:
                    linked = {"requests": len(inside), "failed": sum(1 for r in inside if _failed(r)),
                              "request_ms": sum(float(r.get("duration_ms") or 0) for r in inside)}
                    match = "time"
        linked = linked or {}
        clean.append({
            "trace_id": row["trace_id"], "span_id": row["span_id"], "timestamp": row.get("timestamp"),
            "revision_id": row.get("revision_id") or None, "route": str(row.get("route") or "(unknown)"),
            "duration_ms": row.get("duration_ms"), "lcp_ms": row.get("lcp_ms"), "inp_ms": row.get("inp_ms"),
            "cls": row.get("cls"), "fcp_ms": row.get("fcp_ms"), "ttfb_ms": row.get("ttfb_ms"),
            "frontend_project_id": row.get("frontend_project_id") or None,
            "backend_project_id": str(row.get("backend_project_id") or project_id),
            **(children.get(row["trace_id"]) or {"errors": 0, "slow_interactions": 0}),
            "requests": int(linked.get("requests") or 0), "failed_requests": int(linked.get("failed") or 0), "requests_match": match,
            "request_ms": round(float(linked.get("request_ms") or 0), 1),
        })
    by_route: dict[str, list[dict[str, Any]]] = {}
    for view in clean:
        by_route.setdefault(view["route"], []).append(view)
    screens = []
    for route, items in by_route.items():
        screens.append({
            "route": route, "views": len(items),
            # `clean` is newest first, so the first item is the screen's latest view.
            "last_view": items[0].get("timestamp"),
            # The 75th percentile is the usual reporting point for Web Vitals.
            "lcp_p75_ms": _percentile([float(v["lcp_ms"]) for v in items if v["lcp_ms"] is not None], 0.75),
            "inp_p75_ms": _percentile([float(v["inp_ms"]) for v in items if v["inp_ms"] is not None], 0.75),
            "cls_p75": _percentile([float(v["cls"]) for v in items if v["cls"] is not None], 0.75),
            "fcp_p75_ms": _percentile([float(v["fcp_ms"]) for v in items if v["fcp_ms"] is not None], 0.75),
            "ttfb_p75_ms": _percentile([float(v["ttfb_ms"]) for v in items if v["ttfb_ms"] is not None], 0.75),
            "errors": sum(v["errors"] for v in items), "slow_interactions": sum(v["slow_interactions"] for v in items),
            "requests_per_view": round(sum(v["requests"] for v in items) / len(items), 1),
        })
    # Most recently viewed first: the screen a developer just opened is the one they look for.
    screens.sort(key=lambda screen: (str(screen["last_view"] or ""), screen["route"]), reverse=True)
    return {"available": True, "reason": None, "window_hours": runtime.window_hours, "views": clean, "screens": screens,
            "truncated": len(views) >= MAX_VIEWS}


def screen_view(project_id: str, trace_id: str, *, runtime: Any = None) -> dict[str, Any]:
    """One screen view: its vitals, its slow interactions and errors, and the requests it sent."""
    trace_id = trace_id.lower()
    if not _TRACE_ID.match(trace_id):
        raise ValueError("Invalid trace ID")
    runtime = _runtime(runtime)
    if not runtime.configured:
        return _unavailable("Runtime telemetry is not configured.")
    table = f"`{runtime.database}`.`{runtime.table}`"
    window = f" AND Timestamp >= now() - INTERVAL {int(runtime.window_hours)} HOUR"
    try:
        spans = runtime.rows(
            "SELECT SpanName AS name, SpanId AS span_id, Timestamp AS timestamp, RevisionId AS revision_id, "
            "toFloat64(Duration) / 1000000 AS duration_ms, SpanAttributes['browser.route'] AS route, "
            "toInt32OrNull(SpanAttributes['browser.vital.lcp_ms']) AS lcp_ms, "
            "toInt32OrNull(SpanAttributes['browser.vital.inp_ms']) AS inp_ms, "
            "toFloat64OrNull(SpanAttributes['browser.vital.cls']) AS cls, "
            "toInt32OrNull(SpanAttributes['browser.vital.fcp_ms']) AS fcp_ms, "
            "toInt32OrNull(SpanAttributes['browser.vital.ttfb_ms']) AS ttfb_ms, SpanAttributes['error.type'] AS error_type, "
            "ProjectId AS backend_project_id "
            f"FROM {table} WHERE {_VIEWS}{window} AND TraceId = '{trace_id}' "
            "AND SpanName IN ('browser.page', 'browser.error', 'browser.interaction') ORDER BY Timestamp LIMIT 100",
            project_id, "")
        page = next((span for span in spans if span.get("name") == "browser.page"), None)
        if page is None:
            return _unavailable("This screen view was not found. It may be older than the runtime window.")
        backend = str(page.get("backend_project_id") or project_id)
        requests = [] if not _PROJECT_ID.match(backend) else runtime.rows(
            "SELECT TraceId AS trace_id, Timestamp AS timestamp, RevisionId AS revision_id, "
            "upper(SpanAttributes['http.request.method']) AS method, HttpRoute AS route, "
            "toInt32OrNull(SpanAttributes['http.response.status_code']) AS status_code, "
            "toFloat64(Duration) / 1000000 AS duration_ms, StatusCode AS span_status "
            f"FROM {table} WHERE ProjectId = '{backend}' AND Eligible{window} AND SpanKind = 'Server' "
            f"AND SpanAttributes['indexer.browser.trace_id'] = '{trace_id}' ORDER BY Timestamp LIMIT {MAX_REQUESTS}",
            project_id, "")
    except Exception:  # noqa: BLE001
        return _unavailable("The screen view could not be read. Check the Runtime page and retry.")
    match = "trace" if requests else None
    stamp = page.get("timestamp")
    if not requests and _PROJECT_ID.match(backend) and isinstance(stamp, str) and _STAMP.match(stamp):
        span = int(min(float(page.get("duration_ms") or 0), 1_800_000))
        try:
            requests = runtime.rows(
                "SELECT TraceId AS trace_id, Timestamp AS timestamp, RevisionId AS revision_id, "
                "upper(SpanAttributes['http.request.method']) AS method, HttpRoute AS route, "
                "toInt32OrNull(SpanAttributes['http.response.status_code']) AS status_code, "
                "toFloat64(Duration) / 1000000 AS duration_ms, StatusCode AS span_status "
                f"FROM {table} WHERE ProjectId = '{backend}' AND Eligible{window} AND SpanKind = 'Server' "
                "AND SpanAttributes['indexer.browser.trace_id'] = '' AND HttpRoute NOT LIKE '/_indexer%' "
                f"AND Timestamp >= toDateTime64('{stamp}', 3) - toIntervalMillisecond({int(TIME_SLACK_S * 1000)}) "
                f"AND Timestamp <= toDateTime64('{stamp}', 3) + toIntervalMillisecond({span}) "
                f"ORDER BY Timestamp LIMIT {MAX_REQUESTS}", project_id, "")
            match = "time" if requests else None
        except Exception:  # noqa: BLE001 — matching by time is a convenience
            requests, match = [], None
    return {
        "available": True, "reason": None, "requests_match": match,
        "view": {"trace_id": trace_id, "span_id": page.get("span_id"), "timestamp": page.get("timestamp"),
                 "revision_id": page.get("revision_id") or None, "route": str(page.get("route") or "(unknown)"),
                 "duration_ms": page.get("duration_ms"), "lcp_ms": page.get("lcp_ms"), "inp_ms": page.get("inp_ms"),
                 "cls": page.get("cls"), "fcp_ms": page.get("fcp_ms"), "ttfb_ms": page.get("ttfb_ms"),
                 "backend_project_id": backend},
        "errors": [{"timestamp": span.get("timestamp"), "error_type": str(span.get("error_type") or "Error")}
                   for span in spans if span.get("name") == "browser.error"],
        "slow_interactions": [{"timestamp": span.get("timestamp"), "duration_ms": span.get("duration_ms")}
                              for span in spans if span.get("name") == "browser.interaction"],
        "requests": [{"trace_id": str(row.get("trace_id", "")).lower(), "timestamp": row.get("timestamp"),
                      "revision_id": row.get("revision_id") or None, "method": str(row.get("method") or ""),
                      "route": str(row.get("route") or ""), "status_code": row.get("status_code"),
                      "duration_ms": row.get("duration_ms"), "failed": row.get("span_status") == "Error"
                      or (isinstance(row.get("status_code"), int) and row["status_code"] >= 500)}
                     for row in requests if _TRACE_ID.match(str(row.get("trace_id", "")).lower())],
    }


MAX_UNTAGGED = 5


def screen_setup(project_id: str, *, runtime: Any = None) -> dict[str, Any]:
    """What the browser snippet has sent for a project in the runtime window, so the Live tab can say which setup step
    is missing: the views found (relayed by the project or naming it), how many name their screen and report FCP (the
    v0.1.4 snippet), and the back ends sending views that name no front end, the usual sign that
    INDEXER_OTEL_BROWSER_PROJECT_ID is unset."""
    runtime = _runtime(runtime)
    if not runtime.configured:
        return _unavailable("Runtime telemetry is not configured.")
    table = f"`{runtime.database}`.`{runtime.table}`"
    window = f" AND Timestamp >= now() - INTERVAL {int(runtime.window_hours)} HOUR"
    frontend = "SpanAttributes['browser.frontend.project_id']"
    try:
        rows = runtime.rows(
            f"SELECT ProjectId AS backend_project_id, {frontend} AS frontend_project_id, count() AS views, "
            "countIf(SpanAttributes['browser.route'] NOT IN ('', '(unknown)')) AS named, "
            "countIf(SpanAttributes['browser.vital.fcp_ms'] != '') AS with_fcp, toString(max(Timestamp)) AS last_seen "
            f"FROM {table} WHERE Eligible AND {_NOT_TEST}{window} AND SpanName = 'browser.page' "
            f"AND (ProjectId = {{project_id:String}} OR {frontend} IN ({{project_id:String}}, '')) "
            "GROUP BY backend_project_id, frontend_project_id ORDER BY views DESC LIMIT 50", project_id, "")
    except Exception:  # noqa: BLE001 — network, auth, and query errors all mean "not available now"
        return _unavailable("The setup status could not be read. Check the Runtime page and retry.")
    mine = [row for row in rows if row.get("backend_project_id") == project_id or row.get("frontend_project_id") == project_id]
    untagged = [row for row in rows if not row.get("frontend_project_id") and row.get("backend_project_id") != project_id
                and _PROJECT_ID.match(str(row.get("backend_project_id") or ""))]
    return {
        "available": True, "reason": None, "window_hours": runtime.window_hours,
        "views": sum(int(row.get("views") or 0) for row in mine),
        "named": sum(int(row.get("named") or 0) for row in mine),
        "with_fcp": sum(int(row.get("with_fcp") or 0) for row in mine),
        "last_seen": max((str(row["last_seen"]) for row in mine if row.get("last_seen")), default=None),
        "untagged": [{"backend_project_id": row["backend_project_id"], "views": int(row.get("views") or 0),
                      "last_seen": row.get("last_seen")} for row in untagged[:MAX_UNTAGGED]],
    }


def verify_test_views(project_id: str, trace_id: str, control_trace_id: str | None = None, *, runtime: Any = None) -> dict[str, Any]:
    """What the store holds of the setup's test views: the one sent with the session cookie (``trace_id``) and the control
    sent without it. ``stored`` is whether the relay's view reached the store; ``frontend_project_id`` is the tag it
    carries; ``control_stored`` is whether a view without the cookie was kept too (the relay does not enforce it)."""
    if not _PROJECT_ID.match(project_id) or not _TRACE_ID.match(trace_id) or (
            control_trace_id is not None and not _TRACE_ID.match(control_trace_id)):
        return _unavailable("Invalid test view.")
    runtime = _runtime(runtime)
    if not runtime.configured:
        return _unavailable("Runtime telemetry is not configured.")
    table = f"`{runtime.database}`.`{runtime.table}`"
    ids = [trace_id] + ([control_trace_id] if control_trace_id else [])
    try:
        rows = runtime.rows(
            "SELECT TraceId AS trace_id, ProjectId AS backend_project_id, "
            "SpanAttributes['browser.frontend.project_id'] AS frontend_project_id, "
            "SpanAttributes['browser.frontend.revision_id'] AS frontend_revision_id "
            f"FROM {table} WHERE Eligible AND SpanName = 'browser.page' AND SpanAttributes['browser.route'] = '{TEST_ROUTE}' "
            f"AND TraceId IN ({_quoted(ids)}) AND Timestamp >= now() - INTERVAL 1 HOUR LIMIT 10", project_id, "")
    except Exception:  # noqa: BLE001 — network, auth, and query errors all mean "not available now"
        return _unavailable("The test view could not be read. Check the Runtime page and retry.")
    main = next((row for row in rows if row.get("trace_id") == trace_id), None)
    return {"available": True, "reason": None, "stored": main is not None,
            "backend_project_id": main.get("backend_project_id") if main else None,
            "frontend_project_id": (main.get("frontend_project_id") or None) if main else None,
            "frontend_revision_id": (main.get("frontend_revision_id") or None) if main else None,
            "control_stored": any(row.get("trace_id") == control_trace_id for row in rows) if control_trace_id else False}
