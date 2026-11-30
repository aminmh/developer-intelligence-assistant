"""Findings of the release gate (.archcore/release/release-readiness-gate.spec.md, clauses 7–12).

Each piece of regression check evidence becomes a finding with a confidence and an effect.
Only deterministic evidence blocks: breaking contract diffs and introduced Semgrep findings of
blocking severity. A replayed route whose responses differed needs a person's acceptance, as
does a risky contract change. Model judgments, static guesses without replay and Sentry history
are advisory: they inform, never decide
(.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md).
"""
from __future__ import annotations

import hashlib
from typing import Any

from regression.model import SUSPECTED_REGRESSION

BLOCKS, NEEDS_ACCEPTANCE, ADVISORY = "blocks", "needs_acceptance", "advisory"
EFFECTS = (BLOCKS, NEEDS_ACCEPTANCE, ADVISORY)
SEVERITIES = ("blocker", "high", "medium", "low")
BLOCKING_RULE_SEVERITIES = {"ERROR", "HIGH", "CRITICAL"}  # as regression.static_rules_diff.BLOCKING_SEVERITIES


def _finding(check_id: str, category: str, key: str, *, severity: str, confidence: str, effect: str,
             summary: str, evidence: list[dict[str, Any]]) -> dict[str, Any]:
    digest = hashlib.sha256(f"{category}\x1f{check_id}\x1f{key}".encode()).hexdigest()[:24]
    return {"finding_id": f"fnd_{digest}", "category": category, "severity": severity, "confidence": confidence,
            "effect": effect, "summary": summary, "evidence": evidence, "acceptance": None}


def _route_name(route: dict[str, Any]) -> str:
    return f"{route.get('method', '')} {route.get('path', '')}".strip()


def _contracts(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for item in report.get("contract_changes") or []:
        severity = item.get("severity")
        if severity not in ("breaking", "risky"):
            continue
        breaking = severity == "breaking"
        key = "|".join(str(item.get(k) or "") for k in ("source_id", "code", "operation", "pointer"))
        out.append(_finding(
            check_id, "api_compatibility", key,
            severity="blocker" if breaking else "medium", confidence="confirmed" if breaking else "probable",
            effect=BLOCKS if breaking else NEEDS_ACCEPTANCE,
            summary=f"{item.get('operation') or 'Contract'}: {item.get('message') or item.get('code')}",
            evidence=[{"type": "contract_diff", **{k: item.get(k) for k in
                                                   ("source_id", "code", "operation", "pointer", "severity")}}]))
    return out


def _static_rules(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    scan = report.get("static_rule_changes") or {}
    if scan.get("state") != "done":
        return []
    out = []
    for item in scan.get("introduced") or []:
        blocking = str(item.get("severity", "")).upper() in BLOCKING_RULE_SEVERITIES
        key = f"{item.get('rule')}|{item.get('file')}|{item.get('line')}"
        out.append(_finding(
            check_id, "static_rules", key,
            severity="blocker" if blocking else "low", confidence="confirmed",
            effect=BLOCKS if blocking else ADVISORY,
            summary=f"New {item.get('rule')} finding in {item.get('file')}:{item.get('line')}: {item.get('message', '')}",
            evidence=[{"type": "semgrep_diff", **{k: item.get(k) for k in ("rule", "severity", "file", "line")}}]))
    return out


def _routes(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for route in report.get("routes") or []:
        if route.get("verdict") != SUSPECTED_REGRESSION:
            continue
        name = _route_name(route)
        replay = route.get("replay") or {}
        if replay.get("differing"):
            out.append(_finding(
                check_id, "replay", name, severity="high", confidence="confirmed", effect=NEEDS_ACCEPTANCE,
                summary=f"{name}: {replay['differing']} of {replay.get('probes', 0)} replayed responses differ",
                evidence=[{"type": "replay_diff", "route": name, "differences": replay.get("differences", [])}]))
        else:
            out.append(_finding(
                check_id, "equivalence", name, severity="medium", confidence="probable", effect=ADVISORY,
                summary=f"{name}: a regression is suspected from changed code, not from replay",
                evidence=[{"type": "route_verdict", "route": name, "depends_on": route.get("depends_on", []),
                           "path": route.get("handler_path"), "line": route.get("handler_line")}]))
    for row in report.get("replay_other") or []:
        if row.get("equal") is False:
            name = _route_name(row)
            out.append(_finding(
                check_id, "replay", f"other|{name}", severity="high", confidence="confirmed", effect=NEEDS_ACCEPTANCE,
                summary=f"{name}: replayed responses differ (a request outside the impacted routes)",
                evidence=[{"type": "replay_diff", "route": name, "differences": row.get("differences", [])}]))
    return out


def _symbols(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    seen_sentry: set[str] = set()
    for row in [*(report.get("symbols") or []), *(report.get("impacted") or [])]:
        fqn, where = row.get("fqn", ""), {"path": row.get("path"), "line": row.get("line")}
        if row.get("verdict") == SUSPECTED_REGRESSION:
            reasons = [e for e in row.get("evidence") or [] if e.get("kind") in ("equivalence", "static")]
            out.append(_finding(
                check_id, "equivalence", fqn, severity="medium", confidence="probable", effect=ADVISORY,
                summary=f"{fqn}: behavior may have changed ({row.get('change', 'changed')})",
                evidence=[{"type": "symbol_verdict", "symbol": fqn, **where, "change": row.get("change")}, *reasons]))
        errors = row.get("sentry_errors")
        if errors and fqn not in seen_sentry:
            seen_sentry.add(fqn)
            out.append(_finding(
                check_id, "runtime", fqn, severity="medium", confidence="unknown", effect=ADVISORY,
                summary=f"{fqn}: {errors.get('issues', 0)} recent Sentry issues on changed or impacted code",
                evidence=[{"type": "sentry_issues", "symbol": fqn, **where,
                           **{k: errors.get(k) for k in ("issues", "events", "last_seen", "issue_ids")}}]))
    return out


def _uncovered(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    return [_finding(
        check_id, "coverage", f"{row.get('kind')}|{row.get('name')}", severity="low", confidence="unknown",
        effect=ADVISORY, summary=f"{row.get('name')}: no test, runtime span or replay covers this {row.get('kind')}",
        evidence=[{"type": "uncovered", **{k: row.get(k) for k in ("kind", "name", "path", "line", "reason")}}])
        for row in report.get("uncovered") or []]


def findings_from_report(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Every finding a regression check report supports, most severe first, deduplicated by id."""
    check_id = str(report.get("check_id") or "")
    found = [*_contracts(check_id, report), *_static_rules(check_id, report), *_routes(check_id, report),
             *_symbols(check_id, report), *_uncovered(check_id, report)]
    unique = list({f["finding_id"]: f for f in found}.values())
    unique.sort(key=lambda f: (EFFECTS.index(f["effect"]), SEVERITIES.index(f["severity"]), f["category"], f["summary"]))
    return unique
