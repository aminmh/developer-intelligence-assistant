"""Findings and check statuses read from a regression check report. Agent verification and the improvement plan use them."""
from __future__ import annotations

import copy

from regression.findings import checks_for, findings_from_report, new_finding
from regression.model import CHANGED_EXPECTED, JUDGMENT_LABEL, NOT_COVERED, SUSPECTED_REGRESSION, new_report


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


def test_findings_skip_non_production_symbols():
    """Triage clause 4: test, migration and generated code never becomes a finding."""
    report = _report()
    report["symbols"].append({"fqn": "DoctrineMigrations\\Version1::getDescription", "path": "migrations/Version1.php",
                              "line": 12, "change": "modified", "role": "migration", "verdict": SUSPECTED_REGRESSION,
                              "sentry_errors": {"issues": 1, "events": 1, "last_seen": None, "issue_ids": ["1"]}})
    findings = findings_from_report(report)
    assert not [f for f in findings if "DoctrineMigrations" in f["summary"]]
    assert _by(findings, "equivalence", "App\\Order::total")  # rows without a role still count as production


def test_finding_effects_by_source():
    findings = findings_from_report(_report())

    # A breaking contract change is a confirmed blocker that blocks.
    [breaking] = _by(findings, "api_compatibility", "paymentStatus")
    assert (breaking["severity"], breaking["confidence"], breaking["effect"]) == ("blocker", "confirmed", "blocks")
    assert breaking["evidence"][0]["type"] == "contract_diff"

    # A risky contract change is probable and needs acceptance; safe changes add nothing.
    [risky] = _by(findings, "api_compatibility", "total may be null")
    assert (risky["confidence"], risky["effect"]) == ("probable", "needs_acceptance")
    assert not _by(findings, "api_compatibility", "Added.")

    # Only introduced Semgrep findings of blocking severity block; the rest are advisory.
    [sqli] = _by(findings, "static_rules", "php.sqli")
    assert (sqli["confidence"], sqli["effect"]) == ("confirmed", "blocks")
    [style] = _by(findings, "static_rules", "php.style")
    assert style["effect"] == "advisory"

    # A route whose replay differed is confirmed, high, needs acceptance — inside or outside the report's routes.
    [replayed] = _by(findings, "replay", "GET /orders/{id}")
    assert (replayed["severity"], replayed["confidence"], replayed["effect"]) == ("high", "confirmed", "needs_acceptance")
    [other] = _by(findings, "replay", "GET /legacy")
    assert other["effect"] == "needs_acceptance"

    # A regression judged without replay, a model verdict and Sentry history are advisory only.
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

    # Uncovered code is an unknown, advisory finding.
    [uncovered] = _by(findings, "coverage", "App\\Order::tax")
    assert (uncovered["confidence"], uncovered["effect"]) == ("unknown", "advisory")

    # Unchanged-in-kind evidence adds nothing; every finding is identified and cites evidence.
    assert not [f for f in findings if "/health" in f["summary"]]
    assert all(f["finding_id"].startswith("fnd_") and f["evidence"] for f in findings)
    assert len({f["finding_id"] for f in findings}) == len(findings)
    assert [f["effect"] for f in findings][:2] == ["blocks", "blocks"]  # most severe first


def _replayed(report: dict) -> dict:
    report["tier"] = "replay"
    report["sentry"] = {"available": True, "window_days": 14, "symbols_with_errors": 1}
    return report


def _clean() -> dict:
    report = _replayed(new_report("chk_1", "pizza", "rev_" + "1" * 32, "rev_" + "2" * 32))
    report["static_rule_changes"] = {"state": "done", "blocking": 0, "introduced": []}
    return report


def _judge(report: dict) -> dict:
    findings = findings_from_report(report)
    return {"findings": findings, "checks": checks_for(report, findings)}


def _status(judged: dict) -> dict:
    return {c["name"]: c["status"] for c in judged["checks"]}


def test_check_statuses():
    # Every check is listed with a status, and every non-passed status has a reason.
    judged = _judge(_replayed(_report()))
    assert [c["name"] for c in judged["checks"]] == ["impact", "contracts", "static_rules", "boundaries", "replay",
                                                     "runtime", "frontend", "tests"]
    assert _status(judged) == {"impact": "passed", "contracts": "failed", "static_rules": "failed", "boundaries": "skipped",
                               "replay": "failed", "runtime": "passed", "frontend": "skipped", "tests": "skipped"}
    assert all(c["reason"] for c in judged["checks"] if c["status"] != "passed")

    static = _clean()
    static["tier"] = "static"
    assert _status(_judge(static))["replay"] == "skipped"

    blind = _clean()
    blind["coverage"] = "unavailable"
    assert _status(_judge(blind))["impact"] == "unavailable"

    partial = _clean()
    partial["coverage"] = "partial"
    partial["impact"] = {"truncated": True, "coverage": "partial", "coverage_reasons": ["node limit reached"]}
    judged = _judge(partial)
    assert _status(judged)["impact"] == "unavailable"
    assert "node limit reached" in next(c for c in judged["checks"] if c["name"] == "impact")["reason"]

    no_rules = _clean()
    no_rules["static_rule_changes"] = {"state": "unavailable", "reason": "The Semgrep diff scan could not run."}
    assert _status(_judge(no_rules))["static_rules"] == "unavailable"

    blind_runtime = _clean()
    blind_runtime["sentry"] = {"available": False}
    row = next(c for c in _judge(blind_runtime)["checks"] if c["name"] == "runtime")
    assert (row["status"], row["reason"]) == ("unavailable", "Sentry evidence could not be read.")


def test_repeat_read_is_stable():
    # The same report gives the same finding ids and checks, whatever the row order.
    first = _judge(_replayed(_report()))
    shuffled = copy.deepcopy(_replayed(_report()))
    for key in ("contract_changes", "routes", "symbols", "uncovered"):
        shuffled[key].reverse()
    shuffled["static_rule_changes"]["introduced"].reverse()
    again = _judge(shuffled)
    assert [f["finding_id"] for f in first["findings"]] == [f["finding_id"] for f in again["findings"]]
    assert first["checks"] == again["checks"]

    # A finding id binds its check; the acceptance key, which plans store, does not.
    other = _replayed(_report())
    other["check_id"] = "chk_2"
    others = _judge(other)["findings"]
    assert {f["finding_id"] for f in others}.isdisjoint(f["finding_id"] for f in first["findings"])
    assert {f["acceptance_key"] for f in others} == {f["acceptance_key"] for f in first["findings"]}


def test_origin_labels_and_inferred_contract_never_blocks():
    """Every finding has an origin; inferred contract changes need acceptance, never block."""
    findings = findings_from_report(_report())
    assert {f["origin"] for f in findings} == {"confirmed_source"}  # no gap here: every source is a saved one

    report = _clean()
    report["inferred_contract"] = {"state": "done", "inferred_by": "route_analysis", "reason": "", "changes": [
        {"severity": "breaking", "code": "operation_removed", "operation": "POST /orders", "pointer": "",
         "message": "POST /orders was removed from the contract."},
        {"severity": "safe", "code": "operation_added", "operation": "GET /vets", "pointer": "", "message": "Added."},
    ]}
    judged = _judge(report)
    [removed] = [f for f in judged["findings"] if f["category"] == "api_compatibility"]
    assert (removed["origin"], removed["effect"], removed["confidence"]) == ("inferred", "needs_acceptance", "probable")
    assert removed["evidence"][0]["type"] == "inferred_contract_diff" and "inferred from routes" in removed["summary"]
    assert not [f for f in judged["findings"] if f["effect"] == "blocks"]
    contracts = [c for c in judged["checks"] if c["name"] == "contracts"][0]
    assert contracts["status"] == "failed" and "no contract file" in contracts["reason"]

    # An inferred finding asked to block is capped at needs_acceptance.
    capped = new_finding("chk_1", "static_rules", "k", severity="blocker", confidence="confirmed", effect="blocks",
                         summary="s", evidence=[{}], origin="inferred")
    assert capped["effect"] == "needs_acceptance"


def test_origin_gap_finding_when_no_contract_can_be_inferred():
    """No contract and no routes give an advisory gap finding and an unavailable contracts check."""
    report = _clean()
    report["inferred_contract"] = {"state": "unavailable", "inferred_by": "route_analysis", "changes": [],
                                   "reason": "Route analysis found no routes."}
    judged = _judge(report)
    [gap] = judged["findings"]
    assert (gap["category"], gap["effect"], gap["origin"]) == ("contract_missing", "advisory", "inferred")
    assert "OpenAPI" in gap["summary"]
    assert _status(judged)["contracts"] == "unavailable"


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


def test_frontend_findings():
    report = _clean()
    report["frontend"] = _frontend()
    judged = _judge(report)
    found = {f["summary"]: f["effect"] for f in judged["findings"] if f["category"] == "frontend"}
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
    assert _status(judged)["frontend"] == "failed"

    small = _clean()
    small["frontend"] = _frontend(bundle={**_frontend()["bundle"], "change": 2_000, "change_percent": 0.3},
                                  env_vars={"added": [], "removed": []},
                                  routes={"added": [], "removed": [], "guards_changed": []},
                                  vulnerabilities={"measured": True, "new": []})
    judged = _judge(small)
    assert _status(judged)["frontend"] == "passed"

    unmeasured = _clean()
    unmeasured["frontend"] = _frontend(not_measured=["bundle: candidate"], bundle={"measured": False},
                                       env_vars={"added": [], "removed": []},
                                       routes={"added": [], "removed": [], "guards_changed": []},
                                       vulnerabilities={"measured": True, "new": []})
    judged = _judge(unmeasured)
    row = next(c for c in judged["checks"] if c["name"] == "frontend")
    assert row["status"] == "unavailable" and "bundle: candidate" in row["reason"]
    none = _clean()
    none["frontend"] = {"available": False, "reason": "The project has no Angular, React, Vue or Svelte application."}
    row = next(c for c in _judge(none)["checks"] if c["name"] == "frontend")
    assert row["status"] == "skipped" and "no Angular" in row["reason"]
    first = _judge(report)["findings"]
    again = _judge(report)["findings"]
    assert [f["acceptance_key"] for f in first] == [f["acceptance_key"] for f in again]      # stable keys


def _test_changes(*rows: dict) -> dict:
    return {"state": "done", "gaps": [], "counts": {}, "findings": [
        {"id": f"tg{index}", "file": "tests/test_cart.py", "test_id": "test_total", "line": 4, "before": "b",
         "after": "a", "reaches": [], "behavior_changed": False, "other_side": None, "confidence": "confirmed", **row}
        for index, row in enumerate(rows)]}


def test_integrity_findings_need_acceptance_or_inform_and_never_block():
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
    judged = _judge(report)
    rows = [f for f in judged["findings"] if f["category"] == "test_integrity"]
    assert len(rows) == 14  # one finding per weakened-test finding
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
    tests = next(c for c in judged["checks"] if c["name"] == "tests")
    assert tests["status"] == "failed" and "review" in tests["reason"]


def test_integrity_keys_ignore_the_line_and_the_check():
    """The same weakening on a later check of the same test keeps its key; another test has its own."""
    def key(check_id: str, **row) -> str:
        report = _clean()
        report["check_id"] = check_id
        report["test_changes"] = _test_changes({"signal": "test_skipped", **row})
        [finding] = [f for f in findings_from_report(report) if f["category"] == "test_integrity"]
        return finding["acceptance_key"]

    assert key("chk_1", line=4) == key("chk_2", line=9, id="moved-line")
    assert key("chk_1", line=4) != key("chk_3", test_id="test_other")


def test_integrity_check_states():
    report = _clean()
    judged = _judge(report)
    assert next(c for c in judged["checks"] if c["name"] == "tests")["status"] == "skipped"
    report["test_changes"] = {"state": "unavailable", "reason": "The tests of the two revisions could not be compared.",
                              "findings": []}
    judged = _judge(report)
    row = next(c for c in judged["checks"] if c["name"] == "tests")
    assert (row["status"], row["reason"]) == ("unavailable", "The tests of the two revisions could not be compared.")
    report["test_changes"] = _test_changes()
    judged = _judge(report)
    assert next(c for c in judged["checks"] if c["name"] == "tests")["status"] == "passed"
