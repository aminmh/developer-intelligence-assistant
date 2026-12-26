"""Internal endpoints of Developer measures (.archcore/planning/developer-measures.spec.md).

The web server decides who is an admin and says so in ``X-Project-Role``; this service checks it once more. Anyone else
gets the same answer as for a project that measures nothing.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import Field

from developer_measures import bug_origin, report
from developer_measures.collect import running, start_round
from developer_measures.store import MeasuresStore
from planning.http import Actor, Project, _Body, _guard
from planning.store import PlanningStore
from telemetry.http import authorize_internal


def _admin(x_project_role: Annotated[str | None, Header(alias="X-Project-Role", max_length=20)] = None) -> None:
    if x_project_role != "admin":
        raise HTTPException(404, "Not found.")


router = APIRouter(prefix="/developer-measures/projects/{project_id}", tags=["Developer measures"], dependencies=[Depends(authorize_internal)])
ADMIN = [Depends(_admin)]
Days = Annotated[int, Query(ge=1, le=180)]


class SettingsBody(_Body):
    enabled: bool
    review: list[Annotated[str, Field(max_length=40)]] = Field(max_length=200)
    rejected: list[Annotated[str, Field(max_length=40)]] = Field(max_length=200)
    bug_types: list[Annotated[str, Field(max_length=200)]] = Field(max_length=100)


class BugBody(_Body):
    """``confirm`` names the source commit; ``reject`` says that no commit of the team caused the bug; ``undo`` reopens it."""
    decision: Literal["confirm", "reject", "undo"]
    repository: str = Field("", max_length=128)
    sha: str = Field("", max_length=64)
    reason: str = Field("", max_length=500)


class AuthorBody(_Body):
    email: str = Field(min_length=1, max_length=254)
    person_id: str | None = Field(None, max_length=64)


class ExclusionBody(_Body):
    person_id: str = Field(max_length=64)
    kind: Literal["task", "commit", "merge"]
    ref: str = Field(min_length=1, max_length=260)
    reason: str = Field(min_length=3, max_length=500)


def _stores() -> tuple[MeasuresStore, PlanningStore]:
    return MeasuresStore(), PlanningStore()


def _send():
    """None contacts GitLab; tests replace it."""
    return None


def _on(project: str) -> tuple[MeasuresStore, PlanningStore]:
    store, planning = _stores()
    if not store.settings(project)["enabled"]:
        raise HTTPException(409, "Developer measures are switched off for this project.")
    return store, planning


@router.get("/notice")
def notice(project: Project) -> dict[str, Any]:
    """For every member: whether people are measured and what is measured. No figure (clause 4)."""
    on = MeasuresStore().settings(project)["enabled"]
    return {"on": on, "measures": list(report.NOTICE) if on else []}


@router.get("", dependencies=ADMIN)
def get_overview(project: Project, actor: Actor, days: Days = 90) -> dict[str, Any]:
    store, planning = _stores()
    answer = report.overview(store, planning, project, days)
    if answer["settings"]["enabled"]:
        store.viewed(project, actor, f"the comparison, {days} days")
    return answer


@router.get("/people/{person_id}", dependencies=ADMIN)
def get_person(project: Project, person_id: str, actor: Actor, days: Days = 90) -> dict[str, Any]:
    store, planning = _on(project)
    answer = _guard(report.person, store, planning, project, person_id, days)
    store.viewed(project, actor, f"{answer['display']}, {days} days")
    return answer


@router.get("/views", dependencies=ADMIN)
def get_views(project: Project) -> dict[str, Any]:
    return {"views": MeasuresStore().rows("measure_views", project, "view_id DESC")[:200]}


@router.put("/settings", dependencies=ADMIN)
def put_settings(project: Project, body: SettingsBody, actor: Actor) -> dict[str, Any]:
    store, planning = _stores()
    known = {row["id"] for row in report.overview(store, planning, project, 1)["statuses"]}
    if body.enabled and not known:
        raise HTTPException(409, "Connect Jira in Planning first. The measures need its task history.")
    if set(body.review) & set(body.rejected):
        raise HTTPException(400, "A status can mean review or rejected, not both.")
    store.save_settings(project, body.model_dump(), actor=actor)
    if body.enabled:
        start_round(store, planning, project, send=_send())
    return {"settings": store.settings(project)}


@router.delete("/facts", status_code=204, response_model=None, dependencies=ADMIN)
def delete_facts(project: Project, actor: Actor) -> None:
    """Delete every fact about people. Only while the measures are off: a round would read them again."""
    store = MeasuresStore()
    if store.settings(project)["enabled"]:
        raise HTTPException(409, "Switch the measures off first.")
    if running(project):
        raise HTTPException(409, "DIA is still stopping the last round. Try again in a minute.")
    store.erase(project)


@router.post("/rounds", status_code=202, dependencies=ADMIN)
def run_round(project: Project, actor: Actor) -> dict[str, Any]:
    store, planning = _on(project)
    return {"started": start_round(store, planning, project, send=_send())}


@router.put("/bugs/{issue_key}", status_code=204, response_model=None, dependencies=ADMIN)
def decide_bug(project: Project, issue_key: str, body: BugBody, actor: Actor) -> None:
    store, _planning = _on(project)
    if body.decision == "undo":
        return _guard(store.delete, "measure_bugs", "issue_key", project, issue_key)
    _guard(bug_origin.decide, store, project, issue_key, confirm=body.decision == "confirm", repository=body.repository, sha=body.sha, reason=body.reason, actor=actor)


@router.put("/authors", status_code=204, response_model=None, dependencies=ADMIN)
def put_author(project: Project, body: AuthorBody, actor: Actor) -> None:
    store, planning = _on(project)
    _guard(report.choose_author, store, planning, project, body.email, body.person_id)
    start_round(store, planning, project, send=_send())


@router.post("/exclusions", status_code=204, response_model=None, dependencies=ADMIN)
def add_exclusion(project: Project, body: ExclusionBody, actor: Actor) -> None:
    store, planning = _on(project)
    _guard(report.exclude, store, planning, project, body.person_id, body.kind, body.ref, body.reason, actor=actor)


@router.delete("/exclusions/{exclusion_id}", status_code=204, response_model=None, dependencies=ADMIN)
def remove_exclusion(project: Project, exclusion_id: str, actor: Actor) -> None:
    store, _planning = _on(project)
    _guard(store.delete, "measure_exclusions", "exclusion_id", project, exclusion_id)
