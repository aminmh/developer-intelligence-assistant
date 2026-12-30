"""When the back-end routes behind a front end's requests were last recorded, and how often. It reads Runtime's stored
requests and collects nothing itself. Spec: @.archcore/frontend-assist/request-handlers.spec.md
"""

from __future__ import annotations

from typing import Any
from urllib.error import URLError

from projects.frontend.request_evidence import NOT_IMPORTED, route_key


def recorded_routes(project_id: str, *, runtime: Any, hours: int) -> list[dict[str, Any]]:
    """Per method and route, over every stored revision: how many requests, and the first and last one's time."""
    rows = runtime.rows(
        "SELECT upper(SpanAttributes['http.request.method']) AS method, HttpRoute AS route, count() AS requests, "
        "toUnixTimestamp64Milli(min(Timestamp)) AS first, toUnixTimestamp64Milli(max(Timestamp)) AS last "
        f"FROM `{runtime.database}`.`{runtime.table}` "
        "WHERE ProjectId = {project_id:String} AND Eligible AND SpanKind = 'Server' "
        f"AND {NOT_IMPORTED} AND Timestamp >= now() - INTERVAL {int(hours)} HOUR "
        "GROUP BY method, route ORDER BY requests DESC LIMIT 5000", project_id, "")
    return [{"method": str(row.get("method") or ""), "route": str(row.get("route") or ""), "requests": int(row.get("requests") or 0),
             "first": int(row.get("first") or 0), "last": int(row.get("last") or 0)} for row in rows]


def usage_of(routes: set[str], recorded: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``routes`` ("METHOD path", as the code names them) with their recorded requests; 0 for one that was never recorded."""
    usage = {}
    for name in sorted(routes):
        method, _, path = name.partition(" ")
        wanted = route_key(path)
        rows = [row for row in recorded if route_key(row["route"]) == wanted and method in (row["method"], "ANY", "*")]
        usage[name] = {"requests": sum(row["requests"] for row in rows), "last": max((row["last"] for row in rows), default=None)}
    return usage


def usage_for_project(project_id: str, *, runtime: Any = None, handlers: dict[str, Any] | None = None, hours: int | None = None) -> dict[str, Any]:
    """For each back end of ``project_id`` whose routes are known: ``routes`` with their usage, over ``window_hours``, and
    ``since``, the first request Runtime has. The web server drops the back ends the caller cannot read."""
    from modules.registry import why_off
    from projects.frontend.handlers import handlers_for_project

    reason = why_off("runtime") if runtime is None else None
    if runtime is None and not reason:
        from telemetry.runtime import ClickHouseRuntime
        runtime = ClickHouseRuntime()
    if not reason and not runtime.configured:
        reason = "Runtime telemetry is not connected."
    if hours is None:
        from telemetry.clickhouse import runtime_sampling_policy
        hours = runtime_sampling_policy()["aggregation_retention_hours"]
    rows = []
    for row in (handlers or handlers_for_project(project_id))["back_ends"]:
        if not row["available"]:
            continue
        answer = {"project_id": row["project_id"], "available": False, "reason": reason, "window_hours": hours, "since": None, "routes": {}}
        rows.append(answer)
        if reason:
            continue
        try:
            recorded = recorded_routes(row["project_id"], runtime=runtime, hours=hours)
        except (URLError, OSError, ValueError, KeyError):
            answer["reason"] = "Runtime telemetry could not be read."
            continue
        if not recorded:
            answer["reason"] = "Runtime has no recorded request of this back end."
            continue
        named = {entry["route"] for found in row["handlers"].values() for entry in found}
        answer.update(available=True, since=min(item["first"] for item in recorded), routes=usage_of(named, recorded))
    return {"project_id": project_id, "back_ends": rows}
