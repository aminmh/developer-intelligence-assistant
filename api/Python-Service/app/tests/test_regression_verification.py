"""Agent change verification: @.archcore/regression/agent-change-verification.spec.md."""

from __future__ import annotations

import pytest

from regression import verification
from regression.model import new_report
from regression.service import RegressionRequestError, RegressionUnavailable
from regression.store import RegressionStore

READY = {"state": "ready"}


class Registry:
    def __init__(self, gone=()):
        self.gone = set(gone)
        self.rows = {
            "rev_base": {**READY, "revision_id": "rev_base", "commit_sha": "a" * 40, "source_kind": "git"},
            "rev_wt": {**READY, "revision_id": "rev_wt", "commit_sha": "a" * 40, "source_kind": "working_tree",
                       "base_commit_sha": "a" * 40},
            "rev_busy": {"state": "indexing", "revision_id": "rev_busy", "commit_sha": "b" * 40, "source_kind": "git"},
            "rev_orphan": {**READY, "revision_id": "rev_orphan", "commit_sha": "c" * 40, "source_kind": "working_tree",
                           "base_commit_sha": "c" * 40},
        }

    def get_by_revision_id(self, project_id, revision_id):
        if project_id != "pizza" or revision_id in self.gone:
            return None
        row = self.rows.get(revision_id)
        return dict(row) if row else None

    def get(self, project_id, commit_sha):
        for row in self.rows.values():
            if row["commit_sha"] == commit_sha and row["source_kind"] == "git":
                return dict(row)
        return {"state": "awaiting_source"}

    def latest_ready(self, project_id, kinds):
        rows = [r for r in self.rows.values() if r["source_kind"] in kinds and r["state"] == "ready"
                and r["revision_id"] not in self.gone and r["revision_id"] != "rev_orphan"]
        return dict(rows[0]) if rows and project_id == "pizza" else None


class Starter:
    def __init__(self):
        self.calls = []

    def __call__(self, project_id, base, candidate, *, created_by=None, store=None):
        self.calls.append((project_id, base, candidate))
        return store.create(project_id, base, candidate, created_by)


def _report(check_id, **fields):
    report = new_report(check_id, "pizza", "rev_base", "rev_wt")
    report["static_rule_changes"] = {"state": "done", "introduced": [], "fixed": [],
                                     "counts": {"introduced": 0, "fixed": 0, "unchanged": 0}}
    report["provenance"] = {"version": "1", "fingerprint": "f" * 64}
    report.update(fields)
    return report


@pytest.fixture
def env(tmp_path):
    return RegressionStore(tmp_path / "r.sqlite"), Registry(), Starter()


def _create(env, **kwargs):
    store, registry, start = env
    return verification.create("pizza", kwargs.pop("candidate", "rev_wt"), store=store, registry=registry,
                               start=start, **kwargs)


def _finish(env, result, **fields):
    store = env[0]
    store.save("pizza", result["check_id"], state="done", report=_report(result["check_id"], **fields))
    return verification.read("pizza", result["verification_id"], store=store, registry=env[1])


# --- T3: clauses 1-8, 19, F1-F3, F5 ---------------------------------------------------------------

def test_verdict_starts_a_missing_check_and_reuses_it(env):
    first = _create(env)
    # Clauses 2 and 4: the working tree's base commit is the base, and a check is started.
    assert env[2].calls == [("pizza", "rev_base", "rev_wt")]
    assert (first["state"], first["verdict"], first["reasons"]) == ("pending", "incomplete", ["check_running"])
    # Clause 3: a second verification of the same pair reuses that check.
    second = _create(env, intent={"summary": "again"})
    assert len(env[2].calls) == 1 and second["check_id"] == first["check_id"]
    assert second["verification_id"] != first["verification_id"]


def test_verdict_rules(env):
    def verdict(**fields):
        return _finish(env, _create(env, candidate="rev_wt", base_revision_id="rev_base"), **fields)

    clean = verdict()
    assert (clean["verdict"], clean["reasons"]) == ("pass", ["no_blocking_findings"])
    # Clause 8: a pass still names what was not verified (no replay, no Sentry).
    assert {row["name"] for row in clean["unverified"]} == {"boundaries", "replay", "runtime", "tests", "test_changes",
                                                         "frontend"}
    assert clean["tests"]["state"] == "not_run" and clean["provenance"]["fingerprint"] == "f" * 64

    breaking = verdict(contract_changes=[{"severity": "breaking", "code": "removed", "operation": "GET /a",
                                          "pointer": "/x", "message": "x removed", "source_id": "s"}])
    assert breaking["verdict"] == "block" and breaking["reasons"][0] == "blocking_findings"
    risky = verdict(contract_changes=[{"severity": "risky", "code": "nullable", "operation": "GET /a",
                                       "pointer": "/y", "message": "y nullable", "source_id": "s"}])
    assert risky["verdict"] == "attention"
    assert verdict(coverage="unavailable")["reasons"][0] == "impact_unavailable"
    assert verdict(static_rule_changes={"state": "unavailable", "reason": "x"})["reasons"][0] == "static_rules_unavailable"


def test_verdict_failed_check_is_incomplete(env):
    created = _create(env)
    env[0].save("pizza", created["check_id"], state="failed", error="impact exploded")
    read = verification.read("pizza", created["verification_id"], store=env[0], registry=env[1])
    assert (read["verdict"], read["reasons"][0], read["error"]) == ("incomplete", "check_failed", "impact exploded")


def test_verdict_is_stable_across_reads(env):
    created = _create(env)
    contract = [{"severity": "risky", "code": "c", "operation": "GET /a", "pointer": "/p", "message": "m",
                 "source_id": "s"}]
    first = _finish(env, created, contract_changes=contract)
    again = verification.read("pizza", created["verification_id"], store=env[0], registry=env[1])
    assert [f["finding_id"] for f in first["findings"]] == [f["finding_id"] for f in again["findings"]]
    assert first["verdict"] == again["verdict"]


def test_verdict_superseded_candidate_keeps_its_report(env):
    created = _create(env)
    _finish(env, created)
    gone = Registry(gone={"rev_wt"})
    read = verification.read("pizza", created["verification_id"], store=env[0], registry=gone)
    assert read["verdict"] == "pass" and "candidate_superseded" in read["reasons"]


def test_verdict_refuses_before_starting(env):
    with pytest.raises(RegressionUnavailable, match="not ready"):
        _create(env, candidate="rev_busy", base_revision_id="rev_base")
    with pytest.raises(RegressionUnavailable, match="base_unknown"):
        _create(env, candidate="rev_orphan")
    with pytest.raises(RegressionRequestError, match="working tree cannot be the base"):
        _create(env, candidate="rev_base", base_revision_id="rev_wt")
    assert env[2].calls == []


# --- T4: clauses 9-11 -----------------------------------------------------------------------------

def _symbol(fqn, path):
    return {"fqn": fqn, "path": path, "line": 3, "change": "modified", "verdict": "unchanged", "role": "production",
            "evidence": []}


def test_intent_contract_none_blocks_any_contract_change(env):
    created = _create(env, intent={"contract": "none"})
    safe = [{"severity": "safe", "code": "operation_added", "operation": "GET /new", "pointer": "", "message": "added",
             "source_id": "s"}]
    read = _finish(env, created, contract_changes=safe)
    assert read["verdict"] == "block"
    [finding] = [f for f in read["findings"] if f["category"] == "intent"]
    assert finding["effect"] == "blocks" and "contract 'none'" in finding["summary"]
    assert finding["evidence"][0]["operation"] == "GET /new"


def test_intent_additive_allows_risky_but_not_breaking(env):
    risky = [{"severity": "risky", "code": "r", "operation": "GET /a", "pointer": "/p", "message": "m", "source_id": "s"}]
    read = _finish(env, _create(env, intent={"contract": "additive"}), contract_changes=risky)
    assert read["verdict"] == "attention" and not [f for f in read["findings"] if f["category"] == "intent"]
    breaking = [{**risky[0], "severity": "breaking"}]
    read = _finish(env, _create(env, intent={"contract": "additive"}), contract_changes=breaking)
    assert [f["effect"] for f in read["findings"] if f["category"] == "intent"] == ["blocks"]


def test_intent_lists_changes_outside_declared_paths_and_symbols(env):
    created = _create(env, intent={"paths": ["./src/Order/"], "symbols": ["\\App\\Pay::charge"]})
    symbols = [_symbol("App\\Order\\Total::sum", "src/Order/Total.php"), _symbol("App\\Pay::charge", "src/Pay.php"),
               _symbol("App\\Mail::send", "src/Mail.php"),
               {**_symbol("Tests\\MailTest::testSend", "tests/MailTest.php"), "role": "test"}]
    read = _finish(env, created, symbols=symbols)
    assert [o["fqn"] for o in read["scope"]["outside_intent"]] == ["App\\Mail::send"]  # test code never counts
    [note] = [f for f in read["findings"] if f["category"] == "intent"]
    assert note["effect"] == "advisory" and read["verdict"] == "pass"
    assert read["intent"] == {"paths": ["src/Order/"], "symbols": ["App\\Pay::charge"]}


def test_intent_validation(env):
    for bad, message in (({"contract": "maybe"}, "intent.contract"), ({"paths": "src"}, "intent.paths"),
                         ({"colour": 1}, "Unknown intent fields"), ([1], "intent must be an object"),
                         ({"symbols": ["x"] * 201}, "at most")):
        with pytest.raises(RegressionRequestError, match=message):
            verification.normalize_intent(bad)


# --- T5: HTTP routes ------------------------------------------------------------------------------

SECRET = "s" * 40
HEADERS = {"x-internal-secret": SECRET, "x-user-id": "u1"}


def test_routes_create_and_read_verifications(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from regression import http, service

    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    store = RegressionStore(tmp_path / "r.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(http, "_authorize", lambda request, project_id: "u1")
    monkeypatch.setattr(service, "_registry", lambda: Registry())
    started = Starter()
    monkeypatch.setattr(http, "start_static", started)
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app)

    created = client.post("/projects/pizza/verifications", headers=HEADERS,
                          json={"candidate_revision_id": "rev_wt", "intent": {"contract": "none"}})
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["verdict"] == "incomplete" and body["base_revision_id"] == "rev_base"
    assert started.calls == [("pizza", "rev_base", "rev_wt")]
    store.save("pizza", body["check_id"], state="done", report=_report(body["check_id"]))
    read = client.get(f"/projects/pizza/verifications/{body['verification_id']}", headers=HEADERS)
    assert read.status_code == 200 and read.json()["verdict"] == "pass"
    assert read.json()["intent"] == {"contract": "none"}

    assert client.post("/projects/pizza/verifications", headers=HEADERS,
                       json={"candidate_revision_id": "rev_wt", "intent": {"contract": "?"}}).status_code == 422
    assert client.post("/projects/pizza/verifications", headers=HEADERS,
                       json={"candidate_revision_id": "rev_orphan"}).status_code == 409
    assert client.get("/projects/pizza/verifications/ver_missing", headers=HEADERS).status_code == 404
    assert client.get(f"/projects/other/verifications/{body['verification_id']}", headers=HEADERS).status_code == 404


def test_verdict_candidate_shortcuts(env):
    store, registry, start = env
    by_tree = verification.create("pizza", "working_tree", store=store, registry=registry, start=start)
    assert by_tree["candidate_revision_id"] == "rev_wt"
    by_commit = verification.resolve_candidate("pizza", "a" * 40, registry)
    assert by_commit == "rev_base"
    with pytest.raises(RegressionUnavailable, match="candidate_not_indexed"):
        verification.resolve_candidate("pizza", "e" * 40, registry)
    with pytest.raises(RegressionUnavailable, match="no_working_tree"):
        verification.resolve_candidate("other", "working_tree", registry)


# --- Phase 3: predictions (clause 12) and the new routes ------------------------------------------

def test_prediction_from_paths_and_untouched_dependents(env, monkeypatch):
    from regression import predictions

    store, registry, start = env

    class Revision:
        definitions = {"s1": {"name": "App\\Order::total", "file": "src/Order.php", "line": 3},
                       "s2": {"name": "App\\Order::tax", "file": "src/Order.php", "line": 9},
                       "s3": {"name": "App\\Mail::send", "file": "src/Mail.php", "line": 1}}

    asked = []

    def impact(project_id, revision_id, args):
        asked.append((revision_id, args))
        return {"coverage": "complete", "impacted": [
            {"fqn": "App\\Cart::sum", "path": "src/Cart.php", "line": 4, "depth": 1, "via": ["App\\Cart::sum", "App\\Order::total"]},
            {"fqn": "App\\Invoice::print", "path": "src/Invoice.php", "line": 7, "depth": 2, "via": []},
            {"fqn": "Tests\\OrderTest::testTotal", "path": "tests/OrderTest.php", "test": True,
             "via": ["Tests\\OrderTest::testTotal", "App\\Invoice::print"]}],
            "routes": [{"method": "GET", "path": "/cart", "fqn": "App\\Cart::show"}],
            "tests": [{"fqn": "Tests\\OrderTest::testTotal", "path": "tests/OrderTest.php", "line": 2}]}

    prediction = verification.create_prediction(
        "pizza", "working_tree", paths=["src/Order.php"], store=store, registry=registry,
        predict=lambda p, r, **kw: predictions.predict(p, r, impact=impact, load=lambda *_: Revision(), **kw))
    assert asked == [("rev_wt", {"symbols": ["App\\Order::tax", "App\\Order::total"]})]
    assert prediction["prediction_id"].startswith("prd_") and prediction["routes"][0]["path"] == "/cart"

    created = _create(env, intent={"prediction_id": prediction["prediction_id"]})
    actual = {"impacted": [{"fqn": "Tests\\OrderTest::testTotal", "test": True,
                            "via": ["Tests\\OrderTest::testTotal", "App\\Invoice::print"]}],
              "symbols": [_symbol("App\\Order::total", "src/Order.php")]}
    read = _finish(env, created, **actual)
    # App\Invoice::print is reached by a test in the actual check, so only App\Cart::sum is left to check.
    assert [u["fqn"] for u in read["scope"]["predicted_untouched"]] == ["App\\Cart::sum"]
    assert [f["effect"] for f in read["findings"] if f["category"] == "prediction"] == ["advisory"]

    unknown = _create(env, intent={"prediction_id": "prd_missing"})
    assert "prediction_unknown" in unknown["reasons"]
    with pytest.raises(RegressionRequestError, match="none were found"):
        verification.create_prediction("pizza", "rev_base", paths=["nowhere/"], store=store, registry=registry,
                                       predict=lambda p, r, **kw: predictions.predict(
                                           p, r, impact=impact, load=lambda *_: Revision(), **kw))


def test_routes_predictions_and_test_results(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from regression import http, service

    store = RegressionStore(tmp_path / "r.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(http, "_authorize", lambda request, project_id: "u1")
    monkeypatch.setattr(service, "_registry", lambda: Registry())
    monkeypatch.setattr(verification, "create_prediction", lambda project_id, revision, **kw: {
        "prediction_id": "prd_x", "revision": revision, "symbols": kw["symbols"]})
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app)
    made = client.post("/projects/pizza/impact-predictions", json={"symbols": ["App\\A::b"]})
    assert made.status_code == 201 and made.json()["symbols"] == ["App\\A::b"]

    check = store.create("pizza", "rev_base", "rev_wt")
    store.save("pizza", check["check_id"], state="done", report=_report(check["check_id"]))
    row = store.create_verification("pizza", check["check_id"], "rev_base", "rev_wt", {}, "u1")
    url = f"/projects/pizza/verifications/{row['verification_id']}/test-results"
    ok = client.post(url, json={"junit_xml": '<testsuite><testcase classname="A" name="t"/></testsuite>'})
    assert ok.status_code == 200 and ok.json()["tests"]["state"] == "passed"
    assert client.post(url, json={"junit_xml": "<nope"}).status_code == 422
    assert client.post("/projects/pizza/verifications/ver_missing/test-results",
                       json={"junit_xml": '<testsuite><testcase name="t"/></testsuite>'}).status_code == 404


def test_prediction_paths_match_below_the_archive_folder():
    from regression.predictions import _under

    assert _under("pizza-builder-demo/app/Models/Pizza.php", "app/Models/")
    assert _under("app/Models/Pizza.php", "app/Models")
    assert _under("pizza-builder-demo/app/Models/Pizza.php", "app/Models/Pizza.php")
    assert not _under("app/ModelsLegacy/Old.php", "app/Models/")
    assert not _under("src/app/Modelsx/A.php", "app/Models")
