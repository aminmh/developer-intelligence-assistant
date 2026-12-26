"""Internal endpoints of Planning (.archcore/planning/planning.spec.md).

This service trusts the internal secret. The web server decides who may read, add a request, operate or administer the
project, and names the user in ``X-User-Id``.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import logging
import threading
from typing import Annotated, Any, Literal
from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from planning import roadmaps, service, values
from planning.imports.errors import UnreadableRoadmap
from planning.imports.reader import MAX_FILE_BYTES
from planning.store import Conflict, PlanningStore, new_id, now_iso
from runs.model import PLANNING_RECOMMENDATION
from telemetry.http import authorize_internal

router = APIRouter(prefix="/planning/projects/{project_id}", tags=["Planning"], dependencies=[Depends(authorize_internal)])
logger = logging.getLogger(__name__)

FAILURE_SHOWN_MINUTES = 15
MAX_GOALS, MAX_REQUESTS, MAX_CAPACITY = 100, 1_000, 200
UserHeader = Annotated[str | None, Header(alias="X-User-Id", max_length=255)]


def _user(x_user_id: UserHeader = None) -> str:
    if not x_user_id:
        raise HTTPException(400, "This change needs the acting user (X-User-Id).")
    return x_user_id


def _project(project_id: str) -> str:
    from infra.internal_auth import require_project_id

    require_project_id(project_id)
    return project_id


Actor = Annotated[str, Depends(_user)]
Project = Annotated[str, Depends(_project)]


def _store() -> PlanningStore:
    return PlanningStore()


def _model_call():
    """None uses the external model; tests replace it."""
    return None


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("due_on", "start_on", "starts_on", "ends_on", check_fields=False)
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        if not value:
            return None
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ValueError("Use a date as YYYY-MM-DD.") from exc

    @field_validator("size", check_fields=False)
    @classmethod
    def _size(cls, value: str | None) -> str | None:
        if not value:
            return None
        if (size := values.size_of(value)) is None:
            raise ValueError("Use XS, S, M, L, XL, days such as 3d, or points such as 5p for the size.")
        return size

    @field_validator("jira_key", check_fields=False)
    @classmethod
    def _key(cls, value: str | None) -> str | None:
        if not value:
            return None
        if (key := values.jira_key_of(value)) is None:
            raise ValueError("A Jira key looks like SHOP-123.")
        return key


Priority = Literal["highest", "high", "medium", "low"]
Status = Literal["todo", "in_progress", "blocked", "done", "dropped"]
Importance = Literal["high", "medium", "low"]


class ItemBody(_Body):
    title: str = Field(min_length=1, max_length=300)
    detail: str = Field("", max_length=2_000)
    status: Status = "todo"
    owner: str = Field("", max_length=200)
    goal: str = Field("", max_length=200)
    section: str = Field("", max_length=200)
    reference: str = Field("", max_length=100)
    start_on: str | None = None
    due_on: str | None = None
    size: str | None = Field(None, max_length=20)
    priority: Priority | None = None
    jira_key: str | None = Field(None, max_length=60)


class ColumnBody(_Body):
    name: str = Field(max_length=300)
    field: Literal["title", "detail", "status", "owner", "goal", "start_on", "due_on", "size", "priority", "jira_key", "reference"] | None = None


class ApplyBody(_Body):
    sheet: str = Field("", max_length=200)
    columns: list[ColumnBody] = Field(default_factory=list, max_length=300)
    roadmap_id: str | None = Field(None, max_length=64)
    version: int = 0
    name: str = Field(min_length=1, max_length=120)
    filename: str = Field(max_length=200)
    items: list[ItemBody] = Field(max_length=2_000)


class ItemChange(_Body):
    status: Status | None = None
    goal_id: str | None = Field(None, max_length=64)
    start_on: str | None = None
    due_on: str | None = None
    size: str | None = Field(None, max_length=20)
    priority: Priority | None = None


class GoalBody(_Body):
    kind: Literal["goal", "constraint"] = "goal"
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field("", max_length=1_000)
    importance: Importance = "medium"


class RequestBody(_Body):
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field("", max_length=2_000)


class RequestChange(_Body):
    title: str | None = Field(None, min_length=1, max_length=200)
    detail: str | None = Field(None, max_length=2_000)
    status: Literal["open", "done", "declined"] | None = None
    goal_id: str | None = Field(None, max_length=64)
    due_on: str | None = None
    size: str | None = Field(None, max_length=20)
    priority: Priority | None = None
    jira_key: str | None = Field(None, max_length=60)


class CapacityBody(_Body):
    label: str = Field(min_length=1, max_length=120)
    days: float = Field(gt=0, le=1_000)
    starts_on: str
    ends_on: str


class SettingsBody(_Body):
    model_consent: bool | None = None
    velocity_enabled: bool | None = None


class SuggestionBody(_Body):
    status: Literal["confirmed", "rejected"]


class DecisionBody(_Body):
    candidate_id: str = Field(max_length=300)
    action: Literal["accept", "reject", "reopen", "move"]
    reason: str = Field("", max_length=1_000)
    before_id: str | None = Field(None, max_length=300)


def _guard(work, *args: Any, missing: str = "It was not found. Reload the page.", **kwargs: Any) -> Any:
    try:
        return work(*args, **kwargs)
    except KeyError as exc:
        raise HTTPException(404, missing) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# ---- overview --------------------------------------------------------------------------------------------------------

def _runs(project_id: str) -> tuple[bool, str | None]:
    """Whether a recommendation is being made, and why the last one failed, for a short while."""
    from runs.store import default_store

    rows = default_store().list(project_id=project_id, analysis_type=PLANNING_RECOMMENDATION, limit=1)
    if not rows:
        return False, None
    recent = (datetime.now(timezone.utc) - timedelta(minutes=FAILURE_SHOWN_MINUTES)).isoformat()
    failed = rows[0]["status"] == "failed" and (rows[0].get("finished_at") or "") >= recent
    return rows[0]["status"] in ("queued", "running"), (rows[0].get("error") or "The recommendation failed. Try again.") if failed else None


@router.get("")
def overview(project: Project) -> dict[str, Any]:
    from runtime import llm

    from planning.jira.http import jira_view
    from planning.merge_http import repositories_view

    store = _store()
    running, failed = _runs(project)
    names = {row["goal_id"]: row["title"] for row in store.rows("planning_goals", project)}
    items = [row | {"goal": names.get(row["goal_id"], "")} for row in store.rows("planning_items", project, "position")]
    return {"model": {"consent": store.model_consent(project), "configured": llm.remote_configured()},
            "repositories": repositories_view(store, project),
            "jira": jira_view(store, project), "velocity_enabled": store.velocity_enabled(project),
            "roadmaps": [{key: value for key, value in row.items() if key != "layout_json"} | {"items": [item for item in items if item["roadmap_id"] == row["roadmap_id"]]}
                         for row in store.rows("planning_roadmaps", project)],
            "goals": store.rows("planning_goals", project), "requests": store.rows("planning_requests", project, "created_at DESC"),
            "capacity": store.rows("planning_capacity", project, "starts_on"),
            "recommendation": service.view(store, project), "running": running, "failed": failed}


@router.put("/settings")
def save_settings(project: Project, body: SettingsBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    if body.model_consent is not None:
        store.set_model_consent(project, body.model_consent, actor=actor)
    if body.velocity_enabled is not None:
        store.set_velocity_enabled(project, body.velocity_enabled, actor=actor)
    return {"model_consent": store.model_consent(project), "velocity_enabled": store.velocity_enabled(project)}


# ---- importing a roadmap ---------------------------------------------------------------------------------------------

async def _file(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(413, "The file is larger than 20 MB. Remove images and unused sheets, then upload it again.")
    return bytes(data)


def _options(raw: str) -> dict[str, Any]:
    try:
        options = json.loads(unquote(raw)) if raw else {}
        mapping = options.get("mapping")
        if mapping is not None and not all(isinstance(key, str) and type(value) is int and value >= 0 for key, value in mapping.items()):
            raise ValueError
        return {"roadmap_id": options.get("roadmap_id") or None, "sheet": options.get("sheet"), "mapping": mapping,
                "suggest": options.get("suggest") is True}
    except (ValueError, AttributeError) as exc:
        raise HTTPException(400, "The import options are invalid.") from exc


@router.post("/imports/preview")
async def preview_import(project: Project, request: Request,
                         x_file_name: Annotated[str, Header(max_length=1_000)],
                         x_import_options: Annotated[str, Header(max_length=4_000)] = "") -> dict[str, Any]:
    """What the file holds and how it differs from the stored roadmap. Nothing is stored (clauses 1 and 2)."""
    return await run_in_threadpool(_preview, project, unquote(x_file_name)[-200:], await _file(request), _options(x_import_options))


def _preview(project: str, filename: str, data: bytes, options: dict[str, Any]) -> dict[str, Any]:
    from planning.imports.reader import read

    store = _store()
    current = _guard(roadmaps.roadmap, store, project, options["roadmap_id"], missing="The roadmap was deleted. Import the file as a new one.") \
        if options["roadmap_id"] else None
    try:
        found = read(filename, data, sheet=options["sheet"], mapping=options["mapping"],
                     layout=json.loads(current["layout_json"]) if current else None)
    except UnreadableRoadmap as exc:
        raise HTTPException(422, str(exc)) from exc
    passages, warnings = found.pop("passages"), found.pop("warnings")
    if options["suggest"]:
        found["items"] = _suggested(store, project, passages)
    items, repeated = roadmaps.keyed(found["items"])
    found["items"] = list(items.values())
    if repeated:
        warnings.append(f"Listed twice, so read once: {', '.join(repeated[:5])}{' and others' if len(repeated) > 5 else ''}.")
    old = roadmaps.current_items(store, project, current["roadmap_id"]) if current else []
    return found | {"filename": filename, "warnings": warnings, "has_text": bool(passages), "model_blocked": service.model_blocked(store, project),
                    "version": current["version"] if current else 0, "changes": roadmaps.compare(old, found["items"]) if current else None,
                    "new_goals": roadmaps.new_goals(store, project, found["items"])}


def _suggested(store: PlanningStore, project: str, passages: list[dict[str, str]]) -> list[dict[str, Any]]:
    from planning.candidates import prompt_inputs
    from planning.recommendation import ModelAnswerError, items_from_passages, known_names
    from runtime.remote_answer import failure_message

    if blocked := service.model_blocked(store, project):
        raise HTTPException(409, blocked)
    if not passages:
        raise HTTPException(422, "The file has no running text to read.")
    try:
        return items_from_passages(passages, known_names(prompt_inputs(store, project)), _model_call())
    except ModelAnswerError as exc:
        raise HTTPException(502, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — the model's error text may echo the document
        logger.warning("planning_import_model_failed project=%s error_type=%s", project, type(exc).__name__)
        raise HTTPException(502, failure_message(exc)) from exc


@router.post("/imports/apply")
def apply_import(project: Project, body: ApplyBody, actor: Actor) -> dict[str, Any]:
    """Store the items the operator confirmed."""
    return {"roadmap": _guard(roadmaps.apply, _store(), project, [item.model_dump() for item in body.items], roadmap_id=body.roadmap_id,
                              version=body.version, name=body.name, filename=body.filename, actor=actor,
                              layout={"sheet": body.sheet, "columns": {column.name: column.field for column in body.columns}},
                              missing="The roadmap was deleted. Import the file as a new one.")}


@router.delete("/roadmaps/{roadmap_id}", status_code=204, response_model=None)
def delete_roadmap(project: Project, roadmap_id: str, actor: Actor) -> None:
    _guard(roadmaps.delete, _store(), project, roadmap_id)


# ---- items, goals, requests and capacity -----------------------------------------------------------------------------

def _change(store: PlanningStore, project: str, body: BaseModel) -> dict[str, Any]:
    """Only the fields that were sent. A goal must belong to the project."""
    change = body.model_dump(exclude_unset=True)
    if change.get("goal_id") and all(row["goal_id"] != change["goal_id"] or row["kind"] != "goal" for row in store.rows("planning_goals", project)):
        raise HTTPException(400, "This goal does not exist any more. Reload the page.")
    for field in ("status", "title", "detail"):  # these hold a value or stay as they are
        if field in change and change[field] is None:
            del change[field]
    return change


def _room(store: PlanningStore, table: str, project: str, limit: int, what: str) -> None:
    if len(store.rows(table, project)) >= limit:
        raise HTTPException(409, f"A project can hold {limit} {what}. Delete the ones you no longer need.")


@router.patch("/items/{item_id}")
def change_item(project: Project, item_id: str, body: ItemChange, actor: Actor) -> dict[str, Any]:
    store = _store()
    return {"item": _guard(store.update, "planning_items", "item_id", project, item_id, _change(store, project, body) | {"updated_at": now_iso()})}


@router.post("/goals", status_code=201)
def add_goal(project: Project, body: GoalBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    _room(store, "planning_goals", project, MAX_GOALS, "goals and constraints")
    return {"goal": store.insert("planning_goals", {"goal_id": new_id("pgl"), "project_id": project, **body.model_dump(), "created_by": actor,
                                                    "created_at": now_iso()})}


@router.put("/goals/{goal_id}")
def save_goal(project: Project, goal_id: str, body: GoalBody, actor: Actor) -> dict[str, Any]:
    return {"goal": _guard(_store().update, "planning_goals", "goal_id", project, goal_id, body.model_dump(exclude={"kind"}))}


@router.delete("/goals/{goal_id}", status_code=204, response_model=None)
def delete_goal(project: Project, goal_id: str, actor: Actor) -> None:
    store = _store()
    _guard(store.delete, "planning_goals", "goal_id", project, goal_id)
    with store.connect() as db:
        for table in ("planning_items", "planning_requests"):
            db.execute(f"UPDATE {table} SET goal_id=NULL WHERE project_id=? AND goal_id=?", (project, goal_id))
        db.execute("DELETE FROM planning_suggestions WHERE project_id=? AND kind='goal' AND target_id=?", (project, goal_id))


@router.post("/requests", status_code=201)
def add_request(project: Project, body: RequestBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    _room(store, "planning_requests", project, MAX_REQUESTS, "requests")
    return {"request": store.insert("planning_requests", {
        "request_id": new_id("prq"), "project_id": project, **body.model_dump(), "status": "open", "goal_id": None, "due_on": None, "size": None,
        "priority": None, "jira_key": values.jira_key_in_prose(body.title), "created_by": actor, "created_at": now_iso()})}


@router.patch("/requests/{request_id}")
def change_request(project: Project, request_id: str, body: RequestChange, actor: Actor) -> dict[str, Any]:
    store = _store()
    return {"request": _guard(store.update, "planning_requests", "request_id", project, request_id, _change(store, project, body))}


@router.delete("/requests/{request_id}", status_code=204, response_model=None)
def delete_request(project: Project, request_id: str, actor: Actor) -> None:
    _guard(_store().delete, "planning_requests", "request_id", project, request_id)


@router.post("/capacity", status_code=201)
def add_capacity(project: Project, body: CapacityBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    _room(store, "planning_capacity", project, MAX_CAPACITY, "capacity entries")
    if not body.starts_on or not body.ends_on or body.starts_on > body.ends_on:
        raise HTTPException(400, "Enter a first and a last day, in that order.")
    return {"capacity": store.insert("planning_capacity", {"capacity_id": new_id("pcp"), "project_id": project, **body.model_dump(),
                                                           "created_by": actor, "created_at": now_iso()})}


@router.delete("/capacity/{capacity_id}", status_code=204, response_model=None)
def delete_capacity(project: Project, capacity_id: str, actor: Actor) -> None:
    _guard(_store().delete, "planning_capacity", "capacity_id", project, capacity_id)


# ---- recommendation and decisions ------------------------------------------------------------------------------------

def _recommend_in_background(run_id: str, project: str, actor: str) -> None:
    from runs.model import FAILED, SUCCEEDED
    from runs.store import default_store

    runs = default_store()
    try:
        runs.finish(run_id, SUCCEEDED, result_ref=service.recommend(_store(), project, actor=actor, model_call=_model_call()))
    except service.NothingToRank as exc:
        runs.finish(run_id, FAILED, error=str(exc), error_code="nothing_to_rank")
    except Exception as exc:  # noqa: BLE001 — the run must not stay open
        logger.exception("planning_recommendation_failed project=%s", project)
        runs.finish(run_id, FAILED, error="The recommendation failed. Try again.", error_code=type(exc).__name__)


@router.post("/recommendations", status_code=202)
def start_recommendation(project: Project, actor: Actor) -> dict[str, Any]:
    """Rank in the background: reading the evidence and asking the model take up to a few minutes."""
    from runs.store import RunBusy, default_store

    run_id = f"prn_{uuid4().hex}"
    try:
        default_store().claim(run_id, PLANNING_RECOMMENDATION, project, limits=[(f"{PLANNING_RECOMMENDATION}:{project}", 1)], owner_sub=actor)
    except RunBusy as exc:
        raise HTTPException(409, "A recommendation for this project is already being made.") from exc
    threading.Thread(target=_recommend_in_background, name=run_id, daemon=True, args=(run_id, project, actor)).start()
    return {"run_id": run_id, "status": "running"}


@router.post("/recommendations/{recommendation_id}/decisions")
def add_decision(project: Project, recommendation_id: str, body: DecisionBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    _guard(service.decide, store, project, recommendation_id, body.candidate_id, body.action, actor=actor, reason=body.reason,
           before_id=body.before_id)
    return {"recommendation": service.view(store, project)}


@router.put("/suggestions/{suggestion_id}")
def decide_suggestion(project: Project, suggestion_id: str, body: SuggestionBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    _guard(store.update, "planning_suggestions", "suggestion_id", project, suggestion_id,
           {"status": body.status, "decided_by": actor, "decided_at": now_iso()})
    return {"recommendation": service.view(store, project)}


@router.get("/decisions")
def list_decisions(project: Project) -> dict[str, Any]:
    return {"decisions": _store().decisions(project, limit=200)}
