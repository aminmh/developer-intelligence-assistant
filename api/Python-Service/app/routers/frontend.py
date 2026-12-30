"""HTTP API for front-end project understanding (UI map).

Called only by the web server, which checks the user's project access first.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Query

from infra.settings import settings
from projects.frontend.service import UiMapUnavailable, checks_for_revision, existing_implementations, ui_map_for_revision
from telemetry.snapshot import validate_project_id, validate_revision_id

router = APIRouter(prefix="/frontend", tags=["Front-end"])


@router.get("/projects/{project_id}/ui-map", summary="Routes, components, stores, and HTTP calls of a front-end project")
def read_ui_map(
    project_id: str,
    revision_id: str | None = None,
    app: str | None = None,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        if revision_id:
            validate_revision_id(revision_id)
        return ui_map_for_revision(project_id, revision_id, app or None)
    except UiMapUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/request-handlers", summary="The back-end code that answers a front end's requests")
def read_request_handlers(
    project_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from projects.frontend.handlers import handlers_for_project

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return handlers_for_project(project_id)
    except UiMapUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/linked-projects", summary="The projects this one calls, and those that call it")
def read_linked_projects(
    project_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from api_contracts.store import default_store
    from projects.frontend.linked import linked_projects

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return {"project_id": project_id, "projects": linked_projects(project_id, default_store())}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/linked-projects/{provider_id}/matches", summary="How many requests of a front end a linked back end answers")
def read_link_matches(
    project_id: str,
    provider_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from projects.frontend.linked import match_summary

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        validate_project_id(provider_id)
        return match_summary(project_id, provider_id)
    except UiMapUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _stack_answer(project_id: str, *, detect: bool) -> dict[str, Any]:
    from projects.frontend.linked_code import LinkedCode, LinkedCodeUnavailable
    from projects.stack.evidence import folders_of, walk
    from projects.stack.model import StackUnavailable
    from projects.stack.readers import request_readers, route_readers
    from projects.stack.service import saved_stack, stack_of

    answer: dict[str, Any] = {"project_id": project_id, "readers": {"routes": list(route_readers()), "requests": list(request_readers())},
                              "folders": []}
    code = LinkedCode()
    try:
        source = code.source(project_id, code.revision(project_id))
    except LinkedCodeUnavailable as exc:
        return {**answer, "status": "unknown", "applications": [], "reason": str(exc)}
    answer["folders"] = [folder for folder in sorted(folders_of(walk(source))) if folder.count("/") < 4][:500]
    try:
        found = stack_of(project_id, source) if detect else saved_stack(project_id, source)
    except StackUnavailable as exc:
        return {**answer, "status": "unknown", "applications": [], "reason": str(exc)}
    return {**answer, **(found or {"status": "unknown", "applications": [], "reason": "The stack was not detected yet."})}


@router.get("/projects/{project_id}/stack", summary="The applications in a repository and how DIA reads them")
def read_stack(
    project_id: str,
    detect: bool = False,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    """With ``detect``, a stack that is not stored yet is asked of the external model, when the project allows it."""
    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return _stack_answer(project_id, detect=detect)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/projects/{project_id}/stack", summary="Correct the stack of a repository, or go back to the detected one")
def choose_project_stack(
    project_id: str,
    body: dict[str, Any],
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from projects.frontend.linked_code import LinkedCode, LinkedCodeUnavailable
    from projects.stack.service import choose_stack

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        code = LinkedCode()
        user = body.get("user_id") if isinstance(body.get("user_id"), str) else None
        choose_stack(project_id, code.source(project_id, code.revision(project_id)), body.get("applications"), user=user)
        return _stack_answer(project_id, detect=False)
    except LinkedCodeUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/live-version", summary="What is live in a project, and what an operator can choose")
def read_live_version(
    project_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from projects.linked_versions import live_options

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return live_options(project_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/projects/{project_id}/live-version", summary="Choose the live branch or environment of a project")
def choose_live_version(
    project_id: str,
    body: dict[str, Any],
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from projects.linked_versions import choose_live, live_options

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        choose_live(project_id, body.get("branch"), body.get("environment"), user=body.get("user_id") if isinstance(body.get("user_id"), str) else None)
        return live_options(project_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/projects/{project_id}/route-callers", summary="The linked front ends that call these routes")
def read_route_callers(
    project_id: str,
    body: dict[str, Any],
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    """``{"routes": [{"method", "path"}]}``. The web server drops the front ends its user cannot read."""
    from projects.frontend.callers import callers_of_routes

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return callers_of_routes(project_id, body.get("routes"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/api-handler", summary="The back-end code that answers one address")
def read_api_handler(
    project_id: str,
    method: Annotated[str, Query(pattern=r"^[A-Za-z]{3,7}$")],
    path: Annotated[str, Query(min_length=1, max_length=500)],
    source: bool = False,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from projects.frontend.handlers import handlers_of_address

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return handlers_of_address(project_id, method.upper(), path, with_source=source)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/request-usage", summary="When the back-end routes behind a front end's requests were last recorded")
def read_request_usage(
    project_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    from projects.frontend.request_usage import usage_for_project

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return usage_for_project(project_id)
    except UiMapUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/request-evidence", summary="What the back end did for one request of a front end")
def read_request_evidence(
    project_id: str,
    method: Annotated[str, Query(pattern=r"^[A-Z]{2,10}$")],
    url: Annotated[str, Query(min_length=1, max_length=1000)],
    at: Annotated[int, Query(gt=0, lt=10**14)],
    status: Annotated[int, Query(ge=0, le=599)] = 0,
    ms: Annotated[int, Query(ge=0, le=10**8)] = 0,
    exception: Annotated[str, Query(max_length=300)] = "",
    issues: bool = True,
    trace: Annotated[str, Query(pattern=r"^([0-9a-f]{32})?$")] = "",
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    """Queries, time and Sentry issues, for each back end that answers the request (spec back-end-evidence-for-page-problems)."""
    from projects.frontend.request_evidence import request_evidence

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        return request_evidence(project_id, method=method, url=url, status=status, at=at, ms=ms, exception=exception, issues=issues, trace=trace)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/live-setup", summary="Changes that set up Live screen views for a front end and its back end")
def read_live_setup(
    project_id: str,
    backend: str | None = None,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> Any:
    """One diff per repository, built from each project's newest ready revision (spec live-screens-setup-patch)."""
    from fastapi.responses import JSONResponse

    from projects.frontend.live_setup import SetupNeedsBackend, setup_changes

    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        if backend:
            validate_project_id(backend)
        return setup_changes(project_id, backend or None)
    except SetupNeedsBackend as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "candidates": exc.candidates})
    except LookupError as exc:
        raise HTTPException(409, str(exc).strip("'\"")) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/checks", summary="Accessibility, security, reliability, and performance checks of a front-end project")
def read_checks(
    project_id: str,
    revision_id: str | None = None,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        if revision_id:
            validate_revision_id(revision_id)
        return checks_for_revision(project_id, revision_id)
    except UiMapUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/projects/{project_id}/existing", summary="Existing routes, components, stores, requests and operations for a feature")
def read_existing(
    project_id: str,
    query: str = "",
    revision_id: str | None = None,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
) -> dict[str, Any]:
    if not settings.internal_secret or x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        validate_project_id(project_id)
        if revision_id:
            validate_revision_id(revision_id)
        if len(query) > 500:
            raise ValueError("Describe the feature in at most 500 characters.")
        return existing_implementations(project_id, query, revision_id=revision_id)
    except UiMapUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
