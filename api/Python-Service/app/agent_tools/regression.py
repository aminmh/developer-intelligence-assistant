"""Regression agent tools.

``regression_check`` (@.archcore/regression/regression-check.spec.md clause 22) compares the chat's revision
(candidate) with a base revision. It returns the newest finished check of that pair, or starts a static check in
the background and says so; it never sends HTTP to the developer's app, so it stays read-only for the project.

``test_priorities`` and ``test_verification`` (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md)
give the chat the bootstrapper's "where to test first" ranking for its revision and the verdicts from reports the
developer uploaded for a check. Both only read; neither runs project code.
"""

from __future__ import annotations

from typing import Any

from agent_tools.types import EFFECT_READ_ONLY, SOURCE_BUILTIN, ToolCallRejected, ToolContext, ToolDefinition

WORKFLOWS = frozenset({"chat", "code_refactor"})
MAX_ITEMS = 80


def _store() -> Any:
    from regression.store import RegressionStore

    return RegressionStore()


def _start(project_id: str, base: str, candidate: str, store: Any) -> dict[str, Any]:
    from regression.service import start_static

    return start_static(project_id, base, candidate, store=store)


def _items(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Cited rows, worst verdict first: production symbols with path and line, routes with method and path.

    Test, migration and generated code is left out (triage clause 4); ``roles`` in the result counts it.
    """
    from regression.coverage import _SEVERITY
    from regression.roles import production_symbols

    items = []
    for row in production_symbols(report):
        reasons = next((e.get("reasons") for e in row.get("evidence", []) if e.get("reasons")), [])
        items.append({"kind": "symbol", "symbol": row.get("fqn"), "path": row.get("path"), "line": row.get("line"),
                      "change": row.get("change"), "verdict": row.get("verdict"), "coverage": row.get("coverage"),
                      "reasons": reasons})
    for route in report.get("routes", []):
        replay = route.get("replay") or {}
        items.append({"kind": "route", "route": f"{route.get('method', '')} {route.get('path', '')}".strip(),
                      "path": route.get("handler_path"), "line": route.get("handler_line"),
                      "verdict": route.get("verdict"), "coverage": route.get("coverage"),
                      "depends_on": route.get("depends_on"),
                      "replay_differences": replay.get("differences", [])[:3] if replay else None,
                      "span_flags": (route.get("spans") or {}).get("flags")})
    for other in report.get("replay_other", []):
        if other.get("equal") is False:  # replayed requests outside the changed routes that still differ
            items.append({"kind": "request", "route": f"{other['method']} {other['path']}", "path": None, "line": None,
                          "verdict": other["verdict"], "replay_differences": other.get("differences", [])[:3]})
    items.sort(key=lambda item: _SEVERITY.get(item.get("verdict"), len(_SEVERITY)))  # stable: report order within a verdict
    return items[:MAX_ITEMS]


def regression_check(args: dict[str, Any], context: ToolContext, *, store: Any = None,
                     start: Any = _start) -> dict[str, Any]:
    from regression.model import JUDGMENT_LABEL, verdict_counts
    from regression.service import RegressionBusy, RegressionRequestError, RegressionUnavailable

    if not (context.project_id and context.revision_id):
        return {"state": "unavailable", "items": [],
                "detail": "A regression check needs an indexed project revision to compare."}
    base = args.get("base_revision_id")
    if not isinstance(base, str) or not base:
        raise ToolCallRejected("invalid_arguments", "base_revision_id is required.")
    store = store or _store()
    pair = [c for c in store.list(context.project_id)
            if c["base_revision_id"] == base and c["candidate_revision_id"] == context.revision_id]
    done = next((c for c in pair if c["state"] == "done"), None)
    if done is None:
        running = next((c for c in pair if c["state"] in ("pending", "running")), None)
        if running is None and not args.get("start", True):
            return {"state": "none", "items": [], "detail": "No check exists for this revision pair."}
        if running is None:
            try:
                running = start(context.project_id, base, context.revision_id, store)
            except RegressionRequestError as exc:
                raise ToolCallRejected("invalid_arguments", str(exc)) from exc
            except (RegressionUnavailable, RegressionBusy) as exc:
                return {"state": "unavailable", "items": [], "detail": str(exc)}
        return {"state": running["state"], "check_id": running["check_id"], "items": [],
                "detail": "The static check is running; call regression_check again in a minute for the report."}
    report = done["report"]
    return {"state": "done", "check_id": done["check_id"], "tier": report.get("tier"),
            "coverage": report.get("coverage"), "counts": verdict_counts(report), "roles": report.get("roles"),
            "uncovered": report.get("uncovered", [])[:MAX_ITEMS], "partial": report.get("partial", []),
            "contract_changes": report.get("contract_changes", [])[:20], "notes": report.get("notes", []),
            "package_changes": [{**{k: row.get(k) for k in ("name", "from", "to", "change", "dev")},
                                 "notes": {"coverage": (row.get("notes") or {}).get("coverage"),
                                           "versions_found": (row.get("notes") or {}).get("versions_found", []),
                                           "cites": [f"{e.get('section')}: {e.get('path_or_url')}"
                                                     for e in (row.get("notes") or {}).get("excerpts", [])[:5]]}}
                                for row in report.get("package_changes", [])[:20]],
            "judgment_label": JUDGMENT_LABEL, "items": _items(report),
            "characterization_tests": (
                "Route tests from the recorded baseline and a replayable request file can be downloaded in Code Quality "
                "> Regression > Characterization tests." if store.latest_run(context.project_id, done["check_id"], "baseline")
                else "Record a baseline in Code Quality > Regression to get route tests that pin the base version's responses.")}


MAX_PRIORITY_ROWS = 25


def _priorities(project_id: str, revision_id: str) -> dict[str, Any]:
    from bootstrap.service import priorities

    return priorities(project_id, revision_id)


def _brief_unit(unit: dict[str, Any]) -> dict[str, Any]:
    return {key: unit.get(key) for key in ("rank", "kind", "method", "path", "handler", "file", "function",
                                           "priority", "risk", "reasons", "tested_by")}


def test_priorities(args: dict[str, Any], context: ToolContext, *, rank: Any = _priorities) -> dict[str, Any]:
    from bootstrap.service import BootstrapError
    from regression.service import RegressionUnavailable

    if not (context.project_id and context.revision_id):
        return {"state": "unavailable", "routes": [], "detail": "Test priorities need an indexed project revision."}
    limit = args.get("limit", 15)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_PRIORITY_ROWS:
        raise ToolCallRejected("invalid_arguments", f"limit must be a whole number from 1 to {MAX_PRIORITY_ROWS}.")
    try:
        result = rank(context.project_id, context.revision_id)
    except (BootstrapError, RegressionUnavailable) as exc:
        return {"state": "unavailable", "routes": [], "detail": str(exc)}
    return {"state": "done", "revision_id": context.revision_id, "counts": result.get("counts"),
            "factors": result.get("factors"), "history": result.get("history"),
            "routes": [_brief_unit(u) for u in result.get("routes", [])[:limit]],
            "pages": [_brief_unit(u) for u in result.get("pages", [])[:limit]],
            "files": [{key: row.get(key) for key in ("file", "priority", "risk", "reasons")}
                      for row in result.get("files", [])[:limit]],
            "notes": result.get("notes", []),
            "where": "Code Quality > Regression > Test priorities shows the full list and downloads it."}


def _verify(store: Any, project_id: str, check_id: str) -> dict[str, Any]:
    from bootstrap.service import verification

    return verification(store, project_id, check_id)


def test_verification(args: dict[str, Any], context: ToolContext, *, store: Any = None,
                      verify: Any = _verify) -> dict[str, Any]:
    from bootstrap.service import BootstrapError
    from regression.service import RegressionUnavailable
    from regression.store import CheckNotFound

    if not context.project_id:
        return {"state": "unavailable", "tests": [], "detail": "Verification needs a project."}
    store = store or _store()
    check_id, base = args.get("check_id"), args.get("base_revision_id")
    if check_id is not None and (not isinstance(check_id, str) or not check_id):
        raise ToolCallRejected("invalid_arguments", "check_id must be a check's id.")
    if check_id is None:
        if not isinstance(base, str) or not base or not context.revision_id:
            raise ToolCallRejected("invalid_arguments", "Give check_id, or base_revision_id in a chat on a revision.")
        check_id = next((c["check_id"] for c in store.list(context.project_id)
                         if c["base_revision_id"] == base and c["candidate_revision_id"] == context.revision_id
                         and c["state"] == "done"), None)
        if check_id is None:
            return {"state": "none", "tests": [],
                    "detail": "No finished regression check for this revision pair; run regression_check first."}
    try:
        result = verify(store, context.project_id, check_id)
    except CheckNotFound:
        return {"state": "none", "tests": [], "detail": "No regression check with that id in this project."}
    except (BootstrapError, RegressionUnavailable) as exc:
        return {"state": "unavailable", "tests": [], "detail": str(exc)}
    rows = sorted(result.get("tests", []), key=lambda r: (not r.get("behavior_changed"),
                                                          r.get("verdict") not in ("wrong_on_base", "flaky")))
    coverage = result.get("change_coverage")
    return {"state": "done", "check_id": check_id, "counts": result.get("counts"), "tests": rows[:MAX_ITEMS],
            "change_coverage": {key: coverage.get(key) for key in ("executable", "covered", "rate", "not_in_report")}
            if coverage else None,
            "mutation": {key: (result.get("mutation") or {}).get(key) for key in ("tool", "score", "totals")}
            if result.get("mutation") else None,
            "tests_to_run": result.get("tests_to_run", [])[:40], "reports": result.get("reports", []),
            "notes": result.get("notes", []),
            "meaning": "Verdicts come from JUnit reports the developer uploaded: wrong_on_base means the generated "
                       "test fails on the base version (fix or drop it); flaky means mixed results on base; "
                       "behavior_changed means it passed on base and fails on the candidate."}


REGRESSION_TOOLS = [
    ToolDefinition(
        name="regression_check",
        description=(
            "Check whether a refactor or upgrade changed behavior: compare this revision with an older base "
            "revision. Returns changed symbols and affected routes, each with a verdict (unchanged, "
            "changed_expected, suspected_regression, not_covered), its path and line, and what covers it "
            "(tests, runtime). Equivalence verdicts are model judgments, not proof; report uncovered items "
            "as unverified. The first call starts the check; call again for the report."),
        input_schema={"type": "object", "properties": {
            "base_revision_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "start": {"type": "boolean", "default": True,
                      "description": "Start a check when none exists for this pair."}},
            "required": ["base_revision_id"], "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=WORKFLOWS, handler=regression_check,
        timeout_seconds=30,
    ),
    ToolDefinition(
        name="test_priorities",
        description=(
            "Where to write tests first in this revision: routes, pages and files ranked by risk (how often the "
            "file changed in Git, its complexity, its production errors when Sentry is connected), with routes an "
            "existing test reaches cut to a third. Each row gives its file, handler and reasons in words. Use it "
            "for legacy code with few tests before suggesting what to cover."),
        input_schema={"type": "object", "properties": {
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PRIORITY_ROWS, "default": 15,
                      "description": "Rows to return per list."}},
            "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=WORKFLOWS, handler=test_priorities,
        timeout_seconds=120,
    ),
    ToolDefinition(
        name="test_verification",
        description=(
            "Whether the generated characterization tests of a regression check hold, from test, coverage and "
            "mutation reports the developer ran and uploaded: per test verdicts (stable, passed_once, flaky, "
            "wrong_on_base, unverified) and behavior_changed on the candidate, how much of the change the tests "
            "ran, and existing tests to run for the change. Give check_id, or base_revision_id for this "
            "revision's check."),
        input_schema={"type": "object", "properties": {
            "check_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "base_revision_id": {"type": "string", "minLength": 1, "maxLength": 200}},
            "additionalProperties": False},
        effect=EFFECT_READ_ONLY, source=SOURCE_BUILTIN, workflows=WORKFLOWS, handler=test_verification,
        timeout_seconds=120,
    ),
]
