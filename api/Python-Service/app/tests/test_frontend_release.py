"""Front-end release facts between a deployed commit and a candidate (spec frontend-release-checks)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_language_pack")

from projects.frontend.ui_map import build_ui_map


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
    from code_quality.frontend_checks import run_on_directory
    from code_quality.frontend_reports import parse_report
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
