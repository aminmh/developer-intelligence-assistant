"""Repository map, language dispatch, edge origin, and scc census (navigation plan tasks 7–10, 15)."""

from pathlib import Path

import pytest

import agent_tools.repo_map as repo_map
import index.indexing_service as indexing
import index.llamaindex_layer as layer
import inspection.queries as queries
from agent_tools.navigation import NAVIGATION_TOOLS, _repo_map, _symbol_row
from agent_tools.source import SourceRoot
from agent_tools.types import ToolContext
from projects import structure_profile


def _chunk(name, cls=None, calls=(), file="a.go", line=1, ns="p"):
    if cls:
        return {"type": "method", "name": name, "class": cls, "class_fqn": f"{ns}\\{cls}", "namespace": ns,
                "file": file, "start_line": line, "calls": list(calls)}
    return {"type": "function", "name": name, "class_fqn": f"{ns}\\{name}", "namespace": ns,
            "file": file, "start_line": line, "calls": list(calls)}


@pytest.fixture(autouse=True)
def map_store(tmp_path, monkeypatch):
    monkeypatch.setenv("REPO_MAP_DIR", str(tmp_path / "maps"))


def test_callers_in_other_files_outrank_a_class_calling_its_own_helpers():
    chunks = [
        _chunk("helper", "Lister", file="lister.go"),
        _chunk("run", "Lister", calls=["p\\Lister::helper"], file="lister.go"),
        _chunk("run2", "Lister", calls=["p\\Lister::helper"], file="lister.go"),
        _chunk("isAdmin", "User", file="user.go"),
        _chunk("a", calls=["p\\User::isAdmin"], file="x.go"),
        _chunk("missing", calls=["p\\Nope::gone", "fmt\\Println"], file="x.go"),
    ]
    built = repo_map.build_repo_map(chunks)

    assert built["edges"] == 3 and built["symbols"] == 6
    assert [f["path"] for f in built["files"]][:2] == ["user.go", "lister.go"]
    user = built["files"][0]["symbols"][0]
    assert (user["owner"], user["name"], user["callers"], user["callers_elsewhere"]) == ("User", "isAdmin", 1, 1)
    lister = built["files"][1]
    assert lister["score"] == 0 and lister["callers"] == 2


def test_maps_are_stored_per_revision_and_rebuilt_from_source_when_missing(tmp_path, monkeypatch):
    sha = "a" * 64
    built = []
    monkeypatch.setattr("projects.lang_index.produce_chunks",
                        lambda path: built.append(path) or {"chunks": [_chunk("f")], "producer": "tree-sitter-go"})

    first = repo_map.map_for_source(tmp_path, sha)
    second = repo_map.map_for_source(tmp_path, sha)

    assert first["built"] == "from_source" and second["built"] == "stored" and len(built) == 1
    assert (tmp_path / "maps" / f"{sha}.json").exists()
    # Workspaces without a verified archive are built each time and never stored.
    repo_map.map_for_source(tmp_path, None)
    assert len(built) == 2


def test_repo_map_tool_filters_excluded_paths_and_globs(tmp_path, monkeypatch):
    root = SourceRoot(path=tmp_path, origin="revision", archive_sha256="b" * 64)
    monkeypatch.setattr("agent_tools.navigation.resolve_source", lambda context: root)
    repo_map.store_repo_map("b" * 64, repo_map.build_repo_map([
        _chunk("f", file="app/a.go"), _chunk("g", file="tests/b.go"), _chunk("h", file=".env.go")]))

    result = _repo_map({"path_glob": "app/*", "max_files": 5}, ToolContext(workflow="search"))
    assert [f["path"] for f in result["files"]] == ["app/a.go"]
    names = {d.name for d in NAVIGATION_TOOLS}
    assert "code_repo_map" in names


def test_snapshot_indexing_indexes_php_and_go_together(tmp_path, monkeypatch):
    (tmp_path / "main.go").write_text("package main\nfunc main() {}\n")
    (tmp_path / "index.php").write_text("<?php function f() {}\n")
    monkeypatch.setattr("index.producer_entries.php_cli", lambda path, strict=False: {
        "chunks": [{"name": "php", "file_path": "index.php", "start_line": 1, "end_line": 1}],
        "symbol_index": {"definitions": [], "references": []}})

    chunks, index, error = indexing.IndexingService._parse_source(str(tmp_path), "p.zip")
    assert error is None
    assert {(c["name"], c["producer"]) for c in chunks} == {("php", "php-cli"), ("main", "tree-sitter-go")}
    assert index["languages"]["php"]["producer"] == "php-cli" and index["languages"]["go"]["chunked"] == 1


def test_snapshot_indexing_uses_tree_sitter_for_go(tmp_path):
    (tmp_path / "main.go").write_text("package main\nfunc helper() {}\nfunc main() { helper() }\n")

    chunks, index, error = indexing.IndexingService._parse_source(str(tmp_path), "p.zip")
    assert error is None and {c["name"] for c in chunks} == {"helper", "main"}
    assert index["references"][0]["origin"] == "tree-sitter"


def test_call_edges_record_their_extractor():
    assert layer._edge_origin({"origin": "tree-sitter"}) == "tree-sitter"
    assert layer._edge_origin({"language": "javascript"}) == "tree-sitter"
    assert layer._edge_origin({"language": "python"}) == "python-ast"
    assert layer._edge_origin({}) == "php-parser"
    assert queries._edge_ref({"rkind": "method_call"})["origin"] == "php-parser"  # edges stored before origins
    assert queries._edge_ref({"rkind": "method_call", "origin": "tree-sitter"})["origin"] == "tree-sitter"
    row = _symbol_row({"kind": "method", "fqn": "p\\A::f", "file": "a.go", "line": 3,
                       "ref": {"file": "b.go", "line": 9, "origin": "tree-sitter"}}, None)
    assert row["origin"] == "tree-sitter" and row["line"] == 9


def test_census_adds_scc_line_counts_only_when_asked(tmp_path, monkeypatch):
    (tmp_path / "a.go").write_text("package a\n// c\nfunc F() {}\n")
    monkeypatch.setattr(structure_profile, "_scc_line_counts",
                        lambda root: {"go": {"lines": 3, "code": 2, "comments": 1, "blanks": 0}})

    plain = structure_profile.language_census(tmp_path)
    counted = structure_profile.language_census(tmp_path, line_counts=True)
    assert plain["languages"] == [{"language": "go", "files": 1}] and "line_counts_source" not in plain
    assert counted["languages"] == [{"language": "go", "files": 1, "lines": 3, "code": 2, "comments": 1, "blanks": 0}]
    assert counted["line_counts_source"] == "scc"


def test_census_without_scc_keeps_file_counts(tmp_path, monkeypatch):
    (tmp_path / "a.go").write_text("package a\n")
    monkeypatch.setattr("shutil.which", lambda name: None)

    census = structure_profile.language_census(tmp_path, line_counts=True)
    assert census["languages"] == [{"language": "go", "files": 1}] and "line_counts_source" not in census


def test_reference_rows_name_the_calling_definition_not_the_edge():
    row = _symbol_row({"kind": "method", "fqn": "p\\Server::ServeHTTP", "file": "main.go", "line": 10,
                       "ref": {"kind": "method_call", "file": "main.go", "line": 238, "origin": "tree-sitter"}}, None)
    assert (row["symbol"], row["line"], row["kind"]) == ("p\\Server::ServeHTTP", 238, "method_call")


def test_lookup_covers_every_definition_sharing_a_short_name(monkeypatch):
    class Service:
        def list_projects(self):
            return [{"collection": "sym_x", "project_id": "p", "commit_sha": "c"}]

        def resolve_symbol(self, collection, name):
            return [{"fqn": "App\\Enums\\UserRole::isAdmin"}, {"fqn": "App\\Models\\User::isAdmin"}]

        def call_hierarchy(self, collection, fqn, name=None):
            callers = [{"fqn": "App\\Policies\\CartPolicy::view", "file": "app/Policies/CartPolicy.php", "line": 14,
                        "ref": {"file": "app/Policies/CartPolicy.php", "line": 14}}]
            return {"callers": callers if "Models" in fqn else []}

    monkeypatch.setattr("inspection.service.inspection_service", lambda: Service())
    monkeypatch.setattr("agent_tools.navigation._graph_collection", lambda context, projects: "sym_x")
    monkeypatch.setattr("agent_tools.navigation.resolve_source", lambda context: (_ for _ in ()).throw(
        __import__("agent_tools.types", fromlist=["ToolCallRejected"]).ToolCallRejected("no_source", "none")))
    from agent_tools.navigation import _symbol_lookup

    result = _symbol_lookup({"symbol": "isAdmin", "relation": "callers"}, ToolContext(workflow="search"))
    assert [i["symbol"] for i in result["items"]] == ["App\\Policies\\CartPolicy::view"]


def test_stored_map_paths_drop_the_archive_wrapper_folder(tmp_path, monkeypatch):
    root = SourceRoot(path=tmp_path, origin="revision", archive_sha256="c" * 64, wrapper_prefix="proxy")
    monkeypatch.setattr("agent_tools.navigation.resolve_source", lambda context: root)
    repo_map.store_repo_map("c" * 64, repo_map.build_repo_map([_chunk("f", file="proxy/main.go")]))

    assert [f["path"] for f in _repo_map({}, ToolContext(workflow="search"))["files"]] == ["main.go"]


def test_partly_qualified_names_resolve_to_the_matching_owner():
    from inspection.service import InspectionService

    class Query:
        def resolve_by_fqn(self, collection, fqn):
            return []

        def resolve_by_name(self, collection, name):
            rows = [{"fqn": "App\\Enums\\UserRole::isAdmin"}, {"fqn": "App\\Models\\User::isAdmin"}]
            return rows if name == "isAdmin" else []

    service = InspectionService.__new__(InspectionService)
    service._query = Query()
    fqns = lambda name: [r["fqn"] for r in service.resolve_symbol("c", name)]  # noqa: E731

    assert fqns("User::isAdmin") == ["App\\Models\\User::isAdmin"]
    assert fqns("Models\\User::isAdmin") == ["App\\Models\\User::isAdmin"]
    assert fqns("User->isAdmin") == fqns("User.isAdmin") == ["App\\Models\\User::isAdmin"]
    assert fqns("isAdmin") == ["App\\Enums\\UserRole::isAdmin", "App\\Models\\User::isAdmin"]
    assert fqns("Nope::isAdmin") == []


def test_python_definitions_derived_from_chunks_share_the_chunks_symbol_ids(tmp_path):
    from index.indexing_service import definitions_from_chunks
    from inspection.graph import canonical_definition
    from projects.lang_index import produce_chunks
    from telemetry.symbols import from_chunk

    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "cart.py").write_text(
        "class Cart:\n    def add(self, item):\n        return check(item)\n\n\ndef check(item):\n    return item\n")
    chunks = produce_chunks(str(tmp_path), "python")["chunks"]
    definitions = definitions_from_chunks(chunks)

    assert {(d["kind"], d["fqn"]) for d in definitions} == {
        ("class", "shop\\cart\\Cart"), ("method", "shop\\cart\\Cart::add"), ("function", "shop\\cart\\check")}
    canonical = {canonical_definition(d) for d in definitions if d["kind"] != "class"}
    assert canonical == {from_chunk(c) for c in chunks if from_chunk(c)}
    method = next(d for d in definitions if d["kind"] == "method")
    assert (method["file"], method["line"], method["end_line"]) == ("shop/cart.py", 2, 3)
