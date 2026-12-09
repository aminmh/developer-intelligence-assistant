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
    from code_quality.frontend_reports import ToolReportStore, parse_report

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

    import code_quality.http as http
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
