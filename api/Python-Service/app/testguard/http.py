"""HTTP route for the weakened-test check (@.archcore/agent-test-checks/agent-written-test-checks.spec.md, Surface).

The web server authorizes the project before proxying here; the route also requires the internal secret and user
identity, like the regression routes it sits next to. It reads findings only: nothing here accepts or dismisses one.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from regression.http import _authorize, _store
from regression.store import CheckNotFound

router = APIRouter(tags=["Test Changes"])


@router.get("/projects/{project_id}/regression-checks/{check_id}/test-changes",
            summary="Weakened tests in one regression check's pair of revisions")
async def test_changes(project_id: str, check_id: str, request: Request) -> Any:
    from testguard.service import section_for_check

    _authorize(request, project_id)

    def read() -> dict[str, Any]:
        try:
            return section_for_check(_store(), project_id, check_id)
        except CheckNotFound as exc:
            raise HTTPException(404, str(exc)) from exc

    return await run_in_threadpool(read)


# --- the test tools over HTTP, for /api/ide and the MCP adapter (spec clauses 27-29, Failure 2) -----------

IDE_TOOLS = ("test_targets", "test_changes", "test_verification", "upload_test_report", "api_fixtures")
MAX_TOOL_BODY = 11 * 1024 * 1024   # a 10 MB report plus its JSON wrapping


def _revision_for(project_id: str, revision_id: Any, commit_sha: Any) -> str | None:
    """The ready revision the call names: a revision id, else an indexed commit. None when not indexed."""
    if isinstance(revision_id, str) and revision_id:
        return revision_id
    if not isinstance(commit_sha, str) or not commit_sha:
        return None
    from telemetry.registry import default_registry

    try:
        row = default_registry().get(project_id, commit_sha)
    except ValueError as exc:
        raise HTTPException(422, "commit_sha must be a full commit SHA.") from exc
    return row["revision_id"] if row.get("state") == "ready" and row.get("revision_id") else None


def run_tool(project_id: str, tool: str, body: dict[str, Any], user_id: str) -> dict[str, Any]:
    """One call of a test tool, with the same handler DIA's chat uses, so the answers match."""
    from jsonschema import Draft202012Validator

    from agent_tools import testing
    from agent_tools.types import ToolCallRejected, ToolContext

    definition = next(d for d in (*testing.TESTING_TOOLS, *testing.IDE_ONLY_TOOLS) if d.name == tool)
    args = body.get("arguments", {})
    if not isinstance(args, dict):
        raise HTTPException(422, "arguments must be a JSON object.")
    # The same schema as the built-in tool, without the chat's 32 KB argument cap: a report may be 10 MB here.
    error = next(iter(sorted(Draft202012Validator(definition.input_schema).iter_errors(args), key=lambda e: list(e.path))), None)
    if error is not None:
        where = "/".join(str(part) for part in error.path) or "(root)"
        raise HTTPException(422, f"Tool arguments failed validation at {where}: {error.message[:300]}")
    commit = body.get("commit_sha")
    context = ToolContext(workflow="chat", project_id=project_id, commit_sha=commit if isinstance(commit, str) else None,
                          revision_id=_revision_for(project_id, body.get("revision_id"), commit))
    try:
        if tool == "upload_test_report":
            return testing.upload_test_report(args, context, user_id=user_id)
        return definition.handler(args, context)
    except ToolCallRejected as exc:
        raise HTTPException(422, exc.message) from exc


@router.post("/projects/{project_id}/test-tools/{tool}",
             summary="Call one test tool for a coding agent; the web server checks the token first")
async def call_tool(project_id: str, tool: str, request: Request) -> Any:
    from regression.http import _body

    if tool not in IDE_TOOLS:
        raise HTTPException(404, "No such test tool.")
    user_id = _authorize(request, project_id)
    body = await _body(request, MAX_TOOL_BODY)
    if not isinstance(body, dict):
        raise HTTPException(422, "Send a JSON object.")
    return await run_in_threadpool(run_tool, project_id, tool, body, user_id)


@router.get("/projects/{project_id}/api-fixtures",
            summary="MSW handlers and JSON fixtures from the linked back end's recordings; the web server checks "
                    "read access to both projects")
async def get_api_fixtures(project_id: str, request: Request, revision_id: str | None = None,
                           commit_sha: str | None = None, provider_project_id: str | None = None) -> Any:
    from testguard.fixtures import FixturesUnavailable, api_fixtures

    _authorize(request, project_id)
    revision = _revision_for(project_id, revision_id, commit_sha)
    if revision is None and not revision_id and not commit_sha:      # nothing named: the newest indexed revision
        from telemetry.registry import default_registry
        revision = (default_registry().latest_ready(project_id) or {}).get("revision_id")
    if revision is None:
        raise HTTPException(409, "This commit is not indexed yet. Sync the project, then ask again.")
    try:
        return await run_in_threadpool(api_fixtures, project_id, revision, provider_project_id=provider_project_id)
    except FixturesUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
