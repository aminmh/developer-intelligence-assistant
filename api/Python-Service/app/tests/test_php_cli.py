from __future__ import annotations

import pytest

from infra.php_cli import PhpCli, PhpCliError, _decode_json_array, producer_spec
from producers.runner import RunnerError, RunResult


def _result(command, returncode, stdout="", stderr=""):
    return RunResult(command=tuple(command), returncode=returncode, stdout=stdout.encode(), stderr=stderr.encode())


def test_decode_json_array_accepts_clean_and_prefixed_output():
    assert _decode_json_array('[{"chunk_id":"1"}]') == [{"chunk_id": "1"}]
    assert _decode_json_array("warning\n[{\"chunk_id\":\"1\"}]\n") == [{"chunk_id": "1"}]
    assert _decode_json_array("not-json") is None


def test_code_parse_accepts_partial_exit_code(monkeypatch):
    def fake_run(*args, **kwargs):
        return _result(args[0], 2, '[{"chunk_id":"1"}]', "partial")

    monkeypatch.setattr("infra.php_cli.run_native", fake_run)
    result = PhpCli("/php").code_parse("/workspace")
    assert result == [{"chunk_id": "1"}]


def test_code_parse_reports_nonzero_process(monkeypatch):
    def fake_run(*args, **kwargs):
        return _result(args[0], 7, "", "boom")

    monkeypatch.setattr("infra.php_cli.run_native", fake_run)
    with pytest.raises(PhpCliError, match="boom"):
        PhpCli("/php").code_parse("/workspace")


def test_inspect_index_decodes_definitions_and_references(monkeypatch):
    def fake_run(*args, **kwargs):
        return _result(args[0], 0, '{"definitions":[{"fqn":"App\\\\CommentService"}],"references":[{"kind":"new"}]}')

    monkeypatch.setattr("infra.php_cli.run_native", fake_run)
    result = PhpCli("/php").inspect_index("/workspace", exclude=["tests"])

    assert result["definitions"][0]["fqn"] == "App\\CommentService"
    # The parser's export names its producer, so the symbol graph can rank edges (scip > lsp > parser).
    assert result["references"] == [{"kind": "new", "origin": "php-parser"}]
    assert result["definitions"][0]["origin"] == "php-parser"


def test_run_translates_start_and_timeout_errors(monkeypatch):
    def missing(*args, **kwargs):
        raise RunnerError("start", "could not start: missing php")

    monkeypatch.setattr("infra.php_cli.run_native", missing)
    with pytest.raises(PhpCliError, match="could not start"):
        PhpCli("/php").run("code-parse", [], timeout=1)

    def timed_out(*args, **kwargs):
        raise RunnerError("timeout", "exceeded its 1 second time limit")

    monkeypatch.setattr("infra.php_cli.run_native", timed_out)
    with pytest.raises(PhpCliError, match="timed out"):
        PhpCli("/php").run("code-parse", [], timeout=1)


def test_run_reports_output_over_the_limit(monkeypatch):
    def too_big(*args, **kwargs):
        raise RunnerError("output_limit", "output reached its limit")

    monkeypatch.setattr("infra.php_cli.run_native", too_big)
    with pytest.raises(PhpCliError, match="output exceeded"):
        PhpCli("/php").run("code-parse", [], timeout=1)


def test_run_uses_the_sandbox_limits(monkeypatch):
    seen = {}

    def fake_run(command, *, limits, **kwargs):
        seen["command"], seen["limits"] = command, limits
        return _result(command, 0, "[]")

    monkeypatch.setattr("infra.php_cli.run_native", fake_run)
    PhpCli("/php").run("code-parse", ["--path", "/w"], timeout=12)
    assert seen["command"] == ("/php/bin/code-parse", "--path", "/w")
    assert seen["limits"].timeout_seconds == 12
    assert seen["limits"].memory_bytes and seen["limits"].output_bytes


def test_producer_spec_declares_the_php_cli():
    spec = producer_spec()
    assert (spec.producer, spec.kind, spec.tier, spec.language) == ("php-cli", "native-process", "semantic", "php")
    assert "php-facts-3" in spec.schemas and spec.metric_profile == "php-1"
    assert spec.reads("app/Models/User.php") and not spec.reads("resources/js/app.ts")
