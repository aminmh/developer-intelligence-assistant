"""Front-end release facts between a deployed commit and a candidate (spec frontend-release-checks)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_language_pack")

from projects.ui_source.ui_map import build_ui_map


def write(root: Path, files: dict[str, str]) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


ROUTES = """
import {{ Routes }} from '@angular/router';
import {{ OrdersComponent }} from './orders.component';
import {{ AdminComponent }} from './admin.component';
import {{ {guard} }} from './guards';
export const routes: Routes = [
  {{ path: 'orders', component: OrdersComponent, canActivate: [{guard}] }},
  {extra}
];
"""


def app(root: Path, *, guard: str, extra: str, env: str, toPromise: bool) -> Path:
    return write(root, {
        "package.json": json.dumps({"name": "web", "dependencies": {"@angular/core": "^17.0.0"}}),
        "src/app/app.routes.ts": ROUTES.format(guard=guard, extra=extra),
        "src/app/guards.ts": "export const AuthGuard = () => true;\nexport const AdminGuard = () => true;\n",
        "src/app/orders.component.ts": "import { Component } from '@angular/core';\n"
                                       "@Component({ selector: 'app-orders', template: '' })\nexport class OrdersComponent {\n"
                                       f"  url = {env};\n  load() {{ {'return this.x.toPromise();' if toPromise else ''} }}\n}}\n",
        "src/app/admin.component.ts": "import { Component } from '@angular/core';\n"
                                      "@Component({ selector: 'app-admin', template: '' })\nexport class AdminComponent {}\n",
    })


def test_release_facts(tmp_path):
    from projects.ui_source.frontend_checks import run_on_directory
    from projects.ui_source.frontend_reports import parse_report
    from regression.frontend_release import frontend_release_facts

    base_root = app(tmp_path / "base", guard="AuthGuard", extra="{ path: 'admin', component: AdminComponent },",
                    env="import.meta.env.VITE_API_URL", toPromise=False)
    head_root = app(tmp_path / "head", guard="AdminGuard", extra="", env="process.env.API_URL + import.meta.env.VITE_API_URL",
                    toPromise=True)
    base_map, head_map = build_ui_map(base_root), build_ui_map(head_root)
    assert [v["name"] for v in head_map["env_vars"]] == ["API_URL", "VITE_API_URL"]
    assert next(r for r in head_map["routes"] if r["path"] == "/orders")["guards"] == ["AdminGuard"]

    def reports(audit, assets):
        found = {}
        if audit is not None:
            found["npm-audit"] = {"uploaded_at": "t", "rows": parse_report("npm-audit", {"vulnerabilities": audit})}
        if assets is not None:
            found["bundle"] = {"uploaded_at": "t", "rows": parse_report("bundle", {"assets": assets})}
        return found

    old = {"minimist": {"severity": "moderate", "range": "<1.2.6", "via": ["mkdirp"]}}
    new = {**old, "lodash": {"severity": "high", "range": "<4.17.21", "via": [{"title": "Prototype Pollution"}]}}
    facts = frontend_release_facts(base_map, head_map, reports(old, [{"name": "main.1a2b3c4d.js", "size": 700_000}]),
                                   reports(new, [{"name": "main.9f8e7d6c.js", "size": 840_000}]),
                                   run_on_directory(base_root), run_on_directory(head_root))
    assert facts["available"] and facts["not_measured"] == []
    assert facts["bundle"]["change"] == 140_000 and facts["bundle"]["change_percent"] == 20.0
    assert facts["env_vars"] == {"added": ["API_URL"], "removed": []}
    assert facts["routes"]["removed"] == ["/admin"] and facts["routes"]["added"] == []
    assert facts["routes"]["guards_changed"] == [{"path": "/orders", "base": ["AuthGuard"], "head": ["AdminGuard"]}]
    assert [(v["package"], v["severity"]) for v in facts["vulnerabilities"]["new"]] == [("lodash", "high")]
    assert [(d["rule"], d["file"]) for d in facts["deprecated"]["new"]] == [
        ("deprecated/rxjs-to-promise", "src/app/orders.component.ts")]

    # Without reports the facts say what was not measured, never "no change".
    unmeasured = frontend_release_facts(base_map, head_map, {}, reports(new, None), None, None)
    assert unmeasured["not_measured"] == ["bundle: base", "bundle: candidate", "npm-audit: base", "deprecated: base",
                                          "deprecated: candidate"]
    assert unmeasured["bundle"] == {"measured": False} and unmeasured["vulnerabilities"] == {"measured": False}


def test_regression_report_has_frontend(tmp_path):
    from regression import service
    from regression.store import RegressionStore

    rows = {"rev_a": {"state": "ready", "revision_id": "rev_a", "commit_sha": "a" * 40},
            "rev_b": {"state": "ready", "revision_id": "rev_b", "commit_sha": "b" * 40}}

    class Registry:
        def get_by_revision_id(self, _project, revision_id):
            return dict(rows[revision_id]) if revision_id in rows else None

    class Revision:
        definitions: dict = {}

        @staticmethod
        def archive_loader():
            return b""

    impact = {"revision_id": "rev_b", "base_revision_id": "rev_a", "coverage": "complete", "coverage_reasons": [],
              "truncated": False, "limit_reached": None, "unresolved": [], "runtime": {"observed": False},
              "changed": [], "impacted": [], "routes": [], "tests": []}

    def run(frontend):
        store = RegressionStore(tmp_path / f"r{len(list(tmp_path.iterdir()))}.sqlite")
        check = store.create("web", "rev_a", "rev_b", created_by="u1")
        return service.run_static("web", check["check_id"], store=store, registry=Registry(), impact=lambda *_: impact,
                                  contracts=None, revisions=lambda *_: Revision(), reviewer=lambda *_: {"reviewed": 0},
                                  evidence=lambda *_: ({}, {}), upgrades=lambda *_: [],
                                  drafted=lambda *_a, **_k: {"state": "skipped", "reason": "not under test"},
                                  structure=lambda *_a, **_k: {"state": "done", "boundary_findings": [], "rules": [],
                                                               "module_edges": {"added": [], "removed": [], "counts": {}}},
                                  frontend=frontend)

    seen = []
    facts = {"available": True, "env_vars": {"added": ["API_URL"], "removed": []}, "not_measured": []}
    done = run(lambda project, base, candidate: seen.append((project, base["commit_sha"], candidate["commit_sha"])) or facts)
    assert done["state"] == "done" and done["report"]["frontend"] == facts
    assert seen == [("web", "a" * 40, "b" * 40)]

    def broken(*_):
        raise RuntimeError("tree-sitter crashed")
    survived = run(broken)
    assert survived["state"] == "done"
    assert survived["report"]["frontend"] == {"available": False, "reason": "The front-end facts could not be computed."}

    # The default step: a missing map or a project without a front end says why.
    from projects.frontend.service import UiMapUnavailable

    def missing(*_):
        raise UiMapUnavailable("The project has no indexed revision yet.")
    assert service.frontend_facts("web", rows["rev_a"], rows["rev_b"], ui_map_loader=missing) == {
        "available": False, "reason": "The project has no indexed revision yet."}
    assert service.frontend_facts("web", rows["rev_a"], rows["rev_b"], ui_map_loader=lambda *_: {"framework": None})[
        "reason"] == "The project has no Angular, React, Vue or Svelte application."
    empty = {"framework": "vue", "routes": [], "env_vars": []}
    computed = service.frontend_facts("web", rows["rev_a"], rows["rev_b"], ui_map_loader=lambda *_: empty,
                                      checks_loader=lambda *_: {"findings": []}, reports_loader=lambda *_: {})
    assert computed["available"] and "bundle: base" in computed["not_measured"]


def test_env_vars_of_tooling_scripts_are_left_out(tmp_path):
    """Variables read by CI and build tooling are not the application's: a new one must not ask for acceptance."""
    from projects.ui_source.ui_map import build_ui_map

    root = app(tmp_path / "web", guard="AuthGuard", extra="", env="process.env.API_URL", toPromise=False)
    write(root, {"tools/eslint-summary.mjs": "console.log(process.env.CI_COMMIT_SHA);\n",
                 "scripts/deploy.js": "const token = process.env.DEPLOY_TOKEN;\n",
                 ".gitlab/ci/notify.js": "fetch(process.env.CI_API_V4_URL);\n",
                 "src/app/tools/format.ts": "export const locale = process.env.APP_LOCALE;\n",  # app code, not tooling
                 "server.mjs": "listen(process.env.PORT);\n"})                                # SSR server at the root
    names = [row["name"] for row in build_ui_map(root)["env_vars"]]
    assert names == ["API_URL", "APP_LOCALE", "PORT"]
