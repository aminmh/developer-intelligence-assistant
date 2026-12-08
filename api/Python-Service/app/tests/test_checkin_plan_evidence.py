"""The evidence pack and computed priority of an improvement plan
(.archcore/check-in-calendar/check-in-improvement-plan.spec.md, clauses 1-6)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from checkins.plan_evidence import PlanInputError, Period, collect_pack, cq_id, parse_period
from checkins.plan_priority import band, item_score, task_score
from checkins.store import CheckInStore
from tests.plan_fakes import NOW, FakeSources, ago, checkin


@pytest.fixture()
def sources(tmp_path):
    return FakeSources(CheckInStore(tmp_path / "checkins.sqlite"))


def _period(days: int = 30) -> Period:
    return Period(NOW - timedelta(days=days), NOW)


def test_the_period_is_whole_days_ending_no_later_than_today():
    period = parse_period(None, None, now=NOW)
    assert round(period.days) == 30 and period.end == NOW
    assert parse_period("2026-11-01", "2026-11-30", now=NOW).as_dict()["from"].startswith("2026-11-01T00:00:00")
    for start, end, message in (("2026-12-01", "2026-12-09", "future"), ("2026-11-10", "2026-11-01", "starts after"),
                                ("2026-01-01", "2026-12-01", "at most 180"), ("12/01/2026", None, "YYYY-MM-DD")):
        with pytest.raises(PlanInputError, match=message):
            parse_period(start, end, now=NOW)


def test_only_evidence_inside_the_period_is_kept(sources):
    recent = checkin(sources.store, "sentry:1", created=ago(3))
    checkin(sources.store, "sentry:2", created=ago(40))
    pack = collect_pack("pizza", _period(7), sources, now=NOW)
    assert [item["id"] for item in pack["items"]] == [f"checkin:{recent['id']}"]
    assert pack["coverage"]["checkins"]["status"] == "ok"
    # sources with nothing in the period say so, apart from sources that could not be read
    assert pack["coverage"]["gate"]["status"] == "empty"


def test_a_source_that_fails_is_noted_and_skipped(sources):
    checkin(sources.store, "sentry:1")
    sources.broken.add("sentry")
    pack = collect_pack("pizza", _period(), sources, now=NOW)
    assert pack["coverage"]["sentry"] == {"status": "unavailable", "count": 0, "reason": "sentry could not be read."}
    assert len(pack["items"]) == 1


def test_ids_are_stable_across_new_reports_and_checks(sources):
    sources.report_rows = [{"report_id": "r2", "created_at": ago(1)}]
    sources.report_finding_rows = {"r2": [
        {"rule": "no-eval", "file": "a.py", "line": 40, "category": "security", "severity": "error", "message": "eval"},
        {"rule": "no-eval", "file": "a.py", "line": 90, "category": "security", "severity": "error", "message": "eval"}]}
    sources.checks = [{"check_id": "chk_2", "state": "done", "report": {"check_id": "chk_2"}, "updated_at": ago(1), "created_at": ago(1)}]
    sources.findings = {"chk_2": [{"acceptance_key": "acc_1", "finding_id": "fnd_new", "category": "static_rules",
                                   "severity": "blocker", "effect": "blocks", "origin": "confirmed_source",
                                   "summary": "Introduced finding", "acceptance": None}]}
    pack = collect_pack("pizza", _period(), sources, now=NOW)
    by_id = {item["id"]: item for item in pack["items"]}
    # a moved line is the same finding: one id from rule and file, counted twice
    assert by_id[cq_id("no-eval", "a.py")]["facts"]["occurrences"] == 2
    # the gate id is the acceptance key, which does not change with each check
    assert by_id["gate:acc_1"]["severity"] == "critical" and by_id["gate:acc_1"]["facts"]["effect"] == "blocks"


def test_titles_are_redacted_and_capped(sources):
    checkin(sources.store, "custom:1", source="custom")
    with sources.store._connect() as db:
        db.execute("UPDATE check_ins SET title=?", ("api_key = 'sk-live-123' " + "x" * 400,))
    item = collect_pack("pizza", _period(), sources, now=NOW)["items"][0]
    assert "sk-live-123" not in item["title"] and len(item["title"]) <= 200


def test_a_route_already_tracked_by_a_check_in_is_not_listed_twice(sources):
    checkin(sources.store, "route:r1", source="runtime", evidence={"route_id": "r1", "increase_pct": 40})
    sources.comparison = {"current_revision": "rev2", "baseline_revision": "rev1", "current_revision_created_at": ago(2),
                          "routes": [{"route_id": route, "method": "GET", "route": f"/{route}", "increase_pct": 40.0,
                                      "current_p95_ms": 140.0, "baseline_p95_ms": 100.0} for route in ("r1", "r2")]}
    ids = [item["id"] for item in collect_pack("pizza", _period(), sources, now=NOW)["items"]]
    assert "route:r2" in ids and "route:r1" not in ids


def test_untracked_sentry_issues_and_breaking_contracts(sources):
    checkin(sources.store, "sentry:tracked")
    sources.issues = [{"issue_id": "tracked", "count": 900, "last_seen": ago(1)},
                      {"issue_id": "loose", "count": 150, "last_seen": ago(1), "exception_type": "KeyError"}]
    sources.events = [{"event_id": "ce_new", "source_id": "s1", "max_severity": "breaking", "created_at": ago(2)},
                      {"event_id": "ce_old", "source_id": "s1", "max_severity": "breaking", "created_at": ago(5)},
                      {"event_id": "ce_fixed", "source_id": "s2", "max_severity": "safe", "created_at": ago(1)},
                      {"event_id": "ce_gone", "source_id": "s2", "max_severity": "breaking", "created_at": ago(3)}]
    ids = {item["id"] for item in collect_pack("pizza", _period(), sources, now=NOW)["items"]}
    assert "sentry:loose" in ids and "sentry:tracked" not in ids
    # only the newest change of a contract counts; a later safe version supersedes a break
    assert {i for i in ids if i.startswith("contract:")} == {"contract:ce_new"}


def test_priority_is_computed_and_the_same_for_the_same_input():
    blocker = {"severity": "critical", "facts": {"effect": "blocks"}}
    assert item_score(blocker) == item_score(dict(blocker)) == 65.0
    recurring = {"severity": "high", "facts": {"reopen_count": 2, "overdue_days": 3, "event_count": 999}}
    assert item_score(recurring) == pytest.approx(20 * 2 + 6 + 15, abs=0.01)
    inferred = {"severity": "critical", "facts": {"origin": "inferred"}}
    assert item_score(inferred) == 30.0
    assert task_score([65, 20, 20]) == 75.0
    assert [band(70), band(30), band(5)] == ["P0", "P1", "P2"]


def test_a_contract_break_the_gate_reports_is_listed_once_as_the_gate_finding(sources):
    sources.events = [{"event_id": "ce_1", "source_id": "orders-api", "max_severity": "breaking", "created_at": ago(2)},
                      {"event_id": "ce_2", "source_id": "users-api", "max_severity": "breaking", "created_at": ago(2)}]
    sources.checks = [{"check_id": "chk_1", "state": "done", "report": {"check_id": "chk_1"}, "updated_at": ago(1),
                       "created_at": ago(1)}]
    sources.findings = {"chk_1": [{"acceptance_key": "acc_c", "category": "api_compatibility", "severity": "blocker",
                                   "effect": "blocks", "origin": "confirmed_source", "summary": "GET /orders: removed",
                                   "acceptance": None,
                                   "evidence": [{"type": "contract_diff", "source_id": "orders-api", "code": "removed"}]}]}
    pack = collect_pack("pizza", _period(), sources, now=NOW)
    ids = {item["id"] for item in pack["items"]}
    assert "gate:acc_c" in ids and "contract:ce_1" not in ids
    assert "contract:ce_2" in ids  # a contract the gate did not compare still counts on its own
    assert pack["coverage"]["contracts"] == {"status": "ok", "count": 1, "total": 2, "covered_by_gate": 1}


def test_contracts_covered_only_by_the_gate_are_not_reported_as_empty(sources):
    sources.events = [{"event_id": "ce_1", "source_id": "orders-api", "max_severity": "breaking", "created_at": ago(2)}]
    sources.checks = [{"check_id": "chk_1", "state": "done", "report": {"check_id": "chk_1"}, "updated_at": ago(1),
                       "created_at": ago(1)}]
    sources.findings = {"chk_1": [{"acceptance_key": "acc_c", "category": "api_compatibility", "severity": "blocker",
                                   "effect": "blocks", "summary": "removed", "acceptance": None,
                                   "evidence": [{"type": "contract_diff", "source_id": "orders-api"}]}]}
    coverage = collect_pack("pizza", _period(), sources, now=NOW)["coverage"]["contracts"]
    assert coverage["status"] == "ok" and coverage["count"] == 0 and coverage["covered_by_gate"] == 1


def test_backlog_issues_reach_the_plan_marked_as_backlog(sources):
    sources.store.start_backlog("pizza", ago(10))
    sources.issues = [{"issue_id": "old", "count": 400, "first_seen": ago(60), "last_seen": ago(1)},
                      {"issue_id": "new", "count": 50, "first_seen": ago(5), "last_seen": ago(1)}]
    facts = {item["id"]: item["facts"]["backlog"] for item in collect_pack("pizza", _period(), sources, now=NOW)["items"]}
    assert facts == {"sentry:old": True, "sentry:new": False}
