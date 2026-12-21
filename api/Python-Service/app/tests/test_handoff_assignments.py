"""Assignments from membership changes, reconciliation, backfill and member identities (handoff spec 1-9, F1, F8)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from handoff import assignments
from handoff.store import HandoffStore

SECRET = "s" * 40
HEAD = {"shop": ("rev_" + "1" * 32, "a" * 40), "other": ("rev_" + "2" * 32, "b" * 40)}


def revisions(project_id):
    return HEAD.get(project_id, (None, None))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(assignments, "_close_listeners", [])
    return HandoffStore(tmp_path / "handoffs.sqlite")


def test_a_grant_opens_one_assignment_at_the_newest_commit_revision(store):
    result = assignments.apply_membership(store, "shop", "alice", "operator", revisions=revisions)
    assert result["action"] == "opened"
    row = result["assignment"]
    assert (row["role"], row["opened_by"], row["start_revision_id"]) == ("operator", "membership", HEAD["shop"][0])
    assert row["ended_at"] is None
    again = assignments.apply_membership(store, "shop", "alice", "operator", revisions=revisions)
    assert again["action"] == "none"
    assert len(assignments.list_assignments(store, "shop")) == 1


def test_a_role_change_updates_the_open_assignment_and_opens_no_other(store):
    assignments.apply_membership(store, "shop", "alice", "viewer", revisions=revisions)
    result = assignments.apply_membership(store, "shop", "alice", "admin", revisions=revisions)
    assert result["action"] == "updated"
    rows = assignments.list_assignments(store, "shop")
    assert [row["role"] for row in rows] == ["admin"]


def test_a_removal_closes_with_the_end_revision_and_its_commit(store):
    closed = []
    listener = lambda _store, assignment: closed.append(assignment)  # noqa: E731
    monkeypatch_listeners = list(assignments._close_listeners)
    assignments._close_listeners[:] = [listener]
    try:
        assignments.apply_membership(store, "shop", "alice", "operator", revisions=revisions)
        result = assignments.apply_membership(store, "shop", "alice", None, revisions=revisions)
    finally:
        assignments._close_listeners[:] = monkeypatch_listeners
    row = result["assignment"]
    assert result["action"] == "closed"
    assert (row["end_revision_id"], row["end_commit_sha"], row["closed_by"]) == (*HEAD["shop"], "membership")
    assert row["ended_at"]
    assert [c["assignment_id"] for c in closed] == [row["assignment_id"]]
    assert assignments.apply_membership(store, "shop", "alice", None, revisions=revisions)["action"] == "none"


def test_a_returning_member_gets_a_new_assignment(store):
    for role in ("operator", None, "operator"):
        assignments.apply_membership(store, "shop", "alice", role, revisions=revisions)
    rows = assignments.assignments_of(store, "shop", "alice")
    assert len(rows) == 2
    assert rows[0]["ended_at"] is None and rows[1]["ended_at"] is not None


def test_the_first_reconcile_backfills_and_later_ones_open_and_close_as_reconcile(store):
    first = assignments.reconcile(store, [{"project_id": "shop", "subject": "alice", "role": "operator"},
                                          {"project_id": "shop", "subject": "bob", "role": "viewer"}],
                                  revisions=revisions)
    assert first == {"opened": 2, "closed": 0, "updated": 0, "backfill": True}
    assert {row["opened_by"] for row in assignments.list_assignments(store, "shop")} == {"backfill"}
    second = assignments.reconcile(store, [{"project_id": "shop", "subject": "alice", "role": "admin"},
                                           {"project_id": "other", "subject": "carol", "role": "operator"}],
                                   revisions=revisions)
    assert second == {"opened": 1, "closed": 1, "updated": 1, "backfill": False}
    bob = assignments.assignments_of(store, "shop", "bob")[0]
    assert (bob["closed_by"], bob["end_revision_id"]) == ("reconcile", HEAD["shop"][0])
    assert assignments.assignments_of(store, "other", "carol")[0]["opened_by"] == "reconcile"


def test_a_late_event_and_a_reconcile_never_open_two_assignments(store):
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=revisions)
    assignments.reconcile(store, [{"project_id": "shop", "subject": "alice", "role": "operator"}], revisions=revisions)
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=revisions)
    assert len(assignments.assignments_of(store, "shop", "alice")) == 1


def test_a_project_without_revisions_still_records_the_assignment(store):
    row = assignments.apply_membership(store, "fresh", "alice", "viewer", revisions=revisions)["assignment"]
    assert row["start_revision_id"] is None


def test_last_seen_is_recorded_on_the_open_assignment(store):
    assignments.apply_membership(store, "shop", "alice", "operator", revisions=revisions)
    assignments.record_last_seen(store, "shop", "alice", "rev_" + "9" * 32)
    assert assignments.assignments_of(store, "shop", "alice")[0]["last_seen_revision_id"] == "rev_" + "9" * 32


def test_invalid_changes_are_refused(store):
    for args in (("../x", "alice", "viewer"), ("shop", "", "viewer"), ("shop", "alice", "owner")):
        with pytest.raises(assignments.AssignmentError):
            assignments.apply_membership(store, *args, revisions=revisions)


def test_identities_record_oidc_email_and_members_manage_only_their_own(store):
    assignments.record_oidc_email(store, "alice", "Alice@Example.com")
    assignments.add_identity(store, "alice", "alice@personal.dev")
    assignments.add_identity(store, "bob", "bob@example.com")
    assert [(row["email"], row["source"]) for row in assignments.identities(store, "alice")] == [
        ("alice@example.com", "oidc"), ("alice@personal.dev", "member")]
    assignments.remove_identity(store, "alice", "ALICE@personal.dev")
    assert assignments.addresses_of(store, "alice") == {"alice@example.com"}
    assert assignments.addresses_of(store, "bob") == {"bob@example.com"}
    assert assignments.matches_member(assignments.addresses_of(store, "alice"), "ALICE@example.COM")
    assert not assignments.matches_member(assignments.addresses_of(store, "alice"), "bob@example.com")
    with pytest.raises(assignments.AssignmentError):
        assignments.add_identity(store, "alice", "not an address")


def test_identities_are_capped(store):
    for n in range(assignments.MAX_IDENTITIES):
        assignments.add_identity(store, "alice", f"a{n}@example.com")
    with pytest.raises(assignments.AssignmentError):
        assignments.add_identity(store, "alice", "one-more@example.com")


# --- routes -------------------------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    from handoff import http

    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    monkeypatch.setattr(assignments, "newest_commit_revision", revisions)
    monkeypatch.setattr(assignments, "_close_listeners", [])
    monkeypatch.setattr(assignments.apply_membership, "__kwdefaults__", {"revisions": revisions})
    monkeypatch.setattr(assignments.reconcile, "__kwdefaults__", {"revisions": revisions})
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app)


def headers(user):
    return {"X-Internal-Secret": SECRET, "X-User-Id": user}


def test_membership_routes_accept_only_the_web_servers_system_user(client):
    body = {"project_id": "shop", "subject": "alice", "role": "operator"}
    assert client.post("/handoff/memberships/events", json=body, headers=headers("alice")).status_code == 403
    assert client.post("/handoff/memberships/events", json=body).status_code == 401
    response = client.post("/handoff/memberships/events", json=body, headers=headers("system:handoff"))
    assert response.status_code == 200 and response.json()["action"] == "opened"
    listed = client.get("/handoff/projects/shop/assignments", headers=headers("alice")).json()["assignments"]
    assert listed[0]["start_revision_id"] == HEAD["shop"][0]
    bad = client.post("/handoff/memberships/events", json={**body, "role": "owner"}, headers=headers("system:handoff"))
    assert bad.status_code == 422


def test_reconcile_route_backfills_once(client):
    body = {"memberships": [{"project_id": "shop", "subject": "alice", "role": "viewer"}]}
    first = client.post("/handoff/memberships/reconcile", json=body, headers=headers("system:handoff")).json()
    second = client.post("/handoff/memberships/reconcile", json=body, headers=headers("system:handoff")).json()
    assert (first["backfill"], second["backfill"], second["opened"]) == (True, False, 0)


def test_identity_routes_change_only_the_callers_own_addresses(client):
    client.post("/handoff/identities/oidc", json={"subject": "alice", "email": "alice@example.com"},
                headers=headers("system:handoff"))
    added = client.put("/handoff/identities", json={"email": "a@home.dev"}, headers=headers("alice")).json()
    assert {row["email"] for row in added["identities"]} == {"alice@example.com", "a@home.dev"}
    assert client.get("/handoff/identities", headers=headers("bob")).json()["identities"] == []
    removed = client.delete("/handoff/identities", params={"email": "a@home.dev"}, headers=headers("alice")).json()
    assert [row["email"] for row in removed["identities"]] == ["alice@example.com"]
    assert client.post("/handoff/identities/oidc", json={"subject": "bob", "email": "x@y.dev"},
                       headers=headers("alice")).status_code == 403


def test_an_unreadable_store_answers_503(client, tmp_path):
    (tmp_path / "handoffs.sqlite").write_text("not a database")
    response = client.get("/handoff/identities", headers=headers("alice"))
    assert response.status_code == 503
