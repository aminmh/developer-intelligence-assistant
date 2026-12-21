"""Transfers of open items, undo and the unassigned list (handoff spec 22-28, F2)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from handoff import assignments, transfers
from handoff.store import HandoffStore
from tests.handoff_fixtures import seed_items

SECRET = "s" * 40


def revisions(_project):
    return None, None


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(assignments, "_close_listeners", [])
    store = HandoffStore(tmp_path / "handoffs.sqlite")
    stores, ids = seed_items(tmp_path)
    for subject, role in (("alice", "operator"), ("bob", "operator"), ("vic", "viewer")):
        assignments.apply_membership(store, "shop", subject, role, revisions=revisions)
    return store, stores, ids


def items(ids):
    return [{"kind": kind, "id": item_id} for kind, item_id in ids.items()]


def test_candidates_are_the_source_members_open_items(setup):
    _store, stores, ids = setup
    found = transfers.candidates(stores, "shop", "alice")
    assert sorted((i["kind"], i["id"]) for i in found) == sorted(ids.items())
    assert transfers.candidates(stores, "shop", "bob") == []


def test_a_transfer_moves_each_item_through_its_own_store_and_records_it(setup):
    store, stores, ids = setup
    result = transfers.apply(store, stores, "shop", "alice", admin=False, source_sub="alice", target_sub="bob",
                             items=items(ids))
    assert result["counts"] == {"moved": 3, "failed": 0, "skipped": 0}
    assert stores.check_ins.get(ids["check_in"])["owner_sub"] == "bob"
    assert stores.roadmaps.card("shop", "card-todo")["owner_sub"] == "bob"
    assert stores.plans.task("shop", "task-open")["owner_sub"] == "bob"
    assert stores.check_ins.activity(ids["check_in"])[-1]["actor"] == "alice"


def test_only_the_source_or_an_admin_transfers_and_only_to_a_current_operator(setup):
    store, stores, ids = setup
    with pytest.raises(transfers.TransferForbidden):
        transfers.apply(store, stores, "shop", "bob", admin=False, source_sub="alice", target_sub="bob", items=items(ids))
    for target in ("vic", "stranger"):
        with pytest.raises(transfers.TransferForbidden):
            transfers.apply(store, stores, "shop", "alice", admin=False, source_sub="alice", target_sub=target,
                            items=items(ids))
    result = transfers.apply(store, stores, "shop", "carol", admin=True, source_sub="alice", target_sub="bob",
                             items=items(ids))
    assert result["counts"]["moved"] == 3


def test_items_not_owned_by_the_source_or_missing_are_reported(setup):
    store, stores, ids = setup
    result = transfers.apply(store, stores, "shop", "alice", admin=False, source_sub="alice", target_sub="bob",
                             items=[{"kind": "plan_task", "id": "task-open"}, {"kind": "plan_task", "id": "nope"},
                                    {"kind": "roadmap_card", "id": "card-todo"}])
    stores.roadmaps.assign("shop", "card-todo", "alice", actor="system")
    again = transfers.apply(store, stores, "shop", "alice", admin=False, source_sub="alice", target_sub="bob",
                            items=[{"kind": "plan_task", "id": "task-open"}])
    assert result["counts"] == {"moved": 2, "failed": 1, "skipped": 0}
    assert again["items"][0]["outcome"] == "skipped"


def test_undo_restores_only_items_still_owned_by_the_target(setup):
    store, stores, ids = setup
    batch = transfers.apply(store, stores, "shop", "alice", admin=False, source_sub="alice", target_sub="bob",
                            items=items(ids))
    stores.plans.assign_task("shop", "task-open", "dave", actor="bob")
    undone = transfers.undo(store, stores, "shop", batch["batch_id"], "alice", admin=False)
    assert len(undone["restored"]) == 2 and len(undone["skipped"]) == 1
    assert stores.check_ins.get(ids["check_in"])["owner_sub"] == "alice"
    assert stores.plans.task("shop", "task-open")["owner_sub"] == "dave"
    with pytest.raises(transfers.TransferForbidden):
        transfers.undo(store, stores, "shop", batch["batch_id"], "vic", admin=False)


def test_items_of_a_member_who_left_are_listed_as_unassigned(setup):
    store, stores, ids = setup
    assert transfers.unassigned(store, stores, "shop") == []
    assignments.apply_membership(store, "shop", "alice", None, revisions=revisions)
    assert sorted(i["id"] for i in transfers.unassigned(store, stores, "shop")) == sorted(ids.values())


@pytest.fixture
def client(tmp_path, monkeypatch, setup):
    from handoff import http

    _store, stores, _ids = setup
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    monkeypatch.setattr(http, "_stores", lambda: stores)
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app)


def headers(user, role="operator"):
    return {"X-Internal-Secret": SECRET, "X-User-Id": user, "X-Project-Role": role}


def test_transfer_routes(client, setup):
    _store, _stores, ids = setup
    assert client.get("/handoff/projects/shop/transfers/candidates?source=alice", headers=headers("bob")).status_code == 403
    assert len(client.get("/handoff/projects/shop/transfers/candidates", headers=headers("alice")).json()["items"]) == 3
    applied = client.post("/handoff/projects/shop/transfers", headers=headers("alice"),
                          json={"target_sub": "bob", "items": items(ids)})
    assert applied.status_code == 200 and applied.json()["counts"]["moved"] == 3
    refused = client.post("/handoff/projects/shop/transfers", headers=headers("alice"),
                          json={"target_sub": "vic", "items": items(ids)})
    assert refused.status_code == 403
    undone = client.post(f"/handoff/projects/shop/transfers/{applied.json()['batch_id']}/undo", headers=headers("alice"))
    assert undone.status_code == 200 and len(undone.json()["restored"]) == 3
    assert client.get("/handoff/projects/shop/unassigned", headers=headers("alice")).status_code == 403
    assert client.get("/handoff/projects/shop/unassigned", headers=headers("carol", "admin")).json()["items"] == []
