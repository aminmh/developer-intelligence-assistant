"""Index-time LSP symbol driver (lsp/indexer.py) with a scripted fake server.

Contract: external-analyzer spec clauses 32-37 and failure clause 8;
decision: language-servers-feed-the-symbol-graph-at-index-time.adr.md.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from lsp.adapters.php import Adapter
from lsp.client import LspConnectionError, LspTimeoutError
from lsp.indexer import IndexLimits, auto_servers, index_workspace, isolated_env, source_files

ACTION = """<?php

namespace App\\Actions;

class GreetAction
{
    public function execute(string $name): string
    {
        return $this->format($name);
    }

    private function format(string $name): string
    {
        return "Hi " . $name;
    }
}
"""

CONTROLLER = """<?php

namespace App\\Http;

use App\\Actions\\GreetAction;

class GreetController
{
    use Responds;

    public function show(GreetAction $action): string
    {
        return $action->execute('x') . OtherAction::execute();
    }
}
"""

TRAIT = """<?php

namespace App\\Http;

trait Responds
{
}
"""


def _rng(line, start, end):
    return {"start": {"line": line, "character": start}, "end": {"line": line, "character": end}}


def _sym(name, kind, line, start, end, first, last, children=()):
    return {"name": name, "kind": kind, "range": {"start": {"line": first, "character": 0},
                                                  "end": {"line": last, "character": 1}},
            "selectionRange": _rng(line, start, end), "children": list(children)}


def _write_project(root: Path) -> None:
    (root / "app/Actions").mkdir(parents=True)
    (root / "app/Http").mkdir(parents=True)
    (root / "vendor/pkg").mkdir(parents=True)
    (root / "app/Actions/GreetAction.php").write_text(ACTION)
    (root / "app/Http/GreetController.php").write_text(CONTROLLER)
    (root / "app/Http/Responds.php").write_text(TRAIT)
    (root / "vendor/pkg/Lib.php").write_text("<?php class Lib {}\n")


class FakeServer:
    """Scripted language server; one instance per index run."""

    instances: list["FakeServer"] = []

    def __init__(self, root: Path, *, references=None, implementations=None, capabilities=None,
                 fail_start=False, fail_extra=False, delay=0.0, tick=None, definitions=None, symbols=None,
                 **kwargs):
        self.root = root
        self.kwargs = kwargs
        self.opened: list[str] = []
        self.open_now: set[str] = set()
        self.ref_calls: list[tuple] = []
        self._references = references or {}
        self._implementations = implementations or {}
        self._capabilities = capabilities if capabilities is not None else {
            "documentSymbolProvider": True, "referencesProvider": True, "implementationProvider": True}
        self.fail_start = fail_start or (fail_extra and len(FakeServer.instances) > 0)
        self.delay = delay
        self.tick = tick  # called with (key, timeout) on every references request, to drive a fake clock
        self.shut = False
        self._definitions = definitions or {}  # (file, 0-based line, character) -> locations
        self._symbols = symbols or {}  # file name -> documentSymbol items, replacing the defaults
        self.def_calls: list[tuple] = []
        FakeServer.instances.append(self)

    def uri(self, rel):
        return (self.root / rel).as_uri()

    def start(self):
        if self.fail_start:
            raise LspConnectionError("boom")
        return self._capabilities

    def supports(self, name):
        return bool(self._capabilities.get(f"{name}Provider"))

    def open_document(self, uri, text):
        self.opened.append(uri)
        self.open_now.add(uri)

    def close_document(self, uri):
        self.open_now.discard(uri)

    def document_symbols(self, uri, timeout=None):
        if uri.rsplit("/", 1)[-1] in self._symbols:
            return self._symbols[uri.rsplit("/", 1)[-1]]
        if uri.endswith("GreetAction.php"):
            return [_sym("GreetAction", 5, 4, 6, 17, 4, 15, [
                _sym("execute", 6, 6, 20, 27, 6, 9),
                _sym("format", 6, 11, 21, 27, 11, 14),
            ])]
        if uri.endswith("GreetController.php"):
            return [_sym("GreetController", 5, 6, 6, 21, 6, 14, [
                _sym("show", 6, 10, 20, 24, 10, 13),
            ])]
        if uri.endswith("Responds.php"):
            return [_sym("Responds", 5, 4, 6, 14, 4, 6)]
        return []

    def references(self, uri, line, character, timeout=None):
        assert uri in self.open_now, "references asked for a document that is not open"
        self.ref_calls.append((uri.rsplit("/", 1)[-1], line))
        if self.delay:
            import time
            time.sleep(self.delay)
        if self.tick:
            self.tick((uri.rsplit("/", 1)[-1], line), timeout)
        found = self._references.get((uri.rsplit("/", 1)[-1], line))
        if callable(found):  # answers depending on the timeout it was given
            found = found(timeout)
        if isinstance(found, Exception):
            raise found
        return found or []

    def definition(self, uri, line, character, timeout=None):
        assert uri in self.open_now, "definition asked for a document that is not open"
        self.def_calls.append((uri.rsplit("/", 1)[-1], line, character))
        found = self._definitions.get((uri.rsplit("/", 1)[-1], line, character))
        if isinstance(found, Exception):
            raise found
        return found or []

    def implementations(self, uri, line, character, timeout=None):
        assert uri in self.open_now
        return self._implementations.get((uri.rsplit("/", 1)[-1], line), [])

    def shutdown(self):
        self.shut = True


class NoPrepare(Adapter):
    def prepare_argv(self, server_argv, settings):
        return None


def _run(root: Path, limits=None, adapter=None, previous=None, control=None, spent=0.0, **server):
    FakeServer.instances.clear()
    factory = lambda **kw: FakeServer(root, **server, **kw)  # noqa: E731
    extra = {"previous": previous} if previous is not None else {}
    return index_workspace(str(root), adapter or NoPrepare(), ["php", "phpactor", "language-server"], "php",
                           limits or IndexLimits(), client_factory=factory, control=control, spent=spent, **extra)


def _default_refs(root: Path):
    controller = (root / "app/Http/GreetController.php").as_uri()
    action = (root / "app/Actions/GreetAction.php").as_uri()
    return {
        # GreetAction::execute (0-based line 6): one real call; one hit on `OtherAction` (deep search
        # returning another symbol); one location outside the revision.
        ("GreetAction.php", 6): [{"uri": controller, "range": _rng(12, 24, 31)},
                                 {"uri": controller, "range": _rng(12, 39, 50)},
                                 {"uri": "file:///elsewhere/Lib.php", "range": _rng(1, 0, 7)}],
        # GreetAction::format: called from execute.
        ("GreetAction.php", 11): [{"uri": action, "range": _rng(8, 22, 28)}],
        # GreetAction class: the `use` import (no enclosing method) and the type hint in show().
        ("GreetAction.php", 4): [{"uri": controller, "range": _rng(4, 16, 27)},
                                 {"uri": controller, "range": _rng(10, 25, 36)}],
    }


def test_definitions_are_qualified_with_namespace_and_origin(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, references=_default_refs(tmp_path))
    defs = {d["fqn"]: d for d in result["definitions"]}
    assert result["status"] == "complete"
    assert defs["App\\Actions\\GreetAction::execute"] == {
        "kind": "method", "name": "execute", "fqn": "App\\Actions\\GreetAction::execute",
        "owner": "App\\Actions\\GreetAction", "file": "app/Actions/GreetAction.php",
        "line": 7, "end_line": 10, "origin": "lsp"}
    assert defs["App\\Http\\Responds"]["kind"] == "trait"  # declared as trait, reported as class


def test_references_become_call_edges_from_enclosing_method(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, references=_default_refs(tmp_path))
    edges = {(r["scope"], r["kind"], r["to_fqn"], r["to_member"], r["line"]) for r in result["references"]}
    assert ("App\\Http\\GreetController::show", "method_call", "App\\Actions\\GreetAction", "execute", 13) in edges
    assert ("App\\Actions\\GreetAction::execute", "method_call", "App\\Actions\\GreetAction", "format", 9) in edges
    assert ("App\\Http\\GreetController::show", "class_reference", "App\\Actions\\GreetAction", None, 11) in edges
    assert all(r["origin"] == "lsp" for r in result["references"])


def test_use_sites_that_name_another_symbol_are_dropped(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, references=_default_refs(tmp_path))
    lines = [r["line"] for r in result["references"] if r["to_member"] == "execute"]
    assert lines == [13]
    assert result["stats"]["name_mismatch"] == 1


def test_locations_outside_root_and_outside_methods_are_dropped(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, references=_default_refs(tmp_path))
    assert result["stats"]["outside_root"] == 1
    assert result["stats"]["unscoped"] == 1  # the `use` import line
    assert not any(r["line"] == 5 for r in result["references"])


ROUTES = """<?php

use App\\Actions\\GreetAction;

Route::get('/', function () {
    return (new GreetAction())->execute('x');
});
$kind = GreetAction::class;
"""


def test_calls_outside_functions_belong_to_the_file(tmp_path):
    _write_project(tmp_path)
    (tmp_path / "routes").mkdir()
    (tmp_path / "routes/web.php").write_text(ROUTES)
    routes = (tmp_path / "routes/web.php").as_uri()
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 6)].append({"uri": routes, "range": _rng(5, 32, 39)})
    refs[("GreetAction.php", 4)] += [{"uri": routes, "range": _rng(2, 16, 27)}, {"uri": routes, "range": _rng(7, 8, 19)}]
    result = _run(tmp_path, references=refs)
    outside = [(r["scope"], r["kind"], r["to_fqn"], r["to_member"], r["line"]) for r in result["references"] if r["file"] == "routes/web.php"]
    assert outside == [("file:routes/web.php", "method_call", "App\\Actions\\GreetAction", "execute", 6)]   # no import, no ::class
    assert not any(d["file"] == "routes/web.php" for d in result["definitions"])


def test_the_import_of_a_function_is_no_call(tmp_path):
    _write_project(tmp_path)
    (tmp_path / "helpers.php").write_text("<?php\nnamespace App;\nfunction greet() {}\n")
    (tmp_path / "main.php").write_text("<?php\nuse function App\\greet;\ngreet();\n")
    main = (tmp_path / "main.php").as_uri()
    result = _run(tmp_path, symbols={"helpers.php": [_sym("greet", 12, 2, 9, 14, 2, 2)]},
                  references={("helpers.php", 2): [{"uri": main, "range": _rng(1, 17, 22)}, {"uri": main, "range": _rng(2, 0, 5)}]})
    assert [(r["scope"], r["kind"], r["line"]) for r in result["references"]] == [("file:main.php", "function_call", 3)]


def test_the_reference_limit_is_a_setting(monkeypatch):
    from lsp.registry import LspRegistry, resolve_env

    config = Path(__file__).resolve().parents[1] / "config" / "lsps.yml"
    for value, expected in ((None, 100_000), ("250000", 250_000)):
        monkeypatch.delenv("LSP_INDEX_PHP_MAX_REFERENCES", raising=False)
        if value:
            monkeypatch.setenv("LSP_INDEX_PHP_MAX_REFERENCES", value)
        index = LspRegistry(str(config)).index_config("php")
        assert IndexLimits.from_config({key: resolve_env(item) for key, item in index.items()}).max_references == expected


def test_vendor_is_never_read(tmp_path):
    _write_project(tmp_path)
    files, truncated = source_files(tmp_path, [".php"], 100)
    assert not truncated
    assert [f.relative_to(tmp_path).as_posix() for f in files] == [
        "app/Actions/GreetAction.php", "app/Http/GreetController.php", "app/Http/Responds.php"]


def test_documents_are_open_during_requests_and_closed_after(tmp_path):
    _write_project(tmp_path)
    _run(tmp_path, references=_default_refs(tmp_path))
    server = FakeServer.instances[-1]
    assert server.open_now == set()
    assert server.shut


def test_skip_reference_names_are_not_requested(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, IndexLimits(skip_reference_names=frozenset({"execute"})),
                  references=_default_refs(tmp_path))
    assert ("GreetAction.php", 6) not in FakeServer.instances[-1].ref_calls
    assert result["stats"]["skipped_by_name"] == 1
    assert result["status"] == "complete"


def test_request_timeout_marks_coverage_partial(tmp_path):
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 11)] = LspTimeoutError("slow")
    result = _run(tmp_path, references=refs)
    assert result["status"] == "partial"
    assert "request_timeout" in result["limits_reached"]
    assert result["stats"]["request_timeouts"] == 1
    assert any(r["to_member"] == "execute" for r in result["references"])  # other edges kept


def test_reference_limit_marks_coverage_partial(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, IndexLimits(max_references=1), references=_default_refs(tmp_path))
    assert result["status"] == "partial"
    assert "max_references" in result["limits_reached"]
    assert len(result["references"]) == 1


def test_run_timeout_marks_coverage_partial(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, IndexLimits(run_timeout=0), references=_default_refs(tmp_path))
    assert result["status"] == "partial"
    assert "run_timeout" in result["limits_reached"]


def test_implementation_becomes_relation(tmp_path):
    _write_project(tmp_path)
    controller = (tmp_path / "app/Http/GreetController.php").as_uri()
    result = _run(tmp_path, references=_default_refs(tmp_path),
                  implementations={("Responds.php", 4): [{"uri": controller, "range": _rng(6, 6, 21)}]})
    defs = {d["fqn"]: d for d in result["definitions"]}
    assert defs["App\\Http\\GreetController"]["relations"] == [
        {"kind": "uses_trait", "target": "App\\Http\\Responds"}]


def test_server_that_cannot_start_reports_unavailable(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, fail_start=True)
    assert result["status"] == "unavailable"
    assert "could not start" in result["reason"]
    assert result["definitions"] == [] and result["references"] == []


def test_server_without_references_reports_unavailable(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, capabilities={"documentSymbolProvider": True})
    assert result["status"] == "unavailable"
    assert "references" in result["reason"]


def test_failed_prepare_step_reports_unavailable(tmp_path):
    _write_project(tmp_path)

    class FailingPrepare(Adapter):
        def prepare_argv(self, server_argv, settings):
            return ["false"]

    result = _run(tmp_path, adapter=FailingPrepare())
    assert result["status"] == "unavailable"
    assert result["reason"].startswith("prepare step exited")


def test_server_gets_isolated_env_and_index_settings(tmp_path, monkeypatch):
    _write_project(tmp_path)
    monkeypatch.setenv("SECRET_TOKEN", "x")
    _run(tmp_path, references=_default_refs(tmp_path))
    kwargs = FakeServer.instances[-1].kwargs
    env = kwargs["env"]
    assert "SECRET_TOKEN" not in env
    assert env["HOME"] != os.environ.get("HOME")
    assert env["XDG_DATA_HOME"].startswith(env["HOME"])  # phpactor trust list lives here: nothing trusted
    assert kwargs["initialization_options"]["composer.enable"] is False
    assert kwargs["root_uri"] == tmp_path.resolve().as_uri()
    assert not os.path.exists(env["HOME"])  # removed after the run


def test_isolated_env_creates_xdg_dirs(tmp_path):
    env = isolated_env(str(tmp_path))
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        assert Path(env[var]).is_dir()
    assert set(env) == {"PATH", "HOME", "LANG", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"}


def test_missing_root_reports_unavailable(tmp_path):
    result = index_workspace(str(tmp_path / "nope"), NoPrepare(), ["php"], "php")
    assert result["status"] == "unavailable"


def test_property_uses_become_property_fetch_edges_that_link_to_property_nodes():
    from inspection.service import InspectionService
    from lsp.indexer import _Symbol, _names_target, _reference

    prop = _Symbol(kind="property", name="$items", fqn="App\\Cart::$items", owner="App\\Cart",
                   file="app/Cart.php", line=5, character=14, start=5, end=5)
    scope = _Symbol(kind="method", name="count", fqn="App\\Cart::count", owner="App\\Cart",
                    file="app/Cart.php", line=7, character=20, start=7, end=10)
    assert _names_target("items", prop)       # $this->items
    assert _names_target("$items", prop)      # self::$items
    assert not _names_target("total", prop)
    ref = _reference(prop, scope, "app/Cart.php", 9)
    assert ref["kind"] == "property_fetch" and ref["to_member"] == "$items"

    class CountingGraph:
        def upsert_nodes(self, rows):
            self.nodes = rows
            return len(rows)
        def upsert_declaration_relations(self, rows): return len(rows)
        def upsert_references(self, rows):
            self.rows = rows
            return len(rows)

    graph = CountingGraph()
    defs = [{"kind": "class", "name": "Cart", "fqn": "App\\Cart", "file": "app/Cart.php", "line": 3},
            {"kind": "property", "name": "$items", "fqn": "App\\Cart::$items", "owner": "App\\Cart",
             "file": "app/Cart.php", "line": 5},
            {"kind": "method", "name": "count", "fqn": "App\\Cart::count", "owner": "App\\Cart",
             "file": "app/Cart.php", "line": 7}]
    from telemetry.snapshot import Snapshot, storage_id

    snapshot = Snapshot("proptest", None, "e" * 64)
    out = InspectionService(graph=graph).index("/unused", "proptest", exported={"definitions": defs, "references": [ref]},
                                               snapshot=snapshot)
    assert out["links"] == 1 and out["unlinked"] == 0
    prop = next(n for n in graph.nodes if n["properties"].get("kind") == "property")
    assert graph.rows[0]["target_id"] == prop["id"]
    assert prop["id"] != storage_id("other", snapshot.reference, "App\\Cart::$items")


# --- short timeout, retried last (speed-up plan T1; spec clause 37a) ----------------------------------

def _slow(answer, needs=10.0):
    """A lookup that only answers when given at least `needs` seconds."""
    def respond(timeout):
        if timeout is None or timeout < needs:
            return LspTimeoutError("slow")
        return answer
    return respond


def test_retry_slow_definitions_last_with_the_long_timeout(tmp_path):
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    action = (tmp_path / "app/Actions/GreetAction.php").as_uri()
    refs[("GreetAction.php", 11)] = _slow([{"uri": action, "range": _rng(8, 22, 28)}])
    result = _run(tmp_path, IndexLimits(request_timeout=3, retry_timeout=15), references=refs)
    assert result["status"] == "complete", result["limits_reached"]
    assert any(r["to_member"] == "format" for r in result["references"]), "the slow edge is recovered"
    stats = result["stats"]
    assert (stats["short_timeouts"], stats["retried"], stats["retry_recovered"], stats["request_timeouts"]) == (1, 1, 1, 0)
    calls = FakeServer.instances[0].ref_calls
    assert calls[-1] == ("GreetAction.php", 11) and calls.count(("GreetAction.php", 11)) == 2, "retried after all others"


def test_retry_that_fails_again_marks_coverage_partial(tmp_path):
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 11)] = _slow([], needs=60)
    result = _run(tmp_path, IndexLimits(request_timeout=3, retry_timeout=15), references=refs)
    assert result["status"] == "partial" and "request_timeout" in result["limits_reached"]
    assert (result["stats"]["retried"], result["stats"]["request_timeouts"]) == (1, 1)
    assert any(r["to_member"] == "execute" for r in result["references"])


def test_retry_needs_run_time_left(tmp_path, monkeypatch):
    """No retry starts after the run deadline; the slow definition stays a timeout."""
    import lsp.indexer as indexer

    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 11)] = _slow([])
    real = indexer._Run.out_of_time
    state = {"first_pass_done": False}

    def out_of_time(self):
        return state["first_pass_done"] or real(self)

    original = indexer._reference_loop

    def loop(*args, **kwargs):
        left = original(*args, **kwargs)
        state["first_pass_done"] = True
        return left

    monkeypatch.setattr(indexer._Run, "out_of_time", out_of_time)
    monkeypatch.setattr(indexer, "_reference_loop", loop)
    result = _run(tmp_path, IndexLimits(request_timeout=3, retry_timeout=15), references=refs)
    assert result["stats"]["retried"] == 0 and result["stats"]["request_timeouts"] == 1
    assert "run_timeout" in result["limits_reached"]


def _fake_clock(monkeypatch, cost):
    """Replace the indexer's clock; ``cost(key, timeout)`` is the seconds one references request takes."""
    import types

    import lsp.indexer as indexer

    now = {"t": 1000.0}
    monkeypatch.setattr(indexer, "time", types.SimpleNamespace(monotonic=lambda: now["t"]))

    def tick(key, timeout):
        now["t"] += cost(key, timeout)
    return tick


def _slow_format_clock(monkeypatch):
    # GreetAction::format (asked third) needs 15 s; every other request takes 30 s of a 100 s run.
    def cost(key, timeout):
        return min(timeout, 15) if key == ("GreetAction.php", 11) else 30
    return _fake_clock(monkeypatch, cost)


def test_retry_time_is_reserved_before_the_run_ends(tmp_path, monkeypatch):
    """The first pass stops early so the slow definition gets its long try (clause 37a)."""
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    action = (tmp_path / "app/Actions/GreetAction.php").as_uri()
    refs[("GreetAction.php", 11)] = _slow([{"uri": action, "range": _rng(8, 22, 28)}])
    tick = _slow_format_clock(monkeypatch)
    limits = IndexLimits(request_timeout=3, retry_timeout=15, retry_share=0.25, run_timeout=100)
    result = _run(tmp_path, limits, references=refs, tick=tick)
    stats = result["stats"]
    assert (stats["retried"], stats["retry_recovered"]) == (1, 1), stats
    assert any(r["to_member"] == "format" for r in result["references"]), "the slow edge is recovered"
    assert result["status"] == "partial" and "run_timeout" in result["limits_reached"]
    assert FakeServer.instances[0].ref_calls[-1] == ("GreetAction.php", 11)


def test_no_reserve_lets_the_first_pass_use_the_whole_run(tmp_path, monkeypatch):
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 11)] = _slow([])
    tick = _slow_format_clock(monkeypatch)
    limits = IndexLimits(request_timeout=3, retry_timeout=15, retry_share=0, run_timeout=100)
    result = _run(tmp_path, limits, references=refs, tick=tick)
    assert result["stats"]["retried"] == 0 and result["stats"]["request_timeouts"] == 1


def test_first_pass_resumes_after_retries_when_time_is_left(tmp_path, monkeypatch):
    """A reserve the retries did not use goes back to the definitions not asked yet."""
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    action = (tmp_path / "app/Actions/GreetAction.php").as_uri()
    refs[("GreetAction.php", 11)] = _slow([{"uri": action, "range": _rng(8, 22, 28)}])

    def cost(key, timeout):  # the slow one answers in 4 s, so its retry leaves most of the reserve
        return min(timeout, 4) if key == ("GreetAction.php", 11) else 30
    tick = _fake_clock(monkeypatch, cost)
    limits = IndexLimits(request_timeout=3, retry_timeout=15, retry_share=0.25, run_timeout=100)
    result = _run(tmp_path, limits, references=refs, tick=tick)
    calls = FakeServer.instances[0].ref_calls
    # 30, 60, 63 (format, short), 93 (stop: reserve), 97 (format, retried), 127 (next definition).
    assert calls[4] == ("GreetAction.php", 11) and len(calls) == 6, calls
    assert result["stats"]["retry_recovered"] == 1


def test_retry_share_comes_from_config():
    assert IndexLimits.from_config({"retry_share": "0.3"}).retry_share == 0.3
    assert IndexLimits.from_config({"retry_share": "2"}).retry_share == 0.9
    assert IndexLimits.from_config({"retry_share": "-1"}).retry_share == 0.0


def test_retry_is_off_without_a_longer_retry_timeout(tmp_path):
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 11)] = _slow([])
    result = _run(tmp_path, IndexLimits(request_timeout=3), references=refs)
    assert result["stats"]["retried"] == 0 and result["stats"]["request_timeouts"] == 1


# --- parallel servers (speed-up plan T2; spec clause 37b) ---------------------------------------------

def _edges(result):
    return sorted((r["scope"], r["kind"], r["to_fqn"], r["to_member"], r["line"]) for r in result["references"])


def test_parallel_servers_share_one_queue_and_find_the_same_edges(tmp_path):
    _write_project(tmp_path)
    one = _run(tmp_path, IndexLimits(servers=1), references=_default_refs(tmp_path), delay=0.05)
    three = _run(tmp_path, IndexLimits(servers=3), references=_default_refs(tmp_path), delay=0.05)
    assert _edges(three) == _edges(one) and three["status"] == "complete"
    servers = FakeServer.instances
    assert len(servers) == 3 and three["stats"]["servers"] == 3
    asked = [call for server in servers for call in server.ref_calls]
    assert len(asked) == len(set(asked)) == three["stats"]["reference_requests"], "each definition asked once"
    assert sum(1 for server in servers if server.ref_calls) > 1, "the work is spread over the servers"
    assert len({server.kwargs["env"]["HOME"] for server in servers}) == 3, "each server has its own home"
    assert all(server.shut for server in servers)


def test_parallel_servers_that_cannot_start_leave_the_others_working(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, IndexLimits(servers=3), references=_default_refs(tmp_path), fail_extra=True)
    assert result["status"] == "complete" and result["stats"]["servers"] == 1
    assert any(r["to_member"] == "execute" for r in result["references"])


def test_parallel_servers_retry_slow_definitions_last(tmp_path):
    _write_project(tmp_path)
    refs = _default_refs(tmp_path)
    action = (tmp_path / "app/Actions/GreetAction.php").as_uri()
    refs[("GreetAction.php", 11)] = _slow([{"uri": action, "range": _rng(8, 22, 28)}])
    result = _run(tmp_path, IndexLimits(servers=2, request_timeout=3, retry_timeout=15), references=refs)
    assert result["status"] == "complete" and result["stats"]["retry_recovered"] == 1


def test_parallel_server_count_comes_from_config():
    assert IndexLimits.from_config({"servers": "3"}).servers == 3
    assert IndexLimits.from_config({"servers": "0"}).servers == 1
    assert IndexLimits.from_config({}).servers == 1


@pytest.mark.parametrize("limit, cpus, servers", [
    ("1610612736", 16, 1),    # 1,536 MiB: the 8 GB laptop
    ("2684354560", 16, 3),    # 2,560 MiB: what the installer sets with 16 GB or more
    ("2684354560", 4, 2),
    ("34359738368", 16, 3),   # more servers are not faster
    ("536870912", 16, 1),
    ("max", 16, 1),
])
def test_auto_servers_fit_the_containers_memory(tmp_path, monkeypatch, limit, cpus, servers):
    (tmp_path / "memory.max").write_text(limit + "\n")
    monkeypatch.setattr("os.cpu_count", lambda: cpus)
    assert auto_servers(str(tmp_path / "memory.max")) == servers
    assert auto_servers(str(tmp_path / "missing")) == 1


# --- reuse across revisions (speed-up plan T6-T8; spec clauses 37d-37g) -------------------------------

FORMAT = "method App\\Actions\\GreetAction::format"


def _asked(result=None):
    return FakeServer.instances[0].ref_calls


def test_reuse_queries_only_changed_files_and_definitions_named_in_them(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    assert FORMAT in full["reuse"]["queried"] and len(full["reuse"]["references"]) == len(full["references"])
    controller = tmp_path / "app/Http/GreetController.php"
    controller.write_text(CONTROLLER + "// edited\n")
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=full["reuse"])
    # The controller changed: its definitions, and the ones it spells (GreetAction, execute, Responds).
    # format is named only in GreetAction.php, which did not change: reused with its edge from execute.
    assert ("GreetAction.php", 11) not in _asked() and ("GreetController.php", 10) in _asked()
    assert _edges(again) == _edges(full) and again["status"] == "complete"
    assert again["stats"]["reused_definitions"] == 1 and again["stats"]["changed_files"] == 1
    assert again["reuse"]["files"]["app/Http/GreetController.php"] != full["reuse"]["files"][
        "app/Http/GreetController.php"]


def test_reuse_drops_edges_from_changed_files_that_the_new_answer_lacks(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    (tmp_path / "app/Http/GreetController.php").write_text(CONTROLLER + "// edited\n")
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 6)] = []  # execute is no longer called from the controller
    again = _run(tmp_path, references=refs, previous=full["reuse"])
    assert not any(r["to_member"] == "execute" for r in again["references"])
    assert any(r["to_member"] == "format" for r in again["references"]), "the unchanged edge is kept"


def test_reuse_keeps_edges_of_a_definition_whose_new_query_failed(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    (tmp_path / "app/Actions/GreetAction.php").write_text(ACTION + "// edited\n")
    refs = _default_refs(tmp_path)
    refs[("GreetAction.php", 6)] = LspTimeoutError("slow")
    again = _run(tmp_path, references=refs, previous=full["reuse"])
    kept = [r for r in again["references"] if r["to_member"] == "execute"]
    assert kept and all(r["file"] == "app/Http/GreetController.php" for r in kept), "unchanged callers are kept"
    assert again["status"] == "partial"
    assert "method App\\Actions\\GreetAction::execute" not in again["reuse"]["queried"], "asked again next time"


def test_backlog_definitions_no_earlier_run_queried_are_asked_next(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    earlier = {**full["reuse"], "queried": [k for k in full["reuse"]["queried"] if k != FORMAT],
               "references": [r for r in full["reuse"]["references"] if r["target"] != FORMAT]}
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=earlier)
    assert _asked() == [("GreetAction.php", 11)], "nothing changed: only the backlog is asked"
    assert _edges(again) == _edges(full) and again["status"] == "complete"


def test_definitions_that_timed_out_before_are_asked_after_the_backlog(tmp_path):
    _write_project(tmp_path)
    refs = {**_default_refs(tmp_path), ("GreetAction.php", 4): LspTimeoutError("slow")}   # asked before the methods
    first = _run(tmp_path, references=refs)
    slow = "class App\\Actions\\GreetAction"
    assert first["reuse"]["slow"] == [slow] and slow not in first["reuse"]["queried"]
    earlier = {**first["reuse"], "queried": [k for k in first["reuse"]["queried"] if k != FORMAT]}
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=earlier)
    assert _asked() == [("GreetAction.php", 11), ("GreetAction.php", 4)], "the slow one waits for the other"
    assert again["reuse"]["slow"] == [] and again["status"] == "complete"


def test_an_older_export_without_slow_names_puts_what_it_skipped_last(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    order = list(_asked())
    # The older run answered the second definition only: the first timed out, the others never had their turn.
    by_line = {("GreetAction.php", 4): "class App\\Actions\\GreetAction",
               ("GreetAction.php", 6): "method App\\Actions\\GreetAction::execute"}
    assert order[:2] == list(by_line)
    older = {"files": full["reuse"]["files"], "queried": [by_line[order[1]]], "references": []}
    _run(tmp_path, references=_default_refs(tmp_path), previous=older)
    assert _asked() == [*order[2:], order[0]]


def test_coverage_complete_needs_every_definition_queried_or_reused(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    earlier = {**full["reuse"], "queried": [k for k in full["reuse"]["queried"] if k != FORMAT]}
    slow = _default_refs(tmp_path)
    slow[("GreetAction.php", 11)] = LspTimeoutError("slow")
    out_of_time = _run(tmp_path, references=slow, previous=earlier)
    assert out_of_time["status"] == "partial" and FORMAT not in out_of_time["reuse"]["queried"]
    assert len(out_of_time["reuse"]["queried"]) == len(earlier["queried"]), "reused definitions stay covered"
    done = _run(tmp_path, references=_default_refs(tmp_path), previous=out_of_time["reuse"])
    assert done["status"] == "complete" and _asked() == [("GreetAction.php", 11)]


SITES = {"documentSymbolProvider": True, "referencesProvider": True, "implementationProvider": True,
         "definitionProvider": True}


def _call_sites(root: Path):
    """Go-to-definition answers for the use sites in GreetController.php (0-based line, character)."""
    action = (root / "app/Actions/GreetAction.php").as_uri()
    return {
        ("GreetController.php", 4, 16): [{"uri": action, "range": _rng(4, 6, 17)}],    # use import: unscoped
        ("GreetController.php", 10, 25): [{"uri": action, "range": _rng(4, 6, 17)}],   # type hint in show()
        ("GreetController.php", 12, 24): [{"targetUri": action, "targetRange": _rng(6, 4, 30),
                                            "targetSelectionRange": _rng(6, 20, 27)}],  # $action->execute
    }


def _sites_asked():
    return [call for server in FakeServer.instances for call in server.def_calls]


def test_call_site_lookups_replace_name_matched_queries_in_changed_files(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path), capabilities=SITES)
    (tmp_path / "app/Http/GreetController.php").write_text(CONTROLLER + "// edited\n")
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=full["reuse"], capabilities=SITES,
                 definitions=_call_sites(tmp_path))
    assert _asked() == [], "every definition was answered before: no project-wide references query"
    assert _edges(again) == _edges(full) and again["status"] == "complete"
    sites = _sites_asked()
    assert sites and {s[0] for s in sites} == {"GreetController.php"}, "only the changed file is looked up"
    assert ("GreetController.php", 10, 20) not in sites, "a declaration is not a use site"
    assert ("GreetController.php", 12, 39) not in sites, "OtherAction names no project definition"
    assert again["stats"]["definition_requests"] == len(sites) and again["stats"]["changed_set"] == 0
    stored = {(r["file"], r["line"], r["target"]) for r in again["reuse"]["references"]}
    assert ("app/Http/GreetController.php", 13, "method App\\Actions\\GreetAction::execute") in stored


def test_call_site_lookups_drop_edges_the_changed_file_no_longer_makes(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path), capabilities=SITES)
    (tmp_path / "app/Http/GreetController.php").write_text(CONTROLLER + "// edited\n")
    sites = _call_sites(tmp_path)
    del sites[("GreetController.php", 12, 24)]  # the call no longer resolves to GreetAction::execute
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=full["reuse"], capabilities=SITES,
                 definitions=sites)
    assert not any(r["to_member"] == "execute" for r in again["references"])
    assert any(r["to_member"] == "format" for r in again["references"]), "edges between unchanged files stay"
    assert _asked() == []


def test_call_site_lookups_ask_references_only_for_new_definitions(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path), capabilities=SITES)
    show = "method App\\Http\\GreetController::show"
    earlier = {**full["reuse"], "queried": [k for k in full["reuse"]["queried"] if k != show]}
    (tmp_path / "app/Http/GreetController.php").write_text(CONTROLLER + "// edited\n")
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=earlier, capabilities=SITES,
                 definitions=_call_sites(tmp_path))
    assert _asked() == [("GreetController.php", 10)], "the one definition no run answered"
    assert again["stats"]["changed_set"] == 1 and again["status"] == "complete"


def test_call_site_on_new_adds_the_constructor_edge(tmp_path):
    _write_project(tmp_path)
    action_symbols = [_sym("GreetAction", 5, 4, 6, 17, 4, 15, [
        _sym("__construct", 9, 5, 20, 31, 5, 5),
        _sym("execute", 6, 6, 20, 27, 6, 9),
        _sym("format", 6, 11, 21, 27, 11, 14),
    ])]
    controller_symbols = [_sym("GreetController", 5, 6, 6, 21, 6, 15, [_sym("show", 6, 10, 20, 24, 10, 14)])]
    full = _run(tmp_path, references=_default_refs(tmp_path), capabilities=SITES,
                symbols={"GreetAction.php": action_symbols})
    edited = CONTROLLER.replace("        return $action", "        new GreetAction();\n        return $action")
    (tmp_path / "app/Http/GreetController.php").write_text(edited)
    action = (tmp_path / "app/Actions/GreetAction.php").as_uri()
    sites = {("GreetController.php", 12, 12): [{"uri": action, "range": _rng(4, 6, 17)}]}
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=full["reuse"], capabilities=SITES,
                 definitions=sites, symbols={"GreetAction.php": action_symbols,
                                             "GreetController.php": controller_symbols})
    made = {(r["kind"], r["to_fqn"], r["line"]) for r in again["references"] if r["file"].endswith("Controller.php")}
    assert ("class_reference", "App\\Actions\\GreetAction", 13) in made
    assert ("new", "App\\Actions\\GreetAction", 13) in made


def test_call_sites_fall_back_to_name_matching_without_go_to_definition(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    (tmp_path / "app/Http/GreetController.php").write_text(CONTROLLER + "// edited\n")
    again = _run(tmp_path, references=_default_refs(tmp_path), previous=full["reuse"],
                 definitions=_call_sites(tmp_path))
    assert _sites_asked() == [] and ("GreetAction.php", 6) in _asked()
    assert _edges(again) == _edges(full)


# --- runs that are stopped and continued (staged-indexing spec clauses 8-10) --------------------------------

def _until(count):
    """A control that ends the run once ``count`` definitions are answered, and what it was told."""
    told = []
    return (lambda done, total: told.append((done, total)) or done < count), told


def test_a_stopped_run_returns_what_it_found_and_the_next_one_finishes(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    control, told = _until(2)
    first = _run(tmp_path, references=_default_refs(tmp_path), control=control)
    assert first["status"] == "partial" and "stopped" in first["limits_reached"] and "run_timeout" not in first["limits_reached"]
    assert len(first["reuse"]["queried"]) == 2 and told[-1] == (2, len(full["definitions"]))
    asked = set(_asked())
    second = _run(tmp_path, references=_default_refs(tmp_path), previous=first["reuse"])
    assert not asked & set(_asked()), "no definition is asked twice"
    assert second["status"] == "complete" and _edges(second) == _edges(full)


def test_a_run_stopped_while_it_reads_symbols_keeps_the_stored_state(tmp_path):
    _write_project(tmp_path)
    full = _run(tmp_path, references=_default_refs(tmp_path))
    stopped = _run(tmp_path, control=lambda _done, _total: False, previous=full["reuse"])
    assert "reuse" not in stopped, "its few definitions would drop references of the others"


def test_a_changed_file_that_was_cut_short_is_looked_up_again(tmp_path):
    _write_project(tmp_path)
    server = {"references": _default_refs(tmp_path), "capabilities": {
        "documentSymbolProvider": True, "referencesProvider": True, "implementationProvider": True, "definitionProvider": True}}
    full = _run(tmp_path, **server)
    controller = "app/Http/GreetController.php"
    (tmp_path / controller).write_text(CONTROLLER + "// edited\n")
    asked = []
    stopped = _run(tmp_path, **server, previous=full["reuse"],
                   control=lambda _done, _total: not FakeServer.instances or len(FakeServer.instances[0].def_calls) < 1)
    asked = list(FakeServer.instances[0].def_calls)
    assert len(asked) == 1 and controller not in stopped["reuse"]["files"]
    again = _run(tmp_path, **server, previous=stopped["reuse"])
    assert again["stats"]["changed_files"] == 1 and len(FakeServer.instances[0].def_calls) > 1


def test_the_prepare_step_ends_with_the_run(tmp_path):
    import time

    _write_project(tmp_path)

    class SlowPrepare(Adapter):
        def prepare_argv(self, server_argv, settings):
            return ["sleep", "30"]

    started = time.monotonic()
    result = _run(tmp_path, adapter=SlowPrepare(), control=lambda _done, _total: False)
    assert result["status"] == "unavailable" and time.monotonic() - started < 5


def test_run_timeout_counts_the_time_of_earlier_runs(tmp_path):
    _write_project(tmp_path)
    result = _run(tmp_path, limits=IndexLimits(run_timeout=900), spent=880)
    assert (result["status"], result["limits_reached"]) == ("partial", ["run_timeout"])
    assert FakeServer.instances == [], "too little is left to start a server"
