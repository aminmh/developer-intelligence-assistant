"""Findings of the release gate (.archcore/release/release-readiness-gate.spec.md, clauses 7–12).

Each piece of regression check evidence becomes a finding with a confidence and an effect.
Only deterministic evidence from a source a person saved blocks: breaking contract diffs and
introduced Semgrep findings of blocking severity. A replayed route whose responses differed needs a person's acceptance, as
does a risky contract change. Model judgments, static guesses without replay and Sentry history
are advisory: they inform, never decide
(.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md).

Every finding carries an ``origin``: ``confirmed_source`` when its evidence comes from a contract,
rule or boundary rule a person saved, ``inferred`` when the evidence was derived from code because
no such source exists (a contract inferred from routes). Inferred findings need acceptance at most
and never block (.archcore/release/ai-derived-gate-evidence-needs-acceptance-and-never-blocks.adr.md,
.archcore/release/release-gate-gap-handling.spec.md).
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from regression.model import SUSPECTED_REGRESSION, TIER_STATIC

BLOCKS, NEEDS_ACCEPTANCE, ADVISORY = "blocks", "needs_acceptance", "advisory"
EFFECTS = (BLOCKS, NEEDS_ACCEPTANCE, ADVISORY)
SEVERITIES = ("blocker", "high", "medium", "low")
BLOCKING_RULE_SEVERITIES = {"ERROR", "HIGH", "CRITICAL"}  # as regression.static_rules_diff.BLOCKING_SEVERITIES

# Bumped whenever a rule below changes what a given report yields (clause 19).
# 2: boundary rule findings (dependency-and-boundary-diff spec); 3: finding origin and inferred contracts;
# 4: front-end release findings (frontend-release-checks spec); 5: weakened-test findings (agent-written-test-checks spec)
POLICY_VERSION = "5"
CONFIRMED_SOURCE, INFERRED = "confirmed_source", "inferred"
ORIGINS = (CONFIRMED_SOURCE, INFERRED)

PASS, CONDITIONAL, BLOCK, INCOMPLETE = "pass", "conditional", "block", "incomplete"
PASSED, FAILED, SKIPPED, UNAVAILABLE = "passed", "failed", "skipped", "unavailable"
CHECKS = ("impact", "contracts", "static_rules", "boundaries", "replay", "runtime", "frontend", "tests")
# The finding categories each check owns; a check fails when one of them needs action.
_CHECK_CATEGORIES = {"impact": ("equivalence", "coverage"), "contracts": ("api_compatibility", "contract_missing"),
                     "static_rules": ("static_rules", "rules_missing", "investigation_unavailable"), "boundaries": ("boundaries",), "replay": ("replay",),
                     "runtime": ("runtime",), "frontend": ("frontend",), "tests": ("test_integrity",)}
# Checks whose findings can block: when one could not run, nothing proves the gate may pass.
_BLOCKING_CHECKS = ("static_rules",)


def _finding(check_id: str, category: str, key: str, *, severity: str, confidence: str, effect: str,
             summary: str, evidence: list[dict[str, Any]], origin: str = CONFIRMED_SOURCE,
             acceptance_basis: str | None = None) -> dict[str, Any]:
    digest = hashlib.sha256(f"{category}\x1f{check_id}\x1f{key}".encode()).hexdigest()[:24]
    # The same evidence on another check of the same baseline shares this key, so an acceptance carries (clause 25).
    carried = hashlib.sha256(f"{category}\x1f{acceptance_basis or key}".encode()).hexdigest()[:24]
    if origin == INFERRED and effect == BLOCKS:  # inferred evidence never blocks (gap handling ADR)
        effect = NEEDS_ACCEPTANCE
    return {"finding_id": f"fnd_{digest}", "acceptance_key": f"acc_{carried}", "category": category,
            "severity": severity, "confidence": confidence, "effect": effect, "origin": origin,
            "summary": summary, "evidence": evidence, "acceptance": None}


def new_finding(check_id: str, category: str, key: str, *, severity: str, confidence: str, effect: str,
                summary: str, evidence: list[dict[str, Any]], origin: str = CONFIRMED_SOURCE) -> dict[str, Any]:
    """A finding with the gate's stable ids, for evidence judged outside this module (agent intent)."""
    return _finding(check_id, category, key, severity=severity, confidence=confidence, effect=effect,
                    summary=summary, evidence=evidence, origin=origin)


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


def _inferred_contract(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    """Gap handling clauses 1-3 and F5: route-level changes when no contract file was compared."""
    inferred = report.get("inferred_contract") or {}
    if inferred.get("state") == "unavailable":
        return [_finding(
            check_id, "contract_missing", "contract_missing", severity="low", confidence="unknown", effect=ADVISORY,
            origin=INFERRED,
            summary=("No API contract to compare and none could be inferred: " + (inferred.get("reason") or "")
                     + " Add an OpenAPI file to the project's contract sources to check API compatibility."),
            evidence=[{"type": "gap", "gap": "contract_missing", "reason": inferred.get("reason")}])]
    if inferred.get("state") != "done":
        return []
    out = []
    for item in inferred.get("changes") or []:
        severity = item.get("severity")
        if severity not in ("breaking", "risky"):
            continue
        key = "|".join(["inferred", *(str(item.get(k) or "") for k in ("code", "operation", "pointer"))])
        out.append(_finding(
            check_id, "api_compatibility", key, severity="high" if severity == "breaking" else "medium",
            confidence="probable", effect=NEEDS_ACCEPTANCE, origin=INFERRED,
            summary=f"{item.get('operation') or 'Route'}: {item.get('message') or item.get('code')}"
                    " (inferred from routes; no contract file)",
            evidence=[{"type": "inferred_contract_diff", "inferred_by": inferred.get("inferred_by"),
                       **{k: item.get(k) for k in ("code", "operation", "pointer", "severity")}}]))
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


def _drafted_rules(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    """Gap handling clauses 4-6, 9, F1-F4: matches of rules drafted for this change, or why none were drafted."""
    drafted = report.get("drafted_rules") or {}
    if drafted.get("state") == "unavailable":
        gap = drafted.get("gap") if drafted.get("gap") in ("rules_missing", "investigation_unavailable") else "rules_missing"
        fix = ("Allow source to go to the remote model for this project, or enable a rule pack."
               if gap == "investigation_unavailable" else "Enable a rule pack for this project.")
        return [_finding(
            check_id, gap, gap, severity="low", confidence="unknown", effect=ADVISORY, origin=INFERRED,
            summary=f"No rule pack is enabled and no rules could be drafted for this change: {drafted.get('reason', '')} {fix}",
            evidence=[{"type": "gap", "gap": gap, "reason": drafted.get("reason"),
                       "discarded": drafted.get("discarded", [])}])]
    if drafted.get("state") != "done":
        return []
    rules = {rule.get("pack_id"): rule for rule in drafted.get("rules") or []}
    out = []
    for item in drafted.get("introduced") or []:
        rule = rules.get(item.get("pack_id")) or {}
        key = f"drafted|{item.get('request')}|{item.get('file')}|{item.get('line')}"
        out.append(_finding(
            check_id, "static_rules", key, severity="medium", confidence="probable", effect=NEEDS_ACCEPTANCE,
            origin=INFERRED,
            summary=f"New match of a rule drafted for this change in {item.get('file')}:{item.get('line')}: "
                    f"{item.get('message') or item.get('request')} (drafted by the model; no rule pack enabled)",
            evidence=[{"type": "drafted_rule_match", "inferred_by": drafted.get("inferred_by"),
                       "request": item.get("request"), "rule_title": rule.get("title"), "model": rule.get("model"),
                       **{k: item.get(k) for k in ("rule", "severity", "file", "line")}}]))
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
    from regression.roles import production_symbols

    # Test, migration and generated code never block a release (triage clause 4).
    for row in [*production_symbols(report), *(report.get("impacted") or [])]:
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


def _boundaries(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    """Boundary rule findings carry their own effect: deterministic, decided by a rule and an edge."""
    out = []
    for item in report.get("boundary_findings") or []:
        effect = item.get("effect") if item.get("effect") in EFFECTS else ADVISORY
        out.append(_finding(
            check_id, "boundaries", f"{item.get('rule_id')}|{item.get('from')}|{item.get('to')}",
            severity="blocker" if effect == BLOCKS else "medium" if effect == NEEDS_ACCEPTANCE else "low",
            confidence="confirmed", effect=effect,
            summary=f"{item.get('from')} → {item.get('to')}: {item.get('message')}"
                    + (" (already in the base)" if item.get("existing") else ""),
            evidence=[{"type": "boundary", **{k: item.get(k) for k in ("rule_id", "version", "kind", "from", "to",
                                                                         "count", "examples", "existing")}}]))
    return out


BUNDLE_GROWTH_PERCENT, BUNDLE_GROWTH_BYTES = 10.0, 100_000


def _frontend(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    """Front-end release facts (frontend-release-checks spec, clause 10). They need acceptance or are advisory; they
    never block, since the gate blocks only on the deterministic evidence its decision names."""
    facts = report.get("frontend") or {}
    if not facts.get("available"):
        return []
    out: list[dict[str, Any]] = []

    def add(key: str, effect: str, summary: str, evidence: dict[str, Any]) -> None:
        out.append(_finding(check_id, "frontend", key, severity="medium" if effect == NEEDS_ACCEPTANCE else "low",
                            confidence="confirmed", effect=effect, summary=summary,
                            evidence=[{"type": "frontend", **evidence}]))

    bundle = facts.get("bundle") or {}
    if bundle.get("measured") and bundle.get("change", 0) > 0:
        large = bundle["change"] >= BUNDLE_GROWTH_BYTES or (bundle.get("change_percent") or 0) >= BUNDLE_GROWTH_PERCENT
        add("bundle", NEEDS_ACCEPTANCE if large else ADVISORY,
            f"The bundle grows {bundle['change']} bytes ({bundle.get('change_percent')}%), "
            f"from {bundle.get('base_total')} to {bundle.get('head_total')}.",
            {"fact": "bundle", **{k: bundle.get(k) for k in ("base_total", "head_total", "change", "change_percent")},
             "largest": (bundle.get("changed") or [])[:5] + (bundle.get("added") or [])[:5]})
    for name in (facts.get("env_vars") or {}).get("added") or []:
        add(f"env-added|{name}", NEEDS_ACCEPTANCE,
            f"Environment variable {name} is new: set it in the environment before releasing.",
            {"fact": "env_var_added", "name": name})
    for name in (facts.get("env_vars") or {}).get("removed") or []:
        add(f"env-removed|{name}", ADVISORY, f"Environment variable {name} is no longer read.",
            {"fact": "env_var_removed", "name": name})
    routes = facts.get("routes") or {}
    for path in routes.get("removed") or []:
        add(f"route-removed|{path}", NEEDS_ACCEPTANCE, f"Route {path} is removed.", {"fact": "route_removed", "path": path})
    for path in routes.get("added") or []:
        add(f"route-added|{path}", ADVISORY, f"Route {path} is added.", {"fact": "route_added", "path": path})
    for row in routes.get("guards_changed") or []:
        add(f"guards|{row['path']}|{','.join(row['head'])}", NEEDS_ACCEPTANCE,
            f"Route {row['path']} changes its guards: {', '.join(row['base']) or 'none'} -> {', '.join(row['head']) or 'none'}.",
            {"fact": "guards_changed", **row})
    for row in (facts.get("vulnerabilities") or {}).get("new") or []:
        serious = row.get("severity") in ("high", "critical")
        fix = " A fix is available." if row.get("fix_available") else ""
        add(f"vulnerable|{row['package']}|{row['severity']}", NEEDS_ACCEPTANCE if serious else ADVISORY,
            f"{row['package']} {row.get('range') or ''} is newly vulnerable ({row['severity']}): {row.get('title')}.{fix}"
            .replace("  ", " "), {"fact": "vulnerable_package", **row})
    for row in (facts.get("deprecated") or {}).get("new") or []:
        add(f"deprecated|{row['rule']}|{row['file']}", ADVISORY, f"{row['rule']} is newly used in {row['file']}.",
            {"fact": "deprecated_api", **row})
    return out


# Weakened-test signals that are certain from structure (agent-written-test-checks spec clause 18).
_CERTAIN_TEST_SIGNALS = {"test_removed", "test_skipped", "test_focused", "assertions_dropped", "assertion_loosened",
                         "threshold_lowered"}
_TEST_SIGNAL_WORDS = {
    "test_removed": "was removed", "test_skipped": "is now skipped", "test_focused": "is focused, so the other tests stop running",
    "assertions_dropped": "lost assertions", "assertion_loosened": "checks less strictly",
    "threshold_lowered": "was lowered", "expectation_changed": "expects a different value while the code it reaches changed",
    "mock_added": "now mocks code that changed", "snapshot_rewritten": "was rewritten while the code it records changed",
    "coverage_excluded": "leaves changed lines out of coverage", "mock_drift": "mocks a response the back end does not send",
}


def test_integrity_effect(row: dict[str, Any]) -> str:
    """Clauses 18-19: certain weakenings need a person's acceptance; the rest inform. None ever blocks
    (@.archcore/agent-test-checks/weakened-test-findings-need-a-person-in-the-release-gate.adr.md)."""
    signal, confidence = row.get("signal"), row.get("confidence")
    if signal in _CERTAIN_TEST_SIGNALS:
        return NEEDS_ACCEPTANCE
    if signal == "mock_drift":
        return NEEDS_ACCEPTANCE if confidence == "confirmed" else ADVISORY
    if signal == "expectation_changed" and (row.get("behavior_changed") or confidence == "confirmed"):
        return NEEDS_ACCEPTANCE
    return ADVISORY


def _test_integrity(check_id: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    """One finding per weakened-test finding (clause 17); acceptances key by signal, file and test (clause 20)."""
    section = report.get("test_changes") or {}
    out = []
    for row in section.get("findings") or []:
        signal, file, test_id = str(row.get("signal") or ""), str(row.get("file") or ""), str(row.get("test_id") or "")
        effect = test_integrity_effect(row)
        subject = f"{test_id} in {file}" if test_id and signal != "threshold_lowered" else (test_id or file)
        summary = f"{subject} {_TEST_SIGNAL_WORDS.get(signal, 'changed')}."
        if row.get("behavior_changed"):
            summary += " Replay or the other side shows the behavior changed: " + ", ".join(
                row.get("behavior_routes") or row.get("reaches") or []) + "."
        other = row.get("other_side") or {}
        if signal == "expectation_changed" and (other.get("reads_old_field") or other.get("stale_mocks")):
            # Clause 38: the front end still relies on what the test stopped expecting.
            summary += (f" Project {other.get('project_id')} still reads or mocks "
                        f"{', '.join(other.get('fields') or []) or 'the old response'} of {other.get('operation')}.")
        elif signal == "mock_drift" and other.get("operation"):
            summary += f" The mock no longer matches {other.get('operation')} in project {other.get('project_id')}."
        evidence = {"type": "test_change", **{key: row.get(key) for key in (
            "signal", "confidence", "file", "test_id", "line", "before", "after", "reaches", "behavior_changed",
            "other_side", "runner")}}
        out.append(_finding(check_id, "test_integrity", f"{signal}|{file}|{test_id}|{row.get('id')}",
                            severity=("high" if signal == "test_focused" else "medium") if effect != ADVISORY else "low",
                            confidence=str(row.get("confidence") or "probable"), effect=effect, summary=summary,
                            evidence=[evidence], acceptance_basis=f"{signal}|{file}|{test_id}"))
    return out


def findings_from_report(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Every finding a regression check report supports, most severe first, deduplicated by id."""
    check_id = str(report.get("check_id") or "")
    found = [*_contracts(check_id, report), *_inferred_contract(check_id, report), *_static_rules(check_id, report), *_drafted_rules(check_id, report), *_boundaries(check_id, report),
             *_routes(check_id, report),
             *_symbols(check_id, report), *_uncovered(check_id, report), *_frontend(check_id, report),
             *_test_integrity(check_id, report)]
    unique = list({f["finding_id"]: f for f in found}.values())
    unique.sort(key=lambda f: (EFFECTS.index(f["effect"]), SEVERITIES.index(f["severity"]), f["category"],
                               f["summary"], f["finding_id"]))
    return unique


# --- outcome and check statuses (clauses 13–15, 18–19, F4–F5, F7–F8) ---------------------------------

def _check_row(name: str, status: str, reason: str = "") -> dict[str, Any]:
    return {"name": name, "status": status, "reason": reason}


def _acts(findings: list[dict[str, Any]], name: str) -> bool:
    return any(f["effect"] != ADVISORY for f in findings if f["category"] in _CHECK_CATEGORIES[name])


def checks_for(report: dict[str, Any], findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per check; a reason accompanies every status other than ``passed``.

    Shared with agent verification, so both judge a report the same way
    (@.archcore/regression/agent-change-verification.spec.md clause 5).
    """
    def judged(name: str, failure: str) -> dict[str, Any]:
        return _check_row(name, FAILED, failure) if _acts(findings, name) else _check_row(name, PASSED)

    coverage = report.get("coverage")
    if coverage == "unavailable":
        impact = _check_row("impact", UNAVAILABLE, "Change impact is unavailable for this revision pair.")
    elif coverage == "partial":
        impact_info = report.get("impact") or {}
        reasons = [*(impact_info.get("coverage_reasons") or []),
                   *(f"{row.get('capability')}: {row.get('affects')}" for row in report.get("partial") or [])]
        if impact_info.get("truncated") and not reasons:
            reasons.append("the impact walk was truncated")
        impact = _check_row("impact", UNAVAILABLE, "Impact coverage is partial: " + ("; ".join(reasons) or "unstated"))
    else:
        impact = judged("impact", "Changed code may have changed behavior.")

    scan = report.get("static_rule_changes") or {}
    rule_findings = [f for f in findings if f["category"] == "static_rules" and f["effect"] != ADVISORY]
    if scan.get("state") == "done" and rule_findings and all(f["origin"] == INFERRED for f in rule_findings):
        rules = _check_row("static_rules", FAILED, "Rules drafted for this change match new code; "
                                                   "the project enables no rule pack.")
    elif scan.get("state") == "done":
        rules = judged("static_rules", "The candidate introduces Semgrep findings of blocking severity.")
    else:
        rules = _check_row("static_rules", UNAVAILABLE,
                           scan.get("reason") or "The report carries no Semgrep rule diff.")

    if report.get("tier", TIER_STATIC) == TIER_STATIC:
        replay = _check_row("replay", SKIPPED, "No replay ran for this check.")
    else:
        replay = judged("replay", "Replayed responses differ between baseline and candidate.")

    sentry = report.get("sentry")
    if not sentry:
        runtime = _check_row("runtime", UNAVAILABLE, "This check recorded no Sentry evidence.")
    elif not sentry.get("available"):
        runtime = _check_row("runtime", UNAVAILABLE, "Sentry evidence could not be read.")
    else:
        runtime = _check_row("runtime", PASSED)  # Sentry history is advisory: it informs, never fails

    inferred = report.get("inferred_contract") or {}
    if any(f["origin"] == INFERRED and f["effect"] != ADVISORY for f in findings if f["category"] == "api_compatibility") \
            and not any(f["origin"] == CONFIRMED_SOURCE and f["effect"] != ADVISORY
                        for f in findings if f["category"] == "api_compatibility"):
        contracts = _check_row("contracts", FAILED, "Routes inferred from code changed in a breaking or risky way; "
                                                    "the project has no contract file to compare.")
    elif inferred.get("state") == "unavailable" and not _acts(findings, "contracts"):
        contracts = _check_row("contracts", UNAVAILABLE, "No contract file to compare and no routes to infer one from.")
    else:
        contracts = judged("contracts", "The API contract changed in a breaking or risky way.")
    if "module_edges" not in report:
        boundaries = _check_row("boundaries", SKIPPED, "This check predates the module dependency diff.")
    elif report.get("module_edges") is None:
        boundaries = _check_row("boundaries", UNAVAILABLE, "The dependency graph could not be read.")
    else:
        boundaries = judged("boundaries", "The change adds dependencies that break a boundary rule.")

    facts = report.get("frontend")
    if not facts:
        frontend = _check_row("frontend", SKIPPED, "This check predates front-end release facts.")
    elif not facts.get("available"):
        frontend = _check_row("frontend", SKIPPED, facts.get("reason") or "No front-end facts for this pair.")
    elif _acts(findings, "frontend"):
        unmeasured = f" Not measured: {', '.join(facts['not_measured'])}." if facts.get("not_measured") else ""
        frontend = _check_row("frontend", FAILED, "Front-end changes need a person's acceptance." + unmeasured)
    elif facts.get("not_measured"):
        frontend = _check_row("frontend", UNAVAILABLE, "Not measured: " + ", ".join(facts["not_measured"])
                              + ". Upload the missing tool reports from CI.")
    else:
        frontend = _check_row("frontend", PASSED)
    section = report.get("test_changes")
    if not section:
        tests = _check_row("tests", SKIPPED, "This check predates the weakened-test check.")
    elif section.get("state") != "done":
        tests = _check_row("tests", UNAVAILABLE, section.get("reason") or "The tests of the two revisions were not compared.")
    else:
        tests = judged("tests", "Tests were weakened; a person must accept each change.")
    return [impact, contracts, rules, boundaries, replay, runtime, frontend, tests]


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
        return _result(check, INCOMPLETE, reason, [], [_check_row(name, UNAVAILABLE, why) for name in CHECKS])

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
