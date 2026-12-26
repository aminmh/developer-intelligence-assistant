"""Per-source Git webhook secrets (.archcore/code-quality/git-source-handshake.spec.md, clauses 1-4, 8, F5)."""
from __future__ import annotations

import hashlib

import pytest

from infra.app_secrets import KEY_FILE
from telemetry.registry import SnapshotRegistry
from telemetry import webhook_secrets
from telemetry.webhook_secrets import WebhookSecretUnavailable, generate_secret, provider_for, verification_material

GITLAB = "gitlab.example.com/team/shop"
GITHUB = "acme/shop"


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_SECRETS_KEY", raising=False)
    registry = SnapshotRegistry(tmp_path)
    registry.save_git_source("user-1", "shop", GITLAB, "main", "cred-1", "https://gitlab.example.com/team/shop.git")
    registry.save_git_source("user-1", "blog", GITHUB, "main", "cred-2")
    return registry


def test_provider_follows_the_stored_repository_identity(registry):
    assert provider_for(registry.get_git_source("user-1", "shop")) == "gitlab"
    assert provider_for(registry.get_git_source("user-1", "blog")) == "github"


def test_gitlab_secret_is_stored_as_a_hash_only(registry, tmp_path):
    """Clause 1: GitLab keeps only the SHA-256; the plaintext is nowhere in the database."""
    secret = generate_secret(registry, "user-1", "shop")
    assert len(secret) >= 32
    row = registry.get_git_source("user-1", "shop")
    assert row["webhook_secret_sha256"] == hashlib.sha256(secret.encode()).hexdigest()
    assert row["webhook_secret_enc"] is None and row["webhook_secret_set_at"]
    assert secret.encode() not in (tmp_path / "snapshots.sqlite").read_bytes()
    assert verification_material(registry.git_source_for_repository(GITLAB), registry.root) == {
        "provider": "gitlab", "secret_sha256": row["webhook_secret_sha256"]}


def test_github_secret_is_stored_encrypted(registry, tmp_path):
    """Clause 2: GitHub keeps an encrypted copy, readable only with the app key."""
    secret = generate_secret(registry, "user-1", "blog")
    row = registry.get_git_source("user-1", "blog")
    assert row["webhook_secret_sha256"] is None and row["webhook_secret_enc"]
    assert secret not in row["webhook_secret_enc"]
    assert secret.encode() not in (tmp_path / "snapshots.sqlite").read_bytes()
    assert verification_material(registry.git_source_for_repository(GITHUB), registry.root) == {"provider": "github", "secret": secret}
    key_file = tmp_path / KEY_FILE
    assert key_file.exists() and oct(key_file.stat().st_mode & 0o777) == "0o600"


def test_regenerating_replaces_the_secret(registry):
    """Clause 4: the previous secret stops working at once."""
    first = generate_secret(registry, "user-1", "shop")
    second = generate_secret(registry, "user-1", "shop")
    assert first != second
    stored = registry.get_git_source("user-1", "shop")["webhook_secret_sha256"]
    assert stored == hashlib.sha256(second.encode()).hexdigest()


def test_a_source_without_a_secret_has_no_material(registry):
    """Clause 7 starts here: no material means the web server falls back to the environment secret."""
    assert verification_material(registry.git_source_for_repository(GITLAB), registry.root) is None


def test_an_environment_key_wins_over_the_key_file(registry, tmp_path, monkeypatch):
    monkeypatch.setenv("APP_SECRETS_KEY", "k" * 40)
    secret = generate_secret(registry, "user-1", "blog")
    assert not (tmp_path / KEY_FILE).exists()
    assert verification_material(registry.git_source_for_repository(GITHUB), registry.root)["secret"] == secret
    monkeypatch.setenv("APP_SECRETS_KEY", "x" * 40)  # another key cannot read it
    assert verification_material(registry.git_source_for_repository(GITHUB), registry.root) is None


def test_a_missing_key_refuses_github_secrets(registry, monkeypatch):
    """F5: without an app key no GitHub secret is stored."""
    monkeypatch.setattr(webhook_secrets, "app_key", lambda _root: None)
    with pytest.raises(WebhookSecretUnavailable, match="key"):
        generate_secret(registry, "user-1", "blog")
    assert registry.get_git_source("user-1", "blog")["webhook_secret_enc"] is None


def test_verified_deliveries_are_recorded(registry):
    """Clause 8: a verified webhook stamps the source."""
    registry.mark_webhook_verified(GITLAB)
    assert registry.get_git_source("user-1", "shop")["webhook_verified_at"]


def test_unknown_sources_cannot_get_a_secret(registry):
    with pytest.raises(LookupError):
        generate_secret(registry, "user-1", "nowhere")


# --- routes (T2) ---------------------------------------------------------------------------------------

@pytest.fixture
def client(registry, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from telemetry import git_source, http

    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 40)
    monkeypatch.setattr(http, "get_registry", lambda: registry)
    original = git_source.GitSourceService
    monkeypatch.setattr(git_source, "GitSourceService", lambda *a, **k: original(registry, sources=object()))
    app = FastAPI()
    app.include_router(http.git_router)
    return TestClient(app)


INTERNAL = {"x-internal-secret": "s" * 40}
USER = {**INTERNAL, "x-user-id": "user-1"}


def test_secret_routes_return_the_secret_once(client, registry):
    """Clause 3: the generate route returns the plaintext; nothing afterwards does."""
    assert client.post("/telemetry/git/projects/shop/webhook-secret", headers=INTERNAL).status_code == 401
    created = client.post("/telemetry/git/projects/shop/webhook-secret", headers=USER)
    assert created.status_code == 200
    body = created.json()
    assert body["provider"] == "gitlab" and len(body["secret"]) >= 32 and body["set_at"]

    status = client.get("/telemetry/git/projects/shop", headers=USER)
    assert status.json()["source"]["webhook_secret_set_at"] and body["secret"] not in status.text
    assert "webhook_secret_sha256" not in status.text
    assert client.post("/telemetry/git/projects/nowhere/webhook-secret", headers=USER).status_code == 404


def test_webhook_target_routes_carry_the_verification_material(client, registry):
    """Clauses 5-7: the internal lookup gives the hash (GitLab) or the secret (GitHub), or nothing to fall back."""
    plain = client.get(f"/telemetry/git/webhook-target?repository={GITLAB}", headers=INTERNAL).json()
    assert "secret_sha256" not in plain and "secret" not in plain

    gitlab = client.post("/telemetry/git/projects/shop/webhook-secret", headers=USER).json()["secret"]
    target = client.get(f"/telemetry/git/webhook-target?repository={GITLAB}", headers=INTERNAL).json()
    assert target["provider"] == "gitlab"
    assert target["secret_sha256"] == hashlib.sha256(gitlab.encode()).hexdigest()

    github = client.post("/telemetry/git/projects/blog/webhook-secret", headers=USER).json()["secret"]
    target = client.get("/telemetry/git/webhook-target?repository=acme%2Fshop", headers=INTERNAL).json()
    assert (target["provider"], target["secret"]) == ("github", github)


def test_verified_delivery_routes_stamp_the_source(client, registry):
    """Clause 8: the web server reports a verified delivery by repository."""
    assert client.post("/telemetry/git/webhook-verified", json={"repository": GITLAB}).status_code == 401
    assert client.post("/telemetry/git/webhook-verified", headers=INTERNAL, json={"repository": GITLAB}).status_code == 204
    assert registry.get_git_source("user-1", "shop")["webhook_verified_at"]


def test_webhook_target_routes_find_gitlab_sources_by_web_url(client, registry):
    """GitLab webhooks name the project by its web URL; the lookup resolves it to the stored key."""
    found = client.get("/telemetry/git/webhook-target?repository=https%3A%2F%2Fgitlab.example.com%2Fteam%2Fshop",
                       headers=INTERNAL)
    assert found.status_code == 200 and found.json()["project_id"] == "shop"
    missing = client.get("/telemetry/git/webhook-target?repository=https%3A%2F%2Fgitlab.example.com%2Fteam%2Fother",
                         headers=INTERNAL)
    assert missing.status_code == 404


# --- webhook address setting (T6) ----------------------------------------------------------------------

def test_webhook_address_accepts_only_absolute_urls_without_credentials():
    """Clause 16: an absolute HTTP or HTTPS URL, normalized without a trailing slash."""
    from telemetry.webhook_secrets import validate_address

    assert validate_address("https://dia.example.com/") == "https://dia.example.com"
    assert validate_address("http://localhost:3000") == "http://localhost:3000"
    assert validate_address("https://gw.example.com/dia") == "https://gw.example.com/dia"
    for bad in ["dia.example.com", "ftp://dia.example.com", "https://user:pw@dia.example.com", "https://dia.example.com/?a=1",
                "https://dia.example.com/#x", "", "javascript:alert(1)", "https://" + "a" * 600 + ".com"]:
        with pytest.raises(ValueError):
            validate_address(bad)


def test_webhook_address_routes_store_and_clear_the_setting(client, registry):
    assert client.get("/telemetry/git/webhook-address").status_code == 401
    assert client.get("/telemetry/git/webhook-address", headers=INTERNAL).json()["url"] is None
    saved = client.put("/telemetry/git/webhook-address", headers=USER, json={"url": "https://dia.example.com/"})
    assert saved.status_code == 200 and saved.json()["url"] == "https://dia.example.com"
    assert client.get("/telemetry/git/webhook-address", headers=INTERNAL).json()["url"] == "https://dia.example.com"
    assert client.put("/telemetry/git/webhook-address", headers=USER, json={"url": "dia.example.com"}).status_code == 422
    cleared = client.put("/telemetry/git/webhook-address", headers=USER, json={"url": None})
    assert cleared.status_code == 200 and cleared.json()["url"] is None


def test_registered_secret_routes_store_the_supplied_secret_and_hook(client, registry):
    """Clause 12: after the provider accepts a webhook, the web server stores its secret and hook id."""
    secret = "r" * 43
    stored = client.put("/telemetry/git/projects/shop/webhook-secret", headers=USER, json={"secret": secret, "hook_id": "17"})
    assert stored.status_code == 200 and "secret" not in stored.json()
    row = registry.get_git_source("user-1", "shop")
    assert row["webhook_secret_sha256"] == hashlib.sha256(secret.encode()).hexdigest() and row["webhook_hook_id"] == "17"
    assert client.put("/telemetry/git/projects/shop/webhook-secret", headers=USER, json={"secret": "short"}).status_code == 422
    assert client.put("/telemetry/git/projects/shop/webhook-secret", headers=INTERNAL, json={"secret": secret}).status_code == 401
