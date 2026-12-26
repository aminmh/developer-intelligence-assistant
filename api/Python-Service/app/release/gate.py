"""Outcome of the release gate (.archcore/release/release-readiness-gate.spec.md, clauses 13–15, 18–19, F4–F5, F7–F8).

The findings and check statuses come from ``regression.findings``; this module adds a person's acceptances and
decides whether the gate passes.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from regression.findings import (
    BLOCKS, CHECKS, NEEDS_ACCEPTANCE, POLICY_VERSION, UNAVAILABLE, check_row, checks_for, findings_from_report,
)

PASS, CONDITIONAL, BLOCK, INCOMPLETE = "pass", "conditional", "block", "incomplete"
# Checks whose findings can block: when one could not run, nothing proves the gate may pass.
_BLOCKING_CHECKS = ("static_rules",)


def _result(check: dict[str, Any], outcome: str, reason: str, findings: list[dict[str, Any]],
            checks: list[dict[str, Any]]) -> dict[str, Any]:
    acceptances = [f["acceptance"] for f in findings if f["acceptance"]]
    # Proposed boundary rules are listed for a person to save, never evaluated (gap handling clauses 7-8).
    report = check.get("report") or {}
    suggestions = list(report.get("boundary_suggestions") or [])
    # Drafted rules a person may save as a project rule pack; their later findings are then confirmed (clause 11).
    drafted = [{key: rule.get(key) for key in ("pack_id", "title", "request", "yaml", "tests", "explanation", "model",
                                                 "symbol")}
               for rule in (report.get("drafted_rules") or {}).get("rules") or [] if not rule.get("discarded")]
    return {"outcome": outcome, "reason": reason, "check_id": check.get("check_id"),
            "policy_version": POLICY_VERSION, "findings": findings, "checks": checks, "acceptances": acceptances,
            "suggestions": suggestions, "drafted_rules": drafted}


def evaluate(check: dict[str, Any], *, store: Any, now: datetime | None = None) -> dict[str, Any]:
    """The gate's outcome for one regression check record, with its findings, checks and acceptances.

    ``check`` is a regression store row (``state``, ``error``, ``report``); ``store`` reads acceptances.
    """
    state = check.get("state")
    if state != "done" or not check.get("report"):
        reason = "check_failed" if state == "failed" else "check_running"
        why = check.get("error") or ("The regression check failed." if state == "failed"
                                     else "The regression check has not finished.")
        return _result(check, INCOMPLETE, reason, [], [check_row(name, UNAVAILABLE, why) for name in CHECKS])

    report = check["report"]
    findings = findings_from_report(report)
    project_id = check.get("project_id") or report.get("project_id")
    base_revision_id = check.get("base_revision_id") or report.get("base_revision_id")
    for finding in findings:
        if finding["effect"] == NEEDS_ACCEPTANCE:  # an acceptance never lifts a block (clause 13)
            finding["acceptance"] = (
                store.acceptance(project_id, check.get("check_id"), finding["finding_id"], now=now)
                or (store.carried(project_id, base_revision_id, finding["acceptance_key"], now=now)
                    if base_revision_id else None))
    checks = checks_for(report, findings)
    status = {row["name"]: row["status"] for row in checks}

    if any(f["effect"] == BLOCKS for f in findings):
        return _result(check, BLOCK, "blocking_findings", findings, checks)
    if report.get("coverage") == "unavailable":
        return _result(check, INCOMPLETE, "impact_unavailable", findings, checks)
    for name in _BLOCKING_CHECKS:
        if status[name] == UNAVAILABLE:
            return _result(check, INCOMPLETE, f"{name}_unavailable", findings, checks)
    pending = [f for f in findings if f["effect"] == NEEDS_ACCEPTANCE]
    if any(f["acceptance"] is None for f in pending):
        return _result(check, CONDITIONAL, "awaiting_acceptance", findings, checks)
    return _result(check, PASS, "accepted" if pending else "no_blocking_findings", findings, checks)
