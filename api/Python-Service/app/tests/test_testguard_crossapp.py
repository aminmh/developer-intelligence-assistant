"""Front end and back end together (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 32-46,
Failure 6-7): API mocks in front-end tests, pairing, mock drift, escalation, cross-app targets and recorded fixtures."""

from __future__ import annotations

import json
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
    from testguard.crossapp import CONTRACT, MATCHED_BY_PATH, partners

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
    from testguard.crossapp import match_operation, path_matches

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
