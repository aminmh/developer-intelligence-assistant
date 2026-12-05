"""Internal check-in endpoints (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T6).

The web server checks project access and names the acting user in ``X-User-Id``; this service trusts the
internal secret only, like the Sentry endpoints. Only verification resolves a check-in, so ``resolved`` is
not a status a caller can set.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from checkins.store import STATUSES, CheckInStore, InvalidTransition
from telemetry.http import authorize_internal

router = APIRouter(prefix="/checkins", tags=["Check-ins"], dependencies=[Depends(authorize_internal)])

UserId = Annotated[str | None, Header(alias="X-User-Id", max_length=255)]


class TransitionBody(BaseModel):
    status: Literal["open", "in_progress", "awaiting_verification", "snoozed", "dismissed"]
    reason: str | None = Field(None, max_length=64)
    note: str | None = Field(None, max_length=2000)
    snooze_until: str | None = Field(None, max_length=64)


def _store() -> CheckInStore:
    return CheckInStore()


def _project(project_id: str) -> str:
    from telemetry.snapshot import validate_project_id

    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return project_id


def _check_in(store: CheckInStore, check_in_id: str) -> dict[str, Any]:
    try:
        return store.get(check_in_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Check-in not found.") from exc


@router.get("")
def list_check_ins(project_id: str | None = Query(None, max_length=128),
                   owner_sub: str | None = Query(None, max_length=255),
                   status: str | None = Query(None, max_length=32),
                   limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail=f"Unknown check-in status: {status}.")
    project = _project(project_id) if project_id is not None else None
    return {"check_ins": _store().list(project_id=project, owner_sub=owner_sub, status=status, limit=limit)}


@router.get("/{check_in_id}")
def get_check_in(check_in_id: str) -> dict[str, Any]:
    store = _store()
    check_in = _check_in(store, check_in_id)
    return {"check_in": check_in, "activity": store.activity(check_in_id)}


@router.post("/{check_in_id}/transition")
def transition_check_in(check_in_id: str, body: TransitionBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Move a check-in for a user: start, mark done (awaiting verification), snooze, dismiss or reopen."""
    if not x_user_id:
        raise HTTPException(status_code=400, detail="A check-in move needs the acting user (X-User-Id).")
    store = _store()
    _check_in(store, check_in_id)
    try:
        check_in = store.transition(check_in_id, body.status, actor=x_user_id, reason=body.reason, note=body.note,
                                    snooze_until=body.snooze_until)
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"check_in": check_in}


@router.get("/projects/{project_id}/owner")
def get_default_owner(project_id: str) -> dict[str, Any]:
    return {"owner_sub": _store().default_owner(_project(project_id))}


@router.put("/projects/{project_id}/owner")
def set_default_owner(project_id: str, owner_sub: str | None = Body(None, embed=True, max_length=255)) -> dict[str, Any]:
    """The owner new check-ins of the project get; null clears it."""
    store = _store()
    store.set_default_owner(_project(project_id), owner_sub or None)
    return {"owner_sub": store.default_owner(project_id)}
