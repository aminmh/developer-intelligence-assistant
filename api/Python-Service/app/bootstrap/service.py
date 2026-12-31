"""Load revisions, history, Sentry issues and reports for the bootstrapper's two answers.

- ``priorities``: where to test first on one revision (spec clauses 1-6).
- ``verification``: what uploaded reports say about a regression check's generated tests, the change's coverage,
  which existing tests to run for the change (spec clauses 12-22), and the result with its next steps
  (@.archcore/test-bootstrapper/test-readiness.spec.md).
- ``readiness``: whether tests cover code that is about to change (the same spec).
"""

from __future__ import annotations

import io
import zipfile
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any, Callable

from bootstrap import reports as report_formats

ROLES = ("base", "candidate")
MAX_COMPLEXITY_FILES = 3000


class BootstrapError(ValueError):
    """The request cannot be served as asked; the message says why."""


def _names(archive: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        return [info.filename for info in bundle.infolist() if not info.is_dir()]


def _sentry_issues(project_id: str) -> list[dict[str, Any]] | None:
    """The project's stored Sentry issues; None when Sentry is not connected."""
    from modules.registry import why_off

    if why_off("check-ins"):
        return None
    try:
        from telemetry.sentry.connection import SentryConnectionStore
        from telemetry.sentry.store import SentryIssueStore

        if SentryConnectionStore().get(project_id) is None:
            return None
        return SentryIssueStore().issues(project_id, limit=1000)
    except Exception:  # noqa: BLE001 — Sentry evidence is optional
        return None


def _history(project_id: str, snapshot: dict[str, Any]) -> tuple[Any, str | None]:
    """(Churn or None, note) from the history stored with a Git-synced revision."""
    from bootstrap.churn import churn_from_history
    from infra.git_history import load_history

    try:
        data = load_history(project_id, snapshot)
    except Exception:  # noqa: BLE001 — storage trouble only removes a factor
        return None, "The stored Git history could not be loaded, so change frequency is left out."
    if data is None:
        return None, None
    try:
        return churn_from_history(data, snapshot["commit_sha"]), None
    except (ValueError, OSError) as exc:
        return None, f"{exc} Change frequency is left out."


def _consumers(project_id: str, notes: list[str]) -> list[dict[str, Any]] | None:
    """The front ends calling this project (spec agent-written-test-checks#41-43); None when none is linked."""
    from testguard.crossapp import consumer_views

    try:
        views = consumer_views(project_id, notes=notes)
    except Exception:  # noqa: BLE001 — the ranking stands without the front ends
        notes.append("The linked front ends could not be read, so their calls are left out.")
        return None
    return views or None


def priorities(project_id: str, revision_id: str, *, loader: Callable[[str, str], Any] | None = None,
               sentry: Callable[[str], list[dict[str, Any]] | None] = _sentry_issues,
               history: Callable[[str, dict[str, Any]], tuple[Any, str | None]] = _history,
               consumers: Callable[[str, list[str]], list[dict[str, Any]] | None] = _consumers) -> dict[str, Any]:
    from agent.core.capability import Capability
    from bootstrap.churn import map_paths
    from bootstrap.complexity import GRAMMARS, measure
    from bootstrap.ranking import Evidence, errors_by_file, rank
    from agent.core.evidence import archive_context, collect_capabilities
    from modules.registry import why_off

    if loader is None:
        from regression.service import _load_revision as loader
    revision = loader(project_id, revision_id)
    archive = revision.archive_loader()
    with archive_context(archive, _names(archive)) as context:
        collected = collect_capabilities(context, {Capability.ROUTE_ANALYSIS, Capability.PAGE_ROUTES,
                                                   Capability.TEST_CONVENTIONS})
        files = set(context.files)
        complexity = {}
        for path in sorted(files)[:MAX_COMPLEXITY_FILES * 4]:
            if len(complexity) >= MAX_COMPLEXITY_FILES:
                break
            if "." + path.rsplit(".", 1)[-1].lower() not in GRAMMARS or "node_modules/" in path or path.startswith("vendor/"):
                continue
            text = context.read_text(path, 500_000)
            measured = measure(path, text.encode("utf-8")) if text is not None else None
            if measured is not None:
                complexity[path] = measured
    churn, history_note = history(project_id, revision.snapshot)
    issues = sentry(project_id)
    consumer_notes: list[str] = []
    views = consumers(project_id, consumer_notes)
    evidence = Evidence(
        files=files, routes=list(collected[Capability.ROUTE_ANALYSIS].records),
        pages=list(collected[Capability.PAGE_ROUTES].records), tests=list(collected[Capability.TEST_CONVENTIONS].records),
        complexity=complexity, churn=map_paths(churn.files, files) if churn else None,
        errors=errors_by_file(issues, files) if issues is not None else None,
        history={"commits": churn.commits, "since": churn.since, "shallow": churn.shallow} if churn else None,
        consumers=views)
    result = rank(evidence)
    result["notes"] += consumer_notes
    if issues is None and (off := why_off("check-ins")):
        result["notes"].append(f"Sentry errors are left out. {off}")
    if history_note:
        result["notes"].insert(0, history_note)
    gaps = [gap["reason"] for capability in (Capability.ROUTE_ANALYSIS, Capability.TEST_CONVENTIONS)
            for gap in collected[capability].gaps if "does not provide" not in gap["reason"]]
    if not collected[Capability.ROUTE_ANALYSIS].providers and not collected[Capability.PAGE_ROUTES].providers:
        gaps.append("No supported framework was detected, so there are no routes or pages to rank; the file list "
                    "still ranks source files.")
    result["notes"] += gaps
    return {"project_id": project_id, "revision_id": revision_id, **result}


# --- reports --------------------------------------------------------------------------------------------

def upload_report(store: Any, project_id: str, check_id: str, body: Any, user_id: str | None = None) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise BootstrapError("Send a JSON object with role and content.")
    role = body.get("role")
    if role not in ROLES:
        raise BootstrapError("role must be 'base' or 'candidate': which version the tests ran on.")
    content = body.get("content")
    if not isinstance(content, str) or not content.strip():
        raise BootstrapError("content must be the report's text.")
    kind = body.get("kind") or None
    label = body.get("label")
    if label is not None and (not isinstance(label, str) or len(label) > 120):
        raise BootstrapError("label must be text of at most 120 characters.")
    try:
        summary = report_formats.parse(content, kind)
    except report_formats.ReportError as exc:
        raise BootstrapError(str(exc)) from exc
    kind = summary.pop("kind")
    try:
        saved = store.add_report(project_id, check_id, kind, role, summary, label=label, created_by=user_id)
    except ValueError as exc:
        raise BootstrapError(str(exc)) from exc
    return _brief(saved)


def _brief(report: dict[str, Any]) -> dict[str, Any]:
    summary = report.get("summary") or {}
    brief = {key: report[key] for key in ("report_id", "kind", "role", "label", "created_at")}
    if report["kind"] == "junit":
        brief["counts"] = summary.get("counts")
    elif report["kind"] == "mutation":
        brief["score"], brief["totals"] = summary.get("score"), summary.get("totals")
    else:
        brief["rate"], brief["lines"] = summary.get("rate"), summary.get("lines")
    return brief


def list_reports(store: Any, project_id: str, check_id: str) -> list[dict[str, Any]]:
    return [_brief(report) for report in store.reports(project_id, check_id)]


@dataclass
class Change:
    """What differs between a check's two versions."""

    lines: dict[str, set[int]] = field(default_factory=dict)      # changed candidate lines per file
    uncounted: list[str] = field(default_factory=list)            # changed files past the limit
    tests: list[Any] = field(default_factory=list)                # the candidate's ``test_conventions``
    files: set[str] = field(default_factory=set)                  # files of both versions
    code: set[str] = field(default_factory=set)                   # changed files that can change behavior
    added: list[str] = field(default_factory=list)                # code files the base does not have
    removed: dict[str, set[int]] = field(default_factory=dict)    # base code lines with nothing in their place
    base_commit: str | None = None
    links: Any = None                                             # the candidate's ``bootstrap.links.SourceLinks``
    links_failed: bool = False                                    # a language's imports could not be read
    outside: list[str] = field(default_factory=list)              # changed code outside the app DIA reads, from the root
    app: str = ""                                                 # that app's folder; "" for the whole repository
    read: bool = False                                            # False when the sources could not be read


def _changed(project_id: str, check: dict[str, Any], loader: Callable[[str, str], Any],
             reports: list[dict[str, Any]]) -> Change:
    """The change's lines and tests. Files the uploaded reports name come first, so the limit drops the least."""
    from agent.core.capability import Capability
    from bootstrap.links import build
    from bootstrap.readiness import is_code
    from bootstrap.verify import MAX_CHANGED_FILES, MAX_FILE_BYTES, changed_lines, removed_lines, reported_files
    from agent.core.evidence import archive_context, collect_capabilities
    from regression.roles import GENERATED, TEST, role_for

    before_change = loader(project_id, check["base_revision_id"])
    base = before_change.archive_loader()
    candidate = loader(project_id, check["candidate_revision_id"]).archive_loader()
    changed: dict[str, set[int]] = {}
    uncounted: list[str] = []
    with ExitStack() as stack:
        old = stack.enter_context(archive_context(base, _names(base)))
        new = stack.enter_context(archive_context(candidate, _names(candidate)))
        collected = collect_capabilities(new, {Capability.TEST_CONVENTIONS, Capability.CODE_ROLES, Capability.ROUTE_ANALYSIS,
                                               Capability.SOURCE_LINKS})
        tests = list(collected[Capability.TEST_CONVENTIONS].records)
        roles, prefix = collected[Capability.CODE_ROLES].records, getattr(new, "root_prefix", "")
        old_files = set(old.files)
        linked = collected[Capability.SOURCE_LINKS]
        links = build(linked.records, tests, collected[Capability.ROUTE_ANALYSIS].records, set(new.files))

        def code(path: str) -> bool:
            return is_code(path) and role_for(path, roles, prefix)[0] not in (TEST, GENERATED)

        removed = {path: gone for path in sorted(old_files - set(new.files)) if code(path)
                   if (gone := removed_lines(old.read_text(path, MAX_FILE_BYTES), None))}
        outside = [path for path in _changed_outside(base, candidate, prefix) if code(path)]
        named = reported_files(reports, set(new.files))
        for path in sorted(new.files, key=lambda file: (file not in named, file)):
            after = new.read_text(path, MAX_FILE_BYTES)
            before = old.read_text(path, MAX_FILE_BYTES) if path in old_files else None
            if after is None or after == before:
                continue
            if len(changed) >= MAX_CHANGED_FILES:
                uncounted.append(path)
                continue
            lines = changed_lines(before, after)
            if lines:
                changed[path] = lines
            if before is not None and code(path) and (gone := removed_lines(before, after)):
                removed[path] = gone
        uncounted += outside
        touched = {path for path in [*changed, *uncounted] if code(path)}
    snapshot = getattr(before_change, "snapshot", None) or {}
    return Change(lines=changed, uncounted=uncounted, tests=tests, files=old_files | set(new.files),
                  code=touched | set(removed), added=sorted(touched - old_files - (set(outside) & set(_names(base)))), removed=removed,
                  base_commit=snapshot.get("commit_sha"), links=links,
                  outside=outside, app=prefix.rstrip("/"),
                  links_failed=any(gap.get("kind") in ("failed", "wrong_type") for gap in linked.gaps), read=True)


def _changed_outside(base: bytes, candidate: bytes, prefix: str) -> list[str]:
    """Changed files outside the app folder the plugins read: nothing else here sees them."""
    import io
    import zipfile

    if not prefix:
        return []
    checksums = [{info.filename: info.CRC for info in zipfile.ZipFile(io.BytesIO(archive)).infolist() if not info.is_dir()}
                 for archive in (base, candidate)]
    return sorted(path for path in {*checksums[0], *checksums[1]}
                  if not path.startswith(prefix) and checksums[0].get(path) != checksums[1].get(path))


def _survivors_on(changed: dict[str, set[int]], survivors: list[dict[str, Any]]) -> dict[str, Any]:
    """Survivors on the change's lines (agent-written-test-checks spec clause 25). Reports name files by the path
    the tool saw, often absolute, so a survivor matches a changed file that ends its path."""
    def lines_of(path: str) -> set[int] | None:
        path = path.replace("\\", "/")
        return next((lines for name, lines in changed.items() if path == name or path.endswith("/" + name)), None)

    rows = [row for row in survivors if row.get("line") in (lines_of(str(row.get("file") or "")) or set())]
    return {"survivors": len(rows), "rows": rows[:40],
            "note": "Counts survivors the report kept (at most 200); killed mutants are not kept per line, so there is "
                    "no score for changed lines alone."}


def verification(store: Any, project_id: str, check_id: str, *, loader: Callable[[str, str], Any] | None = None,
                 consumers: Callable[[str, list[str]], list[dict[str, Any]] | None] = _consumers) -> dict[str, Any]:
    from bootstrap.verify import change_coverage, compare_tests, mutation_summary, tests_to_run, verify_tests

    if loader is None:
        from regression.service import _load_revision as loader
    check = store.get(project_id, check_id)
    if check["state"] != "done":
        raise BootstrapError("Run the static check first: verification compares against its report.")
    uploaded = store.reports(project_id, check_id)
    notes = []
    change = Change()
    try:
        change = _changed(project_id, check, loader, uploaded)
    except Exception:  # noqa: BLE001 — the verdicts still stand without the change's lines
        notes.append("The two revisions' sources could not be read, so change coverage and tests to run are left out.")
    changed, uncounted, tests = change.lines, change.uncounted, change.tests
    if change.outside:
        notes.append(f"DIA reads one app of a repository, here {change.app}. Tests and changed lines are not known for the "
                     f"changed code outside it: {', '.join(change.outside[:5])}"
                     + (f" and {len(change.outside) - 5} more." if len(change.outside) > 5 else "."))
    if past := len(uncounted) - len(change.outside):
        notes.append(f"{len(changed) + past} files changed. Changed lines are counted for {len(changed)} of "
                     f"them, files your reports name first; the other {past} are listed without line counts.")
    views = consumers(project_id, notes) if check["report"].get("routes") else None
    mutation = mutation_summary(uploaded)
    if mutation is not None and changed:
        mutation["changed_lines"] = _survivors_on(changed, mutation.get("survivors") or [])
    comparison = compare_tests(uploaded, change.files)
    result = {"check_id": check_id, **verify_tests(check_id, uploaded), "comparison": comparison, "mutation": mutation,
              "change_coverage": change_coverage(changed, uploaded, uncounted),
              "tests_to_run": tests_to_run(check["report"], tests, {*changed, *uncounted}, views, change.links)
              if changed or check["report"].get("tests") or views else [],
              "changed_files": len(changed) + len(uncounted), "reports": [_brief(report) for report in uploaded], "notes": notes}
    if not uploaded:
        result["notes"].append("No reports uploaded yet. Run the bundle's tests on the base version with a JUnit "
                               "reporter and upload the report with role 'base'.")
    elif result["change_coverage"] is None and changed:
        result["notes"].append("Upload a coverage report from a candidate run (Cobertura, Clover or lcov) to see how "
                               "much of the change the tests run.")
    result.update(_outcome(check["report"], change, uploaded, result))
    del comparison["compared"]
    return result


def _outcome(report: dict[str, Any], change: Change, uploaded: list[dict[str, Any]],
             verified: dict[str, Any]) -> dict[str, Any]:
    """The result of the check and what is left to do. Only code files count: a changed document or test needs no
    coverage of its own."""
    from bootstrap.readiness import outcome
    from bootstrap.verify import change_coverage, removed_unverified, reported_files, routes_not_compared
    from regression.findings import NEEDS_ACCEPTANCE, test_integrity_effect

    lines = {path: rows for path, rows in change.lines.items() if path in change.code}
    newest = next((r for r in reversed(uploaded) if r["kind"] == "mutation" and r["role"] == "candidate"), None)
    section = report.get("test_changes") or {}
    weakened = sum(1 for finding in section.get("findings") or [] if test_integrity_effect(finding) == NEEDS_ACCEPTANCE)
    return outcome(
        comparison=verified["comparison"],
        coverage=change_coverage(lines, uploaded, [path for path in change.uncounted if path in change.code]),
        mutation=verified["mutation"], mutated_files=reported_files([newest], set(lines)) if newest else set(),
        removed=removed_unverified(change.removed, uploaded), replay=report.get("replay"),
        weakened=weakened if section.get("state") == "done" else None,
        tests_to_run=[row["file"] for row in verified["tests_to_run"]],
        tests_loading=sorted({test for path in change.code if change.links for test in change.links.reach(path).loading}),
        tests_unread=section.get("state") != "done" or bool(section.get("gaps")) or any(t.references_cut for t in change.tests)
        or change.links_failed or bool(change.outside) or any(change.links and change.links.gap(path) for path in change.code),
        routes_without_test=routes_not_compared(report.get("routes") or [], change.tests, verified["comparison"]["compared"]),
        new_files=change.added, new_lines=bool(lines or change.outside), changed_code=len(change.code) if change.read else None,
        base_commit=change.base_commit)


# --- before a change --------------------------------------------------------------------------------------

def readiness(project_id: str, revision_id: str, *, paths: list[str], symbols: list[str], reports: list[dict[str, Any]],
              loader: Callable[[str, str], Any] | None = None, impact: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Whether tests cover the code that is about to change. ``reports`` (``content``, optional ``kind``) are read
    and not stored: before a change there is no check to attach them to."""
    from bootstrap.readiness import before

    if loader is None:
        from regression.service import _load_revision as loader
    parsed = []
    for report in reports:
        try:
            parsed.append(report_formats.parse(report["content"], report.get("kind")))
        except report_formats.ReportError as exc:
            raise BootstrapError(str(exc)) from exc
    return before(project_id, revision_id, paths=paths, symbols=symbols, reports=parsed, loader=loader, impact=impact)
