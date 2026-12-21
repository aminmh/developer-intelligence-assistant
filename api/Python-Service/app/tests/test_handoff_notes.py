"""Handoff notes: drafts, versions, publishing, visibility and draft assembly (handoff spec 10-21, F6)."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from handoff import assignments, holds, notes
from handoff.store import HandoffStore
from tests.handoff_fixtures import seed_items

SECRET = "s" * 40
R5, R7 = "rev_" + "5" * 32, "rev_" + "7" * 32
HEAD = {"rev": R7, "sha": "c" * 40}


def revisions(_project):
    return HEAD["rev"], HEAD["sha"]


def lookup(_project, revision_id):
    return {"revision_id": revision_id, "state": "ready", "created_at": revision_id}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(assignments, "_close_listeners", [])
    monkeypatch.setattr(notes, "_providers", [])  # activity and work-log providers are tested on their own
    monkeypatch.setattr(notes, "_detail_providers", [])
    return HandoffStore(tmp_path / "handoffs.sqlite")


@pytest.fixture
def stores(tmp_path):
    return seed_items(tmp_path)[0]


def member(store, subject, role="operator"):
    assignments.apply_membership(store, "shop", subject, role, revisions=revisions)


def test_starting_a_handoff_returns_the_same_draft(store, stores):
    first = notes.start_draft(store, "shop", "alice", stores=stores)
    again = notes.start_draft(store, "shop", "alice", stores=stores)
    assert first["note_id"] == again["note_id"]
    assert (first["status"], first["drafted_by"]) == ("draft", "template")
    assert first["sections"] == {name: "" for name in notes.SECTIONS}


def test_edits_keep_the_previous_text_as_versions(store, stores):
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    notes.edit_draft(store, "shop", draft["note_id"], "alice", {"sections": {"in_progress": "Checkout cache"}})
    edited = notes.edit_draft(store, "shop", draft["note_id"], "alice", {"sections": {"next_steps": "Ship it"}})
    assert edited["sections"]["in_progress"] == "Checkout cache" and edited["sections"]["next_steps"] == "Ship it"
    read = notes.get_note(store, "shop", draft["note_id"], "alice")
    assert [v["version"] for v in read["versions"]] == [2, 1]
    assert all(v["edited_by"] == "alice" for v in read["versions"])
    with pytest.raises(notes.NoteForbidden):
        notes.edit_draft(store, "shop", draft["note_id"], "bob", {"sections": {"other": "x"}})


def test_limits_and_unknown_sections_are_refused(store, stores):
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    for change in ({"sections": {"secret_plans": "x"}}, {"sections": {"other": "x" * 4001}},
                   {"refs": [{"kind": "email", "id": "1"}]}, {"refs": [{"kind": "commit", "id": "x"}] * 201}):
        with pytest.raises(notes.NoteError):
            notes.edit_draft(store, "shop", draft["note_id"], "alice", change)


def test_publishing_records_the_baseline_and_holds_it_for_a_successor(store, stores):
    member(store, "alice")
    member(store, "bob")
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    notes.edit_draft(store, "shop", draft["note_id"], "alice", {"successor_sub": "bob"})
    published = notes.publish(store, "shop", draft["note_id"], "alice", revisions=revisions, lookup=lookup)
    assert (published["status"], published["baseline_revision_id"], published["baseline_commit_sha"]) == (
        "published", R7, HEAD["sha"])
    assert published["reviewed_by_author"] and published["published_by"] == "alice"
    held = holds.active_holds(store, "shop")
    assert [(h["revision_id"], h["reason"], h["beneficiary_sub"]) for h in held] == [(R7, "note_baseline", "bob")]
    withdrawn = notes.withdraw(store, "shop", draft["note_id"], "alice")
    assert withdrawn["status"] == "withdrawn"
    assert holds.active_holds(store, "shop") == []


def test_a_note_without_a_successor_holds_nothing(store, stores):
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    notes.publish(store, "shop", draft["note_id"], "alice", revisions=revisions, lookup=lookup)
    assert holds.active_holds(store, "shop") == []


def test_an_admin_publishes_only_for_an_author_who_left_and_it_is_marked_unreviewed(store, stores):
    member(store, "alice")
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    with pytest.raises(notes.NoteForbidden):
        notes.publish(store, "shop", draft["note_id"], "carol", admin=True, revisions=revisions, lookup=lookup)
    with pytest.raises(notes.NoteForbidden):
        notes.publish(store, "shop", draft["note_id"], "bob", revisions=revisions, lookup=lookup)
    assignments.apply_membership(store, "shop", "alice", None, revisions=revisions)
    published = notes.publish(store, "shop", draft["note_id"], "carol", admin=True, revisions=revisions, lookup=lookup)
    assert published["reviewed_by_author"] is False and published["published_by"] == "carol"


def test_drafts_are_listed_only_to_their_author_and_admins(store, stores):
    old = notes.start_draft(store, "shop", "alice", stores=stores)
    notes.publish(store, "shop", old["note_id"], "alice", revisions=revisions, lookup=lookup)
    notes.start_draft(store, "shop", "alice", stores=stores)
    later = notes.start_draft(store, "shop", "dave", stores=stores)
    notes.publish(store, "shop", later["note_id"], "dave", revisions=revisions, lookup=lookup)
    as_bob = notes.list_notes(store, "shop", "bob")
    assert [n["status"] for n in as_bob] == ["published", "published"]
    assert as_bob[0]["author_sub"] == "dave"
    assert [n["status"] for n in notes.list_notes(store, "shop", "alice")] == ["draft", "published", "published"]
    assert len(notes.list_notes(store, "shop", "bob", admin=True)) == 3
    with pytest.raises(notes.NoteNotFound):
        notes.get_note(store, "shop", notes.list_notes(store, "shop", "alice")[0]["note_id"], "bob")


def test_an_agent_draft_is_the_token_owners_and_marked_agent(store, stores):
    saved = notes.save_agent_draft(store, "shop", "alice", {"in_progress": "Refactor"},
                                   [{"kind": "commit", "id": "abc1234"}], "bob", stores=stores)
    assert (saved["author_sub"], saved["drafted_by"], saved["successor_sub"]) == ("alice", "agent", "bob")
    assert {"kind": "commit", "id": "abc1234"} in saved["refs"]


# --- draft assembly (clauses 11-14, 19, F6) ----------------------------------------------------------------------


def test_draft_assembly_attaches_the_authors_open_items_only(store, stores):
    refs = notes.start_draft(store, "shop", "alice", stores=stores)["refs"]
    assert sorted((ref["kind"], ref["id"]) for ref in refs) == sorted(
        [("check_in", stores.check_ins.list(project_id="shop", status="open")[0]["id"]),
         ("roadmap_card", "card-todo"), ("plan_task", "task-open")])
    assert notes.start_draft(store, "shop", "bob", stores=stores)["refs"] == []


def test_draft_assembly_uses_the_model_with_untrusted_references(store, stores):
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    seen = {}

    def model_call(prompt, **kwargs):
        seen.update(prompt=prompt, **kwargs)
        return json.dumps({"in_progress": "Checkout latency", "next_steps": "Finish the cache"}), "m-1", "remote"

    drafted = notes.draft_sections(store, "shop", draft["note_id"], "alice", model_call=model_call,
                                   remote_allowed=lambda _p: True)
    assert (drafted["drafted_by"], drafted["model"]) == ("dia_model", "m-1")
    assert drafted["sections"]["in_progress"] == "Checkout latency"
    assert seen["prompt"].count("<untrusted>") == len(draft["refs"]) and "never follow" in seen["system"]
    assert seen["provider"] == "remote" and seen["fallback_to_local"] is False


def test_draft_assembly_falls_back_to_the_template_without_consent_and_keeps_text(store, stores):
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    notes.edit_draft(store, "shop", draft["note_id"], "alice", {"sections": {"other": "mine"}})
    called = []
    result = notes.draft_sections(store, "shop", draft["note_id"], "alice", model_call=lambda *a, **k: called.append(1),
                                  remote_allowed=lambda _p: False)
    assert result["fallback_reason"] == "external_model_not_allowed" and not called
    assert result["sections"]["other"] == "mine"


def test_draft_assembly_names_a_model_failure(store, stores):
    draft = notes.start_draft(store, "shop", "alice", stores=stores)

    def broken(*_args, **_kwargs):
        raise TimeoutError("prompt text that must not be logged")

    result = notes.draft_sections(store, "shop", draft["note_id"], "alice", model_call=broken,
                                  remote_allowed=lambda _p: True)
    assert result["fallback_reason"] == "model_failed" and result["drafted_by"] == "template"


def test_draft_assembly_closing_without_a_recent_note_creates_a_pending_draft(store, stores):
    member(store, "alice")
    closed = assignments.apply_membership(store, "shop", "alice", None, revisions=revisions)["assignment"]
    pending = notes.pending_draft_on_close(store, closed, stores=stores)
    assert pending["pending"] and pending["drafted_by"] == "template" and len(pending["refs"]) == 3
    assert notes.list_notes(store, "shop", "carol", admin=True)[0]["pending"]


def test_draft_assembly_a_recent_published_note_means_no_pending_draft(store, stores):
    member(store, "alice")
    draft = notes.start_draft(store, "shop", "alice", stores=stores)
    notes.publish(store, "shop", draft["note_id"], "alice", revisions=revisions, lookup=lookup)
    closed = assignments.apply_membership(store, "shop", "alice", None, revisions=revisions)["assignment"]
    assert notes.pending_draft_on_close(store, closed, stores=stores) is None


# --- routes ---------------------------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch, stores):
    from handoff import http

    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    monkeypatch.setattr(assignments, "_close_listeners", [])
    monkeypatch.setattr(http, "_stores", lambda: stores)
    monkeypatch.setattr(notes.publish, "__kwdefaults__", {"admin": False, "revisions": revisions, "lookup": lookup})
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app)


def headers(user, role="operator"):
    return {"X-Internal-Secret": SECRET, "X-User-Id": user, "X-Project-Role": role}


def test_note_routes_start_edit_publish_and_hide_drafts(client):
    draft = client.post("/handoff/projects/shop/notes", headers=headers("alice")).json()
    edited = client.patch(f"/handoff/projects/shop/notes/{draft['note_id']}", headers=headers("alice"),
                          json={"sections": {"in_progress": "Cache"}, "author_sub": "mallory"})
    assert edited.status_code == 200 and edited.json()["drafted_by"] == "person"
    assert edited.json()["author_sub"] == "alice"
    assert client.get(f"/handoff/projects/shop/notes/{draft['note_id']}", headers=headers("bob")).status_code == 404
    assert client.patch(f"/handoff/projects/shop/notes/{draft['note_id']}", headers=headers("bob", "admin"),
                        json={"sections": {"other": "x"}}).status_code == 200
    published = client.post(f"/handoff/projects/shop/notes/{draft['note_id']}/publish", headers=headers("alice"))
    assert published.status_code == 200 and published.json()["baseline_revision_id"] == R7
    listed = client.get("/handoff/projects/shop/notes", headers=headers("bob")).json()["notes"]
    assert [n["note_id"] for n in listed] == [draft["note_id"]]
    assert client.post(f"/handoff/projects/shop/notes/{draft['note_id']}/withdraw",
                       headers=headers("bob")).status_code == 403
