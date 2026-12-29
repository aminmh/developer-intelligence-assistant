"""An install without an embedding model: code is found by keywords, and nothing asks for an embedding
(.archcore/knowledge-base/code-search-with-keywords-and-embeddings.spec.md clauses 18 and 19)."""
from types import SimpleNamespace
import urllib.request

from fastapi import HTTPException
import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from code_quality import rule_code, rule_search
from index import embeddings, llamaindex_layer as layer
from infra import settings_store as store_module
from infra.settings import settings
from inspection.revisions import RevisionUnavailable
from rag import router
from rag.context_plan import PROJECT_ROUTES

CHUNKS = [{"type": "method", "class": "Order", "class_fqn": "App\\Order", "name": "refundTotal", "file": "app/Order.php",
           "start_line": 3, "end_line": 9, "code": "return $this->total - $this->fee;"},
          {"type": "method", "class": "Mailer", "class_fqn": "App\\Mailer", "name": "send", "file": "app/Mailer.php",
           "start_line": 3, "end_line": 9, "code": "mail($to, $subject);"}]


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    def refuse(request, *_args, **_kwargs):
        raise AssertionError(f"A request was sent: {getattr(request, 'full_url', request)}")

    monkeypatch.setattr(settings, "embedding_provider", "none")
    monkeypatch.setattr(settings, "reranker_enabled", False)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


@pytest.fixture
def graph(monkeypatch):
    qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(layer.CodePropertyGraph, "_get_qdrant", lambda self: qdrant)
    monkeypatch.setattr(layer.CodePropertyGraph, "_get_graph_store", lambda self: None)
    return SimpleNamespace(qdrant=qdrant, cpg=layer.CodePropertyGraph())


def test_no_caller_reaches_a_model():
    with pytest.raises(embeddings.NoEmbeddingModel, match="Choose an embedding provider in Settings"):
        embeddings.embed_texts(["text"])
    for model in (embeddings.get_llamaindex_embed_model().get_query_embedding,
                  embeddings.get_langchain_embeddings().embed_query):
        with pytest.raises(embeddings.NoEmbeddingModel):
            model("text")
    assert embeddings.embedding_profile() == {"provider": "none", "model": None}


def test_chunks_are_stored_and_found_by_keywords(graph):
    # Saved knowledge and uploads without a revision ask for embeddings at once; without a model they get keywords.
    assert graph.cpg._ingest_vectors(CHUNKS, "project") == (2, 0)
    assert all(set(point.vector) == {layer.KEYWORD_VECTOR}
               for point in graph.qdrant.scroll("project", with_vectors=True)[0])
    found = graph.cpg.hybrid_retrieve("where is the refund total made", "project")
    assert found["results"][0]["payload"]["name"] == "refundTotal"
    assert found["mode"] == "keyword_only" and not found.get("failure_code")


def test_stored_embeddings_are_not_searched(graph, monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "ollama")
    monkeypatch.setattr(layer, "embed_texts", lambda texts, **_kwargs: [[1.0, 0.0] for _ in texts])
    graph.cpg._ingest_vectors(CHUNKS, "project")
    monkeypatch.setattr(settings, "embedding_provider", "none")
    found = graph.cpg.hybrid_retrieve("refund total", "project")
    assert found["mode"] == "keyword_only" and not found.get("failure_code")


def test_a_revision_from_before_keyword_search_says_what_is_missing(graph):
    graph.qdrant.create_collection("old", vectors_config=VectorParams(size=2, distance=Distance.COSINE))
    graph.qdrant.upsert("old", points=[PointStruct(id=1, vector=[1.0, 0.0], payload={"name": "refundTotal"})])
    found = graph.cpg.hybrid_retrieve("refund total", "old")
    assert found["failure_code"] == "embedding_unavailable" and "No embedding model is set" in found["failure_detail"]


@pytest.mark.parametrize("question, route", [
    ("how are refunds made", "knowledge"),
    ("بازپرداخت چطور حساب می‌شود؟", "knowledge"),
    ("where is the refund total calculated", "search"),
    ("explain OrderService", "code_explain"),
    ("Thank you!", "chat"),
    ("How are you?", "chat"),
])
def test_questions_get_a_route_that_reads_the_project(monkeypatch, question, route):
    monkeypatch.setattr(router, "_llm_select_route", lambda *_args: pytest.fail("asked the local model for a route"))
    found = router.classify(question)
    assert (found["route"], found["needs_clarification"]) == (route, False)
    assert route == "chat" or route in PROJECT_ROUTES, "the chat route never searches the selected project"


def test_rules_use_keywords_and_vectors_are_made_again_later(monkeypatch):
    qdrant = QdrantClient(":memory:")
    documents = {doc_id: {"doc_id": doc_id, "title": title, "text": text, "url_id": doc_id, "url": "", "revision": 1,
                          "synced_at": "2026-12-29"}
                 for doc_id, title, text in (("a", "Refunds", "A refund leaves out the fee"), ("b", "Mail", "Send one mail"))}
    index = SimpleNamespace(documents=lambda _project, **_kwargs: list(documents.values()),
                            document=lambda _project, doc_id: documents.get(doc_id), allow_remote=lambda _project: True)
    embed = lambda texts, **_kwargs: [[1.0, 0.0] for _ in texts]  # noqa: E731
    name = rule_search.rule_collection_name("shop")

    monkeypatch.setattr(settings, "embedding_provider", "ollama")
    assert rule_search.refresh_rule_vectors("shop", index=index, client=qdrant, embed=embed)["chunks"] == 2
    monkeypatch.setattr(settings, "embedding_provider", "none")
    assert rule_search.refresh_rule_vectors("shop", ["a"], index=index, client=qdrant)["status"] == "keyword_only"
    assert not qdrant.collection_exists(name), "vectors that no sync updates would answer with old text"
    assert rule_search.search_rules("shop", "refund fee", index=index, client=qdrant)[0]["match"] == "keyword"

    monkeypatch.setattr(settings, "embedding_provider", "ollama")
    rule_search.refresh_rule_vectors("shop", ["a"], index=index, client=qdrant, embed=embed)
    assert qdrant.count(name).count == 2, "the unchanged document is embedded again too"


def test_link_suggestions_say_that_they_need_a_model():
    with pytest.raises(RevisionUnavailable, match="needs an embedding model"):
        rule_code.suggest_links("shop", SimpleNamespace())


def test_runtime_errors_are_counted_but_not_embedded():
    from telemetry.sentry.store import write_exception_vectors
    assert write_exception_vectors("shop", [{"issue_id": "1"}], {}, qdrant=SimpleNamespace()) == 0


def test_none_can_be_chosen_in_settings_or_by_the_install(monkeypatch):
    import main

    assert main._coerce_setting("embeddingProvider", "none") == "none"
    with pytest.raises(HTTPException) as error:
        main._coerce_setting("embeddingProvider", "other")
    assert error.value.status_code == 400 and "none" in error.value.detail

    saved = {}
    fresh = SimpleNamespace(get=lambda key: saved.get(key))
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")
    assert store_module.build_config(fresh)["embeddingProvider"] == "none"
    saved["embeddingProvider"] = "cohere"
    assert store_module.build_config(fresh)["embeddingProvider"] == "cohere", "Settings wins over the install's default"
    monkeypatch.setenv("EMBEDDING_PROVIDER", "nonsense")
    assert store_module.default_embedding_provider() == "ollama"
