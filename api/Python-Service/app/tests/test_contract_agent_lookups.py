"""Contract lookups for coding agents: one operation with its schemas, and where front ends call it."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_contracts.conformance import Reach, calls_of_operation, operation_key, operation_with_schemas
from api_contracts.model import load_contract
from api_contracts.service import ContractInputError, ContractService
from api_contracts.store import ContractNotFound, ContractStore
from projects.frontend.service import UiMapUnavailable

OK = {"200": {"description": "ok"}}


def document(*, with_export: bool = True) -> dict:
    paths = {
        "/orders": {"get": {"summary": "List orders", "responses": {"200": {"description": "ok", "content": {
            "application/json": {"schema": {"type": "array", "items": {"$ref": "#/components/schemas/Order"}}}}}}}},
        "/orders/{orderId}": {"get": {"responses": {"200": {"description": "ok", "content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/Order"}}}}}}},
    }
    if with_export:
        paths["/orders/export"] = {"get": {"responses": OK}}
    return {"openapi": "3.0.3", "info": {"title": "Shop", "version": "1"}, "servers": [{"url": "https://shop.example/api"}],
            "paths": paths, "components": {"schemas": {
                "Order": {"type": "object", "properties": {"id": {"type": "integer"}, "lines": {
                    "type": "array", "items": {"$ref": "#/components/schemas/Line"}}, "customer": {"$ref": "#/components/schemas/Customer"}}},
                "Line": {"type": "object", "properties": {"sku": {"type": "string"}, "product": {"$ref": "#/components/schemas/Product"}}},
                "Customer": {"type": "object", "properties": {"name": {"type": "string"}}},
                "Product": {"type": "object", "properties": {"title": {"type": "string"}}},
                "Unused": {"type": "object", "properties": {"x": {"type": "string"}}},
            }}}


def model_of(value: dict) -> dict:
    return load_contract(json.dumps(value).encode())[0]


def call(index: int, method: str, url: str | None) -> dict:
    return {"id": index, "method": method, "url": url, "raw": url or "buildUrl()", "file": "src/api.ts",
            "line": 10 + index, "symbol": f"fn{index}"}


UI_MAP = {
    "revision_id": "rev_web", "framework": "vue", "notes": [],
    "http_calls": [call(0, "GET", "/api/orders"), call(1, "GET", "/api/orders/{id}"), call(2, "GET", "/api/orders/{orderId}"),
                   call(3, "GET", None)],
    "components": [
        {"id": "a#OrdersPage", "name": "OrdersPage", "file": "src/OrdersPage.vue", "uses": ["b#OrderRow"],
         "http_calls": [], "via_imports": [0]},
        {"id": "b#OrderRow", "name": "OrderRow", "file": "src/OrderRow.vue", "uses": [], "http_calls": [1], "via_imports": []},
        {"id": "c#Shell", "name": "Shell", "file": "src/Shell.vue", "uses": ["a#OrdersPage"], "http_calls": [], "via_imports": []},
        {"id": "d#Detail", "name": "Detail", "file": "src/Detail.vue", "uses": [], "http_calls": [2], "via_imports": []},
    ],
    "routes": [{"path": "/", "component_id": "c#Shell"}, {"path": "/orders/:id", "component_id": "d#Detail"}],
}


def test_operation_key_accepts_templates_concrete_paths_and_the_base_path():
    model = model_of(document())
    assert operation_key(model, "get", "/orders/{orderId}") == "GET /orders/{orderId}"
    assert operation_key(model, "GET", "/orders/42") == "GET /orders/{orderId}"
    assert operation_key(model, "GET", "/api/orders/export") == "GET /orders/export"   # fixed text wins over a parameter
    assert operation_key(model, "DELETE", "/orders/42") is None                      # the path exists, the method does not
    assert operation_key(model, "GET", "/customers") is None
    assert operation_key(model, None, "/orders") is None and operation_key(model, "GET", "  ") is None


def test_an_operation_comes_with_the_schemas_it_reaches_nearest_first():
    model = model_of(document())
    detail = operation_with_schemas(model, "GET /orders")
    assert detail["operation"] == "GET /orders" and detail["summary"] == "List orders"
    assert list(detail["schemas"]) == ["Order", "Customer", "Line", "Product"] and detail["schemas_left_out"] == []
    capped = operation_with_schemas(model, "GET /orders", max_schemas=2)
    assert list(capped["schemas"]) == ["Order", "Customer"] and capped["schemas_left_out"] == ["Line", "Product"]
    assert operation_with_schemas(model, "GET /orders/export")["schemas"] == {}


def test_reach_follows_requests_to_components_and_up_to_their_routes():
    model = model_of(document())
    detail_calls = calls_of_operation(UI_MAP, model, "GET /orders/{orderId}")
    assert [c["id"] for c in detail_calls] == [1, 2]                                 # both spellings of the parameter
    found = Reach(UI_MAP).of(detail_calls)
    assert [c["name"] for c in found["components"]] == ["OrderRow", "Detail"]
    assert found["routes"] == ["/", "/orders/:id"]                                   # OrderRow -> OrdersPage -> Shell -> "/"
    assert not any(c.get("through_imports") for c in found["components"])
    listing = Reach(UI_MAP).of(calls_of_operation(UI_MAP, model, "GET /orders"))    # OrdersPage only imports the module
    assert listing["components"] == [{"id": "a#OrdersPage", "name": "OrdersPage", "file": "src/OrdersPage.vue",
                                      "through_imports": True}]
    assert listing["routes"] == ["/"] and listing["routes_from_direct_calls"] == []
    assert found["calls"][0] == {"file": "src/api.ts", "line": 11, "symbol": "fn1", "request": "GET /api/orders/{id}"}
    assert Reach(UI_MAP).of([]) == {"calls": [], "components": [], "routes": [], "routes_from_direct_calls": [],
                                    "route_hooks": []}


def test_reach_counts_a_traced_import_as_a_call_and_an_untraced_one_apart():
    model = model_of(document())
    ui_map = {**UI_MAP, "components": [
        *UI_MAP["components"],
        {"id": "e#Summary", "name": "Summary", "file": "src/Summary.vue", "uses": [], "http_calls": [],
         "via_imports": [0], "via_imports_unresolved": []},                           # calls the function making it
        {"id": "f#Legacy", "name": "Legacy", "file": "src/Legacy.vue", "uses": [], "http_calls": [],
         "via_imports": [0], "via_imports_unresolved": [0]},                          # imports, not traced
    ], "routes": [*UI_MAP["routes"], {"path": "/summary", "component_id": "e#Summary"},
                  {"path": "/legacy", "component_id": "f#Legacy"}]}
    listing = Reach(ui_map).of(calls_of_operation(ui_map, model, "GET /orders"))
    flags = {c["name"]: c.get("through_imports", False) for c in listing["components"]}
    assert flags == {"OrdersPage": True, "Summary": False, "Legacy": True}         # OrdersPage: a map built before tracing
    assert listing["routes_from_direct_calls"] == ["/summary"] and listing["routes"] == ["/", "/legacy", "/summary"]


def read(call_id: int, path: str, line: int = 30) -> dict:
    return {"call": call_id, "path": path, "file": "src/Detail.vue", "line": line, "source": "code"}


def test_field_paths_resolve_against_the_response_schema():
    from api_contracts.conformance import consumer_report
    model = model_of(document())
    ui_map = {**UI_MAP, "http_calls": [*UI_MAP["http_calls"], call(4, "GET", "/api/orders/export")], "components": [
        {**UI_MAP["components"][3], "field_reads": [
            read(2, "id"), read(2, "lines[].sku"), read(2, "lines[].product.title"),
            read(2, "customer.email", 31), read(2, "total", 32), read(2, "total", 33)]},
        {"id": "e#Exports", "name": "Exports", "file": "src/Exports.vue", "uses": [], "http_calls": [4], "via_imports": [],
         "field_reads": [{**read(4, "url"), "file": "src/Exports.vue"}]},
        {**UI_MAP["components"][0], "field_reads": [{**read(0, "[].customer.name"), "file": "src/OrdersPage.vue"}]},
    ]}
    report = consumer_report(ui_map, model)
    unknown = sorted((f["evidence"]["field"], f["location"]["line"]) for f in report["findings"] if f["code"] == "field-unknown")
    assert unknown == [("customer.email", 31), ("total", 32)]                       # once per request and field
    finding = next(f for f in report["findings"] if f["code"] == "field-unknown")
    assert finding["severity"] == "warning" and finding["operation"] == "GET /orders/{orderId}"
    coverage = report["coverage"]
    assert coverage["fields_read"] == 6 and coverage["fields_unknown"] == 2
    assert coverage["requests_without_response_schema"] == 1                       # /orders/export declares no body


def fielded_map() -> dict:
    """UI_MAP with field reads: Detail reads the customer's name, OrderRow only the id, Legacy cannot be traced."""
    components = [dict(component, field_reads=[], field_reads_incomplete=[]) for component in UI_MAP["components"]]
    components[1]["field_reads"] = [{**read(1, "id"), "file": "src/OrderRow.vue"}]
    components[3]["field_reads"] = [read(2, "customer.name"), read(2, "lines[].sku")]
    components.append({"id": "f#Legacy", "name": "Legacy", "file": "src/Legacy.vue", "uses": [], "http_calls": [2],
                       "via_imports": [], "field_reads": [], "field_reads_incomplete": [2]})
    return {**UI_MAP, "components": components}


def test_consumers_and_impact_by_field(service):
    from api_contracts.conformance import impact_report
    model = model_of(document())
    detail_calls = calls_of_operation(UI_MAP, model, "GET /orders/{orderId}")
    found = Reach(fielded_map()).of(detail_calls, field="customer")              # a field and everything below it
    assert [(c["name"], c.get("fields_unknown", False)) for c in found["components"]] == [("Detail", False), ("Legacy", True)]
    assert found["components"][0]["fields_read"] == ["customer.name"] and found["field"] == "customer"
    assert found["routes_from_direct_calls"] == ["/orders/:id"]                    # not "/": OrderRow reads only the id
    assert [c["name"] for c in Reach(fielded_map()).of(detail_calls, field="lines.sku")["components"]] == ["Detail", "Legacy"]

    renamed = document()
    renamed["components"]["schemas"]["Customer"] = {"type": "object", "properties": {"full_name": {"type": "string"}}}
    report = impact_report(fielded_map(), model, model_of(renamed))
    entry = next(e for e in report["entries"] if e["operation"] == "GET /orders/{orderId}")
    assert entry["field_readers"] == [{"id": "d#Detail", "name": "Detail", "file": "src/Detail.vue", "fields": ["customer.name"]}]
    assert entry["fields_unknown"] == ["f#Legacy"]                                 # OrderRow reads nothing that changed

    source = service.store.create_source("backend", "upload", "Shop", {})
    service.ingest_upload(source["source_id"], json.dumps(document()).encode())
    service.store.attach(source["source_id"], "web", "consumer")
    row = service.consumers_of("backend", "GET", "/orders/{orderId}", field="customer.name",
                               ui_map_loader=maps({"web": fielded_map()}))["consumers"][0]
    assert [c["name"] for c in row["components"]] == ["Detail", "Legacy"] and row["field"] == "customer.name"


def test_field_queries_keep_unknown_readers(service):
    source = service.store.create_source("backend", "upload", "Shop", {})
    service.ingest_upload(source["source_id"], json.dumps(document()).encode())
    service.store.attach(source["source_id"], "web", "consumer")
    # A map built before field reads existed: every consumer stays, marked unknown, with a note.
    row = service.consumers_of("backend", "GET", "/orders/{orderId}", field="customer.name",
                               ui_map_loader=maps({"web": UI_MAP}))["consumers"][0]
    assert [(c["name"], c.get("fields_unknown")) for c in row["components"]] == [("OrderRow", True), ("Detail", True)]
    assert "field reads" in row["note"]
    with pytest.raises(ContractInputError):
        service.consumers_of("backend", "GET", "/orders/{orderId}", field="bad field!", ui_map_loader=maps({"web": UI_MAP}))


@pytest.fixture
def service(tmp_path):
    return ContractService(ContractStore(tmp_path / "contracts"))


def maps(by_project: dict):
    def load(project_id, revision_id=None):
        value = by_project[project_id]
        if isinstance(value, Exception):
            raise value
        return value
    return load


def test_operation_detail_reads_one_valid_version(service):
    source = service.store.create_source("backend", "upload", "Shop", {})
    other = service.store.create_source("backend", "upload", "Other", {})
    version = service.ingest_upload(source["source_id"], json.dumps(document()).encode())["version"]
    detail = service.operation_detail(source["source_id"], version["version_id"], "get", "/api/orders/7")
    assert detail["operation"] == "GET /orders/{orderId}" and detail["contract"] == "Shop"
    assert detail["base_paths"] == ["https://shop.example/api"] and "Order" in detail["schemas"]
    with pytest.raises(ContractNotFound):
        service.operation_detail(source["source_id"], version["version_id"], "PUT", "/orders/7")
    with pytest.raises(ContractInputError):
        service.operation_detail(other["source_id"], version["version_id"], "GET", "/orders")


def test_consumers_of_an_operation_across_front_ends(service):
    source = service.store.create_source("backend", "upload", "Shop", {})
    old = service.ingest_upload(source["source_id"], json.dumps(document(with_export=False)).encode())["version"]
    service.ingest_upload(source["source_id"], json.dumps(document()).encode())
    service.store.attach(source["source_id"], "web", "consumer")                                      # follows the newest
    service.store.attach(source["source_id"], "admin", "consumer", "pinned", old["version_id"])       # pinned, no export op
    service.store.attach(source["source_id"], "mobile", "consumer")
    service.store.attach(source["source_id"], "backend", "provider")
    loader = maps({"web": UI_MAP, "admin": UI_MAP, "mobile": UiMapUnavailable("The project has no indexed revision yet.")})

    result = service.consumers_of("backend", "GET", "/orders/{orderId}", ui_map_loader=loader)
    assert result["sources"] == [{"source_id": source["source_id"], "name": "Shop", "project_id": "backend"}]
    by_project = {row["project_id"]: row for row in result["consumers"]}
    assert set(by_project) == {"web", "admin", "mobile"}                                              # the provider is not a consumer
    web = by_project["web"]
    assert web["available"] and web["operation"] == "GET /orders/{orderId}" and web["calls_total"] == 2
    assert [c["name"] for c in web["components"]] == ["OrderRow", "Detail"] and web["routes"] == ["/", "/orders/:id"]
    assert web["revision_id"] == "rev_web" and web["framework"] == "vue"
    assert by_project["mobile"]["available"] is False and "indexed" in by_project["mobile"]["reason"]

    export = {row["project_id"]: row for row in service.consumers_of("backend", "GET", "/orders/export", ui_map_loader=loader)["consumers"]}
    assert export["web"]["available"] and export["web"]["calls"] == []                                # in the contract, never called
    assert export["admin"]["available"] is False and "no such operation" in export["admin"]["reason"]

    # A consumer may ask too; a source it does not use is refused; a project with no contract has nothing to look up.
    assert service.consumers_of("web", "GET", "/orders", ui_map_loader=loader)["consumers"]
    with pytest.raises(ContractNotFound):
        service.consumers_of("backend", "GET", "/orders", source_id="cs_" + "0" * 32, ui_map_loader=loader)
    with pytest.raises(ContractInputError):
        service.consumers_of("nobody", "GET", "/orders", ui_map_loader=loader)
    with pytest.raises(ContractInputError):
        service.consumers_of("backend", "GET", "", ui_map_loader=loader)


def test_routes_need_the_internal_secret_and_map_errors(service, monkeypatch):
    from routers import api_contracts

    source = service.store.create_source("backend", "upload", "Shop", {})
    version = service.ingest_upload(source["source_id"], json.dumps(document()).encode())["version"]
    service.store.attach(source["source_id"], "web", "consumer")
    monkeypatch.setattr(api_contracts, "contract_service", service)
    monkeypatch.setattr(api_contracts.settings._env, "internal_secret", "s" * 32)
    import projects.frontend.service as frontend_service
    monkeypatch.setattr(frontend_service, "ui_map_for_revision", lambda project_id, revision_id=None: UI_MAP)
    app = FastAPI()
    app.include_router(api_contracts.router)
    client = TestClient(app, headers={"X-Internal-Secret": "s" * 32})
    base = f"/contracts/sources/{source['source_id']}/versions/{version['version_id']}/operation"

    assert TestClient(app).get(base, params={"method": "GET", "path": "/orders"}).status_code == 401
    found = client.get(base, params={"method": "GET", "path": "/orders"})
    assert found.status_code == 200 and found.json()["operation"]["operation"] == "GET /orders"
    assert client.get(base, params={"method": "GET", "path": "/nothing"}).status_code == 404
    consumers = client.get("/contracts/projects/backend/consumers", params={"method": "GET", "path": "/orders/1"})
    assert consumers.status_code == 200 and consumers.json()["consumers"][0]["components"][0]["name"] == "OrderRow"
    assert client.get("/contracts/projects/nobody/consumers", params={"method": "GET", "path": "/x"}).status_code == 400
    assert client.get("/contracts/projects/../consumers", params={"method": "GET", "path": "/x"}).status_code in (400, 404)


class ImpactGraph:
    """Answers the component impact read, or nothing when ``rows`` is None (Neo4j down)."""

    def __init__(self, rows):
        self.rows, self.params = rows, None

    def ui_query(self, cypher, params):
        self.params = params
        return self.rows


def test_component_impact(service):
    source = service.store.create_source("backend", "upload", "Shop", {})
    service.ingest_upload(source["source_id"], json.dumps(document()).encode())
    service.store.attach(source["source_id"], "web", "consumer")
    loader = maps({"web": UI_MAP})

    fallback = service.component_impact("web", "OrderRow", ui_map_loader=loader, graph=ImpactGraph(None))
    assert fallback["source"] == "ui_map" and fallback["component"]["id"] == "b#OrderRow"
    assert fallback["screens"] == ["/"]                                              # OrderRow -> OrdersPage -> Shell
    assert [r["request"] for r in fallback["requests"]] == ["GET /api/orders/{id}"]
    assert fallback["operations"] == [{"operation": "GET /orders/{orderId}", "contract": "Shop", "requests": ["GET /api/orders/{id}"]}]

    graph = ImpactGraph([{"screens": ["/", "/orders"], "requests": [
        {"id": "ui:web:rev_web|q|1", "method": "GET", "url": "/api/orders/{id}", "traced": True}]}])
    answered = service.component_impact("web", "src/OrderRow.vue", ui_map_loader=loader, graph=graph)
    assert answered["source"] == "graph" and answered["screens"] == ["/", "/orders"]
    assert graph.params["id"] == "ui:web:rev_web|c|b#OrderRow"
    assert answered["operations"][0]["operation"] == "GET /orders/{orderId}"
    with pytest.raises(ContractNotFound):
        service.component_impact("web", "Nope", ui_map_loader=loader, graph=graph)
