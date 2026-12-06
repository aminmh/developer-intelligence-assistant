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


# ---- trend check-ins (spec 16-18; plan T24) ----------------------------------------------------------------------------

import sqlite3  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from checkins.latency import derive_latency  # noqa: E402
from checkins.rules import parse_rule  # noqa: E402
from checkins.store import CheckInStore  # noqa: E402

ROUTE_RULE = parse_rule("id: slow\nname: Slow routes\nwhen: {event: route_p95_regression, min_increase_pct: 15}\n"
                        "then: {severity: high, assign: [project_owner]}\nverify: {quiet_hours: 1}\n")
ISSUE_ONLY = parse_rule("id: issues\nname: Issues\nwhen: {event: new_issue}\n")


def _iso(hours_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


def _comparison(current_rev: str, created_hours_ago: float, p95: float, baseline_p95: float = 200.0) -> dict:
    return {"current_revision": current_rev, "baseline_revision": REV_OLD, "current_revision_created_at": _iso(created_hours_ago),
            "routes": [{"route_id": "route:GET /orders", "method": "GET", "route": "/orders", "current_p95_ms": p95,
                        "baseline_p95_ms": baseline_p95, "increase_pct": round((p95 - baseline_p95) / baseline_p95 * 100, 1),
                        "current_requests": 100, "baseline_requests": 100}]}


def _mark_done(store: CheckInStore, check_in_id: str, hours_ago: float) -> None:
    store.transition(check_in_id, "awaiting_verification", actor="amin")
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE check_ins SET done_at=? WHERE id=?", (_iso(hours_ago), check_in_id))


def test_trend_checkin_opens_then_resolves_when_the_route_recovers(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    store.set_default_owner("pizza", "sara")
    opened = derive_latency("pizza", store, [ISSUE_ONLY, ROUTE_RULE], _comparison(REV_MID, 30, 240.0))
    assert opened == {"created": 1, "updated": 0, "reopened": 0, "resolved": 0}
    (check_in,) = store.list(project_id="pizza")
    assert (check_in["fingerprint"], check_in["kind"], check_in["source"], check_in["severity"], check_in["owner_sub"],
            check_in["rule_id"]) == ("route:route:GET /orders", "trend", "runtime", "high", "sara", "slow")
    assert check_in["evidence"]["opened_baseline_p95_ms"] == 200.0 and "20.0%" in check_in["title"]
    again = derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_MID, 30, 250.0))
    assert again["updated"] == 1
    kept = store.get(check_in["id"])["evidence"]
    assert (kept["current_p95_ms"], kept["opened_baseline_p95_ms"]) == (250.0, 200.0)
    _mark_done(store, check_in["id"], hours_ago=2)
    # A newer revision: this route is back to 205 ms, within 5% of the 200 ms it had when the check-in opened.
    recovered = derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_NEW, 1, 205.0, baseline_p95=250.0))
    assert recovered["resolved"] == 1
    assert store.get(check_in["id"])["status"] == "resolved"
    assert store.activity(check_in["id"])[-1]["reason"] == "recovered"


def test_still_slow_on_a_newer_revision_reopens(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_MID, 30, 240.0))
    check_in = store.list(project_id="pizza")[0]
    _mark_done(store, check_in["id"], hours_ago=10)
    older = derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_MID, 30, 240.0))
    assert older["reopened"] == 0, "the revision is older than the done mark"
    # Newer revision, flat against its predecessor but still 20% over the opening baseline.
    newer = derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_NEW, 1, 240.0, baseline_p95=240.0))
    assert newer["reopened"] == 1
    assert store.activity(check_in["id"])[-1]["reason"] == "verification_failed"


def test_resolved_trend_checkin_reopens_when_the_route_slows_again(tmp_path):
    """Rules spec 21, recorded at closeout."""
    store = CheckInStore(tmp_path / "checkins.sqlite")
    derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_MID, 30, 240.0))
    check_in = store.list(project_id="pizza")[0]
    _mark_done(store, check_in["id"], hours_ago=100)
    assert derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_MID, 30, 200.0))["resolved"] == 1
    again = derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_NEW, 1, 260.0))
    assert again["reopened"] == 1
    assert store.get(check_in["id"])["status"] == "open"
    assert store.activity(check_in["id"])[-1]["reason"] == "regressed"


def test_no_enabled_route_rule_changes_nothing_and_dismissed_stays(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    assert derive_latency("pizza", store, [ISSUE_ONLY], _comparison(REV_MID, 30, 400.0))["created"] == 0
    assert store.list(project_id="pizza") == []
    derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_MID, 30, 400.0))
    check_in = store.list(project_id="pizza")[0]
    store.transition(check_in["id"], "dismissed", actor="amin", reason="noise")
    derive_latency("pizza", store, [ROUTE_RULE], _comparison(REV_NEW, 1, 500.0))
    assert store.get(check_in["id"])["status"] == "dismissed"


def test_comparison_names_the_current_revision_creation_time():
    revisions = [{**REVISIONS[0], "created_at": "2026-12-05T10:00:00+00:00"}, *REVISIONS[1:]]
    result = compare_routes("pizza", revisions, lambda _p, rev: SUMMARIES[rev])
    assert result["current_revision_created_at"] == "2026-12-05T10:00:00+00:00"


# ---- after Sentry syncs (spec F4-F5; plan T25) ---------------------------------------------------------------------

def test_sync_runs_the_latency_check_and_survives_clickhouse_errors(tmp_path, monkeypatch):
    from checkins.rules import RuleStore
    from telemetry.sentry.sync import claim_sync, run_sync
    from tests.test_sentry_import import ISSUE, Fakes, _sentry

    RuleStore(tmp_path / "checkins.sqlite").save_all("pizza", [
        "id: issues\nname: Issues\nwhen: {event: new_issue}\n",
        "id: slow\nname: Slow\nwhen: {event: route_p95_regression, min_increase_pct: 15}\n"], user="amin")

    def sync(route_summary):
        fakes = Fakes(tmp_path, _sentry([ISSUE]))
        fakes.connect(monkeypatch)
        monkeypatch.setattr(fakes.deps.registry, "project_revisions", lambda _p: REVISIONS, raising=False)
        fakes.deps.route_summary = route_summary
        return run_sync("pizza", "t", claim_sync("pizza", fakes.deps), fakes.deps)

    result = sync(lambda _p, rev: SUMMARIES[rev])
    assert result["status"] == "succeeded"
    assert result["latency"]["created"] == 2  # GET /health +200 %, GET /orders +15 %
    fingerprints = {c["fingerprint"] for c in CheckInStore(tmp_path / "checkins.sqlite").list(project_id="pizza")}
    assert fingerprints == {"sentry:42", "route:route:GET /health", "route:route:GET /orders"}

    def down(_p, _rev):
        raise ConnectionError("ClickHouse is down")

    failed = sync(down)
    assert (failed["status"], failed.get("latency_failed")) == ("succeeded", True)
    assert len(CheckInStore(tmp_path / "checkins.sqlite").list(project_id="pizza")) == 3


def test_sync_skips_the_latency_check_without_an_enabled_route_rule(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync
    from tests.test_sentry_import import ISSUE, Fakes, _sentry

    fakes = Fakes(tmp_path, _sentry([ISSUE]))
    fakes.connect(monkeypatch)

    def never(_p, _rev):
        raise AssertionError("the latency check must not run")

    fakes.deps.route_summary = never
    result = run_sync("pizza", "t", claim_sync("pizza", fakes.deps), fakes.deps)  # default templates: route rule off
    assert "latency" not in result and "latency_failed" not in result
