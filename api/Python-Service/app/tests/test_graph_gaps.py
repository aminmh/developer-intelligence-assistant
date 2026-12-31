"""The gap report of an index (@.archcore/graph-gaps/graph-gaps.spec.md, part B)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from index import graph_gaps
from index.producer_pass import ProducerPassResult, run_producers

SHA = "d" * 64


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("REPO_MAP_DIR", str(tmp_path / "maps"))


def _pass(language="python", suffix="py", files=20, cross=0, calls=30, **status):
    """``files`` files with one function each, and ``calls`` calls of which ``cross`` reach another file."""
    names = [f"m{number}::f" for number in range(files)]
    chunks = [{"fq_symbol_name": name, "node_type": "function", "file_path": f"src/m{number}.{suffix}", "calls": []} for number, name in enumerate(names)]
    chunks += [{"fq_symbol_name": f"g{number}", "file_path": "src/m0." + suffix, "calls": [names[1] if number < cross else names[0], "print"]} for number in range(calls)]
    return ProducerPassResult(chunks=chunks, languages={language: {"files": files, "producer": "reader", **status}})


def _of(produced, language="python"):
    return graph_gaps.measure(produced)["languages"][language]


def test_warnings_of_a_language_with_few_calls_between_files():
    entry = _of(_pass(cross=2))
    assert (entry["files"], entry["files_read"], entry["calls_resolved"], entry["cross_file_share"]) == (20, 20, 30, 0.067)
    assert entry["warnings"] == ["few_cross_file_calls"]
    assert _of(_pass(cross=3))["warnings"] == []                                # 10%
    assert _of(_pass(cross=0, files=19))["warnings"] == []                      # too few files to tell
    assert _of(_pass(calls=0))["warnings"] == ["few_cross_file_calls"]          # no call at all is no better


def test_warnings_never_take_an_unknown_count_for_zero():
    entry = _of(_pass(cross=9))
    assert entry["calls_unresolved"] is None and entry["imports_unresolved"] is None and entry["routes_assumed"] is None
    php = ProducerPassResult(chunks=[{"fq_symbol_name": "A::run", "file_path": "a.php"}], languages={"php": {"files": 1, "producer": "php-cli"}},
                             definitions=[{"fqn": "B::go", "file": "b.php"}],
                             references=[{"kind": "method_call", "to_fqn": "B", "to_member": "go", "file": "a.php", "scope": "A::run", "unresolved": False},
                                         {"kind": "method_call", "to_fqn": None, "to_member": "x", "file": "a.php", "scope": "A::run", "unresolved": True}])
    entry = _of(php, "php")
    assert (entry["calls_resolved"], entry["calls_unresolved"], entry["cross_file_share"]) == (1, 1, 1.0)


def test_a_name_counts_with_and_without_its_leading_separator():
    go = ProducerPassResult(chunks=[{"fq_symbol_name": "\\gin\\New", "file_path": "gin.go"}], languages={"go": {"files": 2, "producer": "tree-sitter"}},
                            definitions=[{"fqn": "\\gin\\New", "file": "gin.go"}],
                            references=[{"kind": "function_call", "to_fqn": "\\gin\\New", "file": "main.go", "scope": "\\main\\main"}])
    assert _of(go, "go")["calls_resolved"] == 1


def test_warnings_for_an_unread_language_and_for_lost_imports():
    produced = _pass(cross=9)
    produced.languages |= {"cpp": {"files": 4, "producer": None, "status": "unsupported"}, "ruby": {"files": 1, "producer": "x", "status": "complete"}}
    produced.imports["python"] = {"total": 100, "unresolved": 11}
    languages = graph_gaps.measure(produced)["languages"]
    assert languages["ruby"]["warnings"] == []                                  # its one file holds no function
    assert languages["cpp"]["warnings"] == ["language_not_read"] and languages["python"]["warnings"] == ["imports_unresolved"]
    produced.imports["python"] = {"total": 100, "unresolved": 10}
    assert _of(produced)["warnings"] == []


def test_warnings_for_assumed_routes_and_limits():
    report = graph_gaps.measure(_pass("php", "php", cross=9))
    route = lambda file, load: SimpleNamespace(file=file, load=load)  # noqa: E731
    report = graph_gaps.with_assumed_routes(report, [route("routes/a.php", "assumed"), route("routes/a.php", "assumed"), route("routes/b.php", "traced")])
    assert (report["languages"]["php"]["routes_assumed"], report["languages"]["php"]["warnings"]) == (1, ["routes_assumed"])

    def after(**status):
        export = {"name": "lsp", "languages": {"php": {"status": "complete", "max_references": 100, **status}}, "definitions": [{"fqn": "A::b", "file": "a.php"}],
                  "references": [{"kind": "method_call", "to_fqn": "A", "to_member": "b", "file": "c.php", "scope": "file:c.php"}]}
        return graph_gaps.with_references(report, export)["languages"]["php"]

    assert after(references=80)["warnings"] == ["routes_assumed"] and after(references=81)["warnings"] == ["routes_assumed", "limit_near"]
    cut = after(references=100, limits_reached=["max_references", "stopped"])
    assert (cut["warnings"], cut["limits"], cut["source"], cut["cross_file_share"]) == (["routes_assumed", "limit_reached"], ["max_references"], "lsp", 1.0)
    assert after(status="unavailable")["source"] == "reader"                     # the parser's counts stay


def test_warnings_are_stored_updated_and_removed():
    graph_gaps.store_measured(SHA, graph_gaps.measure(_pass()), "/nowhere")
    assert [row["code"] for row in graph_gaps.warnings_of(graph_gaps.load(SHA))] == ["few_cross_file_calls"]
    export = {"name": "scip", "languages": {"python": {"status": "complete", "references": 1}}, "definitions": [{"fqn": "a::b", "file": "a.py"}],
              "references": [{"kind": "function_call", "to_fqn": "a::b", "file": "c.py", "scope": "c::d"}]}
    graph_gaps.add_references(SHA, export)
    assert graph_gaps.load(SHA)["languages"]["python"]["warnings"] == []
    graph_gaps.add_references("e" * 64, export)                                  # indexed before there were reports: none is made up
    assert graph_gaps.load("e" * 64) is None and graph_gaps.warnings_of(None) == []
    graph_gaps.remove(SHA)
    assert graph_gaps.load(SHA) is None


def test_files_a_parser_left_out_are_a_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("projects.lang_index._MAX_PY_FILES", 2)
    for number in range(3):
        (tmp_path / f"m{number}.py").write_text("def f():\n    return 1\n")
    entry = run_producers(str(tmp_path)).index()["graph_gaps"]["languages"]["python"]
    assert (entry["files"], entry["files_read"], entry["limits"], entry["warnings"]) == (3, 2, ["file_count_limit"], ["limit_reached"])


def test_coverage_reasons_name_only_what_is_missing():
    report = {"languages": {"python": {"warnings": ["few_cross_file_calls"]}, "php": {"warnings": ["limit_near", "limit_reached", "routes_assumed"]}}}
    assert graph_gaps.coverage_reasons(report, ["python", None]) == ["graph_gap:python:few_cross_file_calls"]
    assert graph_gaps.coverage_reasons(report, ["php"]) == ["graph_gap:php:limit_reached"]
    assert graph_gaps.coverage_reasons(None, ["php"]) == []


def test_runtime_leads_are_named_leads_and_are_bounded():
    lead = {"caller": "A::a", "caller_file": "/cache/a.php", "callee": "B::b", "callee_file": "/cache/b.php", "calls": 9}
    report = graph_gaps.with_leads(None, [lead] * 150, lambda path: path.removeprefix("/cache/"))
    assert len(report["runtime_leads"]) == 100 and report["runtime_leads"][0]["caller_file"] == "a.php"
    assert "leads, not errors" in report["runtime_leads_note"] and report["languages"] is None
    assert "runtime_leads_note" not in graph_gaps.with_leads(None, [])


def test_every_gap_has_a_sentence():
    assert graph_gaps.explain("graph_gap:csharp:few_cross_file_calls").startswith("Few calls between C# files")
    assert graph_gaps.explain("references_pending") is None and graph_gaps.explain("graph_gap:php:new_code") is None


def test_every_index_carries_its_report(tmp_path):
    for number in range(3):
        (tmp_path / f"m{number}.py").write_text("def f():\n    return g()\n\n\ndef g():\n    return 1\n")
    entry = run_producers(str(tmp_path)).index()["graph_gaps"]["languages"]["python"]
    assert (entry["files"], entry["files_read"], entry["calls_resolved"], entry["cross_file_share"], entry["source"]) == (3, 3, 3, 0.0, "python-ast")
