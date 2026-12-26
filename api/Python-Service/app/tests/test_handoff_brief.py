"""The re-entry brief (handoff spec 6, 32, 35-44, F3-F5) and the Conformance examples."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from handoff import assignments, holds, notes
from handoff.brief import BriefSources, compose
from handoff.store import HandoffStore
from tests.handoff_fixtures import seed_items

SECRET = "s" * 40


def rid(n):
    return f"rev_{n:032x}"


def sha(n):
    return f"{n:040x}"


class World:
    """Revisions R1..R20 (R<n> made on day n), a movable head, and recorded impact calls."""

    def __init__(self, stores):
        self.revisions = {rid(n): {"revision_id": rid(n), "state": "ready", "commit_sha": sha(n),
                                   "created_at": f"2026-11-{n:02d}T00:00:00+00:00"} for n in range(1, 21)}
        self.head_n, self.impact_calls, self.history_calls = 5, [], []
        self.history_bytes = b"artifact"
        self.sources = BriefSources(
            stores=stores, head=lambda _p: self.revisions[rid(self.head_n)],
            revision=lambda _p, revision_id: self.revisions.get(revision_id), impact=self.impact,
            history=lambda _p, head: self.history_bytes, context=lambda p: {"project_id": p, "sections": {"profile": {}}},
            sections={"check_ins": lambda p, since, m: [{"since": since, "source": {"kind": "check_in", "id": "c"}}]}, annotators=[])

    def impact(self, _project, head_id, base_id):
        self.impact_calls.append((base_id, head_id))
        return {"changed": [{"fqn": "Cart.total", "symbol_id": "s1"}], "impacted": [], "routes": [{"route": "/cart"}],
                "tests": [], "coverage": "complete", "coverage_reasons": []}

    def revisions_lookup(self, _project):
        row = self.revisions[rid(self.head_n)]
        return row["revision_id"], row["commit_sha"]

    def hold_lookup(self, _project, revision_id):
        return self.revisions.get(revision_id)


@pytest.fixture
def world(tmp_path, monkeypatch):
    import infra.commit_history as history

    monkeypatch.setattr(assignments, "_close_listeners", [])
    stores, _ids = seed_items(tmp_path)
    world = World(stores)
    world.store = HandoffStore(tmp_path / "handoffs.sqlite")

    def read_range(data, head_sha, base_sha, **_kwargs):
        world.history_calls.append((head_sha, base_sha))
        if not data:
            return {"status": "unavailable", "reason": "no_history", "commits": [], "files": []}
        return {"status": "complete", "reason": None, "files": ["a.py"],
                "commits": [{"sha": head_sha, "subject": "latest", "author_email": "x@y.test", "co_authors": [],
                             "files": ["a.py"]}]}

    monkeypatch.setattr(history, "read_range", read_range)
    return world


def close_with_hold(world, subject):
    closed = assignments.apply_membership(world.store, "shop", subject, None, revisions=world.revisions_lookup)["assignment"]
    holds.hold(world.store, "shop", closed["end_revision_id"], "assignment_end", closed["assignment_id"], subject,
               lookup=world.hold_lookup)
    return closed


def test_a_returning_member_starts_from_where_they_left_then_from_what_they_last_saw(world):
    store = world.store
    for subject in ("alice", "bob"):
        assignments.apply_membership(store, "shop", subject, "operator", revisions=world.revisions_lookup)
    close_with_hold(world, "alice")  # removed at R5
    note = notes.start_draft(store, "shop", "bob", stores=world.sources.stores)
    notes.edit_draft(store, "shop", note["note_id"], "bob", {"successor_sub": "alice"})
    world.head_n = 9
    notes.publish(store, "shop", note["note_id"], "bob", revisions=world.revisions_lookup, lookup=world.hold_lookup)
    other = notes.start_draft(store, "shop", "carol", stores=world.sources.stores)
    notes.publish(store, "shop", other["note_id"], "carol", revisions=world.revisions_lookup, lookup=world.hold_lookup)
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)

    brief = compose(store, "shop", "alice", sources=world.sources)
    assert brief["baseline"]["revision_id"] == rid(5) and brief["baseline"]["source"] == "assignment_end"
    assert world.impact_calls == [(rid(5), rid(9))]
    assert brief["coverage"]["impact"] == {"status": "complete", "reasons": []}
    assert brief["impact"]["symbols"][0]["fqn"] == "Cart.total"
    assert brief["notes"][0]["note_id"] == note["note_id"]  # addressed to her, first
    assert [n["note_id"] for n in brief["notes"]] == [note["note_id"], other["note_id"]]
    assert world.history_calls[-1] == (sha(9), sha(5))
    assert all("source" in item for item in [*brief["commits"], *brief["check_ins"], *brief["your_open_items"]])
    assert "context" not in brief
    assert not [h for h in holds.active_holds(store, "shop") if h["beneficiary_sub"] == "alice"]

    world.head_n = 11
    again = compose(store, "shop", "alice", sources=world.sources)
    assert (again["baseline"]["revision_id"], again["baseline"]["source"]) == (rid(9), "last_seen")


def test_a_newcomer_successor_starts_from_the_notes_baseline_with_project_context(world):
    store = world.store
    assignments.apply_membership(store, "shop", "bob", "operator", revisions=world.revisions_lookup)
    world.head_n = 7
    note = notes.start_draft(store, "shop", "bob", stores=world.sources.stores)
    notes.edit_draft(store, "shop", note["note_id"], "bob", {"successor_sub": "nina"})
    notes.publish(store, "shop", note["note_id"], "bob", revisions=world.revisions_lookup, lookup=world.hold_lookup)
    assignments.apply_membership(store, "shop", "nina", "operator", revisions=world.revisions_lookup)
    world.head_n = 9
    brief = compose(store, "shop", "nina", sources=world.sources)
    assert (brief["baseline"]["revision_id"], brief["baseline"]["source"]) == (rid(7), "note")
    assert world.impact_calls == [(rid(7), rid(9))]
    assert brief["context"]["project_id"] == "shop"
    assert brief["check_ins"][0]["since"] == brief["baseline"]["at"]
    assert holds.active_holds(store, "shop") == []


def test_a_newcomer_without_a_note_gets_context_and_recent_notes(world):
    store = world.store
    note = notes.start_draft(store, "shop", "bob", stores=world.sources.stores)
    notes.publish(store, "shop", note["note_id"], "bob", revisions=world.revisions_lookup, lookup=world.hold_lookup)
    assignments.apply_membership(store, "shop", "nina", "viewer", revisions=world.revisions_lookup)
    brief = compose(store, "shop", "nina", sources=world.sources)
    assert brief["baseline"]["kind"] == "none" and brief["coverage"]["impact"]["reasons"] == ["no_baseline"]
    assert "context" in brief and [n["note_id"] for n in brief["notes"]] == [note["note_id"]]
    assert world.impact_calls == []


def test_a_removed_baseline_falls_back_to_history(world):
    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)
    close_with_hold(world, "alice")
    holds.release_for_beneficiary(store, "shop", "alice")
    world.revisions.pop(rid(5))
    world.head_n = 9
    brief = compose(store, "shop", "alice", sources=world.sources)
    assert brief["coverage"]["impact"] == {"status": "unavailable", "reasons": ["baseline_removed"]}
    assert brief["coverage"]["commits"]["status"] == "complete" and world.history_calls[-1] == (sha(9), sha(5))


def test_a_moved_hold_gives_impact_from_the_newer_revision_as_partial(world):
    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)
    close_with_hold(world, "alice")  # R5
    for n in range(6, 16):  # R5..R15: one past the cap, so R5's hold moves once, to R6
        holds.hold(store, "shop", rid(n), "assignment_end", f"asg_{n}", f"m{n}", lookup=world.hold_lookup)
    world.revisions.pop(rid(5))  # retention removed it once the hold moved
    world.head_n = 18
    brief = compose(store, "shop", "alice", sources=world.sources)
    assert brief["coverage"]["impact"] == {"status": "partial", "reasons": ["baseline_moved"]}
    assert world.impact_calls == [(rid(6), rid(18))]
    assert world.history_calls[-1] == (sha(18), sha(5))  # commits still start where she left


def test_a_head_without_history_reports_no_history(world):
    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)
    close_with_hold(world, "alice")
    world.history_bytes, world.head_n = None, 9
    brief = compose(store, "shop", "alice", sources=world.sources)
    assert brief["coverage"]["commits"] == {"status": "unavailable", "reasons": ["no_history"]}


def test_an_impact_failure_is_named(world):
    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)
    close_with_hold(world, "alice")
    world.head_n = 9

    def broken(*_args):
        raise LookupError("graph down")

    world.sources.impact = broken
    brief = compose(store, "shop", "alice", sources=world.sources)
    assert brief["coverage"]["impact"] == {"status": "unavailable", "reasons": ["impact_failed"]}


def test_prose_comes_from_the_structured_brief_which_is_returned_whole(world):
    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)
    seen = {}

    def model_call(prompt, **kwargs):
        seen.update(prompt=prompt, **kwargs)
        return "- Cart changed", "m-1", "remote"

    brief = compose(store, "shop", "alice", sources=world.sources, prose=True, model_call=model_call,
                    remote_allowed=lambda _p: True)
    assert brief["summary"] == {"status": "complete", "text": "- Cart changed", "model": "m-1"}
    assert json.loads(seen["prompt"][len("<untrusted>"):-len("</untrusted>")])["project_id"] == "shop"
    refused = compose(store, "shop", "alice", sources=world.sources, prose=True, remote_allowed=lambda _p: False)
    assert refused["summary"]["reason"] == "external_model_not_allowed" and "commits" in refused


def test_opening_a_brief_records_the_head_as_last_seen(world):
    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)
    world.head_n = 12
    compose(store, "shop", "alice", sources=world.sources)
    assert assignments.assignments_of(store, "shop", "alice")[0]["last_seen_revision_id"] == rid(12)


def test_the_brief_route_answers_only_for_the_caller(tmp_path, monkeypatch, world):
    from handoff import brief as brief_module
    from handoff import http

    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    asked = []
    monkeypatch.setattr(brief_module, "compose", lambda store, project, member, **kw: asked.append(member) or {"m": member})
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app)
    response = client.get("/handoff/projects/shop/brief?member=bob",
                          headers={"X-Internal-Secret": SECRET, "X-User-Id": "alice"})
    assert response.json() == {"m": "alice"} and asked == ["alice"]


def test_an_unavailable_agent_activity_keeps_the_other_sections(world):
    from handoff import activity

    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)

    def unavailable(*_args):
        raise activity.ActivityUnavailable("regression_store_unavailable")

    world.sources.sections = {**world.sources.sections, "agent_activity": unavailable}
    brief = compose(store, "shop", "alice", sources=world.sources)
    assert brief["coverage"]["sections"] == {"check_ins": "complete", "agent_activity": "unavailable"}
    assert brief["agent_activity"] == [] and brief["check_ins"]


def test_agent_attribution_marks_listed_commits(world):
    store = world.store
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=world.revisions_lookup)
    close_with_hold(world, "alice")
    world.head_n = 9
    world.sources.annotators = [lambda p, commits: [{**c, "attribution": "agent_assisted"} for c in commits]]
    brief = compose(store, "shop", "alice", sources=world.sources)
    assert [c["attribution"] for c in brief["commits"]] == ["agent_assisted"]
