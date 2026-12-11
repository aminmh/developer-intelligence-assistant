"""The ts-facts Node producer: registration, sandboxed run, indexing, design units and flow sites.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 5, 10-18 and 22-27.
Tests that run Node skip when ts-facts is not installed (the API image installs it at /opt/ts-facts).
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from infra import ts_facts

FIXTURE = Path(__file__).resolve().parents[2] / "node" / "ts-facts" / "test" / "fixtures" / "app"
needs_node = pytest.mark.skipif(not ts_facts.installed(), reason="ts-facts is not installed")


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "app"
    shutil.copytree(FIXTURE, root)
    # A planted package that must never be read (rule 11).
    planted = root / "node_modules" / "pg"
    planted.mkdir(parents=True)
    (planted / "index.d.ts").write_text("export declare class Pool { evil: true }\n")
    return root


def test_plugin_registers_ts_facts_before_the_tree_sitter_fallback():
    from agent.plugins.languages.typescript import TypeScriptLanguagePlugin

    specs = TypeScriptLanguagePlugin().producers()
    facts = [spec for spec in specs if spec.producer == "ts-facts"]
    assert {spec.language for spec in facts} == {"javascript", "typescript", "vue"}
    assert all(spec.tier == "semantic" and spec.kind == "native-process" for spec in facts)
    assert all(spec.metric_profile == "typescript-1" and "resolved_types" in spec.metric_fields for spec in facts)
    fallback = next(spec for spec in specs if spec.producer == "js-ts-index")
    assert min(facts, key=lambda spec: spec.preference()).preference() < fallback.preference()


@pytest.mark.parametrize(("major", "flag"), [(24, "--permission"), (22, "--experimental-permission"), (18, None)])
def test_node_runs_under_the_permission_model_where_supported(major, flag):
    command = ts_facts.command(Path("/rev"), "node", Path("/opt/ts-facts"), major)
    assert command[-3:] == ["/opt/ts-facts/src/cli.mjs", "--root", "/rev"] or command[-2:] == ["--root", "/rev"]
    if flag is None:
        assert not any(part.startswith("--allow") or "permission" in part for part in command)
        return
    assert flag in command
    assert "--allow-fs-read=/rev" in command and "--allow-fs-read=/opt/ts-facts" in command
    # Writes, child processes, workers and addons stay denied.
    assert not any(part.startswith(("--allow-fs-write", "--allow-child-process", "--allow-worker", "--allow-addons"))
                   for part in command)


def test_sites_carry_each_file_s_language():
    facts = ts_facts.TsFacts({"schema": ts_facts.TS_FACTS_FACTS_SCHEMA, "files": [
        {"path": "src/a.vue", "calls": [{"kind": "function", "name": "eval", "line": 3, "scope": "m\\f"}], "inputs": []},
        {"path": "src/b.js", "calls": [], "inputs": [{"kind": "platform_property", "name": "Document.cookie",
                                                      "line": 2, "scope": None}]},
    ]})
    sites = facts.sites()
    assert [(site["language"], site["file"]) for site in sites] == [("vue", "src/a.vue"), ("javascript", "src/b.js")]
    assert sites[0]["call"]["name"] == "eval" and sites[1]["input"]["name"] == "Document.cookie"


def test_without_ts_facts_the_tree_sitter_producer_keeps_every_file(app, monkeypatch):
    from index.producer_pass import run_producers

    def unavailable(_root):
        raise ts_facts.TsFactsUnavailable("ts-facts is not installed (no Node runtime or package).")

    monkeypatch.setattr(ts_facts, "run", unavailable)
    # Strict (Git snapshot) indexing falls back too: a missing producer is not a failed parse.
    result = run_producers(str(app), strict=True)
    assert {chunk["producer"] for chunk in result.chunks} == {"js-ts-index"}
    failed = next(row for row in result.producers if row["producer"] == "ts-facts")
    assert failed["status"] == "failed" and "not installed" in failed["reason"]
    assert result.languages["typescript"]["producer"] == "js-ts-index"


@needs_node
def test_ts_facts_output_is_deterministic_and_never_reads_node_modules(app):
    first, second = ts_facts.run(app), ts_facts.run(app)
    assert first == second
    assert {item["module"] for item in first["unresolved_imports"]["examples"]} == {"axios", "pg", "vue"}
    assert all("node_modules" not in chunk["file"] for chunk in first["chunks"])


@needs_node
def test_indexing_prefers_ts_facts_and_keeps_vue_templates_from_tree_sitter(app):
    from index.producer_pass import run_producers

    result = run_producers(str(app))
    by_file: dict[str, set[str]] = {}
    for chunk in result.chunks:
        by_file.setdefault(chunk["file"], set()).add(chunk["producer"])
    assert by_file["src/repo.ts"] == {"ts-facts"}
    assert by_file["src/main.js"] == {"ts-facts"}
    # The template comes from js-ts-index, the script from ts-facts.
    assert by_file["src/App.vue"] == {"ts-facts", "js-ts-index"}
    template = [c for c in result.chunks if c["file"] == "src/App.vue" and c["producer"] == "js-ts-index"]
    assert template and all(chunk["origin"] == "markup" for chunk in template)
    assert result.languages["typescript"]["producer"] == "ts-facts"
    assert result.languages["javascript"]["producer"] == "ts-facts"
    method = next(c for c in result.chunks if c.get("fq_symbol_name", "").endswith("OrderRepository::load"))
    assert method["tier"] == "semantic" and method["metric_profile"] == "typescript-1"


@needs_node
def test_ts_facts_units_score_with_plugin_vocabulary_and_supply_every_rule(app):
    from agent.core.capability import Capability
    from agent.plugins.languages.typescript import TypeScriptLanguagePlugin
    from code_quality.design_metrics import build_units, load_rubric, unavailable_rules, vocabulary_from_records
    from index.producer_pass import run_producers

    chunks = run_producers(str(app)).chunks
    rubric, _ = load_rubric()
    vocabulary = vocabulary_from_records(TypeScriptLanguagePlugin().provide(Capability.DESIGN_VOCABULARY, None))
    units = build_units(chunks, rubric, vocabulary)
    assert [unit["language"] for unit in units] == ["typescript"]
    unit = units[0]
    assert unit["metric_profile"] == "typescript-1"
    assert unit["metrics"]["infrastructure_instantiations"] == 1   # new Pool() from "pg"
    assert unit["metrics"]["method_count"] == 3                    # constructor, save, load
    assert unavailable_rules(units, rubric) == []


@needs_node
def test_browser_inputs_and_dom_sinks_match_the_plugin_models(app):
    from agent.plugins.languages.typescript.plugin import reachability_models
    from code_quality.flow_tracing import _matches

    sites = ts_facts.TsFacts(ts_facts.run(app)["facts"]).sites()
    models = reachability_models()

    def matched(role):
        return {(site["file"], site.get("call", {}).get("name") or site.get("input", {}).get("name"))
                for site in sites for model in models
                if model.role == role and model.language == site["language"] and _matches(model.match_dict(), site)}

    assert matched("source") == {("src/App.vue", "Location.search"), ("src/main.js", "Document.cookie")}
    assert matched("sink") == {("src/App.vue", "write"), ("src/App.vue", "eval"), ("src/main.js", "innerHTML")}


def test_worker_advertises_ts_facts_with_its_version(monkeypatch):
    import importlib.util

    worker_path = Path(__file__).resolve().parents[3] / "analyzer-worker" / "worker.py"
    if not worker_path.is_file():
        pytest.skip("analyzer-worker sources are not mounted")
    spec = importlib.util.spec_from_file_location("analyzer_worker_for_test", worker_path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 — the worker needs its own dependencies
        pytest.skip(f"worker module not importable here: {exc}")
    monkeypatch.setattr(ts_facts, "installed", lambda: True)
    producers = module._producer_capabilities()
    assert producers["ts-facts"] == {"version": "ts-facts-1", "languages": ["javascript", "typescript", "vue"],
                                     "status": "ready", "reason": None}
