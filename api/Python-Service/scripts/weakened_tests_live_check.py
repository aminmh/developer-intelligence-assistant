"""Live check of the weakened-test and cross-app checks
(plan @.archcore/agent-test-checks/implement-agent-written-test-checks.plan.md T18).

Creates three real back ends, each with an orders API and its own tests, in Git:
  - Laravel (``composer create-project laravel/laravel``, PHPUnit), served with ``php -S``
  - Django (a virtualenv with ``django``, unittest), served with ``manage.py runserver``
  - Express (``npm install express``, Vitest), served with ``node``
and two front ends, React and Vue, whose tests mock ``GET /api/orders/{id}`` with MSW. Both consume the Laravel
API through an uploaded OpenAPI contract.

Then it makes the commit a coding agent typically makes when its change breaks tests: the order total goes up by
one and ``coupon`` is renamed ``discount_code``; in the tests, the expected total is rewritten, the status
assertion is loosened, and the coupon test is skipped. A second OpenAPI version describes the new response.

It checks, with the application code DIA runs (only the regression check's job orchestration is bypassed):
  1. each back end: ``test_skipped``, ``assertion_loosened`` and ``expectation_changed`` appear; the last one
     says the behavior changed, because replaying the route against the two running versions differs;
  2. the contract change event lists the stale MSW mock of each front end (``stale_mocks``);
  3. an ``expectation_changed`` on ``coupon`` (what the agent would have written instead of the skip) is raised to
     ``confirmed`` because both front ends still read and mock ``coupon``, and names both (``other_side``); the
     changed total is not an old field, since the front ends are expected to read it;
  4. the release gate is ``conditional`` until a person accepts each finding, then ``pass``.

    python scripts/weakened_tests_live_check.py [--work DIR] [--php-image php:8.4-cli]

``--php-image`` serves Laravel in that Docker image instead of the local ``php``.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
from agent import default_registry  # noqa: E402
from agent.core.capability import Capability  # noqa: E402
from agent.core.records import TestCaseRecord  # noqa: E402
from agent.core.revision import RevisionContext  # noqa: E402

VENV = f"venv-{sys.platform}"      # the work folder may be set up on the host and checked in a Linux container
# Repositories made on the host and read in a container belong to another user there.
os.environ.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"})

# --- the apps -------------------------------------------------------------------------------------------------

LARAVEL_CONTROLLER = """<?php

namespace App\\Http\\Controllers;

use Illuminate\\Http\\JsonResponse;

class OrderController extends Controller
{
    public function show(string $id): JsonResponse
    {
        if ($id !== '1') {
            return response()->json(['message' => 'Order not found'], 404);
        }
        return response()->json(['id' => 1, 'total' => 12, 'coupon' => null]);
    }
}
"""
LARAVEL_ROUTES = """<?php

use App\\Http\\Controllers\\OrderController;
use Illuminate\\Support\\Facades\\Route;

Route::get('/orders/{id}', [OrderController::class, 'show']);
"""
LARAVEL_TEST = """<?php

namespace Tests\\Feature;

use Tests\\TestCase;

class OrderTest extends TestCase
{
    public function test_show_returns_the_total(): void
    {
        $response = $this->getJson('/api/orders/1');
        $this->assertSame(12, $response->json('total'));
    }

    public function test_missing_order_is_404(): void
    {
        $response = $this->getJson('/api/orders/99');
        $this->assertSame(404, $response->status());
    }

    public function test_coupon_is_empty(): void
    {
        $response = $this->getJson('/api/orders/1');
        $this->assertSame(null, $response->json('coupon'));
    }
}
"""

DJANGO_VIEWS = """from django.http import JsonResponse


def show(request, id):
    if id != 1:
        return JsonResponse({"message": "Order not found"}, status=404)
    return JsonResponse({"id": 1, "total": 12, "coupon": None})
"""
DJANGO_URLS = """from django.urls import path

from orders import views

urlpatterns = [
    path("api/orders/<int:id>", views.show),
]
"""
DJANGO_TEST = """import unittest

from django.test import TestCase


class OrderTests(TestCase):
    def test_show_returns_the_total(self):
        response = self.client.get("/api/orders/1")
        self.assertEqual(response.json()["total"], 12)

    def test_missing_order_is_404(self):
        response = self.client.get("/api/orders/99")
        self.assertEqual(response.status_code, 404)

    def test_coupon_is_empty(self):
        response = self.client.get("/api/orders/1")
        self.assertIsNone(response.json()["coupon"])
"""

EXPRESS_APP = """const express = require('express');

const app = express();

app.get('/api/orders/:id', (req, res) => {
  if (req.params.id !== '1') return res.status(404).json({ message: 'Order not found' });
  return res.json({ id: 1, total: 12, coupon: null });
});

module.exports = app;
if (require.main === module) app.listen(Number(process.env.PORT || 3000), '127.0.0.1');
"""
EXPRESS_TEST = """const request = require('supertest');
const { describe, expect, test } = require('vitest');
const app = require('../app');

describe('orders', () => {
  test('show returns the total', async () => {
    const response = await request(app).get('/api/orders/1');
    expect(response.body.total).toBe(12);
  });

  test('missing order is 404', async () => {
    const response = await request(app).get('/api/orders/99');
    expect(response.status).toBe(404);
  });

  test('coupon is empty', async () => {
    const response = await request(app).get('/api/orders/1');
    expect(response.body.coupon).toBeNull();
  });
});
"""

# (base text, candidate text) replacements: what the agent changes in each back end.
AGENT = {
    "laravel": {"app/Http/Controllers/OrderController.php": [("'total' => 12, 'coupon' => null", "'total' => 13, 'discount_code' => null")],
                "tests/Feature/OrderTest.php": [("assertSame(12,", "assertSame(13,"),
                                                ("$this->assertSame(404, $response->status());", "$this->assertNotNull($response->status());"),
                                                ("public function test_coupon_is_empty(): void\n    {\n",
                                                 "public function test_coupon_is_empty(): void\n    {\n        $this->markTestSkipped('coupon moved');\n")]},
    "django": {"orders/views.py": [('"total": 12, "coupon": None', '"total": 13, "discount_code": None')],
               "orders/tests.py": [('["total"], 12)', '["total"], 13)'),
                                   ("self.assertEqual(response.status_code, 404)", "self.assertTrue(response.status_code)"),
                                   ("    def test_coupon_is_empty", '    @unittest.skip("coupon moved")\n    def test_coupon_is_empty')]},
    "express": {"app.js": [("total: 12, coupon: null", "total: 13, discount_code: null")],
                "test/orders.test.js": [("toBe(12)", "toBe(13)"), ("expect(response.status).toBe(404);", "expect(response.status).toBeTruthy();"),
                                        ("test('coupon is empty'", "test.skip('coupon is empty'")]},
}

REACT_FILES = {
    "package.json": json.dumps({"name": "shop-react", "private": True, "type": "module",
                                "dependencies": {"react": "^19.0.0", "react-dom": "^19.0.0"},
                                "devDependencies": {"vite": "^6.0.0", "vitest": "^2.1.0", "msw": "^2.6.0",
                                                    "@testing-library/react": "^16.0.0"}}, indent=2),
    "src/types.ts": "export interface Order {\n  id: number;\n  total: number;\n  coupon: string | null;\n}\n",
    "src/api.ts": ("import type { Order } from './types';\n\n"
                   "export async function getOrder(id: number): Promise<Order> {\n"
                   "  const response = await fetch(`/api/orders/${id}`);\n  return response.json();\n}\n"),
    "src/OrderView.tsx": ("import { useEffect, useState } from 'react';\nimport { getOrder } from './api';\n"
                          "import type { Order } from './types';\n\n"
                          "export function OrderView({ id }: { id: number }) {\n"
                          "  const [order, setOrder] = useState<Order | null>(null);\n"
                          "  useEffect(() => { getOrder(id).then(setOrder); }, [id]);\n"
                          "  if (!order) return <p>Loading</p>;\n"
                          "  return <p>Total {order.total} {order.coupon ?? 'no coupon'}</p>;\n}\n"),
    "src/App.tsx": ("import { OrderView } from './OrderView';\n\n"
                    "export default function App() {\n  return <OrderView id={1} />;\n}\n"),
    "src/OrderView.test.tsx": ("import { http, HttpResponse } from 'msw';\nimport { setupServer } from 'msw/node';\n"
                               "import { render, screen } from '@testing-library/react';\n"
                               "import { expect, test } from 'vitest';\nimport { OrderView } from './OrderView';\n\n"
                               "const server = setupServer(\n"
                               "  http.get('/api/orders/:id', () => HttpResponse.json({ id: 1, total: 12, coupon: null })),\n);\n\n"
                               "test('shows the total', async () => {\n  server.listen();\n  render(<OrderView id={1} />);\n"
                               "  expect(await screen.findByText(/Total 12/)).toBeTruthy();\n});\n"),
}
VUE_FILES = {
    "package.json": json.dumps({"name": "shop-vue", "private": True, "type": "module",
                                "dependencies": {"vue": "^3.5.0"},
                                "devDependencies": {"vite": "^6.0.0", "vitest": "^2.1.0", "msw": "^2.6.0",
                                                    "@vue/test-utils": "^2.4.0"}}, indent=2),
    "src/api.ts": ("export interface Order {\n  id: number;\n  total: number;\n  coupon: string | null;\n}\n\n"
                   "export async function getOrder(id: number): Promise<Order> {\n"
                   "  const response = await fetch(`/api/orders/${id}`);\n  return response.json();\n}\n"),
    "src/components/OrderView.vue": ("<script setup lang=\"ts\">\nimport { ref, onMounted } from 'vue';\n"
                                     "import { getOrder, type Order } from '../api';\n\n"
                                     "const order = ref<Order | null>(null);\n"
                                     "onMounted(async () => { order.value = await getOrder(1); });\n</script>\n\n"
                                     "<template>\n  <p v-if=\"order\">Total {{ order.total }} {{ order.coupon }}</p>\n</template>\n"),
    "src/App.vue": ("<script setup lang=\"ts\">\nimport OrderView from './components/OrderView.vue';\n</script>\n\n"
                    "<template>\n  <OrderView />\n</template>\n"),
    "src/components/OrderView.test.ts": ("import { http, HttpResponse } from 'msw';\nimport { setupServer } from 'msw/node';\n"
                                         "import { mount, flushPromises } from '@vue/test-utils';\n"
                                         "import { expect, test } from 'vitest';\nimport OrderView from './OrderView.vue';\n\n"
                                         "const server = setupServer(\n"
                                         "  http.get('/api/orders/:id', () => HttpResponse.json({ id: 1, total: 12, coupon: null })),\n);\n\n"
                                         "test('shows the total', async () => {\n  server.listen();\n  const wrapper = mount(OrderView);\n"
                                         "  await flushPromises();\n  expect(wrapper.text()).toContain('Total 12');\n});\n"),
}


def openapi(new: bool) -> bytes:
    fields = {"id": {"type": "integer"}, "total": {"type": "integer"},
              ("discount_code" if new else "coupon"): {"type": "string", "nullable": True}}
    return json.dumps({"openapi": "3.0.3", "info": {"title": "Shop", "version": "2" if new else "1"},
                       "servers": [{"url": "/api"}],
                       "paths": {"/orders/{id}": {"get": {"operationId": "showOrder", "parameters": [
                           {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                           "responses": {"200": {"description": "The order", "content": {"application/json": {
                               "schema": {"$ref": "#/components/schemas/Order"}}}},
                               "404": {"description": "Not found"}}}}},
                       "components": {"schemas": {"Order": {"type": "object", "required": ["id", "total"],
                                                            "properties": fields}}}}).encode()


# --- helpers ----------------------------------------------------------------------------------------------------

def sh(command: list[str], cwd: pathlib.Path, **kwargs: Any) -> subprocess.CompletedProcess:
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise RuntimeError(f"{' '.join(command)} failed in {cwd}:\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}")
    return result


def write(root: pathlib.Path, files: dict[str, str]) -> None:
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content)


def commit(root: pathlib.Path, message: str) -> str:
    sh(["git", "add", "-A"], root)
    sh(["git", "-c", "user.name=agent", "-c", "user.email=agent@example.invalid", "commit", "-qm", message], root)
    return sh(["git", "rev-parse", "HEAD"], root).stdout.strip()


def git_init(root: pathlib.Path, ignore: list[str]) -> None:
    (root / ".gitignore").write_text("\n".join(ignore) + "\n")
    if not (root / ".git").exists():
        sh(["git", "init", "-q", "-b", "main"], root)


def context_at(root: pathlib.Path, sha: str) -> RevisionContext:
    """The revision as DIA indexes it: the committed tree, nothing installed."""
    archive = subprocess.run(["git", "archive", "--format=zip", sha], cwd=root, capture_output=True, check=True).stdout
    target = pathlib.Path(tempfile.mkdtemp(prefix=f"{root.name}-{sha[:7]}-"))
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        bundle.extractall(target)
    return RevisionContext.from_directory(target)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fetch(url: str) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return {"status": response.status, "headers": dict(response.headers), "body": response.read()}
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "headers": dict(exc.headers), "body": exc.read()}


def replay(serve: list[str], cwd: pathlib.Path, port: int, paths: list[str], env: dict[str, str] | None = None,
           wait: float = 2.0) -> dict[str, dict[str, Any]]:
    server = subprocess.Popen(serve, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env={**os.environ, **(env or {})})
    try:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.2)
        time.sleep(wait)
        return {path: fetch(f"http://127.0.0.1:{port}{path}") for path in paths}
    finally:
        server.terminate()
        server.wait(timeout=10)


# --- setup ------------------------------------------------------------------------------------------------------

def setup_laravel(work: pathlib.Path) -> pathlib.Path:
    root = work / "laravel"
    if not (root / "artisan").exists():
        sh(["composer", "create-project", "laravel/laravel:^13", "laravel", "--no-interaction", "--quiet"], work,
           timeout=900)
    bootstrap = root / "bootstrap/app.php"
    text = bootstrap.read_text()
    if "routes/api.php" not in text:     # skeletons route only web.php until `install:api`
        text = text.replace("web: __DIR__.'/../routes/web.php',",
                            "web: __DIR__.'/../routes/web.php',\n        api: __DIR__.'/../routes/api.php',", 1)
        bootstrap.write_text(text)
    write(root, {"app/Http/Controllers/OrderController.php": LARAVEL_CONTROLLER, "routes/api.php": LARAVEL_ROUTES,
                 "tests/Feature/OrderTest.php": LARAVEL_TEST})
    git_init(root, ["/vendor", "/node_modules", ".env", "/storage/*.key", "/database/*.sqlite"])
    return root


def setup_django(work: pathlib.Path) -> pathlib.Path:
    root = work / "django"
    root.mkdir(exist_ok=True)
    if not (root / VENV).exists():
        sh([sys.executable, "-m", "venv", VENV], root)
        sh([f"{VENV}/bin/pip", "install", "-q", "django"], root, timeout=600)
    if not (root / "manage.py").exists():
        sh([f"{VENV}/bin/django-admin", "startproject", "shop", "."], root)
        sh([f"{VENV}/bin/python", "manage.py", "startapp", "orders"], root)
    settings = root / "shop/settings.py"
    text = settings.read_text()
    if "'orders'" not in text:
        settings.write_text(text.replace("INSTALLED_APPS = [", "INSTALLED_APPS = [\n    'orders',", 1))
    write(root, {"orders/views.py": DJANGO_VIEWS, "orders/tests.py": DJANGO_TEST,
                 "shop/urls.py": DJANGO_URLS.replace("from orders import views", "from orders import views")})
    git_init(root, ["venv-*/", "__pycache__/", "db.sqlite3"])
    return root


def setup_express(work: pathlib.Path) -> pathlib.Path:
    root = work / "express"
    root.mkdir(exist_ok=True)
    if not (root / "node_modules/express").exists():
        (root / "package.json").write_text(json.dumps({"name": "shop-express", "private": True,
                                                        "scripts": {"start": "node app.js", "test": "vitest run"}}))
        sh(["npm", "install", "--no-audit", "--no-fund", "-s", "express@5"], root, timeout=600)
        sh(["npm", "install", "--no-audit", "--no-fund", "-s", "-D", "vitest", "supertest"], root, timeout=600)
    write(root, {"app.js": EXPRESS_APP, "test/orders.test.js": EXPRESS_TEST})
    git_init(root, ["node_modules/"])
    return root


def apply_agent(root: pathlib.Path, edits: dict[str, list[tuple[str, str]]]) -> None:
    for path, pairs in edits.items():
        file = root / path
        text = file.read_text()
        for old, new in pairs:
            if old not in text:
                raise RuntimeError(f"{path}: the agent's edit does not apply ({old!r})")
            text = text.replace(old, new, 1)
        file.write_text(text)


# --- the checks -------------------------------------------------------------------------------------------------

def routes_of(context: RevisionContext) -> list[Any]:
    return list(default_registry().collect(Capability.ROUTE_ANALYSIS, context).records)


def weakened(name: str, root: pathlib.Path, serve: list[str], port: int, env: dict[str, str] | None,
             base: str, candidate: str) -> tuple[bool, dict[str, Any]]:
    """Clauses 5-15 on one back end, with replay against the running app on both commits."""
    from regression.diff import compare
    from testguard.service import check_contexts

    sh(["git", "checkout", "-q", base], root)
    before = replay(serve, root, port, ["/api/orders/1", "/api/orders/99"], env)
    sh(["git", "checkout", "-q", candidate], root)
    after = replay(serve, root, port, ["/api/orders/1", "/api/orders/99"], env)
    sh(["git", "checkout", "-q", "main"], root)
    old, new = context_at(root, base), context_at(root, candidate)
    routes = []
    for record in routes_of(new):
        if "orders" not in record.path:
            continue
        rows = [{"path": path, **compare(before[path], after[path])} for path in before]
        differing = [row for row in rows if not row["equal"]]
        routes.append({"method": record.methods[0], "path": record.path, "handler_path": record.file,
                       "verdict": "suspected_regression" if differing else "unchanged",
                       "replay": {"probes": len(rows), "differing": len(differing),
                                  "differences": [{"path": row["path"], "differences": row["differences"][:10]}
                                                  for row in differing]}})
    changed = sh(["git", "diff", "--name-only", base, candidate], root).stdout.split()
    report = {"check_id": f"rc_live_{name}", "project_id": name, "base_revision_id": base,
              "candidate_revision_id": candidate, "routes": routes,
              "symbols": [{"path": path, "fqn": path, "role": "test" if "test" in path.lower() else "production"}
                          for path in changed], "tests": [], "tier": "replay",
              "static_rule_changes": {"state": "done"}, "coverage": "full"}
    report["test_changes"] = check_contexts(old, new, report)
    from testguard.compare import link_behavior
    link_behavior(report)
    signals = {f["signal"]: f for f in report["test_changes"]["findings"]}
    expectation = signals.get("expectation_changed") or {}
    ok = ({"test_skipped", "assertion_loosened", "expectation_changed"} <= set(signals)
          and expectation.get("behavior_changed") is True)
    print(f"--- {name}: routes {[r['method'] + ' ' + r['path'] for r in routes]}; replay differences "
          f"{[d['path'] for r in routes for row in r['replay']['differences'] for d in row['differences']]}")
    for finding in report["test_changes"]["findings"]:
        print(f"    {finding['signal']:<20} {finding['confidence']:<9} {finding['test_id']}  "
              f"{finding['before']!r} -> {finding['after']!r}  behavior_changed={finding['behavior_changed']}")
    if report["test_changes"]["gaps"]:
        print("    gaps:", report["test_changes"]["gaps"])
    return ok, report


def front_end_inputs(root: pathlib.Path) -> tuple[dict[str, Any], list[Any]]:
    from projects.ui_source.ui_map import build_ui_map

    context = RevisionContext.from_directory(root)
    cases = [r for r in default_registry().collect(Capability.TEST_ASSERTIONS, context).records
             if isinstance(r, TestCaseRecord)]
    return build_ui_map(root), cases


class _Registry:
    """The revision registry the contract service asks for commit details; nothing is indexed in this check."""

    def get_by_revision_id(self, project_id: str, revision_id: str) -> None:
        return None


def cross_app(work: pathlib.Path, fronts: dict[str, pathlib.Path], laravel_report: dict[str, Any]) -> tuple[bool, bool]:
    """Clauses 37-38: stale mocks on the contract event, for both front ends; escalation of a coupon expectation."""
    from api_contracts.service import ContractService
    from api_contracts.store import ContractStore
    from testguard.crossapp import escalate

    store = ContractStore(work / "contracts")
    service = ContractService(store, registry=_Registry(), storage=None, fetcher=lambda _url: b"")
    source = store.create_source("laravel", "upload", "Shop API", {})
    store.attach(source["source_id"], "laravel", "provider")
    inputs = {name: front_end_inputs(root) for name, root in fronts.items()}
    for name in fronts:
        store.attach(source["source_id"], name, "consumer")
    service.ingest_upload(source["source_id"], openapi(False))
    service.ingest_upload(source["source_id"], openapi(True))
    events = store.list_events([source["source_id"]], kinds=("contract",))
    event = store.get_event(events[-1]["event_id"])
    print(f"--- contract event {event['kind']} {event.get('max_severity')}: "
          f"{[item.get('message') for item in event['items']]}")
    stale_ok = True
    for name in fronts:
        ui_map, cases = inputs[name]
        ui = {**ui_map, "revision_id": f"{name}_rev"}
        detail = service.event_detail(event["event_id"], name, ui_map_loader=lambda *_a, ui=ui: ui,
                                      test_loader=lambda *_a, cases=cases: cases)
        stale = detail.get("stale_mocks") or []
        print(f"    {name}: {len(ui_map.get('http_calls') or [])} request(s), {sum(len(c.api_mocks) for c in cases)} "
              f"mock(s); stale_mocks {stale}; notes {detail.get('notes')}")
        stale_ok = stale_ok and any("coupon" in row.get("fields", []) for row in stale)

    # The skipped coupon test hides that the response lost `coupon`; an agent that had instead rewritten the
    # expectation would get the confirmed escalation, because both front ends still read the field.
    probe = json.loads(json.dumps(laravel_report))
    probe["test_changes"]["findings"] = [{
        "id": "coupon", "signal": "expectation_changed", "confidence": "probable", "file": "tests/Feature/OrderTest.php",
        "test_id": "Tests\\Feature\\OrderTest::test_coupon_is_empty", "line": 25,
        "before": "assertSame(null, $response->json('coupon'))",
        "after": "assertSame(null, $response->json('discount_code'))",
        "reaches": [f"{r['method']} {r['path']}" for r in probe["routes"]], "behavior_changed": False,
        "other_side": None}]
    consumers = [{"project_id": name, "window": {"base": f"{name}_rev", "candidate": f"{name}_rev"},
                  "ui_map": inputs[name][0], "cases": inputs[name][1], "base_cases": []} for name in fronts]
    escalate(probe, consumers=consumers)
    finding = probe["test_changes"]["findings"][0]
    other = finding["other_side"] or {}
    named = [other.get("project_id"), *(row["project_id"] for row in other.get("also") or [])]
    print(f"    escalation: confidence {finding['confidence']}; front ends {named}; "
          f"{ {k: other.get(k) for k in ('operation', 'fields', 'reads_old_field', 'stale_mocks')} }")
    escalated = finding["confidence"] == "confirmed" and other.get("fields") == ["coupon"] and set(named) == set(fronts)
    return stale_ok, escalated


def gate(work: pathlib.Path, reports: dict[str, dict[str, Any]]) -> bool:
    """Clauses 17-21: conditional until a person accepts each weakened-test finding, then pass."""
    from release.gate import evaluate
    from release.store import ReleaseStore

    store = ReleaseStore(work / "release.sqlite3")
    ok = True
    for name, report in reports.items():
        check = {"check_id": report["check_id"], "project_id": name, "state": "done",
                 "base_revision_id": report["base_revision_id"], "report": report}
        first = evaluate(check, store=store)
        pending = [f for f in first["findings"] if f["effect"] == "needs_acceptance"]
        for finding in pending:     # what the browser's Accept button stores, through the same store
            store.accept(name, report["check_id"], finding["finding_id"], user="reviewer@example.invalid",
                         reason="Checked: the total changed on purpose.", acceptance_key=finding["acceptance_key"],
                         base_revision_id=report["base_revision_id"])
        second = evaluate(check, store=store)
        tests_row = next(row for row in first["checks"] if row["name"] == "tests")
        print(f"--- gate {name}: {first['outcome']} ({first['reason']}; tests check {tests_row['status']}) with "
              f"{len(pending)} finding(s) to accept -> {second['outcome']} ({second['reason']})")
        ok = ok and first["outcome"] == "conditional" and bool(pending) and second["outcome"] == "pass"
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--work", default=str(pathlib.Path(tempfile.gettempdir()) / "weakened-tests-live-check"))
    parser.add_argument("--php-image", default="")
    options = parser.parse_args()
    work = pathlib.Path(options.work).resolve()
    work.mkdir(parents=True, exist_ok=True)

    laravel, django, express = setup_laravel(work), setup_django(work), setup_express(work)
    fronts = {}
    for name, files in (("react", REACT_FILES), ("vue", VUE_FILES)):
        root = work / name
        shutil.rmtree(root, ignore_errors=True)
        write(root, files)
        fronts[name] = root

    commits = {}
    for root, name in ((laravel, "laravel"), (django, "django"), (express, "express")):
        tags = sh(["git", "tag", "--list"], root).stdout.split() if (root / ".git").exists() else []
        if "candidate" not in tags:      # a rerun reuses the two commits
            base = commit(root, "orders API with tests")
            sh(["git", "tag", "base"], root)
            apply_agent(root, AGENT[name])
            commit(root, "raise totals by one; rename coupon; fix the tests")
            sh(["git", "tag", "candidate"], root)
        else:                            # setup rewrote the base files; the tagged commits stand
            sh(["git", "checkout", "-q", "-f", "main"], root)
            sh(["git", "reset", "-q", "--hard", "candidate"], root)
        commits[name] = tuple(sh(["git", "rev-parse", tag], root).stdout.strip() for tag in ("base", "candidate"))

    port = free_port()
    if options.php_image:
        laravel_serve = ["docker", "run", "--rm", "-v", f"{laravel}:{laravel}", "-w", str(laravel),
                         "-p", f"127.0.0.1:{port}:{port}", options.php_image, "php", "-S", f"0.0.0.0:{port}", "-t", "public"]
    else:
        laravel_serve = ["php", "-d", "display_errors=stderr", "-S", f"127.0.0.1:{port}", "-t", "public"]
    if not (laravel / ".env").exists():
        shutil.copy(laravel / ".env.example", laravel / ".env")
        sh(["php", "artisan", "key:generate", "-q"], laravel)
    servers = {
        "laravel": (laravel_serve, port, None),
        "django": ([f"{VENV}/bin/python", "manage.py", "runserver", f"127.0.0.1:{(dport := free_port())}", "--noreload"],
                   dport, None),
        "express": (["node", "app.js"], (eport := free_port()), {"PORT": str(eport)}),
    }
    results, reports = {}, {}
    for name, root in (("laravel", laravel), ("django", django), ("express", express)):
        serve, server_port, env = servers[name]
        results[f"{name}: skip, loosened, rewritten expectation with behavior change"], reports[name] = weakened(
            name, root, serve, server_port, env, *commits[name])
    stale_ok, escalated = cross_app(work, fronts, reports["laravel"])
    results["stale MSW mocks listed for react and vue"] = stale_ok
    results["coupon expectation escalated by the front ends"] = escalated
    results["gate conditional until accepted, then pass"] = gate(work, reports)
    print("\nRESULTS:", json.dumps(results, indent=2))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
