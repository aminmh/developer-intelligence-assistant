"""UI map of Angular, React, and Vue projects (front-end assistance plan, Phase 2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_language_pack")

from agent.core.registry import PluginRegistry
from agent.core.types import Project
from agent.core.workspace import Workspace
from agent.plugins import register_builtins
from projects.ui_source.ui_map import build_ui_map, find_apps


def write(root: Path, files: dict[str, str]) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def package(**dependencies: str) -> str:
    return json.dumps({"name": "app", "dependencies": dependencies})


def by_name(items: list[dict], name: str) -> dict:
    return next(item for item in items if item["name"] == name)


def calls(ui_map: dict, ids: list[int]) -> list[str]:
    return sorted(f"{ui_map['http_calls'][i]['method']} {ui_map['http_calls'][i]['url']}" for i in ids)


VUE = {
    "package.json": package(vue="^3.4.0", pinia="^2.0.0"),
    "tsconfig.json": '{\n  // aliases\n  "compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]}},\n}',
    "src/router/index.ts": """
import { createRouter } from 'vue-router';
import HomeView from '@/views/HomeView.vue';
export const router = createRouter({ routes: [
  { path: '/', component: HomeView },
  { path: '/orders', component: () => import('../views/OrdersView.vue'), children: [
    { path: ':id', component: () => import('@/views/OrderDetail.vue') },
  ] },
  { path: '/old', redirect: '/' },
] });
""",
    "src/views/HomeView.vue": "<template><div><order-card /><RouterLink to='/orders' /></div></template>\n"
                              "<script setup lang=\"ts\">\nimport OrderCard from '@/components/OrderCard.vue';\n</script>\n",
    "src/views/OrdersView.vue": """<template><OrderCard v-for="o in store.orders" /></template>
<script setup lang="ts">
import OrderCard from '../components/OrderCard.vue';
import { useOrderStore } from '@/stores/orders';
const store = useOrderStore();
</script>
""",
    "src/views/OrderDetail.vue": """<template><p>{{ order }}</p></template>
<script>
import axios from 'axios';
export default {
  async mounted() { this.order = (await axios.get(`/api/orders/${this.$route.params.id}`)).data; },
};
</script>
""",
    "src/components/OrderCard.vue": "<template><article /></template>\n<script setup>\ndefineProps(['order']);\n</script>\n",
    "src/stores/orders.ts": """
import { defineStore } from 'pinia';
import { listOrders } from '@/api/orders';
export const useOrderStore = defineStore('orders', { actions: { async load() { this.orders = await listOrders(); } } });
""",
    "src/api/orders.ts": """
import { http } from './http';
const BASE = '/api/orders';
export const listOrders = () => http.get(BASE);
export const createOrder = (body: unknown) => http.post(BASE + '/', body);
export function cancel(id: number) { return fetch(`${BASE}/${id}/cancel?force=1`, { method: 'DELETE' }); }
const cache = new Map(); cache.get('x'); new URLSearchParams().delete('y');
""",
    "src/api/http.ts": "import axios from 'axios';\nexport const http = axios.create({ baseURL: '/' });\n",
    "src/api/orders.spec.ts": "fetch('/should/not/appear');\n",
}


def test_vue_map_links_routes_components_stores_and_requests(tmp_path):
    ui_map = build_ui_map(write(tmp_path, VUE))
    assert ui_map["framework"] == "vue" and ui_map["notes"] == []

    routes = {route["path"]: route for route in ui_map["routes"]}
    assert sorted(routes) == ["/", "/old", "/orders", "/orders/:id"]
    assert routes["/"]["component"] == "HomeView" and routes["/"]["file"] == "src/views/HomeView.vue"
    assert routes["/orders/:id"]["component"] == "OrderDetail" and routes["/orders/:id"]["lazy"] is True
    assert routes["/old"]["redirect"] == "/"

    home = by_name(ui_map["components"], "HomeView")
    assert home["uses"] == ["src/components/OrderCard.vue#OrderCard"]  # kebab-case tag; RouterLink is not a project component
    orders = by_name(ui_map["components"], "OrdersView")
    assert orders["stores"] == ["src/stores/orders.ts#useOrderStore"]
    assert orders["http_calls"] == []
    # Requests reached through the store and the API function its action calls, with constants and templates
    # resolved; the module's other requests (create, cancel) are not this screen's.
    assert calls(ui_map, orders["via_imports"]) == ["GET /api/orders"] and orders["via_imports_unresolved"] == []
    detail = by_name(ui_map["components"], "OrderDetail")
    assert calls(ui_map, detail["http_calls"]) == ["GET /api/orders/{id}"]
    request = ui_map["http_calls"][detail["http_calls"][0]]
    assert request["line"] == 5 and request["symbol"] == "mounted"  # line in the .vue file, not in the script block

    assert [store["kind"] for store in ui_map["stores"]] == ["pinia"]
    assert all("should/not" not in (call["url"] or "") for call in ui_map["http_calls"])  # test files are skipped
    assert len(ui_map["http_calls"]) == 4  # Map.get and URLSearchParams.delete are not requests


REACT = {
    "package.json": package(react="^18.2.0", **{"react-router-dom": "^6.0.0", "zustand": "^4.0.0"}),
    "src/App.tsx": """
import { Routes, Route } from 'react-router-dom';
import { Dashboard } from './pages/Dashboard';
import UserPage from './pages/UserPage';
export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Dashboard />} />
      <Route path="users">
        <Route path=":id" element={<UserPage />} />
      </Route>
    </Routes>
  );
}
""",
    "src/pages/Dashboard.tsx": """
import { useCart } from '../state/cart';
import { Badge } from '../ui/Badge';
export const Dashboard = () => {
  const items = useCart((s) => s.items);
  return <section><Badge count={items.length} /><Badge.Dot /></section>;
};
function helper() { return 1; }
""",
    "src/pages/UserPage.tsx": """
import { useEffect, useState } from 'react';
const API = process.env.API_URL;
export default function UserPage({ id }: { id: string }) {
  const [user, setUser] = useState(null);
  useEffect(() => {
    fetch(`${API}/users/${id}`).then((r) => r.json()).then(setUser);
    fetch(buildUrl(id), { method: 'POST' });
  }, [id]);
  return <div>{user}</div>;
}
""",
    "src/ui/Badge.tsx": "export function Badge({ count }: { count: number }) { return <span>{count}</span>; }\n",
    "src/state/cart.ts": "import { create } from 'zustand';\nexport const useCart = create((set) => ({ items: [] }));\n",
    "src/routes.tsx": """
import { createBrowserRouter } from 'react-router-dom';
import Settings from './pages/Settings';
export const router = createBrowserRouter([{ path: '/settings', element: <Settings /> }]);
""",
    "src/pages/Settings.jsx": "export default function Settings() { return <form />; }\n",
}


def test_react_map_reads_jsx_routes_object_routes_and_hooks(tmp_path):
    ui_map = build_ui_map(write(tmp_path, REACT))
    assert ui_map["framework"] == "react"
    routes = {route["path"]: route["component"] for route in ui_map["routes"]}
    assert routes == {"/": "Dashboard", "/users": None, "/users/:id": "UserPage", "/settings": "Settings"}

    names = sorted(component["name"] for component in ui_map["components"])
    assert names == ["App", "Badge", "Dashboard", "Settings", "UserPage"]  # helper() returns no JSX
    dashboard = by_name(ui_map["components"], "Dashboard")
    assert dashboard["uses"] == ["src/ui/Badge.tsx#Badge"]
    assert dashboard["stores"] == ["src/state/cart.ts#useCart"]
    user = by_name(ui_map["components"], "UserPage")
    requests = [ui_map["http_calls"][i] for i in user["http_calls"]]
    assert [(r["method"], r["url"]) for r in requests] == [("GET", "{API}/users/{id}"), ("POST", None)]
    assert requests[1]["raw"] == "buildUrl(id)" and requests[0]["symbol"] == "UserPage"
    assert any("run time" in note for note in ui_map["notes"])


ANGULAR = {
    "package.json": package(**{"@angular/core": "^17.0.0"}),
    "src/app/app.routes.ts": """
import { Routes } from '@angular/router';
import { HomeComponent } from './home/home.component';
export const routes: Routes = [
  { path: '', component: HomeComponent },
  { path: 'invoices', loadComponent: () => import('./invoices/invoice-list.component').then((m) => m.InvoiceListComponent) },
  { path: 'admin', loadChildren: () => import('./admin/admin.routes').then((m) => m.ADMIN_ROUTES) },
  { path: '**', redirectTo: '' },
];
""",
    "src/app/admin/admin.routes.ts": """
import { Routes } from '@angular/router';
import { UsersComponent } from './users.component';
export const ADMIN_ROUTES: Routes = [{ path: 'users', component: UsersComponent }];
""",
    "src/app/admin/users.component.ts": """
import { Component } from '@angular/core';
@Component({ selector: 'app-users', standalone: true, template: '<p>users</p>' })
export class UsersComponent {}
""",
    "src/app/home/home.component.ts": """
import { Component } from '@angular/core';
@Component({ selector: 'app-home', templateUrl: './home.component.html' })
export class HomeComponent {}
""",
    "src/app/home/home.component.html": "<main><app-invoice-list></app-invoice-list><router-outlet /></main>\n",
    "src/app/invoices/invoice-list.component.ts": """
import { Component, inject } from '@angular/core';
import { InvoiceService } from './invoice.service';
@Component({ selector: 'app-invoice-list', template: '<ul></ul>' })
export class InvoiceListComponent {
  private readonly invoices = inject(InvoiceService);
  readonly rows$ = this.invoices.list();
}
""",
    "src/app/invoices/invoice.service.ts": """
import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { environment } from '../../environments/environment';
@Injectable({ providedIn: 'root' })
export class InvoiceService {
  constructor(private http: HttpClient) {}
  list() { return this.http.get<Invoice[]>(`${environment.apiUrl}/invoices`); }
  pay(id: number) { return this.http.post<void>('/api/invoices/' + id + '/pay', {}); }
  raw() { return this.http.request('PUT', '/api/invoices/bulk'); }
}
""",
}


def test_angular_map_reads_decorators_templates_lazy_routes_and_services(tmp_path):
    ui_map = build_ui_map(write(tmp_path, ANGULAR))
    assert ui_map["framework"] == "angular"
    routes = {route["path"]: route for route in ui_map["routes"]}
    assert routes["/"]["component"] == "HomeComponent"
    assert routes["/invoices"]["component"] == "InvoiceListComponent" and routes["/invoices"]["lazy"]
    assert routes["/admin/users"]["component"] == "UsersComponent"  # prefixed by the lazy parent route
    assert routes["/**"]["redirect"] == ""

    home = by_name(ui_map["components"], "HomeComponent")
    assert home["uses"] == ["src/app/invoices/invoice-list.component.ts#InvoiceListComponent"]  # from the HTML template
    listing = by_name(ui_map["components"], "InvoiceListComponent")
    assert listing["stores"] == ["src/app/invoices/invoice.service.ts#InvoiceService"]
    assert calls(ui_map, listing["via_imports"]) == ["GET {apiUrl}/invoices"]   # `list` only, not `pay` or `raw`
    assert ui_map["http_calls"][0]["symbol"] == "InvoiceService.list"
    assert by_name(ui_map["stores"], "InvoiceService")["kind"] == "service"


def test_file_based_routes_for_next_and_nuxt(tmp_path):
    next_app = write(tmp_path / "next", {
        "package.json": package(next="14.0.0", react="18.2.0"),
        "app/page.tsx": "export default function Home() { return <main />; }\n",
        "app/(shop)/products/[id]/page.tsx": "export default function Product() { return <div />; }\n",
        "app/products/layout.tsx": "export default function Layout() { return <div />; }\n",
        "pages/blog/[...slug].tsx": "export default function Post() { return <div />; }\n",
        "pages/api/hello.ts": "export default function handler() {}\n",
    })
    paths = {route["path"]: route["component"] for route in build_ui_map(next_app)["routes"]}
    assert paths == {"/": "Home", "/products/:id": "Product", "/blog/*": "Post"}

    nuxt_app = write(tmp_path / "nuxt", {
        "package.json": package(nuxt="^3.0.0"),
        "pages/index.vue": "<template><div /></template>\n",
        "pages/users/[id].vue": "<template><div /></template>\n<script setup>\nconst { data } = await useFetch('/api/users/1');\n</script>\n",
    })
    ui_map = build_ui_map(nuxt_app)
    assert ui_map["meta_framework"] == "nuxt"
    assert sorted(route["path"] for route in ui_map["routes"]) == ["/", "/users/:id"]
    assert calls(ui_map, by_name(ui_map["components"], "[id]")["http_calls"]) == ["GET /api/users/1"]


def test_apps_are_found_in_a_monorepo_and_absent_projects_are_reported(tmp_path):
    write(tmp_path, {"apps/web/package.json": package(vue="3"), "apps/admin/package.json": package(react="18"),
                     "apps/api/package.json": package(express="4"), "node_modules/x/package.json": package(react="18")})
    assert [(app["root"], app["framework"]) for app in find_apps(tmp_path)] == [("apps/admin", "react"), ("apps/web", "vue")]
    empty = build_ui_map(write(tmp_path / "empty", {"index.php": "<?php"}))
    assert empty["framework"] is None and empty["routes"] == [] and empty["notes"]


def test_plugins_detect_each_framework_without_displacing_php(tmp_path):
    registry = register_builtins(PluginRegistry())
    for files, expected in ((VUE, "vue"), (REACT, "react"), (ANGULAR, "angular")):
        root = write(tmp_path / expected, files)
        detected = registry.detect(Project.from_path(root))
        assert [framework.name for framework in detected.frameworks] == [expected]
        result = registry.framework(expected).analyze(Workspace(root), runtime_routes=False)
        assert result.data["ui_map"]["framework"] == expected
        assert result.data["routes"] and all(route["method"] == "PAGE" for route in result.data["routes"])
        assert result.data["frontend"]["components"]

    laravel = write(tmp_path / "laravel", {
        "composer.json": json.dumps({"require": {"laravel/framework": "^11.0"}}), "artisan": "#!/usr/bin/env php",
        "package.json": package(vue="^3.4.0"), "resources/js/App.vue": "<template><div /></template>\n"})
    names = [framework.name for framework in registry.detect(Project.from_path(laravel)).frameworks]
    assert names[0] == "laravel" and "vue" in names


# ── serving a revision's map ─────────────────────────────────────────────────

class FakeRegistry:
    def __init__(self, revision):
        self.revision = revision

    def latest_ready(self, _project_id):
        return self.revision

    def get_by_revision_id(self, _project_id, revision_id):
        return self.revision if self.revision and self.revision["revision_id"] == revision_id else None

    def project_revisions(self, _project_id):
        return [self.revision] if self.revision else []


def test_a_misspelled_project_is_not_called_unindexed(tmp_path):
    from projects.frontend.service import UiMapUnavailable, ui_map_for_revision
    from telemetry.registry import SnapshotRegistry
    from telemetry.snapshot import Snapshot

    registry = SnapshotRegistry(tmp_path)
    registry.register(Snapshot("shop-web", "a" * 40, "b" * 64))   # added, not indexed yet
    with pytest.raises(UiMapUnavailable, match="^The project has no indexed revision yet. Index the project first.$"):
        ui_map_for_revision("shop-web", registry=registry)
    with pytest.raises(UiMapUnavailable, match='^No project "shopp-web" has been indexed here. Check the project ID'):
        ui_map_for_revision("shopp-web", registry=registry)


def test_revision_map_is_cached_and_reports_missing_source(tmp_path):
    from types import SimpleNamespace

    from projects.frontend.service import UiMapUnavailable, ui_map_for_revision

    root = write(tmp_path / "source", VUE)
    revision = {"revision_id": "rev_" + "a" * 32, "state": "ready", "source_archive_sha256": "b" * 64, "source_kind": "git"}
    resolved = []

    def resolver(context):
        resolved.append(context.revision_id)
        return SimpleNamespace(path=root, archive_sha256="b" * 64)

    options = {"registry": FakeRegistry(revision), "source_resolver": resolver, "cache_dir": tmp_path / "cache",
               "graph": RecordingGraph()}
    (tmp_path / "cache").mkdir()
    first = ui_map_for_revision("web", **options)
    assert first["framework"] == "vue" and first["revision_id"] == revision["revision_id"]
    (root / "src/views/HomeView.vue").unlink()  # a cached map does not re-read the source
    second = ui_map_for_revision("web", revision["revision_id"], **options)
    assert second["components"] == first["components"] and len(list((tmp_path / "cache").glob("*.json"))) == 1

    with pytest.raises(ValueError):
        ui_map_for_revision("web", app_root="../etc", **options)
    with pytest.raises(ValueError):
        ui_map_for_revision("web", app_root="apps/none", **options)
    with pytest.raises(UiMapUnavailable):
        ui_map_for_revision("web", **{**options, "registry": FakeRegistry(None)})


def test_chat_tool_summarises_routes_and_component_dependencies(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import projects.frontend.service as service
    from agent_tools import frontend
    from agent_tools.types import ToolContext

    ui_map = {"project_id": "web", "revision_id": "rev_1", **build_ui_map(write(tmp_path, VUE))}
    monkeypatch.setattr(service, "ui_map_for_revision", lambda *_args, **_kwargs: ui_map)
    context = ToolContext(workflow="chat", project_id="web")

    overview = frontend._ui_map({}, context)
    assert "4 routes, 4 components, 1 stores, 4 HTTP calls" in overview
    assert "/orders/:id -> OrderDetail (lazy)" in overview and "/old -> redirect to /" in overview
    detail = frontend._ui_map({"search": "OrdersView"}, context)
    assert "stores: useOrderStore" in detail and "GET /api/orders" in detail and "uses: OrderCard" in detail
    assert SimpleNamespace  # keep the import used


def test_inertia_apps_explain_missing_routes_and_refs_name_their_variable(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(vue="^3.4.0", **{"@inertiajs/vue3": "^2.0.0"}),
        "resources/js/pages/Orders.vue": "<template><div /></template>\n<script setup>\nimport { ref } from 'vue';\n"
                                         "const orderId = ref(1);\nfetch(`/api/orders/${orderId.value}`);\n</script>\n",
    }))
    assert ui_map["routes"] == [] and any("Inertia" in note for note in ui_map["notes"])
    assert ui_map["http_calls"][0]["url"] == "/api/orders/{orderId}"


def test_requests_record_query_body_and_models_for_contract_checks(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^18.0.0"),
        "src/api.ts": """
import axios from 'axios';
export interface Order { id: number; note?: string; 'ship-to': string }
export type Filter = { status: string };
type Alias = string;
export const list = (page: number) => axios.get(`/api/orders?page=${page}&sort=asc`, { params: { status: 'open' } });
export const create = (note: string) => axios.post('/api/orders', { note, total: 1 });
export const patch = (id: number, body: object) => axios.patch('/api/orders/' + id, { ...body, note: 'x' });
export const send = (body: object) => fetch('/api/orders', { method: 'PUT', body: JSON.stringify({ id: 1 }) });
export const search = (qs: string, options: object) => axios.get(`/api/orders?${qs}`, options);
export const remove = (id: number) => axios.delete(`/api/orders/${id}`);
""",
    }))
    by_symbol = {call["symbol"]: call for call in ui_map["http_calls"]}
    assert by_symbol["list"]["url"] == "/api/orders"
    assert by_symbol["list"]["query"] == ["page", "sort", "status"] and by_symbol["list"]["query_complete"] is True
    assert by_symbol["create"]["body_keys"] == ["note", "total"] and by_symbol["create"]["body_complete"] is True
    assert by_symbol["patch"]["body_keys"] == ["note"] and by_symbol["patch"]["body_complete"] is False  # spread hides keys
    assert by_symbol["send"]["method"] == "PUT" and by_symbol["send"]["body_keys"] == ["id"]
    assert by_symbol["search"]["query_complete"] is False  # the query string and options are variables
    assert by_symbol["remove"]["has_body"] is False and by_symbol["remove"]["query_complete"] is True
    models = {model["name"]: model["properties"] for model in ui_map["models"]}
    assert models == {"Order": [{"name": "id", "optional": False}, {"name": "note", "optional": True},
                                {"name": "ship-to", "optional": False}],
                      "Filter": [{"name": "status", "optional": False}]}


NX_LAZY_MODULES = {
    "package.json": package(**{"@angular/core": "^15.0.0", "@angular/router": "^15.0.0"}),
    "tsconfig.json": json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@pages": ["libs/pages/src/index.ts"]}}}),
    "apps/web/src/app/app-routing.module.ts": """
const routes: Routes = [
  { path: '', loadChildren: () => import('@pages').then((m) => m.PagesModule) },
  { path: 'auth', loadChildren: () => import('libs/auth/auth.module').then((m) => m.AuthModule) },
];
""",
    "libs/pages/src/index.ts": "export * from './lib/pages.module';\nexport * from './lib/pages-routing.module';\n",
    "libs/pages/src/lib/pages.module.ts": "import { PagesRoutingModule } from './pages-routing.module';\nexport class PagesModule {}\n",
    "libs/pages/src/lib/pages-routing.module.ts": """
import { ReportsComponent } from './reports.component';
const routes: Routes = [{ path: 'reports', component: ReportsComponent }];
""",
    "libs/pages/src/lib/reports.component.ts": "@Component({selector: 'app-reports', template: ''})\nexport class ReportsComponent {}\n",
    "libs/auth/auth.module.ts": "import { AuthRoutingModule } from './auth-routing.module';\nexport class AuthModule {}\n",
    "libs/auth/auth-routing.module.ts": """
import { SignInComponent } from './sign-in.component';
const routes: Routes = [{ path: 'sign-in', component: SignInComponent }];
""",
    "libs/auth/sign-in.component.ts": "@Component({selector: 'app-sign-in', template: ''})\nexport class SignInComponent {}\n",
}


def test_lazy_modules_resolve_through_base_url_barrels_and_routing_modules(tmp_path):
    ui_map = build_ui_map(write(tmp_path, NX_LAZY_MODULES))
    routes = {route["path"]: route for route in ui_map["routes"]}

    assert routes["/reports"]["component"] == "ReportsComponent"
    assert routes["/auth/sign-in"]["component"] == "SignInComponent"
    assert routes["/auth/sign-in"]["component_id"] and routes["/reports"]["component_id"]
    # A route that only loads a module is not listed as an unresolved route of its own.
    assert "/auth" not in routes and "/" not in routes


def test_redirect_routes_resolve_to_the_route_they_land_on(tmp_path):
    files = dict(NX_LAZY_MODULES)
    files["libs/pages/src/lib/pages-routing.module.ts"] = """
import { ReportsComponent } from './reports.component';
const routes: Routes = [{ path: 'start', redirectTo: 'reports', pathMatch: 'full' }, { path: 'reports', component: ReportsComponent }];
"""
    routes = {route["path"]: route for route in build_ui_map(write(tmp_path, files))["routes"]}

    assert routes["/start"]["redirect_to"] == "/reports"
    assert routes["/start"]["redirect_component_id"] == routes["/reports"]["component_id"]


def test_redirects_resolve_against_the_parent_and_unreachable_ones_are_flagged(tmp_path):
    files = dict(NX_LAZY_MODULES)
    files["libs/pages/src/lib/pages-routing.module.ts"] = """
import { ReportsComponent } from './reports.component';
const routes: Routes = [
  { path: '', component: ReportsComponent },
  { path: '', pathMatch: 'full', redirectTo: 'reports' },
  { path: 'old', redirectTo: 'items/all' },
  { path: 'items/:filter', component: ReportsComponent },
];
"""
    routes = build_ui_map(write(tmp_path, files))["routes"]
    old = next(route for route in routes if route["path"] == "/old")
    dead = next(route for route in routes if route["redirect"] == "reports")

    assert old["redirect_to"] == "/items/all" and old["redirect_component_id"]   # relative to the parent, matches :filter
    assert dead["redirect_shadowed"] is True and dead["redirect_component_id"]


def test_requests_reached_through_a_barrel_are_limited_to_the_imported_names(tmp_path):
    files = {
        "package.json": package(**{"@angular/core": "^15.0.0"}),
        "src/shared/index.ts": "export * from './orders.service';\nexport * from './users.service';\n",
        "src/shared/orders.service.ts": "export class OrdersService { load() { return this.http.get('/api/orders'); } }\n",
        "src/shared/users.service.ts": "export class UsersService { load() { return this.http.get('/api/users'); } }\n",
        "src/orders.component.ts": "import { OrdersService } from './shared';\n@Component({selector: 'app-orders', template: ''})\n"
                                   "export class OrdersComponent { constructor(private s: OrdersService) {} ngOnInit() { this.s.load(); } }\n",
        "src/users.component.ts": "import { UsersService } from './shared';\n@Component({selector: 'app-users', template: ''})\n"
                                  "export class UsersComponent { constructor(private s: UsersService) {} ngOnInit() { this.s.load(); } }\n",
        "src/idle.component.ts": "import { UsersService } from './shared';\n@Component({selector: 'app-idle', template: '', providers: [UsersService]})\n"
                                 "export class IdleComponent { private unused?: UsersService; }\n",
    }
    ui_map = build_ui_map(write(tmp_path, files))
    urls = {c["name"]: sorted(ui_map["http_calls"][i]["url"] for i in c["via_imports"]) for c in ui_map["components"]}

    assert urls["OrdersComponent"] == ["/api/orders"]
    assert urls["UsersComponent"] == ["/api/users"]   # a barrel never pulls in every service behind it
    assert urls["IdleComponent"] == []                 # providing a service or naming its type calls nothing


GENERATED_ANGULAR = {
    "package.json": package(**{"@angular/core": "^17.0.0"}),
    "src/api/services/order.service.ts": """
import { Injectable } from '@angular/core';
@Injectable({ providedIn: 'root' })
export class OrderService extends BaseService {
  static readonly GetOrderPath = '/api/tenant/orders/{id}';
  static readonly CreateOrderPath = '/api/tenant/orders';
  getOrder$Response(params: { id: number }) {
    const rb = new RequestBuilder(this.rootUrl, OrderService.GetOrderPath, 'get');
    return this.http.request(rb.build({ responseType: 'json' }));
  }
  createOrder$Response(params: { body: any }) {
    const rb = new RequestBuilder(
      this.rootUrl,
      OrderService.CreateOrderPath,
      'post'
    );
    return this.http.request(rb.build({ responseType: 'json' }));
  }
}
""",
    "src/app/clients.service.ts": """
import { Injectable } from '@angular/core';
@Injectable()
export class ClientService {
  baseUrl = HttpServiceModels.Tenant.BASE_URL + '/clients/';
  constructor(private http: HttpClient) {}
  one(id: number) { return this.http.get(this.baseUrl + id); }
}
""",
}


def test_angular_generated_request_builders_and_class_field_addresses(tmp_path):
    """ng-openapi-gen services and `baseUrl` class fields resolve to path templates."""
    calls = build_ui_map(write(tmp_path, GENERATED_ANGULAR))["http_calls"]
    found = {(call["method"], call["url"], call["client"]) for call in calls}
    assert ("GET", "/api/tenant/orders/{id}", "RequestBuilder") in found
    assert ("POST", "/api/tenant/orders", "RequestBuilder") in found
    assert ("GET", "{BASE_URL}/clients/{id}", "this.http") in found
    post = next(call for call in calls if call["method"] == "POST")
    # The body is added later through rb.body(): present but unread, so no missing-body or key findings.
    assert post["has_body"] is True and post["body_keys"] is None and post["query_complete"] is False
    assert "OrderService.createOrder$Response" in post["symbol"]


# ── JS/TS facts: import bindings, module constants (spec ui-map-js-ts-facts) ──

from projects.ui_source import ui_map as ui_map_module  # noqa: E402
from projects.ui_source.parsing import parse_file  # noqa: E402


def scan(path: str, source: str, framework: str = "react") -> "ui_map_module._File":
    """The per-file facts of one source file, as build_ui_map collects them."""
    facts = ui_map_module._File(path)
    blocks, _template = parse_file(Path(path).suffix, source.encode())
    for parsed in blocks:
        ui_map_module._scan(parsed, facts, framework)
    return facts


def test_ui_map_records_import_bindings():
    facts = scan("src/a.ts", (
        "import axios from 'axios';\n"
        "import { HttpClient as Http, inject } from '@angular/common/http';\n"
        "import * as api from './api';\n"
        "import type { User } from './types';\n"
        "import Default, { named } from './mod';\n"
    ))
    assert facts.bindings == {
        "axios": ("axios", "default"),
        "Http": ("@angular/common/http", "HttpClient"),
        "inject": ("@angular/common/http", "inject"),
        "api": ("./api", "*"),
        "Default": ("./mod", "default"),
        "named": ("./mod", "named"),
    }


def test_ui_map_records_module_constants():
    facts = scan("src/paths.ts", (
        "export const articlePaths = { delete: '/article/:slug/delete' };\n"
        "const BASE = '/api';\n"
        "let mutable = '/changes';\n"
        "function f() { const inner = '/x'; return inner; }\n"
    ))
    assert set(facts.module_values) == {"articlePaths", "BASE"}
    node, _parsed = facts.module_values["articlePaths"]
    assert node.type == "object"


def test_ui_map_keeps_facts_from_broken_files():
    facts = scan("src/b.ts", (
        "import axios from 'axios';\n"
        "export const BASE = '/api';\n"
        "export function load(id) {\n"
        "  return axios.get(`${BASE}/items/${id}`\n"
    ))
    assert facts.bindings["axios"] == ("axios", "default")
    assert "BASE" in facts.module_values


CROSS_FILE = {
    "package.json": package(react="^19.0.0", **{"react-router": "^7.0.0", "axios": "^1.0.0"}),
    "src/shared/paths.ts": (
        "export const API = '/api';\n"
        "export const articlePaths = { root: '/article/:slug', delete: 'delete' };\n"
    ),
    "src/shared/index.ts": "export * from './paths';\n",
    "src/api/items.ts": (
        "import axios from 'axios';\n"
        "import { API } from '../shared';\n"
        "export const loadItem = (id: string) => axios.get(`${API}/items/${id}`);\n"
    ),
    "src/pages/home.route.ts": (
        "export const homeRoute = {\n"
        "  path: '/',\n"
        "  lazy: () => import('./Home'),\n"
        "  children: [{ path: 'feed', lazy: () => import('./Feed') }],\n"
        "};\n"
    ),
    "src/pages/Home.tsx": "export function Home() { return <main />; }\n",
    "src/pages/Feed.tsx": "export function Feed() { return <section />; }\n",
    "src/pages/Article.tsx": "export function Article() { return <article />; }\n",
    "src/app/router.tsx": (
        "import { createBrowserRouter } from 'react-router';\n"
        "import { articlePaths } from '../shared/paths';\n"
        "import { homeRoute } from '../pages/home.route';\n"
        "function Layout() { return <div />; }\n"
        "export const router = createBrowserRouter([\n"
        "  { Component: Layout, children: [\n"
        "    homeRoute,\n"
        "    { path: articlePaths.root, lazy: () => import('../pages/Article'),\n"
        "      children: [{ path: articlePaths.delete, action: () => null }] },\n"
        "  ] },\n"
        "]);\n"
    ),
}


def test_ui_map_follows_constants_across_files(tmp_path):
    ui_map = build_ui_map(write(tmp_path, CROSS_FILE))
    assert ("GET", "/api/items/{id}") in {(call["method"], call["url"]) for call in ui_map["http_calls"]}
    routes: dict[str, set] = {}
    for route in ui_map["routes"]:
        routes.setdefault(route["path"], set()).add(route["file"])
    assert "src/pages/Home.tsx" in routes["/"]           # beside the path-less Layout route at the same path
    assert routes["/feed"] == {"src/pages/Feed.tsx"}
    assert routes["/article/:slug"] == {"src/pages/Article.tsx"}
    assert "/article/:slug/delete" in routes
    assert "/feed" in routes and "feed" not in routes  # the child array is reached through its parent only


def test_ui_map_constant_resolution_stops_on_cycle(tmp_path):
    chain = "".join(f"const C{i} = C{i + 1};\n" for i in range(8)) + "const C8 = '/deep';\n"
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0", axios="^1.0.0"),
        "src/a.ts": "import { B } from './b';\nexport const A = `${B}/a`;\n",
        "src/b.ts": "import { A } from './a';\nexport const B = `${A}/b`;\n",
        "src/use.ts": (
            "import axios from 'axios';\nimport { A } from './a';\n" + chain
            + "export const one = () => axios.get(A);\nexport const two = () => axios.get(C0);\n"
        ),
    }))
    urls = [call["url"] for call in ui_map["http_calls"]]
    assert len(urls) == 2                      # both calls found, resolution terminated
    assert "/deep" not in urls                 # more than six hops: the value stays unknown


def test_ui_map_resolver_reads_tsconfig_extends_and_references(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0"),
        "tsconfig.json": '{ "files": [], "references": [{ "path": "./tsconfig.app.json" }, { "path": "./config" }] }',
        # paths come only through `extends`
        "tsconfig.app.json": '{ "extends": "./tsconfig.paths", "compilerOptions": { "strict": true } }',
        "tsconfig.paths.json": '{ "compilerOptions": { "baseUrl": ".", "paths": { "~shared/*": ["src/shared/*"] } } }',
        # a referenced folder; its paths are relative to its own directory (no baseUrl)
        "config/tsconfig.json": '{ "compilerOptions": { "paths": { "@web/*": ["../src/web/*"] } } }',
        "src/shared/api.ts": "export const api = 1;\n",
        "src/web/page.ts": "export const page = 2;\n",
        "src/main.ts": "import { api } from '~shared/api';\nimport { page } from '@web/page';\nexport const all = [api, page];\n",
    }))
    assert set(ui_map["imports"]["src/main.ts"]) == {"src/shared/api.ts", "src/web/page.ts"}


def test_ui_map_resolver_survives_missing_tsconfig_reference(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(vue="^3.5.0"),
        "tsconfig.json": (
            '{ "extends": ["@vue/tsconfig/tsconfig.dom.json", "./missing.json"],\n'
            '  "references": [{ "path": "./playwright/tsconfig.json" }],\n'
            '  "compilerOptions": { "paths": { "src/*": ["./src/*"] } } }'
        ),
        "src/store/user.ts": "export const user = 1;\n",
        "src/main.ts": "import { user } from 'src/store/user';\nimport { other } from './other';\nexport const all = [user, other];\n",
        "src/other.ts": "export const other = 2;\n",
    }))
    assert set(ui_map["imports"]["src/main.ts"]) == {"src/store/user.ts", "src/other.ts"}


def test_ui_map_uses_nearest_config(tmp_path):
    alias = '{ "compilerOptions": { "baseUrl": ".", "paths": { "@/*": ["%s/*"] } } }'
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(vue="^3.5.0", axios="^1.0.0"),
        "resources/assets/tsconfig.json": alias % "js",
        "resources/assets/js/services/http.ts": "import axios from 'axios';\nexport const http = axios.create({});\n",
        "resources/assets/js/deep/songs.ts": "import { http } from '@/services/http';\nexport const songs = () => http.get('songs');\n",
        "resources/assets/js/broken/tsconfig.json": "{ not json",
        "resources/assets/js/broken/albums.ts": "import { http } from '@/services/http';\nexport const albums = () => http.get('albums');\n",
        # the root's rules still hold where the nearest config has no answer
        "resources/assets/js/deep/main.ts": "import { shared } from '~~/lib/shared';\nexport const all = [shared];\n",
        "lib/shared.ts": "export const shared = 1;\n",
    }))
    imports = ui_map["imports"]
    assert imports["resources/assets/js/deep/songs.ts"] == imports["resources/assets/js/broken/albums.ts"] == ["resources/assets/js/services/http.ts"]
    assert imports["resources/assets/js/deep/main.ts"] == ["lib/shared.ts"]
    assert {call["url"] for call in ui_map["http_calls"]} == {"/songs", "/albums"}
    assert any("broken/tsconfig.json could not be read" in note for note in ui_map["notes"])


def test_ui_map_optional_url_suffix(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0", axios="^1.0.0"),
        "src/api.ts": (
            "import axios from 'axios';\n"
            "export const list = (feed: boolean) => axios.get('/articles' + (feed ? '/feed' : ''));\n"
            "export const pick = (mine: boolean) => axios.get(`/items/${mine ? 'mine' : 'all'}`);\n"
        ),
    }))
    urls = sorted(call["url"] for call in ui_map["http_calls"])
    assert urls[0] == "/articles"                 # the empty branch makes '/feed' optional
    assert urls[1] != "/items/"                   # two non-empty branches stay a placeholder
    assert urls[1].startswith("/items/{")


# ── Recognizers by import origin (spec ui-map-js-ts-facts, Phase 2) ──

def found_calls(ui_map: dict) -> set[tuple]:
    return {(call["method"], call["url"], call.get("origin")) for call in ui_map["http_calls"]}


def found_stores(ui_map: dict) -> set[tuple]:
    return {(store["name"], store.get("origin")) for store in ui_map["stores"]}


def test_ui_map_angular_http_client_by_import(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(**{"@angular/core": "^21.0.0"}),
        "src/app/articles.service.ts": (
            "import { Injectable, inject } from '@angular/core';\n"
            "import { HttpClient } from '@angular/common/http';\n"
            "@Injectable({ providedIn: 'root' })\n"
            "export class ArticlesService {\n"
            "  private readonly backend = inject(HttpClient);\n"
            "  constructor(private web: HttpClient) {}\n"
            "  list() { return this.backend.get('/articles'); }\n"
            "  one(slug: string) { return this.web.get(`/articles/${slug}`); }\n"
            "}\n"
        ),
    }))
    assert {("GET", "/articles", "import"), ("GET", "/articles/{slug}", "import")} <= found_calls(ui_map)


def test_ui_map_axios_instance_by_import(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0", axios="^1.0.0"),
        "src/lib/conduit.ts": "import axios from 'axios';\nexport const conduit = axios.create({ baseURL: '/api' });\n",
        "src/feed.ts": "import { conduit } from './lib/conduit';\nexport const feed = () => conduit.get('/articles/feed');\n",
    }))
    assert ("GET", "/articles/feed", "import") in found_calls(ui_map)


def test_ui_map_output_keeps_fields(tmp_path):
    ui_map = build_ui_map(write(tmp_path, VUE))
    assert ui_map["http_calls"] and ui_map["stores"]
    call_fields = {"id", "method", "url", "raw", "file", "line", "symbol", "client", "query", "query_complete",
                   "has_body", "body_keys", "body_complete"}
    for call in ui_map["http_calls"]:
        assert call_fields <= set(call) and call["origin"] in ("import", "shape", "name")
    for store in ui_map["stores"]:
        assert {"id", "name", "kind", "file", "line"} <= set(store) and store["origin"] in ("import", "name")
    assert {"framework", "routes", "components", "stores", "http_calls", "models", "imports", "notes",
            "extractor_version", "files_scanned"} <= set(ui_map)


def test_ui_map_request_config_call_is_http(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(vue="^3.5.0"),
        "src/services/api.ts": (
            "export class HttpClient {\n"
            "  public request = async ({ path, method }: { path: string; method: string }) => fetch(path, { method });\n"
            "}\n"
            "export class Api extends HttpClient {\n"
            "  getTag = (tag: string) => this.request({ path: `/tags/${tag}`, method: 'GET' });\n"
            "  addTag = () =>\n"
            "    this.request({\n"
            "      path: '/tags',\n"
            "      method: 'POST',\n"
            "    });\n"
            "}\n"
        ),
    }))
    assert {("GET", "/tags/{tag}", "shape"), ("POST", "/tags", "shape")} <= found_calls(ui_map)


def test_ui_map_name_fallback_is_flagged(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0"),
        "src/legacy.ts": "declare const api: any;\nexport const load = () => api.get('/legacy');\n",
    }))
    assert ("GET", "/legacy", "name") in found_calls(ui_map)


def test_ui_map_ignores_non_client_package_receivers(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0"),
        "src/server.ts": (
            "import { client } from 'graphql-request-lib';\n"
            "import express from 'express';\n"
            "const apiRouter = express.Router();\n"
            "export const q = () => client.get('/not-http');\n"
            "apiRouter.get('/server-route', () => null);\n"
        ),
    }))
    assert ui_map["http_calls"] == []


def test_ui_map_reports_unbuilt_urls_as_none(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0", axios="^1.0.0"),
        "src/a.ts": (
            "import axios from 'axios';\n"
            "const url = (id: string) => ['/x', id].join('/');\n"
            "export const load = (id: string) => axios.get(url(id));\n"
        ),
    }))
    assert [(call["url"], call["origin"]) for call in ui_map["http_calls"]] == [(None, "import")]


def test_ui_map_stores_by_import_origin(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0"),
        "src/store/user.ts": "import { defineStore } from 'pinia';\nexport const useUserStore = defineStore('user', () => ({}));\n",
        "src/store/cart.ts": "import { create } from 'zustand';\nexport const useCart = create(() => ({ items: [] }));\n",
        "src/ctx.ts": "import { createContext } from 'react-router';\nexport const userContext = createContext(null);\n",
        "src/other.ts": "import { createSlice } from 'some-builder';\nexport const thing = createSlice({});\n",
    }))
    stores = found_stores(ui_map)
    assert {("useUserStore", "import"), ("useCart", "import"), ("userContext", "import")} <= stores
    assert "thing" not in {name for name, _origin in stores}   # traced to a package that makes no stores


def test_ui_map_query_client_is_store(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0"),
        "src/shared/api/queryClient.ts": "import { QueryClient } from '@tanstack/react-query';\nexport const queryClient = new QueryClient();\n",
    }))
    assert ("queryClient", "import") in found_stores(ui_map)


def test_ui_map_store_name_fallback_is_flagged(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0"),
        "src/store.ts": "declare const defineStore: any;\nexport const useLegacy = defineStore('legacy', {});\n",
    }))
    assert ("useLegacy", "name") in found_stores(ui_map)


def test_ui_map_extractor_version_increased():
    assert ui_map_module.EXTRACTOR_VERSION >= 12


def test_ui_map_relative_url_on_traced_client(tmp_path):
    """axios with `defaults.baseURL` takes paths without a leading slash; a traced client's call keeps them."""
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^17.0.0", axios="^0.21.0"),
        "src/conduit.ts": (
            "import axios from 'axios';\n"
            "declare const qs: (f: object) => string;\n"
            "declare const map: { get(key: string): string };\n"
            "export const tags = () => axios.get('tags');\n"
            "export const list = (f: object) => axios.get(`articles?${qs(f)}`);\n"
            "export const one = (slug: string) => axios.get(`articles/${slug}`);\n"
            "export const word = () => map.get('key');\n"
        ),
    }))
    assert {(call["method"], call["url"]) for call in ui_map["http_calls"]} == {
        ("GET", "/tags"), ("GET", "/articles"), ("GET", "/articles/{slug}")}


def test_ui_map_index_route_takes_parent_path(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^19.0.0", **{"react-router": "^7.0.0"}),
        "src/pages/Editor.tsx": "export function Editor() { return <form />; }\n",
        "src/router.tsx": (
            "import { createBrowserRouter } from 'react-router';\n"
            "export const router = createBrowserRouter([\n"
            "  { path: '/editor', children: [\n"
            "    { index: true, lazy: () => import('./pages/Editor') },\n"
            "    { path: ':slug', lazy: () => import('./pages/Editor') },\n"
            "  ] },\n"
            "]);\n"
        ),
    }))
    files = {(route["path"], route["file"]) for route in ui_map["routes"]}
    assert ("/editor", "src/pages/Editor.tsx") in files and ("/editor/:slug", "src/pages/Editor.tsx") in files


def traced(ui_map: dict, name: str) -> tuple[list[str], list[str]]:
    """(requests a component is traced to, requests it reaches only by importing) for one component."""
    component = by_name(ui_map["components"], name)
    unresolved = set(component["via_imports_unresolved"])
    assert unresolved <= set(component["via_imports"])
    return (calls(ui_map, [i for i in component["via_imports"] if i not in unresolved]), calls(ui_map, sorted(unresolved)))


ANGULAR_SERVICES = {
    "package.json": package(**{"@angular/core": "^17.0.0"}),
    "src/app/core/api.client.ts": """
import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
@Injectable({ providedIn: 'root' })
export class ApiClient {
  constructor(private http: HttpClient) {}
  audit(event: string) { return this.http.post('/api/audit', { event }); }
  ping() { return this.http.get('/api/ping'); }
}
""",
    "src/app/orders/orders.service.ts": """
import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { ApiClient } from '../core/api.client';
@Injectable({ providedIn: 'root' })
export class OrdersService {
  private readonly http = inject(HttpClient);
  constructor(private api: ApiClient) {}
  list() { return this.page(1); }
  private page(n: number) { return this.http.get('/api/orders?page=' + n); }
  get(id: number) { return this.http.get('/api/orders/' + id); }
  remove(id: number) { this.api.audit('remove'); return this.http.delete('/api/orders/' + id); }
}
""",
    "src/app/orders/archive.service.ts": """
import { Injectable } from '@angular/core';
import { OrdersService } from './orders.service';
@Injectable({ providedIn: 'root' })
export class ArchiveService extends OrdersService {
  readonly title$ = new BehaviorSubject('Archive');
  restore(id: number) { return this.http.post('/api/orders/' + id + '/restore', {}); }
}
""",
    "src/app/orders/archive.component.ts": """
import { Component } from '@angular/core';
import { ArchiveService } from './archive.service';
@Component({ selector: 'app-archive', template: '<h1>{{ archive.title$ | async }}</h1>' })
export class ArchiveComponent {
  constructor(public archive: ArchiveService) {}
  load() { return this.archive.get(1); }
}
""",
    "src/app/orders/orders.component.ts": """
import { Component, inject } from '@angular/core';
import { OrdersService } from './orders.service';
@Component({ selector: 'app-orders', template: '<li *ngFor="let o of rows"><button (click)="orders.remove(o.id)">x</button></li>' })
export class OrdersComponent {
  readonly orders = inject(OrdersService);
  rows = this.orders.list();
}
""",
    "src/app/orders/order-peek.component.ts": """
import { Component } from '@angular/core';
import { OrdersService } from './orders.service';
@Component({ selector: 'app-order-peek', template: '<p></p>' })
export class OrderPeekComponent {
  constructor(private readonly orders: OrdersService) {}
  open(id: number) { this.orders.get(id).subscribe(); }
}
""",
    "src/app/orders/order-box.component.ts": """
import { Component } from '@angular/core';
import { OrdersService } from './orders.service';
@Component({ selector: 'app-order-box', template: '<p></p>' })
export class OrderBoxComponent {
  constructor(private readonly orders: OrdersService) {}
  share() { return share(this.orders); }
}
""",
}


def test_injected_services_are_traced_to_the_methods_a_component_calls(tmp_path):
    ui_map = build_ui_map(write(tmp_path, ANGULAR_SERVICES))
    # `list` through a private sibling method, `remove` from the template, and the service `remove` calls in turn.
    assert traced(ui_map, "OrdersComponent") == (
        ["DELETE /api/orders/{id}", "GET /api/orders", "POST /api/audit"], [])
    assert traced(ui_map, "OrderPeekComponent") == (["GET /api/orders/{id}"], [])
    # `get` is inherited from OrdersService; reading the `title$` property runs no method, so no `restore`.
    assert traced(ui_map, "ArchiveComponent") == (["GET /api/orders/{id}"], [])
    # A service passed on as a whole: which of its methods run is unknown, so all of them count, unresolved.
    assert traced(ui_map, "OrderBoxComponent") == (
        [], ["DELETE /api/orders/{id}", "GET /api/orders", "GET /api/orders/{id}", "GET /api/ping", "POST /api/audit"])


REACT_HOOKS = {
    "package.json": package(react="^18.2.0", axios="^1.0.0", **{"@tanstack/react-query": "^5.0.0"}),
    "src/api/http.ts": "import axios from 'axios';\nexport const http = axios.create({ baseURL: '/api' });\n",
    "src/api/index.ts": "export * from './orders';\nexport * from './users';\n",
    "src/api/orders.ts": """
import { http } from './http';
export const ordersApi = {
  list: () => http.get('/orders'),
  remove(id: string) { return http.delete(`/orders/${id}`); },
};
""",
    "src/api/users.ts": "import { http } from './http';\nexport const fetchUsers = () => http.get('/users');\n",
    "src/api/legacy.ts": """
import { http } from './http';
export default { load: () => http.get('/legacy'), save: (body: unknown) => http.put('/legacy', body) };
""",
    "src/hooks/orders.ts": """
import { useQuery, useMutation } from '@tanstack/react-query';
import { ordersApi } from '../api';
export function useOrders() { return useQuery({ queryKey: ['orders'], queryFn: () => ordersApi.list() }); }
export const useRemoveOrder = () => useMutation({ mutationFn: (id: string) => ordersApi.remove(id) });
""",
    "src/pages/OrdersPage.tsx": """
import { useOrders } from '../hooks/orders';
import { UserBadge } from '../ui/UserBadge';
import legacy from '../api/legacy';
export default function OrdersPage() {
  const { data } = useOrders();
  legacy.load();
  return <ul>{data}<UserBadge /></ul>;
}
""",
    "src/ui/UserBadge.tsx": """
import * as api from '../api/users';
export function UserBadge() { api.fetchUsers(); return <span />; }
""",
}


def test_hooks_barrels_and_namespaces_are_traced_to_the_function_called(tmp_path):
    ui_map = build_ui_map(write(tmp_path, REACT_HOOKS))
    # The hook it calls, the object member that hook uses, through a barrel; not `useRemoveOrder`, and not the
    # child component's requests. A default-exported object is followed as a whole module, unresolved.
    assert traced(ui_map, "OrdersPage") == (["GET /orders"], ["GET /legacy", "PUT /legacy"])
    assert traced(ui_map, "UserBadge") == (["GET /users"], [])   # `api.fetchUsers` through `import * as api`


def test_a_base_class_method_runs_the_subclass_override(tmp_path):
    files = {
        "package.json": package(**{"@angular/core": "^17.0.0"}),
        "src/messages/base.service.ts": """
export abstract class MessagesBase {
  initialize() { this.fetch(); }
  close(id: number) { this.markSeen(id); }
  protected abstract fetch(): void;
  protected abstract markSeen(id: number): void;
}
""",
        "src/messages/client-messages.service.ts": """
import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { MessagesBase } from './base.service';
@Injectable({ providedIn: 'root' })
export class ClientMessages extends MessagesBase {
  constructor(private http: HttpClient) { super(); }
  protected override fetch() { this.http.get('/api/client/messages').subscribe(); }
  protected override markSeen(id: number) { this.http.post('/api/client/messages/seen/' + id, {}).subscribe(); }
}
""",
        "src/shell.component.ts": """
import { Component } from '@angular/core';
import { ClientMessages } from './messages/client-messages.service';
@Component({ selector: 'app-shell', template: '<main></main>' })
export class ShellComponent {
  constructor(private readonly messages: ClientMessages) {}
  ngOnInit() { this.messages.initialize(); }
}
""",
    }
    ui_map = build_ui_map(write(tmp_path, files))
    assert traced(ui_map, "ShellComponent") == (["GET /api/client/messages"], [])   # not `markSeen`: `close` is not called


def route_requests(ui_map: dict, path: str) -> tuple[list[str], list[str], list[str]]:
    """(hooks, traced requests, untraced requests) of one route."""
    route = next(route for route in ui_map["routes"] if route["path"] == path)
    unresolved = set(route.get("http_calls_unresolved") or [])
    return (route.get("hooks") or [], calls(ui_map, [i for i in route.get("http_calls") or [] if i not in unresolved]),
            calls(ui_map, sorted(unresolved)))


ANGULAR_ROUTE_HOOKS = {
    "package.json": package(**{"@angular/core": "^17.0.0", "@angular/router": "^17.0.0"}),
    "src/app/auth.service.ts": """
import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
@Injectable({ providedIn: 'root' })
export class AuthService {
  private http = inject(HttpClient);
  me() { return this.http.get('/api/auth/user'); }
  isAdmin() { return this.http.get('/api/auth/admin'); }
  logout() { return this.http.post('/api/auth/logout', {}); }
}
""",
    "src/app/user.resolver.ts": """
import { Injectable } from '@angular/core';
import { AuthService } from './auth.service';
@Injectable({ providedIn: 'root' })
export class UserResolver {
  constructor(private auth: AuthService) {}
  resolve() { return this.auth.me(); }
}
""",
    "src/app/app.routes.ts": """
import { Routes } from '@angular/router';
import { inject } from '@angular/core';
import { AuthService } from './auth.service';
import { UserResolver } from './user.resolver';
import { HomeComponent } from './home.component';
export const routes: Routes = [
  { path: '', component: HomeComponent, resolve: { user: UserResolver } },
  { path: 'admin', canActivate: [() => inject(AuthService).isAdmin()],
    loadChildren: () => import('./admin/admin.routes').then(m => m.ADMIN_ROUTES) },
];
""",
    "src/app/home.component.ts": """
import { Component } from '@angular/core';
@Component({ selector: 'app-home', template: '<p></p>' })
export class HomeComponent {}
""",
    "src/app/admin/admin.routes.ts": """
import { Routes } from '@angular/router';
import { UsersComponent } from './users.component';
export const ADMIN_ROUTES: Routes = [{ path: 'users', component: UsersComponent }];
""",
    "src/app/admin/users.component.ts": """
import { Component } from '@angular/core';
@Component({ selector: 'app-users', template: '<p></p>' })
export class UsersComponent {}
""",
}


def test_resolvers_and_guards_make_requests_for_their_routes(tmp_path):
    ui_map = build_ui_map(write(tmp_path, ANGULAR_ROUTE_HOOKS))
    assert route_requests(ui_map, "/") == (["resolve"], ["GET /api/auth/user"], [])
    # The guard of the route that lazily loads the admin module runs for its routes too; `logout` runs for none.
    assert route_requests(ui_map, "/admin/users") == (["canActivate"], ["GET /api/auth/admin"], [])
    assert all("logout" not in call for route in ui_map["routes"] for call in route_requests(ui_map, route["path"])[1])

    from api_contracts.conformance import Reach
    found = Reach(ui_map).of([call for call in ui_map["http_calls"] if call["url"] == "/api/auth/admin"])
    assert found["components"] == [] and found["routes_from_direct_calls"] == ["/admin/users"]
    assert found["route_hooks"] == [{"path": "/admin/users", "hooks": ["canActivate"]}]


def test_react_router_loaders_and_vue_route_guards(tmp_path):
    react = build_ui_map(write(tmp_path / "react", {
        "package.json": package(react="^18.2.0", axios="^1.0.0", **{"react-router-dom": "^6.22.0"}),
        "src/api.ts": "import axios from 'axios';\nexport const getOrders = () => axios.get('/api/orders');\n"
                      "export const getUsers = () => axios.get('/api/users');\n",
        "src/routes.tsx": """
import { createBrowserRouter, Route } from 'react-router-dom';
import { getOrders, getUsers } from './api';
import Orders from './Orders';
import Users from './Users';
export const router = createBrowserRouter([{ path: '/orders', element: <Orders />, loader: () => getOrders() }]);
export const legacy = <Route path="/users" element={<Users />} loader={getUsers} />;
""",
        "src/Orders.tsx": "export default function Orders() { return <ul />; }\n",
        "src/Users.tsx": "export default function Users() { return <ul />; }\n",
    }))
    assert route_requests(react, "/orders") == (["loader"], ["GET /api/orders"], [])
    assert route_requests(react, "/users") == (["loader"], ["GET /api/users"], [])

    vue = build_ui_map(write(tmp_path / "vue", {
        "package.json": package(vue="^3.4.0", **{"vue-router": "^4.0.0"}),
        "src/session.ts": "export async function checkSession() { return fetch('/api/session'); }\n",
        "src/router.ts": """
import { createRouter } from 'vue-router';
import { checkSession } from './session';
import Account from './Account.vue';
export const router = createRouter({ routes: [{ path: '/account', component: Account, beforeEnter: () => checkSession() }] });
""",
        "src/Account.vue": "<template><div /></template>\n",
    }))
    assert route_requests(vue, "/account") == (["beforeEnter"], ["GET /api/session"], [])


def reads_of(ui_map: dict, name: str) -> dict[str, list[str]]:
    """Field paths a component reads, per request (`METHOD url`)."""
    component = by_name(ui_map["components"], name)
    found: dict[str, list[str]] = {}
    for read in component["field_reads"]:
        call = ui_map["http_calls"][read["call"]]
        found.setdefault(f"{call['method']} {call['url']}", []).append(read["path"])
    return {request: sorted(set(paths)) for request, paths in found.items()}


def incomplete_of(ui_map: dict, name: str) -> list[str]:
    component = by_name(ui_map["components"], name)
    return calls(ui_map, component["field_reads_incomplete"])


FIELD_READS_REACT = {
    "package.json": package(react="^18.2.0", axios="^1.0.0"),
    "src/Profile.tsx": """
import axios from 'axios';
export async function Profile() {
  const { data } = await axios.get('/api/users/1');
  const { data: { roles } } = await axios.get('/api/users/1/roles');
  for (const tag of (await axios.get('/api/tags')).data) { console.info(tag.label); }
  const first = (await axios.get('/api/teams')).data[0].name;
  return <p>{data.first_name} {data.address.city} {roles.length} {first}</p>;
}
""",
    "src/Orders.tsx": """
export function Orders() {
  fetch('/api/orders').then(r => r.json()).then(body => body.items.map(o => o.total));
  return <ul />;
}
""",
    "src/Leaky.tsx": """
import axios from 'axios';
export async function Leaky() {
  const res = await axios.get('/api/leaky');
  remember(res.data);
  const { data: { known, ...rest } } = await axios.get('/api/rest');
  known.flag = true;
  return <p>{known}</p>;
}
""",
}


def test_field_reads_from_awaited_destructured_and_iterated_results(tmp_path):
    ui_map = build_ui_map(write(tmp_path, FIELD_READS_REACT))
    assert reads_of(ui_map, "Profile") == {
        "GET /api/users/1": ["address.city", "first_name"],
        "GET /api/users/1/roles": ["roles"],                       # a destructured key is read, `.length` reads it whole
        "GET /api/tags": ["[].label"],                             # the loop reads each element
        "GET /api/teams": ["[].name"],
    }
    assert reads_of(ui_map, "Orders") == {"GET /api/orders": ["items", "items[].total"]}   # `.json()` unwraps the body
    assert incomplete_of(ui_map, "Profile") == [] and incomplete_of(ui_map, "Orders") == []


def test_untraceable_reads_are_marked_incomplete(tmp_path):
    ui_map = build_ui_map(write(tmp_path, FIELD_READS_REACT))
    # The body passed to a function, and a rest pattern, may read any field.
    assert incomplete_of(ui_map, "Leaky") == ["GET /api/leaky", "GET /api/rest"]
    assert reads_of(ui_map, "Leaky") == {"GET /api/rest": ["known"]}


FIELD_READS_RETURNED = {
    "package.json": package(react="^18.2.0", axios="^1.0.0", **{"@tanstack/react-query": "^5.0.0"}),
    "src/http.ts": "import axios from 'axios';\nexport const api = axios.create({ baseURL: '/' });\n",
    "src/profile.ts": """
import { api } from './http';
export const getProfile = async () => (await api.get('/api/profile')).data;
export function getSettings() { return api.get('/api/settings'); }
""",
    "src/hooks.ts": """
import { useQuery } from '@tanstack/react-query';
import axios from 'axios';
export function useOrders() {
  return useQuery({ queryKey: ['orders'], queryFn: () => axios.get('/api/orders').then(r => r.data) });
}
export const useTeamNames = () => useQuery({ queryKey: ['t'], queryFn: async () => (await axios.get('/api/teams')).data })
  .data?.map(team => team.title);
""",
    "src/Account.tsx": """
import { getProfile, getSettings } from './profile';
import { useOrders } from './hooks';
export async function Account() {
  const profile = await getProfile();
  const { data: settings } = await getSettings();
  const { data } = useOrders();
  return <p>{profile.nickname} {settings.theme} {data.items.map(o => o.id)}</p>;
}
""",
}

ANGULAR_GENERATED = {
    "package.json": package(**{"@angular/core": "^17.0.0"}),
    "src/api/profile.service.ts": """
import { Injectable } from '@angular/core';
import { HttpResponse } from '@angular/common/http';
@Injectable({ providedIn: 'root' })
export class ProfileService extends BaseService {
  static readonly ShowPath = '/api/profile';
  show$Response(params?: {}): Observable<StrictHttpResponse<Profile>> {
    const rb = new RequestBuilder(this.rootUrl, ProfileService.ShowPath, 'get');
    return this.http.request(rb.build({ responseType: 'json' })).pipe(
      filter((r: any) => r instanceof HttpResponse),
      map((r: HttpResponse<any>) => {
        const converted = this.jsonConvert.deserialize(r.body, Profile);
        r = r.clone({ body: converted });
        return r as StrictHttpResponse<Profile>;
      })
    );
  }
  show(params?: {}): Observable<Profile> {
    return this.show$Response(params).pipe(map((r: StrictHttpResponse<Profile>) => r.body as Profile));
  }
}
""",
    "src/app/names.service.ts": """
import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
@Injectable({ providedIn: 'root' })
export class NamesService {
  private http = inject(HttpClient);
  names() { return this.http.get('/api/people').pipe(map(people => people.map(p => p.full_name))); }
}
""",
    "src/app/profile.component.ts": """
import { Component } from '@angular/core';
import { ProfileService } from '../api/profile.service';
import { NamesService } from './names.service';
@Component({ selector: 'app-profile', template: '<p></p>' })
export class ProfileComponent {
  constructor(private profiles: ProfileService, private people: NamesService) {}
  load() {
    this.profiles.show().subscribe(res => console.info(res.data.first_name, res.data.roles.length));
    this.people.names().subscribe(names => names.forEach(name => console.info(name)));
  }
}
""",
}


def test_field_reads_follow_returned_results_into_components(tmp_path):
    react = build_ui_map(write(tmp_path / "react", FIELD_READS_RETURNED))
    assert reads_of(react, "Account") == {
        "GET /api/profile": ["nickname"],                          # through an async function returning `.data`
        "GET /api/settings": ["theme"],                            # an axios response returned whole
        "GET /api/orders": ["items", "items[].id"],                # through a React Query hook's `data`
    }
    angular = build_ui_map(write(tmp_path / "angular", ANGULAR_GENERATED))
    # Generated `$Response` plumbing (deserialize, clone, `.body`) passes the fields on; the service's own
    # `map` reads `full_name` for every component that calls `names()`.
    assert reads_of(angular, "ProfileComponent") == {
        "GET /api/profile": ["data.first_name", "data.roles"],
        "GET /api/people": ["[].full_name"],
    }
    assert incomplete_of(angular, "ProfileComponent") == []


FIELD_READS_TEMPLATES = {
    "package.json": package(**{"@angular/core": "^17.0.0"}),
    "src/app/user.component.ts": """
import { Component, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
interface User { first_name: string; nickname: string; roles: { label: string }[]; }
@Component({ selector: 'app-user', templateUrl: './user.component.html' })
export class UserComponent {
  private http = inject(HttpClient);
  user?: User;
  load() { this.http.get<User>('/api/users/1').subscribe(u => this.user = u); }
  greet(person: User) { return 'Hi ' + person.nickname; }
}
""",
    "src/app/user.component.html": """<h1>{{ user?.first_name }}</h1>
<ul><li *ngFor="let role of user.roles">{{ role.label }}</li></ul>
<p [title]="'user.nickname' | translate">{{ user.first_name.toUpperCase() }}</p>
""",
}

FIELD_READS_VUE = {
    "package.json": package(vue="^3.4.0", axios="^1.0.0"),
    "src/Orders.vue": """<template>
  <ul><li v-for="order in orders" :key="order.id">{{ order.code }}</li></ul>
  <p>{{ summary.total }}</p>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue';
import axios from 'axios';
const orders = ref([]);
const summary = (await axios.get('/api/orders/summary')).data;
onMounted(async () => { orders.value = (await axios.get('/api/orders')).data.items; });
</script>
""",
}


def test_field_reads_from_typed_values_and_templates(tmp_path):
    angular = build_ui_map(write(tmp_path / "angular", FIELD_READS_TEMPLATES))
    assert reads_of(angular, "UserComponent") == {"GET /api/users/1": ["first_name", "nickname", "roles", "roles[].label"]}
    sources = {(read["path"], read["source"]) for read in by_name(angular["components"], "UserComponent")["field_reads"]}
    assert ("first_name", "template") in sources and ("nickname", "type") in sources
    template_read = next(r for r in by_name(angular["components"], "UserComponent")["field_reads"] if r["path"] == "first_name")
    assert template_read["file"] == "src/app/user.component.html" and template_read["line"] == 1
    assert angular["http_calls"][0]["response_type"] == "User"

    vue = build_ui_map(write(tmp_path / "vue", FIELD_READS_VUE))
    assert reads_of(vue, "Orders") == {"GET /api/orders": ["items", "items[].code", "items[].id"],
                                       "GET /api/orders/summary": ["total"]}


def test_a_shared_service_read_counts_only_for_components_importing_it(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^18.2.0", axios="^1.0.0"),
        "src/api.ts": "import axios from 'axios';\nexport const getPeople = () => axios.get('/api/people');\n",
        "src/names.ts": "import { getPeople } from './api';\n"
                        "export const names = async () => (await getPeople()).data.map(p => p.full_name);\n",
        "src/Names.tsx": "import { names } from './names';\nexport async function Names() { await names(); return <ul />; }\n",
        "src/Count.tsx": "import { getPeople } from './api';\n"
                         "export async function Count() { const { data } = await getPeople(); return <b>{data.length}</b>; }\n",
    }))
    assert reads_of(ui_map, "Names") == {"GET /api/people": ["[].full_name"]}
    assert reads_of(ui_map, "Count") == {}                       # it never imports names.ts, which reads full_name


def test_component_interface_angular(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(**{"@angular/core": "^17.0.0"}),
        "src/app/card.component.ts": """
import { Component, Input, Output, EventEmitter, input, model, output } from '@angular/core';
@Component({ selector: 'app-card', template: '<ng-content select="[header]"></ng-content><div><ng-content></ng-content></div>' })
export class CardComponent {
  @Input() title!: string;
  @Input({ alias: 'cardId', required: true }) id: number;
  @Input('tone') set color(value: string) {}
  @Output() saved = new EventEmitter<string>();
  @Output('closed') close = new EventEmitter<void>();
  size = input<'s' | 'l'>();
  order = input.required<Order>();
  count = model(0);
  picked = output<number>();
  private hidden = 1;
}
""",
    }))
    card = by_name(ui_map["components"], "CardComponent")
    assert [(i["name"], i["required"]) for i in card["inputs"]] == [
        ("title", False), ("cardId", True), ("tone", False), ("size", False), ("order", True), ("count", False)]
    assert next(i for i in card["inputs"] if i["name"] == "order")["type"] == "Order"
    assert card["outputs"] == ["saved", "closed", "countChange", "picked"]
    assert card["slots"] == ["[header]", "default"] and card["inputs_complete"] is True


def interface_of(ui_map: dict, name: str) -> tuple:
    component = by_name(ui_map["components"], name)
    return ([(i["name"], i["required"]) for i in component["inputs"]], component["outputs"], component["slots"],
            component["inputs_complete"])


def test_component_interface_react(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^18.2.0"),
        "src/types.ts": "export interface BadgeProps { count: number; tone?: string; onClick?: () => void; }\n",
        "src/Card.tsx": """
import { memo } from 'react';
import type { BadgeProps } from './types';
interface CardProps { title: string; subtitle?: string; onSave: (id: number) => void; children?: React.ReactNode }
export function Card({ title, subtitle = '', onSave, children }: CardProps) { return <div>{children}</div>; }
export const Badge: React.FC<BadgeProps> = ({ count, ...rest }) => <span {...rest}>{count}</span>;
export const Tag = memo(function Tag({ label }: { label: string }) { return <i>{label}</i>; });
export function Loose(props) { return <b>{props.text}</b>; }
""",
    }))
    assert interface_of(ui_map, "Card") == ([("title", True), ("subtitle", False)], ["onSave"], ["default"], True)
    assert interface_of(ui_map, "Badge") == ([("count", True), ("tone", False)], ["onClick"], [], False)  # `...rest`
    assert interface_of(ui_map, "Tag") == ([("label", True)], [], [], True)
    assert interface_of(ui_map, "Loose")[3] is False                                  # untyped `props`


def test_component_interface_vue(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(vue="^3.4.0"),
        "src/Panel.vue": """<template><section><slot name="header" /><slot /></section></template>
<script setup lang="ts">
const props = withDefaults(defineProps<{ title: string; size?: number }>(), { size: 1 });
const emit = defineEmits<{ (e: 'save', id: number): void; (e: 'close'): void }>();
</script>
""",
        "src/Picker.vue": """<template><button @click="$emit('clicked')">{{ label }}</button></template>
<script>
export default {
  props: { id: { type: Number, required: true }, label: String },
  emits: ['picked'],
  methods: { done() { this.$emit('finished'); } },
};
</script>
""",
        "src/Plain.vue": "<template><p /></template>\n<script setup>\ndefineProps(['first', 'second']);\ndefineEmits(['changed']);\n</script>\n",
    }))
    assert interface_of(ui_map, "Panel") == ([("title", True), ("size", False)], ["save", "close"], ["header", "default"], True)
    assert interface_of(ui_map, "Picker") == ([("id", True), ("label", False)], ["picked", "finished", "clicked"], [], True)
    assert interface_of(ui_map, "Plain") == ([("first", False), ("second", False)], ["changed"], [], True)


def unused_names(ui_map: dict) -> list[str]:
    return sorted(component["name"] for component in ui_map["components"] if component.get("unused"))


def test_unused_components(tmp_path):
    angular = build_ui_map(write(tmp_path / "angular", {
        "package.json": package(**{"@angular/core": "^17.0.0"}),
        "src/main.ts": "import { platformBrowserDynamic } from '@angular/platform-browser-dynamic';\n"
                       "import { AppModule } from './app/app.module';\nplatformBrowserDynamic().bootstrapModule(AppModule);\n",
        "src/app/app.module.ts": """
import { NgModule } from '@angular/core';
import { AppComponent } from './app.component';
import { OrphanComponent } from './orphan.component';
import { ListComponent } from './list.component';
import { ConfirmComponent } from './confirm.component';
@NgModule({ declarations: [AppComponent, OrphanComponent, ListComponent, ConfirmComponent], bootstrap: [AppComponent] })
export class AppModule {}
""",
        "src/app/app.routes.ts": "import { ListComponent } from './list.component';\n"
                                 "export const routes = [{ path: 'list', component: ListComponent }];\n",
        "src/app/app.component.ts": "import { Component } from '@angular/core';\n"
                                    "@Component({ selector: 'app-root', template: '<router-outlet />' })\nexport class AppComponent {}\n",
        "src/app/list.component.ts": """
import { Component } from '@angular/core';
import { ConfirmComponent } from './confirm.component';
@Component({ selector: 'app-list', template: '<app-row />' })
export class ListComponent { constructor(private dialog: Dialog) {} remove() { this.dialog.open(ConfirmComponent); } }
""",
        "src/app/row.component.ts": "import { Component } from '@angular/core';\n"
                                    "@Component({ selector: 'app-row', template: '<i></i>' })\nexport class RowComponent {}\n",
        "src/app/confirm.component.ts": "import { Component } from '@angular/core';\n"
                                        "@Component({ selector: 'app-confirm', template: '' })\nexport class ConfirmComponent {}\n",
        "src/app/orphan.component.ts": "import { Component } from '@angular/core';\n"
                                       "@Component({ selector: 'app-orphan', template: '' })\nexport class OrphanComponent {}\n",
    }))
    # Declared in a module, but no route, template or code uses it.
    assert unused_names(angular) == ["OrphanComponent"] and "unused_note" not in angular

    react = build_ui_map(write(tmp_path / "react", {
        "package.json": package(react="^18.2.0"),
        "src/main.tsx": "import { createRoot } from 'react-dom/client';\nimport App from './App';\n"
                        "createRoot(document.getElementById('root')).render(<App />);\n",
        "src/App.tsx": "export default function App() { return <main />; }\n",
        "src/Old.tsx": "export function Old() { return <p />; }\n",
        "packages/ui/package.json": json.dumps({"name": "@shop/ui", "main": "index.ts"}),
        "packages/ui/Button.tsx": "export function Button() { return <button />; }\n",
    }))
    assert unused_names(react) == ["Old"]                       # a published package's component is used by others

    vue = build_ui_map(write(tmp_path / "vue", {
        "package.json": package(vue="^3.4.0"),
        "src/Tabs.vue": "<template><component :is=\"current\" /></template>\n<script setup>\nconst current = 'A';\n</script>\n",
        "src/Spare.vue": "<template><p /></template>\n",
    }))
    assert "src/Tabs.vue" in vue["unused_note"]                 # dynamic components: unused is only a candidate list

    inertia = build_ui_map(write(tmp_path / "inertia", {
        "package.json": package(vue="^3.4.0", **{"@inertiajs/vue3": "^1.0.0"}),
        "resources/js/Pages/Home.vue": "<template><p /></template>\n",
        "resources/js/Components/Unused.vue": "<template><p /></template>\n",
    }))
    assert unused_names(inertia) == ["Unused"]                  # Inertia pages are rendered by the back end


def layouts_of(ui_map: dict) -> dict[str, list[str]]:
    return {c["name"]: c["layout_of"] for c in ui_map["components"] if c.get("layout")}


def route_layouts(ui_map: dict, path: str) -> list[str]:
    names = {c["id"]: c["name"] for c in ui_map["components"]}
    return [names[i] for i in next(r for r in ui_map["routes"] if r["path"] == path)["layouts"]]


def test_layout_components(tmp_path):
    angular = build_ui_map(write(tmp_path / "angular", {
        "package.json": package(**{"@angular/core": "^17.0.0"}),
        "src/app/app.routes.ts": """
import { Routes } from '@angular/router';
import { ShellComponent } from './shell.component';
import { OrdersComponent } from './orders.component';
import { LoginComponent } from './login.component';
import { AdminShellComponent } from './admin-shell.component';
export const routes: Routes = [
  { path: '', component: ShellComponent, children: [{ path: 'orders', component: OrdersComponent }] },
  { path: 'admin', component: AdminShellComponent, loadChildren: () => import('./admin.routes').then(m => m.ADMIN) },
  { path: 'login', component: LoginComponent },
];
""",
        "src/app/admin.routes.ts": "import { AuditComponent } from './audit.component';\n"
                                   "export const ADMIN = [{ path: 'audit', component: AuditComponent }];\n",
        "src/app/shell.component.ts": "import { Component } from '@angular/core';\n"
                                      "@Component({ selector: 'app-shell', template: '<nav></nav><router-outlet />' })\nexport class ShellComponent {}\n",
        "src/app/admin-shell.component.ts": "import { Component } from '@angular/core';\n"
                                            "@Component({ selector: 'app-admin', template: '<router-outlet></router-outlet>' })\nexport class AdminShellComponent {}\n",
        "src/app/orders.component.ts": "import { Component } from '@angular/core';\n@Component({ selector: 'app-orders', template: '' })\nexport class OrdersComponent {}\n",
        "src/app/audit.component.ts": "import { Component } from '@angular/core';\n@Component({ selector: 'app-audit', template: '' })\nexport class AuditComponent {}\n",
        "src/app/login.component.ts": "import { Component } from '@angular/core';\n@Component({ selector: 'app-login', template: '' })\nexport class LoginComponent {}\n",
    }))
    assert layouts_of(angular) == {"ShellComponent": ["/orders"], "AdminShellComponent": ["/admin/audit"]}
    assert route_layouts(angular, "/orders") == ["ShellComponent"] and route_layouts(angular, "/login") == []
    assert route_layouts(angular, "/admin/audit") == ["AdminShellComponent"]

    react = build_ui_map(write(tmp_path / "react", {
        "package.json": package(react="^18.2.0", **{"react-router-dom": "^6.22.0"}),
        "src/App.tsx": """
import { Routes, Route, Outlet } from 'react-router-dom';
export function Layout() { return <main><Outlet /></main>; }
export function Inbox() { return <ul />; }
export function Settings() { return <form />; }
export default function App() {
  return <Routes><Route path="/" element={<Layout />}><Route path="inbox" element={<Inbox />} /></Route>
    <Route path="/settings" element={<Settings />} /></Routes>;
}
""",
    }))
    assert layouts_of(react) == {"Layout": ["/inbox"]} and route_layouts(react, "/settings") == []

    vue = build_ui_map(write(tmp_path / "vue", {
        "package.json": package(vue="^3.4.0"),
        "src/router.ts": "import Frame from './Frame.vue';\nimport Page from './Page.vue';\n"
                         "export const routes = [{ path: '/app', component: Frame, children: [{ path: 'page', component: Page }] }];\n",
        "src/Frame.vue": "<template><header /><RouterView /></template>\n",
        "src/Page.vue": "<template><p /></template>\n",
    }))
    assert layouts_of(vue) == {"Frame": ["/app/page"]}

    rooted = build_ui_map(write(tmp_path / "rooted", {
        "package.json": package(**{"@angular/core": "^17.0.0"}),
        "src/main.ts": "import { bootstrapApplication } from '@angular/platform-browser';\n"
                       "import { AppComponent } from './app/app.component';\nbootstrapApplication(AppComponent);\n",
        "src/app/app.component.ts": "import { Component } from '@angular/core';\n"
                                    "@Component({ selector: 'app-root', template: '<app-frame />' })\nexport class AppComponent {}\n",
        "src/app/frame.component.ts": "import { Component } from '@angular/core';\n"
                                      "@Component({ selector: 'app-frame', template: '<router-outlet />' })\nexport class FrameComponent {}\n",
        "src/app/app.routes.ts": "import { HomeComponent } from './home.component';\n"
                                 "export const routes = [{ path: 'home', component: HomeComponent }];\n",
        "src/app/home.component.ts": "import { Component } from '@angular/core';\n"
                                     "@Component({ selector: 'app-home', template: '' })\nexport class HomeComponent {}\n",
    }))
    # The root embeds the frame that holds the outlet: the frame wraps every route.
    assert layouts_of(rooted) == {"FrameComponent": ["/home"]}


SVELTEKIT = {
    "package.json": package(svelte="^5.0.0", **{"@sveltejs/kit": "^2.0.0"}),
    "src/routes/+layout.svelte": "<script>\n  let { children } = $props();\n</script>\n<nav />\n{@render children()}\n<slot />\n",
    "src/routes/+page.svelte": "<script>\n  import Card from '$lib/Card.svelte';\n</script>\n<Card title=\"Home\" />\n",
    "src/routes/orders/[id]/+page.svelte": """<script lang="ts">
  import { onMount } from 'svelte';
  let order = $state(null);
  onMount(async () => { order = await (await fetch('/api/orders/1')).json(); });
</script>
{#if order}
  <h1>{order.number}</h1>
  {#each order.lines as line}<p>{line.sku}</p>{/each}
{/if}
""",
    "src/routes/(shop)/cart/+page.svelte": "<p>cart</p>\n",
    "src/lib/Card.svelte": """<script>
  import { createEventDispatcher } from 'svelte';
  export let title;
  export let tone = 'light';
  const dispatch = createEventDispatcher();
  function pick() { dispatch('picked', title); }
</script>
<div on:click={pick}><slot name="footer" /></div>
""",
    "src/lib/Badge.svelte": "<script lang=\"ts\">\n  let { count, label = '' }: { count: number; label?: string } = $props();\n</script>\n<b>{count}</b>\n",
    "src/lib/Broken.svelte": "<script>\n  let = = ;\n</script>\n<p>\n",
}


def test_svelte_and_sveltekit_ui_map(tmp_path):
    ui_map = build_ui_map(write(tmp_path, SVELTEKIT))
    assert ui_map["framework"] == "svelte" and ui_map["meta_framework"] == "sveltekit"
    routes = {route["path"]: route for route in ui_map["routes"]}
    assert sorted(routes) == ["/", "/cart", "/orders/:id"]
    names = {c["id"]: c["name"] for c in ui_map["components"]}
    home = next(c for c in ui_map["components"] if c["id"] == routes["/"]["component_id"])
    assert [names[i] for i in home["uses"]] == ["Card"]
    layout = next(c for c in ui_map["components"] if c["file"] == "src/routes/+layout.svelte")
    assert layout["layout"] and sorted(layout["layout_of"]) == ["/", "/cart", "/orders/:id"]
    assert interface_of(ui_map, "Card") == ([("title", True), ("tone", False)], ["picked"], ["footer"], True)
    assert interface_of(ui_map, "Badge") == ([("count", True), ("label", False)], [], [], True)
    detail = next(c for c in ui_map["components"] if c["id"] == routes["/orders/:id"]["component_id"])
    assert sorted({r["path"] for r in detail["field_reads"]}) == ["lines", "lines[].sku", "number"]
    assert any(c["file"] == "src/lib/Broken.svelte" for c in ui_map["components"])   # kept even when unparsable


def test_existing_implementations(tmp_path):
    from projects.frontend.service import existing_implementations
    ui_map = {"project_id": "web", "revision_id": "rev_1", **build_ui_map(write(tmp_path, VUE))}
    operations = [{"operation": "GET /orders/{id}", "summary": "Show one order", "contract": "Shop"},
                  {"operation": "POST /payments", "summary": "Pay an invoice", "contract": "Shop"}]
    found = existing_implementations("web", "show the order detail page", ui_map_loader=lambda p, r=None: ui_map,
                                     operations_loader=lambda p: operations)
    assert found["query_words"] == ["detail", "order", "page", "show"]
    # The screen that renders it first, then the component itself.
    assert [(m["kind"], m["name"]) for m in found["matches"][:2]] == [("route", "/orders/:id"), ("component", "OrderDetail")]
    component = found["matches"][1]
    assert component["file"] == "src/views/OrderDetail.vue" and component["matched"] == ["detail", "order"]
    kinds = {(m["kind"], m["name"]) for m in found["matches"]}
    assert ("route", "/orders/:id") in kinds and ("operation", "GET /orders/{id}") in kinds
    assert ("operation", "POST /payments") not in kinds
    scores = [m["score"] for m in found["matches"]]
    assert scores == sorted(scores, reverse=True) and len(found["matches"]) <= 20
    # A word found only in a file path counts less than the same word in a name.
    in_paths = existing_implementations("web", "src", ui_map_loader=lambda p, r=None: ui_map, operations_loader=lambda p: [])
    assert in_paths["matches"] and all(m["score"] == 1 for m in in_paths["matches"])
    with pytest.raises(ValueError):
        existing_implementations("web", "a b", ui_map_loader=lambda p, r=None: ui_map, operations_loader=lambda p: [])


class RecordingStore:
    """A Neo4j store that records statements and answers with row counts."""

    def __init__(self):
        self.statements = []

    def structured_query(self, cypher, param_map=None):
        self.statements.append((cypher, param_map or {}))
        return [{"count": len((param_map or {}).get("data") or [])}]


def RecordingGraph(down: bool = False):                     # noqa: N802 — reads like the class it stands in for
    from inspection.graph import InspectionGraph
    graph = InspectionGraph()
    graph._store, graph._store_failed = (None, True) if down else (RecordingStore(), False)
    graph.statements = graph._store.statements if graph._store else []
    return graph


def test_ui_map_in_graph(tmp_path):
    from types import SimpleNamespace

    from projects.frontend.service import ui_map_for_revision, write_ui_graph

    ui_map = build_ui_map(write(tmp_path / "react", {
        "package.json": package(react="^18.2.0", axios="^1.0.0", **{"react-router-dom": "^6.22.0"}),
        "src/Row.tsx": "import axios from 'axios';\nexport function Row() { axios.get('/api/orders'); return <li />; }\n",
        "src/App.tsx": """
import { Routes, Route, Outlet } from 'react-router-dom';
import { Row } from './Row';
export function Layout() { return <main><Outlet /></main>; }
export function Orders() { return <ul><Row /></ul>; }
export default function App() {
  return <Routes><Route path="/" element={<Layout />}><Route path="orders" element={<Orders />} /></Route></Routes>;
}
""",
    }))
    graph = RecordingGraph()
    counts = write_ui_graph("ui:web:rev_1", ui_map, graph=graph)
    assert "DETACH DELETE" in graph.statements[0][0] and graph.statements[0][1]["collection"] == "ui:web:rev_1"
    import re as regex
    rows = {regex.search(r"MERGE \(\w+:(\w+)|\[e:(\w+)\]", cypher).group(1) or regex.search(r"\[e:(\w+)\]", cypher).group(1):
            params["data"] for cypher, params in graph.statements[1:]}
    ids = {row["name"]: row["id"] for row in rows["UiComponent"]}
    assert ids["Row"] == "ui:web:rev_1|c|src/Row.tsx#Row"
    edges = {kind: {(r["source"], r["target"]) for r in rows[kind]} for kind in ("RENDERS", "USES", "REQUESTS", "WRAPS")}
    route = {row["path"]: row["id"] for row in rows["UiRoute"]}
    assert (route["/orders"], ids["Orders"]) in edges["RENDERS"] and (ids["Orders"], ids["Row"]) in edges["USES"]
    assert (ids["Layout"], route["/orders"]) in edges["WRAPS"]
    assert [r["target"].rsplit("|", 1)[1] for r in rows["REQUESTS"]] == ["0"] and counts["components"] == 4

    # Neo4j down: the map is still built and served.
    revision = {"revision_id": "rev_" + "c" * 32, "state": "ready", "source_archive_sha256": "d" * 64, "source_kind": "git"}
    (tmp_path / "cache").mkdir()
    served = ui_map_for_revision("web", registry=FakeRegistry(revision), cache_dir=tmp_path / "cache",
                                 source_resolver=lambda c: SimpleNamespace(path=tmp_path / "react", archive_sha256="d" * 64),
                                 graph=RecordingGraph(down=True))
    assert served["framework"] == "react" and write_ui_graph("x", ui_map, graph=RecordingGraph(down=True)) == {}


def test_module_coupling(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {
        "package.json": package(react="^18.2.0"),
        "src/a.ts": "import { b } from './b';\nexport const a = () => b();\n",
        "src/b.ts": "import { c } from './c';\nexport const b = () => c();\n",
        "src/c.ts": "import { a } from './a';\nexport const c = () => a();\n",
        "src/d.tsx": "import { a } from './a';\nimport { b } from './b';\nexport function D() { a(); b(); return <p />; }\n",
        "src/e.ts": "export const e = 1;\n",
    }))
    coupling = ui_map["coupling"]
    assert coupling["modules"] == 5
    assert coupling["fan_in"][:2] == [{"file": "src/a.ts", "count": 2}, {"file": "src/b.ts", "count": 2}]
    assert coupling["fan_out"][0] == {"file": "src/d.tsx", "count": 2}
    assert coupling["cycles"] == [["src/a.ts", "src/b.ts", "src/c.ts"]] and coupling["cycles_total"] == 1


def test_component_tests(tmp_path):
    """frontend-tests-and-vitals clauses 1-2: test files that import a component's file, through barrels."""
    files = {**VUE,
             "src/components/index.ts": "export { default as OrderCard } from './OrderCard.vue';\n",
             "src/components/OrderCard.spec.ts": "import { mount } from '@vue/test-utils';\n"
                                                 "import OrderCard from './OrderCard.vue';\nmount(OrderCard);\n",
             "src/__tests__/cards.ts": "import { OrderCard } from '@/components';\nfetch('/api/from-test');\n",
             "src/views/HomeView.test.tsx": "import Home from '../views/HomeView.vue';\n"}
    ui_map = build_ui_map(write(tmp_path, files))
    assert by_name(ui_map["components"], "OrderCard")["tests"] == ["src/__tests__/cards.ts", "src/components/OrderCard.spec.ts"]
    assert by_name(ui_map["components"], "HomeView")["tests"] == ["src/views/HomeView.test.tsx"]
    assert by_name(ui_map["components"], "OrdersView")["tests"] == []
    # A test file never becomes a component, route or request of the map.
    assert not any("spec" in c["file"] or "__tests__" in c["file"] for c in ui_map["components"])
    assert all("from-test" not in (call["url"] or "") for call in ui_map["http_calls"])


def test_ui_graph_written_for_every_revision_of_cached_source(tmp_path):
    """A revision whose source matches a cached map still gets its own graph collection, written once; a write that
    failed while the graph was down is retried on the next read."""
    from types import SimpleNamespace

    from projects.frontend.service import ui_map_for_revision

    write(tmp_path / "react", {"package.json": package(react="^18.2.0"),
                               "src/App.tsx": "export default function App() { return <main />; }\n"})
    (tmp_path / "cache").mkdir()

    def serve(revision_id, graph):
        revision = {"revision_id": revision_id, "state": "ready", "source_archive_sha256": "d" * 64, "source_kind": "git"}
        return ui_map_for_revision("web", revision_id, registry=FakeRegistry(revision), cache_dir=tmp_path / "cache",
                                   source_resolver=lambda c: SimpleNamespace(path=tmp_path / "react", archive_sha256="d" * 64),
                                   graph=graph)

    def written(graph):
        return [params["collection"] for cypher, params in graph.statements if "DETACH DELETE" in cypher]

    first, second, again = RecordingGraph(), RecordingGraph(), RecordingGraph()
    serve("rev_" + "1" * 32, first)
    serve("rev_" + "2" * 32, second)                      # same source: the cached map, but its own collection
    serve("rev_" + "2" * 32, again)                       # already written: no second write
    assert written(first) == ["ui:web:rev_" + "1" * 32] and written(second) == ["ui:web:rev_" + "2" * 32]
    assert written(again) == []

    serve("rev_" + "3" * 32, RecordingGraph(down=True))   # graph down: nothing recorded as written
    retried = RecordingGraph()
    serve("rev_" + "3" * 32, retried)
    assert written(retried) == ["ui:web:rev_" + "3" * 32]


def test_tsconfig_comments_are_dropped_outside_strings_only():
    """A `//` line once swallowed the rest of the file (the old pattern ran with re.S)."""
    import json

    from projects.ui_source.ui_map import strip_jsonc

    text = '{\n  // paths for the app\n  "compilerOptions": {"paths": {"@app/*": ["src/app/*"]}, /* x */ "u": "http://a/*b*/",},\n}'
    assert json.loads(strip_jsonc(text)) == {"compilerOptions": {"paths": {"@app/*": ["src/app/*"]}, "u": "http://a/*b*/"}}


def test_a_method_decided_at_run_time_is_marked(tmp_path):
    ui_map = build_ui_map(write(tmp_path, {"package.json": json.dumps({"dependencies": {"react": "19", "axios": "1"}}), "src/save.jsx": """
import axios from 'axios';
export function Save({ isNew, verb, options }) {
  fetch('/a', { method: isNew ? 'POST' : 'PUT' });
  fetch('/b', { method: verb });
  fetch('/c', options);
  fetch('/d', { ...options });
  axios({ url: '/e', method: verb });
  axios.request({ url: '/f', method: verb });
  fetch('/g');
  fetch('/h', { method: 'PUT', ...options });
  fetch('/i', { headers: { ...options } });
  axios.request({ url: '/j' });
  axios({ url: '/k', method: 'DELETE' });
  return <a />;
}
"""}))
    found = {call["url"]: (call["method"], bool(call.get("method_unknown"))) for call in ui_map["http_calls"]}
    assert {url for url, (_method, unknown) in found.items() if unknown} == {"/a", "/b", "/c", "/d", "/e", "/f"}
    assert {url: method for url, (method, unknown) in found.items() if not unknown} == {"/g": "GET", "/h": "PUT", "/i": "GET", "/j": "GET", "/k": "DELETE"}


def test_a_map_says_which_files_it_could_not_read(tmp_path, monkeypatch):
    root = write(tmp_path, VUE)
    assert build_ui_map(root)["incomplete"] == []
    monkeypatch.setattr("projects.ui_source.ui_map.MAX_FILE_BYTES", 10)
    ui_map = build_ui_map(root)
    assert "were skipped" in ui_map["incomplete"][0] and ui_map["incomplete"][0] in ui_map["notes"]


def test_the_chat_tool_reads_applications_in_any_folder(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from agent_tools.frontend import FRONTEND_TOOLS
    from agent_tools.types import ToolContext
    from projects.frontend.service import ui_map_for_revision

    package = json.dumps({"dependencies": {"react": "19"}})
    root = write(tmp_path / "source", {f"{folder}/{file}": text for folder in ("web app", "admin")
                                       for file, text in {"package.json": package, "src/App.jsx": "export function App() { return <a/>; }"}.items()})
    revision = {"revision_id": "rev_" + "a" * 32, "state": "ready", "source_archive_sha256": "b" * 64, "source_kind": "git"}
    (tmp_path / "cache").mkdir()
    broken = set()

    def read(project_id, revision_id=None, app_root=None):
        if app_root in broken:
            raise ValueError("Broken.")
        return ui_map_for_revision(project_id, revision_id, app_root, registry=FakeRegistry(revision), cache_dir=tmp_path / "cache", graph=RecordingGraph(),
                                   source_resolver=lambda _context: SimpleNamespace(path=root, archive_sha256="b" * 64))

    roots = [app["root"] for app in read("web")["apps"]]
    assert roots == ["admin", "web app"]
    monkeypatch.setattr("projects.frontend.service.ui_map_for_revision", read)
    look = lambda: FRONTEND_TOOLS[0].handler({}, ToolContext(workflow="chat", project_id="web"))   # noqa: E731
    assert all(f"== Application {folder}" in look() for folder in roots)
    broken.add("web app")
    assert "== Application admin" in look() and "(application web app could not be read: Broken.)" in look()
