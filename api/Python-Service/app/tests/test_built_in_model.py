"""The built-in embedding model: read from the image, used at once, and searched with the guessed names
(.archcore/knowledge-base/code-search-with-keywords-and-embeddings.spec.md clauses 22 to 26)."""
from types import SimpleNamespace
import urllib.request

import numpy as np
import pytest
from qdrant_client import QdrantClient
from safetensors.numpy import save_file
from tokenizers import Tokenizer, models, normalizers, pre_tokenizers

from code_quality import rule_code, rule_search
from index import embeddings, llamaindex_layer as layer, static_model
from infra.settings import settings
from rag import router

CHUNKS = [{"type": "method", "class": "Order", "class_fqn": "App\\Order", "name": "refund", "file": "app/Order.php",
           "start_line": 3, "end_line": 9, "code": "refund"},
          {"type": "method", "class": "Mailer", "class_fqn": "App\\Mailer", "name": "send", "file": "app/Mailer.php",
           "start_line": 3, "end_line": 9, "code": "send"}]


def write_model(folder, table="embeddings"):
    """A model of four word pieces with two numbers each."""
    tokenizer = Tokenizer(models.WordPiece({"[UNK]": 0, "send": 1, "refund": 2, "##s": 3}, unk_token="[UNK]"))
    tokenizer.normalizer = normalizers.Lowercase()
    tokenizer.pre_tokenizer = pre_tokenizers.BertPreTokenizer()
    tokenizer.save(str(folder / "tokenizer.json"))
    save_file({table: np.array([[9, 9], [2, 0], [0, 1], [0, 3]], dtype=np.float32)}, folder / "model.safetensors")


@pytest.fixture(autouse=True)
def built_in(monkeypatch, tmp_path):
    def refuse(request, *_args, **_kwargs):
        raise AssertionError(f"A request was sent: {getattr(request, 'full_url', request)}")

    write_model(tmp_path)
    monkeypatch.setenv("BUILT_IN_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "embedding_provider", "builtIn")
    monkeypatch.setattr(settings, "reranker_enabled", False)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    return tmp_path


@pytest.fixture
def graph(monkeypatch):
    qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(layer.CodePropertyGraph, "_get_qdrant", lambda self: qdrant)
    monkeypatch.setattr(layer.CodePropertyGraph, "_get_graph_store", lambda self: None)
    return SimpleNamespace(qdrant=qdrant, cpg=layer.CodePropertyGraph())


def test_a_text_is_the_average_of_the_word_pieces_the_model_knows():
    done = []
    assert embeddings.embed_texts(["Send unknown", "refunds"], progress=done.append) == [[1.0, 0.0], [0.0, 1.0]]
    assert done == [2]
    assert embeddings.embed_texts(["send refunds"])[0] == pytest.approx([0.4472, 0.8944], abs=1e-4)
    assert embeddings.embed_texts(["unknown"]) == [[0.0, 0.0]]
    assert embeddings.get_llamaindex_embed_model().get_query_embedding("send") == [1.0, 0.0]
    assert embeddings.embedding_profile() == {"provider": "builtIn", "model": "blink-code-16M", "dimensions": 256}


def test_more_texts_than_one_batch_keep_their_order(monkeypatch):
    monkeypatch.setattr(static_model, "_BATCH", 2)
    assert embeddings.embed_texts(["send", "refund", "send"]) == [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]


def test_a_missing_model_says_what_to_do(built_in):
    (built_in / "model.safetensors").unlink()
    with pytest.raises(static_model.ModelFilesMissing, match="Rebuild the API image"):
        embeddings.embed_texts(["send"])


def test_a_model_of_another_layout_is_refused(tmp_path):
    folder = tmp_path / "other"
    folder.mkdir()
    write_model(folder, "weights")
    with pytest.raises(ValueError, match="one table"):
        static_model.open_model(folder)


def test_embeddings_are_made_with_the_chunks(graph):
    # The other providers make them after the revision is ready.
    assert graph.cpg._ingest_vectors(CHUNKS, "project", embed_missing=False) == (2, 0)
    assert graph.cpg._last_vector_stats == {"embedded": 2, "reused": 0, "missing": 0}
    points = graph.qdrant.scroll("project", with_vectors=True)[0]
    assert all(set(point.vector) == {"dense", "keywords"} and layer.PENDING_TEXT not in point.payload for point in points)


def test_without_the_model_files_the_revision_still_becomes_usable(graph, built_in):
    (built_in / "tokenizer.json").unlink()
    assert graph.cpg._ingest_vectors(CHUNKS, "project", embed_missing=False) == (2, 0)
    assert graph.cpg._last_vector_stats["missing"] == 2
    assert graph.cpg.hybrid_retrieve("refund", "project")["results"][0]["payload"]["name"] == "refund"


def test_names_are_searched_by_meaning_too_and_only_here(graph, monkeypatch):
    graph.cpg._ingest_vectors(CHUNKS, "project")
    embedded = []
    monkeypatch.setattr(layer.CodePropertyGraph, "_embed_query", lambda self, text, _limit: embedded.append(text) or [0.0, 1.0])
    names = lambda: "refundCustomer"  # noqa: E731
    graph.cpg.hybrid_retrieve("پول", "project", code_names=names)
    graph.cpg.hybrid_retrieve("پول", "project")
    monkeypatch.setattr(settings, "embedding_provider", "ollama")
    graph.cpg.hybrid_retrieve("پول", "project", code_names=names)
    assert embedded == ["پول refundCustomer", "پول", "پول"]


def test_keywords_weigh_as_much_as_the_built_in_model(graph, monkeypatch):
    graph.cpg._ingest_vectors(CHUNKS, "project")
    # Keywords find the order, the embedding of "send" the mailer.
    monkeypatch.setattr(layer.CodePropertyGraph, "_embed_query", lambda *_args: [1.0, 0.0])
    scores = {row["payload"]["name"]: row["score"] for row in graph.cpg.hybrid_retrieve("refund", "project")["results"]}
    assert scores["refund"] > scores["send"] == pytest.approx(0.5)
    monkeypatch.setattr(settings, "embedding_provider", "ollama")
    scores = {row["payload"]["name"]: row["score"] for row in graph.cpg.hybrid_retrieve("refund", "project")["results"]}
    assert scores["send"] == pytest.approx(2 / 3)


def test_shared_collections_do_not_mix_vector_sizes(monkeypatch):
    names = {}
    for provider in ("ollama", "openAICompatible", "cohere", "builtIn"):
        monkeypatch.setattr(settings, "embedding_provider", provider)
        names[provider] = embeddings.shared_collection("runtime_exceptions")
    assert names == {"ollama": "runtime_exceptions", "openAICompatible": "runtime_exceptions",
                     "cohere": "runtime_exceptions_cohere_v5", "builtIn": "runtime_exceptions_builtin"}
    assert all(layer._is_shared_collection(name) for name in names.values())


def test_rule_text_may_be_embedded_because_it_stays_here(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "https://models.example.com")
    assert rule_search.embeddings_are_local() is True


@pytest.mark.parametrize("question, route", [
    ("why do reminder mails arrive twice?", "knowledge"), ("چرا ایمیل یادآوری دو بار ارسال می‌شود؟", "knowledge"),
    ("where do we calculate the discount?", "search"), ("hello", "chat")])
def test_fixed_words_choose_the_route(monkeypatch, question, route):
    monkeypatch.setattr(router, "encoder", lambda _texts: pytest.fail("asked the built-in model for a route"))
    assert router.classify(question)["route"] == route


def test_a_routing_correction_says_why_it_is_not_kept():
    saved = router.submit_feedback("where is it?", "search")
    assert saved["success"] is False and "does not use" in saved["error"]


@pytest.mark.parametrize("provider, consent, sent, kept", [
    ("builtIn", True, True, 2), ("builtIn", False, False, 2), ("ollama", True, False, 1)])
def test_link_suggestions_have_a_limit_and_names_of_their_own(monkeypatch, provider, consent, sent, kept):
    monkeypatch.setattr(settings, "embedding_provider", provider)
    monkeypatch.setattr(rule_code, "_require_embeddings", lambda _revision_id: None)
    monkeypatch.setattr("index.code_names.project_code_names", lambda project, text: f"{project}Names")
    searches, written = [], []

    def retrieve(**kwargs):
        searches.append(kwargs["code_names"]() if "code_names" in kwargs else None)
        return {"results": [{"similarity": similarity, "payload": {"symbol_id": f"App\\{name}", "project_id": "shop"}}
                            for name, similarity in (("A", 0.6), ("B", 0.45), ("C", 0.3))]}

    index = SimpleNamespace(documents=lambda *_args, **_options: [{"doc_id": "a", "title": "Refunds", "text": "Once."}],
                            allow_remote=lambda _project: consent,
                            add_suggestions=lambda _project, _doc, items: written.extend(items) or len(items))
    revision = SimpleNamespace(revision_id="rev", definitions={},
                               snapshot={"commit_sha": "a" * 40, "source_archive_sha256": "b" * 64})
    rule_code.suggest_links("shop", revision, index=index, retrieve=retrieve)
    assert searches == ["shopNames" if sent else None] and len(written) == kept
