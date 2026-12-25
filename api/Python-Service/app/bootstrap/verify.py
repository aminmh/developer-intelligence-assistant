"""Whether generated tests are worth keeping, and what a change's tests reach, from uploaded reports.

Spec: @.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md (clauses 12-22). Decision:
@.archcore/test-bootstrapper/generated-tests-are-checked-from-reports-the-developer-uploads.adr.md.

A generated test is one whose suite, class or file carries the bundle's name (``RegressionCheck…``). Per test:

- ``unverified``: no result from the base version yet;
- ``wrong_on_base``: it failed on every base run, so it does not describe the base version;
- ``flaky``: it passed on some base runs and failed on others;
- ``passed_once``: it passed on the one base run uploaded;
- ``stable``: it passed on two or more base runs;
- ``behavior_changed`` (on top of a passing verdict): it failed on the candidate's latest run.
"""

from __future__ import annotations

import difflib
from typing import Any, Iterable

from regression.characterize import bundle_name

FAILED = {"failed", "error"}
MAX_CHANGED_FILES = 300      # files whose changed lines are counted; the rest are listed without line counts
MAX_FILE_BYTES = 1_000_000


def _generated(test: dict[str, Any], name: str) -> bool:
    """By class or file name; by suite name only when the runner reports neither (node:test's classname is
    "test"), since pytest and PHPUnit put many files in one suite."""
    own = " ".join([test.get("classname") or "", test.get("file") or ""])
    if name in own:
        return True
    generic = (test.get("classname") or "") in ("", "test") and not test.get("file")
    return generic and any(name in suite for suite in test.get("suites") or [])


def _key(test: dict[str, Any], name: str) -> tuple[str, str]:
    kind = "symbol" if f"{name}Characterization" in " ".join([test.get("classname") or "", test.get("file") or "",
                                                               *(test.get("suites") or [])]) else \
        "page" if ".pages." in (test.get("classname") or test.get("file") or "") or any(".pages." in s for s in test.get("suites") or []) \
        else "route"
    return kind, test.get("name") or ""


def verify_tests(check_id: str, reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Verdicts for the bundle's tests from every uploaded JUnit report, oldest first."""
    name = bundle_name(check_id)
    results: dict[tuple[str, str], dict[str, list[str]]] = {}
    others = {"base": {"passed": 0, "failed": 0}, "candidate": {"passed": 0, "failed": 0}}
    runs = {"base": 0, "candidate": 0}
    for report in reports:
        if report["kind"] != "junit":
            continue
        role = report["role"]
        runs[role] += 1
        for test in report["summary"].get("tests") or []:
            if test["status"] == "skipped":
                continue
            if _generated(test, name):
                entry = results.setdefault(_key(test, name), {"base": [], "candidate": []})
                entry[role].append(test["status"])
            else:
                others[role]["failed" if test["status"] in FAILED else "passed"] += 1
    rows = []
    for (kind, test_name), statuses in sorted(results.items()):
        base = statuses["base"]
        if not base:
            verdict = "unverified"
        elif all(status in FAILED for status in base):
            verdict = "wrong_on_base"
        elif any(status in FAILED for status in base):
            verdict = "flaky"
        else:
            verdict = "stable" if len(base) >= 2 else "passed_once"
        candidate = statuses["candidate"][-1] if statuses["candidate"] else None
        changed = verdict in ("stable", "passed_once") and candidate in FAILED
        rows.append({"kind": kind, "name": test_name, "verdict": verdict, "base_runs": len(base),
                     "base_failures": sum(1 for s in base if s in FAILED), "candidate": candidate,
                     "behavior_changed": changed})
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    counts["behavior_changed"] = sum(1 for row in rows if row["behavior_changed"])
    return {"bundle": name, "tests": rows, "counts": counts, "runs": runs, "other_tests": others}


def mutation_summary(reports: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The latest mutation report (candidate first, else base): totals and the files with most survivors."""
    latest = next((r for role in ("candidate", "base") for r in reversed(reports)
                   if r["kind"] == "mutation" and r["role"] == role), None)
    if latest is None:
        return None
    summary = latest["summary"]
    files = sorted(((path, row) for path, row in (summary.get("files") or {}).items()),
                   key=lambda item: (-item[1].get("survived", 0), item[0]))[:20]
    return {"report_id": latest["report_id"], "role": latest["role"], "tool": summary.get("tool"),
            "totals": summary.get("totals"), "score": summary.get("score"),
            "files": [{"file": path, **row} for path, row in files],
            # Older reports were parsed before survivors were kept (spec clause 31); they have none to show.
            "survivors": summary.get("survivors") or [],
            **({"survivors_note": summary["survivors_note"]} if summary.get("survivors_note") else {})}


# --- change coverage -------------------------------------------------------------------------------------

def changed_lines(base: str | None, candidate: str | None) -> set[int]:
    """Candidate line numbers that are new or changed relative to the base file."""
    new = (candidate or "").splitlines()
    if base is None:
        return set(range(1, len(new) + 1))
    lines: set[int] = set()
    matcher = difflib.SequenceMatcher(None, base.splitlines(), new, autojunk=False)
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            lines.update(range(j1 + 1, j2 + 1))
    return lines


def _match(path: str, files: set[str]) -> str | None:
    parts = path.replace("\\", "/").split("/")
    for start in range(len(parts)):
        candidate = "/".join(parts[start:])
        if candidate in files:
            return candidate
    return None


def reported_files(reports: list[dict[str, Any]], files: set[str]) -> set[str]:
    """The revision files the coverage and mutation reports name."""
    return {match for report in reports if report["kind"] != "junit"
            for path in report["summary"].get("files") or {} if (match := _match(path, files))}


def change_coverage(changed: dict[str, set[int]], reports: list[dict[str, Any]],
                    uncounted: Iterable[str] = ()) -> dict[str, Any] | None:
    """How many changed lines the candidate's latest coverage report marks as run.

    Only executable lines count (the ones the report lists); comments and blank lines are neither covered nor
    missed. Coverage paths are usually absolute, so they are matched to revision files by their trailing folders.
    ``uncounted`` are changed files past ``MAX_CHANGED_FILES``: listed, but without line counts.
    """
    latest = next((r for r in reversed(reports) if r["kind"] in ("cobertura", "clover", "lcov") and r["role"] == "candidate"),
                  None)
    if latest is None or not changed:
        return None
    coverage: dict[str, dict[str, set[int]]] = {}
    for path, row in (latest["summary"].get("files") or {}).items():
        match = _match(path, set(changed))
        if match:
            entry = coverage.setdefault(match, {"covered": set(), "missed": set()})
            entry["covered"].update(row.get("covered") or [])
            entry["missed"].update(row.get("missed") or [])
    rows = []
    for file, lines in sorted(changed.items()):
        entry = coverage.get(file)
        if entry is None:
            rows.append({"file": file, "changed": len(lines), "executable": None, "covered": None, "missed_lines": [],
                         "note": "not in the coverage report"})
            continue
        executable = lines & (entry["covered"] | entry["missed"])
        covered = lines & entry["covered"]
        rows.append({"file": file, "changed": len(lines), "executable": len(executable), "covered": len(covered),
                     "missed_lines": sorted(executable - covered)[:50]})
    uncounted = set(uncounted)
    named = reported_files([latest], uncounted)
    rows += [{"file": file, "changed": None, "executable": None, "covered": None, "missed_lines": [],
              "note": "changed lines not counted" if file in named else "not in the coverage report"}
             for file in sorted(uncounted)]
    executable = sum(row["executable"] or 0 for row in rows)
    covered = sum(row["covered"] or 0 for row in rows)
    return {"report_id": latest["report_id"], "files": rows, "executable": executable, "covered": covered,
            "rate": round(covered / executable, 4) if executable else None,
            "not_in_report": sum(1 for row in rows if row.get("note") == "not in the coverage report")}


def tests_to_run(report: dict[str, Any], tests: list[Any], changed_files: set[str],
                 consumers: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Existing tests to run for this change: the impact engine's tests, plus tests whose paths reach a changed
    route or that import a changed file; with ``consumers`` (``crossapp.consumer_views``), the front ends' tests
    that mock or call a changed route and the tests of the pages that call it."""
    from bootstrap.ranking import _tested

    found: dict[str, set[str]] = {}
    for row in report.get("tests") or []:
        if row.get("path"):
            found.setdefault(row["path"], set()).add("the impact walk reaches it from a changed symbol")
    for route in report.get("routes") or []:
        for file in _tested(route.get("path") or "", route.get("handler_path") or "", tests):
            found.setdefault(file, set()).add(f"reaches {route.get('method')} {route.get('path')}")
    for test in tests:
        for reference in test.references:
            if reference in changed_files:
                found.setdefault(test.file, set()).add(f"imports {reference}")
    rows = [{"file": file, "why": sorted(why)} for file, why in sorted(found.items())]
    if consumers:
        from testguard.crossapp import consumer_tests_to_run

        rows += consumer_tests_to_run(consumers, [r for r in report.get("routes") or [] if r.get("path")])
    return rows
