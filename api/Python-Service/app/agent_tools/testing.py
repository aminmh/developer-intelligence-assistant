"""Test tools for coding agents (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 22-29).

One handler module serves DIA's chat and the IDE routes, so their answers match
(@.archcore/agent-test-checks/coding-agents-reach-dia-through-an-mcp-adapter-over-the-ide-api.adr.md):

- ``test_targets``: what to test in a revision, ranked with reasons; with a check, the changed lines no test ran,
  the surviving mutants and the existing tests to run. Replaces the bootstrapper's ``test_priorities``.
- ``test_changes``: the weakened-test findings of a check.
- ``test_verification``: the verdicts on uploaded reports (moved here from ``agent_tools/regression.py``).
- ``upload_test_report``: stores a report from the agent's own run; side-effecting, so the user approves each call.

Every answer names the project, the revision and the check (clause 29). Nothing here runs project code, and no
answer carries recorded response bodies or report files.
"""

from __future__ import annotations

from typing import Any

from agent_tools.types import EFFECT_READ_ONLY, EFFECT_SIDE_EFFECTING, SOURCE_BUILTIN, ToolCallRejected, ToolContext, ToolDefinition

WORKFLOWS = frozenset({"chat", "code_refactor"})
MAX_TARGETS = 25
MAX_ITEMS = 80
MAX_SURVIVORS = 40
MAX_REPORT_CHARS = 10 * 1024 * 1024
CHAT_UPLOADER = "dia-chat"


def _store() -> Any:
    from regression.store import RegressionStore

    return RegressionStore()


def _priorities(project_id: str, revision_id: str) -> dict[str, Any]:
    from bootstrap.service import priorities

    return priorities(project_id, revision_id)


def _verify(store: Any, project_id: str, check_id: str) -> dict[str, Any]:
    from bootstrap.service import verification

    return verification(store, project_id, check_id)


def _baselines(store: Any, project_id: str) -> list[dict[str, Any]]:
    """Recorded baselines with their routes: where characterization tests can be downloaded (clause 23)."""
    out = []
    for baseline in store.list_baselines(project_id):
        if store.latest_run(project_id, baseline["baseline_id"], "baseline"):
            out.append({"baseline_id": baseline["baseline_id"], "routes": {
                (str(r.get("method") or "").upper(), str(r.get("path") or "")) for r in baseline.get("routes") or []}})
    return out


def _who(context: ToolContext, check_id: str | None = None, revision_id: str | None = None) -> dict[str, Any]:
    return {"project_id": context.project_id, "revision_id": revision_id or context.revision_id,
            "commit_sha": context.commit_sha, "check_id": check_id}


def _not_indexed(context: ToolContext) -> dict[str, Any] | None:
    """Failure clause 2: a commit DIA has not indexed has nothing to answer from."""
    if not context.project_id:
        return {"state": "unavailable", **_who(context), "detail": "These tools need a project."}
    if not context.revision_id:
        return {"state": "not_indexed", **_who(context),
                "detail": f"Commit {context.commit_sha or '(none given)'} is not indexed; index it in DIA first."}
    return None


def _string(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is not None and (not isinstance(value, str) or not value or len(value) > 200):
        raise ToolCallRejected("invalid_arguments", f"{key} must be an id of at most 200 characters.")
    return value


def _find_check(store: Any, context: ToolContext, args: dict[str, Any], *, finished_only: bool) -> tuple[str | None, str | None]:
    """The check an answer is for: ``check_id``, else the newest of this revision's pair with ``base_revision_id``.
    Returns ``(check_id, base)``; a missing check gives ``(None, base)``."""
    check_id, base = _string(args, "check_id"), _string(args, "base_revision_id")
    if check_id:
        return check_id, base
    if not base:
        return None, None
    states = ("done",) if finished_only else ("done", "pending", "running", "failed")
    pair = [c for c in store.list(context.project_id, limit=200)
            if c["base_revision_id"] == base and c["candidate_revision_id"] == context.revision_id]
    for state in states:
        found = next((c for c in pair if c["state"] == state), None)   # newest first
        if found:
            return found["check_id"], base
    return None, base


# --- test_targets (clauses 22-23, Failure 4) ------------------------------------------------------------

def _unit(unit: dict[str, Any], downloads: dict[tuple[str, str], str], project_id: str) -> dict[str, Any]:
    row = {key: unit.get(key) for key in ("rank", "kind", "method", "path", "handler", "file", "function",
                                          "priority", "risk", "reasons", "tested_by")}
    if unit.get("consumers"):      # front-end components, pages and fields that depend on the route
        row["consumers"] = [{key: usage.get(key) for key in ("project_id", "revision_id", "components", "pages",
                                                             "fields", "models")} for usage in unit["consumers"]]
    baseline = downloads.get((str(unit.get("method") or "").upper(), str(unit.get("path") or "")))
    if baseline:
        row["characterization_tests"] = {
            "baseline_id": baseline,
            "where": f"Code Quality > Regression > Baselines > {baseline} > Download tests",
            "request": f"POST /projects/{project_id}/baselines/{baseline}/tests?format=zip"}
    return row


def test_targets(args: dict[str, Any], context: ToolContext, *, rank: Any = _priorities, store: Any = None,
                 verify: Any = _verify, baselines: Any = _baselines) -> dict[str, Any]:
    from bootstrap.service import BootstrapError
    from regression.service import RegressionUnavailable
    from regression.store import CheckNotFound

    refused = _not_indexed(context)
    if refused:
        return {**refused, "routes": []}
    limit = args.get("limit", 15)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_TARGETS:
        raise ToolCallRejected("invalid_arguments", f"limit must be a whole number from 1 to {MAX_TARGETS}.")
    store = store or _store()
    check_id, base = _find_check(store, context, args, finished_only=True)
    try:
        ranked = rank(context.project_id, context.revision_id)
    except (BootstrapError, RegressionUnavailable) as exc:
        return {"state": "unavailable", **_who(context, check_id), "routes": [], "detail": str(exc)}
    notes = list(ranked.get("notes", []))
    downloads: dict[tuple[str, str], str] = {}
    for baseline in baselines(store, context.project_id):        # newest first: the newest recording wins
        for key in baseline["routes"]:
            downloads.setdefault(key, baseline["baseline_id"])
    out = {"state": "done", **_who(context, check_id),
           "routes": [_unit(u, downloads, context.project_id) for u in ranked.get("routes", [])[:limit]],
           "pages": [_unit(u, {}, context.project_id) for u in ranked.get("pages", [])[:limit]],
           "files": [{key: row.get(key) for key in ("file", "priority", "risk", "reasons")}
                     for row in ranked.get("files", [])[:limit]],
           "counts": ranked.get("counts"), "factors": ranked.get("factors"),
           "uncovered_changes": [], "survivors": [], "tests_to_run": [], "notes": notes,
           "where": "Code Quality > Tests > Where to test first shows the full ranking."}
    if base and not check_id:
        notes.append("No finished regression check for this pair yet; run regression_check for changed lines, "
                     "surviving mutants and tests to run.")
    if not check_id:
        return out
    try:
        verified = verify(store, context.project_id, check_id)
    except CheckNotFound:
        return {**out, "check_id": None, "notes": notes + ["No regression check with that id in this project."]}
    except (BootstrapError, RegressionUnavailable) as exc:
        return {**out, "notes": notes + [str(exc)]}
    coverage = verified.get("change_coverage") or {}
    out["uncovered_changes"] = [
        {"file": row["file"], "lines": row.get("missed_lines", [])[:40],
         "reason": f"{row.get('executable', 0) - row.get('covered', 0)} changed lines no uploaded coverage run reached"}
        for row in coverage.get("files", []) if row.get("executable") and (row.get("covered") or 0) < row["executable"]][:limit]
    mutation = verified.get("mutation") or {}
    out["survivors"] = [{key: row.get(key) for key in ("file", "line", "mutator", "replacement")}
                        for row in mutation.get("survivors", [])[:MAX_SURVIVORS]]
    if mutation.get("survivors_note"):
        notes.append(mutation["survivors_note"])
    elif not mutation:
        notes.append("No mutation report uploaded for this check; upload one (Stryker or Infection) to list "
                     "surviving mutants.")
    out["tests_to_run"] = verified.get("tests_to_run", [])[:40]
    return out


# --- test_changes (clause 24, Failure 3) ---------------------------------------------------------------

def test_changes(args: dict[str, Any], context: ToolContext, *, store: Any = None) -> dict[str, Any]:
    from regression.store import CheckNotFound
    from testguard.service import section_for_check

    refused = _not_indexed(context) if not args.get("check_id") else None
    if refused:
        return {**refused, "findings": []}
    if not context.project_id:
        return {"state": "unavailable", **_who(context), "findings": [], "detail": "These tools need a project."}
    store = store or _store()
    check_id, base = _find_check(store, context, args, finished_only=False)
    if not check_id and not base:
        raise ToolCallRejected("invalid_arguments", "Give check_id, or base_revision_id for this revision's check.")
    if not check_id:
        return {"state": "none", **_who(context), "findings": [],
                "detail": "No regression check for this revision pair; run regression_check first."}
    try:
        section = section_for_check(store, context.project_id, check_id)
    except CheckNotFound:
        return {"state": "none", **_who(context, check_id), "findings": [],
                "detail": "No regression check with that id in this project."}
    findings = section.get("findings") or []
    return {**_who(context, check_id, section.get("candidate_revision_id")), "state": section.get("state"),
            "base_revision_id": section.get("base_revision_id"), "reason": section.get("reason"),
            "counts": section.get("counts"), "findings": findings[:MAX_ITEMS], "more": max(0, len(findings) - MAX_ITEMS),
            "gaps": section.get("gaps", []),
            "meaning": "Each finding is a change that can make a failing test pass without fixing the code. "
                       "Confirmed ones need a person's acceptance in the release gate; agents cannot accept them."}


# --- test_verification (clause 25, Failure 3) ----------------------------------------------------------

def test_verification(args: dict[str, Any], context: ToolContext, *, store: Any = None,
                      verify: Any = _verify) -> dict[str, Any]:
    from bootstrap.service import BootstrapError
    from regression.service import RegressionUnavailable
    from regression.store import CheckNotFound

    if not context.project_id:
        return {"state": "unavailable", **_who(context), "tests": [], "detail": "Verification needs a project."}
    store = store or _store()
    if args.get("check_id") is None and not (args.get("base_revision_id") and context.revision_id):
        raise ToolCallRejected("invalid_arguments", "Give check_id, or base_revision_id in a chat on a revision.")
    check_id, _base = _find_check(store, context, args, finished_only=False)
    if check_id is None:
        return {"state": "none", **_who(context), "tests": [],
                "detail": "No regression check for this revision pair; run regression_check first."}
    try:
        check = store.get(context.project_id, check_id)
    except CheckNotFound:
        return {"state": "none", **_who(context, check_id), "tests": [],
                "detail": "No regression check with that id in this project."}
    who = _who(context, check_id, check.get("candidate_revision_id"))
    if check.get("state") != "done":
        return {"state": check.get("state"), **who, "tests": [],
                "detail": "The regression check has not finished; ask again when it is done."}
    try:
        result = verify(store, context.project_id, check_id)
    except (BootstrapError, RegressionUnavailable) as exc:
        return {"state": "unavailable", **who, "tests": [], "detail": str(exc)}
    rows = sorted(result.get("tests", []), key=lambda r: (not r.get("behavior_changed"),
                                                          r.get("verdict") not in ("wrong_on_base", "flaky")))
    coverage = result.get("change_coverage")
    mutation = result.get("mutation")
    return {"state": "done", **who, "counts": result.get("counts"), "tests": rows[:MAX_ITEMS],
            "change_coverage": {key: coverage.get(key) for key in ("executable", "covered", "rate", "not_in_report")}
            if coverage else None,
            "mutation": {key: mutation.get(key) for key in ("tool", "score", "totals", "changed_lines")}
            if mutation else None,
            "tests_to_run": result.get("tests_to_run", [])[:40], "reports": result.get("reports", []),
            "notes": result.get("notes", []),
            "meaning": "Verdicts come from JUnit reports the developer uploaded: wrong_on_base means the generated "
                       "test fails on the base version (fix or drop it); flaky means mixed results on base; "
                       "behavior_changed means it passed on base and fails on the candidate. mutation.changed_lines "
                       "counts surviving mutants on the change's lines."}


# --- upload_test_report (clause 26) ---------------------------------------------------------------------

def _upload(store: Any, project_id: str, check_id: str, body: dict[str, Any], user_id: str) -> dict[str, Any]:
    from bootstrap.service import upload_report

    return upload_report(store, project_id, check_id, body, user_id)


def upload_test_report(args: dict[str, Any], context: ToolContext, *, store: Any = None, upload: Any = _upload,
                       user_id: str = CHAT_UPLOADER) -> dict[str, Any]:
    """Store one report. Side-effecting: the runtime asks the user first, and the IDE route allows only an
    operator's personal token (clauses 26-27)."""
    from bootstrap.service import BootstrapError
    from regression.store import CheckNotFound

    if not context.project_id:
        return {"state": "unavailable", **_who(context), "detail": "Uploading a report needs a project."}
    check_id = _string(args, "check_id")
    if not check_id:
        raise ToolCallRejected("invalid_arguments", "check_id names the regression check the run belongs to.")
    content = args.get("content")
    if not isinstance(content, str) or not content.strip() or len(content) > MAX_REPORT_CHARS:
        raise ToolCallRejected("invalid_arguments", "content must be the report's text, at most 10 MB.")
    body = {key: args[key] for key in ("role", "kind", "label") if args.get(key) is not None} | {"content": content}
    store = store or _store()
    try:
        saved = upload(store, context.project_id, check_id, body, user_id)
    except CheckNotFound:
        return {"state": "none", **_who(context, check_id), "detail": "No regression check with that id in this project."}
    except BootstrapError as exc:
        return {"state": "refused", **_who(context, check_id), "detail": str(exc)}
    return {"state": "stored", **_who(context, check_id), "report": saved,
            "next": "Call test_verification for the verdicts that include this report."}


# --- api_fixtures (clauses 44-46) ---------------------------------------------------------------------

def api_fixtures(args: dict[str, Any], context: ToolContext, *, build: Any = None) -> dict[str, Any]:
    """Only through the IDE route: the web server checks read access to the back end project it names before the
    result leaves it, which DIA's chat cannot (clause 45)."""
    from modules.registry import why_off

    refused = _not_indexed(context)
    if refused:
        return {**refused, "files": [], "operations": [], "missing": []}
    if off := why_off("frontend"):
        return {"state": "unavailable", "project_id": context.project_id, "revision_id": context.revision_id,
                "files": [], "operations": [], "missing": [], "detail": off}
    from projects.frontend.service import UiMapUnavailable
    from testguard.fixtures import FixturesUnavailable
    from testguard.fixtures import api_fixtures as build_default

    try:
        return {"state": "done", **(build or build_default)(context.project_id, context.revision_id,
                                                             provider_project_id=args.get("provider_project_id"))}
    except (FixturesUnavailable, UiMapUnavailable) as exc:
        return {"state": "unavailable", "project_id": context.project_id, "revision_id": context.revision_id,
                "files": [], "operations": [], "missing": [], "detail": str(exc)}


_ID = {"type": "string", "minLength": 1, "maxLength": 200}

TESTING_TOOLS = [
    ToolDefinition(
        name="test_targets",
        description=(
            "What to test in this revision, ranked with reasons: routes, pages and files by risk (Git churn, "
            "complexity, production errors) with routes an existing test reaches cut down. With a regression check "
            "(check_id, or base_revision_id for this revision's pair) it adds the changed lines no uploaded coverage "
            "run reached, surviving mutants (file, line, mutator) and the existing tests to run. A route with a "
            "recorded baseline says where its characterization tests can be downloaded."),
        input_schema={"type": "object", "properties": {
            "check_id": _ID, "base_revision_id": _ID,
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_TARGETS, "default": 15,
                      "description": "Rows to return per list."}},
            "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=WORKFLOWS, handler=test_targets,
        timeout_seconds=120,
    ),
    ToolDefinition(
        name="test_changes",
        description=(
            "Weakened tests in a regression check: removed, skipped or focused tests, fewer or looser assertions, "
            "rewritten expected values, new mocks of changed code, rewritten snapshots, coverage exclusions and "
            "lowered thresholds, each with file, test, line, before and after. Found by comparing parsed tests, "
            "not by a model. Give check_id, or base_revision_id for this revision's check. Use it after changing "
            "tests to see what a reviewer will be asked to accept."),
        input_schema={"type": "object", "properties": {"check_id": _ID, "base_revision_id": _ID},
                      "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=WORKFLOWS, handler=test_changes,
        timeout_seconds=30,
    ),
    ToolDefinition(
        name="test_verification",
        description=(
            "Whether the tests of a regression check hold, from test, coverage and mutation reports the developer "
            "ran and uploaded: per test verdicts (stable, passed_once, flaky, wrong_on_base, unverified) and "
            "behavior_changed on the candidate, how much of the change the tests ran, the mutation score and the "
            "survivors on changed lines, and existing tests to run. Give check_id, or base_revision_id for this "
            "revision's check."),
        input_schema={"type": "object", "properties": {"check_id": _ID, "base_revision_id": _ID},
                      "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=WORKFLOWS, handler=test_verification,
        timeout_seconds=120,
    ),
    ToolDefinition(
        name="upload_test_report",
        description=(
            "Store a report from a test run you or the developer made, for a regression check: JUnit XML for "
            "results, Cobertura, Clover or lcov for coverage, or a Stryker, Infection or mutmut JSON for mutation "
            "testing. role says which version ran: 'base' or 'candidate'. The user approves each upload. DIA "
            "never runs the tests itself."),
        input_schema={"type": "object", "properties": {
            "check_id": _ID, "role": {"type": "string", "enum": ["base", "candidate"]},
            "kind": {"type": "string", "enum": ["junit", "cobertura", "clover", "lcov", "mutation"]},
            "label": {"type": "string", "maxLength": 120},
            "content": {"type": "string", "minLength": 1, "maxLength": MAX_REPORT_CHARS}},
            "required": ["check_id", "role", "content"], "additionalProperties": False},
        effect=EFFECT_SIDE_EFFECTING, source=SOURCE_BUILTIN, workflows=WORKFLOWS, handler=upload_test_report,
        timeout_seconds=60,
    ),
]

# Offered to coding agents through the IDE route only (see ``api_fixtures``), never to DIA's chat.
IDE_ONLY_TOOLS = [
    ToolDefinition(
        name="api_fixtures",
        description=(
            "Fixtures recorded from the real back end for this front end's tests: an MSW handler file "
            "(mocks/handlers.ts) and JSON fixtures, built from the back end's newest recorded baseline for the "
            "requests this revision makes. Only Content-Type is kept from recorded headers. Requests with no "
            "recording are listed in missing, never invented. Needs read access to both projects. Give "
            "provider_project_id when more than one back end is linked."),
        input_schema={"type": "object", "properties": {"provider_project_id": _ID}, "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=frozenset({"chat"}), handler=api_fixtures,
        timeout_seconds=120,
    ),
]
