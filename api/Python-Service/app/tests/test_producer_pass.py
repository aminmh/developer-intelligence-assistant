"""Multi-language indexing: every registered chunk producer runs, one producer per file.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 6 and 17-21.
"""
from __future__ import annotations

import pytest

from index import producer_pass
from producers.ranking import origin_rank


def _php_output(path, strict=False):
    return {"chunks": [{"name": "OrderController", "node_type": "class", "file_path": "app/OrderController.php",
                        "start_line": 2, "end_line": 4, "language": "php", "metric_schema": "code-metrics-1",
                        "constructor_dependencies": []}],
            "symbol_index": {"definitions": [{"kind": "class", "fqn": "App\\OrderController",
                                              "file": "app/OrderController.php", "line": 2, "origin": "php-parser"}],
                             "references": []}}


@pytest.fixture
def mixed(tmp_path, monkeypatch):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "OrderController.php").write_text("<?php\nclass OrderController\n{\n}\n")
    (tmp_path / "resources").mkdir()
    (tmp_path / "resources" / "app.ts").write_text("export function boot(): void { start(); }\nfunction start() {}\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "seed.py").write_text("class Seeder:\n    def run(self):\n        return 1\n")
    (tmp_path / "native.cpp").write_text("int main() { return 0; }\n")
    monkeypatch.setattr("index.producer_entries.php_cli", _php_output)
    return tmp_path


def test_every_language_with_a_producer_is_indexed_with_provenance(mixed):
    result = producer_pass.run_producers(str(mixed))
    by_language = {}
    for chunk in result.chunks:
        by_language.setdefault(chunk["language"], set()).add((chunk["producer"], chunk["tier"]))
    assert by_language["php"] == {("php-cli", "semantic")}
    # ts-facts (semantic) when Node and the package are installed, else the Tree-sitter fallback.
    from infra import ts_facts
    expected = ("ts-facts", "semantic") if ts_facts.installed() else ("js-ts-index", "syntax")
    assert by_language["typescript"] == {expected}
    assert by_language["python"] == {("python-ast", "syntax")}
    assert all(chunk["producer_version"] for chunk in result.chunks)
    php = next(chunk for chunk in result.chunks if chunk["language"] == "php")
    assert php["metric_profile"] == "php-1" and "cyclomatic" in php["metric_fields"]
    # Per-language status (rule 20); a language with no producer is reported, never silently dropped.
    assert result.languages["php"]["chunked"] == 1 and result.languages["php"]["status"] == "complete"
    assert result.languages["python"]["producer"] == "python-ast"
    assert result.languages["cpp"]["status"] == "unsupported" and result.languages["cpp"]["producer"] is None
    # Definitions: PHP's export plus definitions derived from producers that export none.
    assert {d["fqn"] for d in result.definitions} >= {"App\\OrderController"}
    assert any(d["file"] == "scripts/seed.py" for d in result.definitions)


def test_one_producer_per_file_semantic_first(mixed, monkeypatch):
    def syntax_php(path, strict=False):
        return {"chunks": [{"name": "Shadow", "file_path": "app/OrderController.php", "start_line": 2, "end_line": 3}]}

    from producers.contract import ProducerSpec

    shadow = ProducerSpec(producer="php-tree-sitter", version="1", kind="tree-sitter", tier="syntax", language="php",
                          schemas=("x-1",), suffixes=(".php",), entry="tests_shadow:entry")
    real = producer_pass.chunk_producers()
    monkeypatch.setattr(producer_pass, "chunk_producers", lambda registry=None: [*real, shadow])
    original = producer_pass._entry
    monkeypatch.setattr(producer_pass, "_entry", lambda spec: syntax_php if spec is shadow else original(spec))
    result = producer_pass.run_producers(str(mixed))
    php = [chunk for chunk in result.chunks if chunk.get("file_path") == "app/OrderController.php"]
    assert [chunk["producer"] for chunk in php] == ["php-cli"]


def test_a_rejected_output_is_discarded_and_others_continue(mixed, monkeypatch):
    monkeypatch.setattr("index.producer_entries.php_cli", lambda path, strict=False: {
        "chunks": [{"name": "Bad", "file_path": "app/OrderController.php", "start_line": 1, "end_line": 99}]})
    result = producer_pass.run_producers(str(mixed))
    assert not any(chunk["language"] == "php" for chunk in result.chunks)
    assert any(chunk["language"] == "python" for chunk in result.chunks)
    php = next(row for row in result.producers if row["producer"] == "php-cli")
    assert php["status"] == "rejected" and "outside" in php["reason"]
    assert result.languages["php"]["status"] == "failed"


def test_a_failing_producer_raises_only_in_strict_mode(mixed, monkeypatch):
    def broken(path, strict=False):
        raise RuntimeError("parse failed")

    monkeypatch.setattr("index.producer_entries.php_cli", broken)
    result = producer_pass.run_producers(str(mixed))
    assert result.languages["php"]["status"] == "failed" and result.chunks
    with pytest.raises(RuntimeError):
        producer_pass.run_producers(str(mixed), strict=True)


def test_nothing_to_index_is_an_error(tmp_path):
    (tmp_path / "README.md").write_text("# nothing\n")
    result = producer_pass.run_producers(str(tmp_path))
    assert result.chunks == [] and result.error


def test_edge_preference_ranks_semantic_before_syntax():
    assert origin_rank("scip") < origin_rank("lsp") < origin_rank("php-parser") < origin_rank("tree-sitter") \
        < origin_rank("runtime")
    assert origin_rank("python-ast") == origin_rank("js-ts-index") == origin_rank("unknown-origin")


def test_tree_sitter_plugin_extensions_match_the_producer():
    from agent.plugins.languages.tree_sitter import EXTENSIONS
    from projects import ts_index

    assert {language: set(extensions) for language, extensions in EXTENSIONS.items()} == \
        {language: set(spec.extensions) for language, spec in ts_index.LANGS.items()}
