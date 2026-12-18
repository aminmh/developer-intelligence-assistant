from pathlib import Path

import pytest
import yaml

from telemetry import runtime_storage

BASE_CONFIG = Path(__file__).resolve().parents[3] / "telemetry-dev" / "collector-runtime.yaml"


def _generated_config(tmp_path, monkeypatch, mode: str) -> dict:
    if not BASE_CONFIG.is_file():
        pytest.skip("Collector base configuration is not available in this checkout")
    monkeypatch.setattr(runtime_storage, "_BASE_CONFIG", BASE_CONFIG)
    monkeypatch.setattr(runtime_storage, "_STATE_DIR", tmp_path)
    runtime_storage.write_collector_config({"mode": mode, "database": "telemetry"})
    return yaml.safe_load((tmp_path / "collector-runtime.yaml").read_text(encoding="utf-8"))


def test_local_collector_keeps_only_the_full_span_pipeline(tmp_path, monkeypatch):
    config = _generated_config(tmp_path, monkeypatch, "local")

    pipelines = config["service"]["pipelines"]
    assert list(pipelines) == ["traces/ingest", "traces/full"]
    assert pipelines["traces/full"]["receivers"] == ["forward/runtime"]
    assert pipelines["traces/full"]["exporters"] == ["clickhouse/full"]
    assert "tail_sampling/runtime" not in config["processors"]
    assert "p95policy/runtime" not in config["processors"]
    assert set(config["exporters"]) == {"clickhouse/full"}
    assert set(config["connectors"]) == {"forward/runtime"}
    # Privacy processing runs in the ingest pipeline, before anything is exported.
    assert {"filter/runtime_privacy", "transform/runtime_privacy"} <= set(pipelines["traces/ingest"]["processors"])


def test_remote_collector_keeps_sampled_traces_and_span_metrics(tmp_path, monkeypatch):
    config = _generated_config(tmp_path, monkeypatch, "remote")

    pipelines = config["service"]["pipelines"]
    assert {"traces/ingest", "traces/full", "traces/sampled", "metrics/runtime"} <= set(pipelines)
    assert "spanmetrics/runtime" in config["connectors"]
    # Privacy processing runs once and both trace pipelines receive its output.
    privacy = {"filter/runtime_privacy", "transform/runtime_privacy"}
    assert privacy <= set(pipelines["traces/ingest"]["processors"])
    for name in ("traces/full", "traces/sampled"):
        assert pipelines[name]["receivers"] == ["forward/runtime"]
        assert not privacy & set(pipelines[name]["processors"])


def test_disabled_collector_has_no_pipelines(tmp_path, monkeypatch):
    config = _generated_config(tmp_path, monkeypatch, "disabled")

    assert config["service"]["pipelines"] == {}


def test_switching_between_local_and_remote_restarts_the_collector(monkeypatch):
    saved = {"mode": "remote", "database": "telemetry", "host": "db.example.test", "ssh_port": 22,
             "ssh_user": "runtime", "host_fingerprint": "SHA256:abc"}
    restarts = []

    class Store:
        def set_runtime_setting(self, _key, _value):
            pass

    monkeypatch.setattr(runtime_storage, "get_storage_target", lambda _registry=None: dict(saved))
    monkeypatch.setattr(runtime_storage, "public_storage_target", lambda _registry=None: {})
    monkeypatch.setattr(runtime_storage, "_registry", lambda _registry=None: Store())
    monkeypatch.setattr(runtime_storage, "verify_local_clickhouse_connection", lambda: None)
    for name in ("write_router_target", "write_ssh_target", "write_collector_config"):
        monkeypatch.setattr(runtime_storage, name, lambda _target: None)
    monkeypatch.setattr(runtime_storage, "request_collector_restart", lambda: restarts.append(True) or True)

    result = runtime_storage.set_storage_mode("local")

    assert restarts == [True]
    assert result["collector_restart_requested"] is True


def test_local_storage_uses_configured_clickhouse_endpoint(monkeypatch):
    monkeypatch.setenv("TELEMETRY_CLICKHOUSE_USER", "telemetry")
    monkeypatch.setenv("TELEMETRY_CLICKHOUSE_PASSWORD", "local-test-password")
    monkeypatch.setenv("TELEMETRY_CLICKHOUSE_URL", "http://telemetry-clickhouse:8123/")
    monkeypatch.setattr(
        runtime_storage,
        "get_storage_target",
        lambda _registry=None: {"mode": "local", "database": "telemetry"},
    )

    connection = runtime_storage.clickhouse_connection(object())

    assert connection["mode"] == "local"
    assert connection["url"] == "http://telemetry-clickhouse:8123"


def test_remote_storage_uses_clickhouse_router(monkeypatch):
    monkeypatch.setenv("TELEMETRY_CLICKHOUSE_USER", "telemetry")
    monkeypatch.setenv("TELEMETRY_CLICKHOUSE_PASSWORD", "remote-test-password")
    monkeypatch.setenv("TELEMETRY_CLICKHOUSE_URL", "http://telemetry-clickhouse:8123")
    monkeypatch.setattr(
        runtime_storage,
        "get_storage_target",
        lambda _registry=None: {"mode": "remote", "database": "telemetry"},
    )

    connection = runtime_storage.clickhouse_connection(object())

    assert connection["mode"] == "remote"
    assert connection["url"] == "http://telemetry-clickhouse-router:8123"


def _startup(tmp_path, monkeypatch, restarts, *, relay_error=None):
    monkeypatch.setattr(runtime_storage, "_BASE_CONFIG", BASE_CONFIG)
    monkeypatch.setattr(runtime_storage, "_STATE_DIR", tmp_path)
    monkeypatch.setattr(runtime_storage, "_CONTROL_DIR", tmp_path / "control")
    monkeypatch.setattr(runtime_storage, "get_storage_target", lambda _registry=None: {"mode": "local", "database": "telemetry"})
    monkeypatch.setattr(runtime_storage, "write_router_target", lambda _target: None)
    monkeypatch.setattr(runtime_storage, "write_ssh_target", lambda _target: None)

    def restart():
        restarts.append(True)
        if relay_error:
            raise relay_error
        return True

    monkeypatch.setattr(runtime_storage, "request_collector_restart", restart)
    runtime_storage.initialize_runtime_storage()


def test_startup_restarts_a_collector_that_holds_an_older_config(tmp_path, monkeypatch):
    if not BASE_CONFIG.is_file():
        pytest.skip("Collector base configuration is not available in this checkout")
    restarts = []
    (tmp_path / "collector-runtime.yaml").write_text("service: {pipelines: {}}\n", encoding="utf-8")

    _startup(tmp_path, monkeypatch, restarts)

    assert restarts == [True]


def test_startup_does_not_restart_for_a_first_or_unchanged_config(tmp_path, monkeypatch):
    if not BASE_CONFIG.is_file():
        pytest.skip("Collector base configuration is not available in this checkout")
    restarts = []

    _startup(tmp_path, monkeypatch, restarts)  # no file yet: the Collector waits for it
    _startup(tmp_path, monkeypatch, restarts)  # same content

    assert restarts == []


def test_startup_survives_a_relay_that_is_not_ready(tmp_path, monkeypatch):
    if not BASE_CONFIG.is_file():
        pytest.skip("Collector base configuration is not available in this checkout")
    restarts = []
    (tmp_path / "collector-runtime.yaml").write_text("old: true\n", encoding="utf-8")

    _startup(tmp_path, monkeypatch, restarts, relay_error=ConnectionResetError())

    assert restarts == [True]
