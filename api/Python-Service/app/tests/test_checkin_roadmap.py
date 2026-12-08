"""Plan evidence summaries, exports and the roadmap
(.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runs.store as run_store
from checkins import http, plan_http
from checkins.plan_export import evidence_line, markdown_to_text, plan_markdown
from checkins.plan_links import evidence_summary, sentry_search_url
from checkins.roadmap import RoadmapError, RoadmapStore, progress, verification
from checkins.store import CheckInStore
from infra import remote_consent
from runtime import llm
from tests import plan_fakes
from tests.plan_fakes import FakeSources, model_answer

SECRET = "s" * 32


# ---- one Sentry link per task ------------------------------------------------------------------------------------------

def test_one_sentry_search_link_for_all_of_a_tasks_issues():
    links = {"7": "https://acme.sentry.io/issues/7/", "42": "https://acme.sentry.io/issues/42/?referrer=x"}
    assert sentry_search_url(["42"], links) == links["42"]
    assert sentry_search_url(["42", "7", "42"], links) == (
        "https://acme.sentry.io/issues/?query=issue.id%3A%5B7%2C42%5D&statsPeriod=90d")
    self_hosted = {"5": "https://sentry.example.org/organizations/acme/issues/5/", "6": None}
    assert sentry_search_url(["5", "6"], self_hosted).startswith(
        "https://sentry.example.org/organizations/acme/issues/?query=")
    assert sentry_search_url(["5"], {"5": "javascript:alert(1)"}) is None  # only http(s) Sentry permalinks
    assert sentry_search_url([], links) is None


def _row(ref, source, state="present", **facts):
    return {"evidence_id": ref, "source": source, "state": state, "baseline": {"facts": facts}}


def test_the_evidence_summary_counts_per_source_and_totals_sentry_events():
    evidence = {row["evidence_id"]: row for row in [
        _row("checkin:a", "checkins", check_in_source="sentry", issue_id="1", event_count=10),
        _row("checkin:b", "checkins", "resolved", check_in_source="sentry", issue_id="2", event_count=5),
        _row("sentry:3", "sentry", event_count=7),
        _row("checkin:c", "checkins", check_in_source="github"),
        _row("cq:x", "code_quality", "resolved"), _row("cq:y", "code_quality")]}
    issues = {"1": {"count": 100, "permalink": "https://acme.sentry.io/issues/1/"}}
    summary = evidence_summary(list(evidence), evidence, issues)
    assert summary["total"] == 6 and summary["closed"] == 2
    # live event count where Sentry still has the issue, the count recorded at planning otherwise
    assert summary["sentry"] == {"issues": 3, "events": 112, "closed": 1, "url":
                                 "https://acme.sentry.io/issues/?query=issue.id%3A%5B1%2C2%2C3%5D&statsPeriod=90d"}
    assert [(o["source"], o["count"], o["closed"]) for o in summary["others"]] == [("checkins", 1, 0),
                                                                                 ("code_quality", 2, 1)]
    assert evidence_line(summary).startswith(
        "[3 Sentry issues (112 events)](https://acme.sentry.io/issues/?query=issue.id%3A%5B1%2C2%2C3%5D&statsPeriod=90d)")
    assert evidence_line(summary).endswith("1 check-in; 2 code-quality findings. 2 of 6 resolved.")


# ---- exports -----------------------------------------------------------------------------------------------------------

VIEW = {
    "plan": {"version": 3, "period": {"from": "2026-11-01T00:00:00+00:00", "to": "2026-11-30T23:59:59+00:00"},
             "created_at": "2026-12-01T09:00:00+00:00", "summary": "Errors | at checkout.", "themes": ["Doctrine"],
             "risks": ["Freeze"]},
    "summary": {"tasks": 2, "tasks_done": 1, "improved": 1, "evidence_total": 3, "evidence_resolved": 2,
                "evidence_dismissed": 0},
    "tasks": [
        {"title": "Fix the crash", "why": "Hits checkout.", "steps": ["Reproduce", "Fix"], "expected_outcome": "No crash",
         "band": "P0", "effort": "M", "owner_sub": None, "suggested_owner": "dev-1", "status": "proposed",
         "evidence_summary": {"total": 1, "closed": 0, "sentry": {"issues": 1, "events": 1200,
                                                                  "url": "https://acme.sentry.io/issues/1/"},
                              "others": []}},
        {"title": "Tidy", "why": "", "steps": [], "expected_outcome": "", "band": "P2", "effort": "S",
         "owner_sub": "dev-2", "status": "dropped", "evidence_summary": None}],
    "scorecard": [{"label": "Active check-ins", "baseline": 6, "now": 2}, {"label": "Slow routes", "baseline": None,
                                                                           "now": None}],
}


def test_the_markdown_reads_top_down_by_band_with_one_evidence_line():
    markdown = plan_markdown(VIEW, "pizza")
    assert markdown.startswith("# Improvement plan: pizza\n")
    assert "## P0 · Do first\n\n### 1. Fix the crash\n\n**Why:** Hits checkout.\n\n**Steps:**\n\n1. Reproduce\n2. Fix" in markdown
    assert "**Done when:** No crash" in markdown
    assert "**Evidence:** [1 Sentry issue (1,200 events)](https://acme.sentry.io/issues/1/). 0 of 1 resolved." in markdown
    assert "**Owner:** dev-1" in markdown and "Tidy" not in markdown  # dropped tasks are left out
    assert "Errors / at checkout." in markdown  # a pipe would break the table layout
    assert "**Issue types:**\n\n- Doctrine\n" in markdown and "## Risks\n\n- Freeze" in markdown
    assert "| Active check-ins | 6 | 2 |" in markdown and "Slow routes" not in markdown


def test_plain_text_drops_markdown_marks():
    text = markdown_to_text(plan_markdown(VIEW, "pizza"))
    assert text.startswith("IMPROVEMENT PLAN: PIZZA\n=======================")
    assert "P0 · Do first\n-------------" in text and "**" not in text and "| --- |" not in text
    assert "Active check-ins  6  2" in text
    assert "Evidence: 1 Sentry issue (1,200 events): https://acme.sentry.io/issues/1/. 0 of 1 resolved." in text


# ---- the roadmap -------------------------------------------------------------------------------------------------------

@pytest.fixture()
def env(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    from checkins.plan_store import PlanStore

    return store, PlanStore(store.path), RoadmapStore(store.path), FakeSources(store)


def _plan(env, tasks):
    from checkins.plan_evidence import Period
    from checkins.plan_service import create_plan

    store, plans, _roadmaps, sources = env
    return create_plan("pizza", Period(plan_fakes.NOW - timedelta(days=30), plan_fakes.NOW), checkin_store=store,
                       plan_store=plans, sources=sources, created_by="amin", model_call=model_answer(tasks),
                       now=plan_fakes.NOW)


def test_saving_twice_adds_only_new_tasks_and_keeps_progress(env):
    store, plans, roadmaps, _sources = env
    refs = [f"checkin:{plan_fakes.checkin(store, f'sentry:{n}')['id']}" for n in range(3)]
    first = _plan(env, [{"title": "Fix A", "evidence_ids": refs[:1], "steps": ["Look", "Fix"]},
                        {"title": "Fix B", "evidence_ids": refs[1:2]}])
    saved = roadmaps.save_from_plan("pizza", first, plans.tasks(first["plan_id"]), plans.evidence(first["plan_id"]),
                                    actor="amin")
    assert (saved["added"], saved["kept"]) == (2, 0)
    card = next(c for c in roadmaps.cards(saved["roadmap_id"]) if c["title"] == "Fix A")
    roadmaps.move("pizza", card["card_id"], "in_progress", actor="dev-1")
    roadmaps.tick("pizza", card["card_id"], 0, True, actor="dev-1")
    plans.move_task("pizza", plans.tasks(first["plan_id"])[0]["task_id"], "accepted", actor="amin")
    second = _plan(env, [{"title": "Fix A better", "evidence_ids": refs[:1]},
                         {"title": "Fix C", "evidence_ids": refs[2:]}])  # A carries over by lineage, C is new
    again = roadmaps.save_from_plan("pizza", second, plans.tasks(second["plan_id"]),
                                    plans.evidence(second["plan_id"]), actor="amin")
    assert (again["added"], again["kept"]) == (1, 2)
    cards = {c["title"]: c for c in roadmaps.cards(saved["roadmap_id"])}
    assert set(cards) == {"Fix A", "Fix B", "Fix C"}
    assert cards["Fix A"]["column"] == "in_progress" and cards["Fix A"]["steps"][0] == {"text": "Look", "done": True}


def test_developers_move_cards_and_the_evidence_only_verifies(env):
    store, plans, roadmaps, _sources = env
    refs = [f"checkin:{plan_fakes.checkin(store, f'sentry:{n}')['id']}" for n in range(3)]
    plan = _plan(env, [{"title": f"Fix {n}", "evidence_ids": [ref]} for n, ref in enumerate(refs)])
    roadmap_id = roadmaps.save_from_plan("pizza", plan, plans.tasks(plan["plan_id"]),
                                         plans.evidence(plan["plan_id"]), actor="amin")["roadmap_id"]
    first, second, third = roadmaps.cards(roadmap_id)
    roadmaps.move("pizza", first["card_id"], "done", actor="dev-1")
    roadmaps.move("pizza", second["card_id"], "done", actor="dev-1")
    roadmaps.move("pizza", third["card_id"], "todo", actor="dev-1", before=None)
    roadmaps.set_states(roadmap_id, {refs[0]: "resolved", refs[1]: "present", refs[2]: "resolved"})
    evidence = {row["evidence_id"]: row for row in roadmaps.evidence(roadmap_id)}
    cards = {c["card_id"]: c for c in roadmaps.cards(roadmap_id)}
    assert verification(cards[first["card_id"]], evidence) == "verified"
    assert verification(cards[second["card_id"]], evidence) == "still_seen"  # done, but Sentry still sees it
    assert verification(cards[third["card_id"]], evidence) == "looks_fixed"  # fixed, but nobody moved it yet
    assert cards[third["card_id"]]["column"] == "todo"  # the evidence never moves a card
    assert progress(list(cards.values()), evidence)["percent"] == 67
    with pytest.raises(RoadmapError):
        roadmaps.move("pizza", first["card_id"], "archived", actor="dev-1")
    with pytest.raises(RoadmapError):
        roadmaps.tick("pizza", first["card_id"], 5, True, actor="dev-1")
    with pytest.raises(KeyError):
        roadmaps.card("other", first["card_id"])


def test_a_card_can_be_placed_before_another(env):
    store, plans, roadmaps, _sources = env
    refs = [f"checkin:{plan_fakes.checkin(store, f'sentry:{n}')['id']}" for n in range(3)]
    plan = _plan(env, [{"title": f"Fix {n}", "evidence_ids": [ref]} for n, ref in enumerate(refs)])
    roadmap_id = roadmaps.save_from_plan("pizza", plan, plans.tasks(plan["plan_id"]),
                                         plans.evidence(plan["plan_id"]), actor="amin")["roadmap_id"]
    a, b, c = roadmaps.cards(roadmap_id)
    roadmaps.move("pizza", c["card_id"], "todo", actor="dev-1", before=a["card_id"])
    assert [card["title"] for card in roadmaps.cards(roadmap_id)] == [c["title"], a["title"], b["title"]]


# ---- routes ------------------------------------------------------------------------------------------------------------

class _Inline:
    def __init__(self, target, name=None, daemon=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    sources = FakeSources(store)
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(plan_http, "_store", lambda: store)
    monkeypatch.setattr(plan_http, "_sources", lambda: sources)
    monkeypatch.setattr(run_store, "default_store", lambda: run_store.RunStore(tmp_path / "runs.sqlite"))
    monkeypatch.setattr(plan_http.threading, "Thread", _Inline)
    monkeypatch.setattr(remote_consent, "require_remote_source_allowed", lambda project_id: None)
    monkeypatch.setattr(llm, "remote_configured", lambda: True)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(plan_http.router)
    test_client = TestClient(app)
    test_client.headers.update({"x-internal-secret": SECRET, "x-user-id": "amin"})
    test_client.store, test_client.monkeypatch, test_client.sources = store, monkeypatch, sources
    return test_client


def _write_plan(client):
    hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    check_in = plan_fakes.checkin(client.store, "sentry:42", evidence={"issue_id": "42", "count": 9}, created=hour_ago)
    client.sources.issues = [{"issue_id": "42", "count": 30, "permalink": "https://acme.sentry.io/issues/42/",
                              "last_seen": hour_ago}]
    call = model_answer([{"title": "Stop the crash", "evidence_ids": [f"checkin:{check_in['id']}"],
                          "steps": ["Reproduce", "Fix"]}])
    client.monkeypatch.setattr(plan_http, "_model_call", lambda: call)
    assert client.post("/checkins/projects/pizza/plan", json={}).status_code == 202


def test_plan_tasks_carry_one_evidence_line_and_export_as_md_and_txt(client):
    assert client.get("/checkins/projects/pizza/plan/export").status_code == 404
    _write_plan(client)
    task = client.get("/checkins/projects/pizza/plan").json()["tasks"][0]
    assert task["evidence_summary"]["sentry"] == {"issues": 1, "events": 30, "closed": 0,
                                                  "url": "https://acme.sentry.io/issues/42/"}
    md = client.get("/checkins/projects/pizza/plan/export", params={"format": "md"}).json()
    assert md["filename"] == "improvement-plan-pizza-v1.md" and "### 1. Stop the crash" in md["content"]
    txt = client.get("/checkins/projects/pizza/plan/export", params={"format": "txt"}).json()
    assert txt["filename"].endswith(".txt") and "**" not in txt["content"]
    assert client.get("/checkins/projects/pizza/plan/export", params={"format": "pdf"}).status_code == 422


def test_the_roadmap_is_saved_moved_ticked_and_verified_through_the_routes(client):
    assert client.get("/checkins/projects/pizza/roadmap").json() == {"roadmap": None}
    _write_plan(client)
    saved = client.post("/checkins/projects/pizza/roadmap").json()
    assert saved["saved"]["added"] == 1 and saved["progress"]["cards"] == 1
    card = saved["cards"][0]
    assert card["column"] == "todo" and card["verification"] == "open"
    assert card["evidence_summary"]["sentry"]["url"] == "https://acme.sentry.io/issues/42/"
    url = f"/checkins/projects/pizza/roadmap/cards/{card['card_id']}"
    ticked = client.put(url, json={"step": 1, "done": True}).json()
    assert ticked["cards"][0]["steps"][1]["done"] is True and ticked["progress"]["steps_done"] == 1
    moved = client.put(url, json={"column": "done"}).json()
    assert moved["cards"][0]["column"] == "done" and moved["cards"][0]["verification"] == "still_seen"
    assert client.put(url, json={"step": 1}).status_code == 400
    assert client.put(url, json={"column": "done"}, headers={"x-user-id": ""}).status_code == 400
    assert client.put(f"/checkins/projects/other/roadmap/cards/{card['card_id']}", json={"column": "todo"}
                      ).status_code == 404
    assert client.delete(url).json()["progress"]["cards"] == 0


def test_link_targets_use_angle_brackets_only_when_needed():
    from checkins.plan_export import _link_target

    assert _link_target("https://acme.sentry.io/issues/?query=issue.id%3A%5B1%5D") == (
        "https://acme.sentry.io/issues/?query=issue.id%3A%5B1%5D")
    assert _link_target("https://example.org/a (b)") == "<https://example.org/a (b)>"
