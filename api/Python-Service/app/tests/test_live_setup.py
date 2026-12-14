"""Automated Live screens setup (spec frontend-assist/live-screens-setup-patch)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from projects.frontend.live_setup import SetupNeedsBackend, find_backend, setup_changes


class Store:
    """Contract attachments: (source_id, project_id, role)."""

    def __init__(self, *rows):
        self.rows = [{"source_id": s, "project_id": p, "role": r} for s, p, r in rows]

    def list_attachments(self, *, project_id=None, source_id=None):
        return [row for row in self.rows if (project_id is None or row["project_id"] == project_id)
                and (source_id is None or row["source_id"] == source_id)]


def write(root: Path, files: dict[str, str]) -> Path:
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content)
    return root


def sources(tmp_path: Path, projects: dict[str, dict[str, str]]):
    """source_for(project_id) over folders written from ``projects``."""
    roots = {name: write(tmp_path / name, files) for name, files in projects.items()}

    def source_for(project_id: str):
        if project_id not in roots:
            raise LookupError(project_id)
        return {"revision_id": "rev_" + "a" * 32, "commit_sha": (project_id[0] * 40)[:40]}, roots[project_id]
    return source_for, roots


def applies(root: Path, diff: str) -> None:
    """The diff applies with ``git apply`` to the folder it was built from."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    patch = root.parent / f"{root.name}.patch"
    patch.write_text(diff)
    done = subprocess.run(["git", "apply", "--check", str(patch)], cwd=root, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


ANGULAR_MAIN = """import { platformBrowserDynamic } from '@angular/platform-browser-dynamic';
import { AppModule } from './app/app.module';

platformBrowserDynamic()
  .bootstrapModule(AppModule)
  .catch(err => console.error(err));
"""


def test_serving_backend(tmp_path):
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"), ("cs_2", "web", "consumer"))
    assert find_backend("web", store=store) == ("api", "contracts")
    assert find_backend("web", "other-api", store=store) == ("other-api", "named")
    with pytest.raises(ValueError):
        find_backend("web", "x'; rm", store=store)
    two = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"), ("cs_2", "web", "consumer"), ("cs_2", "api2", "provider"))
    with pytest.raises(SetupNeedsBackend) as raised:
        find_backend("web", store=two)
    assert raised.value.candidates == ["api", "api2"]
    with pytest.raises(SetupNeedsBackend) as raised:
        find_backend("web", store=Store(("cs_1", "web", "consumer")))
    assert raised.value.candidates == []

    # Each project's changes name the revision and commit they were built against.
    source_for, _roots = sources(tmp_path, {
        "web": {"package.json": json.dumps({"dependencies": {"@angular/core": "15.0.4"}}), "src/main.ts": ANGULAR_MAIN,
                "src/index.html": "<html>\n  <head>\n  </head>\n</html>\n", "src/app/app.module.ts": ""},
        "node-api": {"package.json": "{}", "server.js": "listen(8000);\n"},
    })
    result = setup_changes("web", "node-api", store=store, source_for=source_for)
    frontend = result["projects"][0]
    assert (frontend["role"], frontend["project_id"], frontend["commit_sha"]) == ("frontend", "web", "w" * 40)
    # A back end that is not PHP: the front end only, and why.
    assert [project["role"] for project in result["projects"]] == ["frontend"]
    assert any("PHP" in note for note in result["notes"])
    assert result["backend"] == {"project_id": "node-api", "how_found": "named", "kind": None}


STANDALONE_MAIN = """import { bootstrapApplication } from '@angular/platform-browser';
import { AppComponent } from './app/app.component';
import { appConfig } from './app/app.config';

bootstrapApplication(AppComponent, appConfig).catch((err) => console.error(err));
"""
PAGE = '<!DOCTYPE html>\n<html lang="en">\n  <head>\n    <base href="/tenant/" />\n  </head>\n  <body><app-root></app-root></body>\n</html>\n'


def project_json(name: str, options: dict | None) -> str:
    serve = {"executor": "@angular-devkit/build-angular:dev-server", **({"options": options} if options is not None else {}),
             "defaultConfiguration": "development"}
    return json.dumps({"name": name, "targets": {"serve": serve}}, indent=2) + "\n"


def changed_lines(diff: str, path: str) -> tuple[list[str], list[str]]:
    section = diff.split(f"diff --git a/{path} b/{path}\n", 1)[1].split("diff --git ", 1)[0]
    lines = section.splitlines()
    return ([line for line in lines if line.startswith("+") and not line.startswith("+++")],
            [line for line in lines if line.startswith("-") and not line.startswith("---")])


def test_frontend_changes(tmp_path):
    """Clauses 4-6 and 10, F1: an Nx workspace of Angular apps gets a screen-names file, one boot hook, the snippet tag
    and a /_indexer proxy per app; an app already set up is left alone; a missing page file becomes a manual step."""
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"))
    source_for, roots = sources(tmp_path, {
        "web": {
            "package.json": json.dumps({"dependencies": {"@angular/core": "15.0.4"}}),
            "nx.json": "{}",
            "apps/tenant/project.json": project_json("tenant", {"proxyConfig": "apps/tenant/proxy.conf.json"}),
            "apps/tenant/proxy.conf.json": "{}\n",
            "apps/tenant/src/main.ts": ANGULAR_MAIN, "apps/tenant/src/index.html": PAGE,
            "apps/tenant/src/app/app.module.ts": "",
            "apps/landlord/project.json": project_json("landlord", None),
            "apps/landlord/src/main.ts": STANDALONE_MAIN, "apps/landlord/src/index.html": PAGE,
            "apps/landlord/src/app/app.config.ts": "",
            "apps/done/project.json": project_json("done", {"proxyConfig": "apps/done/proxy.conf.json"}),
            "apps/done/proxy.conf.json": '{\n  "/_indexer": { "target": "http://localhost:8000" }\n}\n',
            "apps/done/src/main.ts": ANGULAR_MAIN.replace(".bootstrapModule(AppModule)", ".bootstrapModule(AppModule).then((ref) => "
                                                         "import('./app/indexr-screens').then((screens) => screens.nameScreens(ref.injector)))"),
            "apps/done/src/index.html": PAGE.replace("  </head>", '    <script src="/_indexer/browser/script" defer></script>\n  </head>'),
            "apps/done/src/app/indexr-screens.ts": "// set up\n",
            "apps/nohtml/project.json": project_json("nohtml", {}),
            "apps/nohtml/src/main.ts": ANGULAR_MAIN, "apps/nohtml/src/app/app.module.ts": "",
            "apps/tenant-e2e/project.json": project_json("tenant-e2e", {}),
        },
        "api": {"composer.json": json.dumps({"require": {"laravel/framework": "^10.0"}})},
    })
    result = setup_changes("web", store=store, source_for=source_for)
    frontend = result["projects"][0]
    assert frontend["framework"] == "angular"
    files = frontend["files"]
    assert {f for f in files if f.startswith("apps/tenant/")} == {
        "apps/tenant/src/app/indexr-screens.ts", "apps/tenant/src/main.ts", "apps/tenant/src/index.html", "apps/tenant/proxy.conf.json"}
    assert {f for f in files if f.startswith("apps/landlord/")} == {
        "apps/landlord/src/app/indexr-screens.ts", "apps/landlord/src/main.ts", "apps/landlord/src/index.html",
        "apps/landlord/proxy.conf.json", "apps/landlord/project.json"}
    assert not any(f.startswith(("apps/done/", "apps/tenant-e2e/")) for f in files)         # already set up; no app
    assert any("apps/nohtml/src/index.html" in step for step in result["manual"])

    diff = frontend["diff"]
    added, removed = changed_lines(diff, "apps/tenant/src/main.ts")
    assert len(added) == 1 and len(removed) == 1 and "indexr-screens" in added[0] and "bootstrapModule(AppModule)" in added[0]
    added, _removed = changed_lines(diff, "apps/landlord/src/main.ts")
    assert "bootstrapApplication(AppComponent, appConfig).then(" in added[0]
    screens, _ = changed_lines(diff, "apps/tenant/src/app/indexr-screens.ts")
    code = "\n".join(screens)
    assert "NavigationEnd" in code and "routeConfig?.path" in code and "setRoute" in code
    assert "location" not in code and ".url" not in code                                    # route templates, never URLs

    applies(roots["web"], diff)
    subprocess.run(["git", "apply", str(roots["web"].parent / "web.patch")], cwd=roots["web"], check=True)
    page = (roots["web"] / "apps/tenant/src/index.html").read_text()
    assert page.index('<script src="/_indexer/browser/script" defer></script>') < page.index("</head>")
    assert json.loads((roots["web"] / "apps/tenant/proxy.conf.json").read_text())["/_indexer"]["target"].startswith("http://")
    landlord = json.loads((roots["web"] / "apps/landlord/project.json").read_text())
    assert landlord["targets"]["serve"]["options"]["proxyConfig"] == "apps/landlord/proxy.conf.json"
    assert "/_indexer" in json.loads((roots["web"] / "apps/landlord/proxy.conf.json").read_text())

    # Built again from the patched source: nothing left to change.
    again = setup_changes("web", store=store, source_for=source_for)
    assert again["projects"][0]["files"] == []


SYMFONY_INDEX = """<?php

use App\\Kernel;

if (isset($_SERVER['HTTP_X_SWITCH_USER']) && empty($_COOKIE['jwt'])) {
    http_response_code(401);
    exit;
}

require_once dirname(__DIR__).'/vendor/autoload_runtime.php';

return function (array $context) {
    return new Kernel($context['APP_ENV'], (bool) $context['APP_DEBUG']);
};
"""
ANGULAR_APP = {"package.json": json.dumps({"dependencies": {"@angular/core": "15.0.4"}}), "src/main.ts": ANGULAR_MAIN,
               "src/index.html": PAGE, "src/app/app.module.ts": ""}


def test_backend_changes(tmp_path):
    """Clauses 7-9: the package, the framework's hook and the browser settings in the env example file; never .env."""
    composer = lambda framework: json.dumps({"require": {"php": ">=8.2", framework: "^10.0"}}, indent=4) + "\n"  # noqa: E731
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"))

    # Symfony with the runtime component, a committed .env, a .env.template, and sign-in by a "jwt" cookie.
    source_for, roots = sources(tmp_path / "symfony", {
        "web": ANGULAR_APP,
        "api": {"composer.json": composer("symfony/framework-bundle"), "public/index.php": SYMFONY_INDEX,
                "config/bundles.php": "<?php\nreturn [];\n", ".env": "APP_ENV=dev\n", ".env.template": "APP_ENV=\n"},
    })
    result = setup_changes("web", store=store, source_for=source_for)
    backend = result["projects"][1]
    assert (backend["role"], backend["framework"]) == ("backend", "symfony")
    assert backend["files"] == [".env.template", "composer.json", "config/indexr_browser.php", "public/index.php"]
    diff = backend["diff"]
    added, removed = changed_lines(diff, "public/index.php")
    assert len(added) == 1 and not removed and "config/indexr_browser.php" in added[0]
    added, _ = changed_lines(diff, "composer.json")
    assert '"aminmh/developer-assistant-otel-core": "^0.1.4"' in added[0]
    hook = "\n".join(changed_lines(diff, "config/indexr_browser.php")[0])
    assert "BrowserEndpoint::fromEnvironment()" in hook and "bootEnv" in hook and "/_indexer/" in hook
    template = "\n".join(changed_lines(diff, ".env.template")[0])
    for line in ("INDEXER_OTEL_BROWSER=true", "INDEXER_OTEL_BROWSER_PROJECT_ID=web", "INDEXER_OTEL_BROWSER_SAMPLE_RATE=0.1",
                 "INDEXER_OTEL_BROWSER_SESSION_COOKIE=jwt"):
        assert line in template
    assert result["env"]["file"] == ".env.local" and "INDEXER_OTEL_BROWSER_SAMPLE_RATE=1" in result["env"]["lines"]
    # Clause 19: the dev trust setting goes to the local env file only, never to the committed example file.
    assert "INDEXER_OTEL_BROWSER_DEV_TRUST=true" in result["env"]["lines"] and "DEV_TRUST" not in template
    assert not any("DEV_TRUST" in line for project in result["projects"] for line in project["diff"].splitlines())
    assert any("DEV_TRUST" in note and "ignored in production" in note for note in result["notes"])
    # The snippet tags its views with the front end only when it knows the revision too.
    revision_line = "INDEXER_OTEL_BROWSER_REVISION_ID=rev_" + "a" * 32
    assert revision_line in result["env"]["lines"] and revision_line in template
    assert "composer update aminmh/developer-assistant-otel-core" in result["commands"]
    applies(roots["api"], diff)
    subprocess.run(["git", "apply", str(roots["api"].parent / "api.patch")], cwd=roots["api"], check=True)
    index = (roots["api"] / "public/index.php").read_text()
    assert index.index("indexr_browser.php") < index.index("autoload_runtime.php")
    assert (roots["api"] / ".env").read_text() == "APP_ENV=dev\n"                             # never .env
    assert setup_changes("web", store=store, source_for=source_for)["projects"][1]["files"] == []

    # Laravel: the adapter registers the relay itself; the package and the .env.example lines are enough.
    source_for, roots = sources(tmp_path / "laravel", {
        "web": ANGULAR_APP,
        "api": {"composer.json": composer("laravel/framework"), "public/index.php": "<?php\nrequire __DIR__.'/../vendor/autoload.php';\n",
                ".env.example": "APP_NAME=Laravel\n", ".env": "APP_KEY=secret\n"},
    })
    result = setup_changes("web", store=store, source_for=source_for)
    backend = result["projects"][1]
    assert backend["files"] == [".env.example", "composer.json"]
    assert '"aminmh/developer-assistant-otel-laravel": "^0.1.4"' in backend["diff"]
    assert "INDEXER_OTEL_BROWSER_SESSION_COOKIE" not in backend["diff"]                     # Laravel's session cookie
    assert result["env"]["file"] == ".env"
    assert "php artisan config:clear" in result["commands"]
    applies(roots["api"], backend["diff"])

    # A package already required stays as it is.
    source_for, _roots = sources(tmp_path / "present", {
        "web": ANGULAR_APP,
        "api": {"composer.json": json.dumps({"require": {"laravel/framework": "^10.0",
                                                         "aminmh/developer-assistant-otel-laravel": "^0.1"}})},
    })
    assert "composer.json" not in setup_changes("web", store=store, source_for=source_for)["projects"][1]["files"]


VUE_ROUTER = """import { createRouter, createWebHistory } from 'vue-router';
import HomeView from '../views/HomeView.vue';

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [{ path: '/', component: HomeView }, { path: '/orders/:id', component: () => import('../views/Order.vue') }],
});

export default router;
"""
VITE_PAGE = '<!DOCTYPE html>\n<html lang="en">\n  <head>\n    <meta charset="UTF-8" />\n  </head>\n  <body><div id="app"></div></body>\n</html>\n'


def frontend_only(tmp_path, files: dict[str, str]):
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"))
    source_for, roots = sources(tmp_path, {"web": files, "api": {"package.json": "{}"}})
    return setup_changes("web", store=store, source_for=source_for), roots["web"], store, source_for


def test_vue_changes(tmp_path):
    """Vue Router: a screen-names file beside the router, one hook line after createRouter, the tag in index.html."""
    result, root, store, source_for = frontend_only(tmp_path, {
        "package.json": json.dumps({"dependencies": {"vue": "^3.4.0", "vue-router": "^4.3.0"}}),
        "index.html": VITE_PAGE, "src/router/index.ts": VUE_ROUTER, "src/main.ts": "createApp(App).use(router).mount('#app');\n",
    })
    frontend = result["projects"][0]
    assert frontend["framework"] == "vue"
    assert {"src/router/indexr-screens.ts", "src/router/index.ts", "index.html"} <= set(frontend["files"])
    added, removed = changed_lines(frontend["diff"], "src/router/index.ts")
    assert len(added) == 1 and not removed and "import('./indexr-screens')" in added[0] and "nameScreens(router)" in added[0]
    code = "\n".join(changed_lines(frontend["diff"], "src/router/indexr-screens.ts")[0])
    assert "afterEach" in code and "to.matched.at(-1)?.path" in code and "fullPath" not in code
    applies(root, frontend["diff"])
    subprocess.run(["git", "apply", str(root.parent / "web.patch")], cwd=root, check=True)
    router = (root / "src/router/index.ts").read_text()
    assert router.index("nameScreens(router)") < router.index("export default router")
    assert '<script src="/_indexer/browser/script" defer></script>' in (root / "index.html").read_text()
    assert setup_changes("web", store=store, source_for=source_for)["projects"][0]["files"] == []

    # A JavaScript router gets a JavaScript screen-names file.
    js, _root, _store, _source = frontend_only(tmp_path / "js", {
        "package.json": json.dumps({"dependencies": {"vue": "^3.4.0", "vue-router": "^4.3.0"}}),
        "index.html": VITE_PAGE, "src/router.js": VUE_ROUTER,
    })
    assert "src/indexr-screens.js" in js["projects"][0]["files"]
    assert ": Router" not in js["projects"][0]["diff"]


REACT_MAIN = """import React from 'react';
import ReactDOM from 'react-dom/client';
import { createBrowserRouter, RouterProvider } from 'react-router-dom';
import { Orders } from './Orders';

const router = createBrowserRouter([
  { path: '/', element: <Orders />, children: [{ path: 'orders/:id', element: <Orders /> }] },
]);

ReactDOM.createRoot(document.getElementById('root')!).render(<RouterProvider router={router} />);
"""


def test_react_changes(tmp_path):
    """React Router: a screen-names file and one hook line after createBrowserRouter; F1: <BrowserRouter> is manual."""
    result, root, store, source_for = frontend_only(tmp_path, {
        "package.json": json.dumps({"dependencies": {"react": "^18.2.0", "react-router-dom": "^6.22.0"}}),
        "index.html": VITE_PAGE, "src/main.tsx": REACT_MAIN,
    })
    frontend = result["projects"][0]
    assert frontend["framework"] == "react"
    assert {"src/indexr-screens.ts", "src/main.tsx", "index.html"} <= set(frontend["files"])
    added, removed = changed_lines(frontend["diff"], "src/main.tsx")
    assert len(added) == 1 and not removed and "nameScreens(router)" in added[0]
    code = "\n".join(changed_lines(frontend["diff"], "src/indexr-screens.ts")[0])
    assert "router.subscribe" in code and "match.route.path" in code and "pathname" not in code
    applies(root, frontend["diff"])
    subprocess.run(["git", "apply", str(root.parent / "web.patch")], cwd=root, check=True)
    main = (root / "src/main.tsx").read_text()
    assert main.index("nameScreens(router)") < main.index("ReactDOM.createRoot")
    assert setup_changes("web", store=store, source_for=source_for)["projects"][0]["files"] == []

    # <BrowserRouter> keeps routes inside components: no router to hook, so a manual step names it.
    legacy, _root, _store, _source = frontend_only(tmp_path / "legacy", {
        "package.json": json.dumps({"dependencies": {"react": "^18.2.0", "react-router-dom": "^6.22.0"}}),
        "index.html": VITE_PAGE,
        "src/main.tsx": "root.render(<BrowserRouter><Routes><Route path='/' element={<A />} /></Routes></BrowserRouter>);\n",
    })
    assert any("createBrowserRouter" in step for step in legacy["manual"])
    assert "index.html" in legacy["projects"][0]["files"]                               # the snippet still goes in


SVELTE_APP_HTML = '<!doctype html>\n<html lang="en">\n\t<head>\n\t\t%sveltekit.head%\n\t</head>\n\t<body>%sveltekit.body%</body>\n</html>\n'


def test_svelte_changes(tmp_path):
    """SvelteKit: $lib/indexr-screens.ts, one line in the root layout's script (or a new root layout), the app.html tag."""
    kit = {"@sveltejs/kit": "^2.5.0", "svelte": "^4.2.0"}
    result, root, store, source_for = frontend_only(tmp_path, {
        "package.json": json.dumps({"devDependencies": kit}), "src/app.html": SVELTE_APP_HTML,
        "src/routes/+layout.svelte": '<script lang="ts">\n  import "../app.css";\n</script>\n\n<slot />\n',
    })
    frontend = result["projects"][0]
    assert frontend["framework"] == "svelte"
    assert set(frontend["files"]) == {"src/lib/indexr-screens.ts", "src/routes/+layout.svelte", "src/app.html"}
    added, removed = changed_lines(frontend["diff"], "src/routes/+layout.svelte")
    assert len(added) == 1 and not removed and "nameScreens()" in added[0] and "$lib/indexr-screens" in added[0]
    code = "\n".join(changed_lines(frontend["diff"], "src/lib/indexr-screens.ts")[0])
    assert "afterNavigate" in code and "to?.route.id" in code and "url" not in code
    applies(root, frontend["diff"])
    subprocess.run(["git", "apply", str(root.parent / "web.patch")], cwd=root, check=True)
    layout = (root / "src/routes/+layout.svelte").read_text()
    assert layout.index("<script") < layout.index("nameScreens()") < layout.index("</script>")
    assert "/_indexer/browser/script" in (root / "src/app.html").read_text()
    assert setup_changes("web", store=store, source_for=source_for)["projects"][0]["files"] == []

    # No root layout: a new one renders its children (Svelte 5) and names the screens.
    fresh, _root, _store, _source = frontend_only(tmp_path / "fresh", {
        "package.json": json.dumps({"devDependencies": {**kit, "svelte": "^5.0.0"}}), "src/app.html": SVELTE_APP_HTML,
    })
    layout = "\n".join(line[1:] for line in changed_lines(fresh["projects"][0]["diff"], "src/routes/+layout.svelte")[0])
    assert "nameScreens()" in layout and "{@render children()}" in layout


def test_vite_proxy(tmp_path):
    """Clause 6 for Vite: /_indexer goes to the back end, whatever the config already holds."""
    vue = {"package.json": json.dumps({"dependencies": {"vue": "^3.4.0", "vue-router": "^4.3.0"}}),
           "index.html": VITE_PAGE, "src/router/index.ts": VUE_ROUTER}
    configs = {
        "bare": "import { defineConfig } from 'vite';\nimport vue from '@vitejs/plugin-vue';\n\nexport default defineConfig({\n  plugins: [vue()],\n});\n",
        "server": "export default defineConfig({\n  plugins: [vue()],\n  server: {\n    port: 3000,\n  },\n});\n",
        "proxied": "export default defineConfig({\n  server: {\n    proxy: {\n      '/api': 'http://localhost:8000',\n    },\n  },\n});\n",
    }
    for name, config in configs.items():
        result, root, store, source_for = frontend_only(tmp_path / name, {**vue, "vite.config.ts": config})
        diff = result["projects"][0]["diff"]
        added = "\n".join(changed_lines(diff, "vite.config.ts")[0])
        if name == "proxied":    # clause 1: the app's own API target is reused, and no address is assumed
            assert "'/_indexer': { target: 'http://localhost:8000', changeOrigin: true, secure: false }" in added
            assert not any("is assumed" in step for step in result["manual"])
        else:
            assert "'/_indexer': 'http://localhost:8000'" in added, name
        applies(root, diff)
        subprocess.run(["git", "apply", str(root.parent / "web.patch")], cwd=root, check=True)
        text = (root / "vite.config.ts").read_text()
        assert text.count("server") == 1 and text.count("proxy") == 1, name                 # merged, never doubled
        assert text.count("{") == text.count("}"), name
        if name == "proxied":
            assert text.index("'/_indexer'") < text.index("'/api'")
        if name != "proxied":                                                                    # an assumed address needs a check
            assert any("/_indexer" in step and "vite.config.ts" in step for step in result["manual"]), name
        assert "vite.config.ts" not in setup_changes("web", store=store, source_for=source_for)["projects"][0]["files"]

    # No Vite config: the dev server is unknown, so routing /_indexer is a manual step.
    result, _root, _store, _source = frontend_only(tmp_path / "none", vue)
    assert any("/_indexer" in step and "dev server" in step for step in result["manual"])


def test_the_proxy_reuses_the_apps_own_api_target(tmp_path):
    """Clause 1: /_indexer gets the options of the existing /api entry (a tenant host behind a gateway), and no
    address is assumed; a file with no /api entry keeps the default and says so."""
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"))
    tenant = ('{\n  "/api": {\n    "target": "https://shop.example.localhost",\n    "secure": false,\n'
              '    "changeOrigin": true,\n    "pathRewrite": {"^/api": ""}\n  }\n}\n')
    source_for, roots = sources(tmp_path, {
        "web": {
            "package.json": json.dumps({"dependencies": {"@angular/core": "15.0.4"}}), "nx.json": "{}",
            "apps/client/project.json": project_json("client", {"proxyConfig": "apps/client/proxy.conf.json"}),
            "apps/client/proxy.conf.json": tenant,
            "apps/client/src/main.ts": ANGULAR_MAIN, "apps/client/src/index.html": PAGE, "apps/client/src/app/app.module.ts": "",
            "apps/auth/project.json": project_json("auth", {"proxyConfig": "apps/auth/proxy.conf.json"}),
            "apps/auth/proxy.conf.json": "{}\n",
            "apps/auth/src/main.ts": ANGULAR_MAIN, "apps/auth/src/index.html": PAGE, "apps/auth/src/app/app.module.ts": "",
        },
        "api": {"composer.json": "{}\n"},
    })
    result = setup_changes("web", store=store, source_for=source_for)
    diff = result["projects"][0]["diff"]
    applies(roots["web"], diff)
    subprocess.run(["git", "apply", str(roots["web"].parent / "web.patch")], cwd=roots["web"], check=True)
    client = json.loads((roots["web"] / "apps/client/proxy.conf.json").read_text())["/_indexer"]
    assert client == {"target": "https://shop.example.localhost", "secure": False, "changeOrigin": True}
    auth = json.loads((roots["web"] / "apps/auth/proxy.conf.json").read_text())["/_indexer"]
    assert auth["target"] == "http://localhost:8000"
    assumed = [step for step in result["manual"] if "is assumed" in step]
    assert len(assumed) == 1 and "apps/auth/proxy.conf.json" in assumed[0] and "apps/client/proxy.conf.json" not in assumed[0]


COMPOSE_PATH_ONLY = '''services:
    php:
        labels:
            - "traefik.enable=true"
            - "traefik.http.routers.php.rule=PathPrefix(`/api`)"
            - "traefik.http.routers.php.tls.domains[0].main=example.localhost"
'''
COMPOSE_HOST = '''services:
    app:
        labels:
            - "traefik.http.routers.app.rule=Host(`shop.example.localhost`) && PathPrefix(`/api`)"
            - "traefik.http.routers.app.tls=true"
'''


def test_the_gateway_routes_the_relay_like_the_api(tmp_path):
    """Clauses 3-4: a Traefik rule that routes /api gains /_indexer (the wrapped form is valid with any other terms), a
    concrete Host becomes the front end's proxy default, nginx and Caddy get a manual step naming the file, and
    an already-routed rule is left alone."""
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"))
    web = {"package.json": json.dumps({"dependencies": {"@angular/core": "15.0.4"}}), "nx.json": "{}",
           "apps/tenant/project.json": project_json("tenant", {"proxyConfig": "apps/tenant/proxy.conf.json"}),
           "apps/tenant/proxy.conf.json": "{}\n", "apps/tenant/src/main.ts": ANGULAR_MAIN,
           "apps/tenant/src/index.html": PAGE, "apps/tenant/src/app/app.module.ts": ""}
    api = {"composer.json": "{}\n", "docker-compose.yml": COMPOSE_HOST, "docker-compose.override.yml": COMPOSE_PATH_ONLY,
           "nginx-prod.conf": "server {\n  location /api { proxy_pass http://php; }\n}\n", "Caddyfile": "example.test {\n  handle /api/* { reverse_proxy php }\n}\n"}
    source_for, roots = sources(tmp_path, {"web": web, "api": api})
    result = setup_changes("web", store=store, source_for=source_for)
    backend = result["projects"][1]
    assert set(backend["files"]) >= {"docker-compose.yml", "docker-compose.override.yml"}
    applies(roots["api"], backend["diff"])
    subprocess.run(["git", "apply", str(roots["api"].parent / "api.patch")], cwd=roots["api"], check=True)
    host = (roots["api"] / "docker-compose.yml").read_text()
    assert "Host(`shop.example.localhost`) && (PathPrefix(`/api`) || PathPrefix(`/_indexer`))" in host
    only = (roots["api"] / "docker-compose.override.yml").read_text()
    assert "rule=(PathPrefix(`/api`) || PathPrefix(`/_indexer`))" in only
    # The Host and its TLS label give the dev-server proxy its default, so no address is assumed.
    front = result["projects"][0]["diff"]
    assert "https://shop.example.localhost" in front and "changeOrigin" in front
    assert not any("is assumed" in step for step in result["manual"])
    assert any("nginx-prod.conf" in step and "/_indexer" in step for step in result["manual"])
    assert any("Caddyfile" in step and "/_indexer" in step for step in result["manual"])
    assert result["routing"]["target"] == "https://shop.example.localhost"
    # A second run finds the rules already routed and changes nothing in the compose files.
    again = setup_changes("web", store=store, source_for=source_for)
    assert not {"docker-compose.yml", "docker-compose.override.yml"} & set(again["projects"][1]["files"])


def test_the_cookie_rule_is_always_explained(tmp_path):
    """Clause 16: the relay drops views without the session cookie, and the builder says so (naming the cookie when known)."""
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"))
    web = {"package.json": json.dumps({"dependencies": {"vue": "3.4.0"}}), "index.html": PAGE, "src/main.ts": "createApp(App).mount('#app')\n"}
    source_for, _ = sources(tmp_path, {"web": web, "api": {"composer.json": "{}\n"}})
    result = setup_changes("web", store=store, source_for=source_for)
    assert any("drops views from visitors without the session cookie" in note and "dev proxy forwards that cookie" in note for note in result["notes"])


NEXT_LAYOUT = """import type { ReactNode } from 'react';

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="app">{children}</body>
    </html>
  );
}
"""


def _plan(tmp_path, web):
    store = Store(("cs_1", "web", "consumer"), ("cs_1", "api", "provider"))
    source_for, roots = sources(tmp_path, {"web": web, "api": {"composer.json": "{}\n"}})
    return setup_changes("web", store=store, source_for=source_for), roots


def test_next_nuxt_and_plain_html_front_ends(tmp_path):
    """Clause 9: Next (before React, which it depends on), Nuxt (before Vue) and plain HTML get the snippet and a
    setRoute call per navigation; the dev-server route is a manual step when it cannot be edited safely."""
    result, _ = _plan(tmp_path / "next", {"package.json": json.dumps({"dependencies": {"next": "14.2.0", "react": "18.3.0"}}),
                                          "src/app/layout.tsx": NEXT_LAYOUT, "next.config.mjs": "export default {};\n"})
    front = result["projects"][0]
    assert front["framework"] == "next"
    assert set(front["files"]) == {"src/app/layout.tsx", "src/app/indexr-screens.tsx"}
    diff = front["diff"]
    assert '<script src="/_indexer/browser/script" defer />' in diff and "<IndexrScreens />" in diff
    assert "import { IndexrScreens } from './indexr-screens';" in diff and "setRoute" in diff and "useParams" in diff
    assert any("next.config.mjs" in step and "rewrites" in step and "/_indexer/:path*" in step for step in result["manual"])

    result, _ = _plan(tmp_path / "pages", {"package.json": json.dumps({"dependencies": {"next": "14.2.0", "react": "18.3.0"}}),
                                           "pages/_app.tsx": "export default function App() { return null; }\n"})
    assert any("pages/_app.tsx" in step and "router.route" in step for step in result["manual"])

    result, _ = _plan(tmp_path / "nuxt", {"package.json": json.dumps({"dependencies": {"nuxt": "3.12.0", "vue": "3.4.0"}}),
                                          "nuxt.config.ts": "export default defineNuxtConfig({\n  devtools: { enabled: true },\n})\n"})
    front = result["projects"][0]
    assert front["framework"] == "nuxt" and set(front["files"]) == {"nuxt.config.ts", "plugins/indexr-screens.client.ts"}
    assert "/_indexer/browser/script" in front["diff"] and "routeRules" in front["diff"] and "afterEach" in front["diff"]
    assert any("is assumed" in step for step in result["manual"])

    result, _ = _plan(tmp_path / "html", {"index.html": PAGE})
    front = result["projects"][0]
    assert front["framework"] == "html" and front["files"] == ["index.html"] and "/_indexer/browser/script" in front["diff"]
    assert any("setRoute" in step for step in result["manual"])
