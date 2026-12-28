"""Applications of an Nx or Angular CLI workspace. Spec: .archcore/frontend-assist/workspace-applications.spec.md"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from projects.frontend.service import ui_map_for_revision
from projects.ui_source.ui_map import build_ui_map
from projects.ui_source.workspace import workspace_apps
from tests.test_frontend_ui_map import FakeRegistry, RecordingGraph, package, write


def component(name: str, selector: str, template: str = "", imports: str = "", body: str = "") -> str:
    return (f"import {{ Component }} from '@angular/core';\n{imports}"
            f"@Component({{ selector: '{selector}', template: '{template}' }})\nexport class {name} {{ {body} }}\n")


def app(folder: str, pages: str) -> dict[str, str]:
    """An application whose root holds the outlet and which loads its pages from a library."""
    return {
        f"apps/{folder}/project.json": json.dumps({"name": folder, "projectType": "application", "sourceRoot": f"apps/{folder}/src",
                                                   "targets": {"build": {"options": {"main": f"apps/{folder}/src/main.ts"}}}}),
        f"apps/{folder}/src/main.ts": "import { AppModule } from './app/app.module';\nplatformBrowserDynamic().bootstrapModule(AppModule);\n",
        f"apps/{folder}/src/app/app.module.ts": "import { AppComponent } from './app.component';\nimport { routes } from './app.routes';\n"
                                                "@NgModule({ declarations: [AppComponent], bootstrap: [AppComponent] })\nexport class AppModule {}\n",
        f"apps/{folder}/src/app/app.component.ts": component("AppComponent", "app-root", "<router-outlet></router-outlet>"),
        f"apps/{folder}/src/app/app.routes.ts": f"export const routes: Routes = [\n  {{ path: '', loadChildren: () => import('{pages}').then((m) => m.PagesModule) }},\n"
                                                "  { path: 'account', loadChildren: () => import('@auth').then((m) => m.AuthModule) },\n];\n",
    }


def pages(folder: str, only: str) -> dict[str, str]:
    """A page library: a redirect to a dashboard that both applications have, and a page of its own."""
    title = folder.capitalize()
    return {
        f"libs/{folder}/index.ts": "export * from './pages.module';\n",
        f"libs/{folder}/pages.module.ts": "import { PagesRoutingModule } from './pages-routing.module';\nexport class PagesModule {}\n",
        f"libs/{folder}/pages-routing.module.ts": f"""
import {{ DashboardComponent }} from './dashboard.component';
import {{ {title}OnlyComponent }} from './only.component';
const routes: Routes = [
  {{ path: '', redirectTo: 'dashboard' }},
  {{ path: 'dashboard', component: DashboardComponent }},
  {{ path: '{only}', component: {title}OnlyComponent }},
];
""",
        f"libs/{folder}/dashboard.component.ts": component(
            "DashboardComponent", "app-dashboard", "<app-card></app-card>", "import { SharedModule } from '@shared';\nimport { HttpClient } from '@angular/common/http';\n",
            f"constructor(private http: HttpClient) {{}} load() {{ return this.http.get('/{folder}/stats'); }}"),
        f"libs/{folder}/only.component.ts": component(f"{title}OnlyComponent", f"app-{folder}-only"),
    }


WORKSPACE = {
    "package.json": package(**{"@angular/core": "^15.0.0", "@angular/router": "^15.0.0"}),
    "tsconfig.base.json": json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {
        "@tenant": ["libs/tenant/index.ts"], "@client": ["libs/client/index.ts"], "@shared": ["libs/shared/index.ts"], "@auth": ["libs/auth/auth.module.ts"]}}}),
    **app("tenant", "@tenant"), **app("client", "@client"), **pages("tenant", "staff"), **pages("client", "bookings"),
    "apps/tenant-e2e/project.json": json.dumps({"name": "tenant-e2e", "projectType": "application"}),
    "apps/tenant-e2e/src/support.ts": "export const x = 1;\n",
    "apps/api/project.json": json.dumps({"name": "api", "projectType": "application"}),
    "apps/api/src/main.ts": "import { NestFactory } from '@nestjs/core';\n",
    "libs/shared/index.ts": "export * from './shared.module';\n",
    "libs/shared/shared.module.ts": "import { CardComponent } from './card.component';\nexport class SharedModule {}\n",
    "libs/shared/card.component.ts": component("CardComponent", "app-card"),
    # A copy no application imports, closer to the tenant's pages than the shared one.
    "libs/tenant/old/card.component.ts": component("CardComponent", "app-card"),
    "libs/auth/auth.module.ts": "import { AuthRoutingModule } from './auth-routing.module';\nexport class AuthModule {}\n",
    "libs/auth/auth-routing.module.ts": "import { SignInComponent } from './sign-in.component';\nconst routes: Routes = [{ path: 'sign-in', component: SignInComponent }];\n",
    "libs/auth/sign-in.component.ts": component("SignInComponent", "app-sign-in"),
}


def by_id(ui_map: dict) -> dict[str, dict]:
    return {item["id"]: item for item in ui_map["components"]}


def test_applications_are_found_and_their_parts_told_apart(tmp_path):
    ui_map = build_ui_map(write(tmp_path, WORKSPACE))
    assert [(item["root"], item["name"]) for item in ui_map["workspace_apps"]] == [("apps/client", "client"), ("apps/tenant", "tenant")]  # no e2e, no server
    components = by_id(ui_map)
    assert components["libs/shared/card.component.ts#CardComponent"]["apps"] == ["apps/client", "apps/tenant"]
    assert components["libs/tenant/only.component.ts#TenantOnlyComponent"]["apps"] == ["apps/tenant"]
    assert components["libs/tenant/old/card.component.ts#CardComponent"]["apps"] == []
    # Each root is around its own application's routes only; both hold a /dashboard.
    assert components["apps/tenant/src/app/app.component.ts#AppComponent"]["layout_of"] == ["/", "/account/sign-in", "/dashboard", "/staff"]
    assert components["apps/client/src/app/app.component.ts#AppComponent"]["layout_of"] == ["/", "/account/sign-in", "/bookings", "/dashboard"]
    signs = [route for route in ui_map["routes"] if route["path"] == "/account/sign-in"]
    assert [route["apps"] for route in signs] == [["apps/client", "apps/tenant"]] and len(signs[0]["layouts"]) == 2


def test_redirects_and_selectors_stay_inside_an_application(tmp_path):
    ui_map = build_ui_map(write(tmp_path, WORKSPACE))
    landed = {route["source_file"].split("/")[1]: route["redirect_component_id"] for route in ui_map["routes"] if route["redirect"] == "dashboard"}
    assert landed == {"tenant": "libs/tenant/dashboard.component.ts#DashboardComponent", "client": "libs/client/dashboard.component.ts#DashboardComponent"}
    # <app-card> in the tenant's dashboard is the shared card: the closer copy is in no application.
    assert by_id(ui_map)["libs/tenant/dashboard.component.ts#DashboardComponent"]["uses"] == ["libs/shared/card.component.ts#CardComponent"]


def test_projects_come_from_nx_the_angular_cli_or_the_apps_folder(tmp_path):
    from projects.ui_source.ui_map import _read_json

    files = {"projects/shop/src/main.ts", "projects/admin/src/start.ts", "projects/kit/src/index.ts", "apps/one/src/main.tsx", "apps/two/src/index.tsx", "apps/three/lib.ts"}
    found = lambda name: [(item["name"], item["entry"]) for item in workspace_apps(tmp_path / name, files, _read_json)]   # noqa: E731
    write(tmp_path / "cli", {"angular.json": json.dumps({"projects": {
        "shop": {"projectType": "application", "root": "projects/shop", "sourceRoot": "projects/shop/src", "architect": {"build": {"options": {"browser": "projects/shop/src/main.ts"}}}},
        "admin": {"projectType": "application", "root": "projects/admin", "architect": {"build": {"options": {"main": "projects/admin/src/start.ts"}}}},
        "kit": {"projectType": "library", "root": "projects/kit"}}})})
    assert found("cli") == [("admin", "projects/admin/src/start.ts"), ("shop", "projects/shop/src/main.ts")]
    write(tmp_path / "bare", {"package.json": "{}"})
    assert found("bare") == [("one", "apps/one/src/main.tsx"), ("two", "apps/two/src/index.tsx")]
    files.add("src/main.ts")
    write(tmp_path / "rooted", {"angular.json": json.dumps({"projects": {
        "first": {"projectType": "application", "root": "", "sourceRoot": "src", "architect": {"build": {"options": {"main": "src/main.ts"}}}},
        "shop": {"projectType": "application", "root": "projects/shop", "sourceRoot": "projects/shop/src"}}})})
    assert [item["root"] for item in workspace_apps(tmp_path / "rooted", files, _read_json)] == ["projects/shop", "src"]
    write(tmp_path / "single", {"angular.json": json.dumps({"projects": {"shop": {"projectType": "application", "root": "projects/shop"}}})})
    assert found("single") == []                                  # one application: the whole map is its map


def test_a_project_with_one_application_keeps_its_map(tmp_path):
    single = {path: text for path, text in WORKSPACE.items() if not path.startswith(("apps/client", "apps/api"))}
    ui_map = build_ui_map(write(tmp_path, single))
    assert "workspace_apps" not in ui_map and all("apps" not in item for item in [*ui_map["components"], *ui_map["routes"]])


def test_one_applications_map_is_served_with_its_own_requests(tmp_path):
    # The client's API module holds a request that nothing in the client calls.
    root = write(tmp_path / "source", {**WORKSPACE, "libs/client/api.ts": "export const unusedReport = () => fetch('/client/report');\n",
                                       "libs/client/index.ts": "export * from './pages.module';\nexport * from './api';\n"})
    revision = {"revision_id": "rev_" + "a" * 32, "state": "ready", "source_archive_sha256": "b" * 64, "source_kind": "git"}
    (tmp_path / "cache").mkdir()
    graph = RecordingGraph()
    options = {"registry": FakeRegistry(revision), "source_resolver": lambda _context: SimpleNamespace(path=root, archive_sha256="b" * 64),
               "cache_dir": tmp_path / "cache", "graph": graph}
    whole = ui_map_for_revision("web", **options)
    assert whole["app"] == "" and [item["root"] for item in whole["apps"]] == ["", "apps/client", "apps/tenant"]
    assert {call["url"] for call in whole["http_calls"]} == {"/tenant/stats", "/client/stats", "/client/report"}      # contract checks keep reading every application

    tenant = ui_map_for_revision("web", app_root="apps/tenant", **options)
    assert (tenant["app"], tenant["app_root"]) == ("apps/tenant", "") and [item["root"] for item in tenant["apps"]] == ["", "apps/client", "apps/tenant"]
    assert sorted({route["path"] for route in tenant["routes"]}) == ["/", "/account/sign-in", "/dashboard", "/staff"]
    assert not any("client" in item["file"] or "/old/" in item["file"] for item in tenant["components"])
    assert [(call["id"], call["url"]) for call in tenant["http_calls"]] == [(0, "/tenant/stats")]
    assert by_id(tenant)["libs/tenant/dashboard.component.ts#DashboardComponent"]["http_calls"] == [0]
    client = ui_map_for_revision("web", app_root="apps/client", **options)
    assert any("1 request(s) in its code" in note for note in client["notes"]) and not any("in its code" in note for note in tenant["notes"])
    assert [call["url"] for call in client["http_calls"]] == ["/client/stats"]
    assert client["http_calls"][by_id(client)["libs/client/dashboard.component.ts#DashboardComponent"]["http_calls"][0]]["url"] == "/client/stats"
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1                                       # the views share one cached map
    with pytest.raises(ValueError):
        ui_map_for_revision("web", app_root="apps/api", **options)


def test_a_decided_member_opens_its_whole_workspace_and_the_chat_tool_reads_every_application(tmp_path, monkeypatch):
    """Specs: .archcore/linked-repositories/linked-repositories.spec.md"""
    from agent_tools.frontend import FRONTEND_TOOLS
    from agent_tools.types import ToolContext

    root = write(tmp_path / "source", WORKSPACE)
    monkeypatch.setattr("projects.stack.service.saved_stack", lambda *_args, **_options: {"applications": [
        {"root": f"apps/{name}", "requests_reader": "angular", "confidence": 0.9} for name in ("client", "tenant")]})
    revision = {"revision_id": "rev_1", "commit_sha": None, "state": "ready"}
    read = lambda project_id, revision_id=None, app_root=None, **_options: ui_map_for_revision(   # noqa: E731
        project_id, revision_id, app_root, registry=FakeRegistry(revision), graph=RecordingGraph(), cache_dir=tmp_path,
        source_resolver=lambda _context: SimpleNamespace(path=root, archive_sha256="d" * 64))
    ui_map = read("shop")
    assert ui_map["app"] == "" and [item["root"] for item in ui_map["apps"]] == ["", "apps/client", "apps/tenant"]

    monkeypatch.setattr("projects.frontend.service.ui_map_for_revision", read)
    look = lambda search: FRONTEND_TOOLS[0].handler({"search": search} if search else {}, ToolContext(workflow="chat", project_id="shop"))   # noqa: E731
    everything = look("")
    assert "== Application apps/client" in everything and "== Application apps/tenant" in everything
    only = look("/bookings")
    assert "apps/client" in only and "apps/tenant" not in only and "file: libs/client/only.component.ts" in only
    assert "GET /tenant/stats" in look("tenant/dashboard")
    assert look("CardComponent").count("file: libs/shared/card.component.ts") == 1           # shared, described once
    assert "Nothing in the 2 applications matches 'zzz'" in look("zzz")
