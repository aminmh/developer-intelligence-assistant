"""Front end and back end together (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 32-46,
Failure 6-7): API mocks in front-end tests, pairing, mock drift, escalation, cross-app targets and recorded fixtures."""

from __future__ import annotations

import json

import pytest
from pathlib import Path

from tests.test_test_assertions import _cases, _collect, _context


def _mocks(tmp_path: Path, files: dict[str, str]) -> dict[str, list]:
    cases = _cases(_collect(_context(tmp_path, {"package.json": json.dumps({"devDependencies": {"vitest": "1"}}),
                                                **files})))
    return {test_id: list(case.api_mocks) for test_id, case in cases.items()}


def _row(mock) -> tuple:
    return (mock.source, mock.method, mock.address, mock.status, dict(mock.shape), mock.resolved)


# --- T12: API mocks in front-end tests (clause 32, Failure 7) ------------------------------------------------

def test_msw_handlers_in_the_test_and_in_an_imported_handlers_module(tmp_path):
    mocks = _mocks(tmp_path, {
        "src/mocks/handlers.ts": """
import { http, HttpResponse } from 'msw';
const API = '/api';
export const handlers = [
  http.get(`${API}/orders/:id`, () => HttpResponse.json({ id: 1, total: 9.5, paid: false, items: [{ sku: 'a', qty: 2 }] })),
];
""",
        "src/orders.test.ts": """
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { handlers } from './mocks/handlers';
const server = setupServer(...handlers);
describe('orders', () => {
  it('shows an empty list', async () => {
    server.use(http.get('https://api.test/api/orders', () => HttpResponse.json([], { status: 200 })));
    server.use(http.post('/api/orders', () => HttpResponse.json({ id: 2, customer: null }, { status: 201 })));
    expect(1).toBe(1);
  });
  it('uses the shared handlers', () => { expect(1).toBe(1); });
});
""",
    })
    shared = [_row(m) for m in mocks["orders > uses the shared handlers"]]
    assert shared == [("msw", "GET", "/api/orders/{id}", 200, {"id": "number", "total": "number", "paid": "boolean",
                                                               "items": "array", "items[].sku": "string",
                                                               "items[].qty": "number"}, True)]
    assert mocks["orders > uses the shared handlers"][0].file == "src/mocks/handlers.ts"
    own = [_row(m) for m in mocks["orders > shows an empty list"]]
    assert ("msw", "GET", "/api/orders", 200, {}, True) in own or ("msw", "GET", "/api/orders", 200, {}, False) in own
    assert ("msw", "POST", "/api/orders", 201, {"id": "number", "customer": "null"}, True) in own
    assert len(own) == 3    # the shared handler applies too


def test_msw_v1_rest_handlers(tmp_path):
    mocks = _mocks(tmp_path, {"src/cart.test.js": """
import { rest } from 'msw';
it('loads the cart', () => {
  server.use(rest.get('/api/cart', (req, res, ctx) => res(ctx.status(202), ctx.json({ lines: [], total: 0 }))));
});
"""})
    [mock] = mocks["loads the cart"]
    assert _row(mock) == ("msw", "GET", "/api/cart", 202, {"lines": "array", "total": "number"}, True)


def test_module_mocks_name_the_mocked_client_function(tmp_path):
    mocks = _mocks(tmp_path, {
        "src/api.ts": "export async function getOrders() { return fetch('/api/orders').then(r => r.json()); }\n"
                      "export async function getUser() { return fetch('/api/me').then(r => r.json()); }\n",
        "src/fixtures/user.json": json.dumps({"id": 7, "name": "Ann", "roles": ["admin"]}),
        "src/list.test.ts": """
import { getOrders, getUser } from './api';
import * as api from './api';
import user from './fixtures/user.json';
vi.mock('./api', () => ({ getOrders: vi.fn().mockResolvedValue([{ id: 1, total: 3 }]) }));
it('lists orders', async () => {
  vi.mocked(getUser).mockResolvedValue(user);
  vi.spyOn(api, 'getOrders').mockResolvedValueOnce({ data: [{ id: 2 }] });
  getOrders.mockResolvedValue(buildOrders());
});
""",
    })
    rows = [(m.source, m.client, dict(m.shape), m.resolved) for m in mocks["lists orders"]]
    assert ("module_mock", "src/api.ts#getOrders", {"[].id": "number", "[].total": "number"}, True) in rows
    assert ("module_mock", "src/api.ts#getUser", {"id": "number", "name": "string", "roles": "array",
                                                   "roles[]": "string"}, True) in rows
    assert ("module_mock", "src/api.ts#getOrders", {"[].id": "number"}, True) in rows      # axios-style {data}
    assert ("module_mock", "src/api.ts#getOrders", {}, False) in rows                       # built at run time


def test_playwright_cypress_and_axios_mock_adapter(tmp_path):
    mocks = _mocks(tmp_path, {
        "e2e/orders.spec.ts": """
import { test, expect } from '@playwright/test';
test('orders page', async ({ page }) => {
  await page.route('**/api/orders', route => route.fulfill({ status: 200, json: [{ id: 1 }] }));
  await page.route(/\\/api\\/users\\/\\d+/, route => route.fulfill({ body: JSON.stringify({ id: 1 }) }));
});
""",
        "cypress/fixtures/orders.json": json.dumps([{"id": 1, "state": "open"}]),
        "cypress/e2e/orders.cy.js": """
describe('orders', () => {
  it('stubs', () => {
    cy.intercept('GET', '/api/orders', { fixture: 'orders' });
    cy.intercept({ method: 'POST', url: '/api/orders' }, { statusCode: 201, body: { id: 3 } });
    cy.intercept('/api/health');
  });
});
""",
        "src/client.test.js": """
import MockAdapter from 'axios-mock-adapter';
const mock = new MockAdapter(axios);
it('posts', () => {
  mock.onPost('/api/orders').reply(422, { errors: { total: ['required'] } });
  mock.onGet(`/api/orders/${id}`).reply(200, { id: 1 });
});
""",
    })
    playwright = [_row(m) for m in mocks["orders page"]]
    assert playwright[0] == ("page_route", "*", "/api/orders", 200, {"[].id": "number"}, True)
    assert playwright[1][0] == "page_route" and playwright[1][5] is False      # a regex address is not compared
    cypress = [_row(m) for m in mocks["orders > stubs"]]
    assert cypress == [("cy_intercept", "GET", "/api/orders", 200, {"[].id": "number", "[].state": "string"}, True),
                       ("cy_intercept", "POST", "/api/orders", 201, {"id": "number"}, True)]
    axios = [_row(m) for m in mocks["posts"]]
    assert axios[0] == ("axios_mock", "POST", "/api/orders", 422, {"errors": "object", "errors.total": "array",
                                                                    "errors.total[]": "string"}, True)
    assert axios[1][:3] == ("axios_mock", "GET", "/api/orders/{id}")


def test_shapes_never_keep_values(tmp_path):
    mocks = _mocks(tmp_path, {"src/secret.test.ts": """
import { http, HttpResponse } from 'msw';
it('x', () => { server.use(http.get('/api/me', () => HttpResponse.json({ email: 'ann@example.com', token: 'abc' }))); });
"""})
    [mock] = mocks["x"]
    assert "ann@example.com" not in repr(mock) and "abc" not in repr(mock.shape)
    assert dict(mock.shape) == {"email": "string", "token": "string"}


def test_unread_json_fixtures_are_listed_unresolved(tmp_path):
    mocks = _mocks(tmp_path, {"src/fixtures/a.json": "{}", "src/a.test.ts": """
import data from './fixtures/a.json';
it('renders', () => { render(data); });
"""})
    [mock] = mocks["renders"]
    assert (mock.source, mock.resolved, mock.client) == ("fixture_file", False, "./fixtures/a.json")


# --- T13: pairing and the consumer window (clauses 33-34, 40) ---------------------------------------------

class _Registry:
    def __init__(self, rows):
        self.rows = rows

    def project_revisions(self, project_id):
        return [r for r in self.rows if r["project_id"] == project_id]

    def get_by_revision_id(self, project_id, revision_id):
        return next((r for r in self.rows if r["project_id"] == project_id and r["revision_id"] == revision_id), None)


def _rev(project, rev, at, state="ready", kind="git"):
    return {"project_id": project, "revision_id": rev, "state": state, "updated_at": at, "created_at": at,
            "source_kind": kind}


def test_pairing_by_contract_and_by_operator_link(tmp_path):
    from api_contracts.store import ContractStore
    from projects.api_paths import CONTRACT, MATCHED_BY_PATH, partners

    store = ContractStore(tmp_path)
    source = store.create_source("api", "upload", "Orders API", {})
    store.attach(source["source_id"], "api", "provider")
    store.attach(source["source_id"], "web", "consumer")
    store.link("admin", "api", user="op")
    store.link("web", "api", user="op")          # a contract already pairs them; the contract wins
    from_api = partners("api", store)
    assert [(p.project_id, p.role, p.matched_by) for p in from_api] == [
        ("admin", "consumer", MATCHED_BY_PATH), ("web", "consumer", CONTRACT)]
    web = next(p for p in from_api if p.project_id == "web")
    assert web.source_id == source["source_id"] and web.consumer_attachment["project_id"] == "web"
    assert [(p.project_id, p.role, p.matched_by) for p in partners("admin", store)] == [("api", "provider", MATCHED_BY_PATH)]
    assert partners("lonely", store) == []
    store.unlink("admin", "api")
    assert [p.project_id for p in partners("api", store)] == ["web"]


def test_addresses_match_routes_by_method_and_path():
    from projects.api_paths import path_matches
    from testguard.crossapp import match_operation

    operations = [{"method": "GET", "path": "/orders"}, {"method": "GET", "path": "/orders/{order}"},
                  {"method": "POST", "path": "/orders"}, {"method": "GET", "path": "/orders/export"}]
    assert path_matches("/api/orders/{id}", "/orders/{order}") and not path_matches("/api/users", "/orders")
    assert match_operation("GET", "/api/orders/{id}", operations)["path"] == "/orders/{order}"
    assert match_operation("GET", "/api/orders/export", operations)["path"] == "/orders/export"
    assert match_operation("POST", "/api/orders", operations) == {"method": "POST", "path": "/orders"}
    assert match_operation("DELETE", "/api/orders", operations) is None


def test_consumer_window_uses_revisions_newest_when_the_provider_was_indexed():
    from testguard.crossapp import consumer_window, newest_ready

    registry = _Registry([
        _rev("api", "rev_base", "2026-12-01T10:00"), _rev("api", "rev_cand", "2026-12-05T10:00"),
        _rev("web", "rev_w1", "2026-11-30T09:00"), _rev("web", "rev_w2", "2026-12-03T09:00"),
        _rev("web", "rev_w3", "2026-12-06T09:00"), _rev("web", "rev_wt", "2026-12-04T09:00", kind="working_tree"),
        _rev("web", "rev_bad", "2026-12-04T10:00", state="failed")])
    assert consumer_window("web", "api", "rev_base", "rev_cand", registry) == {"base": "rev_w1", "candidate": "rev_w2"}
    assert newest_ready("web", registry)["revision_id"] == "rev_w3"
    assert consumer_window("new", "api", "rev_base", "rev_cand", registry) == {"base": None, "candidate": None}


# --- T14: mock drift and stale mocks (clauses 35-37, Failure 6-7) -------------------------------------------

from agent.core.records import ApiMockRecord, TestCaseRecord  # noqa: E402

MODEL = {"dialect": "openapi-3.0", "title": "Orders", "api_version": "1", "base_paths": ["/api"], "operations": {
    "GET /orders/{id}": {"method": "GET", "path": "/orders/{id}",
                         "responses": {"200": {"content": {"application/json": {"$ref": "#/schemas/Order"}}},
                                       "404": {"content": {}}}},
    "GET /orders": {"method": "GET", "path": "/orders", "responses": {"200": {"content": {"application/json": {
        "type": "array", "items": {"$ref": "#/schemas/Order"}}}}}}},
    "schemas": {"Order": {"type": "object", "properties": {
        "id": {"type": "integer"}, "total": {"type": "number"}, "note": {"type": "string", "nullable": True},
        "items": {"type": "array", "items": {"type": "object", "properties": {"sku": {"type": "string"}}}}}}},
}


def _case(*mocks, test_id="orders > shows"):
    return TestCaseRecord(language="javascript", runner="vitest", file="src/orders.test.ts", test_id=test_id, line=3,
                          end_line=20, marker=None, marker_text="", assertions=(), mocks=(), body_digest="d",
                          api_mocks=tuple(mocks))


def _mock(address="/api/orders/{id}", status=200, shape=(("id", "number"),), method="GET", **extra):
    return ApiMockRecord(method=method, address=address, status=status, shape=tuple(shape), line=7, source="msw", **extra)


def _index_model():
    return json.loads(json.dumps(MODEL))


def test_drift_against_the_contract_is_confirmed():
    from testguard.crossapp import mock_drift

    model = _index_model()
    good = _mock(shape=(("id", "number"), ("total", "number"), ("note", "null"), ("items", "array"), ("items[].sku", "string")))
    renamed = _mock(shape=(("id", "number"), ("amount", "number")))
    retyped = _mock(shape=(("id", "string"),))
    status = _mock(status=201)
    listed = _mock(address="/api/orders", shape=(("[].id", "number"), ("[].price", "number")))
    findings, unresolved = mock_drift([_case(good, renamed, retyped, status, listed)], calls=[], model=model,
                                      other={"project_id": "api", "revision_id": "rev_api"})
    assert len(findings) == 4 and unresolved == []
    assert all(f["signal"] == "mock_drift" and f["confidence"] == "confirmed" for f in findings)
    assert any("amount is not in the response" in f["before"] for f in findings)
    assert any("id is string, the contract says number" in f["before"] for f in findings)
    assert any("status 201 is not a documented response" in f["before"] for f in findings)
    assert any("[].price is not in the response" in f["before"] for f in findings)
    assert findings[0]["other_side"]["project_id"] == "api" and findings[0]["other_side"]["operation"].startswith("GET /orders")


def test_module_mocks_reach_the_contract_through_the_ui_map():
    from testguard.crossapp import mock_drift

    mock = ApiMockRecord(method="*", address="", status=200, shape=(("id", "number"), ("customer", "string")), line=4,
                         source="module_mock", client="src/api.ts#getOrder")
    calls = [{"id": 1, "method": "GET", "url": "/api/orders/{id}", "file": "src/api.ts", "symbol": "getOrder"}]
    findings, _ = mock_drift([_case(mock)], calls=calls, model=_index_model(), other={"project_id": "api"})
    assert [f["fields"] for f in findings] == [["customer"]]
    orphan = ApiMockRecord(method="*", address="", status=200, shape=(), line=9, source="module_mock", client="src/x.ts#y")
    built = _mock(address="", resolved=False)
    _, unresolved = mock_drift([_case(orphan, built)], calls=calls, model=_index_model(), other={})
    assert [row["line"] for row in unresolved] == [9, 7]


def test_drift_against_recordings_is_probable_without_a_contract():
    from testguard.crossapp import mock_drift

    recorded = [{"method": "GET", "path": "/orders/{order}", "status": 200, "content_type": "application/json",
                 "body": json.dumps({"id": 1, "total": 4.5, "lines": [{"sku": "a"}], "tags": []}).encode(),
                 "baseline_id": "bl_1"}]
    mocks = [_mock(shape=(("id", "number"), ("total", "string"))), _mock(shape=(("id", "number"), ("lines[].price", "number"))),
             _mock(shape=(("tags[].name", "string"),)), _mock(shape=(("id", "number"), ("total", "number")))]
    findings, _ = mock_drift([_case(*mocks)], calls=[], recorded=recorded, other={"project_id": "api"})
    assert {f["confidence"] for f in findings} == {"probable"} and len(findings) == 2
    assert any("total is string, the recording has number" in f["before"] for f in findings)
    assert any("lines[].price is not in the recorded response" in f["before"] for f in findings)


def test_the_check_step_skips_without_a_provider_and_names_what_it_compared(tmp_path):
    from api_contracts.store import ContractStore
    from testguard.crossapp import consumer_checks

    store = ContractStore(tmp_path)
    registry = _Registry([_rev("api", "rev_api", "2026-12-01T00:00")])
    step = consumer_checks("web", "rev_web", contracts=store, registry=registry, ui_map_loader=lambda *_: {})
    findings, section = step([_case(_mock())])
    assert findings == [] and section["state"] == "skipped" and "No provider is linked" in section["reason"]

    source = store.create_source("api", "upload", "Orders", {})
    version, _created = store.record_valid(source["source_id"], _index_model(), "hash1")
    store.attach(source["source_id"], "api", "provider")
    store.attach(source["source_id"], "web", "consumer")
    findings, section = step([_case(_mock(shape=(("id", "number"), ("amount", "number"))))])
    assert [f["signal"] for f in findings] == ["mock_drift"]
    [compared] = section["providers"]
    assert (compared["project_id"], compared["revision_id"], compared["against"]) == ("api", "rev_api", "contract")
    assert findings[0]["other_side"]["revision_id"] == "rev_api"
    assert version is not None


def test_stale_mocks_are_listed_on_the_consumer_event(tmp_path):
    from api_contracts.service import ContractService
    from api_contracts.store import ContractStore

    store = ContractStore(tmp_path / "c")
    service = ContractService(store, registry=_Registry([]), storage=None, fetcher=lambda _u: b"")
    source = store.create_source("api", "upload", "Orders", {})
    old, _ = store.record_valid(source["source_id"], _index_model(), "h1")
    changed = json.loads(json.dumps(MODEL))
    changed["schemas"]["Order"]["properties"].pop("total")
    new, _ = store.record_valid(source["source_id"], changed, "h2")
    store.attach(source["source_id"], "web", "consumer")
    event = store.record_event(source["source_id"], "api", "contract",
                               [{"operation": "GET /orders/{id}", "severity": "breaking", "message": "total removed"}],
                               max_severity="breaking", summary={"breaking": 1}, from_version_id=old["version_id"],
                               to_version_id=new["version_id"])
    cases = [_case(_mock(shape=(("id", "number"), ("total", "number"))))]
    ui_map = {"revision_id": "rev_web", "http_calls": [], "components": [], "notes": []}
    detail = service.event_detail(event["event_id"], "web", ui_map_loader=lambda *_: ui_map,
                                  test_loader=lambda *_: cases)
    assert detail["stale_mocks"] == [{"file": "src/orders.test.ts", "test": "orders > shows", "line": 7,
                                      "operation": "GET /orders/{id}", "fields": ["total"],
                                      "problem": "contract: total is not in the response"}]


# --- T15: two-sided escalation (clauses 38-40, 18-19) -------------------------------------------------------

def _provider_report(before="assertJson(['total' => 10])", after="assertJson(['amount' => 10])", differences=None):
    route = {"method": "GET", "path": "/orders/{order}"}
    if differences:
        route["replay"] = {"probes": 1, "differing": 1, "differences": [{"path": "/orders/3", "differences": differences}]}
        route["verdict"] = "suspected_regression"
    finding = {"id": "f1", "signal": "expectation_changed", "confidence": "probable", "file": "tests/OrderTest.php",
               "test_id": "OrderTest::test_show", "line": 9, "before": before, "after": after,
               "reaches": ["GET /orders/{order}"], "behavior_changed": False, "other_side": None}
    return {"check_id": "chk", "project_id": "api", "base_revision_id": "api_1", "candidate_revision_id": "api_2",
            "routes": [route], "test_changes": {"state": "done", "findings": [finding], "counts": {}, "gaps": []}}


ORDER_UI = {"http_calls": [{"id": 0, "method": "GET", "url": "/api/orders/{id}", "file": "src/api.ts", "symbol": "getOrder", "line": 3}],
            "components": [{"id": "c1", "name": "OrderView", "file": "src/OrderView.tsx", "http_calls": [0], "via_imports": [],
                            "via_imports_unresolved": [], "field_reads": [{"call": 0, "path": "total", "file": "src/OrderView.tsx",
                                                                           "line": 8, "source": "member"}]}],
            "routes": [{"path": "/orders/:id", "component": "OrderView", "file": "src/routes.tsx", "http_calls": [0]}]}


def test_escalation_confirms_when_the_front_end_still_reads_the_old_field():
    from testguard.crossapp import escalate, old_fields

    report = _provider_report(differences=[{"where": "body", "path": "$.total", "base": "number", "candidate": "<missing>"}])
    assert old_fields(report["test_changes"]["findings"][0], report["routes"][0]) == ["total"]
    compared = escalate(report, consumers=[{"project_id": "web", "window": {"base": "web_1", "candidate": "web_2"},
                                            "ui_map": ORDER_UI, "cases": [], "base_cases": []}])
    finding = report["test_changes"]["findings"][0]
    assert finding["confidence"] == "confirmed" and compared[0]["findings"] == 1
    other = finding["other_side"]
    assert (other["project_id"], other["revision_id"], other["operation"]) == ("web", "web_2", "GET /orders/{order}")
    assert other["reads_old_field"] == ["total"] and other["components"][0]["name"] == "OrderView"
    assert other["coordinated"] is False


def test_escalation_confirms_on_a_mock_of_the_old_shape_and_gate_names_it():
    from regression.findings import findings_from_report
    from testguard.crossapp import escalate

    report = _provider_report()
    mock = _mock(address="/api/orders/{id}", shape=(("id", "number"), ("total", "number")))
    ui = {**ORDER_UI, "components": []}
    escalate(report, consumers=[{"project_id": "web", "window": {"base": "web_2", "candidate": "web_2"},
                                 "ui_map": ui, "cases": [_case(mock)], "base_cases": []}])
    finding = report["test_changes"]["findings"][0]
    assert finding["confidence"] == "confirmed" and finding["other_side"]["stale_mocks"][0]["line"] == 7
    [gate_row] = [f for f in findings_from_report(report) if f["category"] == "test_integrity"]
    assert gate_row["effect"] == "needs_acceptance"
    assert "Project web still reads or mocks total of GET /orders/{order}" in gate_row["summary"]


def test_escalation_marks_a_coordinated_change_as_behavior_changed():
    from regression.behavior_links import link_behavior
    from testguard.crossapp import escalate

    report = _provider_report()
    old_mock = _mock(address="/api/orders/{id}", shape=(("id", "number"), ("total", "number")))
    new_mock = _mock(address="/api/orders/{id}", shape=(("id", "number"), ("amount", "number")))
    ui = {**ORDER_UI, "components": [{**ORDER_UI["components"][0], "field_reads": [
        {"call": 0, "path": "amount", "file": "src/OrderView.tsx", "line": 8, "source": "member"}]}]}
    escalate(report, consumers=[{"project_id": "web", "window": {"base": "web_1", "candidate": "web_2"},
                                 "ui_map": ui, "cases": [_case(new_mock)], "base_cases": [_case(old_mock)]}])
    link_behavior(report)
    finding = report["test_changes"]["findings"][0]
    assert finding["confidence"] == "probable"            # nothing on the front end still relies on `total`
    assert finding["behavior_changed"] is True and finding["behavior_routes"] == ["GET /orders/{order}"]
    other = finding["other_side"]
    assert other["coordinated_fields"] == ["total"] and other["pages"] == ["/orders/:id"]


def test_escalation_skips_without_a_consumer_and_uses_the_window(tmp_path):
    from api_contracts.store import ContractStore
    from testguard.crossapp import provider_checks

    store = ContractStore(tmp_path)
    registry = _Registry([_rev("api", "api_1", "2026-12-01T00:00"), _rev("api", "api_2", "2026-12-03T00:00"),
                          _rev("web", "web_1", "2026-11-30T00:00"), _rev("web", "web_2", "2026-12-02T00:00"),
                          _rev("web", "web_3", "2026-12-04T00:00")])
    report = _provider_report()
    seen = []
    step = provider_checks("api", contracts=store, registry=registry,
                           ui_map_loader=lambda p, r: seen.append(("map", r)) or ORDER_UI,
                           test_loader=lambda p, r: seen.append(("tests", r)) or [])
    step(report)
    assert "No front end is linked" in report["test_changes"]["cross_app"]["consumers_reason"]
    assert report["test_changes"]["findings"][0]["other_side"] is None

    store.link("web", "api")
    step(report)
    [consumer] = report["test_changes"]["cross_app"]["consumers"]
    assert consumer["window"] == {"base": "web_1", "candidate": "web_2"}
    assert ("map", "web_2") in seen and ("tests", "web_1") in seen and ("map", "web_3") not in seen


# --- T16: cross-app targets and tests to run (clauses 41-43) ------------------------------------------------

import dataclasses  # noqa: E402

from agent.core.records import TestRecord  # noqa: E402

TARGET_UI = {
    "http_calls": [{"id": 0, "method": "GET", "url": "/api/orders/{id}", "file": "src/api.ts", "symbol": "getOrder",
                    "line": 3, "response_type": "Order"},
                   {"id": 1, "method": "GET", "url": "/api/users", "file": "src/api.ts", "symbol": "getUsers", "line": 9}],
    "components": [{"id": "c1", "name": "OrderView", "file": "src/OrderView.tsx", "http_calls": [0], "via_imports": [],
                    "via_imports_unresolved": [], "field_reads": [{"call": 0, "path": "lines[].sku", "file": "src/OrderView.tsx",
                                                                   "line": 8, "source": "member"}]},
                   {"id": "c2", "name": "OrderBadge", "file": "src/OrderBadge.tsx", "http_calls": [0], "via_imports": [],
                    "via_imports_unresolved": [], "field_reads": []}],
    "routes": [{"path": "/orders/:id", "component": "OrderView", "file": "src/pages/OrderPage.tsx", "http_calls": [0]}],
    "models": [{"name": "Order", "file": "src/types.ts", "line": 1,
                "properties": [{"name": "id", "optional": False}, {"name": "total", "optional": False}]}]}


def _view():
    tests = [TestRecord(framework="vitest", file="src/OrderView.test.tsx", test_class="", methods=(), references=("src/OrderView.tsx",)),
             TestRecord(framework="playwright", file="e2e/orders.spec.ts", test_class="", methods=(), references=("/orders/3",)),
             TestRecord(framework="vitest", file="src/users.test.ts", test_class="", methods=(), references=("src/Users.tsx",))]
    mock_case = _case(_mock(address="/api/orders/{id}"), test_id="orders > mock")
    mock_case = dataclasses.replace(mock_case, file="src/mocks/orders.test.ts")
    return {"project_id": "web", "revision_id": "web_2", "ui_map": TARGET_UI, "cases": [mock_case], "tests": tests}


def test_targets_weigh_routes_by_front_end_callers_and_list_fields_read():
    from bootstrap.ranking import Evidence, rank
    from agent.core.records import RouteRecord

    routes = [RouteRecord(framework="laravel", methods=("GET",), path="/orders/{order}", handler="OrderController@show",
                          file="routes/api.php", line=3),
              RouteRecord(framework="laravel", methods=("GET",), path="/invoices", handler="InvoiceController@index",
                          file="routes/api.php", line=4)]
    evidence = Evidence(files={"routes/api.php"}, routes=routes, pages=[], tests=[], complexity={}, churn=None,
                        errors=None, consumers=[_view()])
    result = rank(evidence)
    top = result["routes"][0]
    assert (top["method"], top["path"]) == ("GET", "/orders/{order}") and top["priority"] > result["routes"][1]["priority"]
    [usage] = top["consumers"]
    assert [c["name"] for c in usage["components"]] == ["OrderView", "OrderBadge"] and usage["pages"] == ["/orders/:id"]
    assert usage["fields"] == ["id", "lines[].sku", "total"] and usage["models"] == ["Order"]
    assert any("called by 2 component(s) and 1 page(s) in web" in reason for reason in top["reasons"])
    assert any(reason.startswith("web reads id, lines[].sku, total") for reason in top["reasons"])
    assert result["factors"]["consumers"] is True
    plain = rank(Evidence(files={"routes/api.php"}, routes=routes, pages=[], tests=[], complexity={}, churn=None, errors=None))
    assert "consumers" not in plain["factors"]


def test_files_no_route_reaches_rank_the_same_with_a_linked_front_end():
    from bootstrap.churn import FileChurn
    from bootstrap.ranking import Evidence, rank
    from agent.core.records import RouteRecord

    routes = [RouteRecord(framework="laravel", methods=("GET",), path="/orders/{order}", handler="OrderController@show",
                          file="routes/api.php", line=3)]
    evidence = Evidence(files={"routes/api.php", "app/Jobs/SyncInvoices.php", "app/Services/Billing.php"}, routes=routes,
                        pages=[], tests=[], complexity={}, errors=None,
                        churn={"app/Jobs/SyncInvoices.php": FileChurn(9, "2026-12-01", 120),
                               "app/Services/Billing.php": FileChurn(2, "2026-06-01", 10)})
    plain, linked = rank(evidence), rank(dataclasses.replace(evidence, consumers=[_view()]))
    assert [row["file"] for row in linked["files"]] == ["app/Jobs/SyncInvoices.php", "app/Services/Billing.php"]
    assert linked["files"] == plain["files"]          # front ends call routes, so these files have no consumer factor
    assert linked["routes"][0]["factors"]["consumers"] == 1


def test_targets_tests_to_run_include_consumer_and_page_tests():
    from bootstrap.verify import tests_to_run

    report = {"routes": [{"method": "GET", "path": "/orders/{order}", "handler_path": "app/Http/OrderController.php"}]}
    rows = tests_to_run(report, [], set(), [_view()])
    consumer = {row["file"]: row["why"] for row in rows if row.get("project_id") == "web"}
    assert consumer["src/mocks/orders.test.ts"] == ["mocks GET /orders/{order}"]
    assert consumer["src/OrderView.test.tsx"] == ["imports code that calls GET /orders/{order}"]
    assert consumer["e2e/orders.spec.ts"] == ["tests page /orders/:id, which calls GET /orders/{order}"]
    assert "src/users.test.ts" not in consumer


def test_targets_tool_carries_consumers():
    from agent_tools.testing import _unit

    row = _unit({"kind": "route", "method": "GET", "path": "/orders/{order}", "consumers": [
        {"project_id": "web", "revision_id": "web_2", "components": [], "pages": ["/orders/:id"], "fields": ["total"],
         "models": [], "calls": []}]}, {}, "api")
    assert row["consumers"] == [{"project_id": "web", "revision_id": "web_2", "components": [], "pages": ["/orders/:id"],
                                 "fields": ["total"], "models": []}]


def test_pairing_prefix_needs_shared_fixed_text():
    from projects.api_paths import path_matches

    assert path_matches("/api/orders/{id}", "/orders/{order}")
    assert path_matches("/api/v1/orders", "/orders")
    assert not path_matches("/api/orders/{id}", "/invoices")
    assert not path_matches("/{tenant}/orders", "/orders")
    assert path_matches("/{a}", "/{b}")


# --- T17: recorded fixtures (clauses 44-46) -----------------------------------------------------------------

FIXTURE_UI = {"http_calls": [
    {"id": 0, "method": "GET", "url": "/api/orders/{id}", "file": "src/api.ts", "symbol": "getOrder", "line": 3},
    {"id": 1, "method": "GET", "url": "/api/orders/{id}", "file": "src/OrderView.tsx", "symbol": "load", "line": 9},
    {"id": 2, "method": "GET", "url": "/api/report.csv", "file": "src/api.ts", "symbol": "report", "line": 12},
    {"id": 3, "method": "DELETE", "url": "/api/orders/{id}", "file": "src/api.ts", "symbol": "remove", "line": 15},
    {"id": 4, "method": "GET", "url": "/api/huge", "file": "src/api.ts", "symbol": "huge", "line": 18}]}


def _recorded():
    return [{"method": "GET", "path": "/orders/{order}", "status": 404, "content_type": "application/json",
             "body": b'{"message":"no"}', "baseline_id": "bl_9", "recorded_at": "2026-12-01"},
            {"method": "GET", "path": "/orders/{order}", "status": 200, "content_type": "application/json; charset=utf-8",
             "body": json.dumps({"id": 3, "total": 4.5}).encode(), "baseline_id": "bl_9", "recorded_at": "2026-12-01"},
            {"method": "GET", "path": "/report.csv", "status": 200, "content_type": "text/csv", "body": b"a,b\n1,2\n",
             "baseline_id": "bl_9", "recorded_at": "2026-12-01"},
            {"method": "GET", "path": "/huge", "status": 200, "content_type": "application/json", "body": None,
             "baseline_id": "bl_9", "recorded_at": "2026-12-01"}]


def test_fixtures_build_an_msw_handler_file_from_recordings():
    from testguard.fixtures import build, msw_path

    assert msw_path("/api/orders/{id}") == "*/api/orders/:id"
    result = build(FIXTURE_UI, _recorded())
    files = {f["path"]: f["content"] for f in result["files"]}
    handlers = files["mocks/handlers.ts"]
    assert "import { http, HttpResponse } from 'msw';" in handlers
    assert "import getApiOrdersId from './fixtures/get-api-orders-id.json';" in handlers
    assert "http.get('*/api/orders/:id', () => HttpResponse.json(getApiOrdersId, { status: 200 }))," in handlers
    assert "new HttpResponse(\"a,b\\n1,2\\n\", { status: 200, headers: { 'Content-Type': \"text/csv\" } })" in handlers
    assert json.loads(files["mocks/fixtures/get-api-orders-id.json"]) == {"id": 3, "total": 4.5}
    assert [op["address"] for op in result["operations"]] == ["/api/orders/{id}", "/api/report.csv"]
    assert result["operations"][0]["content_type"] == "application/json"
    missing = {(m["method"], m["address"]): m["reason"] for m in result["missing"]}
    assert "no recording" in missing[("DELETE", "/api/orders/{id}")]
    assert "only a digest" in missing[("GET", "/api/huge")]


def test_fixtures_keep_only_content_type_and_never_invent():
    from testguard.fixtures import build

    recorded = [{**_recorded()[1], "headers": {"Set-Cookie": "session=secret", "Authorization": "Bearer x"}}]
    result = build(FIXTURE_UI, recorded)
    text = "\n".join(f["content"] for f in result["files"])
    assert "secret" not in text and "Bearer" not in text and "Set-Cookie" not in text
    assert build({"http_calls": [FIXTURE_UI["http_calls"][3]]}, recorded) == {
        "files": [], "operations": [],
        "missing": [{"method": "DELETE", "address": "/api/orders/{id}",
                     "reason": "The back end's newest baseline has no recording of this route."}]}


def test_fixtures_need_a_linked_provider_with_a_recording(tmp_path):
    from api_contracts.store import ContractStore
    from testguard.fixtures import FixturesUnavailable, api_fixtures

    store = ContractStore(tmp_path)
    kwargs = dict(contracts=store, ui_map_loader=lambda *_: FIXTURE_UI, regression_store=object(), recordings=object())
    with pytest.raises(FixturesUnavailable, match="No back end is linked"):
        api_fixtures("web", "web_2", **kwargs)
    store.link("web", "api")
    import testguard.fixtures as module
    original = module.recorded_responses
    try:
        module.recorded_responses = lambda *_a, **_k: []
        with pytest.raises(FixturesUnavailable, match="no recorded baseline"):
            api_fixtures("web", "web_2", **kwargs)
        module.recorded_responses = lambda *_a, **_k: _recorded()
        result = api_fixtures("web", "web_2", **kwargs)
    finally:
        module.recorded_responses = original
    assert (result["provider_project_id"], result["baseline_id"]) == ("api", "bl_9")
    assert result["files"][0]["path"] == "mocks/handlers.ts"


def test_fixtures_tool_is_ide_only_and_runs_through_the_ide_route():
    from agent_tools import testing
    from testguard import http as test_http

    assert "api_fixtures" not in {d.name for d in testing.TESTING_TOOLS}
    assert "api_fixtures" in test_http.IDE_TOOLS
    context = testing.ToolContext(workflow="chat", project_id="web", revision_id="web_2")
    out = testing.api_fixtures({}, context, build=lambda p, r, provider_project_id=None: {
        "project_id": p, "revision_id": r, "provider_project_id": "api", "files": [], "operations": [], "missing": []})
    assert out["state"] == "done" and out["provider_project_id"] == "api"


def test_escalation_ignores_value_changes_and_names_every_front_end():
    from testguard.crossapp import escalate, old_fields

    differences = [{"where": "body", "path": "$.total", "base": "number:12", "candidate": "number:13"},
                   {"where": "body", "path": "$.coupon", "base": "null", "candidate": "<missing>"},
                   {"where": "body", "path": "$.discount_code", "base": "<missing>", "candidate": "null"}]
    report = _provider_report(before="assertSame(null, $response->json('coupon'))",
                              after="assertSame(null, $response->json('discount_code'))", differences=differences)
    assert old_fields(report["test_changes"]["findings"][0], report["routes"][0]) == ["coupon"]
    reads = {**ORDER_UI, "components": [{**ORDER_UI["components"][0], "field_reads": [
        {"call": 0, "path": "coupon", "file": "src/OrderView.tsx", "line": 8, "source": "member"},
        {"call": 0, "path": "total", "file": "src/OrderView.tsx", "line": 9, "source": "member"}]}]}
    consumers = [{"project_id": name, "window": {"base": f"{name}_1", "candidate": f"{name}_2"}, "ui_map": reads,
                  "cases": [], "base_cases": []} for name in ("react", "vue")]
    escalate(report, consumers=consumers)
    other = report["test_changes"]["findings"][0]["other_side"]
    assert other["project_id"] == "react" and other["reads_old_field"] == ["coupon"]
    assert [row["project_id"] for row in other["also"]] == ["vue"] and "_escalated" not in other

    value_only = _provider_report(before="assertSame(12, $response->json('total'))",
                                  after="assertSame(13, $response->json('total'))", differences=differences[:1])
    escalate(value_only, consumers=consumers[:1])
    assert value_only["test_changes"]["findings"][0]["confidence"] == "probable"
