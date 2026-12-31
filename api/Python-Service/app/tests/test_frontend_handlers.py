"""The back-end code behind a front end's requests. Spec: .archcore/frontend-assist/request-handlers.spec.md"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from projects.frontend import handlers
from projects.frontend.handlers import back_ends, handled_routes, handlers_for_project, handlers_of_address, match_handlers
from tests.test_backend_routes import LARAVEL, SYMFONY, write


def route(method: str, path: str, handler: str, line: int = 1) -> dict:
    return {"method": method, "path": path, "handler": handler, "file": f"app/{handler.split('@')[0]}.php", "line": line, "declared": "routes/api.php:1"}


ROUTES = [
    route("GET", "/api/orders", "Orders@index", 5), route("POST", "/api/orders", "Orders@store", 9),
    route("GET", "/api/orders/{order}", "Orders@show", 14), route("GET", "/api/orders/export", "Orders@export", 20),
    route("GET", "/api/reports/daily", "Reports@daily"), route("GET", "/api/reports/weekly", "Reports@weekly"),
    route("ANY", "/api/ping", "Ping@__invoke"), route("GET", "/api/clients/{client?}", "Clients@show"),
]


def names(method: str, url: str) -> list[str]:
    return [("? " if item.get("possible") else "") + item["handler"] for item in match_handlers(method, url, ROUTES)]


def test_a_request_finds_the_route_that_answers_it():
    assert names("GET", "/api/orders") == ["Orders@index"] and names("POST", "/api/orders?draft=1") == ["Orders@store"]
    assert names("GET", "/api/orders/{id}") == ["Orders@show"]          # a parameter, not the fixed `export` beside it
    assert names("GET", "/api/orders/export") == ["Orders@export"]      # and the other way round
    assert names("GET", "/api/orders/latest") == ["Orders@show"]
    assert names("DELETE", "/api/ping") == ["Ping@__invoke"]
    assert names("GET", "/api/clients") == names("GET", "/api/clients/{id}") == ["Clients@show"]   # an optional parameter
    assert match_handlers("GET", "/api/orders/{id}", ROUTES)[0] == {"handler": "Orders@show", "file": "app/Orders.php", "line": 14,
                                                                    "declared": "routes/api.php:1", "route": "GET /api/orders/{order}"}


def test_what_is_not_certain_is_marked_and_what_does_not_match_is_empty():
    assert names("GET", "/api/reports/{period}") == ["? Reports@daily", "? Reports@weekly"]
    assert names("GET", "https://api.example.com/api/orders") == ["? Orders@index"]     # another host may answer it
    assert names("DELETE", "/api/orders/{id}") == [] and names("GET", "/api/invoices/{id}") == [] and names("GET", "/") == []


CONTROLLERS = {
    "app/Http/Controllers/OrderController.php": """<?php
namespace App\\Http\\Controllers;
use App\\Concerns\\Refunds;
class OrderController extends BaseController
{
    use Refunds;

    public function index() {}

    #[Deprecated]
    public function store() {}
}
""",
    "app/Http/Controllers/BaseController.php": "<?php\nnamespace App\\Http\\Controllers;\nabstract class BaseController\n{\n    public function show() {}\n}\n",
    "app/Concerns/Refunds.php": "<?php\nnamespace App\\Concerns;\ntrait Refunds\n{\n    public function refund() {}\n}\n",
}


def located(root) -> dict[str, tuple]:
    return {f"{item['method']} {item['path']}": (item["handler"], item["file"], item["line"]) for item in handled_routes(root)["routes"]}


def test_laravel_methods_are_found_in_the_class_its_traits_and_its_parents(tmp_path):
    found = located(write(tmp_path / "backend", LARAVEL | CONTROLLERS))
    assert found["GET /api/v1/orders"] == ("OrderController@index", "app/Http/Controllers/OrderController.php", 8)
    assert found["POST /api/v1/orders"] == ("OrderController@store", "app/Http/Controllers/OrderController.php", 11)   # the method, not its attribute
    assert found["GET /api/v1/orders/{order}"] == ("OrderController@show", "app/Http/Controllers/BaseController.php", 5)
    assert found["POST /api/v1/orders/{order}/refund"] == ("OrderController@refund", "app/Concerns/Refunds.php", 5)
    assert found["DELETE /api/v1/orders/{order}"] == ("OrderController@destroy", "app/Http/Controllers/OrderController.php", 4)  # in no file here: its class
    assert found["GET /dashboard"] == ("DashboardController@show", None, None)                                         # not in the project
    assert found["GET /"] == ("closure", "routes/web.php", 2)


def test_a_handler_has_the_names_telemetry_can_know_it_by(tmp_path):
    routes = handled_routes(write(tmp_path, LARAVEL | CONTROLLERS))["routes"]
    symbols = {f"{item['method']} {item['path']}": item["symbols"] for item in routes}
    assert symbols["GET /api/v1/orders"] == ["App\\Http\\Controllers\\OrderController::index"]
    assert symbols["GET /api/v1/orders/{order}"] == ["App\\Http\\Controllers\\OrderController::show", "App\\Http\\Controllers\\BaseController::show"]
    assert symbols["GET /"] == []
    assert "symbols" not in match_handlers("GET", "/api/v1/orders", routes)[0]        # kept out of the long list the page reads
    assert match_handlers("GET", "/api/v1/orders", routes, with_symbols=True)[0]["symbols"] == symbols["GET /api/v1/orders"]


def test_files_are_relative_to_the_revision_when_the_back_end_is_in_a_folder(tmp_path):
    write(tmp_path / "api", LARAVEL | CONTROLLERS)
    [index] = [item for item in handled_routes(tmp_path)["routes"] if item["handler"] == "OrderController@index"]
    assert (index["file"], index["declared"]) == ("api/app/Http/Controllers/OrderController.php", "api/routes/api.php:4")


def test_symfony_handlers_from_attributes_and_yaml(tmp_path):
    health = {"src/Controller/HealthController.php": "<?php\nnamespace App\\Controller;\nclass HealthController\n{\n    public function __invoke() {}\n}\n"}
    found = located(write(tmp_path, SYMFONY | health))
    assert found["GET /api/invoices/{id}"] == ("InvoiceController::show", "src/Controller/InvoiceController.php", 12)
    assert found["GET /api/health"] == ("HealthController", "src/Controller/HealthController.php", 5)


class Store:
    def __init__(self, attachments, owners=None, links=()):
        self.attachments, self.owners, self._links = attachments, owners or {}, list(links)

    def list_attachments(self, *, project_id=None, source_id=None):
        return [row for row in self.attachments if project_id in (None, row["project_id"]) and source_id in (None, row["source_id"])]

    def links(self, project_id):
        return [row for row in self._links if project_id in row.values()]

    def newest_valid_version(self, source_id, with_model=False):
        return {"model": {"base_paths": ["/api/v1"]}}

    def get_source(self, source_id):
        return {"project_id": self.owners.get(source_id)}


WEB = {"project_id": "web", "source_id": "c1", "role": "consumer"}


def test_the_back_end_is_a_provider_a_link_or_the_contracts_owner():
    assert back_ends("web", Store([WEB, {"project_id": "api", "source_id": "c1", "role": "provider"}], {"c1": "docs"})) == [("api", "contract"), ("docs", "contract owner")]
    assert back_ends("web", Store([WEB], {"c1": "api"})) == [("api", "contract owner")]          # nothing to set up
    assert back_ends("web", Store([WEB], {"c1": "web"})) == []                                    # its own copy of the document
    assert back_ends("web", Store([], links=[{"consumer_project_id": "web", "provider_project_id": "api"}])) == [("api", "matched_by_path")]


def project(tmp_path, monkeypatch, revisions={"api": "ready", "old": None}):
    root, reads = write(tmp_path / "api", LARAVEL | CONTROLLERS), []
    real = handlers.handled_routes
    monkeypatch.setattr(handlers, "handled_routes", lambda path: reads.append(path) or real(path))
    (tmp_path / "cache").mkdir(exist_ok=True)
    registry = SimpleNamespace(latest_ready=lambda name: {"revision_id": "rev_1", "state": "ready", "commit_sha": "abc"} if revisions.get(name) else None)
    calls = [{"method": "GET", "url": "/api/v1/orders"}, {"method": "GET", "url": "/api/v1/nothing"}, {"method": "GET", "url": None}]
    return reads, {"registry": registry, "source_resolver": lambda _context: SimpleNamespace(path=root, archive_sha256="d" * 64), "cache_dir": tmp_path / "cache",
                   "ui_map_loader": lambda _project: {"revision_id": "rev_web", "http_calls": calls}}


def test_answers_are_grouped_by_back_end_and_read_once(tmp_path, monkeypatch):
    reads, options = project(tmp_path, monkeypatch)
    store = Store([WEB, {**WEB, "source_id": "c2"}], {"c1": "api", "c2": "old"})
    answer = handlers_for_project("web", store=store, **options)
    api, old = answer["back_ends"]
    assert (api["project_id"], api["available"], api["framework"], list(api["handlers"])) == ("api", True, "laravel", ["GET /api/v1/orders"])
    assert api["handlers"]["GET /api/v1/orders"][0]["file"] == "app/Http/Controllers/OrderController.php"
    assert (old["project_id"], old["available"], old["reason"]) == ("old", False, "It has no indexed revision yet.")
    assert handlers_for_project("web", store=store, **options) == answer and len(reads) == 1


def test_an_answer_without_routes_is_not_kept(tmp_path, monkeypatch):
    _reads, options = project(tmp_path, monkeypatch)
    monkeypatch.setattr(handlers, "handled_routes", lambda _path: {"framework": "laravel", "routes": [], "notes": ["PHP facts could not be exported."]})
    [api] = handlers_for_project("web", store=Store([WEB], {"c1": "api"}), **options)["back_ends"]
    assert (api["available"], api["reason"]) == (False, "PHP facts could not be exported.") and not list((tmp_path / "cache").iterdir())


# ── one address, also one the front end does not call ───────────────────────

def test_one_address_is_found_with_or_without_the_contracts_base_path(tmp_path, monkeypatch):
    _reads, options = project(tmp_path, monkeypatch)
    read = []                                                           # the front end's requests are read only when no route fits
    options["ui_map_loader"] = lambda project_id: read.append(project_id) or {"http_calls": []}
    store = Store([WEB, {**WEB, "source_id": "c2"}], {"c1": "api", "c2": "old"})
    for path in ("/orders/{id}", "/orders/42", "/api/v1/orders/{id}"):
        api, old = handlers_of_address("web", "GET", path, store=store, **options)["back_ends"]
        assert [(item["handler"], item["file"], item["line"], item["declared"]) for item in api["handlers"]] == [
            ("OrderController@show", "app/Http/Controllers/BaseController.php", 5, "routes/api.php:6")], path
        assert api["commit_sha"] == "abc" and "source" not in api["handlers"][0] and "span" not in api["handlers"][0]
        assert (old["available"], old["reason"]) == (False, "It has no indexed revision yet.")
    assert read == []
    assert handlers_of_address("web", "GET", "/invoices", store=store, **options)["back_ends"][0]["handlers"] == [] and read == ["web"]


def test_source_is_the_handlers_own_lines_without_secrets(tmp_path, monkeypatch):
    _reads, options = project(tmp_path, monkeypatch)
    options.pop("ui_map_loader")
    controller = tmp_path / "api/app/Http/Controllers/OrderController.php"
    text = controller.read_text().replace("public function index() {}", "public function index()\n    {\n        $key = 'AKIAIOSFODNN7EXAMPLE';\n    }")
    controller.write_text(text.replace("public function store() {}", "public function store()\n    {\n" + "        step();\n" * 300 + "    }"))
    def ask(method: str, path: str) -> dict:
        return handlers_of_address("web", method, path, with_source=True, store=Store([WEB], {"c1": "api"}), **options)["back_ends"][0]["handlers"][0]
    index = ask("GET", "/orders")
    assert index["source"].splitlines() == ["    public function index()", "    {", "        $key = '[REDACTED:aws_access_key]';", "    }"]
    assert (index["source_from_line"], index["source_redacted"]) == (8, 1)
    store_ = ask("POST", "/orders")
    assert len(store_["source"].splitlines()) == 200 and store_["source_truncated"] and "#[Deprecated]" in store_["source"]
    assert "not where its code ends" in handlers.handler_source(tmp_path, "routes/web.php", None)["source_missing"]
    assert "not in the indexed commit" in handlers.handler_source(tmp_path / "api", "../secret.txt", [1, 2])["source_missing"]


def test_a_route_of_an_assumed_file_is_only_possible():
    assumed = {**route("GET", "/api/songs", "Songs@index"), "load": "assumed"}
    found = match_handlers("GET", "/api/songs", [assumed])
    assert [(item["handler"], item["possible"], item["reason"]) for item in found] == [("Songs@index", True, "assumed_route_file")]
    # A traced route that fits as well is the answer, and is certain.
    found = match_handlers("GET", "/api/songs", [assumed, route("GET", "/api/songs", "Tracks@index")])
    assert [item["handler"] for item in found] == ["Tracks@index"] and "possible" not in found[0] and "reason" not in found[0]


# ── a prefix the front end's code does not show ─────────────────────────────

def _prefixed(*routes):
    return [{"method": method, "path": path, "handler": f"C@{number}", "file": "c.php", "line": number, "declared": f"routes/api.php:{number}",
             "symbols": [], "span": None} for number, (method, path) in enumerate(routes, 1)]


def test_assumed_prefix_is_possible():
    routes = _prefixed(("GET", "/api/songs"), ("DELETE", "/api/lastfm/disconnect"), ("GET", "/api/songs/{song}"), ("GET", "/admin/songs"))
    requests = {("GET", "songs"), ("DELETE", "lastfm/disconnect"), ("GET", "songs/{id}"), ("GET", "https://example.com/songs")}
    prefix = handlers.assumed_prefix(requests, routes)
    assert prefix == "/api"
    [found] = handlers.match_handlers("DELETE", "lastfm/disconnect", routes, prefix=prefix)
    assert (found["route"], found["possible"], found["reason"]) == ("DELETE /api/lastfm/disconnect", True, "assumed_prefix")
    assert handlers.match_handlers("DELETE", "lastfm/disconnect", routes) == []
    assert handlers.match_handlers("GET", "https://example.com/songs", routes, prefix=prefix) == []       # another host
    assert "reason" not in handlers.match_handlers("GET", "/admin/songs", routes, prefix=prefix)[0]          # a real match stays as it was


def test_no_prefix_is_assumed_on_weak_evidence():
    twice = _prefixed(("GET", "/api/songs"), ("GET", "/admin/songs"))
    assert handlers.assumed_prefix({("GET", "/songs")}, twice) is None                                    # two do equally well
    one = _prefixed(("GET", "/api/songs"))
    assert handlers.assumed_prefix({("GET", "/songs"), ("GET", "/a"), ("GET", "/b")}, one) is None          # under half
    assert handlers.assumed_prefix({("GET", "/{id}")}, _prefixed(("GET", "/api/{song}"))) is None           # a parameter alone fits everything
    assert handlers.assumed_prefix({("GET", "/songs")}, _prefixed(("GET", "/{tenant}/songs"))) is None      # a prefix is fixed text
    assert handlers.assumed_prefix({("GET", "/api/songs")}, one) is None                                   # nothing is unmatched


def test_the_assumed_prefix_is_used_for_a_project_and_for_one_address(tmp_path, monkeypatch):
    _reads, options = project(tmp_path, monkeypatch)
    monkeypatch.setattr(handlers, "handled_routes", lambda _path: {"framework": "laravel", "notes": [], "routes": _prefixed(("GET", "/web/songs"), ("GET", "/web/albums"))})
    options["ui_map_loader"] = lambda _project: {"revision_id": "r", "http_calls": [{"method": "GET", "url": "songs"}]}
    store = Store([WEB], {"c1": "api"})
    [api] = handlers_for_project("web", store=store, **options)["back_ends"]
    assert api["handlers"]["GET songs"][0]["reason"] == "assumed_prefix"
    [api] = handlers_of_address("web", "GET", "/albums", store=store, **options)["back_ends"]
    assert [(item["route"], item["reason"]) for item in api["handlers"]] == [("GET /web/albums", "assumed_prefix")]
