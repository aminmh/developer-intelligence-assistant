"""Profile uploads accept the internal secret or the project's own derived token, and nothing else."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from telemetry import runtime_http as telemetry_http
from telemetry.http import project_list_router
from telemetry.runtime_http import runtime_router
from telemetry.profile_tokens import profile_token

SECRET = "profile-upload-secret-with-at-least-32-characters"
REVISION = "rev_" + "1" * 32


def _client(monkeypatch, stored):
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)

    class Registry:
        def get_by_revision_id(self, project_id, revision_id):
            return {"commit_sha": "c" * 40}

    def store(_client, project_id, revision_id, commit_sha, profiles):
        stored.append(project_id)
        return len(profiles)
    monkeypatch.setattr(telemetry_http, "get_registry", lambda: Registry())
    monkeypatch.setattr("telemetry.profiles.store_profiles", store)
    monkeypatch.setattr("telemetry.runtime.ClickHouseRuntime", lambda: object())
    monkeypatch.setattr("telemetry.events.publish_runtime_update", lambda: None)
    app = FastAPI()
    app.include_router(runtime_router)
    app.include_router(project_list_router)
    return TestClient(app)


def _post(client, project, token):
    headers = {"x-internal-secret": token} if token else {}
    return client.post("/telemetry/runtime/profiles", headers=headers,
                       json={"profiles": [{"project_id": project, "revision_id": REVISION}]})


def test_a_project_token_uploads_only_for_its_own_project(monkeypatch):
    stored = []
    client = _client(monkeypatch, stored)
    assert _post(client, "billing", profile_token("billing")).status_code == 200
    assert stored == ["billing"]
    assert _post(client, "orders", profile_token("billing")).status_code == 401
    assert stored == ["billing"]


def test_the_internal_secret_still_works_and_other_credentials_do_not(monkeypatch):
    stored = []
    client = _client(monkeypatch, stored)
    assert _post(client, "billing", SECRET).status_code == 200
    assert _post(client, "billing", "x" * 64).status_code == 401
    assert _post(client, "billing", None).status_code == 401
    assert stored == ["billing"]


def test_a_project_token_does_not_open_the_rest_of_the_internal_api(monkeypatch):
    client = _client(monkeypatch, [])
    response = client.get("/telemetry/runtime/projects", headers={"x-internal-secret": profile_token("billing")})
    assert response.status_code == 401


def test_the_token_is_stable_per_project_and_needs_a_configured_secret(monkeypatch):
    assert profile_token("billing", SECRET) == profile_token("billing", SECRET)
    assert profile_token("billing", SECRET) != profile_token("orders", SECRET)
    assert SECRET not in profile_token("billing", SECRET)
    assert len(profile_token("billing", SECRET)) == 64
    assert profile_token("billing", "short") is None
    monkeypatch.delenv("RAG_CALLBACK_SECRET", raising=False)
    assert profile_token("billing") is None
