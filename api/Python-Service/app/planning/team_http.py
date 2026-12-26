"""Endpoints of the team list, assignment and a member's own velocity (.archcore/planning/planning.spec.md clauses 17-22, F3).

The web server lets only operators call the team and assignment routes. ``/me`` answers for the caller alone: it takes no
person's id for a figure, so nobody can ask for someone else's.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field

from planning import assignment, next_task, team
from planning.http import Actor, Project, _Body, _guard, _store
from planning.jira.http import _client, _remote
from planning.values import JIRA_KEY
from telemetry.http import authorize_internal

router = APIRouter(prefix="/planning/projects/{project_id}", tags=["Planning"], dependencies=[Depends(authorize_internal)])
# Only an address that the sign-in provider verified arrives here.
VerifiedEmail = Annotated[str | None, Header(alias="X-User-Verified-Email", max_length=254)]
UserLabel = Annotated[str, Header(alias="X-User-Label", max_length=1_000)]


class PersonChange(_Body):
    status: Literal["member", "left_out"] | None = None
    area: str | None = Field(None, max_length=200)
    availability: int | None = Field(None, ge=0, le=100)
    link: Literal["confirm", "remove"] | None = None


class AssignRow(_Body):
    issue_key: str = Field(max_length=60, pattern=f"^{JIRA_KEY.pattern}$")
    person_id: str = Field(max_length=64)


class AssignBody(_Body):
    rows: list[AssignRow] = Field(min_length=1, max_length=assignment.MAX_TASKS)


class ClaimBody(_Body):
    person_id: str = Field(max_length=64)


def _commits(project: str):
    """Tests replace it."""
    return assignment.commits_with_keys(project)


def _team(store, project: str) -> list[dict[str, Any]]:
    return [{key: row[key] for key in ("person_id", "display", "status", "area", "availability", "claim_label")} | {"linked": bool(row["subject"]), "has_email": bool(row["email"])}
            for row in store.rows("planning_people", project, "display, person_id")]


@router.get("/team")
def list_team(project: Project) -> dict[str, Any]:
    return {"team": _team(_store(), project)}


@router.patch("/team/{person_id}")
def change_person(project: Project, person_id: str, body: PersonChange, actor: Actor) -> dict[str, Any]:
    store = _store()
    wanted = {key: value for key, value in body.model_dump(exclude_unset=True).items() if value is not None}
    _guard(team.change, store, project, person_id, wanted, actor=actor)
    return {"team": _team(store, project)}


@router.get("/assignments")
def suggestions(project: Project) -> dict[str, Any]:
    store = _store()
    log = [{key: row[key] for key in ("assignment_id", "issue_key", "display", "state", "note", "via", "actor", "at")} for row in store.rows("planning_assignments", project, "at DESC")[:20]]
    return assignment.suggest(store, project, commits=_commits) | {"log": log}


@router.post("/assignments")
def assign(project: Project, body: AssignBody, actor: Actor) -> dict[str, Any]:
    """Write what the operator confirmed."""
    store = _store()
    if len({row.issue_key for row in body.rows}) != len(body.rows):
        raise HTTPException(400, "An issue is listed twice.")
    client = _remote(_client, store, project)
    return {"results": assignment.assign(store, project, client, [row.model_dump() for row in body.rows], actor=actor)}


@router.get("/me")
def me(project: Project, actor: Actor, x_user_verified_email: VerifiedEmail = None) -> dict[str, Any]:
    """The caller's own velocity, or how to be linked to a person in Jira."""
    store = _store()
    person = team.person_of(store, project, actor, x_user_verified_email)
    enabled = store.velocity_enabled(project)
    if person is None:
        people = team.members(store, project)
        return {"person": None, "enabled": enabled, "velocity": None, "next": None, "claimed": next((row["person_id"] for row in people if row["claim_subject"] == actor), None),
                "people": [{"person_id": row["person_id"], "display": row["display"]} for row in people if not row["subject"]]}
    found = assignment.Situation(store, project, commits=lambda _project: None).velocities.of(person["jira_name"]) if enabled else None
    return {"person": {"person_id": person["person_id"], "display": person["display"]}, "enabled": enabled, "velocity": found, "next": next_task.open_for(store, project, person), "claimed": None, "people": []}


@router.post("/me/claim", status_code=204, response_model=None)
def claim(project: Project, body: ClaimBody, actor: Actor, x_user_label: UserLabel = "") -> None:
    from urllib.parse import unquote

    _guard(team.claim, _store(), project, body.person_id, subject=actor, label=unquote(x_user_label) or actor)
