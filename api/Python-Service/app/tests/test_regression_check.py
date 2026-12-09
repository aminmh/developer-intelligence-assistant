"""Regression check: store, revision pair, static evidence.

@.archcore/regression/regression-check.spec.md clauses 1-3, 6-9 and failure clauses 1-2;
Phase 1 of @.archcore/regression/implement-regression-check.plan.md.
"""

from __future__ import annotations

import pytest

from regression import service
from regression.model import NOT_COVERED, VERDICTS, verdict_counts
from regression.service import (RegressionRequestError, RegressionUnavailable, contract_changes, create_check,
                                resolve_pair, run_static)
from regression.store import CheckNotFound, RegressionStore

READY = {"state": "ready", "commit_sha": "c" * 40}


class Registry:
    def __init__(self, rows=None):
        self.rows = rows if rows is not None else {
            ("pizza", "rev_a"): {**READY, "revision_id": "rev_a"},
            ("pizza", "rev_b"): {**READY, "revision_id": "rev_b"},
            ("pizza", "rev_busy"): {**READY, "revision_id": "rev_busy", "state": "indexing"},
            ("pizza", "rev_zip"): {"state": "ready", "revision_id": "rev_zip", "commit_sha": None},
            ("other", "rev_x"): {**READY, "revision_id": "rev_x"},
        }

    def get_by_revision_id(self, project_id, revision_id):
        row = self.rows.get((project_id, revision_id))
        return dict(row) if row else None


def _impact_report(coverage="complete"):
    return {
        "revision_id": "rev_b", "base_revision_id": "rev_a", "coverage": coverage, "coverage_reasons": [],
        "truncated": False, "limit_reached": None, "unresolved": [], "runtime": {"observed": False},
        "changed": [{"symbol_id": "g1", "canonical_symbol_id": "s-find", "fqn": "App\\Repo::find", "kind": "method",
                     "language": "php", "path": "app/Repo.php", "line": 10, "change": "modified",
                     "revision_id": "rev_b"}],
        "impacted": [{"symbol_id": "g2", "canonical_symbol_id": "s-show", "fqn": "App\\OrderController::show",
                      "path": "app/OrderController.php", "line": 20, "depth": 1, "via": ["App\\Repo::find"],
                      "confirmed": None, "test": False}],
        "routes": [{"source": "static", "method": "GET", "path": "/orders/{id}", "fqn": "App\\OrderController::show",
                    "depth": 1, "handler_path": "app/OrderController.php", "handler_line": 20}],
        "tests": [],
    }


class _Revision:
    definitions: dict = {}

    @staticmethod
    def archive_loader():
        return b""


def _run_static(project_id, check_id, **kwargs):
    """run_static with no model, archive or plugin access unless a test passes its own."""
    kwargs.setdefault("revisions", lambda *_: _Revision())
    kwargs.setdefault("reviewer", lambda *_: {"reviewed": 0})
    kwargs.setdefault("evidence", lambda *_: ({}, {}))
    kwargs.setdefault("upgrades", lambda *_: [])
    kwargs.setdefault("drafted", lambda *_a, **_k: {"state": "skipped", "reason": "not under test"})
    kwargs.setdefault("frontend", lambda *_: {"available": False, "reason": "not under test"})
    kwargs.setdefault("structure", lambda *_a, **_k: {"state": "done", "boundary_findings": [], "rules": [],
                                                      "module_edges": {"added": [], "removed": [], "counts": {}}})
    return run_static(project_id, check_id, **kwargs)


# --- T1: store ----------------------------------------------------------------------------------------

def test_store_creates_lists_saves_and_scopes_checks(tmp_path):
    store = RegressionStore(tmp_path / "regression.sqlite")
    check = store.create("pizza", "rev_a", "rev_b", created_by="u1")
    assert check["state"] == "pending" and check["check_id"].startswith("rc_")
    assert check["report"]["routes"] == [] and check["report"]["tier"] == "static"
    saved = store.save("pizza", check["check_id"], state="done", report={**check["report"], "notes": ["x"]})
    assert saved["state"] == "done" and saved["report"]["notes"] == ["x"]
    assert [c["check_id"] for c in store.list("pizza")] == [check["check_id"]]
    assert store.list("other") == []
    with pytest.raises(CheckNotFound):
        store.get("other", check["check_id"])
    with pytest.raises(ValueError):
        store.save("pizza", check["check_id"], state="bogus")
    store.delete("pizza", check["check_id"])
    with pytest.raises(CheckNotFound):
        store.get("pizza", check["check_id"])


def test_store_verdict_counts_cover_every_verdict():
    counts = verdict_counts({"routes": [{"verdict": NOT_COVERED}], "symbols": [{"verdict": None}]})
    assert set(counts) == set(VERDICTS) and counts[NOT_COVERED] == 1


# --- T2: clause 1, failure clause 1 -------------------------------------------------------------------

def test_rejects_unready_or_foreign_revisions(tmp_path):
    registry = Registry()
    base, candidate = resolve_pair("pizza", "rev_a", "rev_b", registry)
    assert (base["revision_id"], candidate["revision_id"]) == ("rev_a", "rev_b")
    with pytest.raises(RegressionUnavailable, match="not ready"):
        resolve_pair("pizza", "rev_a", "rev_busy", registry)
    with pytest.raises(RegressionUnavailable, match="does not exist"):
        resolve_pair("pizza", "rev_x", "rev_b", registry)  # a revision of another project
    with pytest.raises(RegressionUnavailable, match="no commit"):
        resolve_pair("pizza", "rev_zip", "rev_b", registry)
    with pytest.raises(RegressionRequestError):
        resolve_pair("pizza", "rev_a", "rev_a", registry)
    with pytest.raises(RegressionRequestError):
        resolve_pair("pizza", None, "rev_b", registry)
    store = RegressionStore(tmp_path / "r.sqlite")
    with pytest.raises(RegressionUnavailable):
        create_check("pizza", "rev_a", "rev_busy", store=store, registry=registry)
    assert store.list("pizza") == []


def test_rejects_unready_or_foreign_revisions_before_reading_the_graph(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    registry.rows[("pizza", "rev_b")] = {**READY, "revision_id": "rev_b", "state": "deleting"}
    calls = []
    result = _run_static("pizza", check["check_id"], store=store, registry=registry,
                        impact=lambda *a: calls.append(a) or _impact_report(), contracts=Contracts())
    assert result["state"] == "failed" and "not ready" in result["error"]
    assert calls == []


# --- T3: clauses 2-3, failure clause 2 ----------------------------------------------------------------

class Contracts:
    def __init__(self, versions=None):
        self.versions = versions or {}

    def list_attachments(self, project_id=None):
        return [{"source_id": "src1", "role": "provider"}, {"source_id": "src2", "role": "consumer"}] \
            if self.versions else []

    def version_for_revision(self, source_id, revision_id):
        version = self.versions.get((source_id, revision_id))
        return {"state": "valid", "version_id": version} if version else None

    def get_version(self, version_id, with_model=True):
        ops = {"GET /orders/{id}": {"responses": {"200": {}}}}
        if version_id == "v2":
            ops = {}
        return {"version_id": version_id, "model": {"operations": ops, "schemas": {}}}


def test_static_evidence_from_impact_and_contracts(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    seen = []

    def impact(project_id, revision_id, args):
        seen.append((project_id, revision_id, args))
        return _impact_report()

    contracts = Contracts({("src1", "rev_a"): "v1", ("src1", "rev_b"): "v2", ("src2", "rev_a"): "c1",
                           ("src2", "rev_b"): "c2"})
    result = _run_static("pizza", check["check_id"], store=store, registry=registry, impact=impact,
                        contracts=contracts)
    assert result["state"] == "done", result["error"]
    assert seen == [("pizza", "rev_b", {"base_revision_id": "rev_a"})]
    report = result["report"]
    assert [s["fqn"] for s in report["symbols"]] == ["App\\Repo::find"]
    assert report["symbols"][0]["change"] == "modified" and report["symbols"][0]["path"] == "app/Repo.php"
    assert [(r["method"], r["path"]) for r in report["routes"]] == [("GET", "/orders/{id}")]
    assert report["impacted"][0]["via"] == ["App\\Repo::find"]
    assert [(c["code"], c["source_id"]) for c in report["contract_changes"]] == [("operation_removed", "src1")]
    assert report["coverage"] == "full"


def test_static_evidence_keeps_sentry_fields():
    # The impact engine flags changed and impacted symbols with recent Sentry issues; the report keeps them
    # for the release gate's advisory runtime findings (@.archcore/release/release-readiness-gate.spec.md #11, F8).
    errors = {"issues": 2, "events": 17, "last_seen": "2026-11-29T10:00:00Z", "issue_ids": ["41", "42"]}
    raw = _impact_report()
    raw["changed"][0]["sentry_errors"] = errors
    raw["impacted"][0]["sentry_errors"] = {**errors, "issues": 1, "issue_ids": ["43"]}
    raw["sentry"] = {"available": True, "window_days": 14, "symbols_with_errors": 2}
    report = service.new_report("rc_1", "pizza", "rev_a", "rev_b")
    service.static_evidence("pizza", "rev_a", "rev_b", report, impact=lambda *a: raw)
    assert report["symbols"][0]["sentry_errors"] == errors
    assert report["impacted"][0]["sentry_errors"]["issue_ids"] == ["43"]
    assert report["sentry"] == {"available": True, "window_days": 14, "symbols_with_errors": 2}

    # Sentry unreadable is stated, not dropped; no Sentry evidence at all adds nothing.
    raw = _impact_report()
    raw["sentry"] = {"available": False}
    report = service.new_report("rc_2", "pizza", "rev_a", "rev_b")
    service.static_evidence("pizza", "rev_a", "rev_b", report, impact=lambda *a: raw)
    assert report["sentry"] == {"available": False} and "sentry_errors" not in report["symbols"][0]
    report = service.new_report("rc_3", "pizza", "rev_a", "rev_b")
    service.static_evidence("pizza", "rev_a", "rev_b", report, impact=lambda *a: _impact_report())
    assert "sentry" not in report and "sentry_errors" not in report["impacted"][0]


def test_static_evidence_unavailable_impact_gives_no_unchanged_verdict(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    result = _run_static("pizza", check["check_id"], store=store, registry=registry,
                        impact=lambda *a: _impact_report("unavailable"), contracts=Contracts())
    report = result["report"]
    assert report["coverage"] == "unavailable"
    assert {s["verdict"] for s in report["symbols"]} == {NOT_COVERED}
    assert report["notes"]


def test_static_evidence_impact_error_fails_the_check(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)

    def boom(*_):
        raise LookupError("graph store down")

    result = _run_static("pizza", check["check_id"], store=store, registry=registry, impact=boom, contracts=Contracts())
    assert result["state"] == "failed" and "graph store down" in result["error"]


def test_contract_changes_tolerate_a_broken_store():
    class Broken:
        def list_attachments(self, project_id=None):
            raise OSError("db locked")

    assert contract_changes("pizza", "rev_a", "rev_b", Broken()) == []


def test_service_dependencies_are_swappable():
    assert callable(service._run_impact) and callable(service._registry)


# --- T5: clauses 6-9 ----------------------------------------------------------------------------------

class _Collection:
    def __init__(self, name, records=(), status="complete", gaps=(), detected=("laravel",)):
        self.name, self.records, self._status = name, list(records), status
        self.gaps, self.detected = list(gaps), list(detected)

    def coverage(self):
        return {"capability": self.name, "status": self._status, "providers": [], "gaps": self.gaps,
                "detected_frameworks": self.detected, "records": len(self.records)}


def _reviewed(project_id, report, *_):
    for row in report["symbols"]:
        row["verdict"] = "suspected_regression" if row["fqn"] == "App\\Repo::find" else "unchanged"
    return {"reviewed": len(report["symbols"])}


def test_tiers_uncovered_and_partial(tmp_path):
    from agent.core.capability import Capability
    from agent.core.records import RunHintRecord

    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    hint = RunHintRecord(framework="laravel", kind="command", name="php artisan migrate --seed", detail="Seed.",
                         file="database/migrations")
    collections = {
        Capability.TEST_CONVENTIONS: _Collection("test_conventions", status="unavailable", detected=()),
        Capability.RUN_HINTS: _Collection("run_hints", [hint]),
    }
    files = {"docker-compose.yml": "services:\n  app:\n    build: .\n  db:\n    image: mysql\nvolumes:\n  x: {}\n",
             ".env.example": "APP_KEY=\nDB_HOST=127.0.0.1\n", "Dockerfile": "FROM php\nEXPOSE 8080\n"}
    result = _run_static("pizza", check["check_id"], store=store, registry=registry,
                         impact=lambda *a: _impact_report(), contracts=Contracts(), reviewer=_reviewed,
                         evidence=lambda *a: (collections, files))
    report = result["report"]
    # Clause 8: no replay target yet, so the tier is static and static evidence is still there.
    assert result["state"] == "done" and report["tier"] == "static"
    # Clause 6: the route takes its changed symbol's verdict and, with no test or span, is uncovered.
    route = report["routes"][0]
    assert route["verdict"] == "suspected_regression" and route["depends_on"] == ["App\\Repo::find"]
    assert {(u["kind"], u["verdict"]) for u in report["uncovered"]} == {("route", "not_covered"),
                                                                         ("symbol", "not_covered")}
    # Clause 7: a capability no plugin provided is listed with what it takes away.
    assert [p["capability"] for p in report["partial"]] == ["test_conventions"]
    assert "No framework plugin was detected" in report["partial"][0]["reasons"][0]
    # Clause 9: checklist from the plugin's hints plus plain project files.
    checklist = {(item["kind"], item["name"]) for item in report["baseline_checklist"]}
    assert {("command", "php artisan migrate --seed"), ("command", "docker compose up"), ("service", "app"),
            ("service", "db"), ("port", "8080"), ("env", "APP_KEY")} <= checklist
    assert ("service", "x") not in checklist and ("env", "DB_HOST") not in checklist


def test_tiers_uncovered_and_partial_tests_and_runtime_count_as_coverage(tmp_path):
    from agent.core.capability import Capability
    from agent.core.records import TestRecord

    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    test = TestRecord(framework="phpunit", file="tests/OrderTest.php", test_class="Tests\\OrderTest",
                      methods=("test_show",), references=("/orders/1",))
    collections = {Capability.TEST_CONVENTIONS: _Collection("test_conventions", [test])}
    result = _run_static("pizza", check["check_id"], store=store, registry=registry,
                         impact=lambda *a: _impact_report(), contracts=Contracts(), reviewer=_reviewed,
                         evidence=lambda *a: (collections, {}))
    report = result["report"]
    assert report["routes"][0]["coverage"] == ["test"]
    assert report["symbols"][0]["coverage"] == ["route"]
    assert report["uncovered"] == [] and report["partial"] == []


def test_tiers_uncovered_and_partial_evidence_failure_is_stated(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)

    def broken(*_):
        raise OSError("archive gone")

    result = _run_static("pizza", check["check_id"], store=store, registry=registry,
                         impact=lambda *a: _impact_report(), contracts=Contracts(), evidence=broken)
    report = result["report"]
    assert result["state"] == "done"
    assert any("could not be read" in note for note in report["notes"])
    assert {s["verdict"] for s in report["symbols"]} == {"not_covered"}  # unreviewed is never unchanged


def test_laravel_provides_run_hints(tmp_path):
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.laravel.run_hints import provide_run_hints

    (tmp_path / "composer.json").write_text("{}")
    (tmp_path / ".env.example").write_text("APP_NAME=x\nAPP_KEY=\nDB_HOST=127.0.0.1\n")
    (tmp_path / "database" / "migrations").mkdir(parents=True)
    (tmp_path / "database" / "migrations" / "0001_create.php").write_text("<?php")
    (tmp_path / "database" / "seeders").mkdir()
    (tmp_path / "database" / "seeders" / "DatabaseSeeder.php").write_text("<?php")
    hints = provide_run_hints(RevisionContext.from_directory(tmp_path))
    names = [(h.kind, h.name) for h in hints]
    assert ("command", "composer install") in names
    assert ("env", "APP_KEY") in names and ("env", "DB_HOST") in names and ("env", "APP_NAME") not in names
    assert ("command", "php artisan migrate --seed") in names
    assert next(h for h in hints if h.name == "APP_KEY").line == 2


# --- T6: HTTP routes ----------------------------------------------------------------------------------

SECRET = "s" * 40


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from regression import http

    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    store = RegressionStore(tmp_path / "r.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    calls = []

    def start(project_id, base, candidate, **kwargs):
        from regression.service import start_static as real

        calls.append((project_id, base, candidate))
        return real(project_id, base, candidate, created_by=kwargs.get("created_by"), store=kwargs["store"],
                    runner=lambda *a, **k: None, background=False)

    monkeypatch.setattr(http, "start_static", start)
    monkeypatch.setattr(service, "_registry", lambda: Registry())
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app), store, calls


HEADERS = {"x-internal-secret": SECRET, "x-user-id": "u1"}


def test_routes_create_list_read_and_delete(client):
    http_client, store, calls = client
    created = http_client.post("/projects/pizza/regression-checks", headers=HEADERS,
                               json={"base_revision_id": "rev_a", "candidate_revision_id": "rev_b"})
    assert created.status_code == 202, created.text
    check_id = created.json()["check_id"]
    busy = http_client.post("/projects/pizza/regression-checks", headers=HEADERS,
                            json={"base_revision_id": "rev_a", "candidate_revision_id": "rev_b"})
    assert busy.status_code == 409  # one active check per project
    store.save("pizza", check_id, state="done")
    listed = http_client.get("/projects/pizza/regression-checks", headers=HEADERS).json()["checks"]
    assert [c["check_id"] for c in listed] == [check_id] and "report" not in listed[0]
    read = http_client.get(f"/projects/pizza/regression-checks/{check_id}", headers=HEADERS).json()
    assert read["report"]["check_id"] == check_id and read["counts"]["unchanged"] == 0
    assert http_client.get(f"/projects/other/regression-checks/{check_id}", headers=HEADERS).status_code == 404
    assert http_client.delete(f"/projects/pizza/regression-checks/{check_id}", headers=HEADERS).status_code == 204


def test_routes_map_errors_and_require_credentials(client):
    http_client, _store, _calls = client
    assert http_client.get("/projects/pizza/regression-checks").status_code == 401
    bad = http_client.post("/projects/pizza/regression-checks", headers=HEADERS,
                           json={"base_revision_id": "rev_a", "candidate_revision_id": "rev_a"})
    assert bad.status_code == 422
    unready = http_client.post("/projects/pizza/regression-checks", headers=HEADERS,
                               json={"base_revision_id": "rev_a", "candidate_revision_id": "rev_busy"})
    assert unready.status_code == 409


def test_interrupted_checks_are_failed_on_first_use(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    check = store.create("pizza", "rev_a", "rev_b")
    assert store.fail_interrupted() == 1
    assert store.get("pizza", check["check_id"])["state"] == "failed"


# --- knowledge layer Phase 4, T15: upgrade notes for changed packages ----------------------------------

def _zip(files):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for path, text in files.items():
            bundle.writestr("shop/" + path, text)
    return buffer.getvalue()


def _lock(*packages, dev=()):
    import json

    def row(name, version):
        return {"name": name, "version": version,
                "source": {"type": "git", "url": f"https://github.com/{name}.git", "reference": "abc123"}}

    return json.dumps({"packages": [row(*p) for p in packages], "packages-dev": [row(*p) for p in dev]})


class _Archive:
    definitions: dict = {}

    def __init__(self, files):
        self.files = files

    def archive_loader(self):
        return _zip(self.files)


FOUNDATION_80 = "CHANGELOG\n=========\n\n8.0\n---\n\n * Remove `Request::get()`\n\n7.4\n---\n\n * Add partitioned cookies\n"
APP = {"composer.json": '{"require": {"laravel/framework": "^12.0"}}', "artisan": "#!/usr/bin/env php"}


def test_package_upgrades_listed_with_notes_from_the_candidate_copy():
    base = _Archive({**APP, "composer.lock": _lock(("symfony/http-foundation", "v7.4.18"), ("acme/kit", "2.1.0"),
                                                   ("guzzlehttp/guzzle", "7.9.2"), ("same/pkg", "1.0.0"),
                                                   dev=[("pestphp/pest", "v3.8.2")])})
    candidate = _Archive({**APP, "composer.lock": _lock(("symfony/http-foundation", "v8.0.1"), ("guzzlehttp/guzzle", "7.9.3"),
                                                        ("same/pkg", "1.0.0"), ("new/pkg", "1.0.0"),
                                                        dev=[("pestphp/pest", "v3.7.0")]),
                          "vendor/symfony/http-foundation/CHANGELOG.md": FOUNDATION_80})
    rows = {row["name"]: row for row in service._package_upgrades("pizza", base, candidate, remote_allowed=False)}
    assert {name: (row["from"], row["to"], row["change"]) for name, row in rows.items()} == {
        "symfony/http-foundation": ("7.4.18", "8.0.1", "major"), "guzzlehttp/guzzle": ("7.9.2", "7.9.3", "patch"),
        "acme/kit": ("2.1.0", None, "removed"), "new/pkg": (None, "1.0.0", "added"),
        "pestphp/pest": ("3.8.2", "3.7.0", "downgrade")}
    notes = rows["symfony/http-foundation"]["notes"]
    assert notes["coverage"] == "complete" and notes["versions_found"] == ["8.0.0"]
    (excerpt,) = notes["excerpts"]  # the 7.4 notes the base already had are not repeated
    assert excerpt["section"] == "8.0" and "Request::get()" in excerpt["text"] and excerpt["provider"] == "vendor"
    assert excerpt["path_or_url"] == "vendor/symfony/http-foundation/CHANGELOG.md"
    guzzle = rows["guzzlehttp/guzzle"]["notes"]  # no copy in the upload and remote documentation off: said so
    assert guzzle["coverage"] == "unavailable" and any("remote documentation" in r.lower() for r in guzzle["reasons"])
    assert rows["acme/kit"]["notes"] is None and rows["pestphp/pest"]["notes"] is None


def test_package_upgrades_budget_and_guides(monkeypatch):
    import io
    import urllib.error

    from knowledge.http import Fetcher

    requests = []

    def opener(request, hosts):
        requests.append(request.full_url)
        if request.full_url == "https://raw.githubusercontent.com/laravel/docs/13.x/upgrade.md":
            return io.BytesIO(b"# Upgrade Guide\n\n## Upgrading To 13.0 From 12.x\n\nUpdate `laravel/framework` to `^13.0`.\n")
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(service, "MAX_UPGRADE_LOOKUPS", 1)
    base = _Archive({**APP, "composer.lock": _lock(("laravel/framework", "v12.69.1"), ("zeta/lib", "1.0.0"))})
    candidate = _Archive({**APP, "composer.lock": _lock(("laravel/framework", "v13.0.2"), ("zeta/lib", "2.0.0"))})
    rows = {row["name"]: row for row in service._package_upgrades(
        "pizza", base, candidate, remote_allowed=True, fetcher=Fetcher(opener=opener, public=lambda h: True, token=""))}
    laravel = rows["laravel/framework"]["notes"]
    assert laravel["providers"] == ["vendor", "doc_source"] and laravel["versions_found"] == ["13.0.0"]
    assert laravel["excerpts"][-1]["path_or_url"] == "https://github.com/laravel/docs/blob/13.x/upgrade.md"
    assert rows["zeta/lib"]["notes"]["reasons"] == ["Not looked up: notes are read for the first 1 upgrades only."]
    assert all("zeta" not in url for url in requests)


def test_package_upgrades_in_the_saved_report(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    row = {"name": "a/b", "from": "1.0.0", "to": "2.0.0", "change": "major", "dev": False, "notes": None}
    saved = _run_static("pizza", check["check_id"], store=store, registry=registry, impact=lambda *a: _impact_report(),
                        contracts=Contracts(), upgrades=lambda *_: [row])
    assert saved["report"]["package_changes"] == [row]

    def broken(*_):
        raise OSError("no archive")

    again = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    failed = _run_static("pizza", again["check_id"], store=store, registry=registry, impact=lambda *a: _impact_report(),
                         contracts=Contracts(), upgrades=broken)
    assert failed["state"] == "done" and failed["report"]["package_changes"] == []
    assert "Locked package versions could not be compared between the two revisions." in failed["report"]["notes"]


# --- Triage T1: code roles (@.archcore/regression/regression-report-triage.spec.md 1-2, F1) ----------

def _composer_project(root, composer, files=()):
    import json

    root.mkdir(parents=True, exist_ok=True)
    (root / "composer.json").write_text(json.dumps(composer))
    for name, text in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


PHPUNIT_XML = """<?xml version="1.0"?>
<phpunit>
  <testsuites>
    <testsuite name="Unit"><directory>./tests/Unit</directory></testsuite>
    <testsuite name="Extra"><directory suffix="Test.php">spec</directory><file>./checks/SmokeTest.php</file></testsuite>
  </testsuites>
  <source><include><directory>src</directory></include></source>
</phpunit>
"""


def test_code_roles_symfony_reads_autoload_dev_phpunit_and_migrations(tmp_path):
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.symfony.code_roles import provide_code_roles

    _composer_project(tmp_path, {"require": {"symfony/framework-bundle": "6.3.*"},
                                 "autoload": {"psr-4": {"App\\": "src/"}},
                                 "autoload-dev": {"psr-4": {"App\\Tests\\": "tests/"}}},
                      [("phpunit.xml.dist", PHPUNIT_XML),
                       ("config/packages/doctrine_migrations.yaml",
                        "doctrine_migrations:\n  migrations_paths:\n    'DoctrineMigrations': '%kernel.project_dir%/migrations'\n"),
                       ("migrations/2023/Version1.php", "<?php"), ("src/Kernel.php", "<?php")])
    records = provide_code_roles(RevisionContext.from_directory(tmp_path))
    roles = {(r.role, r.pattern) for r in records}
    assert roles == {("test", "tests/"), ("test", "tests/Unit/"), ("test", "spec/"), ("test", "checks/SmokeTest.php"),
                     ("migration", "migrations/")}
    # PHPUnit's <source> lists production code and must never become a test role.
    assert not any(r.pattern == "src/" for r in records)
    migration = next(r for r in records if r.role == "migration")
    assert migration.source == "config/packages/doctrine_migrations.yaml" and migration.line == 3


def test_code_roles_symfony_default_migrations_dir_and_laravel(tmp_path):
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.laravel.code_roles import provide_code_roles as laravel
    from agent.plugins.frameworks.symfony.code_roles import provide_code_roles as symfony

    sf = tmp_path / "sf"
    _composer_project(sf, {"require": {"doctrine/orm": "*"}}, [("migrations/Version1.php", "<?php")])
    assert [(r.role, r.pattern, r.source) for r in symfony(RevisionContext.from_directory(sf))] == [
        ("migration", "migrations/", "DoctrineMigrationsBundle default")]
    lv = tmp_path / "lv"
    _composer_project(lv, {"autoload-dev": {"psr-4": {"Tests\\": "tests/"}}},
                      [("database/migrations/0001_create.php", "<?php"), ("phpunit.xml", "<phpunit/>")])
    assert {(r.role, r.pattern) for r in laravel(RevisionContext.from_directory(lv))} == {
        ("test", "tests/"), ("migration", "database/migrations/")}


def test_code_roles_registry_collects_from_the_detected_plugin(tmp_path):
    from agent import default_registry
    from agent.core.capability import Capability
    from agent.core.revision import RevisionContext

    _composer_project(tmp_path, {"require": {"symfony/framework-bundle": "6.3.*"},
                                 "autoload-dev": {"psr-4": {"App\\Tests\\": "tests/"}}})
    collection = default_registry().collect(Capability.CODE_ROLES, RevisionContext.from_directory(tmp_path))
    assert collection.status == "complete"
    assert [(r.role, r.pattern) for r in collection.records] == [("test", "tests/")]


def test_code_roles_role_for_longest_match_prefix_and_default():
    from agent.core.records import CodeRoleRecord
    from regression.roles import role_for

    records = [CodeRoleRecord("symfony", "test", "tests/", "composer.json", 7),
               CodeRoleRecord("symfony", "generated", "tests/Fixtures/", "x.yaml"),
               CodeRoleRecord("symfony", "migration", "db/*.sql", "y.yaml")]
    assert role_for("tests/Unit/AuthTest.php", records) == ("test", "tests/ (composer.json:7)")
    assert role_for("tests/Fixtures/Big.php", records)[0] == "generated"  # longest pattern wins
    assert role_for("db/001.sql", records)[0] == "migration"
    assert role_for("app/tests/AuthTest.php", records, prefix="app/")[0] == "test"
    assert role_for("src/tests/Helper.php", records) == ("production", "")  # only the root's tests/ is test code
    assert role_for("src/Kernel.php", []) == ("production", "")


def test_code_roles_missing_provider_is_partial():
    from regression.coverage import partial_from

    rows = partial_from({"code_roles": _Collection("code_roles", status="unavailable", detected=())})
    assert rows[0]["capability"] == "code_roles" and "counts as production" in rows[0]["affects"]


# --- Triage T2: non-production code is left out of verdicts (clause 3) ------------------------------

def _mixed_impact_report(coverage="complete"):
    report = _impact_report(coverage)

    def changed(fqn, path, change="modified"):
        return {"symbol_id": fqn, "canonical_symbol_id": fqn, "fqn": fqn, "kind": "method", "language": "php",
                "path": path, "line": 12, "change": change, "revision_id": "rev_b"}

    report["changed"] += [changed("Tests\\RepoTest::testFind", "tests/Unit/RepoTest.php"),
                          changed("DoctrineMigrations\\Version1::getDescription", "migrations/2023/Version1.php"),
                          changed("DoctrineMigrations\\Version2::up", "migrations/2023/Version2.php", "removed")]
    return report


def _role_collections():
    from agent.core.capability import Capability
    from agent.core.records import CodeRoleRecord

    return {Capability.CODE_ROLES: _Collection("code_roles", [
        CodeRoleRecord("symfony", "test", "tests/", "composer.json", 9),
        CodeRoleRecord("symfony", "migration", "migrations/", "config/packages/doctrine_migrations.yaml", 3)])}


def test_code_roles_classify_and_exclude(tmp_path, monkeypatch):
    import json

    import regression.equivalence as eq

    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    seen = []
    bodies = {sid: {"path": "x.php", "line": 1, "body": "a", "truncated": False}
              for sid in ("s-find", "Tests\\RepoTest::testFind", "DoctrineMigrations\\Version1::getDescription")}
    monkeypatch.setattr(eq, "symbol_bodies", lambda *_a, **_k: bodies)

    def model(prompt, **_):
        seen.append(json.loads(prompt)["symbol"])
        return '{"verdict": "different", "reasons": []}', "m", "local"

    def reviewer(project_id, report, *_):
        return eq.review(project_id, report, base_definitions={}, candidate_definitions={}, base_archive=lambda: b"",
                         candidate_archive=lambda: b"", model_call=model, provider="local")

    result = _run_static("pizza", check["check_id"], store=store, registry=registry,
                         impact=lambda *a: _mixed_impact_report(), contracts=Contracts(), reviewer=reviewer,
                         evidence=lambda *a: (_role_collections(), {}, ""))
    report = result["report"]
    by_fqn = {row["fqn"]: row for row in report["symbols"]}
    # Clause 1: each symbol carries its role and the record that set it; clause 2: unmatched is production.
    assert by_fqn["App\\Repo::find"]["role"] == "production"
    assert by_fqn["Tests\\RepoTest::testFind"]["role"] == "test"
    assert by_fqn["Tests\\RepoTest::testFind"]["role_source"] == "tests/ (composer.json:9)"
    assert by_fqn["DoctrineMigrations\\Version2::up"]["role"] == "migration"
    assert report["roles"] == {"production": 1, "test": 1, "migration": 2, "generated": 0}
    # Clause 3: only production code is reviewed, counted or listed as uncovered.
    assert seen == ["App\\Repo::find"]
    for fqn in ("Tests\\RepoTest::testFind", "DoctrineMigrations\\Version1::getDescription",
                "DoctrineMigrations\\Version2::up"):
        assert by_fqn[fqn]["verdict"] is None and by_fqn[fqn]["evidence"][0]["kind"] == "role"
    assert {u["name"] for u in report["uncovered"] if u["kind"] == "symbol"} == {"App\\Repo::find"}
    assert sum(verdict_counts(report).values()) == 2  # the route and App\Repo::find


def test_code_roles_unavailable_impact_marks_only_production_not_covered(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    result = _run_static("pizza", check["check_id"], store=store, registry=registry,
                         impact=lambda *a: _mixed_impact_report("unavailable"), contracts=Contracts(),
                         evidence=lambda *a: (_role_collections(), {}))  # two-item evidence still works
    verdicts = {row["fqn"]: row["verdict"] for row in result["report"]["symbols"]}
    assert verdicts["App\\Repo::find"] == NOT_COVERED
    assert verdicts["Tests\\RepoTest::testFind"] is None


# --- Triage T4-T5: summary, attention and paged rows (clauses 7-12, F2-F3) ----------------------------

def _triage_report():
    from regression.model import new_report

    report = new_report("rc_1", "pizza", "rev_a", "rev_b")

    def symbol(fqn, path, verdict, role="production", change="modified", evidence=(), coverage=()):
        return {"fqn": fqn, "path": path, "line": 5, "change": change, "verdict": verdict, "role": role,
                "evidence": list(evidence), "coverage": list(coverage)}

    report["symbols"] = [
        symbol("App\\Pay::charge", "src/Pay.php", "suspected_regression", evidence=[{"kind": "equivalence"}]),
        symbol("App\\Pay::legacy", "src/Pay.php", "suspected_regression", change="removed",
               evidence=[{"kind": "static", "reason": "removed while still called"}]),
        symbol("App\\Cart::add", "src/Cart.php", "unchanged", coverage=["test"]),
        *[symbol(f"App\\Gen::m{i}", f"src/Gen{i:03}.php", "not_covered") for i in range(120)],
        symbol("Tests\\PayTest::testCharge", "tests/PayTest.php", None, role="test"),
        symbol("DoctrineMigrations\\V1::getDescription", "migrations/V1.php", None, role="migration"),
    ]
    report["roles"] = {"production": 123, "test": 1, "migration": 1, "generated": 0}
    report["routes"] = [
        {"method": "POST", "path": "/pay", "handler_path": "src/PayController.php", "handler_line": 9,
         "verdict": "suspected_regression", "coverage": [],
         "replay": {"probes": 2, "differing": 1, "differences": []}},
        {"method": "GET", "path": "/cart", "handler_path": "src/CartController.php", "handler_line": 4,
         "verdict": "unchanged", "coverage": ["test", "runtime"]},
    ]
    report["contract_changes"] = [{"severity": "breaking", "code": "x", "operation": "POST /pay", "message": "amount removed"},
                                  {"severity": "safe", "code": "y", "operation": "GET /a", "message": "added"}]
    report["static_rule_changes"] = {"state": "done", "counts": {"introduced": 2, "fixed": 1, "unchanged": 0},
                                     "introduced": [{"rule": "sqli", "severity": "ERROR", "file": "src/Pay.php", "line": 3,
                                                     "message": "SQL injection"},
                                                    {"rule": "style", "severity": "WARNING", "file": "src/A.php", "line": 1,
                                                     "message": "Style"}],
                                     "fixed": [{"rule": "old", "severity": "ERROR", "file": "src/B.php", "line": 2,
                                                "message": "Fixed"}]}
    report["package_changes"] = [{"name": "symfony/http-kernel", "from": "6.3.0", "to": "7.0.0", "change": "major", "dev": False},
                                 {"name": "phpunit/phpunit", "from": "9.0", "to": "10.0", "change": "major", "dev": True},
                                 {"name": "a/b", "from": "1.0.0", "to": "1.0.1", "change": "patch", "dev": False}]
    report["review"] = {"reviewed": 15, "skipped": 100, "reason": "budget"}
    report["impact"] = {"truncated": True, "coverage": "partial", "coverage_reasons": ["limit_nodes", "lsp_partial"]}
    report["coverage"] = "partial"
    report["uncovered"] = [{"kind": "route", "name": "POST /pay"}, {"kind": "symbol", "name": "App\\Gen::m0"}]
    return report


def test_summary_attention_and_review_counts(monkeypatch):
    from regression import summary as triage

    report = _triage_report()
    summary = triage.build_summary(report)
    # Clause 8: confirmed evidence first, then static facts, model judgments and runtime upgrades; dev packages never.
    assert [item["kind"] for item in summary["attention"]] == [
        "replay_difference", "breaking_contract", "rule_error", "removed_while_called", "suspected_regression",
        "package_upgrade"]
    assert summary["attention"][3]["title"] == "App\\Pay::legacy" and summary["attention"][3]["section"] == "symbols"
    assert not any("phpunit" in item["title"] for item in summary["attention"])
    # Clause 10: reviewed against the modified production symbols the reviewer could have taken.
    assert summary["review"] == {"reviewed": 15, "eligible": 122, "skipped": 100, "reason": "budget"}
    assert summary["impact"]["reasons"][0].startswith("The impact walk stopped at its node limit")
    assert summary["sections"]["symbols"] == 123 and summary["sections"]["support"] == 2
    assert summary["counts"]["suspected_regression"] == 3  # the route and two production symbols
    assert summary["size_warning"] is None and summary["roles_known"] and summary["notes"] == []
    # Clause 9: at most MAX_ATTENTION items, with the total.
    monkeypatch.setattr(triage, "MAX_ATTENTION", 2)
    capped = triage.build_summary(report)
    assert len(capped["attention"]) == 2 and capped["attention_total"] == 6
    # Clause 11: a large change carries a warning.
    monkeypatch.setattr(triage, "SIZE_WARNING_SYMBOLS", 100)
    assert "closer base revision" in triage.build_summary(report)["size_warning"]
    # Clause 7: the head has no row arrays and no rule finding lists.
    head = triage.check_head(report)
    assert not set(triage.ROW_KEYS) & set(head) and "introduced" not in head["static_rule_changes"]
    assert head["static_rule_changes"]["counts"]["introduced"] == 2


def test_summary_attention_and_review_counts_old_reports_count_everything_as_production():
    from regression.summary import build_summary

    report = _triage_report()
    del report["roles"]
    for row in report["symbols"]:
        row.pop("role")
    summary = build_summary(report)
    assert not summary["roles_known"] and summary["roles"]["production"] == len(report["symbols"])
    assert "run it again" in summary["notes"][0]


def test_rows_paged_and_filtered():
    import pytest as _pytest

    from regression.summary import RowsRequestError, rows

    report = _triage_report()
    first = rows(report, "symbols", limit=100)
    assert first["total"] == 123 and len(first["rows"]) == 100
    assert first["rows"][0]["fqn"].startswith("App\\Pay::")  # worst verdict first
    assert first["roles"] == {"production": 123, "test": 1, "migration": 1}
    assert len(rows(report, "symbols", offset=100, limit=100)["rows"]) == 23
    assert rows(report, "symbols", role="test")["rows"][0]["fqn"] == "Tests\\PayTest::testCharge"
    assert rows(report, "symbols", role="all")["total"] == 125
    unchanged = rows(report, "symbols", verdict="unchanged")
    assert [r["fqn"] for r in unchanged["rows"]] == ["App\\Cart::add"]
    assert unchanged["counts"] == {"suspected_regression": 2, "unchanged": 1, "not_covered": 120}
    assert rows(report, "symbols", coverage="test")["total"] == 1
    assert rows(report, "symbols", q="GEN01")["total"] == 10  # case-insensitive, name or path: Gen010-Gen019
    by_path = rows(report, "symbols", sort="path", limit=3)["rows"]
    assert [r["path"] for r in by_path] == ["src/Cart.php", "src/Gen000.php", "src/Gen001.php"]
    assert rows(report, "routes", coverage="none")["rows"][0]["path"] == "/pay"
    assert [r["state"] for r in rows(report, "rules")["rows"]] == ["introduced", "introduced", "fixed"]
    assert rows(report, "rules", verdict="fixed")["total"] == 1
    assert [r["name"] for r in rows(report, "packages")["rows"]] == ["symfony/http-kernel", "a/b", "phpunit/phpunit"]
    # Failure clause 2.
    for bad in ({"section": "uncovered"}, {"section": "routes", "limit": 101}, {"section": "routes", "role": "x"},
                {"section": "routes", "offset": -1}, {"section": "routes", "sort": "name"}):
        with _pytest.raises(RowsRequestError):
            rows(report, **bad)


def test_rows_paged_and_filtered_over_http(client):
    http_client, store, _calls = client
    check = store.create("pizza", "rev_a", "rev_b")
    store.save("pizza", check["check_id"], state="done", report=_triage_report())
    base = f"/projects/pizza/regression-checks/{check['check_id']}"
    read = http_client.get(base, headers=HEADERS).json()
    assert "symbols" not in read["report"] and read["summary"]["attention_total"] == 6
    page = http_client.get(f"{base}/rows", headers=HEADERS, params={"section": "symbols", "limit": 10, "offset": 10})
    assert page.status_code == 200 and page.json()["total"] == 123 and len(page.json()["rows"]) == 10
    assert http_client.get(f"{base}/rows", headers=HEADERS, params={"section": "nope"}).status_code == 422
    assert http_client.get(f"{base}/rows", headers=HEADERS, params={"section": "routes", "limit": 500}).status_code == 422
    assert http_client.get(f"/projects/pizza/regression-checks/rc_missing/rows", headers=HEADERS,
                           params={"section": "routes"}).status_code == 404


# --- Verification T1: working-tree candidates (agent-change-verification 1-2, F1-F2) -------------------

class _LineageRegistry:
    """Rows by revision id and by commit, with working-tree lineage like the snapshot registry."""

    def __init__(self):
        self.rows = {
            "rev_base": {**READY, "revision_id": "rev_base", "commit_sha": "a" * 40, "source_kind": "git"},
            "rev_child": {**READY, "revision_id": "rev_child", "commit_sha": "b" * 40, "source_kind": "git",
                          "parent_revision_id": "rev_base"},
            "rev_wt": {**READY, "revision_id": "rev_wt", "commit_sha": "a" * 40, "source_kind": "working_tree",
                       "base_commit_sha": "a" * 40, "dirty": True},
            "rev_wt_orphan": {**READY, "revision_id": "rev_wt_orphan", "commit_sha": "c" * 40,
                              "source_kind": "working_tree", "base_commit_sha": "c" * 40},
            "rev_lonely": {**READY, "revision_id": "rev_lonely", "commit_sha": "d" * 40, "source_kind": "git"},
        }

    def get_by_revision_id(self, project_id, revision_id):
        row = self.rows.get(revision_id) if project_id == "pizza" else None
        return dict(row) if row else None

    def get(self, project_id, commit_sha):
        for row in self.rows.values():
            if row["commit_sha"] == commit_sha and row.get("source_kind") == "git":
                return dict(row)
        return {"state": "awaiting_source", "commit_sha": commit_sha}


def test_working_tree_candidate_accepted_and_never_a_base():
    registry = _LineageRegistry()
    base, candidate = service.resolve_pair("pizza", "rev_base", "rev_wt", registry)
    assert base["revision_id"] == "rev_base" and candidate["source_kind"] == "working_tree"
    with pytest.raises(RegressionRequestError, match="working tree cannot be the base"):
        service.resolve_pair("pizza", "rev_wt", "rev_child", registry)


def test_working_tree_candidate_default_base_follows_lineage():
    registry = _LineageRegistry()
    assert service.default_base("pizza", "rev_wt", registry) == "rev_base"  # the commit it started from
    assert service.default_base("pizza", "rev_child", registry) == "rev_base"  # a commit's parent revision
    for orphan in ("rev_wt_orphan", "rev_lonely"):  # base commit never indexed / no parent
        with pytest.raises(RegressionUnavailable, match="base_unknown"):
            service.default_base("pizza", orphan, registry)
    with pytest.raises(RegressionUnavailable):
        service.default_base("other", "rev_wt", registry)  # another project's revision is never found


def test_working_tree_candidate_symbols_come_from_its_own_reference(monkeypatch):
    import telemetry.runtime as runtime
    import telemetry.snapshot as snapshot
    from code_quality.rule_code import load_revision

    asked = []
    monkeypatch.setattr(runtime, "snapshot_definitions", lambda project, ref: asked.append(ref) or [])
    monkeypatch.setattr(snapshot, "runtime_reference", lambda project, row: "wt_" + "e" * 64)
    monkeypatch.setattr(snapshot, "source_reference", lambda row: "wt_" + "e" * 64)

    class Registry_:
        def get_by_revision_id(self, project_id, revision_id):
            return {**_LineageRegistry().rows["rev_wt"]}

        def archive_key(self, project_id, ref):
            return "key"

    load_revision("pizza", "rev_wt", registry=Registry_())
    assert asked == ["wt_" + "e" * 64]  # not the base commit in the row's metadata


# --- Verification T2: provenance (agent-change-verification 17-19) -------------------------------------

def _scan(content_hash="h1"):
    return lambda *_: {"state": "done", "engine": "semgrep 1.99.0", "builtin_rules": "builtin-7",
                       "rule_packs": [{"rule_id": "r2", "title": "B", "scope": "project", "content_hash": "h2"},
                                      {"rule_id": "r1", "title": "A", "scope": "user", "content_hash": content_hash}],
                       "counts": {"introduced": 0, "fixed": 0, "unchanged": 0}, "introduced": [], "fixed": []}


def test_provenance_records_inputs_and_unknowns(tmp_path):
    from release.gate import POLICY_VERSION

    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    note = {"provider": "vendor", "version_or_ref": "11.2.0", "path_or_url": "vendor/x/UPGRADE.md", "section": "s"}
    upgrades = lambda *_: [{"name": "x/y", "from": "1", "to": "2", "change": "major", "dev": False,
                            "notes": {"excerpts": [note]}}]
    saved = _run_static("pizza", check["check_id"], store=store, registry=registry, impact=lambda *a: _impact_report(),
                        contracts=Contracts(), rule_scan=_scan(), upgrades=upgrades,
                        evidence=lambda *a: (_role_collections(), {}, ""))
    provenance = saved["report"]["provenance"]
    assert provenance["base"] == {"revision_id": "rev_a", "kind": "commit", "commit_sha": "c" * 40}
    assert provenance["candidate"]["revision_id"] == "rev_b" and provenance["policy_version"] == POLICY_VERSION
    assert provenance["rules"]["engine"] == "semgrep 1.99.0" and provenance["rules"]["builtin_rules"] == "builtin-7"
    assert [p["rule_id"] for p in provenance["rules"]["packs"]] == ["r1", "r2"]  # sorted, so order never matters
    assert provenance["knowledge"] == [{"package": "x/y", "provider": "vendor", "version_or_ref": "11.2.0",
                                        "source": "vendor/x/UPGRADE.md"}]
    assert provenance["analyzers"]["equivalence_models"] == ["none"]  # a review ran (stub) and judged nothing
    assert provenance["plugins"]["providers"] == {"code_roles": []}
    # Clause 18: what could not be learned is written, never omitted.
    bare = _run_static("pizza", create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)["check_id"],
                       store=store, registry=registry, impact=lambda *a: _impact_report(), contracts=Contracts(),
                       rule_scan=lambda *_: {"state": "unavailable", "reason": "no semgrep"}, reviewer=lambda *_: None)
    assert bare["report"]["provenance"]["rules"] == {"state": "unavailable", "reason": "no semgrep"}
    assert bare["report"]["provenance"]["plugins"]["detected"] == "unknown"
    assert bare["report"]["provenance"]["analyzers"]["equivalence_models"] == ["unknown"]


def test_provenance_fingerprint_is_stable_and_input_sensitive(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()

    def run(content_hash):
        check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
        return _run_static("pizza", check["check_id"], store=store, registry=registry,
                           impact=lambda *a: _impact_report(), contracts=Contracts(),
                           rule_scan=_scan(content_hash))["report"]["provenance"]

    first, again, edited = run("h1"), run("h1"), run("h1-edited")
    assert first["fingerprint"] == again["fingerprint"]  # created_at differs; the fingerprint does not
    assert first["fingerprint"] != edited["fingerprint"]  # an edited rule pack is a different input


def test_provenance_working_tree_candidate_records_its_tree_signature(monkeypatch):
    import telemetry.snapshot as snapshot
    from regression.provenance import build

    monkeypatch.setattr(snapshot, "runtime_reference", lambda project, row: "wt_" + "f" * 64)
    wt = {"revision_id": "rev_wt", "source_kind": "working_tree", "base_commit_sha": "a" * 40, "commit_sha": "a" * 40}
    side = build("pizza", {}, {"revision_id": "rev_a", "commit_sha": "a" * 40}, wt, {})["candidate"]
    assert side == {"revision_id": "rev_wt", "kind": "working_tree", "tree_signature": "wt_" + "f" * 64,
                    "base_commit_sha": "a" * 40}


def test_new_packages_lists_added_runtime_packages(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    rows = [{"name": "acme/pay", "from": None, "to": "2.1.0", "change": "added", "dev": False, "ecosystem": "composer"},
            {"name": "acme/fake", "from": None, "to": "1.0.0", "change": "added", "dev": True, "ecosystem": "composer"},
            {"name": "acme/old", "from": "1.0.0", "to": "1.1.0", "change": "minor", "dev": False, "ecosystem": "composer"}]
    report = _run_static("pizza", check["check_id"], store=store, registry=registry, impact=lambda *a: _impact_report(),
                         contracts=Contracts(), upgrades=lambda *_: rows)["report"]
    assert report["new_packages"] == [{"name": "acme/pay", "to": "2.1.0", "ecosystem": "composer"}]


def test_partly_provided_capability_names_its_providers():
    from regression.coverage import partial_from

    class Partly(_Collection):
        def coverage(self):
            return {**super().coverage(), "providers": ["laravel"]}

    gap = [{"framework": "vue", "reason": "The vue plugin does not provide code_roles."}]
    [row] = partial_from({"code_roles": Partly("code_roles", status="partial", gaps=gap, detected=("laravel", "vue"))})
    assert row["affects"] == "provided by laravel; other detected frameworks add nothing"
    assert row["reasons"] == ["The vue plugin does not provide code_roles."]
