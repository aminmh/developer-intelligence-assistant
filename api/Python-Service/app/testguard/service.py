"""The weakened-test check over one regression pair: the report section ``test_changes``.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 1-16 and Failure 1. Runs in the
regression check's static step on the two revisions' archives: ``test_assertions`` from the language plugins,
thresholds and snapshot files from configuration, and the changed symbols and routes the impact engine put in
the report. Nothing is executed.
"""

from __future__ import annotations

import io
import logging
import zipfile
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

from regression.behavior_links import link_behavior
from regression.changed_apps import sha_of
from testguard.compare import (
    Change, compare_coverage_ignores, compare_snapshots, compare_tests, compare_thresholds, counts,
    finding_id, sort_findings,
)
from testguard.config import snapshot_owner, thresholds

logger = logging.getLogger(__name__)

LANGUAGE_PLUGINS = ("python", "typescript", "php")
MAX_GAPS = 50
MAX_FILE_BYTES = 1_000_000


def _changed_lines(before: str | None, after: str | None) -> set[int]:
    from bootstrap.verify import changed_lines

    return changed_lines(before, after) if after is not None and after != before else set()


def _gaps(collection: Any, cases: list[Any], file_gaps: list[Any], tests: list[Any]) -> list[dict[str, Any]]:
    gaps = [{"language": gap.language, "file": gap.file, "reason": gap.reason} for gap in file_gaps]
    for gap in getattr(collection, "gaps", []) or []:
        if gap.get("framework") in LANGUAGE_PLUGINS and gap.get("kind") == "failed":
            gaps.append({"language": gap["framework"], "file": "", "reason": gap.get("reason") or "failed"})
    read = {case.file for case in cases} | {gap.file for gap in file_gaps}
    unread = sorted({test.file for test in tests if test.file not in read})
    for file in unread:  # Failure clause 1: tests of a language no plugin reads assertions for
        gaps.append({"language": file.rsplit(".", 1)[-1] if "." in file else "", "file": file,
                     "reason": "No test_assertions provider read this test file, so its changes are not compared."})
    return gaps[:MAX_GAPS]


def change_from_report(report: dict[str, Any], tests: list[Any]) -> Change:
    symbols = [row for row in report.get("symbols") or [] if row.get("role", "production") == "production"]
    return Change(changed_files={str(row.get("path")) for row in symbols if row.get("path")},
                  symbols=symbols, routes=list(report.get("routes") or []),
                  impact_tests={str(row.get("path")) for row in report.get("tests") or [] if row.get("path")},
                  references={test.file: tuple(test.references) for test in tests})


def check_contexts(base: Any, candidate: Any, report: dict[str, Any], *, tests: list[Any] | None = None,
                   registry: Any = None, crossapp: Any = None) -> dict[str, Any]:
    """``test_changes`` for two ``RevisionContext``s and the report's static evidence."""
    return _section([_compared(base, candidate, report, tests=tests, registry=registry)], report, crossapp)


@dataclass
class _Compared:
    """What the weakened-test check found in one application."""

    findings: list[dict[str, Any]]
    gaps: list[dict[str, Any]]
    base_tests: int
    cases: list[Any]                    # the candidate's ``TestCaseRecord``s

    def from_root(self, folder: str, several: bool) -> "_Compared":
        """Files named from the repository's root. With several applications a finding's id names its folder too, as
        two of them may have a test of the same name in a file of the same name."""
        from regression.changed_apps import from_root

        findings = [{**row, "file": folder + row["file"], **({"id": finding_id(folder, row["id"])} if several and folder else {})}
                    for row in self.findings]
        return _Compared(findings, [{**gap, "file": folder + gap["file"] if gap["file"] else ""} for gap in self.gaps],
                         self.base_tests, [from_root(case, folder) for case in self.cases])


def _compared(base: Any, candidate: Any, report: dict[str, Any], *, tests: list[Any] | None, registry: Any) -> _Compared:
    from agent.core.capability import Capability
    from agent.core.records import CoverageIgnoreRecord, TestCaseRecord, TestFileGapRecord, TestRecord
    from agent.core.evidence import collect_capabilities

    wanted = {Capability.TEST_ASSERTIONS} | ({Capability.TEST_CONVENTIONS} if tests is None else set())
    old = collect_capabilities(base, {Capability.TEST_ASSERTIONS}, registry)[Capability.TEST_ASSERTIONS]
    new_collections = collect_capabilities(candidate, wanted, registry)
    new = new_collections[Capability.TEST_ASSERTIONS]
    if tests is None:
        tests = [r for r in new_collections[Capability.TEST_CONVENTIONS].records if isinstance(r, TestRecord)]

    def of(collection: Any, kind: type) -> list[Any]:
        return [record for record in collection.records if isinstance(record, kind)]

    change = change_from_report(report, tests)
    ignores_after = of(new, CoverageIgnoreRecord)
    for file in {row.file for row in ignores_after}:
        change.changed_lines[file] = _changed_lines(base.read_text(file, MAX_FILE_BYTES),
                                                    candidate.read_text(file, MAX_FILE_BYTES))
    snapshots: dict[str, str] = {}
    for path in sorted(set(base.files) | set(candidate.files)):
        owner = snapshot_owner(path)
        if owner and base.read_text(path, MAX_FILE_BYTES) != candidate.read_text(path, MAX_FILE_BYTES):
            snapshots[path] = owner
    cases_after = of(new, TestCaseRecord)
    findings = [
        *compare_tests(of(old, TestCaseRecord), cases_after, change),
        *compare_thresholds(thresholds(base.read_text, base.files), thresholds(candidate.read_text, candidate.files)),
        *compare_snapshots(snapshots, change),
        *compare_coverage_ignores(of(old, CoverageIgnoreRecord), ignores_after, change),
    ]
    return _Compared(findings, _gaps(new, cases_after, of(new, TestFileGapRecord), tests), len(of(old, TestCaseRecord)), cases_after)


def _section(apps: list[_Compared], report: dict[str, Any], crossapp: Any) -> dict[str, Any]:
    findings = [finding for app in apps for finding in app.findings]
    cases_after = [case for app in apps for case in app.cases]
    cross_app = None
    if crossapp is not None:      # this project's test mocks against the back end it calls (clauses 33-36)
        try:
            drift, cross_app = crossapp(cases_after)
            findings += drift
        except Exception as exc:  # noqa: BLE001 — the single-side findings stand without the other side
            logger.warning("test_changes_crossapp_failed error_type=%s", type(exc).__name__)
            cross_app = {"state": "unavailable", "reason": "The back end could not be read to compare test mocks."}
    findings = sort_findings(findings)
    return {"state": "done", "findings": findings, "counts": counts(findings), "cross_app": cross_app,
            "gaps": [gap for app in apps for gap in app.gaps][:MAX_GAPS],
            "tests": {"base": sum(app.base_tests for app in apps), "candidate": len(cases_after)},
            "base_revision_id": report.get("base_revision_id"),
            "candidate_revision_id": report.get("candidate_revision_id")}


def _names(archive: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        return [info.filename for info in bundle.infolist() if not info.is_dir()]


def check_revisions(base: Any, candidate: Any, report: dict[str, Any], *, tests: list[Any] | None = None,
                    registry: Any = None, crossapp: Any = None) -> dict[str, Any]:
    """``test_changes`` for two loaded revisions (``archive_loader`` each), as the regression check runs it: every
    application that holds a changed file, each compared with its own tests. ``tests`` are the candidate's
    ``test_conventions`` of those applications, files named from the repository's root."""
    from regression.changed_apps import changed_apps, from_app, in_app, open_apps, unwrapped

    base_archive, candidate_archive = base.archive_loader(), candidate.archive_loader()
    apps = changed_apps(base_archive, candidate_archive)
    report = unwrapped(report, apps.wrapper)
    with ExitStack() as stack:
        old = stack.enter_context(open_apps(base_archive, apps, sha_of(base)))
        new = stack.enter_context(open_apps(candidate_archive, apps, sha_of(candidate)))
        found = [_compared(old[folder], new[folder], in_app(report, folder), registry=registry,
                           tests=None if tests is None else from_app(tests, folder, apps.folders)).from_root(folder, len(apps.folders) > 1)
                 for folder in apps.folders]
    return _section(found, report, crossapp)


_CASES: dict[tuple[str, str], tuple[list[Any], list[Any]]] = {}   # a revision never changes, so its tests can be kept
_CASES_KEPT = 16


def test_records_for(project_id: str, revision_id: str, *, loader: Any = None,
                     registry: Any = None) -> tuple[list[Any], list[Any]]:
    """(``TestCaseRecord``s, ``TestRecord``s) of one indexed revision (another project's, for the cross-app checks)."""
    key = (project_id, revision_id)
    if loader is None and registry is None and key in _CASES:
        return _CASES[key]
    found = _read_records(project_id, revision_id, loader=loader, registry=registry)
    if loader is None and registry is None:
        if len(_CASES) >= _CASES_KEPT:
            _CASES.pop(next(iter(_CASES)))
        _CASES[key] = found
    return found


def test_cases_for(project_id: str, revision_id: str, *, loader: Any = None, registry: Any = None) -> list[Any]:
    """The ``TestCaseRecord``s of one indexed revision."""
    return test_records_for(project_id, revision_id, loader=loader, registry=registry)[0]


def _read_records(project_id: str, revision_id: str, *, loader: Any = None,
                  registry: Any = None) -> tuple[list[Any], list[Any]]:
    from agent.core.capability import Capability
    from agent.core.records import TestCaseRecord, TestRecord
    from agent.core.evidence import archive_context, collect_capabilities

    if loader is None:
        from regression.service import _load_revision as loader
    revision = loader(project_id, revision_id)
    archive = revision.archive_loader()
    with archive_context(archive, _names(archive), sha_of(revision)) as context:
        collected = collect_capabilities(context, {Capability.TEST_ASSERTIONS, Capability.TEST_CONVENTIONS}, registry)
    return ([r for r in collected[Capability.TEST_ASSERTIONS].records if isinstance(r, TestCaseRecord)],
            [r for r in collected[Capability.TEST_CONVENTIONS].records if isinstance(r, TestRecord)])


def apply(report: dict[str, Any], base: Any, candidate: Any, *, tests: list[Any] | None = None,
          checker: Any = None) -> None:
    """Fill ``report["test_changes"]``; a failure leaves the rest of the report standing and says why."""
    try:
        if checker is None:
            from testguard.crossapp import consumer_checks

            project_id = report.get("project_id")
            cross = consumer_checks(project_id, report.get("candidate_revision_id")) if project_id else None
            report["test_changes"] = check_revisions(base, candidate, report, tests=tests, crossapp=cross)
        else:
            report["test_changes"] = checker(base, candidate, report, tests=tests)
    except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
        logger.warning("regression_test_changes_failed error_type=%s", type(exc).__name__)
        report["test_changes"] = {"state": "unavailable", "findings": [], "counts": {}, "gaps": [],
                                  "reason": "The tests of the two revisions could not be compared."}
        return
    if checker is None and report.get("project_id"):
        try:
            from testguard.crossapp import provider_checks

            provider_checks(report["project_id"])(report)
        except Exception as exc:  # noqa: BLE001 — single-side findings stand
            logger.warning("test_changes_escalation_failed error_type=%s", type(exc).__name__)
            report["test_changes"]["cross_app"] = {**(report["test_changes"].get("cross_app") or {}),
                                                   "consumers_reason": "The front ends could not be compared."}
    link_behavior(report)


__all__ = ["apply", "change_from_report", "check_contexts", "check_revisions", "section_for_check", "test_cases_for", "test_records_for"]


def section_for_check(store: Any, project_id: str, check_id: str) -> dict[str, Any]:
    """The ``test_changes`` of one check, or its state while it runs (Failure clause 3)."""
    check = store.get(project_id, check_id)
    head = {"project_id": project_id, "check_id": check_id, "base_revision_id": check.get("base_revision_id"),
            "candidate_revision_id": check.get("candidate_revision_id"), "check_state": check.get("state")}
    if check.get("state") != "done":
        reason = check.get("error") if check.get("state") == "failed" else "The regression check has not finished."
        return {**head, "state": check.get("state"), "reason": reason or "The regression check failed.",
                "findings": [], "gaps": [], "counts": {}}
    section = (check.get("report") or {}).get("test_changes")
    if not section:
        return {**head, "state": "skipped", "reason": "This check ran before the weakened-test check existed; run it again.",
                "findings": [], "gaps": [], "counts": {}}
    return {**head, **section}
