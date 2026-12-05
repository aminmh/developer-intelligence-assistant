"""Route p95 regressions between revisions, as trend check-ins
(.archcore/check-in-calendar/check-in-rules.spec.md 15-18, F4-F5;
.archcore/check-in-calendar/check-in-rules-compare-revisions-and-map-codeowners.adr.md decision 1).

The newest ready revision with route traffic is compared with the next older one that has traffic. Span retention is
7 days by default, so the baseline is a revision, not a calendar window. Sentry-imported traces are sampled, so a route
counts only with ``MIN_REQUESTS`` on both revisions.
"""
from __future__ import annotations

from typing import Any, Callable

MIN_REQUESTS = 20
RECOVERED_WITHIN_PCT = 5.0
MAX_REVISIONS_SCANNED = 10

RouteSummary = Callable[[str, str], list[dict[str, Any]]]


def compare_routes(project_id: str, revisions: list[dict[str, Any]], route_summary: RouteSummary, *,
                   min_requests: int = MIN_REQUESTS) -> dict[str, Any]:
    """Per-route p95 of the newest revision with traffic against the one before it (newest-first ``revisions``)."""
    found: list[tuple[str, dict[str, dict[str, Any]]]] = []
    for revision in revisions[:MAX_REVISIONS_SCANNED]:
        if revision.get("state") != "ready":
            continue
        routes = {row["route_id"]: row for row in route_summary(project_id, revision["revision_id"])
                  if row.get("route_id") and int(row.get("requests") or 0) > 0}
        if routes:
            found.append((revision["revision_id"], routes))
            if len(found) == 2:
                break
    if not found:
        return {"current_revision": None, "baseline_revision": None, "routes": []}
    current_id, current = found[0]
    if len(found) < 2:
        return {"current_revision": current_id, "baseline_revision": None, "routes": []}
    baseline_id, baseline = found[1]
    compared = []
    for route_id, now in current.items():
        before = baseline.get(route_id)
        if (before is None or int(now["requests"]) < min_requests or int(before["requests"]) < min_requests
                or not before.get("p95_ms")):
            continue
        current_p95, baseline_p95 = float(now["p95_ms"]), float(before["p95_ms"])
        compared.append({"route_id": route_id, "method": now.get("method"), "route": now.get("route"),
                         "current_p95_ms": round(current_p95, 2), "baseline_p95_ms": round(baseline_p95, 2),
                         "increase_pct": round((current_p95 - baseline_p95) / baseline_p95 * 100, 1),
                         "current_requests": int(now["requests"]), "baseline_requests": int(before["requests"])})
    compared.sort(key=lambda row: (-row["increase_pct"], row["route_id"]))
    return {"current_revision": current_id, "baseline_revision": baseline_id, "routes": compared}


def regressions(comparison: dict[str, Any], min_increase_pct: float) -> list[dict[str, Any]]:
    """Routes whose p95 rose by at least ``min_increase_pct`` percent, largest increase first."""
    return [row for row in comparison["routes"] if row["increase_pct"] >= min_increase_pct]
