"""Route p95 regressions between revisions (.archcore/check-in-calendar/check-in-rules.spec.md 15-18, F4-F5;
plan T23-T25)."""
from __future__ import annotations

from checkins.latency import compare_routes, regressions

REV_NEW, REV_MID, REV_OLD = ("rev_" + c * 32 for c in "321")
REVISIONS = [{"revision_id": REV_NEW, "state": "ready"}, {"revision_id": REV_MID, "state": "ready"},
             {"revision_id": REV_OLD, "state": "ready"}]


def _route(route_id, p95, requests):
    method, path = route_id.split(":", 1)[1].split(" ", 1)
    return {"route_id": route_id, "method": method, "route": path, "p95_ms": p95, "requests": requests}


SUMMARIES = {
    REV_NEW: [_route("route:GET /orders", 230.0, 120), _route("route:POST /orders", 410.0, 40),
              _route("route:GET /health", 9.0, 900), _route("route:GET /new", 50.0, 80),
              _route("route:GET /rare", 900.0, 5)],
    REV_MID: [_route("route:GET /orders", 200.0, 300), _route("route:POST /orders", 400.0, 60),
              _route("route:GET /health", 3.0, 900), _route("route:GET /rare", 100.0, 50)],
    REV_OLD: [_route("route:GET /orders", 50.0, 300)],
}


def test_routes_slower_by_the_threshold_with_enough_requests():
    calls = []

    def summary(project_id, revision_id):
        calls.append(revision_id)
        return SUMMARIES[revision_id]

    result = compare_routes("pizza", REVISIONS, summary)
    assert (result["current_revision"], result["baseline_revision"]) == (REV_NEW, REV_MID)
    assert calls == [REV_NEW, REV_MID], "stops after the two newest revisions with traffic"
    by_route = {row["route_id"]: row for row in result["routes"]}
    assert set(by_route) == {"route:GET /orders", "route:POST /orders", "route:GET /health"}  # /new, /rare excluded
    assert by_route["route:GET /orders"]["increase_pct"] == 15.0
    assert by_route["route:GET /health"]["increase_pct"] == 200.0
    assert [r["route_id"] for r in regressions(result, 15)] == ["route:GET /health", "route:GET /orders"]
    assert [r["route_id"] for r in regressions(result, 16)] == ["route:GET /health"]


def test_revisions_without_traffic_are_skipped_and_one_revision_compares_nothing():
    summaries = {REV_NEW: [], REV_MID: SUMMARIES[REV_MID], REV_OLD: SUMMARIES[REV_OLD]}
    result = compare_routes("pizza", REVISIONS, lambda _p, rev: summaries[rev])
    assert (result["current_revision"], result["baseline_revision"]) == (REV_MID, REV_OLD)
    alone = compare_routes("pizza", REVISIONS[:1], lambda _p, rev: SUMMARIES[rev])
    assert (alone["current_revision"], alone["baseline_revision"], alone["routes"]) == (REV_NEW, None, [])
    not_ready = compare_routes("pizza", [{**REVISIONS[0], "state": "indexing"}, *REVISIONS[1:]],
                               lambda _p, rev: SUMMARIES[rev])
    assert not_ready["current_revision"] == REV_MID
