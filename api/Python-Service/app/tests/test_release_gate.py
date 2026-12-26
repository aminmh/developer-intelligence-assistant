"""Release gate: findings and outcome from a regression check report.

Contract: .archcore/release/release-readiness-gate.spec.md
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import pytest

from regression.model import CHANGED_EXPECTED, JUDGMENT_LABEL, NOT_COVERED, SUSPECTED_REGRESSION, new_report
from regression.findings import POLICY_VERSION, findings_from_report
from release.gate import evaluate
from release.store import ReleaseStore

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    return ReleaseStore(tmp_path / "release.sqlite")


def _report() -> dict:
    report = new_report("chk_1", "pizza", "rev_" + "1" * 32, "rev_" + "2" * 32)
    report["contract_changes"] = [
        {"severity": "breaking", "code": "response_property_removed", "operation": "GET /orders/{id}",
         "pointer": "/responses/200/paymentStatus", "message": "paymentStatus was removed.", "source_id": "src_1"},
        {"severity": "risky", "code": "response_property_nullable", "operation": "GET /orders/{id}",
         "pointer": "/responses/200/total", "message": "total may be null.", "source_id": "src_1"},
        {"severity": "safe", "code": "operation_added", "operation": "GET /vets", "pointer": "", "message": "Added.",
         "source_id": "src_1"},
    ]
    report["static_rule_changes"] = {"state": "done", "blocking": 1, "introduced": [
        {"rule": "php.sqli", "severity": "ERROR", "file": "app/Order.php", "line": 12, "message": "SQL injection."},
        {"rule": "php.style", "severity": "WARNING", "file": "app/Order.php", "line": 20, "message": "Style."},
    ]}
    report["routes"] = [
        {"method": "GET", "path": "/orders/{id}", "verdict": SUSPECTED_REGRESSION, "handler_path": "app/Http/Order.php",
         "handler_line": 30, "replay": {"probes": 2, "differing": 1,
                                        "differences": [{"path": "/orders/1", "differences": [{"path": "$.total"}]}]}},
        {"method": "POST", "path": "/orders", "verdict": SUSPECTED_REGRESSION, "handler_path": "app/Http/Order.php",
         "handler_line": 50},
        {"method": "GET", "path": "/health", "verdict": CHANGED_EXPECTED},
    ]
    report["replay_other"] = [{"method": "GET", "path": "/legacy", "equal": False, "verdict": SUSPECTED_REGRESSION,
                               "differences": [{"path": "$.id"}]}]
    report["symbols"] = [
        {"fqn": "App\\Order::total", "path": "app/Order.php", "line": 40, "change": "changed",
         "verdict": SUSPECTED_REGRESSION, "canonical_symbol_id": "sym_total",
         "evidence": [{"kind": "equivalence", "label": JUDGMENT_LABEL, "model_verdict": "different"}],
         "sentry_errors": {"issues": 3, "events": 41, "last_seen": "2026-11-29T10:00:00Z", "issue_ids": ["9"]}},
        {"fqn": "App\\Order::legacy", "path": "app/Order.php", "line": 70, "change": "removed",
         "verdict": SUSPECTED_REGRESSION, "evidence": [{"kind": "static", "reason": "removed while still called"}]},
    ]
    report["uncovered"] = [{"kind": "symbol", "name": "App\\Order::tax", "path": "app/Order.php", "line": 90,
                            "verdict": NOT_COVERED, "reason": "no_dynamic_evidence"}]
    return report


def _by(findings, category, key):
    return [f for f in findings if f["category"] == category and key in f["summary"]]


def test_gate_skips_non_production_symbols():
    """Triage clause 4: test, migration and generated code never becomes a release finding."""
    report = _report()
    report["symbols"].append({"fqn": "DoctrineMigrations\\Version1::getDescription", "path": "migrations/Version1.php",
                              "line": 12, "change": "modified", "role": "migration", "verdict": SUSPECTED_REGRESSION,
                              "sentry_errors": {"issues": 1, "events": 1, "last_seen": None, "issue_ids": ["1"]}})
    findings = findings_from_report(report)
    assert not [f for f in findings if "DoctrineMigrations" in f["summary"]]
    assert _by(findings, "equivalence", "App\\Order::total")  # rows without a role still count as production


def test_finding_effects_by_source():
    findings = findings_from_report(_report())

    # Clause 7: a breaking contract change is a confirmed blocker that blocks.
    [breaking] = _by(findings, "api_compatibility", "paymentStatus")
    assert (breaking["severity"], breaking["confidence"], breaking["effect"]) == ("blocker", "confirmed", "blocks")
    assert breaking["evidence"][0]["type"] == "contract_diff"

    # Clause 10: a risky contract change is probable and needs acceptance; safe changes add nothing.
    [risky] = _by(findings, "api_compatibility", "total may be null")
    assert (risky["confidence"], risky["effect"]) == ("probable", "needs_acceptance")
    assert not _by(findings, "api_compatibility", "Added.")

    # Clause 8: only introduced Semgrep findings of blocking severity block; the rest are advisory.
    [sqli] = _by(findings, "static_rules", "php.sqli")
    assert (sqli["confidence"], sqli["effect"]) == ("confirmed", "blocks")
    [style] = _by(findings, "static_rules", "php.style")
    assert style["effect"] == "advisory"

    # Clause 9: a route whose replay differed is confirmed, high, needs acceptance — inside or outside the report's routes.
    [replayed] = _by(findings, "replay", "GET /orders/{id}")
    assert (replayed["severity"], replayed["confidence"], replayed["effect"]) == ("high", "confirmed", "needs_acceptance")
    [other] = _by(findings, "replay", "GET /legacy")
    assert other["effect"] == "needs_acceptance"

    # Clause 11: a regression judged without replay, a model verdict and Sentry history are advisory only.
    [judged_route] = _by(findings, "equivalence", "POST /orders")
    assert judged_route["effect"] == "advisory"
    [judged_symbol] = _by(findings, "equivalence", "App\\Order::total")
    assert (judged_symbol["confidence"], judged_symbol["effect"]) == ("probable", "advisory")
    assert judged_symbol["evidence"][0]["type"] == "symbol_verdict"
    assert JUDGMENT_LABEL in [e.get("label") for e in judged_symbol["evidence"]]
    [removed] = _by(findings, "equivalence", "App\\Order::legacy")
    assert removed["effect"] == "advisory"
    [runtime] = _by(findings, "runtime", "App\\Order::total")
    assert runtime["effect"] == "advisory" and runtime["evidence"][0]["issue_ids"] == ["9"]

    # Clause 12: uncovered code is an unknown, advisory finding.
    [uncovered] = _by(findings, "coverage", "App\\Order::tax")
    assert (uncovered["confidence"], uncovered["effect"]) == ("unknown", "advisory")

    # Unchanged-in-kind evidence adds nothing; every finding is identified and cites evidence.
    assert not [f for f in findings if "/health" in f["summary"]]
    assert all(f["finding_id"].startswith("fnd_") and f["evidence"] for f in findings)
    assert len({f["finding_id"] for f in findings}) == len(findings)
    assert [f["effect"] for f in findings][:2] == ["blocks", "blocks"]  # most severe first


# --- outcome, check statuses and stability (T4) ------------------------------------------------------

def _check(report: dict, state: str = "done", error: str | None = None) -> dict:
    return {"check_id": report["check_id"], "project_id": "pizza", "state": state, "error": error,
            "base_revision_id": report["base_revision_id"], "candidate_revision_id": report["candidate_revision_id"],
            "report": report}


def _replayed(report: dict) -> dict:
    report["tier"] = "replay"
    report["sentry"] = {"available": True, "window_days": 14, "symbols_with_errors": 1}
    return report


def _clean() -> dict:
    report = _replayed(new_report("chk_1", "pizza", "rev_" + "1" * 32, "rev_" + "2" * 32))
    report["static_rule_changes"] = {"state": "done", "blocking": 0, "introduced": []}
    return report


def _without_blockers(report: dict) -> dict:
    report["contract_changes"] = [c for c in report["contract_changes"] if c["severity"] != "breaking"]
    report["static_rule_changes"]["introduced"] = [r for r in report["static_rule_changes"]["introduced"]
                                                   if r["severity"] != "ERROR"]
    return report


def _status(gate: dict) -> dict:
    return {c["name"]: c["status"] for c in gate["checks"]}


def test_outcome_rules_and_expiry(store):
    # Clause 13: any finding with effect `blocks` blocks, whatever else is accepted.
    full = _replayed(_report())
    gate = evaluate(_check(full), store=store, now=NOW)
    assert (gate["outcome"], gate["reason"]) == ("block", "blocking_findings")
    replay_id = _by(gate["findings"], "replay", "GET /orders/{id}")[0]["finding_id"]
    store.accept("pizza", "chk_1", replay_id, user="user-1", reason="Total rounding is intended.", now=NOW)
    gate = evaluate(_check(full), store=store, now=NOW)
    assert gate["outcome"] == "block"
    assert gate["findings"][0]["effect"] == "blocks" and gate["findings"][0]["evidence"][0]["type"] == "contract_diff"

    # Clause 14: nothing blocks, some needs_acceptance finding is unaccepted -> conditional.
    report = _without_blockers(_replayed(_report()))
    gate = evaluate(_check(report), store=store, now=NOW)
    assert (gate["outcome"], gate["reason"]) == ("conditional", "awaiting_acceptance")
    pending = [f for f in gate["findings"] if f["effect"] == "needs_acceptance"]
    assert len(pending) == 3
    assert [f["finding_id"] for f in pending if f["acceptance"]] == [replay_id]  # accepted above, same check

    # Clause 15: every needs_acceptance finding accepted -> pass, with the acceptances listed.
    for finding in pending:
        store.accept("pizza", "chk_1", finding["finding_id"], user="user-1", reason="Reviewed.", now=NOW)
    gate = evaluate(_check(report), store=store, now=NOW)
    assert (gate["outcome"], gate["reason"]) == ("pass", "accepted")
    assert sorted(a["finding_id"] for a in gate["acceptances"]) == sorted(f["finding_id"] for f in pending)
    assert all(f["acceptance"]["user"] == "user-1" for f in gate["findings"] if f["effect"] == "needs_acceptance")

    # F7: an expired acceptance does not count.
    later = evaluate(_check(report), store=store, now=NOW + timedelta(days=15))
    assert later["outcome"] == "conditional" and later["acceptances"] == []

    # Advisory findings alone never stop a pass; nothing to accept means no acceptances.
    advisory = _clean()
    advisory["uncovered"] = _report()["uncovered"]
    gate = evaluate(_check(advisory), store=store, now=NOW)
    assert (gate["outcome"], gate["reason"], gate["acceptances"]) == ("pass", "no_blocking_findings", [])


def test_check_statuses_and_incomplete(store):
    # Clause 18: every check is listed with a status, and every non-passed status has a reason.
    gate = evaluate(_check(_replayed(_report())), store=store, now=NOW)
    assert [c["name"] for c in gate["checks"]] == ["impact", "contracts", "static_rules", "boundaries", "replay",
                                                   "runtime", "frontend", "tests"]
    assert _status(gate) == {"impact": "passed", "contracts": "failed", "static_rules": "failed",
                             "boundaries": "skipped", "replay": "failed", "runtime": "passed", "frontend": "skipped", "tests": "skipped"}
    assert all(c["reason"] for c in gate["checks"] if c["status"] != "passed")

    # A static-only check skips replay.
    static = _clean()
    static["tier"] = "static"
    gate = evaluate(_check(static), store=store, now=NOW)
    assert _status(gate)["replay"] == "skipped" and gate["outcome"] == "pass"

    # F4: a failed or unfinished check, or impact coverage unavailable, is incomplete — never a pass.
    failed = evaluate(_check(_clean(), state="failed", error="RegressionUnavailable: no graph"), store=store, now=NOW)
    assert (failed["outcome"], failed["reason"], failed["findings"]) == ("incomplete", "check_failed", [])
    assert all(c["status"] == "unavailable" and c["reason"] for c in failed["checks"])
    running = evaluate(_check(_clean(), state="running"), store=store, now=NOW)
    assert (running["outcome"], running["reason"]) == ("incomplete", "check_running")
    blind = _clean()
    blind["coverage"] = "unavailable"
    gate = evaluate(_check(blind), store=store, now=NOW)
    assert (gate["outcome"], gate["reason"], _status(gate)["impact"]) == ("incomplete", "impact_unavailable", "unavailable")

    # F5: partial coverage marks impact unavailable; the outcome comes from the rest.
    partial = _clean()
    partial["coverage"] = "partial"
    partial["impact"] = {"truncated": True, "coverage": "partial", "coverage_reasons": ["node limit reached"]}
    gate = evaluate(_check(partial), store=store, now=NOW)
    assert (_status(gate)["impact"], gate["outcome"]) == ("unavailable", "pass")
    assert "node limit reached" in [c for c in gate["checks"] if c["name"] == "impact"][0]["reason"]
    partial["contract_changes"] = _report()["contract_changes"][:1]
    assert evaluate(_check(partial), store=store, now=NOW)["outcome"] == "block"

    # A check that alone can block but could not run never lets the gate pass.
    no_rules = _clean()
    no_rules["static_rule_changes"] = {"state": "unavailable", "reason": "The Semgrep diff scan could not run."}
    gate = evaluate(_check(no_rules), store=store, now=NOW)
    assert (_status(gate)["static_rules"], gate["outcome"], gate["reason"]) == (
        "unavailable", "incomplete", "static_rules_unavailable")
    no_rules["contract_changes"] = _report()["contract_changes"][:1]
    assert evaluate(_check(no_rules), store=store, now=NOW)["outcome"] == "block"

    # F8: Sentry unreadable marks runtime unavailable and keeps the outcome.
    blind_runtime = _clean()
    blind_runtime["sentry"] = {"available": False}
    gate = evaluate(_check(blind_runtime), store=store, now=NOW)
    assert (_status(gate)["runtime"], gate["outcome"]) == ("unavailable", "pass")
    assert next(row["reason"] for row in gate["checks"] if row["name"] == "runtime") == "Sentry evidence could not be read."


def test_repeat_read_is_stable(store):
    # Clause 19: same check and policy version -> same outcome and finding ids, whatever the row order.
    first = evaluate(_check(_replayed(_report())), store=store, now=NOW)
    shuffled = copy.deepcopy(_replayed(_report()))
    for key in ("contract_changes", "routes", "symbols", "uncovered"):
        shuffled[key].reverse()
    shuffled["static_rule_changes"]["introduced"].reverse()
    again = evaluate(_check(shuffled), store=store, now=NOW + timedelta(hours=1))
    assert first["policy_version"] == again["policy_version"] == POLICY_VERSION
    assert first["outcome"] == again["outcome"]
    assert [f["finding_id"] for f in first["findings"]] == [f["finding_id"] for f in again["findings"]]
    assert first["checks"] == again["checks"]

    # A finding id binds its check: the same evidence on another check needs new acceptances.
    other = _replayed(_report())
    other["check_id"] = "chk_2"
    other_ids = {f["finding_id"] for f in evaluate(_check(other), store=store, now=NOW)["findings"]}
    assert other_ids.isdisjoint(f["finding_id"] for f in first["findings"])


# --- HTTP route (T5) ---------------------------------------------------------------------------------

SECRET = "s" * 40
HEADERS = {"x-internal-secret": SECRET, "x-user-id": "u1"}
SHA_BASE, SHA_CANDIDATE, SHA_OTHER, SHA_UNKNOWN = "a" * 40, "b" * 40, "c" * 40, "d" * 40
REV = {SHA_BASE: "rev_" + "1" * 32, SHA_CANDIDATE: "rev_" + "2" * 32, SHA_OTHER: "rev_" + "3" * 32}


class GateRegistry:
    def get(self, project_id, commit_sha):
        if commit_sha in REV:
            return {"commit_sha": commit_sha, "revision_id": REV[commit_sha], "state": "ready"}
        return {"commit_sha": commit_sha, "state": "awaiting_source"}

    def running_deployments(self, project_id, commit_sha=None):
        return [{"project_id": project_id, "environment": "production", "commit_sha": SHA_BASE, "service": "web"}]


@pytest.fixture
def gate_client(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from regression.store import RegressionStore
    from release import http

    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    checks = RegressionStore(tmp_path / "regression.sqlite")
    releases = ReleaseStore(tmp_path / "release.sqlite")
    started = []

    def start(project_id, base, candidate, *, created_by=None, store=None):
        started.append((project_id, base, candidate, created_by))
        return store.create(project_id, base, candidate, created_by)

    monkeypatch.setattr(http, "_registry", lambda: GateRegistry())
    monkeypatch.setattr(http, "_regression_store", lambda: checks)
    monkeypatch.setattr(http, "_release_store", lambda: releases)
    monkeypatch.setattr(http, "start_static", start)
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app), checks, started


def _read(client, candidate, *, can_start=False, **params):
    headers = {**HEADERS, **({"x-release-can-start": "true"} if can_start else {})}
    return client.get("/projects/pizza/release-gate", params={"candidate": candidate, "environment": "production",
                                                              **params}, headers=headers)


def test_candidate_must_be_indexed(gate_client):
    client, _, started = gate_client

    # F1: a candidate without a ready revision is incomplete, never a pass, and starts nothing.
    response = _read(client, SHA_UNKNOWN, can_start=True)
    assert response.status_code == 200
    gate = response.json()
    assert (gate["outcome"], gate["reason"]) == ("incomplete", "candidate_not_indexed")
    assert gate["candidate"] == {"commit_sha": SHA_UNKNOWN, "revision_id": None} and started == []

    # Clause 1: the request names one project and exact commits; anything else is refused.
    assert _read(client, "main").status_code == 422
    assert client.get("/projects/pizza/release-gate", params={"candidate": SHA_CANDIDATE, "environment": "prod env"},
                      headers=HEADERS).status_code == 422
    assert client.get("/projects/pizza/release-gate", params={"candidate": SHA_CANDIDATE,
                                                              "environment": "production"}).status_code == 401

    # An unresolved or unindexed baseline is incomplete as well.
    gate = _read(client, SHA_CANDIDATE, environment="qa").json()
    assert (gate["outcome"], gate["reason"]) == ("incomplete", "baseline_unknown")
    gate = _read(client, SHA_CANDIDATE, baseline=SHA_UNKNOWN).json()
    assert (gate["outcome"], gate["reason"]) == ("incomplete", "baseline_not_indexed")


def test_reuses_or_starts_static_check(gate_client):
    client, checks, started = gate_client

    # Clause 5: a finished check for the baseline and candidate revisions decides the outcome.
    done = checks.create("pizza", REV[SHA_BASE], REV[SHA_CANDIDATE], "u1")
    report = _clean()
    report.update(check_id=done["check_id"], base_revision_id=REV[SHA_BASE], candidate_revision_id=REV[SHA_CANDIDATE])
    report["contract_changes"] = _report()["contract_changes"][:1]
    checks.save("pizza", done["check_id"], state="done", report=report)
    gate = _read(client, SHA_CANDIDATE, can_start=True).json()
    assert (gate["outcome"], gate["check_id"], started) == ("block", done["check_id"], [])
    assert gate["baseline"]["source"] == "deployment" and gate["baseline"]["revision_id"] == REV[SHA_BASE]
    assert gate["candidate"] == {"commit_sha": SHA_CANDIDATE, "revision_id": REV[SHA_CANDIDATE]}
    assert (gate["project_id"], gate["environment"]) == ("pizza", "production")

    # A caller that may not start checks (a teammate token) reads incomplete and starts nothing.
    gate = _read(client, SHA_OTHER).json()
    assert (gate["outcome"], gate["reason"], gate["check_id"], started) == ("incomplete", "check_missing", None, [])

    # Clause 6: a caller that may start one starts a static check and reads incomplete with its id.
    gate = _read(client, SHA_OTHER, can_start=True).json()
    assert started == [("pizza", REV[SHA_BASE], REV[SHA_OTHER], "u1")]
    assert (gate["outcome"], gate["reason"]) == ("incomplete", "check_running") and gate["check_id"].startswith("rc_")

    # Reading again while it runs reuses that check instead of starting another.
    again = _read(client, SHA_OTHER, can_start=True).json()
    assert (again["check_id"], len(started)) == (gate["check_id"], 1)


# --- baseline and acceptance routes (T7) -------------------------------------------------------------

def test_baseline_and_acceptance_routes(gate_client):
    from release import http

    client, checks, _ = gate_client
    releases = http._release_store()

    # Clause 20 over HTTP: the caller's identity is the recording user.
    response = client.put("/projects/pizza/release-baselines/production", json={"commit_sha": SHA_CANDIDATE},
                          headers=HEADERS)
    assert response.status_code == 200
    assert (response.json()["commit_sha"], response.json()["user"]) == (SHA_CANDIDATE, "u1")
    assert releases.baseline("pizza", "production")["commit_sha"] == SHA_CANDIDATE
    for env, body in (("prod env", {"commit_sha": SHA_BASE}), ("production", {"commit_sha": "main"}),
                      ("production", {})):
        assert client.put(f"/projects/pizza/release-baselines/{env}", json=body, headers=HEADERS).status_code == 422
    assert client.put("/projects/pizza/release-baselines/production", json={"commit_sha": SHA_BASE}).status_code == 401

    # Clause 16 over HTTP: accept a needs_acceptance finding of a finished check.
    done = checks.create("pizza", REV[SHA_BASE], REV[SHA_CANDIDATE], "u1")
    report = _replayed(_report())
    report.update(check_id=done["check_id"])
    checks.save("pizza", done["check_id"], state="done", report=report)
    findings = findings_from_report(report)
    risky = next(f for f in findings if f["effect"] == "needs_acceptance")
    blocker = next(f for f in findings if f["effect"] == "blocks")
    advisory = next(f for f in findings if f["effect"] == "advisory")

    def accept(**body):
        return client.post("/projects/pizza/release-gate/acceptances", headers=HEADERS,
                           json={"check_id": done["check_id"], "reason": "Reviewed with the API owner.", **body})

    response = accept(finding_id=risky["finding_id"], days=7)
    assert response.status_code == 201
    accepted = response.json()
    assert (accepted["finding_id"], accepted["user"], accepted["check_id"]) == (risky["finding_id"], "u1",
                                                                               done["check_id"])
    assert releases.acceptance("pizza", done["check_id"], risky["finding_id"]) is not None

    # Only a finding that needs acceptance can be accepted; a block is never lifted by a person.
    assert accept(finding_id=blocker["finding_id"]).status_code == 409
    assert accept(finding_id=advisory["finding_id"]).status_code == 409
    assert accept(finding_id="fnd_" + "0" * 24).status_code == 404
    assert accept(finding_id=risky["finding_id"], check_id="rc_missing").status_code == 404
    assert accept(finding_id=risky["finding_id"], reason="").status_code == 422
    assert accept(finding_id=risky["finding_id"], days=365).status_code == 422


# --- acceptances carry forward against the same baseline (Phase 4, T16; clause 25) --------------------

def test_acceptance_carries_to_new_candidate(gate_client):
    from release import http

    client, checks, _ = gate_client
    releases = http._release_store()

    def done_check(base, candidate):
        check = checks.create("pizza", REV[base], REV[candidate], "u1")
        report = _replayed(_without_blockers(_report()))
        report.update(check_id=check["check_id"], base_revision_id=REV[base], candidate_revision_id=REV[candidate])
        return checks.save("pizza", check["check_id"], state="done", report=report)

    first = done_check(SHA_BASE, SHA_CANDIDATE)
    pending = [f for f in evaluate(first, store=releases, now=NOW)["findings"] if f["effect"] == "needs_acceptance"]
    assert pending and all(f["acceptance_key"].startswith("acc_") for f in pending)
    for finding in pending:
        response = client.post("/projects/pizza/release-gate/acceptances", headers=HEADERS, json={
            "check_id": first["check_id"], "finding_id": finding["finding_id"], "reason": "Reviewed with the API owner."})
        assert response.status_code == 201
    assert evaluate(first, store=releases, now=NOW)["outcome"] == "pass"

    # A new candidate against the same baseline with the same evidence: new finding ids, same acceptances.
    second = done_check(SHA_BASE, SHA_OTHER)
    gate = evaluate(second, store=releases, now=NOW)
    assert {f["finding_id"] for f in gate["findings"]}.isdisjoint(f["finding_id"] for f in pending)
    assert gate["outcome"] == "pass" and gate["reason"] == "accepted"
    assert {a["check_id"] for a in gate["acceptances"]} == {first["check_id"]}

    # Another baseline needs new acceptances, and an expired acceptance never carries.
    other_base = done_check(SHA_OTHER, SHA_CANDIDATE)
    assert evaluate(other_base, store=releases, now=NOW)["outcome"] == "conditional"
    # The HTTP route stamps acceptances with the real clock, so expiry is read relative to it, not to NOW.
    later = datetime.now(timezone.utc) + timedelta(days=15)
    assert evaluate(second, store=releases, now=later)["outcome"] == "conditional"


# --- checks start when a commit is indexed (Phase 4, T17; clause 24) ----------------------------------

def test_indexed_commit_starts_baseline_checks(tmp_path):
    from regression.service import RegressionBusy
    from regression.store import RegressionStore
    from release.auto import on_revision_ready

    releases = ReleaseStore(tmp_path / "release.sqlite")
    checks = RegressionStore(tmp_path / "regression.sqlite")
    started = []

    def start(project_id, base, candidate, *, created_by=None, store=None):
        started.append((project_id, base, candidate, created_by))
        return store.create(project_id, base, candidate, created_by)

    def ready(source_ref, starter=start):
        return on_revision_ready("pizza", source_ref, store=releases, registry=GateRegistry(), checks=checks, starter=starter)

    # No recorded baseline: nothing starts, even though a deployment is reported running.
    assert ready(SHA_CANDIDATE) == [] and started == []

    releases.record_baseline("pizza", "production", SHA_BASE, user="ci")
    releases.record_baseline("pizza", "staging", SHA_BASE, user="ci")      # same baseline: one check
    releases.record_baseline("pizza", "qa", SHA_UNKNOWN, user="ci")        # not indexed: skipped
    results = ready(SHA_CANDIDATE)
    assert started == [("pizza", REV[SHA_BASE], REV[SHA_CANDIDATE], "release-gate")]
    assert {r["environment"]: r["status"] for r in results} == {
        "production": "started", "staging": "started", "qa": "baseline_not_indexed"}

    # Indexed again, or the baseline commit itself: nothing new starts.
    ready(SHA_CANDIDATE)
    assert {r["environment"]: r["status"] for r in ready(SHA_BASE)} == {
        "production": "same_commit", "staging": "same_commit", "qa": "baseline_not_indexed"}
    assert len(started) == 1

    # An unindexed candidate starts nothing; a busy project is reported, never raised.
    assert ready(SHA_UNKNOWN) == []

    def busy(*args, **kwargs):
        raise RegressionBusy("rc_active")

    assert {r["status"] for r in ready(SHA_OTHER, busy)} >= {"busy"}


# --- gap handling: finding origin and inferred contracts (release-gate-gap-handling spec) ------------

def test_origin_labels_and_inferred_contract_never_blocks(store):
    """Clauses 3 and 10: every finding has an origin; inferred contract changes need acceptance, never block."""
    findings = findings_from_report(_report())
    assert {f["origin"] for f in findings} == {"confirmed_source"}  # no gap here: every source is a saved one

    report = _clean()
    report["inferred_contract"] = {"state": "done", "inferred_by": "route_analysis", "reason": "", "changes": [
        {"severity": "breaking", "code": "operation_removed", "operation": "POST /orders", "pointer": "",
         "message": "POST /orders was removed from the contract."},
        {"severity": "safe", "code": "operation_added", "operation": "GET /vets", "pointer": "", "message": "Added."},
    ]}
    gate = evaluate(_check(report), store=store, now=NOW)
    [removed] = [f for f in gate["findings"] if f["category"] == "api_compatibility"]
    assert (removed["origin"], removed["effect"], removed["confidence"]) == ("inferred", "needs_acceptance", "probable")
    assert removed["evidence"][0]["type"] == "inferred_contract_diff" and "inferred from routes" in removed["summary"]
    assert not [f for f in gate["findings"] if f["effect"] == "blocks"]
    assert (gate["outcome"], gate["policy_version"]) == ("conditional", POLICY_VERSION)
    contracts = [c for c in gate["checks"] if c["name"] == "contracts"][0]
    assert contracts["status"] == "failed" and "no contract file" in contracts["reason"]

    # An inferred finding asked to block is capped at needs_acceptance.
    from regression.findings import new_finding
    capped = new_finding("chk_1", "static_rules", "k", severity="blocker", confidence="confirmed", effect="blocks",
                         summary="s", evidence=[{}], origin="inferred")
    assert capped["effect"] == "needs_acceptance"

    # Accepting the inferred finding lets the gate pass.
    store.accept("pizza", report["check_id"], removed["finding_id"], user="op", reason="Route retired on purpose.",
                 now=NOW)
    assert evaluate(_check(report), store=store, now=NOW)["outcome"] == "pass"


def test_origin_gap_finding_when_no_contract_can_be_inferred(store):
    """Clause 9 and F5: no contract and no routes give an advisory gap finding and an unavailable contracts check."""
    report = _clean()
    report["inferred_contract"] = {"state": "unavailable", "inferred_by": "route_analysis", "changes": [],
                                   "reason": "Route analysis found no routes."}
    gate = evaluate(_check(report), store=store, now=NOW)
    [gap] = gate["findings"]
    assert (gap["category"], gap["effect"], gap["origin"]) == ("contract_missing", "advisory", "inferred")
    assert "OpenAPI" in gap["summary"]
    assert _status(gate)["contracts"] == "unavailable" and gate["outcome"] == "pass"


def _frontend(**changes) -> dict:
    facts = {"available": True, "not_measured": [],
             "bundle": {"measured": True, "base_total": 700_000, "head_total": 840_000, "change": 140_000,
                        "change_percent": 20.0, "added": [], "removed": [], "changed": []},
             "env_vars": {"added": ["API_URL"], "removed": ["OLD_FLAG"]},
             "routes": {"added": ["/reports"], "removed": ["/admin"],
                        "guards_changed": [{"path": "/orders", "base": ["AuthGuard"], "head": ["AdminGuard"]}]},
             "vulnerabilities": {"measured": True, "new": [
                 {"package": "lodash", "severity": "high", "title": "Prototype Pollution", "range": "<4.17.21",
                  "fix_available": True},
                 {"package": "minimist", "severity": "moderate", "title": "via mkdirp", "range": "<1.2.6",
                  "fix_available": False}]},
             "deprecated": {"measured": True, "new": [
                 {"rule": "deprecated/rxjs-to-promise", "file": "src/app/orders.ts", "line": 5, "message": "m"}]}}
    return {**facts, **changes}


def test_frontend_findings(store):
    report = _clean()
    report["frontend"] = _frontend()
    gate = evaluate(_check(report), store=store, now=NOW)
    found = {f["summary"]: f["effect"] for f in gate["findings"] if f["category"] == "frontend"}
    needs = sorted(summary for summary, effect in found.items() if effect == "needs_acceptance")
    assert needs == ["Environment variable API_URL is new: set it in the environment before releasing.",
                     "Route /admin is removed.",
                     "Route /orders changes its guards: AuthGuard -> AdminGuard.",
                     "The bundle grows 140000 bytes (20.0%), from 700000 to 840000.",
                     "lodash <4.17.21 is newly vulnerable (high): Prototype Pollution. A fix is available."]
    assert sorted(summary for summary, effect in found.items() if effect == "advisory") == [
        "Environment variable OLD_FLAG is no longer read.",
        "Route /reports is added.",
        "deprecated/rxjs-to-promise is newly used in src/app/orders.ts.",
        "minimist <1.2.6 is newly vulnerable (moderate): via mkdirp."]
    assert "blocks" not in found.values()                                     # front-end findings never block
    assert (gate["outcome"], _status(gate)["frontend"]) == ("conditional", "failed")

    small = _clean()
    small["frontend"] = _frontend(bundle={**_frontend()["bundle"], "change": 2_000, "change_percent": 0.3},
                                  env_vars={"added": [], "removed": []},
                                  routes={"added": [], "removed": [], "guards_changed": []},
                                  vulnerabilities={"measured": True, "new": []})
    gate = evaluate(_check(small), store=store, now=NOW)
    assert (gate["outcome"], _status(gate)["frontend"]) == ("pass", "passed")

    unmeasured = _clean()
    unmeasured["frontend"] = _frontend(not_measured=["bundle: candidate"], bundle={"measured": False},
                                       env_vars={"added": [], "removed": []},
                                       routes={"added": [], "removed": [], "guards_changed": []},
                                       vulnerabilities={"measured": True, "new": []})
    gate = evaluate(_check(unmeasured), store=store, now=NOW)
    row = next(c for c in gate["checks"] if c["name"] == "frontend")
    assert (row["status"], gate["outcome"]) == ("unavailable", "pass") and "bundle: candidate" in row["reason"]
    none = _clean()
    none["frontend"] = {"available": False, "reason": "The project has no Angular, React, Vue or Svelte application."}
    row = next(c for c in evaluate(_check(none), store=store, now=NOW)["checks"] if c["name"] == "frontend")
    assert row["status"] == "skipped" and "no Angular" in row["reason"]
    first = evaluate(_check(report), store=store, now=NOW)["findings"]
    again = evaluate(_check(report), store=store, now=NOW)["findings"]
    assert [f["acceptance_key"] for f in first] == [f["acceptance_key"] for f in again]      # stable keys


# --- weakened-test findings (agent-written-test-checks spec clauses 17-21) -----------------------------

def _test_changes(*rows: dict) -> dict:
    return {"state": "done", "gaps": [], "counts": {}, "findings": [
        {"id": f"tg{index}", "file": "tests/test_cart.py", "test_id": "test_total", "line": 4, "before": "b",
         "after": "a", "reaches": [], "behavior_changed": False, "other_side": None, "confidence": "confirmed", **row}
        for index, row in enumerate(rows)]}


def test_integrity_findings_need_acceptance_or_inform_and_never_block(store):
    report = _clean()
    report["test_changes"] = _test_changes(
        {"signal": "test_removed"}, {"signal": "test_skipped", "test_id": "test_a"},
        {"signal": "test_focused", "test_id": "test_b"}, {"signal": "assertions_dropped", "test_id": "test_c"},
        {"signal": "assertion_loosened", "test_id": "test_d"}, {"signal": "threshold_lowered", "test_id": "jest.global.lines"},
        {"signal": "mock_drift", "test_id": "test_e"}, {"signal": "mock_drift", "test_id": "test_f", "confidence": "probable"},
        {"signal": "expectation_changed", "test_id": "test_g", "confidence": "probable", "behavior_changed": True,
         "behavior_routes": ["GET /cart"]},
        {"signal": "expectation_changed", "test_id": "test_h", "confidence": "confirmed"},
        {"signal": "expectation_changed", "test_id": "test_i", "confidence": "probable"},
        {"signal": "mock_added", "test_id": "test_j", "confidence": "probable"},
        {"signal": "snapshot_rewritten", "test_id": "test_k", "confidence": "probable"},
        {"signal": "coverage_excluded", "test_id": "", "file": "shop/cart.py"})
    gate = evaluate(_check(report), store=store, now=NOW)
    rows = [f for f in gate["findings"] if f["category"] == "test_integrity"]
    assert len(rows) == 14  # one gate finding per weakened-test finding
    effects = {f["evidence"][0]["test_id"] or f["evidence"][0]["file"]: f["effect"] for f in rows}
    assert {key for key, effect in effects.items() if effect == "needs_acceptance"} == {
        "test_total", "test_a", "test_b", "test_c", "test_d", "jest.global.lines", "test_e", "test_g", "test_h"}
    assert {key for key, effect in effects.items() if effect == "advisory"} == {
        "test_f", "test_i", "test_j", "test_k", "shop/cart.py"}
    assert not [f for f in rows if f["effect"] == "blocks"]
    focused = next(f for f in rows if f["evidence"][0]["signal"] == "test_focused")
    assert focused["severity"] == "high" and "other tests stop running" in focused["summary"]
    behavior = next(f for f in rows if f["evidence"][0]["test_id"] == "test_g")
    assert "GET /cart" in behavior["summary"] and behavior["evidence"][0]["behavior_changed"] is True
    assert gate["outcome"] == "conditional"
    tests = next(c for c in gate["checks"] if c["name"] == "tests")
    assert tests["status"] == "failed" and "accept" in tests["reason"]


def test_integrity_acceptance_carries_by_signal_file_and_test(store):
    """Clause 20: a later check of the same baseline keeps the acceptance of the same weakening."""
    first = _clean()
    first["test_changes"] = _test_changes({"signal": "test_skipped", "line": 4})
    gate = evaluate(_check(first), store=store, now=NOW)
    [finding] = [f for f in gate["findings"] if f["category"] == "test_integrity"]
    store.accept("pizza", "chk_1", finding["finding_id"], user="op", reason="Parked with ticket 42.", now=NOW,
                 acceptance_key=finding["acceptance_key"], base_revision_id=first["base_revision_id"])
    later = _clean()
    later["check_id"] = "chk_2"
    later["test_changes"] = _test_changes({"signal": "test_skipped", "line": 9, "id": "moved-line"})
    regate = evaluate(_check(later), store=store, now=NOW)
    [carried] = [f for f in regate["findings"] if f["category"] == "test_integrity"]
    assert carried["acceptance_key"] == finding["acceptance_key"] and carried["acceptance"]["reason"] == "Parked with ticket 42."
    assert regate["outcome"] == "pass"
    other = _clean()
    other["check_id"] = "chk_3"
    other["test_changes"] = _test_changes({"signal": "test_skipped", "test_id": "test_other"})
    assert evaluate(_check(other), store=store, now=NOW)["outcome"] == "conditional"


def test_integrity_check_states(store):
    report = _clean()
    gate = evaluate(_check(report), store=store, now=NOW)
    assert next(c for c in gate["checks"] if c["name"] == "tests")["status"] == "skipped"
    report["test_changes"] = {"state": "unavailable", "reason": "The tests of the two revisions could not be compared.",
                              "findings": []}
    gate = evaluate(_check(report), store=store, now=NOW)
    row = next(c for c in gate["checks"] if c["name"] == "tests")
    assert (row["status"], row["reason"]) == ("unavailable", "The tests of the two revisions could not be compared.")
    report["test_changes"] = _test_changes()
    gate = evaluate(_check(report), store=store, now=NOW)
    assert next(c for c in gate["checks"] if c["name"] == "tests")["status"] == "passed"
    assert gate["outcome"] == "pass"
