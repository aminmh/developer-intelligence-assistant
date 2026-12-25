"""Matching tests across a pair of revisions and the ten single-side signals of a weakened test.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 4-16. Pure functions over
``test_assertions`` records, thresholds, snapshot paths and the regression report's changed symbols and
routes: the same pair always gives the same findings and finding ids. No model takes part, and commit
authors are never read (@.archcore/agent-test-checks/weakened-tests-are-found-by-comparing-test-structure.adr.md).
"""

from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable

from agent.core.assertion_strength import NAMES, UNKNOWN, cut, loosened

CONFIRMED = "confirmed"
PROBABLE = "probable"

TEST_REMOVED = "test_removed"
TEST_SKIPPED = "test_skipped"
TEST_FOCUSED = "test_focused"
ASSERTIONS_DROPPED = "assertions_dropped"
ASSERTION_LOOSENED = "assertion_loosened"
THRESHOLD_LOWERED = "threshold_lowered"
EXPECTATION_CHANGED = "expectation_changed"
MOCK_ADDED = "mock_added"
SNAPSHOT_REWRITTEN = "snapshot_rewritten"
COVERAGE_EXCLUDED = "coverage_excluded"
MOCK_DRIFT = "mock_drift"
SIGNALS = (TEST_REMOVED, TEST_SKIPPED, TEST_FOCUSED, ASSERTIONS_DROPPED, ASSERTION_LOOSENED, THRESHOLD_LOWERED,
           EXPECTATION_CHANGED, MOCK_ADDED, SNAPSHOT_REWRITTEN, COVERAGE_EXCLUDED, MOCK_DRIFT)
_SKIPS = ("skip", "xfail", "todo")
MAX_FINDINGS = 500


@dataclass
class Change:
    """What changed in the pair, from the regression report and the two revisions' files."""

    changed_lines: dict[str, set[int]] = field(default_factory=dict)     # candidate file → new or changed lines
    changed_files: set[str] = field(default_factory=set)                 # added, modified or removed files
    symbols: list[dict[str, Any]] = field(default_factory=list)          # changed production symbols (fqn, path)
    routes: list[dict[str, Any]] = field(default_factory=list)           # impacted routes (method, path, fqn)
    impact_tests: set[str] = field(default_factory=set)                  # test files the impact walk reached
    references: dict[str, tuple[str, ...]] = field(default_factory=dict)  # test file → paths, imports, classes


def finding_id(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:20]


def _finding(signal: str, confidence: str, file: str, test_id: str, line: int, before: str, after: str, *,
             key: str = "", reaches: Iterable[str] = (), language: str = "", runner: str = "") -> dict[str, Any]:
    return {"id": finding_id(signal, file, test_id, key), "signal": signal, "confidence": confidence, "file": file,
            "test_id": test_id, "line": line, "before": cut(before), "after": cut(after),
            "reaches": sorted(set(reaches))[:20], "behavior_changed": False, "other_side": None,
            "language": language, "runner": runner}


# ── matching ──────────────────────────────────────────────────────────────────

def match(base: list[Any], candidate: list[Any]) -> tuple[list[tuple[Any, Any]], list[Any], list[Any]]:
    """(matched pairs, removed base tests, added candidate tests). Pairs match by file and ``test_id``; a removed
    and an added test with the same non-empty ``body_digest`` are a move (spec clause 4)."""
    by_key = {(case.file, case.test_id): case for case in candidate}
    pairs, removed = [], []
    used: set[tuple[str, str]] = set()
    for case in base:
        other = by_key.get((case.file, case.test_id))
        if other is not None:
            pairs.append((case, other))
            used.add((case.file, case.test_id))
        else:
            removed.append(case)
    added = [case for case in candidate if (case.file, case.test_id) not in used]
    moved_from: list[Any] = []
    pool: dict[str, list[Any]] = {}
    for case in added:
        if case.body_digest:
            pool.setdefault(case.body_digest, []).append(case)
    for case in removed:
        options = pool.get(case.body_digest) if case.body_digest else None
        if options:
            other = options.pop(0)
            pairs.append((case, other))
            moved_from.append(case)
            added = [item for item in added if item is not other]
    removed = [case for case in removed if case not in moved_from]
    return pairs, removed, added


def align(base: tuple[Any, ...], candidate: tuple[Any, ...]) -> tuple[list[tuple[Any, Any]], list[Any]]:
    """Assertions at the same place: (pairs, base assertions with no counterpart). Aligned by what they check."""
    def key(assertion: Any) -> str:
        return assertion.subject_digest or f"kind:{assertion.kind}"

    matcher = difflib.SequenceMatcher(None, [key(a) for a in base], [key(a) for a in candidate], autojunk=False)
    pairs, dropped = [], []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            pairs.extend(zip(base[i1:i2], candidate[j1:j2]))
        elif tag == "replace":
            width = min(i2 - i1, j2 - j1)
            pairs.extend(zip(base[i1:i1 + width], candidate[j1:j1 + width]))
            dropped.extend(base[i1 + width:i2])
        elif tag == "delete":
            dropped.extend(base[i1:i2])
    return pairs, dropped


def describe(assertion: Any) -> str:
    strength = NAMES.get(assertion.strength, "unknown")
    expected = f"({assertion.expected_text})" if assertion.expected_text else ""
    # `assertNotNull`, `not.toBe` and `assertIsNot` name their negation already.
    named = "not" in assertion.kind.lower().replace("nothing", "")
    return f"{'not ' if assertion.negated and not named else ''}{assertion.kind}{expected} [{strength}]"


# ── reach ─────────────────────────────────────────────────────────────────────

def _norm(value: str) -> str:
    value = value.replace("\\", ".").replace("::", ".").replace("#", ".").replace("/", ".").replace("->", ".")
    for suffix in (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".php"):
        if value.endswith(suffix):
            value = value[: -len(suffix)]
            break
    return value.strip(".")


def symbol_keys(symbol: dict[str, Any]) -> set[str]:
    """Names a changed symbol is known by: its graph name, and its file plus last name part."""
    fqn, path = str(symbol.get("fqn") or ""), str(symbol.get("path") or "")
    keys = {_norm(fqn)} if fqn else set()
    last = fqn.replace("::", "\\").replace("#", "\\").split("\\")[-1].rsplit(".", 1)[-1] if fqn else ""
    if path and last:
        keys.add(f"{_norm(path)}.{last}")
    return {key for key in keys if key}


def _covers(target: str, keys: set[str]) -> bool:
    """A mock of ``target`` reaches a symbol: the same name, a module or class around it, or a member of it."""
    target = _norm(target)
    return bool(target) and any(key == target or key.startswith(target + ".") or target.startswith(key + ".")
                                for key in keys)


def _segments(path: str) -> list[str]:
    return [part for part in path.split("?", 1)[0].strip("/").split("/") if part]


def route_matches(template: str, concrete: str) -> bool:
    """``/orders/{id}`` (or ``<id>``, ``:id``, ``[id]``) matches ``/orders/3``."""
    left, right = _segments(template), _segments(concrete)
    if len(left) != len(right):
        return False
    for a, b in zip(left, right):
        if a == b or a[:1] in "{<:[" or b[:1] in "{<:[":
            continue
        return False
    return True


def reach(test_file: str, change: Change) -> list[str]:
    """What changed code a test file reaches: routes it requests, changed symbols it imports or names, changed
    files it imports, and the impact walk's tests."""
    found: set[str] = set()
    references = change.references.get(test_file, ())
    symbol_index = [(symbol, symbol_keys(symbol)) for symbol in change.symbols]
    for reference in references:
        if reference.startswith("/"):
            for route in change.routes:
                if route_matches(str(route.get("path") or ""), reference):
                    found.add(f"{route.get('method') or 'ANY'} {route.get('path')}".strip())
            continue
        normalized = _norm(reference.removeprefix("name:"))
        for symbol, keys in symbol_index:
            if any(key == normalized or key.startswith(normalized + ".") for key in keys):
                found.add(str(symbol.get("fqn") or symbol.get("path")))
        if reference in change.changed_files:
            found.add(reference)
    if not found and test_file in change.impact_tests:
        found.add("changed code (impact walk)")
    return sorted(found)


# ── signals ───────────────────────────────────────────────────────────────────

def compare_tests(base: list[Any], candidate: list[Any], change: Change) -> list[dict[str, Any]]:
    """Signals from the tests themselves: clauses 5-9, 11 and 12."""
    findings: list[dict[str, Any]] = []
    pairs, removed, added = match(base, candidate)
    changed_symbol_keys = set().union(*(symbol_keys(symbol) for symbol in change.symbols)) if change.symbols else set()
    reach_cache: dict[str, list[str]] = {}

    def reaches(file: str) -> list[str]:
        if file not in reach_cache:
            reach_cache[file] = reach(file, change)
        return reach_cache[file]

    for case in removed:
        findings.append(_finding(TEST_REMOVED, CONFIRMED, case.file, case.test_id, case.line,
                                 f"{case.test_id} ({len(case.assertions)} assertions)", "removed",
                                 language=case.language, runner=case.runner))
    for old, new in pairs:
        common = {"language": new.language, "runner": new.runner}
        if new.marker in _SKIPS and old.marker not in _SKIPS:
            findings.append(_finding(TEST_SKIPPED, CONFIRMED, new.file, new.test_id, new.line, old.marker_text or "runs",
                                     new.marker_text or new.marker, key=new.marker, **common))
        if new.marker == "focus" and old.marker != "focus":
            findings.append(_finding(TEST_FOCUSED, CONFIRMED, new.file, new.test_id, new.line, old.marker_text or "runs",
                                     new.marker_text or "focus", **common))
        aligned, dropped = align(old.assertions, new.assertions)
        if len(new.assertions) < len(old.assertions):
            gone = dropped or list(old.assertions[len(new.assertions):])
            findings.append(_finding(ASSERTIONS_DROPPED, CONFIRMED, new.file, new.test_id,
                                     gone[0].line if gone else new.line,
                                     f"{len(old.assertions)} assertions; dropped: " + "; ".join(describe(a) for a in gone[:5]),
                                     f"{len(new.assertions)} assertions", **common))
        for index, (before, after) in enumerate(aligned):
            if loosened(before.strength, after.strength):
                findings.append(_finding(ASSERTION_LOOSENED, CONFIRMED, new.file, new.test_id, after.line,
                                         describe(before), describe(after), key=f"{before.subject_digest}:{index}",
                                         **common))
            elif (before.expected_digest and after.expected_digest and before.expected_digest != after.expected_digest
                  and after.strength != UNKNOWN):
                reached = reaches(new.file)
                if reached:
                    findings.append(_finding(EXPECTATION_CHANGED, PROBABLE, new.file, new.test_id, after.line,
                                             describe(before), describe(after),
                                             key=f"{before.subject_digest}:{before.expected_digest}:{after.expected_digest}",
                                             reaches=reached, **common))
        gained = [target for target in new.mocks if target not in old.mocks]
        findings += _mock_findings(new, gained, changed_symbol_keys, reaches)
    for new in added:
        common = {"language": new.language, "runner": new.runner}
        if new.marker == "focus":
            findings.append(_finding(TEST_FOCUSED, CONFIRMED, new.file, new.test_id, new.line, "new test",
                                     new.marker_text or "focus", **common))
        findings += _mock_findings(new, list(new.mocks), changed_symbol_keys, reaches)
    return findings


def _mock_findings(case: Any, targets: list[str], keys: set[str], reaches: Any) -> list[dict[str, Any]]:
    return [_finding(MOCK_ADDED, PROBABLE, case.file, case.test_id, case.line, "not mocked", f"mocks {target}",
                     key=target, reaches=reaches(case.file), language=case.language, runner=case.runner)
            for target in targets if _covers(target, keys)]


def compare_thresholds(base: list[Any], candidate: list[Any]) -> list[dict[str, Any]]:
    """Clause 10: a coverage or mutation threshold lower in the candidate, or gone from the same file."""
    after = {(row.file, row.key): row for row in candidate}
    findings = []
    for row in base:
        new = after.get((row.file, row.key))
        if new is None:
            findings.append(_finding(THRESHOLD_LOWERED, CONFIRMED, row.file, row.key, row.line,
                                     f"{row.key} = {row.value:g}", "removed", key=row.key))
        elif new.value < row.value:
            findings.append(_finding(THRESHOLD_LOWERED, CONFIRMED, row.file, row.key, new.line,
                                     f"{row.key} = {row.value:g}", f"{row.key} = {new.value:g}", key=row.key))
    return findings


def compare_snapshots(snapshots: dict[str, str], change: Change) -> list[dict[str, Any]]:
    """Clause 13: snapshot files changed in the pair whose test reaches code that changed too.

    ``snapshots`` maps each changed snapshot file to the test file that writes it."""
    findings = []
    for snapshot, owner in sorted(snapshots.items()):
        reached = reach(owner, change)
        if reached:
            findings.append(_finding(SNAPSHOT_REWRITTEN, PROBABLE, snapshot, owner, 1, "recorded snapshot",
                                     "rewritten", reaches=reached))
    return findings


def compare_coverage_ignores(base: list[Any], candidate: list[Any], change: Change) -> list[dict[str, Any]]:
    """Clause 14: coverage-exclusion comments added on changed lines (more of the same comment than before)."""
    def key(row: Any) -> tuple[str, str]:
        return row.file, " ".join(row.text.split())

    before: dict[tuple[str, str], int] = {}
    for row in base:
        before[key(row)] = before.get(key(row), 0) + 1
    after: dict[tuple[str, str], int] = {}
    for row in candidate:
        after[key(row)] = after.get(key(row), 0) + 1
    findings, reported = [], {}
    for row in candidate:
        group = key(row)
        excess = after[group] - before.get(group, 0)
        if excess <= 0 or row.line not in change.changed_lines.get(row.file, set()) or reported.get(group, 0) >= excess:
            continue
        reported[group] = reported.get(group, 0) + 1
        findings.append(_finding(COVERAGE_EXCLUDED, CONFIRMED, row.file, "", row.line, "measured", row.text,
                                 key=f"{row.line}:{group[1]}", language=row.language))
    return findings


def link_behavior(report: dict[str, Any]) -> None:
    """Clause 15: an ``expectation_changed`` finding on a route with replay differences or a suspected regression
    says the test was updated to match a behavior change, and lists that route."""
    section = report.get("test_changes")
    if not isinstance(section, dict):
        return
    changed_routes = set()
    for route in report.get("routes") or []:
        replay = route.get("replay") or {}
        if route.get("verdict") == "suspected_regression" or replay.get("differing"):
            changed_routes.add(f"{route.get('method') or 'ANY'} {route.get('path')}".strip())
    for finding in section.get("findings") or []:
        if finding.get("signal") != EXPECTATION_CHANGED:
            continue
        other = finding.get("other_side") or {}
        hits = {route for route in finding.get("reaches") or [] if route in changed_routes}
        if other.get("coordinated") and other.get("operation"):      # clause 39: the front end changed to match
            hits.add(other["operation"])
        finding["behavior_changed"] = bool(hits)
        finding["behavior_routes"] = sorted(hits)


def counts(findings: list[dict[str, Any]]) -> dict[str, int]:
    found = {signal: 0 for signal in SIGNALS}
    for finding in findings:
        found[finding["signal"]] = found.get(finding["signal"], 0) + 1
    return {signal: count for signal, count in found.items() if count}


def sort_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {signal: index for index, signal in enumerate(SIGNALS)}
    unique = {finding["id"]: finding for finding in findings}
    return sorted(unique.values(), key=lambda f: (order.get(f["signal"], 99), f["file"], f["test_id"], f["line"]))[:MAX_FINDINGS]


__all__ = ["CONFIRMED", "PROBABLE", "Change", "SIGNALS", "align", "compare_coverage_ignores", "compare_snapshots",
           "compare_tests", "compare_thresholds", "counts", "link_behavior", "match", "reach", "route_matches",
           "sort_findings"]
