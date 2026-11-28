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


# --- Phase 2: collection-scoped reads ---------------------------------------------------------

from types import SimpleNamespace as _NS


def _hybrid():
    from tests import test_hybrid_graph_legs as legs

    return legs


def test_neighbours_stay_inside_each_project_with_the_same_archive_and_class(monkeypatch):
    """Conformance: two projects upload ``Archive.zip`` with the same class."""
    from telemetry.snapshot import Snapshot

    legs = _hybrid()
    pizza = Snapshot("pizza", None, "a" * 64).collection
    burger = Snapshot("burger", None, "a" * 64).collection
    store = legs.FakeStore()
    qdrant = legs.FakeQdrant()
    for collection, callee in ((pizza, "pizza:Gateway::post"), (burger, "burger:Gateway::post")):
        qdrant.add_point(collection, legs._payload("Order::store@" + collection, name="store", class_fqn="App\\Order"))
        qdrant.add_point(collection, legs._payload(callee, name="post", class_fqn="App\\Gateway"))
        qdrant.set_hits(collection, [("Order::store@" + collection, 0.9)])
        store.add_calls_edge("Order::store@" + collection, callee, collection)
    # An edge written before edges carried a collection, whose far node is burger's.
    store.add_calls_edge("Order::store@" + pizza, "burger:Gateway::post", None, node_collection=burger)

    out, _ = legs._retrieve(monkeypatch, qdrant, store, query="checkout", collection_name=pizza)
    found = legs._by_node(out["results"])
    assert "pizza:Gateway::post" in found
    assert "burger:Gateway::post" not in found


def test_neighbours_without_a_collection_are_never_read():
    from index.llamaindex_layer import _NEIGHBOURS_CYPHER, CodePropertyGraph

    store = SimpleNamespace(structured_query=lambda *_a, **_k: pytest.fail("unscoped neighbour query"))
    assert CodePropertyGraph._traverse_neighbours(store, ["x"], "") == []
    assert "$collection = ''" not in _NEIGHBOURS_CYPHER
    assert "m:CodeSymbol {collection: $collection}" in _NEIGHBOURS_CYPHER


def test_neighbours_of_a_cohere_generation_use_the_revision_graph():
    from index.llamaindex_layer import graph_collection_of

    assert graph_collection_of("snapshot_abc_cohere_" + "f" * 32) == "snapshot_abc"
    assert graph_collection_of("snapshot_abc") == "snapshot_abc"


def test_broad_search_skips_revision_knowledge_and_a_pinned_one_needs_its_revision_ready(monkeypatch):
    legs = _hybrid()
    store = legs.FakeStore()
    qdrant = legs.FakeQdrant()
    qdrant.add_point("knowledge_snapshot_x", legs._payload("kn:1"))
    qdrant.add_point("chunk_code_old", legs._payload("code:1"))
    out, _ = legs._retrieve(monkeypatch, qdrant, store, query="q")
    assert out["searched_collections"] == ["chunk_code_old"]

    import index.llamaindex_layer as lli
    monkeypatch.setattr("telemetry.registry.default_registry",
                        lambda: _NS(is_ready_collection=lambda name: name != "snapshot_x"))
    with pytest.raises(ValueError, match="not ready"):
        lli.CodePropertyGraph().hybrid_retrieve(query="q", collection_name="knowledge_snapshot_x")


def test_knowledge_link_pairs_a_revision_with_its_knowledge_collection(monkeypatch):
    from index.llamaindex_layer import _counterpart_collection, knowledge_sibling

    assert knowledge_sibling("snapshot_abc") == "knowledge_snapshot_abc"
    assert knowledge_sibling("snapshot_abc_cohere_" + "f" * 32) == "knowledge_snapshot_abc"
    assert _counterpart_collection("knowledge_snapshot_abc") == "snapshot_abc"

    legs = _hybrid()
    store = legs.FakeStore()
    qdrant = legs.FakeQdrant()
    qdrant.add_point("snapshot_abc", legs._payload("code:S", code="a"))
    qdrant.add_point("knowledge_snapshot_abc", legs._payload("kn:mine"))
    qdrant.add_point("knowledge_snapshot_other", legs._payload("kn:theirs"))
    qdrant.set_hits("snapshot_abc", [("code:S", 0.9)])
    store.add_knowledge_edge("code:S", "kn:mine", collection="knowledge_snapshot_abc", code_collection="snapshot_abc")
    store.add_knowledge_edge("code:S", "kn:theirs", collection="knowledge_snapshot_other", code_collection="snapshot_other")
    out, _ = legs._retrieve(monkeypatch, qdrant, store, query="q", collection_name="snapshot_abc",
                            graph_legs=["has_knowledge"], join_sibling=False)
    found = legs._by_node(out["results"])
    assert "kn:mine" in found and "kn:theirs" not in found


def test_sym_leg_reads_only_the_revision_symbol_graph(monkeypatch):
    from index.llamaindex_layer import revision_sym_collection

    assert revision_sym_collection("snapshot_abc") == "sym_snapshot_abc"
    assert revision_sym_collection("knowledge_snapshot_abc") == "sym_snapshot_abc"
    assert revision_sym_collection("snapshot_abc_cohere_" + "f" * 32) == "sym_snapshot_abc"
    for legacy in ("chunk_code_Archive", "proj_knowledge_Archive", "sym_Archive", "", "snapshot_"):
        assert revision_sym_collection(legacy) == ""

    legs = _hybrid()
    probed = []
    import index.llamaindex_layer as lli

    for collection in ("chunk_code_Archive", "snapshot_abc"):
        store = legs.FakeStore()
        store.add_sym_node("class", "Invoice", "App\\Invoice", collection="sym_Archive")
        store.add_sym_node("class", "Invoice", "App\\Invoice", collection="sym_snapshot_abc")
        qdrant = legs.FakeQdrant()
        qdrant.add_point(collection, legs._payload("code:I", name="Invoice", class_fqn="App\\Invoice"))
        qdrant.set_hits(collection, [("code:I", 0.9)])
        monkeypatch.setattr(lli, "sym_collection_exists", lambda name: probed.append(name) or True)
        legs._retrieve(monkeypatch, qdrant, store, query="q", collection_name=collection, graph_legs=["sym"])
    assert probed == ["sym_snapshot_abc"]


def test_planner_plans_a_pinned_revision_with_its_knowledge_and_symbol_graph():
    from rag.context_plan import build_index_plan

    probed = []
    plan = build_index_plan(
        route="knowledge", collection="snapshot_abc",
        analysis_store_provider=lambda _f: [],
        qdrant_list_provider=lambda: ["snapshot_abc", "knowledge_snapshot_abc", "chunk_code_abc"],
        sym_provider=lambda name: probed.append(name) or True)
    assert plan["collections"] == ["knowledge_snapshot_abc", "snapshot_abc"]
    assert plan["has_sym"] is True and plan["sym_collection"] == "sym_snapshot_abc"
    assert probed == ["sym_snapshot_abc"]

    pinned_knowledge = build_index_plan(
        route="code_explain", collection="knowledge_snapshot_abc",
        analysis_store_provider=lambda _f: [], qdrant_list_provider=lambda: ["snapshot_abc"],
        sym_provider=lambda _name: False)
    assert pinned_knowledge["collections"] == ["knowledge_snapshot_abc", "snapshot_abc"]
    assert pinned_knowledge["has_sym"] is False


def test_planner_never_probes_a_filename_symbol_graph():
    from rag.context_plan import build_index_plan

    for kwargs in ({"filename": "Archive.zip"}, {"collection": "chunk_code_Archive"}):
        plan = build_index_plan(
            route="debug", analysis_store_provider=lambda _f: [],
            qdrant_list_provider=lambda: ["chunk_code_Archive"],
            sym_provider=lambda _name: pytest.fail("sym_<stem> probed"), **kwargs)
        assert plan["has_sym"] is False


def test_navigation_resolves_the_runs_revision_graph(monkeypatch, tmp_path):
    from agent_tools.navigation import _graph_collection
    from agent_tools.types import ToolContext
    from telemetry.snapshot import Snapshot

    registry = _registry(monkeypatch, tmp_path)
    old = Snapshot("pizza", None, "1" * 64)
    new = Snapshot("pizza", None, "2" * 64)
    for snapshot in (old, new):
        registry.register(snapshot)
        registry.transition(snapshot, "ready")
    new_revision = registry.get("pizza", new.reference)["revision_id"]
    projects = [
        {"collection": "sym_Archive", "project_id": None},
        {"collection": "sym_" + old.collection, "project_id": "pizza", "commit_sha": None},
        {"collection": "sym_" + new.collection, "project_id": "pizza", "commit_sha": None},
    ]
    context = ToolContext(workflow="chat", project_id="pizza", revision_id=new_revision, filename="Archive.zip")
    assert _graph_collection(context, projects) == "sym_" + new.collection
    assert _graph_collection(ToolContext(workflow="chat", filename="Archive.zip"), projects) is None
    assert _graph_collection(ToolContext(workflow="chat", project_id="pizza", revision_id=new_revision),
                             projects[:2]) is None


def test_stem_is_never_turned_into_an_inspection_collection():
    from inspection.http import _collection

    with pytest.raises(HTTPException) as error:
        _collection({"stem": "Archive"})
    assert error.value.status_code == 400
    assert _collection({"collection": "sym_snapshot_abc"}) == "sym_snapshot_abc"


@pytest.mark.parametrize("saved_collection, expected", [
    ("knowledge_snapshot_abc", "sym_snapshot_abc"),
    ("proj_knowledge_Archive", ""),
])
def test_behavior_usages_read_the_saved_revision_graph(monkeypatch, saved_collection, expected):
    import main
    import agent.domain_model as domain_model
    from analysis.analysis_store import analysis_store

    behavior = {"name": "store", "lookup_key": "App\\Order::store", "usage_available": True,
                "has_source_identity": True}
    monkeypatch.setattr(analysis_store, "get", lambda _id: {"filename": "Archive.zip",
                                                            "collection_name": saved_collection})
    monkeypatch.setattr(domain_model, "profile_for_saved_analysis", lambda row, _store: ({}, None))
    monkeypatch.setattr(domain_model, "build_domain_model", lambda *_a, **_k: {})
    monkeypatch.setattr(main, "_domain_behavior_lookup", lambda *_a: ({"name": "Order"}, behavior, None))
    read = []

    class Graph:
        def list_projects(self):
            return [{"collection": "sym_Archive"}, {"collection": "sym_snapshot_abc"}]

        def resolve_symbol(self, collection, _key):
            read.append(collection)
            return [{"fqn": "App\\Order::store"}]

        def find_references(self, collection, _key):
            read.append(collection)
            return []

    monkeypatch.setattr("inspection.service.inspection_service", lambda: Graph())
    out = main.get_domain_behavior_usages("a1", entity="Order", behavior="store", offset=0, limit=25)
    assert out["index"]["collection"] == expected
    assert out["index"]["available"] is bool(expected)
    assert set(read) == ({expected} if expected else set())
    if not expected:
        assert [w["code"] for w in out["warnings"]] == ["unavailable-index"]


# --- Phase 3: startup warning, profile cache, domain concepts --------------------------------


@pytest.fixture
def legacy_check(monkeypatch):
    from index import legacy_data

    monkeypatch.setattr(legacy_data, "_warned", False)
    return legacy_data


def test_legacy_warning_logged_once_naming_the_removal_path(legacy_check, caplog):
    names = ["snapshot_abc", "sym_snapshot_abc", "knowledge_snapshot_abc", "chunk_code_Archive", "proj_knowledge_Archive"]
    with caplog.at_level("WARNING", logger="index.legacy_data"):
        assert legacy_check.warn_if_legacy_data(lambda: names, lambda: True) is True
        assert legacy_check.warn_if_legacy_data(lambda: names, lambda: True) is False
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "chunk_code_Archive" in warnings[0] and "proj_knowledge_Archive" in warnings[0]
    assert "sym_snapshot_abc" not in warnings[0] and "knowledge_snapshot_abc" not in warnings[0]
    assert "snapshot_abc," not in warnings[0]
    assert "Data management" in warnings[0] and "/data-admin/deletions/plan" in warnings[0]


def test_legacy_warning_silent_without_legacy_data_or_reachable_stores(legacy_check, caplog):
    def down():
        raise RuntimeError("store down")

    with caplog.at_level("WARNING", logger="index.legacy_data"):
        assert legacy_check.warn_if_legacy_data(lambda: ["snapshot_abc", "sym_snapshot_abc"], lambda: False) is False
        assert legacy_check.warn_if_legacy_data(down, down) is False
    assert not [r for r in caplog.records if r.levelname == "WARNING"]
    assert legacy_check.is_legacy_name("sym_Archive") and not legacy_check.is_legacy_name("sym_snapshot_abc")


def test_legacy_warning_graph_query_ignores_revision_graphs():
    from index.legacy_data import _LEGACY_GRAPH_CYPHER

    assert "NOT n.collection STARTS WITH 'sym_snapshot_'" in _LEGACY_GRAPH_CYPHER
    assert "LIMIT 1" in _LEGACY_GRAPH_CYPHER


def test_profile_cache_is_keyed_by_revision_not_archive_name():
    from pipelines.orchestrator import JobContext, _profile_cache_key
    from projects import knowledge_cache
    from telemetry.snapshot import Snapshot

    knowledge_cache.clear()
    pizza = {"project_id": "pizza", "commit_sha": None, "source_archive_sha256": "a" * 64}
    burger = {"project_id": "burger", "commit_sha": None, "source_archive_sha256": "a" * 64}
    key_a = _profile_cache_key(JobContext("a", "chat", "Archive.zip", "q", {}, snapshot_identity=pizza))
    key_b = _profile_cache_key(JobContext("b", "chat", "Archive.zip", "q", {}, snapshot_identity=burger))
    assert key_a == Snapshot("pizza", None, "a" * 64).collection and key_a != key_b
    assert _profile_cache_key(JobContext("c", "chat", "Archive.zip", "q", {})) is None

    knowledge_cache.put(key_a, {"framework": "laravel"})
    knowledge_cache.put("Archive.zip", {"framework": "symfony"})
    knowledge_cache.put(None, {"framework": "symfony"})
    assert knowledge_cache.size() == 1
    assert knowledge_cache.get_for_collection(key_b) is None
    assert knowledge_cache.get_for_collection("chunk_code_Archive") is None
    for pinned in (key_a, "knowledge_" + key_a, "sym_" + key_a, key_a + "_cohere_" + "f" * 32):
        assert knowledge_cache.get_for_collection(pinned) == {"framework": "laravel"}
    knowledge_cache.clear()


def test_domain_concepts_index_reads_the_revision_source_under_its_project(monkeypatch, tmp_path):
    from analysis import analysis_service

    registry = _registry(monkeypatch, tmp_path)
    identity = _identity(registry, "pizza")
    snapshot = analysis_service.bundle_snapshot({"snapshot_identity": identity})
    contexts = []

    def revision_root(context):
        contexts.append(context)
        (tmp_path / "src" / "app").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(path=tmp_path / "src")

    monkeypatch.setattr("agent_tools.source._revision_root", revision_root)
    assert analysis_service._revision_source(snapshot) == str(tmp_path / "src")
    assert (contexts[0].project_id, contexts[0].revision_id) == ("pizza", snapshot.revision_id)

    from agent_tools.types import ToolCallRejected

    def rejected(_context):
        raise ToolCallRejected("no_source", "not ready")

    monkeypatch.setattr("agent_tools.source._revision_root", rejected)
    assert analysis_service._revision_source(snapshot) is None


def test_domain_concepts_read_by_the_pinned_or_saved_revision(monkeypatch, tmp_path):
    import main

    registry = _registry(monkeypatch, tmp_path)
    from telemetry.snapshot import Snapshot

    pizza = Snapshot("pizza", None, hashlib.sha256(b"same archive bytes").hexdigest())
    _identity(registry, "pizza")
    _identity(registry, "burger")
    burger = Snapshot("burger", None, pizza.source_archive_sha256)
    unready = Snapshot("soup", None, "c" * 64)
    registry.register(unready)

    assert main._domain_project_id({"collection": pizza.collection}) == "pizza"
    assert main._domain_project_id({"collection": "knowledge_" + burger.collection}) == "burger"
    assert main._domain_project_id({"collection": unready.collection}) is None
    for body in ({"filename": "Archive.zip"}, {"collection": "chunk_code_Archive"},
                 {"collection": "proj_knowledge_Archive"}, {}):
        assert main._domain_project_id(body) is None
    assert main._saved_analysis_project_id({"filename": "Archive.zip",
                                            "collection_name": "knowledge_" + pizza.collection}) == "pizza"
    assert main._saved_analysis_project_id({"filename": "Archive.zip",
                                            "collection_name": "proj_knowledge_Archive"}) is None
