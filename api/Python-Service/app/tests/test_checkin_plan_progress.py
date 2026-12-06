"""Progress, outcomes and the weekly round of an improvement plan
(.archcore/check-in-calendar/check-in-improvement-plan.spec.md, clauses 15-27)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from checkins import plan_outcomes as outcomes
from checkins.plan_evidence import Period, cq_id
from checkins.plan_progress import refresh, resolve_states, view
from checkins.plan_service import create_plan, refresh_due_plans
from checkins.plan_store import PlanStore
from checkins.store import CheckInStore
from tests.plan_fakes import NOW, FakeSources, ago, checkin, model_answer, set_status


@pytest.fixture()
def env(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    return store, PlanStore(store.path), FakeSources(store)


def _plan(env, tasks_for, *, days: int = 30, now=NOW):
    store, plans, sources = env
    return create_plan("pizza", Period(now - timedelta(days=days), now), checkin_store=store, plan_store=plans,
                       sources=sources, created_by="amin", model_call=model_answer(tasks_for), now=now)


def _seed_every_source(sources):
    sources.checks = [{"check_id": "c1", "state": "done", "report": {"x": 1}, "created_at": ago(2), "updated_at": ago(2)}]
    sources.findings = {"c1": [{"acceptance_key": "acc_g", "category": "replay", "severity": "high",
                                "effect": "needs_acceptance", "origin": "confirmed_source", "summary": "Route differs",
                                "acceptance": None}]}
    sources.report_rows = [{"report_id": "r1", "created_at": ago(2), "overall_score": 60,
                            "categories": {"security": {"score": 40}}}]
    sources.report_finding_rows = {"r1": [{"rule": "no-eval", "file": "a.py", "severity": "error", "category": "security"}]}
    sources.comparison = {"current_revision": "rev2", "baseline_revision": "rev1", "current_revision_created_at": ago(2),
                          "routes": [{"route_id": "r1", "method": "GET", "route": "/r1", "increase_pct": 60.0,
                                      "current_p95_ms": 160.0, "baseline_p95_ms": 100.0}]}
    sources.issues = [{"issue_id": "i1", "count": 200, "first_seen": ago(20), "last_seen": ago(1)}]
    sources.events = [{"event_id": "ce1", "source_id": "s1", "max_severity": "breaking", "created_at": ago(3)}]


ALL = ["gate:acc_g", cq_id("no-eval", "a.py"), "route:r1", "sentry:i1", "contract:ce1"]


def test_each_source_decides_when_its_evidence_is_resolved(env):
    store, plans, sources = env
    _seed_every_source(sources)
    plan = _plan(env, [{"title": "All", "evidence_ids": ALL}])
    evidence = plans.evidence(plan["plan_id"])
    assert set(resolve_states(plan, evidence, sources, NOW).values()) == {"present"}
    # newer check without the finding, newer report without rule+file, route back within 5%, contract superseded
    sources.checks.insert(0, {"check_id": "c2", "state": "done", "report": {"x": 1}, "created_at": ago(-1),
                              "updated_at": ago(-1)})
    sources.report_rows.insert(0, {"report_id": "r2", "created_at": ago(-1)})
    sources.comparison["routes"][0]["increase_pct"] = 3.0
    sources.events.insert(0, {"event_id": "ce2", "source_id": "s1", "max_severity": "safe", "created_at": ago(-1)})
    later = NOW + timedelta(days=4)
    sources.issues[0]["last_seen"] = NOW.isoformat()  # quiet for 4 days by `later`
    states = resolve_states(plan, evidence, sources, later)
    assert states == {ref: "resolved" for ref in ALL}


def test_an_accepted_gate_finding_counts_as_accepted_and_a_missing_route_stays_unknown(env):
    store, plans, sources = env
    _seed_every_source(sources)
    plan = _plan(env, [{"title": "All", "evidence_ids": ALL}])
    sources.checks.insert(0, {"check_id": "c2", "state": "done", "report": {"x": 1}, "created_at": ago(-1),
                              "updated_at": ago(-1)})
    sources.findings["c2"] = [{**sources.findings["c1"][0], "acceptance": {"by": "lead"}}]
    sources.comparison["routes"] = []
    states = resolve_states(plan, plans.evidence(plan["plan_id"]), sources, NOW + timedelta(days=1))
    assert states["gate:acc_g"] == "accepted" and states["route:r1"] == "unknown"


def test_an_unreadable_source_keeps_the_last_state(env):
    store, plans, sources = env
    _seed_every_source(sources)
    plan = _plan(env, [{"title": "All", "evidence_ids": ALL}])
    sources.broken.update({"gate", "code_quality", "routes", "sentry", "contracts"})
    assert set(resolve_states(plan, plans.evidence(plan["plan_id"]), sources, NOW).values()) == {"present"}


def test_a_task_closes_on_its_evidence_and_reopens_when_it_comes_back(env):
    store, plans, sources = env
    first = checkin(store, "custom:1", source="custom", rule_id="rule-1")
    plan = _plan(env, [{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    set_status(store, first["id"], "resolved")
    assert refresh(plans, plan, sources, now=NOW)["closed"] == 1
    [task] = plans.tasks(plan["plan_id"])
    assert task["status"] == "done" and task["auto_closed"] and task["outcome"] == "pending"
    assert task["outcome_before"]["kind"] == "recurrence"
    # the observation window is the period length, between 7 and 14 days
    assert task["observed_until"] == (NOW + timedelta(days=14)).isoformat()
    set_status(store, first["id"], "open")
    assert refresh(plans, plan, sources, now=NOW)["reopened"] == 1
    [task] = plans.tasks(plan["plan_id"])
    assert task["status"] == "in_progress" and not task["auto_closed"]


def test_a_dismissed_check_in_closes_a_task_but_is_counted_apart(env):
    store, plans, sources = env
    first = checkin(store, "custom:1", source="custom")
    plan = _plan(env, [{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    set_status(store, first["id"], "dismissed")
    refresh(plans, plan, sources, now=NOW)
    shown = view(plans, plans.plan(plan["plan_id"]), sources, now=NOW)
    assert shown["summary"]["evidence_resolved"] == 0 and shown["summary"]["evidence_dismissed"] == 1
    assert shown["tasks"][0]["status"] == "done"


def test_the_outcome_waits_for_the_window_then_compares_before_and_after(env):
    store, plans, sources = env
    sources.issues = [{"issue_id": "i1", "count": 200, "first_seen": ago(20), "last_seen": ago(1)}]
    plan = _plan(env, [{"title": "Stop the error", "evidence_ids": ["sentry:i1"]}], days=7)
    sources.issues = []  # gone from Sentry: resolved
    refresh(plans, plan, sources, now=NOW)
    [task] = plans.tasks(plan["plan_id"])
    assert task["outcome"] == "pending" and task["outcome_before"]["value"] is None  # issue gone at close: no rate
    later = NOW + timedelta(days=8)
    refresh(plans, plan, sources, now=later)
    [task] = plans.tasks(plan["plan_id"])
    assert task["outcome"] == "not_measurable"  # never shown as improved without data on both sides


def test_sentry_outcome_is_a_rate_before_against_after(env):
    store, plans, sources = env
    sources.issues = [{"issue_id": "i1", "count": 200, "first_seen": ago(20), "last_seen": ago(1)}]
    plan = _plan(env, [{"title": "Stop the error", "evidence_ids": ["sentry:i1"]}], days=7)
    close_at = NOW + timedelta(days=4)  # quiet for 72 hours: resolved
    refresh(plans, plan, sources, now=close_at)
    [task] = plans.tasks(plan["plan_id"])
    assert task["outcome_before"]["value"] == 10.0  # 200 events over 20 days
    sources.issues[0]["count"] = 207  # 7 more events over the 7-day window
    refresh(plans, plan, sources, now=close_at + timedelta(days=7))
    [task] = plans.tasks(plan["plan_id"])
    assert task["outcome"] == "improved" and task["outcome_after"]["value"] == 1.0


def test_a_metric_that_got_worse_reopens_the_task(env):
    store, plans, sources = env
    first = checkin(store, "custom:1", source="custom", rule_id="rule-1", created=ago(20))
    plan = _plan(env, [{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    set_status(store, first["id"], "resolved")
    refresh(plans, plan, sources, now=NOW)  # before: 1 check-in of rule-1 in 30 days
    for n in range(3):
        checkin(store, f"custom:new{n}", source="custom", rule_id="rule-1", created=(NOW + timedelta(days=n + 1)).isoformat())
        set_status(store, store.find("pizza", f"custom:new{n}")["id"], "resolved")
    refresh(plans, plan, sources, now=NOW + timedelta(days=15))
    [task] = plans.tasks(plan["plan_id"])
    assert task["outcome"] == "regressed" and task["status"] == "in_progress"


def test_judging_outcomes():
    assert outcomes.judge(10, 7) == "improved" and outcomes.judge(10, 0) == "improved"
    assert outcomes.judge(10, 9) == "unchanged" and outcomes.judge(10, 13) == "regressed"
    assert outcomes.judge(0, 0) == "unchanged" and outcomes.judge(0, 2) == "regressed"
    assert outcomes.judge(None, 3) == outcomes.judge(3, None) == "not_measurable"


def test_the_scorecard_shows_a_delta_only_when_both_sides_are_known():
    rows = {row["key"]: row for row in outcomes.scorecard(
        {"active_checkins": {"value": 6}, "cq_overall_score": {"value": 60}, "slow_routes": {"value": None}},
        {"active_checkins": {"value": 2}, "cq_overall_score": {"value": 70}, "slow_routes": {"value": 1}})}
    assert rows["active_checkins"]["delta"] == -4 and rows["active_checkins"]["better"] is True
    assert rows["cq_overall_score"]["better"] is True
    assert rows["slow_routes"]["delta"] is None and rows["slow_routes"]["better"] is None


def test_the_weekly_round_refreshes_and_asks_the_model_only_when_opted_in(env):
    store, plans, sources = env
    first = checkin(store, "custom:1", source="custom")
    _plan(env, [{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    calls = model_answer([{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    week = NOW + timedelta(days=7)
    assert refresh_due_plans(store, now=NOW + timedelta(days=2), sources=sources, plan_store=plans,
                             may_regenerate=lambda _: True, model_call=calls) == {"refreshed": 0, "regenerated": 0,
                                                                                  "failed": 0}
    counts = refresh_due_plans(store, now=week, sources=sources, plan_store=plans, may_regenerate=lambda _: True,
                               model_call=calls)
    assert counts["refreshed"] == 1 and counts["regenerated"] == 0 and not calls.calls
    plans.save_settings("pizza", weekly_refresh=True, auto_regenerate=True)
    with plans._connect() as db:  # the refresh snapshot above was taken now; make it a week old again
        db.execute("UPDATE improvement_plan_snapshots SET taken_at=?", (NOW.isoformat(),))
    counts = refresh_due_plans(store, now=week, sources=sources, plan_store=plans, may_regenerate=lambda _: False,
                               model_call=calls)
    assert counts["regenerated"] == 0 and not calls.calls  # no consent or no remote model: no call
    with plans._connect() as db:
        db.execute("UPDATE improvement_plan_snapshots SET taken_at=?", (NOW.isoformat(),))
    counts = refresh_due_plans(store, now=week, sources=sources, plan_store=plans, may_regenerate=lambda _: True,
                               model_call=calls)
    assert counts["regenerated"] == 1 and plans.current("pizza")["trigger"] == "weekly"
