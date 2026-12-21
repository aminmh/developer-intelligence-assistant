"""Baseline holds: creation, release, expiry and the cap that moves holds instead of dropping them (handoff 29-34, F7)."""
import pytest

from handoff import assignments, holds
from handoff.store import HandoffStore


def rid(n):
    return f"rev_{n:032x}"


REVISIONS = {rid(n): {"revision_id": rid(n), "state": "ready", "created_at": f"2026-12-{n:02d}T00:00:00+00:00"}
             for n in range(1, 20)}


def lookup(_project, revision_id):
    return REVISIONS.get(revision_id)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(assignments, "_close_listeners", [])
    return HandoffStore(tmp_path / "handoffs.sqlite")


def test_a_hold_lasts_90_days_for_its_beneficiary(store):
    row = holds.hold(store, "shop", rid(5), "assignment_end", "asg_1", "alice", lookup=lookup)
    assert (row["revision_id"], row["beneficiary_sub"]) == (rid(5), "alice")
    days = (holds.parse_time(row["expires_at"]) - holds.parse_time(row["created_at"])).days
    assert days == holds.HOLD_DAYS
    assert holds.held_revisions("shop", store.path) == {rid(5)}


def test_a_removed_revision_is_not_held(store):
    assert holds.hold(store, "shop", rid(99), "assignment_end", "asg_1", "alice", lookup=lookup) is None
    assert holds.hold(store, "shop", None, "assignment_end", "asg_1", "alice", lookup=lookup) is None
    assert holds.active_holds(store, "shop") == []


def test_opening_a_brief_releases_only_the_beneficiarys_holds(store):
    holds.hold(store, "shop", rid(5), "assignment_end", "asg_1", "alice", lookup=lookup)
    holds.hold(store, "shop", rid(5), "note_baseline", "note_1", "bob", lookup=lookup)
    assert holds.release_for_beneficiary(store, "shop", "alice") == 1
    assert [h["beneficiary_sub"] for h in holds.active_holds(store, "shop")] == ["bob"]
    assert holds.held_revisions("shop", store.path) == {rid(5)}


def test_an_expired_hold_is_released(store):
    holds.hold(store, "shop", rid(5), "assignment_end", "asg_1", "alice", lookup=lookup)
    with store.connect() as db:
        db.execute("UPDATE handoff_holds SET expires_at='2000-01-01T00:00:00+00:00'")
    assert holds.active_holds(store, "shop") == []
    with store.connect() as db:
        assert db.execute("SELECT release_reason FROM handoff_holds").fetchone()[0] == "expired"


def test_past_the_cap_the_oldest_holds_move_to_the_next_newer_revision_and_nobody_loses_one(store):
    for n in range(1, 11):
        holds.hold(store, "shop", rid(n), "assignment_end", f"asg_{n}", f"member{n}", lookup=lookup)
    holds.hold(store, "shop", rid(2), "note_baseline", "note_2", "member2b", lookup=lookup)
    assert len(holds.held_revisions("shop", store.path)) == holds.MAX_HELD_REVISIONS
    holds.hold(store, "shop", rid(12), "assignment_end", "asg_12", "member12", lookup=lookup)
    active = holds.active_holds(store, "shop")
    assert len(active) == 12  # every beneficiary still has a hold
    assert len({h["revision_id"] for h in active}) == holds.MAX_HELD_REVISIONS
    moved = [h for h in active if h["moved_from_revision_id"]]
    assert [(h["beneficiary_sub"], h["revision_id"], h["moved_from_revision_id"]) for h in moved] == [
        ("member1", rid(2), rid(1))]
    assert rid(1) not in holds.held_revisions("shop", store.path)
    found = holds.hold_for(store, "shop", "member1", rid(1))
    assert found["revision_id"] == rid(2)


def test_a_hold_moved_twice_keeps_its_original_revision(store):
    for n in range(1, 11):
        holds.hold(store, "shop", rid(n), "assignment_end", f"asg_{n}", f"member{n}", lookup=lookup)
    holds.hold(store, "shop", rid(12), "assignment_end", "asg_12", "member12", lookup=lookup)
    holds.hold(store, "shop", rid(13), "assignment_end", "asg_13", "member13", lookup=lookup)
    first = holds.hold_for(store, "shop", "member1", rid(1))
    assert (first["revision_id"], first["moved_from_revision_id"]) == (rid(3), rid(1))


def test_closing_an_assignment_through_the_service_holds_its_end_revision(store, monkeypatch):
    from handoff import http, notes

    monkeypatch.setattr(assignments, "_close_listeners", [http._on_close])
    monkeypatch.setattr(holds.hold, "__kwdefaults__", {"lookup": lookup})
    monkeypatch.setattr(notes, "pending_draft_on_close", lambda *_a, **_k: None)
    revisions = lambda _p: (rid(7), "d" * 40)  # noqa: E731
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=revisions)
    assignments.apply_membership(store, "shop", "alice", None, revisions=revisions)
    [row] = holds.active_holds(store, "shop")
    assert (row["revision_id"], row["reason"], row["beneficiary_sub"]) == (rid(7), "assignment_end", "alice")
