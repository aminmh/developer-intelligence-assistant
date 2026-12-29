"""A revision is usable once its source is stored; its embeddings follow in the background
(.archcore/knowledge-base/staged-indexing.spec.md)."""

from types import SimpleNamespace
from urllib.error import URLError

import pytest
from qdrant_client import QdrantClient

import index.embedding_stage as embedding_stage
import index.llamaindex_layer as layer
from index.embeddings import EmbeddingProviderError
from telemetry.registry import EMBEDDINGS, REFERENCES, SnapshotRegistry
from telemetry.snapshot import Snapshot
from telemetry.source import SourceService
from tests.test_git_source import MemoryStorage, archive

COMMITS = ["a" * 40, "b" * 40, "c" * 40]


def _chunks(count=20, changed=()):
    return [{"type": "function", "name": f"task{i}", "file": "app/tasks.py", "language": "python", "producer": "python-ast",
             "start_line": i * 3 + 1, "end_line": i * 3 + 2, "code": f"return {'new' if i in changed else 'old'}{i}"}
            for i in range(count)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A registry, an in-memory Qdrant and a counting embedding model; the graph store is replaced."""
    registry = SnapshotRegistry(tmp_path / "registry")
    qdrant = QdrantClient(":memory:")
    world = SimpleNamespace(registry=registry, qdrant=qdrant, embedded=[], requests=0, model=lambda texts: None, chunks=_chunks(),
                            former=None)

    def embed(texts, **_kwargs):
        world.requests += 1
        world.model(texts)
        world.embedded.extend(texts)
        return [[float(len(text)), 1.0, 0.5] for text in texts]

    monkeypatch.setattr("telemetry.registry.default_registry", lambda: registry)
    monkeypatch.setattr(layer, "embed_texts", embed)
    monkeypatch.setattr(layer, "embed_profile_key", lambda: "profile-a")
    monkeypatch.setattr(layer.settings, "embedding_provider", "ollama")
    monkeypatch.setattr(layer.settings, "reranker_enabled", False)
    monkeypatch.setattr(layer.CodePropertyGraph, "_get_qdrant", lambda self: qdrant)
    monkeypatch.setattr(layer.CodePropertyGraph, "_get_graph_store", lambda self: None)
    monkeypatch.setattr(layer.CodePropertyGraph, "_ingest_graph", lambda self, chunks, *_a, **_k: (len(chunks), 0))

    def indexer(_workspace, snapshot, force_reindex=False):
        return layer.CodePropertyGraph().ingest(world.chunks, snapshot.collection, snapshot=snapshot, embed_missing=False,
                                                former_references=world.former, force_reindex=force_reindex)

    # tests/test_reference_stage.py covers the stage before the embeddings.
    monkeypatch.setattr("index.reference_stage.find_references",
                        lambda registry, _storage, *revision: registry.end_stage(*revision, REFERENCES, "complete"))
    world.service = SourceService(registry, MemoryStorage(), indexer=indexer)

    def index(commit=COMMITS[0]):
        world.service.upload_git_snapshot("shop", commit, archive(commit))
        assert world.service.process_one()
        with registry._connect() as db:
            db.execute("UPDATE index_stages SET state='complete' WHERE stage=?", (REFERENCES,))
        return world.registry.get("shop", commit)

    world.index = index
    world.stage = lambda commit=COMMITS[0]: next(
        stage for stage in registry.index_stages()[registry.get("shop", commit)["revision_id"]] if stage["stage"] == EMBEDDINGS)
    world.points = lambda row: qdrant.scroll(row["collection_name"], limit=1000, with_vectors=True)[0]
    return world


def _finish(world):
    while world.service.process_stage():
        pass


def test_core_stores_every_chunk_with_keywords(world):
    points = world.points(world.index())
    assert len(points) == len(world.chunks)
    assert all(list(point.vector) == ["keywords"] and point.payload["code"] for point in points)


def test_core_calls_no_embedding_model(world):
    world.index()
    assert world.requests == 0


def test_core_marks_ready_and_queues_embeddings(world):
    assert world.index()["state"] == "ready"
    assert world.stage() == {"stage": EMBEDDINGS, "state": "pending", "done": 0, "total": 20, "error": None}


def test_a_revision_is_searchable_before_and_after_its_embeddings(world, monkeypatch):
    questions = []
    model = SimpleNamespace(get_query_embedding=lambda query: questions.append(query) or [10.0, 1.0, 0.5])
    monkeypatch.setattr(layer.CodePropertyGraph, "_get_embed_model", lambda self: model)
    collection = world.index()["collection_name"]
    search = lambda: layer.CodePropertyGraph().hybrid_retrieve("task7", collection)

    first = search()
    assert first["mode"] == "keyword_only" and first["failure_code"] is None and questions == []
    assert first["embedding_coverage"] == {"done": 0, "total": 20}
    assert first["results"][0]["payload"]["name"] == "task7"
    assert all(layer.PENDING_TEXT not in row["payload"] for row in first["results"])

    _finish(world)
    then = search()
    assert then["embedding_coverage"] is None and questions == ["task7"]
    assert "both" in {row["match"] for row in then["results"]}


def test_only_missing_embeddings_are_made(world):
    world.index()
    _finish(world)
    assert len(world.embedded) == 20
    world.embedded.clear()

    world.chunks = _chunks(changed={3, 4})
    row = world.index(COMMITS[1])
    assert world.stage(COMMITS[1])["done"] == 18, "unchanged chunks have their embedding when the revision becomes ready"
    _finish(world)

    assert len(world.embedded) == 2 and all("new" in text for text in world.embedded)
    points = world.points(row)
    assert len(points) == 20 and all(set(point.vector) == {"dense", "keywords"} for point in points)
    assert all(point.payload["embed_profile"] == "profile-a" and layer.PENDING_TEXT not in point.payload for point in points)
    assert world.stage(COMMITS[1])["state"] == "complete"


def test_an_older_revision_copies_what_a_newer_one_made(world):
    world.index()
    world.index(COMMITS[1])
    _finish(world)
    assert len(world.embedded) == 20, "the same chunks in two revisions are embedded once"
    assert world.stage()["state"] == world.stage(COMMITS[1])["state"] == "complete"


def test_queued_core_runs_before_background(world):
    world.index()
    world.service.upload_git_snapshot("shop", COMMITS[1], archive("next"))
    assert world.service.process_stage() is False
    assert world.requests == 0 and world.stage()["state"] == "pending"


def test_core_pauses_embeddings_and_a_paused_stage_continues(world):
    row = world.index()
    world.model = lambda _texts: world.service.upload_git_snapshot("shop", COMMITS[1], archive("next")) if world.requests == 1 else None
    assert world.service.process_stage()
    paused = world.stage()
    assert world.requests == 1 and paused["state"] == "pending" and 0 < paused["done"] < 20
    kept = [point.id for point in world.points(row) if "dense" in point.vector]
    assert len(kept) == paused["done"]

    assert world.service.process_one()   # the new commit
    _finish(world)
    assert len(world.embedded) == len(set(world.embedded)) == 20, "nothing is embedded twice"
    assert world.stage()["state"] == "complete"


def test_a_run_ends_when_its_time_is_up(world):
    world.index()
    embedding_stage.make_embeddings(world.registry, *world.registry.claim_stage()[:2], seconds=0)
    assert world.requests == 0 and world.stage()["state"] == "pending"


def test_progress_is_recorded(world):
    world.index()
    seen = []
    world.model = lambda _texts: seen.append((world.stage()["state"], world.stage()["done"]))
    _finish(world)
    assert seen[0] == ("running", 0) and [done for _state, done in seen] == sorted({done for _state, done in seen})
    assert world.registry.index_progress("shop", COMMITS[0])["stages"][1:] == [
        {"stage": EMBEDDINGS, "state": "complete", "done": 20, "total": 20, "error": None}]


def test_core_copies_an_embedding_made_from_the_former_text(world):
    """Before this contract the text named language-server references; an unchanged chunk is not embedded again for that."""
    world.chunks = [{**_chunks(1)[0], "fq_symbol_name": "task0"}]
    server = [{"scope": "task0", "to_fqn": "app\\Resolved", "to_member": "run", "origin": "lsp"}]
    snapshot = Snapshot("shop", COMMITS[0], "d" * 64)
    world.registry.register(snapshot)
    layer.CodePropertyGraph().ingest(world.chunks, snapshot.collection, snapshot=snapshot, symbol_references=server)
    world.registry.transition(snapshot, "ready")
    assert "Resolved" in world.embedded[0]

    world.former = server
    row = world.index(COMMITS[1])
    assert world.stage(COMMITS[1])["state"] == "complete" and world.requests == 1
    payload = world.points(row)[0].payload
    assert payload["referenced_symbols"] == [] and "former_references" not in payload
    assert payload["embed_hash"] == layer.embed_hash(layer.build_embeddable_text(world.chunks[0])), "the next revision needs no lookup"


def test_cancel_keeps_ready(world):
    row = world.index()
    world.model = lambda _texts: world.registry.cancel_index("shop", COMMITS[0]) if world.requests == 2 else None
    _finish(world)
    assert world.requests == 2, "the stage stops after the current request"
    assert world.registry.get("shop", COMMITS[0])["state"] == "ready"
    stage = world.stage()
    assert stage["state"] == "partial" and stage["error"] == "cancelled" and stage["done"] > 0
    assert len(world.points(row)) == 20
    assert world.registry.cancel_index("shop", COMMITS[0]) is False, "nothing is left to cancel"


def test_a_stopped_stage_is_continued_only_when_asked(world):
    world.chunks = _chunks(60)
    row = world.index()
    assert world.registry.continue_index("shop", COMMITS[0]) is False, "nothing was stopped"
    world.model = lambda _texts: world.registry.cancel_index("shop", COMMITS[0]) if world.requests == 2 else None
    _finish(world)
    done, requests, first = world.stage()["done"], world.requests, list(world.embedded)
    assert 0 < len(first) < 60
    assert world.service.process_stage() is False and world.requests == requests

    def revision_is(state):
        with world.registry._connect() as db:
            db.execute("UPDATE snapshots SET state=?", (state,))

    revision_is("deleting")
    assert world.registry.continue_index("shop", COMMITS[0]) is False, "a revision that is being removed stays stopped"
    revision_is("ready")
    assert world.registry.continue_index("shop", COMMITS[0]) is True
    assert (world.stage()["state"], world.stage()["done"], world.stage()["error"]) == ("pending", done, None)
    world.model, world.embedded = lambda _texts: None, []
    _finish(world)
    assert world.stage()["state"] == "complete"
    assert len(world.embedded) == 60 - len(first) and not set(world.embedded) & set(first), "nothing is embedded twice"
    assert all("dense" in point.vector for point in world.points(row))


def test_the_built_in_model_leaves_no_embeddings_for_later(world, monkeypatch):
    monkeypatch.setattr(layer.settings, "embedding_provider", "builtIn")
    monkeypatch.setattr("index.static_model.installed", lambda: True)
    assert world.index()["state"] == "ready"
    assert world.stage() == {"stage": EMBEDDINGS, "state": "complete", "done": 20, "total": 20, "error": None}

    # An image without the model: the revision is usable, and its stage says what is missing.
    monkeypatch.setattr("index.static_model.installed", lambda: False)
    world.chunks = _chunks(changed=range(20))
    world.index(COMMITS[1])
    assert world.stage(COMMITS[1])["state"] == "pending"


def test_provider_none_skips_embeddings(world, monkeypatch):
    monkeypatch.setattr(layer.settings, "embedding_provider", "none")
    row = world.index()
    stage = world.stage()
    assert (stage["state"], stage["error"], stage["done"], stage["total"]) == ("skipped", "no_embedding_model", 0, 20)
    assert row["state"] == "ready" and world.registry.unfinished_stages(row["revision_id"]) == []
    assert world.service.process_stage() is False and world.registry.continue_index("shop", COMMITS[0]) is False

    monkeypatch.setattr(layer.settings, "embedding_provider", "cohere")
    assert world.registry.continue_index("shop", COMMITS[0]) is False, "Cohere publishes a generation of its own"
    monkeypatch.setattr(layer.settings, "embedding_provider", "ollama")
    assert world.service.process_stage() is False, "choosing a model alone starts no hours of work"
    assert world.registry.continue_index("shop", COMMITS[0]) is True
    _finish(world)
    assert world.stage()["state"] == "complete" and len(world.embedded) == 20


def test_provider_none_ends_embeddings_that_were_under_way(world, monkeypatch):
    world.chunks = _chunks(60)
    world.index()
    world.model = lambda _texts: world.registry.cancel_index("shop", COMMITS[0]) if world.requests == 2 else None
    _finish(world)
    monkeypatch.setattr(layer.settings, "embedding_provider", "none")
    assert world.registry.continue_index("shop", COMMITS[0]) is True, "the user's stop can always be taken back"
    requests = world.requests
    _finish(world)
    assert (world.stage()["state"], world.stage()["error"]) == ("partial", "no_embedding_model")
    assert world.requests == requests


def test_continue_route_reports_what_it_did(world, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers.revisions import router

    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 40)
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: world.registry)
    app = FastAPI()
    app.include_router(router)
    client, headers = TestClient(app), {"x-internal-secret": "s" * 40, "x-user-id": "user-1"}
    url = f"/code-quality/projects/shop/revisions/{world.index()['revision_id']}/continue-index"
    assert client.post(url).status_code == 401
    assert client.post(url, headers=headers).status_code == 409
    world.registry.cancel_index("shop", COMMITS[0])
    assert client.post(url, headers=headers).json()["continued"] is True
    assert client.post(url.replace(url.split("/")[5], "rev_" + "0" * 32), headers=headers).status_code == 404


def test_core_failure_queues_nothing(world):
    world.chunks = []
    assert world.index()["state"] == "failed"
    assert world.registry.index_stages() == {} and world.service.process_stage() is False


def test_embedding_failure_keeps_stored(world):
    row = world.index()

    def model(_texts):
        if world.requests == 2:
            raise ConnectionError("model stopped")

    world.model = model
    assert world.service.process_stage()
    failed = world.stage()
    assert failed["state"] == "failed" and failed["error"] == "model stopped" and failed["done"] > 0
    assert sum("dense" in point.vector for point in world.points(row)) == failed["done"]
    assert world.registry.get("shop", COMMITS[0])["state"] == "ready"
    _finish(world)
    assert world.stage()["state"] == "complete"


def test_an_unreachable_model_is_named_as_the_reason(world):
    world.index()

    def model(_texts):
        raise URLError(ConnectionRefusedError(111, "Connection refused"))

    world.model = model
    assert world.service.process_stage()
    assert world.stage()["error"] == "the embedding model could not be reached: Connection refused"


def test_embeddings_of_two_models_are_never_mixed(world, monkeypatch):
    world.index()
    world.model = lambda _texts: world.registry.end_stage("shop", COMMITS[0], EMBEDDINGS, "pending")   # stop after one request
    world.service.process_stage()
    world.model = lambda _texts: None
    monkeypatch.setattr(layer, "embed_profile_key", lambda: "profile-b")
    requests = world.requests
    world.service.process_stage()
    assert world.requests == requests and "embedding model changed" in world.stage()["error"]


def test_a_model_switched_during_a_request_labels_nothing(world, monkeypatch):
    row = world.index()
    world.model = lambda _texts: monkeypatch.setattr(layer, "embed_profile_key", lambda: "profile-b")
    assert world.service.process_stage()
    assert world.requests == 1 and world.stage()["state"] == "pending"
    assert all(set(point.vector) == {"keywords"} and "embed_profile" not in point.payload for point in world.points(row))
    _finish(world)
    assert world.stage()["state"] == "complete"
    assert {point.payload["embed_profile"] for point in world.points(row)} == {"profile-b"}


def _refuses(world, refused, code=400):
    def model(texts):
        if any(refused(text) for text in texts):
            raise EmbeddingProviderError("openAICompatible", code)
    world.model = model


@pytest.mark.parametrize("count", [20, 1])
def test_a_refused_text_does_not_keep_the_others_from_their_embeddings(world, count):
    world.chunks = _chunks(count)
    row = world.index()
    _refuses(world, lambda text: "old0" in text)
    _finish(world)
    stage = world.stage()
    assert (stage["state"], stage["error"]) == ("partial", "refused_by_model")
    assert (stage["done"], stage["total"]) == (count - 1, count)
    points = world.points(row)
    without, = [point for point in points if "dense" not in point.vector]
    assert len(points) == count and without.payload["name"] == "task0" and without.payload["embed_refused"] == "HTTP 400"
    assert world.registry.embedding_coverage(row["collection_name"]) == {"done": count - 1, "total": count}
    requests = world.requests
    assert world.service.process_stage() is False and world.registry.continue_index("shop", COMMITS[0]) is False
    assert world.requests == requests, "the refused text is not sent again and again"
    found = layer.CodePropertyGraph().hybrid_retrieve("task0", row["collection_name"])["results"][0]["payload"]
    assert found["name"] == "task0" and not {"embed_text", "embed_refused"} & set(found)


def test_a_model_that_refuses_everything_blames_no_text(world):
    row = world.index()
    _refuses(world, lambda _text: True)
    assert world.service.process_stage()
    assert world.stage()["state"] == "failed" and "HTTP 400" in world.stage()["error"]
    assert all("embed_refused" not in point.payload for point in world.points(row))
    world.model = lambda _texts: None
    _finish(world)
    assert world.stage()["state"] == "complete"


def test_a_rate_limit_is_no_refusal(world):
    world.index()
    _refuses(world, lambda _text: True, code=429)
    assert world.service.process_stage()
    assert world.requests == 1 and world.stage()["state"] == "failed"


@pytest.mark.parametrize("state", ["pending", "running", "failed", "skipped"])
def test_a_published_cohere_generation_finishes_the_embeddings(world, state):
    from index.embedding_rebuild import activate_generation

    row, other = world.index(), world.index(COMMITS[1])
    with world.registry._connect() as db:
        db.execute("UPDATE index_stages SET state=?,error='no_embedding_model' WHERE stage=?", (state, EMBEDDINGS))
    activate_generation(row["collection_name"], row["collection_name"] + "_cohere_1")
    assert world.stage() == {"stage": EMBEDDINGS, "state": "complete", "done": 20, "total": 20, "error": None}
    assert world.registry.embedding_coverage(row["collection_name"]) is None
    assert world.registry.advance_stage("shop", COMMITS[0], EMBEDDINGS, done=1, total=20) == "stop"
    assert world.stage(COMMITS[1])["state"] == state and world.registry.embedding_coverage(other["collection_name"])


def test_restart_requeues_stage(world):
    world.index()
    assert world.registry.claim_stage() == ("shop", COMMITS[0], EMBEDDINGS)
    assert world.stage()["state"] == "running"   # and the process dies here
    assert world.registry.claim_job() is None    # the first thing the worker does after a restart
    assert world.stage()["state"] == "pending"


def test_a_rebuild_starts_the_stage_again(world):
    row = world.index()
    _finish(world)
    assert world.registry.queue_reindex("shop", COMMITS[0]) == "queued"
    assert world.service.process_one()
    assert world.stage()["done"] == 0 and len(world.points(row)) == 20
    _finish(world)
    assert world.stage()["state"] == "complete"


def test_a_revision_indexed_before_stages_counts_as_finished(world):
    world.index()
    with world.registry._connect() as db:
        db.execute("DELETE FROM index_stages")
    assert world.registry.unfinished_stages(world.registry.get("shop", COMMITS[0])["revision_id"]) == []
    assert world.registry.embedding_coverage(world.registry.get("shop", COMMITS[0])["collection_name"]) is None


def test_an_upload_becomes_ready_before_its_embeddings(world, monkeypatch, tmp_path):
    """The upload path stores chunks itself; it queues the same stage as the Git path."""
    from index.indexing_service import IndexingService

    monkeypatch.setattr("telemetry.source.default_registry", lambda: world.registry)
    service = IndexingService()
    monkeypatch.setattr(service, "_index_symbol_graph", lambda *_a, **_k: {})
    statuses = []
    monkeypatch.setattr(service, "write_status", lambda *args, **_k: statuses.append(args[1]))
    snapshot = Snapshot("shop", None, "f" * 64)
    world.registry.register(snapshot)
    service.index_chunks_background("d1", "shop.zip", world.chunks, snapshot.collection, snapshot=snapshot)

    row = world.registry.get("shop", snapshot.reference)
    assert row["state"] == "ready" and world.requests == 0 and "error" not in statuses
    assert world.stage(snapshot.reference)["state"] == "pending"
    _finish(world)
    assert world.stage(snapshot.reference)["state"] == "complete" and len(world.embedded) == 20
