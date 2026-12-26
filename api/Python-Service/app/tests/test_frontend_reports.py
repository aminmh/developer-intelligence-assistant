"""Front-end tool reports uploaded by CI (spec frontend-tool-reports)."""

from __future__ import annotations

import json

import pytest

COMMIT = "a" * 40

ESLINT = [
    {"filePath": "/home/runner/work/shop/shop/src/Card.vue", "source": "const secret = 1", "messages": [
        {"ruleId": "jsx-a11y/alt-text", "severity": 2, "message": "img needs alt", "line": 4, "column": 2},
        {"ruleId": "no-unused-vars", "severity": 1, "message": "x is unused", "line": 9, "column": 1}]},
    {"filePath": "/home/runner/work/shop/shop/src/api/orders.ts", "messages": [
        {"ruleId": "no-eval", "severity": 2, "message": "eval is evil", "line": 2}]},
]
TSC = ("src/api/orders.ts(12,5): error TS2339: Property 'totl' does not exist on type 'Order'.\n"
       "src/Card.vue:3:1 - error TS2304: Cannot find name 'Foo'.\nFound 2 errors.\n")
AXE = [{"url": "http://localhost/orders", "violations": [
    {"id": "color-contrast", "impact": "serious", "help": "Elements must have sufficient contrast",
     "nodes": [{"target": [".price"]}, {"target": [".total"]}]},
    {"id": "region", "impact": "moderate", "help": "Content should be in landmarks", "nodes": [{"target": ["main"]}]}]}]
AUDIT = {"auditReportVersion": 2, "vulnerabilities": {
    "lodash": {"name": "lodash", "severity": "high", "range": "<4.17.21", "fixAvailable": True,
               "via": [{"title": "Prototype Pollution", "url": "https://github.com/advisories/x"}]},
    "minimist": {"name": "minimist", "severity": "moderate", "range": "<1.2.6", "fixAvailable": False, "via": ["mkdirp"]}}}
OUTDATED = {"vue": {"current": "2.7.14", "wanted": "2.7.16", "latest": "3.4.21"},
            "axios": {"current": "1.6.0", "wanted": "1.6.8", "latest": "1.7.2"}}
BUNDLE = {"assets": [{"name": "main.3f2a1b9c.js", "size": 204800}, {"name": "vendor.js", "size": 512000},
                     {"name": "main.3f2a1b9c.js.map", "size": 900000}]}


def test_parse_and_store(tmp_path, monkeypatch):
    from projects.ui_source.frontend_reports import ToolReportStore, parse_report

    rows = parse_report("eslint", ESLINT)
    assert [(r["file"], r["line"], r["rule"], r["severity"]) for r in rows] == [
        ("src/Card.vue", 4, "jsx-a11y/alt-text", 2), ("src/Card.vue", 9, "no-unused-vars", 1), ("src/api/orders.ts", 2, "no-eval", 2)]
    assert [(r["file"], r["line"], r["rule"]) for r in parse_report("tsc", TSC)] == [
        ("src/api/orders.ts", 12, "TS2339"), ("src/Card.vue", 3, "TS2304")]
    assert [(r["rule"], r["impact"], r["count"], r["target"]) for r in parse_report("axe", AXE)] == [
        ("color-contrast", "serious", 2, ".price"), ("region", "moderate", 1, "main")]
    assert [(r["package"], r["severity"], r["title"], r["fix_available"]) for r in parse_report("npm-audit", AUDIT)] == [
        ("lodash", "high", "Prototype Pollution", True), ("minimist", "moderate", "via mkdirp", False)]
    assert [(r["package"], r["behind"]) for r in parse_report("npm-outdated", OUTDATED)] == [("axios", "minor"), ("vue", "major")]
    assert parse_report("bundle", BUNDLE) == [{"name": "main.3f2a1b9c.js", "size": 204800}, {"name": "vendor.js", "size": 512000}]
    assert parse_report("bundle", {"children": [BUNDLE]})[0]["name"] == "main.3f2a1b9c.js"    # webpack multi-compiler stats
    for kind, bad in (("eslint", {"x": 1}), ("tsc", 42), ("axe", "nope"), ("npm-audit", []), ("npm-outdated", [1]),
                      ("bundle", {"assets": "x"})):
        with pytest.raises(ValueError, match=kind):
            parse_report(kind, bad)

    store = ToolReportStore(tmp_path / "reports.sqlite")
    store.put("shop", COMMIT, "eslint", parse_report("eslint", ESLINT), "ci")
    store.put("shop", COMMIT, "eslint", parse_report("eslint", ESLINT[1:]), "ci")         # replaces the earlier upload
    stored = store.get("shop", COMMIT)
    assert list(stored) == ["eslint"] and len(stored["eslint"]["rows"]) == 1 and stored["eslint"]["uploaded_at"]
    assert store.get("shop", "b" * 40) == {}
    raw = (tmp_path / "reports.sqlite").read_bytes()
    assert b"const secret" not in raw and b"/home/runner" not in raw                       # rows only, not the upload

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import routers.project_settings as http
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "x" * 40)
    monkeypatch.setattr(http, "ToolReportStore", lambda: ToolReportStore(tmp_path / "route.sqlite"), raising=False)
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app, headers={"X-Internal-Secret": "x" * 40, "X-User-Id": "ci via alice"})
    url = "/code-quality/projects/shop/tool-reports"
    stored = client.post(url, json={"commit": COMMIT, "kind": "axe", "report": AXE})
    assert stored.status_code == 200 and stored.json() == {"stored": True, "kind": "axe", "commit": COMMIT, "rows": 2}
    refused = client.post(url, json={"commit": COMMIT, "kind": "npm-audit", "report": []})
    assert refused.status_code == 400 and "npm-audit" in refused.json()["detail"]
    assert client.post(url, json={"commit": "abc", "kind": "axe", "report": AXE}).status_code == 400
    assert TestClient(app).post(url, json={"commit": COMMIT, "kind": "axe", "report": AXE}).status_code == 401
    assert json.loads(json.dumps(ToolReportStore(tmp_path / "route.sqlite").get("shop", COMMIT)["axe"]["rows"]))[0]["rule"] == "color-contrast"


class Registry:
    def __init__(self, revision):
        self.revision = revision

    def latest_ready(self, _project_id):
        return self.revision

    def get_by_revision_id(self, _project_id, revision_id):
        return self.revision if revision_id == self.revision["revision_id"] else None


def test_checks_include_uploads(tmp_path):
    from types import SimpleNamespace

    from projects.ui_source.frontend_reports import ToolReportStore, parse_report
    from projects.frontend.service import checks_for_revision

    source = tmp_path / "source"
    (source / "src").mkdir(parents=True)
    (source / "src/Card.vue").write_text("<template><p>card</p></template>\n")
    revision = {"revision_id": "rev_" + "e" * 32, "state": "ready", "commit_sha": COMMIT, "source_archive_sha256": "f" * 64}
    store = ToolReportStore(tmp_path / "reports.sqlite")
    for kind, report in (("eslint", ESLINT), ("axe", AXE), ("npm-audit", AUDIT), ("npm-outdated", OUTDATED)):
        store.put("shop", COMMIT, kind, parse_report(kind, report), "ci")
    (tmp_path / "cache").mkdir()
    options = {"registry": Registry(revision), "cache_dir": tmp_path / "cache", "report_store": store,
               "source_resolver": lambda context: SimpleNamespace(path=source, archive_sha256="f" * 64)}
    checks = checks_for_revision("shop", **options)
    uploaded = {(f["tool"], f["rule"]): (f["area"], f["severity"], f["file"]) for f in checks["findings"] if f.get("tool")}
    assert uploaded[("eslint", "jsx-a11y/alt-text")] == ("accessibility", "ERROR", "src/Card.vue")
    assert uploaded[("eslint", "no-unused-vars")] == ("maintainability", "WARNING", "src/Card.vue")
    assert uploaded[("eslint", "no-eval")] == ("security", "ERROR", "src/api/orders.ts")
    assert uploaded[("axe", "color-contrast")][:2] == ("accessibility", "ERROR")
    assert uploaded[("axe", "region")][:2] == ("accessibility", "WARNING")
    assert uploaded[("npm-audit", "npm-audit:lodash")] == ("security", "ERROR", "package.json")
    assert uploaded[("npm-audit", "npm-audit:minimist")][:2] == ("security", "WARNING")
    assert uploaded[("npm-outdated", "npm-outdated:vue")][:2] == ("maintainability", "WARNING")
    assert uploaded[("npm-outdated", "npm-outdated:axios")][:2] == ("maintainability", "INFO")
    assert checks["tool_reports"]["eslint"]["measured"] and checks["tool_reports"]["eslint"]["uploaded_at"]
    assert checks["tool_reports"]["tsc"] == {"measured": False} and checks["tool_reports"]["bundle"] == {"measured": False}
    assert checks["by_area"]["security"] >= 3 and checks["by_area"]["accessibility"] >= 3

    # An upload after the checks were cached still shows: uploads are read on every request.
    store.put("shop", COMMIT, "tsc", parse_report("tsc", TSC), "ci")
    again = checks_for_revision("shop", **options)
    assert again["tool_reports"]["tsc"]["measured"]
    assert any(f.get("tool") == "tsc" and f["area"] == "reliability" and f["severity"] == "ERROR" for f in again["findings"])


def test_bundle_growth(tmp_path):
    from projects.ui_source.frontend_reports import ToolReportStore, bundle_growth, parse_report, stable_asset_name

    assert stable_asset_name("main.3f2a1b9c.js") == "main.js"
    assert stable_asset_name("assets/index-BkX9z2aQ.js") == "assets/index.js"          # a Vite hash
    assert stable_asset_name("vendors-main.js") == "vendors-main.js"                    # a plain name stays
    store = ToolReportStore(tmp_path / "reports.sqlite")
    base, head = "b" * 40, "c" * 40
    store.put("shop", base, "bundle", parse_report("bundle", {"assets": [
        {"name": "main.11111111.js", "size": 200_000}, {"name": "vendor.js", "size": 500_000},
        {"name": "legacy.js", "size": 30_000}]}), "ci")
    store.put("shop", head, "bundle", parse_report("bundle", {"assets": [
        {"name": "main.22222222.js", "size": 260_000}, {"name": "vendor.js", "size": 490_000},
        {"name": "charts.33333333.js", "size": 120_000}]}), "ci")
    growth = bundle_growth("shop", base, head, store=store)
    assert growth["base"] == {"commit": base, "measured": True, "total": 730_000}
    assert growth["head"] == {"commit": head, "measured": True, "total": 870_000}
    assert growth["change"] == 140_000 and growth["change_percent"] == 19.2
    assert growth["added"] == [{"name": "charts.js", "size": 120_000}]
    assert growth["removed"] == [{"name": "legacy.js", "size": 30_000}]
    assert growth["changed"] == [{"name": "main.js", "base": 200_000, "head": 260_000, "change": 60_000},
                                 {"name": "vendor.js", "base": 500_000, "head": 490_000, "change": -10_000}]
    missing = bundle_growth("shop", base, "d" * 40, store=store)
    assert missing["head"] == {"commit": "d" * 40, "measured": False} and "change" not in missing


LCOV = """TN:
SF:/ci/build/web/src/components/OrderRow.vue
DA:1,1
LF:40
LH:30
end_of_record
SF:/ci/build/web/src/api/orders.ts
LF:10
LH:10
end_of_record
"""
ISTANBUL = {"total": {"lines": {"total": 50, "covered": 40, "pct": 80}},
            "/ci/build/web/src/components/OrderRow.vue": {"lines": {"total": 40, "covered": 30, "pct": 75}},
            "/ci/build/web/src/api/orders.ts": {"lines": {"total": 10, "covered": 10, "pct": 100}}}
COBERTURA = """<?xml version="1.0" ?>
<coverage lines-valid="50" lines-covered="40"><sources><source>/ci/build/web</source></sources>
<packages><package name="components"><classes>
<class filename="src/components/OrderRow.vue"><lines><line number="1" hits="1"/><line number="2" hits="0"/>
<line number="3" hits="4"/><line number="4" hits="0"/></lines></class>
</classes></package></packages></coverage>
"""


def test_coverage_reports():
    """frontend-tests-and-vitals clause 3 and F1: lcov, Istanbul summary and Cobertura give lines per source file."""
    from projects.ui_source.frontend_reports import parse_report
    expected = [{"file": "src/api/orders.ts", "lines_total": 10, "lines_covered": 10},
                {"file": "src/components/OrderRow.vue", "lines_total": 40, "lines_covered": 30}]
    assert sorted(parse_report("coverage", LCOV), key=lambda r: r["file"]) == expected
    assert sorted(parse_report("coverage", ISTANBUL), key=lambda r: r["file"]) == expected   # "total" is left out
    assert parse_report("coverage", COBERTURA) == [{"file": "src/components/OrderRow.vue", "lines_total": 4,
                                                    "lines_covered": 2}]
    for bad in ("not a coverage report", {"lines": 3}, "<coverage><broken", 7,
                '<!DOCTYPE x [<!ENTITY a "b">]><coverage/>'):
        with pytest.raises(ValueError, match="^coverage: "):
            parse_report("coverage", bad)


def test_component_coverage(tmp_path):
    """frontend-tests-and-vitals clauses 4-5 and the invariant: coverage from the newest upload, matched by suffix;
    measured: false (never 0%) when the commit has none."""
    from types import SimpleNamespace

    from projects.ui_source.frontend_reports import ToolReportStore, parse_report
    from projects.frontend.service import ui_map_for_revision
    from tests.test_frontend_ui_map import VUE, FakeRegistry, write

    root = write(tmp_path / "source", {**VUE, "src/components/OrderCard.spec.ts": "import C from './OrderCard.vue';\n"})
    revision = {"revision_id": "rev_" + "a" * 32, "state": "ready", "source_archive_sha256": "b" * 64,
                "source_kind": "git", "commit_sha": COMMIT}
    store = ToolReportStore(tmp_path / "reports.sqlite3")
    options = {"registry": FakeRegistry(revision), "cache_dir": tmp_path / "cache", "report_store": store,
               "source_resolver": lambda _context: SimpleNamespace(path=root, archive_sha256="b" * 64)}
    (tmp_path / "cache").mkdir()
    before = {c["name"]: c for c in ui_map_for_revision("web", **options)["components"]}
    assert before["OrderCard"]["coverage"] == {"measured": False}
    assert before["OrderCard"]["tests"] == ["src/components/OrderCard.spec.ts"]

    lcov = ("SF:/ci/repo/web/src/components/OrderCard.vue\nLF:40\nLH:30\nend_of_record\n"
            "SF:/ci/repo/web/src/views/HomeView.vue\nLF:8\nLH:0\nend_of_record\n")
    store.put("web", COMMIT, "coverage", parse_report("coverage", lcov), "ci")
    after = {c["name"]: c for c in ui_map_for_revision("web", **options)["components"]}   # read on every request
    assert after["OrderCard"]["coverage"] == {"measured": True, "lines_total": 40, "lines_covered": 30, "percent": 75.0}
    assert after["HomeView"]["coverage"]["percent"] == 0.0
    assert after["OrdersView"]["coverage"] == {"measured": False, "reason": "The coverage report does not list this file."}
