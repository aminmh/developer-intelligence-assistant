"""Encrypted connector tokens (.archcore/installation/public-server-mode.spec.md, clauses 7, 9, 10, 12, F3)."""
from __future__ import annotations

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from infra import app_secrets
from telemetry import http as telemetry_http
from telemetry.connector_tokens import GIT, ConnectorTokens, TokenStoreUnavailable, TokenUnreadable
from telemetry.registry import SnapshotRegistry

TOKEN = "glpat-example-not-a-real-token"
INTERNAL = {"X-Internal-Secret": "i" * 40}


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_SECRETS_KEY", "k" * 64)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "i" * 40)
    registry = SnapshotRegistry(tmp_path)
    monkeypatch.setattr(telemetry_http, "get_registry", lambda: registry)
    return registry


@pytest.fixture
def shared(registry):
    """Two projects that share one Git credential."""
    credential = str(uuid4())
    registry.save_git_source("user-1", "shop", "gitlab.example.com/team/shop", "main", credential)
    registry.save_git_source("user-1", "blog", "gitlab.example.com/team/blog", "main", credential)
    ConnectorTokens(registry, GIT).save(credential, TOKEN)
    return credential


@pytest.fixture
def client(registry):
    app = FastAPI()
    app.include_router(telemetry_http.git_router)
    return TestClient(app)


def delete_project(registry, project_id):
    with registry._connect() as db:  # what a project purge runs for every table with a project_id
        db.execute("DELETE FROM git_sources WHERE project_id=?", (project_id,))


def test_a_token_is_stored_encrypted_and_read_back(registry, shared, tmp_path):
    assert ConnectorTokens(registry, GIT).read(shared) == TOKEN
    assert TOKEN.encode() not in (tmp_path / "snapshots.sqlite").read_bytes()


def test_a_token_is_bound_to_its_connector_and_credential(registry, shared):
    """Clause 7: a stored token copied to another credential or connector cannot be read there."""
    stored, other = registry.connector_token(GIT, shared), str(uuid4())
    registry.save_connector_token(GIT, other, stored)
    registry.save_connector_token("jira", shared, stored)
    for connector, credential in ((GIT, other), ("jira", shared)):
        with pytest.raises(TokenUnreadable, match="Enter it again"):
            ConnectorTokens(registry, connector).read(credential)


def test_a_changed_key_asks_for_the_token_again(registry, shared, monkeypatch):
    monkeypatch.setenv("APP_SECRETS_KEY", "z" * 64)
    with pytest.raises(TokenUnreadable):
        ConnectorTokens(registry, GIT).read(shared)


def test_nothing_is_stored_without_a_key(registry, shared, monkeypatch):
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "production")
    monkeypatch.delenv("APP_SECRETS_KEY")
    with pytest.raises(TokenStoreUnavailable, match="APP_SECRETS_KEY"):
        ConnectorTokens(registry, GIT).save(shared, "another")


def test_the_token_goes_with_the_last_project_that_uses_it(registry, shared):
    """Clause 12: deleting one project keeps a token its other project still uses."""
    delete_project(registry, "shop")
    assert ConnectorTokens(registry, GIT).read(shared) == TOKEN
    delete_project(registry, "blog")
    assert registry.connector_token(GIT, shared) is None


def test_a_replaced_credential_takes_its_unshared_token_along(registry, shared):
    registry.save_git_source("user-1", "shop", "gitlab.example.com/team/shop", "main", str(uuid4()))
    assert registry.connector_token(GIT, shared)
    registry.save_git_source("user-1", "blog", "gitlab.example.com/team/blog", "main", str(uuid4()))
    assert registry.connector_token(GIT, shared) is None


def test_syncing_a_source_keeps_its_token(registry, shared):
    registry.update_git_source_status("user-1", "shop", status="synced")
    registry.save_git_source("user-1", "shop", "gitlab.example.com/team/shop", "develop", shared)
    assert ConnectorTokens(registry, GIT).read(shared) == TOKEN


def test_the_internal_api_saves_checks_reads_and_removes(client, shared):
    def call(action, **fields):
        return client.post("/telemetry/git/projects/shop/credential", headers=INTERNAL,
                           json={"action": action, "credential_id": shared, **fields})

    assert call("save", token="  new-token  ").json() == {"saved": True}
    assert call("status").json() == {"saved": True}
    answer = call("read")
    assert answer.json() == {"token": "new-token"} and answer.headers["cache-control"] == "no-store"
    assert call("save", token="").status_code == 422
    assert call("remove").json() == {"saved": False}
    assert call("status").json() == {"saved": False}
    assert call("read").status_code == 404
    assert call("print").status_code == 422


def test_the_internal_api_refuses_strangers_and_other_projects(client, registry, shared):
    body = {"action": "read", "credential_id": shared}
    assert client.post("/telemetry/git/projects/shop/credential", json=body).status_code == 401
    registry.save_git_source("user-2", "other", "gitlab.example.com/team/other", "main", str(uuid4()))
    assert client.post("/telemetry/git/projects/other/credential", json=body, headers=INTERNAL).status_code == 404


def test_an_unreadable_token_is_reported_not_treated_as_missing(client, shared, monkeypatch):
    monkeypatch.setenv("APP_SECRETS_KEY", "z" * 64)
    answer = client.post("/telemetry/git/projects/shop/credential", headers=INTERNAL,
                         json={"action": "status", "credential_id": shared})
    assert answer.status_code == 409 and "Enter it again" in answer.json()["detail"]


def test_purposes_do_not_mix():
    key = b"k" * 32
    assert app_secrets.decrypt(key, app_secrets.encrypt(key, "secret", "one"), "two") is None
    assert app_secrets.decrypt(key, "not base64 at all", "one") is None
