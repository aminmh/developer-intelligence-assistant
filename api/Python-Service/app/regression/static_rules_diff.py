"""Static rule changes between a base and a candidate revision (the regression check's diff scan).

Both revisions are scanned with the same Semgrep rules: the built-in ruleset, the project's enabled
rule packs and the enabled personal packs of whoever started the check. Version-gated rules
(``metadata.framework-versions``) run only on the revision whose installed versions match, so a
Laravel 10 upgrade pack checks the candidate even when the base is still on Laravel 9.

Findings are matched by a location-independent fingerprint (rule + normalized matched code), so
code that moved or whose file was renamed counts as unchanged, not as one fixed plus one new.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

MAX_LISTED = 100
BLOCKING_SEVERITIES = {"ERROR", "HIGH", "CRITICAL"}


def _scan(archive: bytes, packs: list[dict[str, Any]], exclusions: list[str]) -> dict[str, Any]:
    from code_quality.analyzers import installed_versions, run_semgrep
    from code_quality.service import inventory_archive

    _, _, files, _, _ = inventory_archive(archive, exclusions)
    return run_semgrep(archive, files, packs, autofix=True, installed=installed_versions(archive))


def _row(finding: dict[str, Any]) -> dict[str, Any]:
    return {key: finding.get(key) for key in ("file", "line", "rule", "category", "severity", "message", "fix_diff")
            if finding.get(key) is not None}


def _pair(base: list[dict[str, Any]], candidate: list[dict[str, Any]], key) -> tuple[list, list, int]:
    """Match findings with equal keys; return the unmatched base, unmatched candidate and pair count."""
    pool = Counter(key(f) for f in base)
    unmatched_candidate, paired = [], Counter()
    for finding in candidate:
        k = key(finding)
        if pool[k] > 0:
            pool[k] -= 1
            paired[k] += 1
        else:
            unmatched_candidate.append(finding)
    unmatched_base = []
    for finding in base:
        k = key(finding)
        if paired[k] > 0:
            paired[k] -= 1
        else:
            unmatched_base.append(finding)
    return unmatched_base, unmatched_candidate, len(candidate) - len(unmatched_candidate)


def diff_findings(base: list[dict[str, Any]], candidate: list[dict[str, Any]]) -> dict[str, Any]:
    """Introduced, fixed and unchanged findings.

    Pairs first on the matched lines (``context_fingerprint``), then on the matched code alone
    (``fingerprint``); neither includes the path or line number, so moved code stays unchanged.
    """
    def fallback(finding: dict[str, Any]) -> str:
        return f"{finding.get('rule')}|{finding.get('file')}|{finding.get('line')}"

    def context_key(finding: dict[str, Any]) -> str:
        return finding.get("context_fingerprint") or finding.get("fingerprint") or fallback(finding)

    def match_key(finding: dict[str, Any]) -> str:
        return finding.get("fingerprint") or fallback(finding)

    rest_base, rest_candidate, unchanged = _pair(base, candidate, context_key)
    fixed, introduced, moved = _pair(rest_base, rest_candidate, match_key)
    unchanged += moved
    order = {"CRITICAL": 0, "ERROR": 1, "HIGH": 1, "WARNING": 2, "MEDIUM": 2, "LOW": 3, "INFO": 4}
    introduced.sort(key=lambda f: (order.get(str(f.get("severity", "")).upper(), 5), f.get("file", ""), f.get("line", 0)))
    blocking = sum(1 for f in introduced if str(f.get("severity", "")).upper() in BLOCKING_SEVERITIES)
    return {"counts": {"introduced": len(introduced), "fixed": len(fixed), "unchanged": unchanged},
            "blocking": blocking,
            "introduced": [_row(f) for f in introduced[:MAX_LISTED]],
            "fixed": [_row(f) for f in fixed[:MAX_LISTED // 2]],
            "truncated": len(introduced) > MAX_LISTED or len(fixed) > MAX_LISTED // 2}


def rule_changes(project_id: str, base: Any, candidate: Any, created_by: str | None) -> dict[str, Any]:
    from code_quality.analyzers import BUILTIN_RULESET_VERSION, AnalyzerUnavailable
    from code_quality.rules import CustomRuleStore
    from code_quality.service import ReportStore

    packs = CustomRuleStore().enabled(created_by or "", project_id)
    exclusions = ReportStore().exclusions(project_id)
    try:
        before = _scan(base.archive_loader(), packs, exclusions)
        after = _scan(candidate.archive_loader(), packs, exclusions)
    except AnalyzerUnavailable as exc:
        return {"state": "unavailable", "reason": str(exc)[:300]}
    return {"state": "done", "engine": f"semgrep {after['version']}", "builtin_rules": BUILTIN_RULESET_VERSION,
            "rule_packs": [{"rule_id": p["rule_id"], "title": p["title"], "scope": p["scope"],
                            "content_hash": p["content_hash"]} for p in packs],
            "suppressed": {"base": before.get("suppressed", 0), "candidate": after.get("suppressed", 0)},
            **diff_findings(before["findings"], after["findings"])}
