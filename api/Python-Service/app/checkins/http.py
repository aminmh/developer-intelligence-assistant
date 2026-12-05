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


# ---- AI root cause (.archcore/check-in-calendar/check-in-root-cause.spec.md) --------------------------------------------

class RatingBody(BaseModel):
    rating: Literal["helpful", "not_helpful"]


def _issue(project_id: str, issue_id: str) -> dict[str, Any] | None:
    from telemetry.sentry.store import SentryIssueStore

    return next((row for row in SentryIssueStore().issues(project_id, limit=1000) if row["issue_id"] == issue_id), None)


def _analysis_deps() -> dict[str, Any]:
    from index.storage import get_storage
    from telemetry.registry import default_registry
    from telemetry.runtime import snapshot_definitions

    return {"registry": default_registry(), "definitions_loader": snapshot_definitions,
            "archive_loader": get_storage().get_snapshot_archive}


def _labelled(analysis: dict[str, Any] | None) -> dict[str, Any] | None:
    return {**analysis, "label": "hypothesis"} if analysis else None


@router.get("/{check_in_id}/analysis")
def get_analysis(check_in_id: str) -> dict[str, Any]:
    store = _store()
    _check_in(store, check_in_id)
    return {"analysis": _labelled(store.analysis(check_in_id))}


@router.post("/{check_in_id}/analysis")
def start_analysis(check_in_id: str, x_user_id: UserId = None) -> dict[str, Any]:
    """Ask the remote model for a root-cause hypothesis of a Sentry check-in and store it."""
    import logging

    from checkins.root_cause import RootCauseError, analyze, gather_sources
    from infra import remote_consent
    from runtime import llm

    store = _store()
    check_in = _check_in(store, check_in_id)
    if check_in["source"] != "sentry":
        raise HTTPException(status_code=400, detail="Only check-ins from Sentry can be analyzed.")
    try:
        remote_consent.require_remote_source_allowed(check_in["project_id"])
    except remote_consent.RemoteSourceNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not llm.remote_configured():
        raise HTTPException(status_code=503, detail="No remote model is configured for analyses.")
    issue = _issue(check_in["project_id"], str(check_in["evidence"].get("issue_id") or ""))
    if issue is None:
        raise HTTPException(status_code=404, detail="The Sentry issue of this check-in is no longer stored.")
    deps = _analysis_deps()
    model_call = deps.pop("model_call", None)
    sources, _available = gather_sources(check_in["project_id"], issue, **deps)
    try:
        result, model, provider = analyze(issue, sources, **({"model_call": model_call} if model_call else {}))
    except RootCauseError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — the model's error text may echo the prompt; log the type only
        logging.getLogger(__name__).warning("checkin_analysis_failed check_in=%s error_type=%s", check_in_id,
                                            type(exc).__name__)
        raise HTTPException(status_code=502, detail="The model could not be reached. Try again.") from exc
    saved = store.save_analysis(check_in_id, result, model=model, provider=provider)
    store.log(check_in_id, x_user_id or "system", "analyzed")
    return {"analysis": _labelled(saved)}


@router.put("/{check_in_id}/analysis/rating")
def rate_analysis(check_in_id: str, body: RatingBody, x_user_id: UserId = None) -> dict[str, Any]:
    if not x_user_id:
        raise HTTPException(status_code=400, detail="A rating needs the rating user (X-User-Id).")
    store = _store()
    _check_in(store, check_in_id)
    try:
        return {"analysis": _labelled(store.rate_analysis(check_in_id, body.rating, user=x_user_id))}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="This check-in has no analysis to rate.") from exc
