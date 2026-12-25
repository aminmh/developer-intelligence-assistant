"""JavaScript language and framework plugins: Express, NestJS, Next.js API routes and front-end pages.

Plan: @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md. Decisions:
@.archcore/test-bootstrapper/javascript-facts-come-from-tree-sitter.adr.md and
@.archcore/test-bootstrapper/javascript-tests-call-the-running-app.adr.md. Nothing here runs project code.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import default_registry
from agent.core.capability import Capability
from agent.core.js_facts import build_facts
from agent.core.records import PageRecord
from agent.core.revision import RevisionContext
from regression.characterize import build_bundle
from regression.pages import page_origin, page_tests

EXPRESS = {
    "package.json": '{"name":"shop","scripts":{"start":"node src/server.js"},"dependencies":{"express":"^4.19.2","zod":"^3.0.0"},"devDependencies":{"jest":"^29.0.0","supertest":"^7.0.0"}}',
    "package-lock.json": '{"name":"shop","lockfileVersion":3,"packages":{"":{"name":"shop"},"node_modules/express":{"version":"4.19.2"},"node_modules/jest":{"version":"29.7.0","dev":true},"node_modules/zod":{"version":"3.23.8"}}}',
    ".env.example": "PORT=4000\nDATABASE_URL=postgres://x\n",
    "src/server.js": """const app = require('./app');
const PORT = process.env.PORT || 4000;
app.listen(PORT, () => console.log('up'));
""",
    "src/app.js": """const express = require('express');
const users = require('./routes/users');
const { health } = require('./controllers/health');

const app = express();
app.use(express.json());
app.get('/health', health);
app.use('/api/users', users);
app.use('/api/orders', require('./routes/orders'));
app.get('env');
module.exports = app;
""",
    "src/controllers/health.js": "exports.health = (req, res) => res.json({ ok: true });\n",
    "src/routes/users.js": """const { Router } = require('express');
const { z } = require('zod');
const router = Router();
const UserIn = z.object({ name: z.string() });
router.get('/', list);
router.get('/:id', (req, res) => res.json({}));
router.route('/:id/avatar').get(getAvatar).put(putAvatar);
function list(req, res) { res.json([]); }
module.exports = router;
""",
    "src/routes/orders.js": """import express from 'express';
const router = express.Router();
router.post('/', create);
router.delete('/:id?', remove);
export default router;
""",
    "seeds/01_users.js": "exports.seed = async () => {};\n",
    "test/users.test.js": """const request = require('supertest');
const app = require('../src/app');
describe('users', () => {
  it('lists users', async () => { await request(app).get('/api/users?x=1').expect(200); });
  test('health', () => fetch('http://localhost:4000/health'));
});
""",
}

NEST = {
    "package.json": '{"name":"api","scripts":{"start":"nest start","start:prod":"node dist/main"},"dependencies":{"@nestjs/core":"^10.0.0","@nestjs/common":"^10.0.0","class-validator":"^0.14.0","express":"^4.0.0"}}',
    "src/main.ts": """import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';
async function bootstrap() {
  const app = await NestFactory.create(AppModule);
  app.setGlobalPrefix('api');
  await app.listen(3001);
}
bootstrap();
""",
    "src/users/users.controller.ts": """import { Controller, Get, Post, Param, Body, Delete } from '@nestjs/common';
import { CreateUserDto } from './create-user.dto';
@Controller('users')
export class UsersController {
  @Get()
  findAll() { return []; }
  @Get(':id')
  findOne(@Param('id') id: string) { return {}; }
  @Post()
  create(@Body() dto: CreateUserDto) { return dto; }
  @Delete([':id', ':id/force'])
  remove() {}
}
""",
    "src/health.controller.ts": """import { Controller, Get } from '@nestjs/common';
@Controller({ path: 'health' })
export class HealthController {
  @Get()
  check() { return { ok: true }; }
}
""",
    "src/users/create-user.dto.ts": """import { IsString } from 'class-validator';
export class CreateUserDto {
  @IsString()
  name: string;
}
""",
}

NEXT = {
    "package.json": '{"name":"web","scripts":{"dev":"next dev","build":"next build","start":"next start"},"dependencies":{"next":"14.2.5","react":"18.3.1","react-dom":"18.3.1"}}',
    "app/api/orders/route.ts": """export async function GET() { return Response.json([]); }
export const POST = async (req: Request) => Response.json({}, { status: 201 });
""",
    "app/api/orders/[id]/route.ts": "export async function GET() { return Response.json({}); }\nexport async function DELETE() {}\n",
    "app/(shop)/api/cart/route.ts": "export function PATCH() {}\n",
    "pages/api/legacy/[...slug].ts": "export default function handler(req, res) { res.status(200).json({}); }\n",
    "app/page.tsx": "export default function Home() { return <main>Home</main>; }\n",
    "app/orders/[id]/page.tsx": "export default function Order() { return <main>Order</main>; }\n",
    "app/about/page.tsx": "export default function About() { return <main>About</main>; }\n",
}

REACT = {
    "package.json": '{"name":"spa","dependencies":{"react":"18.3.1","react-dom":"18.3.1","react-router-dom":"6.26.0"},"devDependencies":{"vite":"5.0.0"}}',
    "src/main.tsx": """import { createBrowserRouter } from 'react-router-dom';
import Home from './Home';
import Orders from './Orders';
import Order from './Order';
export const router = createBrowserRouter([
  { path: '/', element: <Home /> },
  { path: '/orders', element: <Orders /> },
  { path: '/orders/:id', element: <Order /> },
  { path: '*', element: <Home /> },
]);
""",
    "src/Home.tsx": "export default function Home() { return <h1>Home</h1>; }\n",
    "src/Orders.tsx": "export default function Orders() { return <h1>Orders</h1>; }\n",
    "src/Order.tsx": "export default function Order() { return <h1>Order</h1>; }\n",
}


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def collect(root: Path, capability: Capability):
    return default_registry().collect(capability, RevisionContext.from_directory(root))


def routes(root: Path) -> set[tuple[tuple[str, ...], str, str | None]]:
    return {(r.methods, r.path, r.handler) for r in collect(root, Capability.ROUTE_ANALYSIS).records}


def test_facts_resolve_require_import_and_exports(tmp_path):
    write(tmp_path, {**EXPRESS, "node_modules/express/index.js": "module.exports = 1;", "dist/x.js": "x"})
    facts = build_facts(RevisionContext.from_directory(tmp_path))
    app = facts.modules["src/app.js"]
    assert app.imports["users"].path == "src/routes/users.js" and app.imports["express"].path is None
    assert app.imports["health"].name == "health"            # const { health } = require(...)
    assert set(facts.modules["src/controllers/health.js"].exports) == {"health"}
    assert "default" in facts.modules["src/routes/orders.js"].exports
    assert not any(path.startswith(("node_modules", "dist")) for path in facts.modules)


def test_detection_picks_the_back_end_framework(tmp_path):
    registry = default_registry()
    for name, files, expected in (("e", EXPRESS, [("express", "4.19.2")]), ("n", NEST, [("nestjs", None)]),
                                  ("x", NEXT, [("nextjs", None), ("react", "18.3.1")])):
        profile = registry.detect(RevisionContext.from_directory(write(tmp_path / name, files)).project)
        assert [(f.name, f.version) for f in profile.frameworks] == expected   # NestJS hides its Express dependency


def test_express_routes_follow_routers_mounts_and_route_chains(tmp_path):
    assert routes(write(tmp_path, EXPRESS)) == {
        (("GET",), "/health", "health"),
        (("GET",), "/api/users", "list"),
        (("GET",), "/api/users/{id}", None),                       # an inline handler has no name
        (("GET",), "/api/users/{id}/avatar", "getAvatar"),
        (("PUT",), "/api/users/{id}/avatar", "putAvatar"),          # router.route('/:id/avatar').get(...).put(...)
        (("POST",), "/api/orders", "create"),                       # app.use('/api/orders', require('./routes/orders'))
        (("DELETE",), "/api/orders/{id}", "remove"),                # optional :id?
    }                                                               # app.get('env') is a setting, not a route


def test_nest_routes_combine_global_prefix_controller_and_method_paths(tmp_path):
    assert routes(write(tmp_path, NEST)) == {
        (("GET",), "/api/health", "HealthController::check"),       # @Controller({ path: 'health' })
        (("GET",), "/api/users", "UsersController::findAll"),
        (("GET",), "/api/users/{id}", "UsersController::findOne"),
        (("POST",), "/api/users", "UsersController::create"),
        (("DELETE",), "/api/users/{id}", "UsersController::remove"),
        (("DELETE",), "/api/users/{id}/force", "UsersController::remove"),   # an array of paths
    }


def test_next_api_routes_come_from_route_files_and_pages_api(tmp_path):
    root = write(tmp_path, NEXT)
    assert routes(root) == {
        (("GET",), "/api/orders", "app/api/orders/route.ts::GET"),
        (("POST",), "/api/orders", "app/api/orders/route.ts::POST"),         # export const POST = ...
        (("GET",), "/api/orders/{id}", "app/api/orders/[id]/route.ts::GET"),
        (("DELETE",), "/api/orders/{id}", "app/api/orders/[id]/route.ts::DELETE"),
        (("PATCH",), "/api/cart", "app/(shop)/api/cart/route.ts::PATCH"),     # a route group adds no segment
        (("ANY",), "/api/legacy/{slug}", "pages/api/legacy/[...slug].ts::default"),
    }
    pages = {(p.path, p.params) for p in collect(root, Capability.PAGE_ROUTES).records}
    assert pages == {("/", ()), ("/about", ()), ("/orders/{id}", ("id",))}


def test_front_end_pages_come_from_the_router(tmp_path):
    pages = collect(write(tmp_path, REACT), Capability.PAGE_ROUTES).records
    assert [(p.framework, p.path, p.component) for p in sorted(pages, key=lambda p: p.path)] == [
        ("react", "/", "Home"), ("react", "/orders", "Orders"), ("react", "/orders/{id}", "Order")]   # '*' left out


def test_tests_packages_hints_and_templates(tmp_path):
    root = write(tmp_path / "e", EXPRESS)
    tests = collect(root, Capability.TEST_CONVENTIONS).records
    assert [(t.framework, t.methods) for t in tests] == [("jest", ("lists users", "health"))]
    assert set(tests[0].references) == {"/api/users", "/health", "src/app.js"}
    packages = {(p.name, p.version, p.dev) for p in collect(root, Capability.INSTALLED_PACKAGES).records}
    assert packages == {("express", "4.19.2", False), ("jest", "29.7.0", True), ("zod", "3.23.8", False)}
    assert [(h.kind, h.name) for h in collect(root, Capability.RUN_HINTS).records] == [
        ("command", "npm ci"), ("command", "cp .env.example .env"), ("env", "PORT"), ("env", "DATABASE_URL"),
        ("command", "npm start"), ("port", "4000")]                # process.env.PORT || 4000
    assert [(h.kind, h.name) for h in collect(root, Capability.PROBE_HINTS).records] == [
        ("seeder", "01_users"), ("validation", "UserIn")]
    nest = write(tmp_path / "n", NEST)
    assert ("validation", "CreateUserDto") in [(h.kind, h.name) for h in collect(nest, Capability.PROBE_HINTS).records]
    assert [h.name for h in collect(nest, Capability.RUN_HINTS).records][-2:] == ["npm start", "3001"]
    next_hints = [h.name for h in collect(write(tmp_path / "x", NEXT), Capability.RUN_HINTS).records]
    assert next_hints == ["npm install", "npm run build", "npm start", "3000"]


RECORDED = {"status": 200, "headers": {"content-type": "application/json"}, "body_sha256": "h", "error": None,
            "body": json.dumps({"data": {"id": 1, "note": "O'Brien \\ said \"hi\"", "paid": True, "coupon": None,
                                         "dotted.key": 1}}).encode()}
PROBES = [{"probe_id": "p1", "order": 0, "method": "GET", "path": "/api/orders/1", "template": "/api/orders/1",
           "headers": {}, "body": None}]


@pytest.mark.parametrize("name,files,origin", [("express", EXPRESS, "http://localhost:4000"),
                                               ("nestjs", NEST, "http://localhost:3001"),
                                               ("nextjs", NEXT, "http://localhost:3000")])
def test_node_test_files_name_their_block_after_the_bundle(tmp_path, name, files, origin):
    templates = collect(write(tmp_path, files), Capability.CHARACTERIZATION_TESTS).records
    assert [(t.framework, t.runner, t.verified_range != ()) for t in templates] == [(name, "node:test", True)]
    check = {"check_id": "rc_0123456789abcdef", "base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [], "symbols": []}}
    bundle = build_bundle(check, PROBES, {"run_id": "r", "summary": {"noise": {}}}, lambda _r, _p: RECORDED, {}, templates)
    tests = next(f for f in bundle["files"] if f["kind"] == "route_tests")
    assert tests["path"] == "tests/characterization/RegressionCheck89Abcdef.test.mjs"
    content = tests["content"]
    assert f"process.env.BASE_URL || '{origin}'" in content and "describe('RegressionCheck89Abcdef'" in content
    assert "assert.deepStrictEqual(data['data']['dotted.key'], 1);" in content
    assert "redirect: 'manual'" in content and "q=0.9" in content    # replay's Accept header, no redirects followed


def test_pages_get_a_playwright_file_and_parameter_pages_are_listed_as_not_covered(tmp_path):
    root = write(tmp_path, REACT)
    pages = collect(root, Capability.PAGE_ROUTES).records
    check = {"check_id": "rc_0123456789abcdef", "base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [], "symbols": []}}
    bundle = build_bundle(check, [], None, None, {}, [], pages=list(pages))
    page_file = next(f for f in bundle["files"] if f["kind"] == "page_tests")
    assert page_file["path"] == "tests/characterization/RegressionCheck89Abcdef.pages.spec.ts" and page_file["tests"] == 2
    assert "'http://localhost:5173'" in page_file["content"] and "ariaSnapshot()" in page_file["content"]
    assert "toMatchSnapshot('orders.aria.txt')" in page_file["content"]
    assert [s["probe"] for s in bundle["skipped"] if s["probe"].startswith("page")] == ["page /orders/{id}"]
    assert "Playwright" in next(f for f in bundle["files"] if f["kind"] == "readme")["content"]


@pytest.mark.parametrize("folder", ["", "web/"])
@pytest.mark.parametrize("package,port", [("vite", 5173), ("@vue/cli-service", 8080), ("nuxt", 3000), (None, 3000)])
def test_page_tests_open_the_dev_server_the_front_end_plugin_names(tmp_path, folder, package, port):
    manifest = {"dependencies": {"vue": "3.4.0", "vue-router": "4.3.0"}, "devDependencies": {package: "1.0.0"} if package else {}}
    router = "import { createRouter } from 'vue-router';\nexport default createRouter({ routes: [{ path: '/cart', component: Cart }] });\n"
    pages = collect(write(tmp_path, {f"{folder}package.json": json.dumps(manifest), f"{folder}src/router.ts": router}),
                    Capability.PAGE_ROUTES).records
    assert pages and page_origin(pages) == f"http://localhost:{port}"


def test_only_the_first_fifty_pages_get_a_test_and_the_rest_are_listed():
    pages = [PageRecord("react", f"/p{i:02}", None, "src/main.tsx", 1) for i in range(52)]
    file, skipped = page_tests(pages, "RegressionCheckX", page_origin(pages))
    assert file["tests"] == 50 and [s["probe"] for s in skipped] == ["page /p50", "page /p51"]


def test_javascript_frameworks_name_their_guides_without_a_revision():
    from agent import default_registry
    from agent.core.capability import Capability
    from knowledge.providers.doc_source import applies

    by_name = {p.name: p for p in default_registry().frameworks.values()}
    packages = {name: [s.package for s in by_name[name].provide(Capability.DOC_SOURCES, None)]
                for name in ("express", "nestjs", "nextjs")}
    assert packages == {"express": ["express"], "nestjs": ["@nestjs/core"], "nextjs": ["next", "next"]}
    next_sources = by_name["nextjs"].provide(Capability.DOC_SOURCES, None)
    assert [applies(s, "14.0.4") for s in next_sources] == [False, False]   # route handlers came in 14.1
    assert [applies(s, "16.0.1") for s in next_sources] == [False, True]


NEST_ROUTER = {
    "package.json": NEST["package.json"],
    "tsconfig.json": '{\n  // comments are allowed\n  "compilerOptions": {"baseUrl": ".", "paths": {"@admin/*": ["src/admin/*"], "#shared": ["src/shared/index.ts"]},},\n}',
    "src/main.ts": NEST["src/main.ts"],
    "src/app.module.ts": """import { Module } from '@nestjs/common';
import { RouterModule } from '@nestjs/core';
import { AdminModule } from '@admin/admin.module';
import { ReportsModule } from '@admin/reports/reports.module';
import { AuditModule } from '#shared';
import { HealthController } from './health.controller';
@Module({
  controllers: [HealthController],
  imports: [
    AdminModule,
    ReportsModule,
    AuditModule,
    RouterModule.register([
      { path: 'admin', module: AdminModule, children: [{ path: 'reports', module: ReportsModule }, AuditModule] },
    ]),
  ],
})
export class AppModule {}
""",
    "src/admin/admin.module.ts": """import { Module } from '@nestjs/common';
import { DashboardController } from './dashboard.controller';
@Module({ controllers: [DashboardController] })
export class AdminModule {}
""",
    "src/admin/dashboard.controller.ts": """import { Controller, Get } from '@nestjs/common';
@Controller('dashboard')
export class DashboardController {
  @Get()
  show() {}
}
""",
    "src/admin/reports/reports.module.ts": """import { Module } from '@nestjs/common';
import { ReportsController } from './reports.controller';
@Module({ controllers: [ReportsController] })
export class ReportsModule {}
""",
    "src/admin/reports/reports.controller.ts": """import { Controller, Get } from '@nestjs/common';
@Controller()
export class ReportsController {
  @Get(':id')
  one() {}
}
""",
    "src/shared/index.ts": "export { AuditModule } from './audit.module';\nexport * from './audit.module';\n",
    "src/shared/audit.module.ts": """import { Module, Controller, Get } from '@nestjs/common';
@Controller('audit')
export class AuditController {
  @Get()
  list() {}
}
@Module({ controllers: [AuditController] })
export class AuditModule {}
""",
    "src/health.controller.ts": NEST["src/health.controller.ts"],
}


def test_nest_router_module_trees_prefix_their_modules_controllers_through_path_aliases(tmp_path):
    root = write(tmp_path, NEST_ROUTER)
    facts = build_facts(RevisionContext.from_directory(root))
    assert facts.modules["src/app.module.ts"].imports["AdminModule"].path == "src/admin/admin.module.ts"   # @admin/*
    assert facts.modules["src/app.module.ts"].imports["AuditModule"].path == "src/shared/index.ts"         # exact #shared
    assert routes(root) == {
        (("GET",), "/api/admin/dashboard", "DashboardController::show"),
        (("GET",), "/api/admin/reports/{id}", "ReportsController::one"),       # a nested child
        (("GET",), "/api/health", "HealthController::check"),                  # no module path: unchanged
        (("GET",), "/api/admin/audit", "AuditController::list"),             # a module listed in children inherits the path
    }


def test_targets_follow_star_re_exports(tmp_path):
    root = write(tmp_path, {"package.json": "{}", "src/lib/index.ts": "export * from './thing';\n",
                            "src/lib/thing.ts": "export class Thing {}\n",
                            "src/use.ts": "import { Thing } from './lib';\nnew Thing();\n"})
    facts = build_facts(RevisionContext.from_directory(root))
    found = facts.target(facts.modules["src/use.ts"], "Thing")
    assert found is not None and (found[0].path, found[1]) == ("src/lib/thing.ts", "Thing")
