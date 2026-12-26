"""Modules hear about stored, ready and deployed revisions through core hooks (index/revision_hooks.py)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from index import revision_hooks
from telemetry.registry import SnapshotRegistry
from telemetry.snapshot import Snapshot, resolve_registered_revision
from tests.test_git_source import MemoryStorage, archive

COMMIT = "a" * 40
INDEXED = {"chunk_count": 1, "ingested": 1, "graph_nodes": 1}


@pytest.fixture
def registry(monkeypatch, tmp_path):
    registry = SnapshotRegistry(tmp_path / "registry")
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: registry)
    monkeypatch.setattr("telemetry.source.default_registry", lambda: registry)
    return registry


@pytest.fixture
def hooks(monkeypatch):
    """No module registered; the test adds its own."""
    monkeypatch.setattr(revision_hooks, "_stored", {})
    monkeypatch.setattr(revision_hooks, "_ready", {})
    monkeypatch.setattr(revision_hooks, "_deployed", {})
    monkeypatch.setattr(revision_hooks, "_deployments_changed", {})


def _queued_job(registry, monkeypatch):
    from telemetry.source import SourceService

    service = SourceService(registry, MemoryStorage(), indexer=lambda *_a, **_k: dict(INDEXED))
    service.upload_git_snapshot("shop", COMMIT, archive())
    assert service.process_one()


def _browser_upload(registry, monkeypatch):
    from telemetry.source import index_uploaded_snapshot

    index_uploaded_snapshot(Snapshot("shop", COMMIT, "b" * 64), lambda: dict(INDEXED))


def _new_vector_generation(registry, monkeypatch):
    """The embedding-rebuild path of the indexing service, on a revision that is not ready yet."""
    from index.indexing_service import IndexingService

    registry.register(Snapshot("shop", COMMIT, "b" * 64))
    snapshot = resolve_registered_revision(Snapshot("shop", COMMIT, "b" * 64))
    service = IndexingService()
    statuses, activated = [], []
    monkeypatch.setattr(service, "write_status", lambda *args, **_kwargs: statuses.append(args[1]))
    monkeypatch.setattr(service, "_index_symbol_graph", lambda *_a, **_k: {})
    monkeypatch.setattr("index.llamaindex_layer.CodePropertyGraph",
                        lambda: SimpleNamespace(ingest=lambda *_a, **_k: dict(INDEXED)))
    monkeypatch.setattr("index.embedding_rebuild.activate_generation", lambda *args: activated.append(args))
    service.index_chunks_background("job", "shop.zip", [{"name": "x"}], snapshot.collection, snapshot=snapshot,
                                    vector_collection_name="generation_2")
    assert statuses[-1] == "done" and activated, "the new vectors go live even when a hook fails"


@pytest.mark.parametrize("index_revision", [_queued_job, _browser_upload, _new_vector_generation])
def test_ready_runs_contracts_then_gate_and_never_fails_indexing(registry, hooks, monkeypatch, index_revision):
    calls = []

    def contracts(project_id, source_ref):
        calls.append(("contracts", project_id, source_ref, registry.get(project_id, source_ref)["state"]))
        raise RuntimeError("contract store is down")

    revision_hooks.on_ready("api-contracts", contracts)
    revision_hooks.on_ready("release-gate", lambda *args: calls.append(("gate", *args)))

    index_revision(registry, monkeypatch)

    assert calls == [("contracts", "shop", COMMIT, "ready"), ("gate", "shop", COMMIT)]
    assert registry.get("shop", COMMIT)["state"] == "ready"


def test_a_stored_commit_is_announced_after_the_lock_and_never_fails_the_upload(registry, hooks):
    from telemetry.source import SourceService

    calls = []

    def contracts(project_id, source_ref):
        with registry.lock(project_id, source_ref, blocking=False):     # raises while the upload still holds it
            calls.append((project_id, source_ref, registry.get(project_id, source_ref)["state"]))
        raise RuntimeError("contract store is down")

    revision_hooks.on_stored("api-contracts", contracts)
    service = SourceService(registry, MemoryStorage(), indexer=lambda *_a, **_k: dict(INDEXED))
    assert service.upload_git_snapshot("shop", COMMIT, archive())["state"] == "queued"
    assert calls == [("shop", COMMIT, "queued")]

    service.upload("shop", "c" * 40, archive(b"<?php echo 'waits for its deployment';"))
    service.upload_working_tree("shop", archive(b"<?php echo 'not committed';"))
    assert len(calls) == 1, "only a commit whose indexing is queued is announced"
    while service.process_one():
        pass
    service.upload_git_snapshot("shop", COMMIT, archive())
    assert len(calls) == 1, "a ready revision was announced as ready"


def test_a_failed_index_announces_nothing(registry, hooks):
    from telemetry.source import index_uploaded_snapshot

    calls = []
    revision_hooks.on_ready("release-gate", lambda *args: calls.append(args))
    with pytest.raises(RuntimeError, match="Incomplete"):
        index_uploaded_snapshot(Snapshot("shop", COMMIT, "b" * 64), lambda: {**INDEXED, "ingested": 0})
    assert calls == []


def test_a_changed_deployment_report_is_announced_once_per_project(registry, hooks, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from telemetry import http

    host, calls = "f" * 64, []

    def broken(project_id):
        calls.append(("broken", project_id))
        raise RuntimeError("down")

    revision_hooks.on_deployed("broken", broken)
    revision_hooks.on_deployed("release-gate", lambda project_id: calls.append(("gate", project_id)))
    monkeypatch.setattr(http, "get_registry", lambda: registry)
    monkeypatch.setattr(http, "_host_identity", lambda _request: (host, {"projects": {"shop": ["production"]}}))
    app = FastAPI()
    app.include_router(http.host_router)
    path = next(route.path for route in http.host_router.routes if route.endpoint is http.report_deployments)
    containers = [{"container_id": digit * 64, "project_id": "shop", "environment": "production", "service": service,
                   "commit_sha": COMMIT, "image_id": "sha256:" + "e" * 64, "state": "running"}
                  for digit, service in (("c", "web"), ("d", "queue"))]
    client, body = TestClient(app), json.dumps({"containers": containers, "inventory": True})

    assert client.post(path, content=body).status_code == 200
    assert calls == [("broken", "shop"), ("gate", "shop")]
    assert client.post(path, content=body).status_code == 200  # the same inventory again changes nothing
    assert len(calls) == 2


def test_the_last_container_stopping_still_refreshes_runtime(registry, hooks, monkeypatch):
    """An empty inventory names no project, so only the hook without one can hear about it."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from telemetry import http

    calls = []
    revision_hooks.on_deployments_changed("runtime", lambda: calls.append("refresh"))
    revision_hooks.on_deployed("release-gate", lambda project_id: calls.append(project_id))
    monkeypatch.setattr(http, "get_registry", lambda: registry)
    monkeypatch.setattr(http, "_host_identity", lambda _request: ("f" * 64, {"projects": {"shop": ["production"]}}))
    app = FastAPI()
    app.include_router(http.host_router)
    running = {"container_id": "c" * 64, "project_id": "shop", "environment": "production", "service": "web",
               "commit_sha": COMMIT, "image_id": "sha256:" + "e" * 64, "state": "running"}
    client = TestClient(app)
    for containers, expected in (([running], ["refresh", "shop"]), ([running], []), ([], ["refresh"]), ([], [])):
        calls.clear()
        body = json.dumps({"containers": containers, "inventory": True})
        assert client.post("/telemetry/host/deployments", content=body).status_code == 200
        assert calls == expected


def test_the_app_registers_contracts_before_the_gate():
    import main  # noqa: F401 — wires the modules
    from api_contracts.service import contract_service
    from release.auto import record_deployed_quietly, start_checks_quietly
    from telemetry.events import publish_runtime_update

    assert revision_hooks._stored == {"api-contracts": contract_service.on_revision_stored}
    assert list(revision_hooks._ready) == ["api-contracts", "release-gate"]
    assert revision_hooks._ready["release-gate"] is start_checks_quietly
    assert revision_hooks._deployed == {"release-gate": record_deployed_quietly}
    assert revision_hooks._deployments_changed == {"runtime": publish_runtime_update}
