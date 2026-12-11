"""Process and documentation checks read tooling from the language plugins' toolchain records.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rule 38.
"""
from __future__ import annotations

import ast
import inspect
import json

import pytest

from agent.core.records import ToolchainRecord
from agent.core.revision import RevisionContext
from code_quality import documentation_checks, evidence_checks, process_checks


def _context(tmp_path, files: dict[str, str]) -> RevisionContext:
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    return RevisionContext.from_directory(tmp_path, facts_loader=lambda _language: None)


# A made-up language: if the checks name no tool themselves, its records are all they need.
ACME = [
    ToolchainRecord("acme", "quality_tool", "acmelint"),
    ToolchainRecord("acme", "script_source", "acme", ("acme.json",), key="tasks", runners=("acme",), builtins=("get",)),
    ToolchainRecord("acme", "version_source", "acme", ("acme.json",), key="engine.acme", aliases=("Acme",)),
    ToolchainRecord("acme", "version_source", "acme", (".acme-version",), pinned=True, aliases=("Acme",)),
    ToolchainRecord("acme", "version_image", "acme", ("acme",)),
    ToolchainRecord("acme", "tool_dir", "deps/bin", ("acme.lock",), key="tools[].bin"),
]


@pytest.fixture
def acme(monkeypatch):
    monkeypatch.setattr(evidence_checks, "toolchain_records", lambda registry=None: list(ACME))
    monkeypatch.setattr(process_checks, "toolchain_records", lambda registry=None: list(ACME))
    monkeypatch.setattr(documentation_checks, "toolchain_records", lambda registry=None: list(ACME))


def test_a_language_s_records_drive_the_process_check(tmp_path, acme):
    context = _context(tmp_path, {
        "acme.json": json.dumps({"engine": {"acme": ">=3.1"}, "tasks": {"check": "deps/bin/acmefmt"}}),
        "acme.lock": json.dumps({"tools": [{"bin": ["deps/bin/acmelint"]}]}),
        ".acme-version": "3.2\n",
        "Dockerfile": "FROM registry.example/acme:3.1\nRUN deps/bin/acmelint || true\n",
    })
    findings, summary = process_checks.run({}, context)
    rules = {(f["rule"], f["file"]) for f in findings}
    assert ("process-ignored-check-failure", "Dockerfile") not in rules      # Dockerfiles are not build scripts
    assert ("process-missing-tool", "acme.json") in rules                    # acmefmt is not in acme.lock
    assert not any(f["rule"] == "process-missing-tool" and "acmelint" in f["message"] for f in findings)
    assert ("process-toolchain-version-conflict", ".acme-version") in rules or \
        any(f["rule"] == "process-toolchain-version-conflict" for f in findings)
    assert "acme 3.2 (.acme-version)" in summary["toolchains"]


def test_a_language_s_records_drive_the_documentation_check(tmp_path, acme):
    context = _context(tmp_path, {
        "acme.json": json.dumps({"engine": {"acme": "3.1"}, "tasks": {"check": "x"}}),
        "README.md": "# App\n\nRun `acme check`, `acme get`, `acme deploy` and `npm run build`.\n\nNeeds Acme 2.9.\n",
    })
    findings, _summary = documentation_checks.run({}, context)
    messages = [f["message"] for f in findings if f["rule"] != "documentation-file"]
    assert any("'acme deploy'" in message and "acme.json" in message for message in messages)
    assert not any("'acme check'" in message or "'acme get'" in message for message in messages)
    # npm is not in this registry's records, so its commands are not checked.
    assert not any("npm" in message for message in messages)
    assert any(f["rule"] == "documentation-version-mismatch" and "Acme 2.9" in f["message"] for f in findings)


def test_the_bundled_plugins_publish_their_toolchains():
    records = evidence_checks.toolchain_records()
    by_kind = {(r.language, r.kind, r.name) for r in records}
    assert {("php", "script_source", "composer"), ("php", "tool_dir", "vendor/bin"), ("php", "test_runner", "phpunit"),
            ("typescript", "script_source", "npm"), ("typescript", "version_source", "node"),
            ("python", "test_runner", "pytest"), ("go", "quality_tool", "golangci-lint"),
            ("ruby", "quality_tool", "rubocop")} <= by_kind


@pytest.mark.parametrize("module", [process_checks, documentation_checks, evidence_checks])
def test_the_checks_name_no_language_tooling(module):
    """String constants in the code (not docstrings or comments) name no language's tools or files."""
    tree = ast.parse(inspect.getsource(module))
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                  and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    constants = " ".join(node.value.lower() for node in ast.walk(tree)
                         if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings)
    # ".npmrc" may appear: it is a secret-bearing file a container build must not copy, not tooling.
    for name in ("composer", "phpunit", "phpstan", "npm run", "yarn", "pytest", "vendor/bin", ".nvmrc", "package.json"):
        assert name not in constants, f"{module.__name__} names {name}"


# ── task 33: the last source-text regexes, replaced by producer data ─────────

class _Sites:
    def __init__(self, sites):
        self._sites = sites

    def sites(self):
        return self._sites


def test_locale_blind_numbers_come_from_call_facts_and_plugin_vocabulary(tmp_path):
    from code_quality import localization_checks

    for path, text in {"app/Money.php": "<?php\n\necho number_format($x, 2);\n", "src/price.ts": "x.toFixed(2)\n"}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    facts = {"php": _Sites([{"language": "php", "file": "app/Money.php", "line": 3, "scope": None,
                              "call": {"kind": "function", "name": "number_format"}}]),
             "typescript": _Sites([{"language": "typescript", "file": "src/price.ts", "line": 1, "scope": None,
                                    "call": {"kind": "method", "name": "toFixed"}},
                                   {"language": "typescript", "file": "src/price.ts", "line": 1, "scope": None,
                                    "call": {"kind": "function", "name": "number_format"}}])}
    context = RevisionContext.from_directory(tmp_path, facts_loader=lambda language: facts.get(language))
    rows = localization_checks._locale_blind(context)
    assert [(row["file"], row["line"], row["rule"]) for row in rows] == [
        ("app/Money.php", 3, "localization-locale-blind-number"), ("src/price.ts", 1, "localization-locale-blind-number")]


def test_high_branching_comes_from_chunk_cyclomatic():
    from code_quality.service import high_branching_findings

    chunks = [{"node_type": "method", "file_path": "src/Big.php", "cyclomatic": 60},
              {"node_type": "function", "file_path": "src/Big.php", "cyclomatic": 43},
              {"node_type": "class", "file_path": "src/Big.php", "cyclomatic": 500},     # classes are not counted
              {"node_type": "method", "file_path": "src/Small.php", "cyclomatic": 101}]
    rows = high_branching_findings(chunks)
    assert [(row["file"], row["rule"]) for row in rows] == [("src/Big.php", "high-branching")]
    assert "101 decision points" in rows[0]["message"]


def test_category_excerpts_are_anchored_on_producer_signals():
    import io
    import zipfile

    from agent.core.records import ReachabilityModelRecord
    from code_quality.category_context import build_category_context

    files = {"src/A.php": "\n".join(f"// a{n}" for n in range(1, 60)), "src/B.php": "\n".join(f"// b{n}" for n in range(1, 60))}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    chunks = [
        {"node_type": "method", "fq_symbol_name": "A::query", "file_path": "src/A.php", "start_line": 40, "cyclomatic": 3,
         "max_nesting": 1, "loc": 5, "throws": []},
        {"node_type": "method", "fq_symbol_name": "B::calc", "file_path": "src/B.php", "start_line": 20, "cyclomatic": 9,
         "max_nesting": 4, "loc": 30, "throws": ["DomainException"]},
    ]
    sites = [{"language": "php", "file": "src/A.php", "line": 42, "scope": "A::query",
              "call": {"kind": "function", "name": "exec"}}]
    models = [ReachabilityModelRecord.of("php", "flow", "sink", call={"kind": "function", "name": "exec"})]
    summary, evidence = build_category_context(
        "pizza", "rev_0123456789abcdef0123456789abcdef", buffer.getvalue(), list(files),
        ["security", "maintainability", "performance", "reliability"],
        max_file_bytes=1_000_000, max_scan_bytes=10_000_000, chunks=chunks, sites=sites, models=models)
    by_category = {row["category"]: row for row in evidence}
    assert by_category["security"]["file"] == "src/A.php" and "// a40" in by_category["security"]["context_snippet"]
    for category in ("maintainability", "performance", "reliability"):
        assert by_category[category]["file"] == "src/B.php" and "// b20" in by_category[category]["context_snippet"]
    assert summary["status"] == "available" and summary["anchored_on_chunks"] == 4
    assert all(row["rule"] == "local-category-context-2" for row in evidence)
