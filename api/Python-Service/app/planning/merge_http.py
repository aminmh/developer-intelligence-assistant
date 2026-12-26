"""Endpoints of linked repositories, merges and next tasks (.archcore/planning/planning.spec.md clauses 23-29, F2, F5)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import threading
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field

from infra.public_https import RemoteError
from planning import gitlab, next_task, team
from planning.http import Actor, Project, _Body, _guard, _store
from planning.jira.http import _client, _remote
from planning.store import PlanningStore, now_iso
from planning.team_http import VerifiedEmail
from telemetry.http import authorize_internal

router = APIRouter(prefix="/planning/projects/{project_id}", tags=["Planning"], dependencies=[Depends(authorize_internal)])
event_router = APIRouter(prefix="/planning/merges", tags=["Planning"], dependencies=[Depends(authorize_internal)])
editor_router = APIRouter(prefix="/planning/next-tasks", tags=["Planning"], dependencies=[Depends(authorize_internal)])
logger = logging.getLogger(__name__)
MAX_REPOSITORIES, POLL_MINUTES = 20, 10
_handling = threading.Lock()  # one merge at a time: two at once could pick the same task before either holds it


class RepositoryBody(_Body):
    source_project_id: str | None = Field(None, max_length=128)
    url: str = Field("", max_length=500)
    token: str = Field("", max_length=4_000)


class EventBody(_Body):
    repository: str = Field(min_length=3, max_length=500)
    iid: int = Field(gt=0, lt=2_000_000_000)


class AuthorBody(_Body):
    """No person: the author is not on this team."""
    person_id: str | None = Field(None, max_length=64)


class AcceptBody(_Body):
    issue_key: str = Field(max_length=60)


class SkipBody(_Body):
    reason: str = Field("", max_length=500)


def _send():
    """None contacts GitLab; tests replace it."""
    return None


def repositories_view(store: PlanningStore, project: str) -> list[dict[str, Any]]:
    return [{key: row[key] for key in ("repository_id", "repository", "source_project_id", "last_checked_at", "last_error")} for row in store.rows("planning_repositories", project, "repository")]


# ---- linked repositories ---------------------------------------------------------------------------------------------

@router.post("/repositories", status_code=201)
def link_repository(project: Project, body: RepositoryBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    if len(store.rows("planning_repositories", project)) >= MAX_REPOSITORIES:
        raise HTTPException(409, f"A project can hold {MAX_REPOSITORIES} repositories. Remove one first.")
    _remote(gitlab.link, store, project, source_project_id=body.source_project_id, url=body.url, token=body.token, actor=actor, send=_send())
    return {"repositories": repositories_view(store, project)}


@router.delete("/repositories/{repository_id}", status_code=204, response_model=None)
def unlink_repository(project: Project, repository_id: str, actor: Actor) -> None:
    _guard(_store().delete, "planning_repositories", "repository_id", project, repository_id)


# ---- merges ----------------------------------------------------------------------------------------------------------

def handle(store: PlanningStore, repository: dict[str, Any], merge: dict[str, Any], client: gitlab.GitLabClient) -> str | None:
    """Suggest a next task for one merge request that GitLab says is merged."""
    if not gitlab.usable(merge, repository["since"]):
        return None
    project = repository["project_id"]
    if any(row["repository_id"] == repository["repository_id"] and row["iid"] == int(merge["iid"]) for row in store.rows("planning_merges", project)):
        return None
    from planning.jira.connection import read

    jira = read(store, project)
    found = gitlab.describe(merge, jira["project_keys"] if jira else [])
    person = gitlab.person_for(team.members(store, project), found, client.commit_emails(found["iid"]))
    with _handling:
        return next_task.record_merge(store, repository, found, person)


def _failed(store: PlanningStore, repository: dict[str, Any], exc: Exception) -> None:
    text = str(exc) if isinstance(exc, RemoteError) else "The merge requests could not be read."
    if not isinstance(exc, RemoteError):
        logger.warning("planning_merges_failed project=%s error_type=%s", repository["project_id"], type(exc).__name__)
    with store.connect() as db:
        db.execute("UPDATE planning_repositories SET last_error=? WHERE repository_id=?", (text, repository["repository_id"]))


def _read_event(store: PlanningStore, repository: dict[str, Any], iid: int) -> None:
    try:
        client = gitlab.client_for(store, repository, send=_send())
        handle(store, repository, client.merge_request(iid), client)
    except Exception as exc:  # noqa: BLE001 — the next round reads it again
        _failed(store, repository, exc)


@event_router.post("/events", status_code=202)
def merge_event(body: EventBody) -> dict[str, Any]:
    """The web server verified the webhook. The event names a merge request; what it says about it is not used (clause 27)."""
    store = _store()
    with store.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM planning_repositories WHERE repository=?", (body.repository.lower(),))]
    for row in rows:
        threading.Thread(target=_read_event, name=f"planning-merge-{row['repository_id']}", daemon=True, args=(store, row, body.iid)).start()
    return {"accepted": True, "plans": len(rows)}


def poll(store: PlanningStore, repository: dict[str, Any]) -> None:
    """Merges that no event reported: a missed delivery, or a repository without a webhook."""
    started = now_iso()
    try:
        client = gitlab.client_for(store, repository, send=_send())
        for merge in client.merged_since(datetime.fromisoformat(repository["last_checked_at"] or repository["since"]) - gitlab.OVERLAP):
            handle(store, repository, merge, client)
        with store.connect() as db:
            db.execute("UPDATE planning_repositories SET last_checked_at=?, last_error=NULL WHERE repository_id=?", (started, repository["repository_id"]))
        next_task.forget_old(store, repository["project_id"])
    except Exception as exc:  # noqa: BLE001 — shown on the page; the next round tries again
        _failed(store, repository, exc)


def poll_due() -> None:
    store = PlanningStore()
    late = (datetime.now(timezone.utc) - timedelta(minutes=POLL_MINUTES)).isoformat()
    with store.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM planning_repositories WHERE COALESCE(last_try_at, '')<?", (late,))]
        db.executemany("UPDATE planning_repositories SET last_try_at=? WHERE repository_id=?", [(now_iso(), row["repository_id"]) for row in rows])
    if rows:
        threading.Thread(target=lambda: [poll(store, row) for row in rows], name="planning-merges", daemon=True).start()


# ---- next tasks ------------------------------------------------------------------------------------------------------

@router.get("/next-tasks")
def list_next_tasks(project: Project) -> dict[str, Any]:
    """For operators: every open suggestion, and merges whose author matched nobody (F5)."""
    store = _store()
    names = {row["person_id"]: row["display"] for row in store.rows("planning_people", project)}
    return {"open": [next_task.shown(store, project, row) | {"person": names.get(row["person_id"], "")} for row in store.rows("planning_next_tasks", project, "created_at DESC") if row["state"] == "held"],
            "unmatched": [{key: row[key] for key in ("merge_id", "iid", "title", "url", "author", "author_username", "merged_at")}
                          for row in store.rows("planning_merges", project, "merged_at DESC") if row["state"] == "no_person"][:50],
            "people": [{"person_id": row["person_id"], "display": row["display"]} for row in team.members(store, project)]}


@router.put("/merges/{merge_id}/author")
def choose_author(project: Project, merge_id: str, body: AuthorBody, actor: Actor) -> dict[str, Any]:
    with _handling:
        _guard(next_task.set_author, _store(), project, merge_id, body.person_id, actor=actor)
    return list_next_tasks(project)


@router.put("/next-tasks/{next_id}")
def change_next_task(project: Project, next_id: str, body: AcceptBody, actor: Actor) -> dict[str, Any]:
    _guard(next_task.change, _store(), project, next_id, body.issue_key, actor=actor)
    return list_next_tasks(project)


@router.delete("/next-tasks/{next_id}", status_code=204, response_model=None)
def withdraw_next_task(project: Project, next_id: str, actor: Actor) -> None:
    _guard(next_task.withdraw, _store(), project, next_id, actor=actor)


def _caller(store: PlanningStore, project: str, actor: str, email: str | None) -> dict[str, Any]:
    person = team.person_of(store, project, actor, email)
    if person is None:
        raise HTTPException(404, "It was not found. Reload the page.")
    return person


@router.post("/me/tasks/{next_id}/accept")
def accept_next_task(project: Project, next_id: str, body: AcceptBody, actor: Actor, x_user_verified_email: VerifiedEmail = None) -> dict[str, Any]:
    store = _store()
    person = _caller(store, project, actor, x_user_verified_email)
    return {"note": _remote(next_task.accept, store, project, next_id, person["person_id"], body.issue_key, lambda: _client(store, project), actor=actor)}


@router.post("/me/tasks/{next_id}/skip", status_code=204, response_model=None)
def skip_next_task(project: Project, next_id: str, body: SkipBody, actor: Actor, x_user_verified_email: VerifiedEmail = None) -> None:
    store = _store()
    _guard(next_task.skip, store, project, next_id, _caller(store, project, actor, x_user_verified_email)["person_id"], body.reason, actor=actor)


@editor_router.get("/mine")
def my_next_tasks(x_user_id: str = Header(alias="X-User-Id", min_length=1, max_length=255)) -> dict[str, Any]:
    """The caller's open suggestions in every project, for the editor plugins. The web server drops projects they can't open."""
    store = _store()
    with store.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT n.* FROM planning_next_tasks n JOIN planning_people p USING (project_id, person_id) "
                                                "WHERE n.state='held' AND p.status='member' AND p.subject=? ORDER BY n.created_at DESC", (x_user_id,))]
    tasks = []
    for row in rows:
        found = next_task.shown(store, row["project_id"], row)
        first = found["options"][0]
        tasks.append({"project_id": row["project_id"], "next_id": row["next_id"], "issue_key": first["issue_key"], "title": first["title"], "reason": " ".join(first["reasons"]),
                      "merge": found["merge"]["title"] if found["merge"] else None, "created_at": row["created_at"]})
    return {"tasks": tasks}
