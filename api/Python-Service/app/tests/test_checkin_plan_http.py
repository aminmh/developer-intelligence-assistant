"""Internal improvement-plan routes (.archcore/check-in-calendar/check-in-improvement-plan.spec.md, clauses 28-34)."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runs.store as run_store
from checkins import http, plan_http
from checkins.store import CheckInStore
from infra import remote_consent
from runtime import llm
from datetime import datetime, timedelta, timezone

from tests import plan_fakes
from tests.plan_fakes import FakeSources, model_answer

SECRET = "s" * 32


def checkin(store, fingerprint, **kwargs):
    """A check-in seen an hour ago by the clock: the routes read the period from today."""
    return plan_fakes.checkin(store, fingerprint, created=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
                              **kwargs)


class _Inline:
    """Runs the background generation in the request, so the test sees its outcome."""

    def __init__(self, target, name=None, daemon=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    sources = FakeSources(store)
    runs = run_store.RunStore(tmp_path / "runs.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(plan_http, "_store", lambda: store)
    monkeypatch.setattr(plan_http, "_sources", lambda: sources)
    monkeypatch.setattr(run_store, "default_store", lambda: runs)
    monkeypatch.setattr(plan_http.threading, "Thread", _Inline)
    monkeypatch.setattr(remote_consent, "require_remote_source_allowed", lambda project_id: None)
    monkeypatch.setattr(llm, "remote_configured", lambda: True)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(plan_http.router)
    test_client = TestClient(app)
    test_client.headers.update({"x-internal-secret": SECRET, "x-user-id": "amin"})
    test_client.store, test_client.runs, test_client.monkeypatch = store, runs, monkeypatch
    return test_client


def _answer(client, tasks):
    call = model_answer(tasks)
    client.monkeypatch.setattr(plan_http, "_model_call", lambda: call)
    return call


def test_generating_needs_consent_a_remote_model_a_user_and_a_valid_period(client, monkeypatch):
    assert client.post("/checkins/projects/pizza/plan", json={}, headers={"x-user-id": ""}).status_code == 400
    assert client.post("/checkins/projects/pizza/plan", json={"period_from": "2026-01-01", "period_to": "2026-12-01"}
                       ).json()["detail"] == "The evidence period is at most 180 days."

    def refuse(project_id):
        raise remote_consent.RemoteSourceNotAllowed(project_id)

    monkeypatch.setattr(remote_consent, "require_remote_source_allowed", refuse)
    assert client.post("/checkins/projects/pizza/plan", json={}).status_code == 409
    monkeypatch.setattr(remote_consent, "require_remote_source_allowed", lambda project_id: None)
    monkeypatch.setattr(llm, "remote_configured", lambda: False)
    response = client.post("/checkins/projects/pizza/plan", json={})
    assert response.status_code == 503 and "No remote model" in response.json()["detail"]


def test_a_plan_is_written_in_the_background_and_read_with_its_scorecard(client):
    first = checkin(client.store, "sentry:1", severity="critical")
    _answer(client, [{"title": "Stop the crash", "evidence_ids": [f"checkin:{first['id']}"]}])
    started = client.post("/checkins/projects/pizza/plan", json={})
    assert started.status_code == 202 and started.json()["run_id"].startswith("ipr_")
    body = client.get("/checkins/projects/pizza/plan").json()
    assert body["plan"]["version"] == 1 and body["plan"]["label"] == "hypothesis" and not body["running"]
    assert body["tasks"][0]["title"] == "Stop the crash" and body["summary"]["evidence_total"] == 1
    assert {row["key"] for row in body["scorecard"]} >= {"weighted_risk", "active_checkins", "gate_blocking"}
    assert client.get("/checkins/projects/pizza/plan/history").json()["versions"][0]["tasks"] == 1


def test_an_empty_period_or_an_unusable_answer_fails_the_run_and_keeps_the_previous_plan(client):
    _answer(client, [])
    client.post("/checkins/projects/pizza/plan", json={})
    failed = client.get("/checkins/projects/pizza/plan").json()
    assert failed["plan"] is None and failed["failed"]["error_code"] == "nothing_to_plan"
    first = checkin(client.store, "sentry:1")
    _answer(client, [{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    client.post("/checkins/projects/pizza/plan", json={})
    _answer(client, [{"title": "Invented", "evidence_ids": ["checkin:nope"]}])
    client.post("/checkins/projects/pizza/plan", json={})
    body = client.get("/checkins/projects/pizza/plan").json()
    assert body["plan"]["version"] == 1 and body["failed"]["error_code"] == "plan_unusable"


def test_only_one_plan_is_written_at_a_time(client):
    client.runs.claim("ipr_busy", "improvement_plan", "pizza", limits=[("improvement_plan:pizza", 1)])
    response = client.post("/checkins/projects/pizza/plan", json={})
    assert response.status_code == 409 and "already being written" in response.json()["detail"]
    assert client.get("/checkins/projects/pizza/plan").json()["running"] is True


def test_task_moves_assignments_and_the_done_refusal(client):
    first = checkin(client.store, "sentry:1")
    _answer(client, [{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    client.post("/checkins/projects/pizza/plan", json={})
    task_id = client.get("/checkins/projects/pizza/plan").json()["tasks"][0]["task_id"]
    url = f"/checkins/projects/pizza/plan/tasks/{task_id}"
    assert client.put(url, json={"status": "accepted"}).json()["task"]["status"] == "accepted"
    refused = client.put(url, json={"status": "done"})
    assert refused.status_code == 409 and "Only its evidence closes a task" in refused.json()["detail"]
    assert client.put(url, json={"assign": True, "owner_sub": "dev-3"}).json()["task"]["owner_sub"] == "dev-3"
    assert client.put(f"/checkins/projects/other/plan/tasks/{task_id}", json={"status": "dropped"}).status_code == 404
    assert client.put(url, json={"status": "dropped"}, headers={"x-user-id": ""}).status_code == 400


def test_refresh_and_settings(client):
    assert client.post("/checkins/projects/pizza/plan/refresh").status_code == 404
    first = checkin(client.store, "sentry:1")
    _answer(client, [{"title": "Fix", "evidence_ids": [f"checkin:{first['id']}"]}])
    client.post("/checkins/projects/pizza/plan", json={})
    refreshed = client.post("/checkins/projects/pizza/plan/refresh").json()
    assert refreshed["refreshed"] == {"closed": 0, "reopened": 0, "judged": 0} and len(refreshed["trend"]) == 2
    assert client.get("/checkins/projects/pizza/plan/settings").json()["settings"] == {"weekly_refresh": True,
                                                                                         "auto_regenerate": False}
    saved = client.put("/checkins/projects/pizza/plan/settings", json={"weekly_refresh": False, "auto_regenerate": True})
    assert saved.json()["settings"] == {"weekly_refresh": False, "auto_regenerate": True}
    assert client.get("/checkins/projects/../plan").status_code in (400, 404)
