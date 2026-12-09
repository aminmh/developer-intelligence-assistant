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
