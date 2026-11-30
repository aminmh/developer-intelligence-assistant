"""Release gate: findings and outcome from a regression check report.

Contract: .archcore/release/release-readiness-gate.spec.md
"""
from __future__ import annotations

from regression.model import CHANGED_EXPECTED, JUDGMENT_LABEL, NOT_COVERED, SUSPECTED_REGRESSION, new_report
from release.gate import findings_from_report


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
