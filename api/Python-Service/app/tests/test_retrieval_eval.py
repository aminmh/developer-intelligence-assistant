"""The script that scores keyword, embedding and combined search (scripts/retrieval_eval.py)."""

import importlib.util
import json
from pathlib import Path

import pytest
from qdrant_client import QdrantClient

import index.llamaindex_layer as layer

ROOT = Path(__file__).resolve().parents[2]

CLASS_CODE = """class Invoices
{
    /**
     * Reminds a customer about an unpaid bill.
     *
     * @return void
     */
    #[Route('/x')]
    public function send() { $this->post(); }

    /** Too short */
    public function other() {}
}"""


def _script():
    path = ROOT / "scripts/retrieval_eval.py"
    if not path.is_file():
        pytest.skip("scripts/ is not part of the API image")
    spec = importlib.util.spec_from_file_location("retrieval_eval", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _payload(kind, name, line, code):
    return {"node_type": kind, "type": kind, "name": name, "class": "Invoices", "class_fqn": "App\\Invoices",
            "file_path": "src/Invoices.php", "file": "src/Invoices.php", "start_line": line, "code": code}


CHUNKS = [_payload("class", "Invoices", 10, CLASS_CODE), {**_payload("method", "send", 18, "function send() { $this->post(); }"),
           "summary": "Reminds a customer about an unpaid bill."},
          _payload("method", "other", 21, "function other() {}")]


def test_a_comment_becomes_a_question_and_leaves_the_searched_text():
    script = _script()
    question, = script.comment_questions({str(number): chunk for number, chunk in enumerate(CHUNKS)})
    assert question["question"] == "Reminds a customer about an unpaid bill." and question["point"] == "1"
    cleaned = script.without_comments(CHUNKS[0], [question["comment"]])
    assert "Reminds" not in cleaned["code"] and "function send" in cleaned["code"]
    assert script.without_comments(CHUNKS[1], [question["comment"]])["summary"] == ""
    assert script.without_comments(CHUNKS[2], [question["comment"]]) is CHUNKS[2]


def test_a_comment_that_describes_several_methods_is_no_question():
    twice = {str(number): {**chunk, "docblock": "/** Get the validation constraints for this. */"}
             for number, chunk in enumerate(CHUNKS)}
    assert _script().comment_questions(twice) == []


def test_ranks_and_rates():
    script = _script()
    rows = [{"point_id": "a", "payload": {"file_path": "app/src/A.php"}}, {"point_id": "b", "payload": {"file_path": "B.php"}}]
    assert script.rank_of({"point": "b"}, rows) == 2 and script.rank_of({"files": ["src/A.php"]}, rows) == 1
    assert script.rank_of({"files": ["c/A.php"]}, rows) is None
    assert script.rates([1, 3, 10, None]) == {"top1": 25.0, "top5": 50.0, "top10": 75.0}


def test_the_whole_run_leaves_the_revision_as_it_was(monkeypatch, tmp_path):
    script = _script()
    qdrant = QdrantClient(":memory:")

    def embed(texts, **_kwargs):
        assert indexing or texts == [text for text in texts if "Reminds" not in text or text.startswith("Reminds")]
        return [[1.0, 0.0] if "send" in text or "Reminds" in text else [0.0, 1.0] for text in texts]

    monkeypatch.setattr(layer, "embed_texts", embed)
    monkeypatch.setattr("index.embeddings.embed_texts", embed)
    graph = layer.CodePropertyGraph()
    monkeypatch.setattr(graph, "_get_qdrant", lambda: qdrant)
    indexing = True
    graph._ingest_vectors(CHUNKS, "snapshot_a")
    indexing = False
    questions = tmp_path / "questions.jsonl"
    questions.write_text(json.dumps({"question": "where is the bill posted", "files": ["Invoices.php"], "kind": "plain",
                                     "names": "postBill send"}))

    result = script.evaluate(qdrant, "snapshot_a", script.read_questions(questions), sample=10, seed=1)

    assert result["results"]["comments"]["embeddings"]["top5"] == 100.0
    assert result["results"]["written: plain"]["questions"] == 1 and result["chunks_embedded_again"] == 2
    assert "comments (1 questions)" in script.report(result)
    assert [item.name for item in qdrant.get_collections().collections] == ["snapshot_a"]
    assert any("Reminds" in point.payload["code"] for point in qdrant.scroll("snapshot_a")[0])


def test_the_built_in_model_embeds_every_chunk_again(monkeypatch):
    script = _script()
    qdrant = QdrantClient(":memory:")
    graph = layer.CodePropertyGraph()
    monkeypatch.setattr(graph, "_get_qdrant", lambda: qdrant)
    monkeypatch.setattr(layer, "embed_texts", lambda texts, **_kwargs: [[0.0, 1.0, 0.0] for _ in texts])
    graph._ingest_vectors(CHUNKS, "snapshot_a")
    asked = []

    def embed(texts, **_kwargs):
        asked.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(layer.settings, "embedding_provider", "builtIn")
    monkeypatch.setattr("index.embeddings.embed_texts", embed)
    question = {"question": "where is the bill posted", "files": ["Invoices.php"], "set": "written", "names": "postBill"}
    result = script.evaluate(qdrant, "snapshot_a", [question], sample=0, seed=1)
    assert result["chunks_embedded_again"] == result["chunks"] == 3
    assert asked[-1] == "where is the bill posted postBill"
    assert [item.name for item in qdrant.get_collections().collections] == ["snapshot_a"]
