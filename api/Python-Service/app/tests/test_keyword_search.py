"""Keyword search beside embeddings (@.archcore/knowledge-base/code-search-with-keywords-and-embeddings.spec.md)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

import index.llamaindex_layer as layer
from index import keywords


def _ids(text):
    return set(keywords.query_vector(text)[0])


# --- tokenizer ---------------------------------------------------------------------------------------


def test_identifiers_are_split_and_kept():
    assert list(keywords.tokenize("getHTTPUser_byId2")) == ["gethttpuser_byid2", "get", "http", "user", "by", "id", "2"]
    assert list(keywords.tokenize("$order->total")) == ["order", "total"]
    assert _ids("reusable vectors") <= _ids("def _reusable_vectors(self):")


def test_word_endings_of_one_word_match():
    for words in ("index indexes indexed indexing", "cache caches cached caching", "query queries", "class classes",
                  "file files", "role roles", "rule rules", "type types", "name names", "page pages", "code codes coding",
                  "save saves saved saving", "date dates", "job jobs", "key keys", "status statuses", "phase phases",
                  "setting settings", "string strings", "cookie cookies", "copy copies copied copying"):
        assert len(_ids(words)) == 1, words


def test_a_plural_in_a_question_finds_the_singular_in_code():
    for question, code in (("delete old files", "unlink($file);"), ("validation rules", "$rule->check();"),
                           ("which pages", "$page->render();")):
        assert _ids(question) & set(keywords.keyword_vector({"code": code})[0]), question


def test_words_of_every_script_are_kept():
    assert list(keywords.tokenize("پرداخت سفارش")) == ["پرداخت", "سفارش"]
    assert list(keywords.tokenize("हिन्दी Größe")) == ["हिन्दी", "grösse"]
    assert keywords.query_vector("?! -> {}") == ([], [])


def test_keyword_vector_covers_full_code():
    chunk = {"file_path": "src/Billing/InvoiceMailer.php", "class_fqn": "App\\Billing\\InvoiceMailer", "name": "send",
             "docblock": "/** Reminds customers. */", "parameters": [{"type": "Customer", "name": "recipient"}],
             "code": "x();\n" * 2000 + "lastCallInTheMethod();"}
    ids, weights = keywords.keyword_vector(chunk)
    assert _ids("billing invoice mailer send remind customer recipient lastCallInTheMethod") <= set(ids)
    assert ids == sorted(set(ids)) and len(ids) == len(weights) and min(weights) > 0


def test_keyword_vector_weights_follow_bm25():
    def weight(text):
        ids, weights = keywords.keyword_vector({"code": text})
        return dict(zip(ids, weights))[next(iter(_ids("order")))]

    assert weight("order order") > weight("order other")          # more often counts more,
    assert weight("order " * 50) < 2 * weight("order " * 5)       # but ever less,
    assert weight("order") > weight("order " + "other " * 300)    # and less in a long chunk


def test_a_name_counts_more_than_a_mention():
    word, = _ids("refund")
    named, mentioned = ({"file": "src/A.php", "name": name, "code": "refund(); pay();"} for name in ("refund", "run"))
    weight = [dict(zip(*keywords.keyword_vector(chunk)))[word] for chunk in (named, mentioned)]
    assert weight[0] > weight[1]


def test_filler_words_of_a_question_are_left_out():
    assert _ids("Where do we handle the refund?") == _ids("handle refund")
    assert _ids("where") != set()


# --- stored vectors and search -----------------------------------------------------------------------

CHUNKS = [
    {"class": "Orders", "class_fqn": "App\\Orders", "name": "store", "file": "app/Orders.php", "type": "method",
     "code": "function store() { $this->repository->persist($order); }"},
    {"class": "Orders", "class_fqn": "App\\Orders", "name": "cancel", "file": "app/Orders.php", "type": "method",
     "code": "function cancel() { $this->refundCustomer(); }"},
    {"class": "Mailer", "class_fqn": "App\\Mailer", "name": "send", "file": "app/Mailer.php", "type": "method",
     "code": "function send() { return $this->transport->deliver(); }"},
]
# What the fake embedding model finds alike: the question and the mailer.
MEANINGS = {"deliver": [1.0, 0.0, 0.0], "refund": [0.0, 1.0, 0.0], "persist": [0.0, 0.0, 1.0]}


@pytest.fixture
def search(monkeypatch):
    """An in-memory Qdrant, and a model that answers every question with the mailer's embedding."""
    qdrant = QdrantClient(":memory:")
    graph = layer.CodePropertyGraph()
    model = SimpleNamespace(get_query_embedding=lambda _query: [1.0, 0.1, 0.0])
    monkeypatch.setattr(graph, "_get_qdrant", lambda: qdrant)
    monkeypatch.setattr(graph, "_get_graph_store", lambda: None)
    monkeypatch.setattr(graph, "_get_embed_model", lambda: model)
    monkeypatch.setattr(layer.settings, "reranker_enabled", False)
    monkeypatch.setattr(layer, "embed_texts", lambda texts, **_kwargs: [
        next(vector for word, vector in MEANINGS.items() if word in text) for text in texts])
    graph._ingest_vectors(CHUNKS, "code")
    return SimpleNamespace(graph=graph, qdrant=qdrant, model=model,
                           run=lambda query, **kwargs: graph.hybrid_retrieve(query, "code", **kwargs))


def _names(result):
    return [row["payload"]["name"] for row in result["results"]]


def _fail(_query):
    raise ConnectionError("model stopped")


def test_stored_points_hold_both_vectors(search):
    assert layer.vector_layout(search.qdrant, "code") == layer.VectorLayout("dense", True)
    points, _ = search.qdrant.scroll("code", with_vectors=True)
    assert len(points) == 3 and all(set(point.vector) == {"dense", "keywords"} for point in points)


def test_half_written_collection_of_an_older_version_is_replaced(search):
    search.qdrant.create_collection("old", vectors_config=VectorParams(size=3, distance=Distance.COSINE))
    search.qdrant.upsert("old", points=[PointStruct(id=1, vector=[1.0, 0.0, 0.0], payload={"name": "gone"})])
    assert search.graph._ingest_vectors(CHUNKS, "old", replace=False) == (3, 0)
    assert search.qdrant.count("old").count == 3
    # A collection that already has this layout keeps its points, so an interrupted run can continue.
    search.qdrant.upsert("old", points=[PointStruct(id=1, vector={"dense": [1.0, 0.0, 0.0]}, payload={})])
    search.graph._ingest_vectors(CHUNKS, "old", replace=False)
    assert search.qdrant.count("old").count == 4


def test_query_uses_collection_tokenizer(search, monkeypatch):
    monkeypatch.setattr(layer, "KEYWORD_FORMAT", "other")  # this version makes other words than the collection holds
    result = search.run("refundCustomer")
    assert {row["match"] for row in result["results"]} == {"embedding"}


def test_both_searches_run(search):
    result = search.run("refundCustomer")  # the words point to cancel, the embedding to send
    assert set(_names(result)[:2]) == {"cancel", "send"} and result["failure_code"] is None


def test_results_are_rank_fused(search):
    result = search.run("deliver a refund")  # both words occur once; send is also first by embedding
    assert _names(result)[0] == "send"
    first, *others = result["results"]
    assert first["match"] == "both" and first["similarity"] > 0.9
    assert 1.0 >= first["score"] > max(row["score"] for row in others)


def test_match_is_reported(search):
    search.model.get_query_embedding = lambda _query: [1.0, 0.0, 0.0]
    matches = {row["payload"]["name"]: (row["match"], row["similarity"] is None)
               for row in search.run("transport")["results"]}
    assert matches["send"] == ("both", False) and matches["store"] == ("embedding", False)
    search.model.get_query_embedding = _fail
    assert [(row["match"], row["similarity"]) for row in search.run("transport")["results"]] == [("keyword", None)]


def test_filters_apply_to_both(search):
    assert set(_names(search.run("deliver refund", class_name="Orders"))) == {"store", "cancel"}
    assert "send" in _names(search.run("deliver", class_name="Missing"))  # no such class: search everything


def test_keyword_only_mode(search):
    assert search.run("refund")["mode"] == "vector_only"
    search.model.get_query_embedding = _fail
    assert search.run("refund")["mode"] == "keyword_only"


def test_embedding_failure_returns_keywords(search):
    search.model.get_query_embedding = _fail
    result = search.run("where do we refund a customer?")
    assert _names(result) == ["cancel"]
    assert result["failure_code"] == "embedding_unavailable" and "model stopped" in result["failure_detail"]


def test_embedding_failure_after_the_time_limit(search, monkeypatch):
    monkeypatch.setattr(layer, "QUERY_EMBEDDING_LIMIT_SECONDS", 0.05)
    search.model.get_query_embedding = lambda _query: time.sleep(0.5) or [1.0, 0.0, 0.0]
    started = time.monotonic()
    result = search.run("refund")
    assert time.monotonic() - started < 0.4 and _names(result) == ["cancel"]
    assert "did not answer within 0.05 seconds" in result["failure_detail"]


def test_query_without_words(search):
    result = search.run("?!")
    assert _names(result)[0] == "send" and {row["match"] for row in result["results"]} == {"embedding"}
    search.model.get_query_embedding = _fail
    assert search.run("?!")["results"] == [] and search.run("?!")["mode"] == "vector_unavailable"


def test_old_collection_uses_embeddings(search):
    search.qdrant.create_collection("old", vectors_config=VectorParams(size=3, distance=Distance.COSINE))
    search.qdrant.upsert("old", points=[
        PointStruct(id=1, vector=[1.0, 0.0, 0.0], payload={"name": "near"}),
        PointStruct(id=2, vector=[0.0, 1.0, 0.0], payload={"name": "refund"})])
    result = search.graph.hybrid_retrieve("refund", "old")
    assert _names(result) == ["near", "refund"]
    assert all(row["score"] == row["similarity"] for row in result["results"])  # as before keyword search
    search.model.get_query_embedding = _fail
    assert search.graph.hybrid_retrieve("refund", "old")["mode"] == "vector_unavailable"


def test_guessed_names_are_searched_too(search):
    search.model.get_query_embedding = _fail
    question = "کجا پول برمی‌گردد؟"
    assert _names(search.run(question)) == []
    assert _names(search.run(question, code_names=lambda: "refundCustomer"))[0] == "cancel"


def test_names_are_not_asked_for_without_keywords(search, monkeypatch):
    monkeypatch.setattr(layer, "KEYWORD_FORMAT", "other")
    search.run("refund", code_names=lambda: pytest.fail("asked the model"))


def test_code_and_its_knowledge_are_ranked_in_one_search(search):
    """Ranked alone, the only knowledge entry is the best of its search, however little it has to do with the question."""
    entry = {"class": "", "name": "schedule", "file": "facts", "type": "knowledge", "code": "persist reports at night"}
    search.graph._ingest_vectors(CHUNKS, "chunk_code_shop")
    search.graph._ingest_vectors([entry], "proj_knowledge_shop")
    question = "how do we reach people by post"
    alone = search.graph.hybrid_retrieve(question, "proj_knowledge_shop", join_sibling=False)["results"][0]["score"]
    together = search.graph.hybrid_retrieve(question, "chunk_code_shop", limit=20)
    scores = {row["payload"]["name"]: row["score"] for row in together["results"]}
    assert set(scores) == {"store", "cancel", "send", "schedule"}
    assert alone >= 0.66 and scores["schedule"] < scores["cancel"] < scores["send"]
