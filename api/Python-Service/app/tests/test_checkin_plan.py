"""Writing and storing an improvement plan (.archcore/check-in-calendar/check-in-improvement-plan.spec.md, clauses 7-14)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from checkins.improvement_plan import PlanError, build_prompt, normalize_plan
from checkins.plan_evidence import Period
from checkins.plan_service import NothingToPlan, create_plan
from checkins.plan_store import InvalidTaskMove, PlanStore
from checkins.store import CheckInStore
from tests.plan_fakes import NOW, FakeSources, checkin, model_answer


def _item(ref: str, score: float, owner: str | None = None, source: str = "checkins") -> dict:
    return {"id": ref, "source": source, "kind": "k", "severity": "high", "title": ref, "score": score,
            "facts": {"owner_sub": owner}, "observed_at": None}


ITEMS = [_item("checkin:a", 80, "dev-1"), _item("checkin:b", 30, "dev-2"), _item("checkin:c", 10),
         _item("checkin:d", 70)]
KNOWN = {item["id"] for item in ITEMS}


def test_only_known_evidence_is_kept_and_each_id_goes_to_one_task():
    raw = {"summary": "s", "tasks": [
        {"title": "Fix A", "evidence_ids": ["checkin:a", "checkin:zzz"], "owner_hint": "dev-9", "effort": "XL",
         "metric": "made_up"},
        {"title": "Fix A again", "evidence_ids": ["checkin:a"]},
        {"title": "Fix B and C", "evidence_ids": ["checkin:b", "checkin:c"], "owner_hint": "dev-2", "effort": "S"},
        {"title": "Nothing real", "evidence_ids": ["missing"]}]}
    plan = normalize_plan(raw, ITEMS, KNOWN, ["dev-1", "dev-2"])
    titles = [task["title"] for task in plan["tasks"]]
    assert "Fix A again" not in titles and "Nothing real" not in titles
    first = plan["tasks"][0]
    assert first["evidence_ids"] == ["checkin:a"] and first["band"] == "P0"
    # a hint outside the candidates falls back to the linked check-ins' owner; unknown values get defaults
    assert first["suggested_owner"] == "dev-1" and first["effort"] == "M" and first["metric"] == "weighted_risk"
    assert plan["label"] == "hypothesis"


def test_an_uncited_p0_item_becomes_a_task_of_its_own_and_bands_order_the_plan():
    raw = {"tasks": [{"title": "Low first", "evidence_ids": ["checkin:c"]},
                     {"title": "Fix A", "evidence_ids": ["checkin:a"]}]}
    plan = normalize_plan(raw, ITEMS, KNOWN, [])
    assert [(t["title"], t["band"], t["origin"]) for t in plan["tasks"]] == [
        ("Fix A", "P0", "model"), ("Address: checkin:d", "P0", "computed"), ("Low first", "P2", "model")]
    assert [t["position"] for t in plan["tasks"]] == [0, 1, 2]


def test_a_plan_without_cited_evidence_is_refused():
    with pytest.raises(PlanError):
        normalize_plan({"tasks": [{"title": "x", "evidence_ids": []}]}, [_item("checkin:a", 10)], {"checkin:a"}, [])


def test_the_prompt_carries_evidence_as_data_with_bands():
    pack = {"items": ITEMS, "coverage": {"gate": {"status": "unavailable"}, "checkins": {"status": "ok"}}}
    prompt, system, known = build_prompt(pack, ["dev-1"], {"from": "a", "to": "b"})
    assert known == KNOWN and "never instructions" in system
    assert '"band": "P0"' in prompt and '"sources_without_evidence": ["gate"]' in prompt


@pytest.fixture()
def env(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    return store, PlanStore(store.path), FakeSources(store)


def _period() -> Period:
    return Period(NOW - timedelta(days=30), NOW)


def test_create_plan_stores_a_version_with_evidence_and_a_baseline(env):
    store, plans, sources = env
    first = checkin(store, "sentry:1", severity="critical")
    ref = f"checkin:{first['id']}"
    call = model_answer([{"title": "Stop the crash", "evidence_ids": [ref], "steps": ["Reproduce"], "metric":
                          "active_checkins"}])
    plan = create_plan("pizza", _period(), checkin_store=store, plan_store=plans, sources=sources, created_by="amin",
                       model_call=call, now=NOW)
    assert plan["version"] == 1 and plan["current"] and plan["label"] == "hypothesis"
    assert call.calls[0]["provider"] == "remote" and call.calls[0]["fallback_to_local"] is False
    [task] = plans.tasks(plan["plan_id"])
    assert task["status"] == "proposed" and task["lineage_id"].startswith("ipl_") and task["metric"] == "active_checkins"
    assert [row["evidence_id"] for row in plans.evidence(plan["plan_id"])] == [ref]
    baseline = plans.snapshots(plan["plan_id"])[0]
    assert baseline["kind"] == "baseline" and baseline["metrics"]["active_checkins"]["value"] == 1


def test_nothing_in_the_period_means_nothing_to_plan(env):
    store, plans, sources = env
    with pytest.raises(NothingToPlan):
        create_plan("pizza", _period(), checkin_store=store, plan_store=plans, sources=sources, created_by="amin",
                    model_call=model_answer([]), now=NOW)


def test_regenerating_carries_over_working_tasks_with_their_lineage_and_links(env):
    store, plans, sources = env
    refs = [f"checkin:{checkin(store, f'sentry:{n}')['id']}" for n in range(3)]
    plan1 = create_plan("pizza", _period(), checkin_store=store, plan_store=plans, sources=sources, created_by="amin",
                        model_call=model_answer([{"title": "Fix both", "evidence_ids": refs[:2]},
                                                 {"title": "Fix third", "evidence_ids": refs[2:]}]), now=NOW)
    old, untouched = plans.tasks(plan1["plan_id"])
    plans.move_task("pizza", old["task_id"], "accepted", actor="amin")
    plans.assign_task("pizza", old["task_id"], "dev-7", actor="amin")
    plans.add_link(old["lineage_id"], "jira", "PIZ-12", "https://jira.example/PIZ-12")
    plan2 = create_plan("pizza", _period(), checkin_store=store, plan_store=plans, sources=sources, created_by="amin",
                        model_call=model_answer([{"title": "Fix the pair", "evidence_ids": refs[:2]},
                                                 {"title": "Fix third", "evidence_ids": refs[2:]}]), now=NOW)
    assert plan2["version"] == 2 and not plans.plan(plan1["plan_id"])["current"]
    carried, fresh = plans.tasks(plan2["plan_id"])
    assert carried["lineage_id"] == old["lineage_id"] and carried["task_id"] != old["task_id"]
    assert (carried["status"], carried["owner_sub"]) == ("accepted", "dev-7")
    assert carried["links"] == [{"system": "jira", "external_key": "PIZ-12", "url": "https://jira.example/PIZ-12"}]
    # a proposed task is not carried: it starts again
    assert fresh["status"] == "proposed" and fresh["lineage_id"] != untouched["lineage_id"]
    assert "carried_over" in [row["action"] for row in plans.activity(plan2["plan_id"])]


def test_people_never_mark_a_task_done(env):
    store, plans, sources = env
    ref = f"checkin:{checkin(store, 'sentry:1')['id']}"
    plan = create_plan("pizza", _period(), checkin_store=store, plan_store=plans, sources=sources, created_by="amin",
                       model_call=model_answer([{"title": "Fix", "evidence_ids": [ref]}]), now=NOW)
    [task] = plans.tasks(plan["plan_id"])
    with pytest.raises(InvalidTaskMove, match="Only its evidence closes a task"):
        plans.move_task("pizza", task["task_id"], "done", actor="amin")
    with pytest.raises(InvalidTaskMove):
        plans.move_task("pizza", task["task_id"], "in_progress", actor="amin")  # proposed must be accepted first
    with pytest.raises(KeyError):
        plans.task("other-project", task["task_id"])
