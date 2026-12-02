"""With no project selected, retrieval never grounds an answer in another project's shared data."""

from types import SimpleNamespace as NS

import pytest

from index import llamaindex_layer
from index.llamaindex_layer import CodePropertyGraph, _is_shared_collection
from rag.answer import build_user_prompt


@pytest.mark.parametrize("name", ["runtime_exceptions", "runtime_exceptions_cohere_v5", "domain_concepts",
                                  "route_feedback_cohere_" + "a" * 32])
def test_shared_collections_and_their_generations_are_recognised(name):
    assert _is_shared_collection(name)


@pytest.mark.parametrize("name", ["proj_knowledge_shop", "runtime_exceptions_archive", "chunk_code_x", ""])
def test_other_collections_are_not_shared(name):
    assert not _is_shared_collection(name)


def test_broad_search_skips_shared_collections(monkeypatch):
    names = ["runtime_exceptions", "runtime_exceptions_cohere_v5", "domain_concepts", "route_feedback",
             "snapshot_abc", "code_symbols", "proj_knowledge_shop"]

    class Qdrant:
        def get_collections(self):
            return NS(collections=[NS(name=n) for n in names])

    class Embed:
        def get_query_embedding(self, _query):
            raise RuntimeError("stop before the vector search")

    graph = CodePropertyGraph.__new__(CodePropertyGraph)
    monkeypatch.setattr(graph, "_get_qdrant", lambda: Qdrant(), raising=False)
    monkeypatch.setattr(graph, "_get_embed_model", lambda: Embed(), raising=False)
    monkeypatch.setattr(llamaindex_layer, "record_retrieval_trace", lambda *_a, **_k: None)

    result = graph.hybrid_retrieve(query="why does my deploy fail?")

    assert result["searched_collections"] == ["proj_knowledge_shop"]


def test_pinned_shared_collection_is_still_searched(monkeypatch):
    class Qdrant:
        def get_collections(self):
            return NS(collections=[NS(name="runtime_exceptions")])

    class Embed:
        def get_query_embedding(self, _query):
            raise RuntimeError("stop before the vector search")

    graph = CodePropertyGraph.__new__(CodePropertyGraph)
    monkeypatch.setattr(graph, "_get_qdrant", lambda: Qdrant(), raising=False)
    monkeypatch.setattr(graph, "_get_embed_model", lambda: Embed(), raising=False)
    monkeypatch.setattr(llamaindex_layer, "record_retrieval_trace", lambda *_a, **_k: None)

    result = graph.hybrid_retrieve(query="q", collection_name="runtime_exceptions")

    assert result["searched_collections"] == ["runtime_exceptions"]


def test_prompt_leaves_out_contexts_without_code_or_file():
    runtime_error = {"project_id": "skiplanner", "exception_type": "NotFoundHttpException"}
    code = {"file": "src/Deploy.php", "name": "run", "code": "function run() {}"}

    prompt = build_user_prompt("why?", [runtime_error, code])

    assert "skiplanner" not in prompt
    assert "| symbol" not in prompt
    assert "[1] src/Deploy.php | run" in prompt
    assert "[2]" not in prompt


def test_prompt_has_no_context_section_when_every_context_is_empty():
    prompt = build_user_prompt("why?", [{"project_id": "skiplanner"}])

    assert "Retrieved code context" not in prompt
