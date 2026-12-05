"""Internal Sentry endpoints. The web server checks project access and reads the token from the
desktop credential helper; it reaches this service only in the ``X-Sentry-Token`` header of a
sync request and is never stored here
(.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md decision 4)."""
from __future__ import annotations

import threading
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query

from telemetry.http import authorize_internal

router = APIRouter(prefix="/telemetry/sentry", tags=["Sentry"], dependencies=[Depends(authorize_internal)])


def _project(project_id: str) -> str:
    from telemetry.snapshot import validate_project_id

    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return project_id


def _deps():
    from telemetry.sentry.sync import SyncDeps

    return SyncDeps()


def _error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": getattr(exc, "code", "sentry_invalid"), "message": str(exc)})


@router.get("/connections")
def list_connections() -> dict[str, Any]:
    """Every connected project, for the web server's 10-minute sync (no URLs or slugs)."""
    return {"connections": _deps().connections.all()}


@router.get("/{project_id}/connection")
def get_connection(project_id: str) -> dict[str, Any]:
    return {"connection": _deps().connections.get(_project(project_id))}


@router.put("/{project_id}/connection")
def save_connection(project_id: str, body: dict = Body(...)) -> dict[str, Any]:
    from telemetry.sentry.connection import SentryError

    try:
        return {"connection": _deps().connections.save(_project(project_id), body)}
    except SentryError as exc:
        raise _error(exc) from exc


@router.delete("/{project_id}/connection")
def delete_connection(project_id: str) -> dict[str, Any]:
    return {"deleted": _deps().connections.delete(_project(project_id))}


@router.post("/{project_id}/sync", status_code=202)
def start_sync(project_id: str, x_sentry_token: str = Header(..., min_length=1, max_length=8192),
               trigger: str = Query("manual"), background: bool = Query(True),
               x_user_id: Annotated[str | None, Header(alias="X-User-Id", max_length=255)] = None) -> dict[str, Any]:
    """Claim and start one error sync; 409 while one runs for the project. The web server names the
    user (or its scheduler) in ``X-User-Id``; check-ins created by the sync may be assigned to them."""
    from runs.store import RunBusy
    from telemetry.sentry.sync import claim_sync, run_sync

    deps = _deps()
    if deps.connections.get(_project(project_id)) is None:
        raise HTTPException(status_code=404, detail="Connect a Sentry project first.")
    try:
        run_id = claim_sync(project_id, deps, trigger=trigger, owner_sub=x_user_id or None)
    except RunBusy as exc:
        raise HTTPException(status_code=409, detail={"message": "A Sentry sync is already running.",
                                                     "run_id": exc.active_run_id}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if background:
        threading.Thread(target=run_sync, args=(project_id, x_sentry_token, run_id, deps),
                         name=f"sentry-sync-{run_id[:11]}", daemon=True).start()
        return {"run_id": run_id, "status": "running"}
    return {"run_id": run_id, **run_sync(project_id, x_sentry_token, run_id, deps)}


@router.get("/{project_id}/issues")
def list_issues(project_id: str, revision_id: str | None = Query(None, max_length=64),
                limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
    return {"issues": _deps().issues.issues(_project(project_id), revision_id=revision_id, limit=limit)}
