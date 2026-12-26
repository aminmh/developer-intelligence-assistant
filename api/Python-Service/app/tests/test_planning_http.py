"""Internal routes of Planning (.archcore/planning/planning.spec.md)."""
from __future__ import annotations

import json
from urllib.parse import quote

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import runs.store as run_store
from planning import http, service
from planning.store import TABLES, PlanningStore
from tests.planning_fixtures import no_evidence

SECRET = "s" * 32
BASE = "/planning/projects/shop"
ROADMAP = b"Title,Goal,Due,Owner\nSearch,Grow,2027-05-01,Ann\nGift cards,,,\n"


class _Inline:
    def __init__(self, target, name=None, daemon=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture
def client(tmp_path, monkeypatch):
    store, runs = PlanningStore(tmp_path / "planning.sqlite"), run_store.RunStore(tmp_path / "runs.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(run_store, "default_store", lambda: runs)
    monkeypatch.setattr(http.threading, "Thread", _Inline)
    monkeypatch.setattr(service.recommend, "__kwdefaults__", service.recommend.__kwdefaults__ | {"evidence": no_evidence})
    monkeypatch.setattr("runtime.llm.remote_configured", lambda: True)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(http.router)
    found = TestClient(app)
    found.headers.update({"x-internal-secret": SECRET, "x-user-id": "olga"})
    found.store, found.runs = store, runs
    return found


def preview(client, data=ROADMAP, name="plan.csv", **options):
    return client.post(f"{BASE}/imports/preview", content=data, headers={"x-file-name": quote(name), "x-import-options": quote(json.dumps(options))})


def apply(client, found, **more):
    return client.post(f"{BASE}/imports/apply", json={"name": "2027", "filename": found["filename"], "version": found["version"], "items": found["items"],
                                                            "sheet": found["sheet"], "columns": [{"name": column["name"], "field": column["field"]} for column in found["columns"]]} | more)


def test_every_route_needs_the_internal_secret_and_changes_need_a_user(client):
    for route in http.router.routes:
        for method in route.methods:
            path = route.path.replace("{project_id}", "shop")
            assert client.request(method, path, headers={"x-internal-secret": "wrong"}).status_code in (401, 403), route.path
    del client.headers["x-user-id"]
    assert client.post(f"{BASE}/requests", json={"title": "x"}).status_code == 400
    assert client.get("/planning/projects/..%2Fetc").status_code in (404, 422)


def test_a_preview_stores_nothing_and_applying_it_does(client):
    found = preview(client, name="Fahrplan ü.csv").json()
    assert (found["filename"], found["version"], found["changes"], found["new_goals"]) == ("Fahrplan ü.csv", 0, None, ["Grow"])
    assert all(client.store.rows(table, "shop") == [] for table in TABLES)
    roadmap = apply(client, found).json()["roadmap"]
    overview = client.get(BASE).json()
    assert [(item["title"], item["goal"]) for item in overview["roadmaps"][0]["items"]] == [("Search", "Grow"), ("Gift cards", "")]

    newer = preview(client, b"Title,Due\nSearch,2027-06-01\nReturns,\n", roadmap_id=roadmap["roadmap_id"]).json()
    assert newer["version"] == 1 and newer["changes"]["added"] == ["Returns"] and newer["changes"]["removed"] == ["Gift cards"]
    assert newer["changes"]["changed"][0]["fields"]["due_on"] == ["2027-05-01", "2027-06-01"]
    assert apply(client, newer, roadmap_id=roadmap["roadmap_id"]).status_code == 200
    assert apply(client, newer, roadmap_id=roadmap["roadmap_id"]).status_code == 409
    assert client.delete(f"{BASE}/roadmaps/{roadmap['roadmap_id']}").status_code == 204
    assert client.store.rows("planning_items", "shop") == []


def test_a_corrected_column_is_remembered_for_the_next_version(client):
    first = preview(client, b"Title,Wie\nSearch,Ann\n", mapping={"title": 0, "owner": 1}).json()
    roadmap = apply(client, first).json()["roadmap"]
    again = preview(client, b"Wie,Title\nAnn,Search\n", roadmap_id=roadmap["roadmap_id"]).json()
    assert again["changes"] == {"added": [], "removed": [], "changed": []} and again["items"][0]["owner"] == "Ann"
    assert apply(client, again, roadmap_id=roadmap["roadmap_id"], name="Renamed").json()["roadmap"]["name"] == "Renamed"


def test_unusable_uploads_are_refused_with_what_to_do(client, monkeypatch):
    assert "Save it as .xlsx" in preview(client, b"x", "old.xls").json()["detail"]
    assert preview(client, roadmap_id="prm_gone").status_code == 404
    assert client.post(f"{BASE}/imports/preview", content=ROADMAP, headers={"x-file-name": "a.csv", "x-import-options": "[1]"}).status_code == 400
    monkeypatch.setattr(http, "MAX_FILE_BYTES", 10)
    assert preview(client).status_code == 413
    item = {"title": "x"}
    for wrong in ({"size": "huge"}, {"due_on": "tomorrow"}, {"status": "odd"}, {"jira_key": "nope"}, {"title": " "}, {"admin": True}):
        assert client.post(f"{BASE}/imports/apply", json={"name": "n", "filename": "f", "items": [item | wrong]}).status_code == 422, wrong


def test_items_from_text_need_the_projects_consent(client, monkeypatch):
    calls = []

    def model(prompt, **_options):
        calls.append(prompt)
        return json.dumps({"items": [{"title": "Rebuild the cart", "passage_id": "p1"}]}), "m", "remote"
    monkeypatch.setattr(http, "_model_call", lambda: model)
    text = b"In spring we rebuild the cart because it is slow."
    first = preview(client, text, "notes.txt").json()
    assert first["items"] == [] and first["has_text"] is True and first["model_blocked"] == service.CONSENT_OFF
    assert preview(client, text, "notes.txt", suggest=True).status_code == 409 and calls == []
    assert client.put(f"{BASE}/settings", json={"model_consent": True}).status_code == 200
    found = preview(client, text, "notes.txt", suggest=True).json()
    assert [(item["title"], item["from_model"]) for item in found["items"]] == [("Rebuild the cart", True)] and len(calls) == 1


def test_goals_requests_and_capacity(client):
    goal = client.post(f"{BASE}/goals", json={"title": "Grow", "importance": "high"}).json()["goal"]
    asked = client.post(f"{BASE}/requests", json={"title": "Vouchers"}).json()["request"]
    assert (asked["created_by"], asked["status"], asked["goal_id"]) == ("olga", "open", None)
    changed = client.patch(f"{BASE}/requests/{asked['request_id']}", json={"goal_id": goal["goal_id"], "size": "3 days"}).json()["request"]
    assert (changed["size"], changed["goal_id"], changed["title"]) == ("3d", goal["goal_id"], "Vouchers")
    assert client.patch(f"{BASE}/requests/{asked['request_id']}", json={"goal_id": "pgl_other"}).status_code == 400
    assert client.patch(f"{BASE}/requests/{asked['request_id']}", json={"size": None}).json()["request"]["size"] is None
    assert client.patch(f"/planning/projects/other/requests/{asked['request_id']}", json={"title": "Mine"}).status_code == 404
    assert client.post(f"{BASE}/requests", json={"title": "x", "status": "done"}).status_code == 422, "a member cannot set what an operator decides"
    assert client.delete(f"{BASE}/goals/{goal['goal_id']}").status_code == 204
    assert client.get(BASE).json()["requests"][0]["goal_id"] is None
    entry = {"label": "Team", "days": 10, "starts_on": "2027-01-01", "ends_on": "2027-01-14"}
    assert client.post(f"{BASE}/capacity", json=entry | {"ends_on": "2026-01-01"}).status_code == 400
    saved = client.post(f"{BASE}/capacity", json=entry).json()["capacity"]
    assert client.delete(f"{BASE}/capacity/{saved['capacity_id']}").status_code == 204


def test_a_recommendation_and_its_decisions(client):
    assert client.post(f"{BASE}/recommendations").status_code == 202
    assert client.get(BASE).json()["failed"] == "There is nothing to rank yet. Import a roadmap or add a request."
    apply(client, preview(client).json())
    assert client.post(f"{BASE}/recommendations").json()["status"] == "running"
    overview = client.get(BASE).json()
    found = overview["recommendation"]
    assert (overview["failed"], overview["running"], found["version"], found["created_by"]) == (None, False, 1, "olga")
    decisions = f"{BASE}/recommendations/{found['recommendation_id']}/decisions"
    row = found["rows"][0]["id"]
    assert client.post(decisions, json={"candidate_id": row, "action": "reject"}).status_code == 400
    after = client.post(decisions, json={"candidate_id": row, "action": "reject", "reason": "No budget"}).json()["recommendation"]
    assert after["rows"][0]["decision"]["action"] == "reject"
    assert client.get(f"{BASE}/decisions").json()["decisions"][0]["reason"] == "No budget"
    assert client.post(decisions, json={"candidate_id": "item:x", "action": "accept"}).status_code == 404
    assert client.put(f"{BASE}/suggestions/psg_x", json={"status": "confirmed"}).status_code == 404


def test_only_one_recommendation_is_made_at_a_time_and_a_restart_closes_it(client):
    client.runs.claim("prn_1", "planning_recommendation", "shop", limits=[("planning_recommendation:shop", 1)])
    assert client.post(f"{BASE}/recommendations").status_code == 409
    assert client.get(BASE).json()["running"] is True
    client.runs.recover_interrupted()
    overview = client.get(BASE).json()
    assert overview["running"] is False and "restarted before this finished" in overview["failed"]


def test_deleting_a_project_removes_its_planning(tmp_path, monkeypatch):
    from data_admin import paths

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    assert PlanningStore().path == paths.sqlite_files()["planning"] == tmp_path / "planning.sqlite"
    with PlanningStore().connect() as db:
        found = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        assert found == set(TABLES)
        for table in found:
            assert "project_id" in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}, table
