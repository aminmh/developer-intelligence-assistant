"""Routes of the Python and JavaScript plugins link to the symbols the indexer puts in the code graph
(plan @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md, T12).

Each fixture goes through the same steps as an indexed revision: the language indexer's chunks, the graph's
definitions from them (``definitions_from_chunks``), the route reader's actions (``backend_routes``) and the impact
engine's route matcher (``inspection.impact._routes``) with every definition marked changed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import test_javascript_framework_plugins as js
import test_python_framework_plugins as py
from index.indexing_service import definitions_from_chunks
from inspection.impact import _routes
from projects.backend_routes import backend_routes
from projects.lang_index import produce_chunks


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _links(root: Path) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """(linked, unlinked) as (METHOD, path) when every graph symbol is a changed one."""
    definitions = definitions_from_chunks(produce_chunks(str(root))["chunks"])
    report = {"changed": [{"symbol_id": d["fqn"], "fqn": d["fqn"]} for d in definitions], "impacted": []}
    routes = [r for r in backend_routes(root)["routes"] if r["action"] != "closure"]
    linked = {(r["method"], r["path"]) for r in _routes([], report, routes)}
    return linked, {(r["method"], r["path"]) for r in routes} - linked


@pytest.mark.parametrize("files, unlinked", [
    (py.FASTAPI, set()),
    (py.DJANGO, set()),                      # AboutView's inherited dispatch links to the class
    (py.DRF, set()),                         # ModelViewSet actions the project does not define link to the viewset
    (py.FLASK, {("GET", "/ping")}),          # a view defined inside create_app() is no graph symbol
    (js.NEST, set()),
    (js.NEST_ROUTER, set()),
    (js.NEXT, set()),
    # Express: create, remove, getAvatar and putAvatar are never defined in the fixture, and the indexer does
    # not read `exports.health = (req, res) => ...`; `list` is a function declaration and links.
    (js.EXPRESS, {("GET", "/health"), ("POST", "/api/orders"), ("DELETE", "/api/orders/{id}"),
                  ("GET", "/api/users/{id}/avatar"), ("PUT", "/api/users/{id}/avatar")}),
], ids=["fastapi", "django", "drf", "flask", "nestjs", "nestjs-router-module", "nextjs", "express"])
def test_route_handlers_link_to_indexed_symbols(tmp_path, files, unlinked):
    linked, missing = _links(_write(tmp_path, files))
    assert linked and missing == unlinked


def test_javascript_routes_link_exactly_not_by_a_shared_name(tmp_path):
    """Two modules both export `list`: each route links to its own module's function."""
    root = _write(tmp_path, {
        "package.json": '{"dependencies":{"express":"^4.19.2"}}',
        "src/app.js": "const express = require('express');\nconst { list } = require('./users');\n"
                      "const orders = require('./orders');\nconst app = express();\n"
                      "app.get('/users', list);\napp.get('/orders', orders.list);\nmodule.exports = app;\n",
        "src/users.js": "function list(req, res) { res.json([]); }\nmodule.exports = { list };\n",
        "src/orders.js": "function list(req, res) { res.json([]); }\nmodule.exports = { list };\n"})
    definitions = definitions_from_chunks(produce_chunks(str(root))["chunks"])
    users = next(d["fqn"] for d in definitions if d["file"] == "src/users.js")
    report = {"changed": [{"symbol_id": users, "fqn": users}], "impacted": []}
    linked = _routes([], report, backend_routes(root)["routes"])
    assert [(r["path"], r["fqn"]) for r in linked] == [("/users", users)]   # not /orders, whose handler is a member


def test_a_defined_method_wins_over_its_class(tmp_path):
    report = {"changed": [{"symbol_id": "a", "fqn": "app\\views\\V"}, {"symbol_id": "b", "fqn": "app\\views\\V::get"}],
              "impacted": []}
    routes = [{"method": "GET", "path": "/v", "action": "app\\views\\V::get"},
              {"method": "POST", "path": "/v", "action": "app\\views\\V::post"}]
    assert [(r["method"], r["fqn"]) for r in _routes([], report, routes)] == [
        ("GET", "app\\views\\V::get"), ("POST", "app\\views\\V")]
