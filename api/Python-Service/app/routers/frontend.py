"""HTTP API for front-end project understanding (UI map).

Called only by the web server, which checks the user's project access first.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException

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
