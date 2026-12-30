"""The faster server that PHP index runs try first (phrost), and phpactor taking over when it fails."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

import lsp.indexer as indexer
from lsp import registry as live
from lsp.adapters.phrost import Adapter
from lsp.client import LspConnectionError
from lsp.indexer import IndexLimits
from tests.test_lsp_indexer import FakeServer, _default_refs, _write_project

NAME = "phrost 0.1.6"
DONE = {"status": "complete", "definitions": [], "references": []}


@pytest.fixture
def runs(monkeypatch):
    """Index runs with their server ("phrost" or "phpactor"); ``runs.answers`` gives each server's result."""
    class Runs(list):
        answers: dict = {}

    seen = Runs()
    seen.answers = {}
    monkeypatch.setattr("shutil.which", lambda name: name)

    def run(root, adapter, argv, language, limits, previous=None, **kwargs):
        server = "phrost" if isinstance(adapter, Adapter) else "phpactor"
        seen.append({"server": server, "argv": argv, "limits": limits, "previous": previous, **kwargs})
        return {**DONE, "reuse": {"files": {}, "queried": [], "references": []}, **seen.answers.get(server, {})}

    monkeypatch.setattr(indexer, "index_workspace", run)
    return seen


def test_phrost_runs_first_without_network(runs):
    out = live.index_workspace("php", "/nowhere")
    assert [run["server"] for run in runs] == ["phrost"] and out["reuse"]["server"] == NAME
    assert runs[0]["argv"][1:] == ["-I", str(Path(indexer.__file__).with_name("no_network.py")),
                                   "/usr/local/bin/phrost", "serve"]
    limits = runs[0]["limits"]
    assert (limits.servers, limits.max_failures, limits.skip_reference_names) == (1, 50, frozenset())


def test_phpactor_takes_over_when_phrost_fails(runs):
    runs.answers["phrost"] = {"status": "unavailable", "reason": "it crashed"}
    state = {"server": NAME, "files": {"a.php": "0" * 64}, "queried": []}
    out = live.index_workspace("php", "/nowhere", previous=state, spent=100.0)
    assert [run["server"] for run in runs] == ["phrost", "phpactor"] and out["status"] == "complete"
    assert runs[1]["previous"] is state, "what phrost answered for unchanged files is kept"
    assert runs[1]["spent"] >= 100.0 and "server" not in out["reuse"]
    assert "run" in runs[1]["limits"].skip_reference_names and runs[1]["limits"].max_failures == 0


def test_a_stopped_run_is_not_a_failure(runs):
    runs.answers["phrost"] = {"status": "unavailable", "stopped": True}
    live.index_workspace("php", "/nowhere")
    assert [run["server"] for run in runs] == ["phrost"]


@pytest.mark.parametrize("server, used", [(NAME, True), ("phrost 0.1.5", False), (None, False)])
def test_phrost_builds_only_on_its_own_answers(runs, server, used):
    state = {"files": {}, "queried": [], **({"server": server} if server else {})}
    live.index_workspace("php", "/nowhere", previous=state)
    assert runs[0]["previous"] is (state if used else None)


@pytest.mark.parametrize("off", ["setting", "not installed"])
def test_phpactor_runs_alone_without_phrost(runs, monkeypatch, off):
    if off == "setting":
        monkeypatch.setenv("LSP_INDEX_PHP_PHROST", "false")
    else:
        monkeypatch.setattr("shutil.which", lambda name: None)
    live.index_workspace("php", "/nowhere")
    assert [run["server"] for run in runs] == ["phpactor"]


# --- the driver with a server that reads the project first, or that stops answering --------------------


def _index(root, factory, **limits):
    FakeServer.instances.clear()
    return indexer.index_workspace(str(root), Adapter(), ["phrost", "serve"], "php", IndexLimits(**limits),
                                   client_factory=factory)


def test_the_run_waits_until_the_server_has_read_the_project(tmp_path):
    _write_project(tmp_path)

    class Busy(FakeServer):
        refusals = 3

        def document_symbols(self, uri, timeout=None):
            if self.refusals:
                self.refusals -= 1
                raise LspConnectionError("textDocument/documentSymbol failed: phrost is still indexing this project")
            return super().document_symbols(uri, timeout)

    out = _index(tmp_path, lambda **kw: Busy(tmp_path, references=_default_refs(tmp_path), **kw))
    assert out["status"] == "complete" and out["stats"]["request_errors"] == 0
    assert out["stats"]["files"] == 3 and out["references"]


def test_a_server_that_stops_answering_fails_the_run(tmp_path):
    _write_project(tmp_path)
    broken = {("GreetAction.php", line): LspConnectionError("gone") for line in (4, 6, 11)}
    out = _index(tmp_path, lambda **kw: FakeServer(tmp_path, references=broken, **kw), max_failures=3)
    assert out["status"] == "unavailable" and "3 requests in a row" in out["reason"] and not out["stopped"]
    assert "reuse" not in out
    out = _index(tmp_path, lambda **kw: FakeServer(tmp_path, references=broken, **kw), max_failures=4)
    assert out["status"] == "partial", "an answer in between starts the count again"


def test_a_class_without_a_name_belongs_to_the_function_around_it(tmp_path):
    _write_project(tmp_path)

    def symbol(name, kind, line, end, *children):
        return {"name": name, "kind": kind, "range": {"start": {"line": line, "character": 0}, "end": {"line": end, "character": 9}},
                "selectionRange": {"start": {"line": line, "character": 4}, "end": {"line": line, "character": 9}},
                "children": list(children)}

    symbols = {"GreetController.php": [
        symbol("GreetController", 5, 8, 16, symbol("show", 6, 10, 15)),
        symbol("class@anonymous", 5, 11, 14, symbol("run", 6, 12, 13))]}
    out = _index(tmp_path, lambda **kw: FakeServer(tmp_path, references=_default_refs(tmp_path), symbols=symbols, **kw))
    assert out["status"] == "complete" and "@" not in str(out["definitions"]) + str(out["references"])
    calls = [r["scope"] for r in out["references"] if r["to_member"] == "execute"]
    assert calls and all(scope.endswith("GreetController::show") for scope in calls)


# --- the program and its isolation ---------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "linux", reason="seccomp is a Linux feature")
def test_the_launcher_refuses_network_sockets():
    code = ("import socket\n"
            "for family in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX):\n"
            "    try:\n        socket.socket(family).close(); print('open')\n"
            "    except PermissionError:\n        print('refused')\n")
    launcher = str(Path(indexer.__file__).with_name("no_network.py"))
    out = subprocess.run([sys.executable, "-I", launcher, sys.executable, "-c", code], capture_output=True, text=True)
    assert out.stdout.split() == ["refused", "refused", "open"], out.stderr


def test_the_images_install_the_configured_version():
    service = Path(__file__).resolve().parents[2]
    images = [path for path in (service / "Dockerfile", service.parent / "analyzer-worker/Dockerfile") if path.exists()]
    if not images:
        pytest.skip("only the app folder is here")
    for path in images:
        assert re.search(r"^ARG PHROST_VERSION=(\S+)$", path.read_text(), re.M)[1] == live.index_config("php")["first"]["version"]
