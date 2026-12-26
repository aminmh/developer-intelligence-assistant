"""Server mode refuses an unsafe start (.archcore/installation/public-server-mode.spec.md, clauses 6, 8, F1)."""
from __future__ import annotations

import pytest

from infra import app_secrets, server_mode
from infra.server_mode import REQUIRED, UnsafeServerConfiguration, refuse_unsafe_start


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "production")
    for index, name in enumerate(REQUIRED):
        monkeypatch.setenv(name, f"{index:02d}" + "f" * 62)
    return monkeypatch


def test_a_local_install_starts_with_any_secret(monkeypatch):
    monkeypatch.delenv("APP_DEPLOYMENT_MODE", raising=False)
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    refuse_unsafe_start()


def test_a_server_with_strong_secrets_starts(server):
    refuse_unsafe_start()


@pytest.mark.parametrize("name", list(REQUIRED))
@pytest.mark.parametrize("value, problem", [
    ("", "is missing"), ("   ", "is missing"), ("password", "is a published default"),
    ("change-me-to-a-random-32-byte-secret", "is a published default"),
    ("replace-with-a-strong-random-secret", "is a published default"),
    ("telemetry-local-dev-only", "is a published default"), ("q7Zk", "is shorter than"),
])
def test_an_unsafe_secret_stops_the_start_and_is_not_shown(server, name, value, problem):
    server.setenv(name, value)
    with pytest.raises(UnsafeServerConfiguration) as stopped:
        refuse_unsafe_start()
    message = str(stopped.value)
    assert f"{'MINIO_ROOT_PASSWORD' if name == 'AWS_SECRET_ACCESS_KEY' else name} {problem}" in message
    if value.strip() and value != "password":  # "password" is also part of setting names
        assert value not in message


def test_every_problem_is_named_at_once(server):
    server.setenv("NEO4J_PASSWORD", "password")
    server.delenv("APP_SECRETS_KEY")
    with pytest.raises(UnsafeServerConfiguration, match="APP_SECRETS_KEY is missing; NEO4J_PASSWORD is a published default"):
        refuse_unsafe_start()


def test_an_unknown_mode_stops_the_start(monkeypatch):
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "prod")
    assert server_mode.server_mode()
    with pytest.raises(UnsafeServerConfiguration, match="developer or production"):
        refuse_unsafe_start()


def test_the_api_checks_before_it_starts_anything(server, monkeypatch):
    """Clause 6: the check is the first thing the API's startup does."""
    from fastapi.testclient import TestClient
    import main

    started = []
    monkeypatch.setattr(main.module_host, "run_startup", lambda: started.append(True))
    server.setenv("NEO4J_PASSWORD", "password")
    with pytest.raises(UnsafeServerConfiguration), TestClient(main.app):
        pass
    assert not started


def test_a_server_never_uses_a_key_file(server, tmp_path):
    """Clause 8: a key file next to the data is neither read nor written."""
    (tmp_path / app_secrets.KEY_FILE).write_bytes(b"k" * 32)
    server.delenv("APP_SECRETS_KEY")
    assert app_secrets.app_key(tmp_path) is None
    server.setenv("APP_SECRETS_KEY", "a" * 64)
    assert app_secrets.app_key(tmp_path) not in (None, b"k" * 32)
