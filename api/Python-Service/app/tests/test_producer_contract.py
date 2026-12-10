"""Producer contract, validator, runner isolation and worker-or-API choice.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 5-10, 14-15.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest

from producers.contract import (OutputRejected, ProducerLimits, ProducerSpec, Unparsed, canonical, preferred,
                                validate_records)
from producers.location import choose_location
from producers.runner import Limits, RunnerError, run_native


def _spec(**overrides) -> ProducerSpec:
    values = dict(producer="demo", version="1", kind="native-in-process", tier="syntax", language="python",
                  schemas=("demo-1",), suffixes=(".py",), limits=ProducerLimits(output_bytes=10_000))
    values.update(overrides)
    return ProducerSpec(**values)


LINES = {"src/a.py": 20, "src/b.py": 5}


def test_spec_rejects_unknown_kind_and_tier():
    with pytest.raises(ValueError):
        _spec(kind="regex")
    with pytest.raises(ValueError):
        _spec(tier="fuzzy")


def test_valid_output_comes_back_in_canonical_order():
    records = [{"file": "src/b.py", "start_line": 2, "end_line": 3, "name": "z"},
               {"file": "src/a.py", "start_line": 9, "end_line": 12, "name": "b"},
               {"file": "src/a.py", "start_line": 1, "end_line": 4, "name": "a"}]
    out = validate_records(_spec(), "demo-1", records, line_counts=LINES)
    assert [(r["file"], r["start_line"]) for r in out] == [("src/a.py", 1), ("src/a.py", 9), ("src/b.py", 2)]
    assert canonical(list(reversed(records))) == out


@pytest.mark.parametrize("schema, records, needle", [
    ("other-1", [], "schema"),
    ("demo-1", [{"file": "src/c.py", "start_line": 1}], "not an inventoried file"),
    ("demo-1", [{"file": "../etc/passwd", "start_line": 1}], "not an inventoried file"),
    ("demo-1", [{"file": "src/b.py", "start_line": 4, "end_line": 9}], "outside"),
    ("demo-1", [{"file": "src/b.py", "start_line": 0}], "outside"),
    ("demo-1", [{"file": "src/b.py", "start_line": "1"}], "non-integer"),
    ("demo-1", [{"name": "x"}], "names no file"),
    ("demo-1", [{"file": "src/a.py", "start_line": 1, "code": "x" * 20_000}], "byte limit"),
])
def test_one_bad_record_rejects_the_whole_output(schema, records, needle):
    good = {"file": "src/a.py", "start_line": 1, "end_line": 2}
    with pytest.raises(OutputRejected) as caught:
        validate_records(_spec(), schema, [good, *records], line_counts=LINES)
    assert needle in str(caught.value)
    assert caught.value.rejection.producer == "demo"


def test_excluded_paths_are_rejected():
    with pytest.raises(OutputRejected):
        validate_records(_spec(), "demo-1", [{"file": "src/a.py", "line": 1}], line_counts=LINES,
                         excluded=["src/a.py"])


def test_preference_is_semantic_then_kind():
    syntax = _spec(producer="tree", kind="tree-sitter")
    in_process = _spec(producer="ast")
    semantic = _spec(producer="cli", kind="native-process", tier="semantic")
    assert preferred([syntax, in_process, semantic]).producer == "cli"
    assert preferred([syntax, in_process]).producer == "ast"
    assert preferred([]) is None


def test_unparsed_keeps_counts_and_at_most_100_examples():
    unparsed = Unparsed()
    for index in range(150):
        unparsed.add("parse_error", {"file": f"f{index}.py"})
    assert unparsed.as_dict()["counts"] == {"parse_error": 150}
    assert len(unparsed.as_dict()["examples"]) == 100


@pytest.mark.skipif(os.name != "posix", reason="process-group sandbox is POSIX only")
def test_runner_does_not_pass_host_environment(monkeypatch):
    monkeypatch.setenv("PRODUCER_TEST_SECRET", "leak")
    result = run_native([sys.executable, "-c", "import os, json; print(json.dumps(dict(os.environ)))"],
                        limits=Limits(timeout_seconds=30, output_bytes=1_000_000, memory_bytes=None))
    import json
    env = json.loads(result.stdout)
    assert "PRODUCER_TEST_SECRET" not in env
    assert Path(env["HOME"]).name == "home"
    assert env["XDG_CONFIG_HOME"].startswith(env["HOME"])
    assert set(env) <= {"PATH", "LANG", "LC_ALL", "HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                        "XDG_DATA_HOME", "XDG_STATE_HOME", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


@pytest.mark.skipif(os.name != "posix", reason="process-group sandbox is POSIX only")
def test_runner_kills_on_timeout():
    with pytest.raises(RunnerError) as caught:
        run_native([sys.executable, "-c", "import time; time.sleep(30)"],
                   limits=Limits(timeout_seconds=0.5, output_bytes=1_000, memory_bytes=None))
    assert caught.value.kind == "timeout"


@pytest.mark.skipif(os.name != "posix", reason="process-group sandbox is POSIX only")
def test_runner_caps_output():
    with pytest.raises(RunnerError) as caught:
        run_native([sys.executable, "-c", "import sys; sys.stdout.write('x' * 100_000)"],
                   limits=Limits(timeout_seconds=30, output_bytes=1_000, memory_bytes=None))
    assert caught.value.kind == "output_limit"


def test_runner_reports_a_missing_program():
    with pytest.raises(RunnerError) as caught:
        run_native(["/nonexistent/producer"], limits=Limits(timeout_seconds=5, output_bytes=1_000))
    assert caught.value.kind == "start"


READY = {"producers": {"php-cli": {"version": "4", "status": "ready"}}}


@pytest.mark.parametrize("caps, local, configured, ran_on, reason", [
    (READY, "4", True, "worker", ""),
    (READY, "5", True, "api", "differs"),
    ({"producers": {"php-cli": {"version": "4", "status": "disabled"}}}, "4", True, "api", "disabled"),
    ({"analyzers": {}}, "4", True, "api", "does not offer"),
    (None, "4", True, "api", "does not offer"),
    (READY, "4", False, "api", ""),
    (READY, None, True, "unavailable", "no php-cli installed"),
    ({}, None, False, "unavailable", "not installed"),
])
def test_worker_is_used_only_on_an_exact_version_match(caps, local, configured, ran_on, reason):
    location = choose_location("php-cli", local, caps, worker_configured=configured)
    assert location.ran_on == ran_on
    assert reason in location.reason


def test_provenance_rows_per_language_and_category():
    from producers.provenance import Provenance, comparison_key

    cli = _spec(producer="php-cli", kind="native-process", tier="semantic", language="php", schemas=("php-facts-3",))
    ast_spec = _spec(producer="python-ast")
    provenance = Provenance({"php-cli": cli, "python-ast": ast_spec})
    provenance.add_chunks("clean_code", [{"language": "php", "origin": "php-parser"},
                                         {"language": "python"}, {"language": "php"}])
    provenance.add("security", "scip", "php", ran_on="worker")
    provenance.add("security", "regex-guess", "php")          # unknown origins are ignored
    rows = provenance.producers()
    assert [(r["language"], r["category"], r["producer"], r["tier"]) for r in rows] == [
        ("php", "clean_code", "php-cli", "semantic"), ("php", "security", "scip", "semantic"),
        ("python", "clean_code", "python-ast", "syntax")]
    assert provenance.syntax_only("clean_code", "python") and not provenance.syntax_only("clean_code", "php")
    # Where a producer ran never enters the comparison key (spec rule 15).
    moved = Provenance({"php-cli": cli})
    moved.add("security", "scip", "php", ran_on="api")
    assert comparison_key(moved.producers())["security"] == comparison_key(rows)["security"]


def test_registered_specs_include_the_php_cli():
    from producers.provenance import registered_specs

    assert registered_specs()["php-cli"].tier == "semantic"
