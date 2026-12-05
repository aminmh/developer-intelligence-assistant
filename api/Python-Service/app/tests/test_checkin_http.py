"""Internal check-in routes (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T6).

The web server checks project access and names the user in ``X-User-Id``; these routes trust only the
internal secret, like the Sentry routes.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from checkins import http
from checkins.store import CheckInStore

SECRET = "s" * 32


@pytest.fixture()
def client(tmp_path, monkeypatch):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(http.router)
    test_client = TestClient(app)
    test_client.headers.update({"x-internal-secret": SECRET, "x-user-id": "amin"})
    test_client.store = store
    return test_client


def _create(store: CheckInStore, fingerprint: str = "sentry:42", project_id: str = "pizza") -> dict:
    return store.create(project_id, fingerprint, title="TypeError", kind="reactive", source="sentry",
                        severity="high", evidence={"issue_id": fingerprint.split(":")[1]}, actor="sentry")


def test_routes_need_the_internal_secret(client):
    assert client.get("/checkins", headers={"x-internal-secret": "wrong"}).status_code == 401


def test_list_and_detail(client):
    first = _create(client.store)
    _create(client.store, "sentry:7", project_id="other")
    listed = client.get("/checkins", params={"project_id": "pizza"}).json()["check_ins"]
    assert [c["id"] for c in listed] == [first["id"]]
    assert client.get("/checkins", params={"project_id": "../etc"}).status_code == 400
    detail = client.get(f"/checkins/{first['id']}").json()
    assert detail["check_in"]["fingerprint"] == "sentry:42"
    assert [a["action"] for a in detail["activity"]] == ["created"]
    assert client.get("/checkins/ci_missing").status_code == 404


def test_done_moves_to_verification_and_records_the_user(client):
    check_in = _create(client.store)
    moved = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "awaiting_verification"})
    assert moved.status_code == 200 and moved.json()["check_in"]["status"] == "awaiting_verification"
    assert client.store.activity(check_in["id"])[-1]["actor"] == "amin"
    # Only verification resolves; the API never does.
    refused = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "resolved"})
    assert refused.status_code == 422  # not a status a caller can request


def test_dismiss_requires_reason(client):
    check_in = _create(client.store)
    missing = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "dismissed"})
    assert missing.status_code == 400 and "reason" in missing.json()["detail"]
    dismissed = client.post(f"/checkins/{check_in['id']}/transition",
                            json={"status": "dismissed", "reason": "noise", "note": "flaky upstream"})
    assert dismissed.json()["check_in"]["dismiss_reason"] == "noise"
    again = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "in_progress"})
    assert again.status_code == 409


def test_snooze_needs_a_future_date(client):
    check_in = _create(client.store)
    assert client.post(f"/checkins/{check_in['id']}/transition", json={"status": "snoozed"}).status_code == 400
    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    snoozed = client.post(f"/checkins/{check_in['id']}/transition",
                          json={"status": "snoozed", "snooze_until": future})
    assert snoozed.json()["check_in"]["snooze_until"] == future


def test_transitions_need_a_user(client):
    check_in = _create(client.store)
    response = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "in_progress"},
                           headers={"x-user-id": ""})
    assert response.status_code == 400


def test_project_default_owner(client):
    assert client.get("/checkins/projects/pizza/owner").json() == {"owner_sub": None}
    assert client.put("/checkins/projects/pizza/owner", json={"owner_sub": "sara"}).json() == {"owner_sub": "sara"}
    assert client.store.default_owner("pizza") == "sara"
    assert client.put("/checkins/projects/pizza/owner", json={"owner_sub": None}).json() == {"owner_sub": None}


def test_main_app_serves_the_routes():
    from main import app

    paths = {route.path for route in app.routes}
    assert {"/checkins", "/checkins/{check_in_id}", "/checkins/{check_in_id}/transition"} <= paths
