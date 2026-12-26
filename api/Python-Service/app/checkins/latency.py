"""Route p95 regressions between revisions, as trend check-ins
(.archcore/check-in-calendar/check-in-rules.spec.md 15-18, F4-F5;
.archcore/check-in-calendar/check-in-rules-compare-revisions-and-map-codeowners.adr.md decision 1).

The newest ready revision with route traffic is compared with the next older one that has traffic. Span retention is
7 days by default, so the baseline is a revision, not a calendar window. Sentry-imported traces are sampled, so a route
counts only with ``MIN_REQUESTS`` on both revisions.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from checkins.policy import assign_owner, due_at
from checkins.store import parse_time

MIN_REQUESTS = 20
RECOVERED_WITHIN_PCT = 5.0
MAX_REVISIONS_SCANNED = 10

RouteSummary = Callable[[str, str], list[dict[str, Any]]]


def runtime_route_summary(project_id: str, revision_id: str) -> list[dict[str, Any]]:
    """Per-route requests and p95 of one revision from the Runtime rollups; raises when it cannot be read."""
    from modules.registry import require_on

    require_on("runtime")
    from telemetry.runtime import ClickHouseRuntime

    summary = ClickHouseRuntime().summary(project_id, revision_id, set())
    if summary.get("available") is False:  # not configured or failing: report it rather than claim no traffic
        raise RuntimeError(str(summary.get("reason") or "Runtime data is unavailable.")[:200])
    return summary.get("routes") or []


def compare_routes(project_id: str, revisions: list[dict[str, Any]], route_summary: RouteSummary, *,
                   min_requests: int = MIN_REQUESTS) -> dict[str, Any]:
    """Per-route p95 of the newest revision with traffic against the one before it (newest-first ``revisions``)."""
    found: list[tuple[dict[str, Any], dict[str, dict[str, Any]]]] = []
    for revision in revisions[:MAX_REVISIONS_SCANNED]:
        if revision.get("state") != "ready":
            continue
        routes = {row["route_id"]: row for row in route_summary(project_id, revision["revision_id"])
                  if row.get("route_id") and int(row.get("requests") or 0) > 0}
        if routes:
            found.append((revision, routes))
            if len(found) == 2:
                break
    if not found:
        return {"current_revision": None, "baseline_revision": None, "current_revision_created_at": None, "routes": []}
    current_revision, current = found[0]
    result = {"current_revision": current_revision["revision_id"], "baseline_revision": None,
              "current_revision_created_at": current_revision.get("created_at"), "routes": []}
    if len(found) < 2:
        return result
    baseline_revision, baseline = found[1]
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
    return {**result, "baseline_revision": baseline_revision["revision_id"], "routes": compared}


def regressions(comparison: dict[str, Any], min_increase_pct: float) -> list[dict[str, Any]]:
    """Routes whose p95 rose by at least ``min_increase_pct`` percent, largest increase first."""
    return [row for row in comparison["routes"] if row["increase_pct"] >= min_increase_pct]


# ---- trend check-ins (spec 16-18) ----------------------------------------------------------------------------------------

ACTOR = "runtime"


def _route_rule(rules: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((rule for rule in rules if rule.get("enabled") and rule["when"]["event"] == "route_p95_regression"), None)


def _title(row: dict[str, Any]) -> str:
    return (f"{row.get('method') or ''} {row.get('route') or row['route_id']} p95 up {row['increase_pct']}% "
            f"({row['baseline_p95_ms']:g} → {row['current_p95_ms']:g} ms)").strip()[:300]


def _evidence(row: dict[str, Any], comparison: dict[str, Any], opened_baseline: float) -> dict[str, Any]:
    return {**{key: row.get(key) for key in ("route_id", "method", "route", "current_p95_ms", "baseline_p95_ms",
                                              "increase_pct", "current_requests", "baseline_requests")},
            "current_revision": comparison["current_revision"], "baseline_revision": comparison["baseline_revision"],
            "opened_baseline_p95_ms": opened_baseline}


def _newer_than(created_at: str | None, moment: str | None) -> bool:
    if not created_at or not moment:
        return False
    try:
        return parse_time(created_at) > parse_time(moment)
    except ValueError:
        return False


def derive_latency(project_id: str, store: Any, rules: list[dict[str, Any]], comparison: dict[str, Any], *,
                   sync_owner: str | None = None, now: Any = None) -> dict[str, int]:
    """Open, refresh, reopen and resolve the project's trend check-ins from one route comparison."""
    counts = {"created": 0, "updated": 0, "reopened": 0, "resolved": 0}
    rule = _route_rule(rules)
    if rule is None or not comparison.get("routes"):
        return counts
    moment = now or datetime.now(timezone.utc)
    threshold = rule["when"].get("min_increase_pct", 15)
    for row in comparison["routes"]:
        key = f"route:{row['route_id']}"
        existing = store.find(project_id, key)
        if existing is None:
            if row["increase_pct"] < threshold:
                continue
            then = rule["then"]
            severity = "medium" if then["severity"] == "from_count" else then["severity"]
            owner = assign_owner([s for s in then["assign"] if s != "codeowners"], store=store, project_id=project_id,
                                 sync_owner=sync_owner)  # a route names no file, so CODEOWNERS does not apply
            store.create(project_id, key, title=_title(row), kind="trend", source="runtime", severity=severity,
                         evidence=_evidence(row, comparison, row["baseline_p95_ms"]), actor=ACTOR, owner_sub=owner,
                         due_at=due_at(severity, days=then["due_days"]), rule_id=rule["id"],
                         rule_version=rule.get("version"), quiet_hours=rule["verify"]["quiet_hours"])
            counts["created"] += 1
            continue
        opened = float(existing["evidence"].get("opened_baseline_p95_ms") or row["baseline_p95_ms"])
        store.update(existing["id"], evidence=_evidence(row, comparison, opened), actor=ACTOR)
        current = float(row["current_p95_ms"])
        still_slow = current >= opened * (1 + threshold / 100)
        status = existing["status"]
        if status == "awaiting_verification":
            after_done = _newer_than(comparison.get("current_revision_created_at"), existing["done_at"])
            if after_done and still_slow:
                store.transition(existing["id"], "open", actor=ACTOR, reason="verification_failed")
                counts["reopened"] += 1
            elif (current <= opened * (1 + RECOVERED_WITHIN_PCT / 100) and existing["done_at"]
                  and moment - parse_time(existing["done_at"]) >= timedelta(hours=existing.get("quiet_hours") or 72)):
                store.transition(existing["id"], "resolved", actor=ACTOR, reason="recovered")
                counts["resolved"] += 1
            else:
                counts["updated"] += 1
        elif status == "resolved" and row["increase_pct"] >= threshold:
            store.transition(existing["id"], "open", actor=ACTOR, reason="regressed")
            counts["reopened"] += 1
        else:
            counts["updated"] += 1  # open, in progress, snoozed and dismissed keep their status
    return counts
