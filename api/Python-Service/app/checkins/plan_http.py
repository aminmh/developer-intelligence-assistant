"""Internal endpoints of the project improvement plan (.archcore/check-in-calendar/check-in-improvement-plan.spec.md).

Like the other check-in endpoints, this service trusts the internal secret; the web server checks that the caller
may read the project, or operate it for generating, assigning and settings, and names the user in ``X-User-Id``.
Generating runs in the background on the shared run store: collecting evidence and the model call take minutes.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from checkins.http import UserId, _project, _store
from checkins.plan_store import InvalidTaskMove, PlanStore, checked_recently
from telemetry.http import authorize_internal

router = APIRouter(prefix="/checkins", tags=["Check-ins"], dependencies=[Depends(authorize_internal)])
logger = logging.getLogger(__name__)
FAILURE_SHOWN_MINUTES = 15


class GenerateBody(BaseModel):
    period_from: str | None = Field(None, max_length=10)
    period_to: str | None = Field(None, max_length=10)


class TaskBody(BaseModel):
    status: Literal["proposed", "accepted", "in_progress", "done", "dropped"] | None = None
    owner_sub: str | None = Field(None, max_length=255)
    assign: bool = False


class SettingsBody(BaseModel):
    weekly_refresh: bool
    auto_regenerate: bool


def _plans() -> PlanStore:
    return PlanStore(_store().path)


def _sources():
    from checkins.plan_evidence import Sources

    return Sources(_store())


def _model_call():
    """None uses the remote model; tests replace it."""
    return None


def _user(x_user_id: str | None, action: str) -> str:
    if not x_user_id:
        raise HTTPException(status_code=400, detail=f"{action} needs the acting user (X-User-Id).")
    return x_user_id


def _runs(project_id: str) -> tuple[bool, dict[str, Any] | None]:
    from runs.model import IMPROVEMENT_PLAN
    from runs.store import default_store

    rows = default_store().list(project_id=project_id, analysis_type=IMPROVEMENT_PLAN, limit=10)
    running = any(row["status"] in ("queued", "running") for row in rows)
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=FAILURE_SHOWN_MINUTES)).isoformat()
    failed = next(({"run_id": row["id"], "error": row.get("error") or "The plan could not be written. Try again.",
                    "error_code": row.get("error_code")} for row in rows
                   if row["status"] == "failed" and (row.get("finished_at") or "") >= cutoff), None)
    return running, failed


@router.get("/projects/{project_id}/plan")
def get_plan(project_id: str) -> dict[str, Any]:
    """The current plan with progress rechecked (at most every 15 minutes), the scorecard and running state."""
    from checkins.plan_progress import refresh, view

    project = _project(project_id)
    plans, sources = _plans(), _sources()
    running, failed = _runs(project)
    plan = plans.current(project)
    if plan is None:
        return {"plan": None, "running": running, "failed": failed, "settings": plans.settings(project)}
    if not checked_recently(plan):
        refresh(plans, plan, sources)
        plan = plans.plan(plan["plan_id"])
    return {**view(plans, plan, sources), "running": running, "failed": failed, "settings": plans.settings(project)}


def _generate_in_background(run_id: str, project_id: str, period: Any, user: str) -> None:
    from checkins.improvement_plan import PlanError
    from checkins.plan_service import NothingToPlan, create_plan
    from runs.model import FAILED, SUCCEEDED
    from runs.store import default_store

    runs = default_store()
    try:
        plan = create_plan(project_id, period, checkin_store=_store(), plan_store=_plans(), sources=_sources(),
                           created_by=user, model_call=_model_call())
        runs.finish(run_id, SUCCEEDED, result_ref=plan["plan_id"])
    except NothingToPlan as exc:
        runs.finish(run_id, FAILED, error=str(exc), error_code="nothing_to_plan")
    except PlanError as exc:
        runs.finish(run_id, FAILED, error=str(exc), error_code="plan_unusable")
    except Exception as exc:  # noqa: BLE001 — the model's error text may echo the prompt; keep the type only
        logger.warning("improvement_plan_failed project=%s error_type=%s", project_id, type(exc).__name__)
        runs.finish(run_id, FAILED, error="The model could not be reached. Try again.", error_code="model_failed")


@router.post("/projects/{project_id}/plan", status_code=202)
def start_plan(project_id: str, body: GenerateBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Start writing a new plan version from the evidence of the chosen period."""
    from checkins.plan_evidence import PlanInputError, parse_period
    from infra import remote_consent
    from runs.model import IMPROVEMENT_PLAN
    from runs.store import RunBusy, default_store
    from runtime import llm

    user = _user(x_user_id, "Writing a plan")
    project = _project(project_id)
    try:
        period = parse_period(body.period_from, body.period_to)
    except PlanInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        remote_consent.require_remote_source_allowed(project)
    except remote_consent.RemoteSourceNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not llm.remote_configured():
        raise HTTPException(status_code=503, detail="No remote model is configured for plans.")
    run_id = f"ipr_{uuid4().hex}"
    try:
        default_store().claim(run_id, IMPROVEMENT_PLAN, project, limits=[(f"improvement_plan:{project}", 1)],
                              owner_sub=user, detail=f"{period.start.date()}|{period.end.date()}")
    except RunBusy as exc:
        raise HTTPException(status_code=409, detail="A plan for this project is already being written.") from exc
    threading.Thread(target=_generate_in_background, name=f"improvement-plan-{run_id}", daemon=True,
                     args=(run_id, project, period, user)).start()
    return {"run_id": run_id, "status": "running", "period": period.as_dict()}


@router.post("/projects/{project_id}/plan/refresh")
def refresh_plan(project_id: str) -> dict[str, Any]:
    """Recheck the evidence and add a snapshot now; no model call."""
    from checkins.plan_progress import refresh, view

    project = _project(project_id)
    plans, sources = _plans(), _sources()
    plan = plans.current(project)
    if plan is None:
        raise HTTPException(status_code=404, detail="This project has no plan yet.")
    counts = refresh(plans, plan, sources, snapshot=True)
    running, failed = _runs(project)
    return {**view(plans, plans.plan(plan["plan_id"]), sources), "refreshed": counts, "running": running,
            "failed": failed, "settings": plans.settings(project)}


@router.put("/projects/{project_id}/plan/tasks/{task_id}")
def update_task(project_id: str, task_id: str, body: TaskBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Move a task (never to done: only its evidence closes it) or assign it."""
    user = _user(x_user_id, "Changing a plan task")
    project = _project(project_id)
    plans = _plans()
    try:
        task = plans.task(project, task_id[:64])
        if body.status is not None:
            task = plans.move_task(project, task["task_id"], body.status, actor=user)
        if body.assign:
            task = plans.assign_task(project, task["task_id"], body.owner_sub, actor=user)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Plan task not found.") from exc
    except InvalidTaskMove as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task": task}


@router.get("/projects/{project_id}/plan/history")
def plan_history(project_id: str) -> dict[str, Any]:
    plans = _plans()
    versions = []
    for plan in plans.history(_project(project_id)):
        tasks = plans.tasks(plan["plan_id"])
        versions.append({key: plan[key] for key in ("plan_id", "version", "current", "period", "created_at",
                                                    "created_by", "trigger", "model")}
                        | {"tasks": len(tasks), "tasks_done": sum(1 for task in tasks if task["status"] == "done")})
    return {"versions": versions}


@router.get("/projects/{project_id}/plan/settings")
def get_plan_settings(project_id: str) -> dict[str, Any]:
    return {"settings": _plans().settings(_project(project_id))}


@router.put("/projects/{project_id}/plan/settings")
def save_plan_settings(project_id: str, body: SettingsBody) -> dict[str, Any]:
    return {"settings": _plans().save_settings(_project(project_id), weekly_refresh=body.weekly_refresh,
                                               auto_regenerate=body.auto_regenerate)}
