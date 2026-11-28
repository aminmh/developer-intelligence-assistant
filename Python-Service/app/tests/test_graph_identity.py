"""Project-scoped graph and vector identity.

Contract: .archcore/knowledge-base/project-scoped-graph-identity.spec.md
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException


class _LegacyStorage:
    """An upload store holding one archive uploaded before project ids were required."""

    def find_rag_file(self, filename, session_id=None):
        return {"path": f"rag-uploads/{session_id}/{filename}", "name": filename}

    def get_rag_file_bytes(self, filename, session_id=None):  # pragma: no cover - must not be reached
        raise AssertionError("a legacy upload must be refused before its bytes are read")


@pytest.fixture
def legacy_storage(monkeypatch):
    storage = _LegacyStorage()
    monkeypatch.setattr("index.storage.storage", storage)
    return storage


def test_legacy_upload_cannot_be_orchestrated(legacy_storage, monkeypatch):
    import main

    started = []
    monkeypatch.setattr(main.orchestrator, "start_job", lambda *a, **k: started.append(a))
    with pytest.raises(HTTPException) as error:
        main.start_orchestration({"filename": "Archive.zip", "prompt": "explain", "upload_session_id": "s1"})
    assert error.value.status_code == 409
    assert "project ID" in error.value.detail
    with pytest.raises(HTTPException) as error:
        main.start_orchestration({"filename": "Archive.zip", "prompt": "explain"})
    assert error.value.status_code == 409
    assert started == []


def test_legacy_upload_cannot_be_parsed(legacy_storage):
    import main

    with pytest.raises(HTTPException) as error:
        main.rag_parse_code({"filename": "Archive.zip", "upload_session_id": "s1"})
    assert error.value.status_code == 409
    assert "project ID" in error.value.detail


# --- result bundles and saved analyses ------------------------------------------------------

import hashlib


def _registry(monkeypatch, tmp_path):
    from telemetry.registry import SnapshotRegistry

    registry = SnapshotRegistry(tmp_path / "registry")
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: registry)
    return registry


def _identity(registry, project, data=b"same archive bytes", ready=True):
    from telemetry.snapshot import Snapshot

    checksum = hashlib.sha256(data).hexdigest()
    snapshot = Snapshot(project, None, checksum)
    registry.register(snapshot)
    if ready:
        registry.transition(snapshot, "ready")
    return {"project_id": project, "commit_sha": None, "source_ref": snapshot.reference,
            "source_archive_sha256": checksum}


class _Store:
    def __init__(self):
        self.rows = {}

    def get_by_job(self, job_id):
        return next((row for row in self.rows.values() if row["job_id"] == job_id), None)

    def save(self, **values):
        self.rows[values["session_id"]] = {"id": values["session_id"], **values}

    def get(self, session_id):
        return self.rows.get(session_id)


class _Graph:
    calls: list = []

    def ingest(self, chunks, collection, **_kwargs):
        _Graph.calls.append((collection, [dict(chunk) for chunk in chunks]))
        return {"ingested": len(chunks), "chunk_count": len(chunks)}


@pytest.fixture
def saving(monkeypatch, tmp_path):
    from analysis import analysis_service

    _Graph.calls = []
    monkeypatch.setattr("index.llamaindex_layer.CodePropertyGraph", _Graph)
    links = []
    monkeypatch.setattr(analysis_service, "link_knowledge_to_graph",
                        lambda chunks, collection: links.append(collection) or {"linked": 0})
    monkeypatch.setattr(analysis_service, "analysis_store", _Store())
    return analysis_service, _registry(monkeypatch, tmp_path), links


PROFILE = {
    "framework": "laravel", "language": "php", "summary": "demo",
    "routes": [{"method": "POST", "uri": "/checkout", "action": "OrderController@store", "file": "web.php"}],
    "models": [{"name": "Order", "file": "app/Models/Order.php"}],
}


def test_bundle_identity_is_written_with_the_run(monkeypatch, tmp_path):
    from analysis.analysis_service import load_bundle
    from pipelines.orchestrator import JobContext, orchestrator

    monkeypatch.setenv("ANALYSES_DIR", str(tmp_path))
    identity = {"project_id": "pizza", "commit_sha": None, "source_ref": "upload_" + "a" * 64,
                "source_archive_sha256": "a" * 64}
    orchestrator._jobs["job-identity"] = {"status": "done", "snapshot_identity": identity}
    try:
        ctx = JobContext("job-identity", "chat", "Archive.zip", "explain", {}, snapshot_identity=identity)
        orchestrator._persist_result_bundle(ctx, None, None)
    finally:
        orchestrator._jobs.pop("job-identity", None)
    assert load_bundle("job-identity")["snapshot_identity"] == identity


def test_knowledge_scoped_to_each_project_revision_even_with_the_same_file_name(saving, monkeypatch):
    analysis_service, registry, links = saving
    bundles = {
        "job-a": {"filename": "Archive.zip", "project_profile": PROFILE, "snapshot_identity": _identity(registry, "pizza")},
        "job-b": {"filename": "Archive.zip", "project_profile": PROFILE, "snapshot_identity": _identity(registry, "burger")},
    }
    monkeypatch.setattr(analysis_service, "load_bundle", bundles.get)

    rows = [analysis_service.persist_analysis(job) for job in ("job-a", "job-b")]

    (col_a, chunks_a), (col_b, chunks_b) = _Graph.calls
    assert col_a != col_b
    assert all(c.startswith("knowledge_snapshot_") for c in (col_a, col_b))
    assert [row["collection_name"] for row in rows] == [col_a, col_b]
    assert links == [col_a, col_b]
    ids_a = {chunk["storage_id"] for chunk in chunks_a}
    ids_b = {chunk["storage_id"] for chunk in chunks_b}
    assert ids_a and ids_b and not ids_a & ids_b
    assert {chunk["project_id"] for chunk in chunks_a} == {"pizza"}
    assert {chunk["project_id"] for chunk in chunks_b} == {"burger"}
    assert all(chunk.get("revision_id", "").startswith("rev_") for chunk in chunks_a + chunks_b)


def test_structure_save_uses_the_revision_knowledge_collection(saving, monkeypatch):
    analysis_service, registry, _ = saving
    identity = _identity(registry, "pizza")
    monkeypatch.setattr(analysis_service, "load_bundle", lambda _job: {
        "filename": "Archive.zip", "structure_profile": PROFILE, "snapshot_identity": identity})
    row = analysis_service.persist_structure("job-s")
    assert row["collection_name"].startswith("knowledge_snapshot_")
    if _Graph.calls:
        assert all(chunk["project_id"] == "pizza" for chunk in _Graph.calls[0][1])


def test_legacy_bundle_save_is_refused(saving, monkeypatch):
    import main

    analysis_service, _, _ = saving
    monkeypatch.setattr(analysis_service, "load_bundle", lambda _job: {"filename": "Archive.zip", "project_profile": PROFILE})
    for persist in (analysis_service.persist_analysis, analysis_service.persist_structure, analysis_service.persist_code_index):
        with pytest.raises(analysis_service.LegacyBundleError):
            persist("job-legacy")
    with pytest.raises(HTTPException) as error:
        main.save_analysis({"job_id": "job-legacy"})
    assert error.value.status_code == 409
    assert _Graph.calls == []


def test_code_index_save_references_the_ready_revision_without_ingesting(saving, monkeypatch):
    from telemetry.snapshot import Snapshot

    analysis_service, registry, _ = saving
    identity = _identity(registry, "pizza")
    monkeypatch.setattr(analysis_service, "load_bundle", lambda _job: {"filename": "Archive.zip", "snapshot_identity": identity})
    row = analysis_service.persist_code_index("job-c")
    assert row["collection_name"] == Snapshot("pizza", None, identity["source_archive_sha256"]).collection
    assert row["counts"]["reused_revision_index"] is True
    assert "error" not in row["counts"]
    assert _Graph.calls == []


def test_code_index_save_of_an_unready_revision_is_not_saved_as_complete(saving, monkeypatch):
    analysis_service, registry, _ = saving
    identity = _identity(registry, "pizza", ready=False)
    monkeypatch.setattr(analysis_service, "load_bundle", lambda _job: {"filename": "Archive.zip", "snapshot_identity": identity})
    row = analysis_service.persist_code_index("job-u")
    assert "unavailable" in row["summary"]
    assert row["counts"]["error"]
    assert _Graph.calls == []


# --- ownership and removal of a revision's knowledge ------------------------------------------


def test_knowledge_ownership_removed_with_its_revision(monkeypatch, tmp_path):
    from types import SimpleNamespace as NS

    from code_quality import revision_deletion
    from telemetry.snapshot import Snapshot

    registry = _registry(monkeypatch, tmp_path)
    monkeypatch.setattr(revision_deletion, "default_registry", lambda: registry)
    identity = _identity(registry, "shop")
    snapshot = Snapshot("shop", None, identity["source_archive_sha256"])
    revision_id = registry.get("shop", snapshot.reference)["revision_id"]
    other = Snapshot("burger", None, identity["source_archive_sha256"])
    names = [snapshot.collection, "knowledge_" + snapshot.collection,
             "knowledge_" + snapshot.collection + "_cohere_" + "f" * 32, "knowledge_" + other.collection, "runtime_exceptions"]
    dropped, filtered, graph = [], [], []

    class Qdrant:
        def get_collections(self):
            return NS(collections=[NS(name=n) for n in names])

        def delete_collection(self, name):
            dropped.append(name)

        def delete(self, collection_name, **_kwargs):
            filtered.append(collection_name)

    class Graph:
        def _get_qdrant(self):
            return Qdrant()

        def _get_graph_store(self):
            return object()

    monkeypatch.setattr("index.llamaindex_layer.CodePropertyGraph", Graph)
    monkeypatch.setattr(revision_deletion, "_delete_graph_in_batches",
                        lambda _store, collections, *_args: graph.extend(collections))
    monkeypatch.setattr(revision_deletion, "_remove_runtime", lambda *_args: None)
    monkeypatch.setattr(revision_deletion, "_remove_archive_caches", lambda *_args: None)
    client = NS(list_objects=lambda *a, **k: [])
    monkeypatch.setattr("index.storage.storage", NS(_get_client=lambda: client, tus_bucket="b",
                                                    delete_snapshot_archive=lambda _key: None))

    class Reports:
        def _connect(self):
            import sqlite3
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE assessment_reports (project_id, revision_id)")
            return db

    monkeypatch.setattr("code_quality.service.ReportStore", Reports)

    assert revision_deletion.remove_revision("shop", revision_id) is True
    assert set(dropped) == {snapshot.collection, "knowledge_" + snapshot.collection,
                            "knowledge_" + snapshot.collection + "_cohere_" + "f" * 32}
    assert "knowledge_" + other.collection not in dropped
    assert "knowledge_" + snapshot.collection in graph
