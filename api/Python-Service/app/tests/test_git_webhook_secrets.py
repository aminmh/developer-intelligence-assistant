"""Per-source Git webhook secrets (.archcore/code-quality/git-source-handshake.spec.md, clauses 1-4, 8, F5)."""
from __future__ import annotations

import hashlib

import pytest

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
    key_file = tmp_path / webhook_secrets.KEY_FILE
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
    assert not (tmp_path / webhook_secrets.KEY_FILE).exists()
    assert verification_material(registry.git_source_for_repository(GITHUB), registry.root)["secret"] == secret
    monkeypatch.setenv("APP_SECRETS_KEY", "x" * 40)  # another key cannot read it
    assert verification_material(registry.git_source_for_repository(GITHUB), registry.root) is None


def test_a_missing_key_refuses_github_secrets(registry, monkeypatch):
    """F5: without an app key no GitHub secret is stored."""
    monkeypatch.setattr(webhook_secrets, "_key", lambda _root: None)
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
