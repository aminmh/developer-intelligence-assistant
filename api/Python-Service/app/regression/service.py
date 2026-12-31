"""Regression check service: resolves the revision pair and gathers evidence into the report.

Contract: @.archcore/regression/regression-check.spec.md. Static evidence reuses the change impact
engine through ``inspection.impact_service.run_impact`` (revision-pair input) and contract diffs
through ``projects.contract_breaks.classify``. Authorization stays with the caller, as for impact:
the web server authorizes the project before proxying, and the registry is project-scoped, so a
revision of another project is never found.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from modules.registry import require_on, why_off
from regression.model import NOT_COVERED, new_report
from regression.provenance import build as build_provenance
from regression.roles import assign_roles
from regression.store import RegressionStore

logger = logging.getLogger(__name__)


class RegressionRequestError(ValueError):
    """The request itself is malformed (HTTP 422)."""


class RegressionUnavailable(LookupError):
    """A revision or its data cannot be used right now (HTTP 409)."""


# --- dependencies (replaced in tests) -----------------------------------------------------------------

def _registry() -> Any:
    from telemetry.registry import default_registry

    return default_registry()


def _run_impact(project_id: str, revision_id: str, args: dict[str, Any]) -> dict[str, Any]:
    from inspection.impact_service import run_impact

    return run_impact(project_id, revision_id, args)


def _contract_store() -> Any:
    require_on("frontend")
    from api_contracts.store import default_store

    return default_store()


# --- clause 1, failure clause 1 -----------------------------------------------------------------------

def _ready(registry: Any, project_id: str, revision_id: str, role: str) -> dict[str, Any]:
    row = registry.get_by_revision_id(project_id, revision_id)
    if row is None:
        raise RegressionUnavailable(f"The {role} revision {revision_id} does not exist for the project.")
    if row.get("state") != "ready":
        raise RegressionUnavailable(f"The {role} revision {revision_id} is not ready.")
    if not row.get("commit_sha"):
        # Revision-pair comparison needs commit-identified revisions (inspection.revisions.load_revision).
        raise RegressionUnavailable(f"The {role} revision {revision_id} has no commit; upload it from Git to compare.")
    return row


def is_working_tree(row: dict[str, Any]) -> bool:
    return row.get("source_kind") == "working_tree" or row.get("dirty") is True


def default_base(project_id: Any, candidate_revision_id: Any, registry: Any = None) -> str:
    """The base a candidate is compared with when none is named (agent-change-verification clause 2).

    A working tree compares with the ready revision of the commit it started from; a commit with its
    parent revision. Raises ``RegressionUnavailable`` with ``base_unknown`` when neither is ready.
    """
    if not isinstance(project_id, str) or not project_id:
        raise RegressionRequestError("project_id is required.")
    if not isinstance(candidate_revision_id, str) or not candidate_revision_id:
        raise RegressionRequestError("candidate_revision_id is required.")
    registry = registry or _registry()
    candidate = _ready(registry, project_id, candidate_revision_id, "candidate")
    base: dict[str, Any] | None = None
    if is_working_tree(candidate):
        commit = candidate.get("base_commit_sha") or candidate.get("commit_sha")
        if isinstance(commit, str) and commit and not commit.startswith(("wt_", "upload_")):
            base = registry.get(project_id, commit)
    elif candidate.get("parent_revision_id"):
        base = registry.get_by_revision_id(project_id, candidate["parent_revision_id"])
    if not base or base.get("state") != "ready" or not base.get("revision_id") or is_working_tree(base):
        raise RegressionUnavailable("base_unknown: no ready base revision is recorded for this candidate; name a base.")
    return base["revision_id"]


def resolve_pair(project_id: Any, base_revision_id: Any, candidate_revision_id: Any,
                 registry: Any = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Both revision rows, ready and of this project; raises before any graph read.

    The candidate may be a working tree; the base never is
    (@.archcore/regression/working-trees-are-verification-candidates.adr.md).
    """
    for name, value in (("project_id", project_id), ("base_revision_id", base_revision_id),
                        ("candidate_revision_id", candidate_revision_id)):
        if not isinstance(value, str) or not value:
            raise RegressionRequestError(f"{name} is required.")
    if base_revision_id == candidate_revision_id:
        raise RegressionRequestError("Choose two different revisions.")
    registry = registry or _registry()
    base = _ready(registry, project_id, base_revision_id, "base")
    if is_working_tree(base):
        raise RegressionRequestError("A working tree cannot be the base; choose a committed revision.")
    return base, _ready(registry, project_id, candidate_revision_id, "candidate")


def create_check(project_id: Any, base_revision_id: Any, candidate_revision_id: Any, *,
                 created_by: str | None = None, store: RegressionStore | None = None,
                 registry: Any = None) -> dict[str, Any]:
    resolve_pair(project_id, base_revision_id, candidate_revision_id, registry)
    return (store or RegressionStore()).create(project_id, base_revision_id, candidate_revision_id, created_by)


# --- clauses 2-3, failure clause 2 --------------------------------------------------------------------

def _symbol_row(row: dict[str, Any]) -> dict[str, Any]:
    return {"symbol_id": row.get("symbol_id"), "canonical_symbol_id": row.get("canonical_symbol_id"),
            "fqn": row.get("fqn", ""), "kind": row.get("kind", ""), "language": row.get("language"),
            "path": row.get("path", ""), "line": row.get("line"), "change": row.get("change"),
            "revision_id": row.get("revision_id"), "verdict": None, "evidence": [], **_sentry_field(row)}


def _sentry_field(row: dict[str, Any]) -> dict[str, Any]:
    """Recent Sentry issues the impact engine attached to a symbol (Sentry spec clause 31), when any."""
    return {"sentry_errors": row["sentry_errors"]} if row.get("sentry_errors") else {}


def _route_row(row: dict[str, Any]) -> dict[str, Any]:
    return {"method": row.get("method", ""), "path": row.get("path", ""), "fqn": row.get("fqn", ""),
            "depth": row.get("depth"), "source": row.get("source"), "handler_path": row.get("handler_path", ""),
            "handler_line": row.get("handler_line"), "verdict": None, "evidence": []}


def static_evidence(project_id: str, base_revision_id: str, candidate_revision_id: str, report: dict[str, Any], *,
                    impact: Callable[[str, str, dict[str, Any]], dict[str, Any]] = _run_impact,
                    depth: int | None = None, max_nodes: int | None = None) -> dict[str, Any]:
    """Fill changed symbols, impacted routes and tests from the impact engine; returns the raw impact report."""
    args: dict[str, Any] = {"base_revision_id": base_revision_id}
    if depth is not None:
        args["depth"] = depth
    if max_nodes is not None:
        args["max_nodes"] = max_nodes
    raw = impact(project_id, candidate_revision_id, args)
    report["symbols"] = [_symbol_row(row) for row in raw.get("changed", [])]
    report["routes"] = [_route_row(row) for row in raw.get("routes", [])]
    report["impacted"] = [{key: row.get(key) for key in ("symbol_id", "canonical_symbol_id", "fqn", "path", "line",
                                                          "depth", "via", "confirmed", "test")}
                          | _sentry_field(row) for row in raw.get("impacted", [])]
    report["tests"] = [{key: row.get(key) for key in ("fqn", "path", "line")} for row in raw.get("tests", [])]
    report["impact"] = {key: raw.get(key) for key in ("truncated", "limit_reached", "coverage", "coverage_reasons",
                                                      "unresolved")}
    report["runtime_observed"] = bool((raw.get("runtime") or {}).get("observed"))
    if raw.get("sentry"):  # whether Sentry evidence was read; the runtime check reports it
        report["sentry"] = raw["sentry"]
    if raw.get("coverage") == "unavailable":
        # Failure clause 2: no symbol may read unchanged when the comparison itself failed.
        report["coverage"] = "unavailable"
        report["notes"].append("Change impact is unavailable for this revision pair; symbol verdicts are not covered.")
        for row in report["symbols"]:
            row["verdict"] = NOT_COVERED
    elif raw.get("coverage") == "partial" or raw.get("truncated"):
        report["coverage"] = "partial"
    return raw


def contract_changes(project_id: str, base_revision_id: str, candidate_revision_id: str,
                     store: Any = None) -> list[dict[str, Any]]:
    """Clause 3: breaking-change items for each provider contract with a version on both revisions."""
    return _contract_diff(project_id, base_revision_id, candidate_revision_id, store)[0]


def _contract_diff(project_id: str, base_revision_id: str, candidate_revision_id: str,
                   store: Any = None) -> tuple[list[dict[str, Any]], int]:
    """Change items, and how many provider contracts had a valid version on both revisions.

    The count tells "no contract to compare" (0) from "compared and unchanged", so the report can
    fall back to a contract inferred from routes only when there was nothing to compare.
    """
    from projects.contract_breaks import classify

    try:
        store = store or _contract_store()
        attachments = store.list_attachments(project_id=project_id)
    except Exception:  # noqa: BLE001 — contracts enrich the report; it stands without them
        return [], 0
    items: list[dict[str, Any]] = []
    compared = 0
    for attachment in attachments:
        if attachment.get("role") != "provider":
            continue
        source_id = attachment["source_id"]
        base = store.version_for_revision(source_id, base_revision_id)
        candidate = store.version_for_revision(source_id, candidate_revision_id)
        if not base or not candidate or base.get("state") != "valid" or candidate.get("state") != "valid":
            continue
        compared += 1
        if base["version_id"] == candidate["version_id"]:
            continue
        old = store.get_version(base["version_id"], with_model=True).get("model")
        new = store.get_version(candidate["version_id"], with_model=True).get("model")
        if not old or not new:
            continue
        items.extend({**item, "source_id": source_id} for item in classify(old, new))
    return items, compared


def _load_revision(project_id: str, revision_id: str) -> Any:
    from inspection.revisions import RevisionUnavailable, load_revision

    try:
        return load_revision(project_id, revision_id)
    except RevisionUnavailable as exc:
        raise RegressionUnavailable(str(exc)) from exc


def _revision_evidence(_project_id: str, candidate: Any, base: Any) -> tuple[dict[Any, Any], dict[str, str], str, tuple[str, ...]]:
    """Capability collections for roles, coverage and the checklist, and plain project files, of every application the
    change touches, files named from the repository's root; the folder the archive holds the repository in; and the
    folders of those applications."""
    from agent.core.capability import Capability
    from agent.core.evidence import collect_capabilities
    from regression.changed_apps import changed_apps, merge, open_apps, sha_of
    from regression.coverage import NEUTRAL_FILES

    archive = candidate.archive_loader()
    apps = changed_apps(base.archive_loader(), archive)
    with open_apps(archive, apps, sha_of(candidate)) as contexts:
        collections = {folder: collect_capabilities(context, {Capability.TEST_CONVENTIONS, Capability.RUN_HINTS,
                                                              Capability.CODE_ROLES, Capability.MODULE_BOUNDARIES})
                       for folder, context in contexts.items()}
        files = {folder + name: text for folder, context in contexts.items()
                 for name in NEUTRAL_FILES if (text := context.read_text(name)) is not None}
    return merge(collections), files, apps.wrapper, apps.folders


MAX_UPGRADE_LOOKUPS = 6
MAX_NOTES_CHARS = 6000
_UPGRADE_ORDER = {"major": 0, "minor": 1, "patch": 2}


def _trim_notes(found: dict[str, Any]) -> dict[str, Any]:
    """Cited excerpts within ``MAX_NOTES_CHARS`` per package, so a report stays readable."""
    from knowledge.model import cap

    excerpts, used = [], 0
    for excerpt in found.get("excerpts") or []:
        room = MAX_NOTES_CHARS - used
        if room <= 200:
            break
        text, truncated = cap(excerpt.get("text") or "", min(room, 2000))
        used += len(text)
        excerpts.append({key: excerpt.get(key) for key in ("provider", "version_or_ref", "path_or_url", "line", "section",
                                                            "versioned")} | {"text": text,
                                                                             "truncated": truncated or excerpt.get("truncated")})
    return {"coverage": found.get("coverage"), "versions_found": found.get("versions_found") or [],
            "reasons": found.get("reasons") or [], "providers": found.get("providers") or [], "excerpts": excerpts}


def _package_upgrades(project_id: str, base: Any, candidate: Any, *, remote_allowed: bool | None = None,
                      fetcher: Any = None, registry: Any = None) -> list[dict[str, Any]]:
    """Packages the candidate's lockfile changes, with upgrade notes for the most significant upgrades.

    Notes come from the knowledge layer with the base version as installed and the candidate version as
    target, read first from the candidate's own installed copy, whose changelog already covers the new
    versions. No cache: a vendor entry is keyed by installed version and target, and the base revision's
    copy, which cannot hold these notes, would share the key.
    """
    from contextlib import ExitStack

    from knowledge.service import KnowledgeRequestError, doc_sources, installed_packages, lookup
    from knowledge.settings import remote_docs_allowed
    from regression.changed_apps import changed_apps, from_root, label, open_apps
    from regression.coverage import package_changes

    base_archive, candidate_archive = base.archive_loader(), candidate.archive_loader()
    apps = changed_apps(base_archive, candidate_archive)
    rows: list[dict[str, Any]] = []
    installed: dict[int, Any] = {}      # the base version's record of each row
    sources: list[Any] = []
    with ExitStack() as stack:
        old = stack.enter_context(open_apps(base_archive, apps, files=[]))
        new = stack.enter_context(open_apps(candidate_archive, apps, files=[]))
        for folder in apps.folders:
            before, _ = installed_packages(base_archive, registry, context=old[folder])
            after, _ = installed_packages(candidate_archive, registry, context=new[folder])
            records = {(r.ecosystem, r.name): r for r in before}
            for row in package_changes(before, after):
                same = next((other for other in rows if all(other[key] == value for key, value in row.items())), None)
                if same is not None:    # several applications make the same upgrade
                    same["apps"].append(label(folder))
                    continue
                if record := records.get((row["ecosystem"], row["name"])):
                    installed[len(rows)] = from_root(record, folder)
                rows.append({**row, "apps": [label(folder)]})
            sources += [source for source in doc_sources(candidate_archive, registry, context=new[folder]) if source not in sources]
    installed = {id(rows[index]): record for index, record in installed.items()}
    if len(apps.folders) == 1:          # the answer has one application, so its name says nothing
        for row in rows:
            del row["apps"]
    remote = remote_docs_allowed(project_id) if remote_allowed is None else remote_allowed
    upgrades = sorted((row for row in rows if row["change"] in _UPGRADE_ORDER),
                      key=lambda row: (row["dev"], _UPGRADE_ORDER[row["change"]], row["name"]))
    for index, row in enumerate(upgrades):
        if index >= MAX_UPGRADE_LOOKUPS:
            row["notes"] = {"coverage": "unavailable", "versions_found": [], "providers": [], "excerpts": [],
                            "reasons": [f"Not looked up: notes are read for the first {MAX_UPGRADE_LOOKUPS} upgrades only."]}
            continue
        record = installed[id(row)]
        try:
            found = lookup(candidate_archive, row["name"], target_version=row["to"], registry=registry,
                           packages=lambda _archive, record=record: ([record], []), remote_allowed=remote,
                           fetcher=fetcher, sources=lambda _archive: sources)
        except KnowledgeRequestError as exc:
            found = {"coverage": "unavailable", "reasons": [str(exc)]}
        row["notes"] = _trim_notes(found)
    return rows


def _review(project_id: str, report: dict[str, Any], base: Any, candidate: Any) -> dict[str, Any]:
    from regression.equivalence import review

    return review(project_id, report, base_definitions=base.definitions, candidate_definitions=candidate.definitions,
                  base_archive=base.archive_loader, candidate_archive=candidate.archive_loader)


def _unpack_evidence(result: tuple) -> tuple[dict[Any, Any], dict[str, str], str, tuple[str, ...]]:
    """Evidence callables return ``(collections, files)``, then the folder the symbol graph names files below and the
    folders of the applications, when they are not the root."""
    collections, files, *rest = result
    return collections, files, rest[0] if rest else "", tuple(rest[1]) if len(rest) > 1 else ()


def _records(collections: dict[Any, Any], capability: str) -> list[Any]:
    from agent.core.capability import Capability

    return getattr(collections.get(Capability(capability)), "records", []) or []


def _structure_evidence(project_id: str, report: dict[str, Any], base_row: dict[str, Any], candidate_row: dict[str, Any],
                        collections: dict[Any, Any], prefix: str, rules: list[dict[str, Any]],
                        structure: Callable[..., dict[str, Any]] | None, apps: tuple[str, ...] = ()) -> None:
    """Module dependency diff, boundary findings and new runtime packages
    (@.archcore/regression/dependency-and-boundary-diff.spec.md)."""
    from regression.structure_diff import structure as default_structure

    report["new_packages"] = [{key: row.get(key) for key in ("name", "to", "ecosystem")}
                              for row in report.get("package_changes") or []
                              if row.get("change") == "added" and not row.get("dev")]
    try:
        result = (structure or default_structure)(
            project_id, base_row, candidate_row, modules=_records(collections, "module_boundaries"),
            roles=_records(collections, "code_roles"), prefix=prefix, rules=rules,
            **({"apps": apps} if any(apps) else {}))
    except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
        logger.warning("regression_structure_failed error_type=%s", type(exc).__name__)
        result = {"state": "unavailable", "reason": "The module dependency diff could not run."}
    if result.get("state") != "done":
        report["module_edges"] = None
        report["boundary_findings"] = []
        report["partial"].append({"capability": "module_dependencies", "status": "unavailable",
                                  "affects": "new module dependencies and boundary rules are not checked",
                                  "reasons": [result.get("reason") or "unknown"]})
        return
    report["module_edges"] = result["module_edges"]
    report["boundary_findings"] = result["boundary_findings"]
    report["boundary_rules"] = result.get("rules", [])
    report["boundary_suggestions"] = result.get("suggestions", [])
    if (report.get("impact") or {}).get("truncated"):
        report["notes"].append("The impact walk was truncated; the module dependency diff still compares every edge.")


def _drafted_rules(project_id: str, report: dict[str, Any], base: Any, candidate: Any,
                   drafted: Callable[..., dict[str, Any]] | None) -> dict[str, Any]:
    """Gap handling clauses 4-6: rules drafted for this change when the project enables no rule pack."""
    scan = report.get("static_rule_changes") or {}
    if scan.get("state") != "done":
        return {"state": "skipped", "reason": "The project's own Semgrep diff did not run."}
    if scan.get("rule_packs"):
        return {"state": "skipped", "reason": "The project enables its own rule packs."}
    from regression.drafted_rules import draft_rules

    try:
        return (drafted or draft_rules)(project_id, report, base, candidate)
    except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
        logger.warning("regression_drafted_rules_failed error_type=%s", type(exc).__name__)
        return {"state": "unavailable", "reason": "Rules could not be drafted for this change.", "gap": "rules_missing",
                "rules": [], "discarded": [], "introduced": []}


def _checklist(files: dict[str, str], hints: list[Any]) -> list[dict[str, Any]]:
    """The steps to start each application, once each. ``files`` and the hints' files are named from the root."""
    from regression.coverage import baseline_checklist

    folders = list(dict.fromkeys(name[:name.rfind("/") + 1] for name in files))
    items: list[dict[str, Any]] = []
    for position, folder in enumerate(folders or [""]):
        own = [hint for hint in hints if (hint.file.startswith(folder) and not any(
            len(other) > len(folder) and hint.file.startswith(other) for other in folders)) or
            (position == 0 and not hint.file.startswith(tuple(folders)))]
        for item in baseline_checklist({name[len(folder):]: text for name, text in files.items() if name[:name.rfind("/") + 1] == folder}, own):
            if item["source"] == "project files" and item["file"]:
                item["file"] = folder + item["file"]
            if item not in items:
                items.append(item)
    return items


def finish_static(report: dict[str, Any], collections: dict[Any, Any], files: dict[str, str], prefix: str = "",
                  apps: tuple[str, ...] = ()) -> None:
    """Coverage, partial evidence, tier and checklist once symbols carry verdicts (clauses 6-9)."""
    from agent.core.capability import Capability
    from agent.core.revision import folder_of
    from regression.coverage import apply_coverage, partial_from, tier_for

    tests = getattr(collections.get(Capability.TEST_CONVENTIONS), "records", []) or []
    hints = getattr(collections.get(Capability.RUN_HINTS), "records", []) or []

    def tests_of(route: dict[str, Any]) -> list[Any]:
        app = folder_of(str(route.get("handler_path") or "").removeprefix(prefix), apps) if route.get("handler_path") else None
        return tests if app is None else [test for test in tests if folder_of(test.file, apps) == app]

    apply_coverage(report, tests=tests, tests_of=tests_of if len(apps) > 1 else None)
    report["partial"] = partial_from(collections)
    from agent.core.registry import framework_versions

    report["framework_versions"] = framework_versions(collections.values())
    report["tier"] = tier_for(report)
    report["baseline_checklist"] = _checklist(files, hints)


def frontend_facts(project_id: str, base_row: dict[str, Any], candidate_row: dict[str, Any], *,
                   ui_map_loader: Any = None, checks_loader: Any = None, reports_loader: Any = None) -> dict[str, Any]:
    """Front-end release facts of the pair (spec frontend-release-checks): UI maps, front-end checks, and the tool
    reports CI uploaded for both commits. A project without a front end, or without a map, says why."""
    if off := why_off("frontend"):
        return {"available": False, "reason": off}
    from projects.frontend.service import UiMapUnavailable, checks_for_revision, ui_map_for_revision
    from regression.frontend_release import frontend_release_facts

    ui_map_loader = ui_map_loader or ui_map_for_revision
    checks_loader = checks_loader or checks_for_revision
    if reports_loader is None:
        from projects.ui_source.frontend_reports import ToolReportStore
        store = ToolReportStore()
        reports_loader = lambda project, commit: store.get(project, commit) if commit else {}  # noqa: E731
    try:
        base_map = ui_map_loader(project_id, base_row["revision_id"])
        head_map = ui_map_loader(project_id, candidate_row["revision_id"])
    except (UiMapUnavailable, ValueError) as exc:
        return {"available": False, "reason": str(exc)}
    if not head_map.get("framework"):
        return {"available": False, "reason": "The project has no Angular, React, Vue or Svelte application."}

    def checks(revision_id: str) -> dict[str, Any] | None:
        try:
            return checks_loader(project_id, revision_id)
        except (UiMapUnavailable, ValueError):
            return None
    return frontend_release_facts(base_map, head_map, reports_loader(project_id, base_row.get("commit_sha")),
                                  reports_loader(project_id, candidate_row.get("commit_sha")),
                                  checks(base_row["revision_id"]), checks(candidate_row["revision_id"]))


def run_static(project_id: str, check_id: str, *, store: RegressionStore | None = None, registry: Any = None,
               impact: Callable[[str, str, dict[str, Any]], dict[str, Any]] = _run_impact,
               contracts: Any = None, revisions: Callable[[str, str], Any] = _load_revision,
               reviewer: Callable[..., dict[str, Any]] = _review,
               evidence: Callable[[str, Any, Any], tuple[Any, ...]] = _revision_evidence,
               upgrades: Callable[[str, Any, Any], list[dict[str, Any]]] = _package_upgrades,
               rule_scan: Callable[[str, Any, Any, str | None], dict[str, Any]] | None = None,
               structure: Callable[..., dict[str, Any]] | None = None,
               routes: Callable[[Any], list[Any]] | None = None,
               drafted: Callable[..., dict[str, Any]] | None = None,
               frontend: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
               test_changes: Callable[..., dict[str, Any]] | None = None,
               ) -> dict[str, Any]:
    """Run the static part of a check and save the report."""
    store = store or RegressionStore()
    check = store.get(project_id, check_id)
    base_id, candidate_id = check["base_revision_id"], check["candidate_revision_id"]
    store.save(project_id, check_id, state="running")
    try:
        base_row, candidate_row = resolve_pair(project_id, base_id, candidate_id, registry)
        report = new_report(check_id, project_id, base_id, candidate_id)
        static_evidence(project_id, base_id, candidate_id, report, impact=impact)
        report["contract_changes"], compared = _contract_diff(project_id, base_id, candidate_id, contracts)
        if contracts is None and (off := why_off("frontend")):
            report["contracts_off"] = off
            report["notes"].append(f"No contract file was read. {off}")
        base, candidate = revisions(project_id, base_id), revisions(project_id, candidate_id)
        if compared:
            report["inferred_contract"] = {"state": "skipped", "reason": "A provider contract was compared."}
        else:  # no contract file to compare: fall back to one inferred from routes (gap handling clauses 1-3)
            from regression.inferred_contract import infer

            report["inferred_contract"] = infer(base, candidate, **({"routes": routes} if routes else {}))
        try:
            collections, files, prefix, apps = _unpack_evidence(evidence(project_id, candidate, base))
        except Exception as exc:  # noqa: BLE001 — coverage still runs; the gap is stated
            logger.warning("regression_evidence_failed error_type=%s", type(exc).__name__)
            collections, files, prefix, apps = {}, {}, "", ()
            report["notes"].append("Tests and run hints could not be read from the candidate revision.")
        # Roles before review: test and migration code must not spend the review budget (triage clauses 1-3).
        assign_roles(report, _records(collections, "code_roles"), prefix)
        if report["coverage"] != "unavailable":
            report["review"] = reviewer(project_id, report, base, candidate)
        try:
            report["package_changes"] = upgrades(project_id, base, candidate)
        except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
            logger.warning("regression_package_changes_failed error_type=%s", type(exc).__name__)
            report["notes"].append("Locked package versions could not be compared between the two revisions.")
        try:
            from regression.static_rules_diff import rule_changes

            report["static_rule_changes"] = (rule_scan or rule_changes)(project_id, base, candidate, check.get("created_by"))
        except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
            logger.warning("regression_rule_scan_failed error_type=%s", type(exc).__name__)
            report["static_rule_changes"] = {"state": "unavailable", "reason": "The Semgrep diff scan could not run."}
        report["drafted_rules"] = _drafted_rules(project_id, report, base, candidate, drafted)
        try:
            report["frontend"] = (frontend or frontend_facts)(project_id, base_row, candidate_row)
        except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
            logger.warning("regression_frontend_facts_failed error_type=%s", type(exc).__name__)
            report["frontend"] = {"available": False, "reason": "The front-end facts could not be computed."}
        finish_static(report, collections, files, prefix, apps)
        # Weakened tests in the pair (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 1-16).
        if off := why_off("test-checks"):
            report["test_changes"] = {"state": "unavailable", "findings": [], "counts": {}, "gaps": [], "reason": off}
        else:
            from testguard.service import apply as apply_test_changes

            apply_test_changes(report, base, candidate, checker=test_changes,
                               tests=_records(collections, "test_conventions") if collections else None)
        _structure_evidence(project_id, report, base_row, candidate_row, collections, prefix,
                            store.boundary_rules(project_id)["rules"], structure, apps)
        report["provenance"] = build_provenance(project_id, report, base_row, candidate_row, collections)
    except (RegressionRequestError, RegressionUnavailable) as exc:
        return store.save(project_id, check_id, state="failed", error=str(exc))
    except Exception as exc:  # noqa: BLE001 — impact errors map to a failed check, not a crash
        return store.save(project_id, check_id, state="failed", error=f"{type(exc).__name__}: {exc}")
    return store.save(project_id, check_id, state="done", report=report)


# --- background runs ----------------------------------------------------------------------------------

def start_static(project_id: str, base_revision_id: Any, candidate_revision_id: Any, *,
                 created_by: str | None = None, store: RegressionStore | None = None,
                 runner: Callable[..., Any] | None = None, background: bool = True) -> dict[str, Any]:
    """Create a check and run its static part; one active check per project (409 otherwise).

    The limit is claimed in the shared run store in one transaction, so two requests that
    arrive together cannot both start a check (.archcore/runs/analysis-run-store.spec.md clause 1).
    """
    import threading
    from uuid import uuid4

    from runs.model import REGRESSION_CHECK
    from runs.store import RunBusy

    store = store or RegressionStore()
    resolve_pair(project_id, base_revision_id, candidate_revision_id, None)
    check_id = "rc_" + uuid4().hex
    try:
        store.run_store.claim(check_id, REGRESSION_CHECK, project_id, limits=[(f"regression:check:{project_id}", 1)],
                         revision_id=candidate_revision_id, base_revision_id=base_revision_id, owner_sub=created_by)
    except RunBusy as exc:
        raise RegressionBusy(exc.active_run_id or "") from exc
    try:
        check = store.create(project_id, base_revision_id, candidate_revision_id, created_by, check_id=check_id)
    except Exception as exc:
        store.run_store.finish(check_id, "failed", error=f"{type(exc).__name__}: {exc}")
        raise
    runner = runner or run_static
    if background:
        threading.Thread(target=runner, args=(project_id, check["check_id"]), kwargs={"store": store},
                         name=f"regression-{check['check_id']}", daemon=True).start()
    else:
        runner(project_id, check["check_id"], store=store)
    return store.get(project_id, check["check_id"])


class RegressionBusy(RuntimeError):
    """A check is already pending or running for the project (HTTP 409)."""

    def __init__(self, check_id: str):
        super().__init__(f"Regression check {check_id} is still running for this project.")
        self.check_id = check_id
