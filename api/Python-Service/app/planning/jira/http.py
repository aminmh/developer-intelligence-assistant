"""Endpoints of the Jira connection, its links and its sync (.archcore/planning/planning.spec.md clauses 5-6, 14-16, F2)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import threading
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from infra.public_https import RemoteError
from planning.http import Actor, Project, _Body, _guard, _store
from planning.jira import connection, links
from planning.jira.sync import sync
from planning.store import PlanningStore, new_id, now_iso
from runs.model import FAILED, PLANNING_JIRA_SYNC, SUCCEEDED
from telemetry.http import authorize_internal

router = APIRouter(prefix="/planning/projects/{project_id}/jira", tags=["Planning"], dependencies=[Depends(authorize_internal)])
logger = logging.getLogger(__name__)
MAX_LINKS = 30
SYNC_MINUTES = 10


class ConnectionBody(_Body):
    base_url: str = Field(min_length=1, max_length=500)
    username: str = Field("", max_length=200)
    token: str = Field("", max_length=4_000)
    project_keys: list[str] = Field(max_length=50)


class LinkBody(_Body):
    url: str = Field(min_length=1, max_length=4_000)


def _client(store: PlanningStore, project: str):
    """Tests replace it."""
    return connection.client_for(store, project)


def _remote(work, *args: Any, **kwargs: Any) -> Any:
    """Jira's trouble is reported as such; it is never the caller's sign-in that failed."""
    try:
        return _guard(work, *args, **kwargs)
    except RemoteError as exc:
        raise HTTPException(409 if exc.code == "jira_not_connected" else 422 if exc.code in ("host_blocked", "host_unresolved", "url_invalid") else 502,
                            str(exc)) from exc


def jira_view(store: PlanningStore, project: str) -> dict[str, Any] | None:
    from runs.store import default_store

    found = connection.read(store, project)
    if found is None:
        return None
    runs = default_store().list(project_id=project, analysis_type=PLANNING_JIRA_SYNC, limit=1)
    issues = store.rows("planning_jira_issues", project)
    return found | {"syncing": bool(runs) and runs[0]["status"] in ("queued", "running"), "issues": len(issues), "links": [
        {key: row[key] for key in ("link_id", "kind", "label", "url", "error", "created_by")} | {
            "issues": sum(1 for issue in issues if row["link_id"] in issue["link_ids_json"])} for row in store.rows("planning_jira_links", project)]}


@router.put("")
def save_connection(project: Project, body: ConnectionBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    _remote(connection.save, store, project, base_url=body.base_url, username=body.username, token=body.token, keys=body.project_keys, actor=actor)
    return {"jira": jira_view(store, project)}


@router.delete("", status_code=204, response_model=None)
def delete_connection(project: Project, actor: Actor) -> None:
    _guard(connection.delete, _store(), project, missing="No Jira is connected to this project.")


@router.post("/check")
def check_connection(project: Project, actor: Actor) -> dict[str, Any]:
    """Try every read the sync needs. Nothing changes in Jira."""
    return {"steps": _remote(connection.check, _store(), project)}


@router.post("/links", status_code=201)
def add_link(project: Project, body: LinkBody, actor: Actor) -> dict[str, Any]:
    store = _store()
    current = connection.read(store, project)
    if current is None:
        raise HTTPException(409, "Connect Jira first. A project admin can do that.")
    if len(store.rows("planning_jira_links", project)) >= MAX_LINKS:
        raise HTTPException(409, f"A project can hold {MAX_LINKS} Jira links. Remove one first.")
    kind, ref = _guard(links.parse, body.url, current["base_url"])
    if any(row["kind"] == kind and row["ref"] == ref for row in store.rows("planning_jira_links", project)):
        raise HTTPException(409, "This link is on the list already.")
    try:
        found = _remote(lambda: links.resolve(_client(store, project), kind, ref, current["fields"]["epic"]))
    except (KeyError, TypeError) as exc:
        raise HTTPException(502, "Jira returned an answer DIA doesn't understand.") from exc
    store.insert("planning_jira_links", {"link_id": new_id("pjl"), "project_id": project, "kind": kind, "ref": ref, "label": found["label"][:200], "jql": found["jql"],
                                         "board_id": found.get("board_id"), "url": body.url, "created_by": actor, "created_at": now_iso()})
    start_sync(store, project)
    return {"jira": jira_view(store, project)}


@router.delete("/links/{link_id}", status_code=204, response_model=None)
def delete_link(project: Project, link_id: str, actor: Actor) -> None:
    store = _store()
    _guard(store.delete, "planning_jira_links", "link_id", project, link_id)
    start_sync(store, project)


@router.post("/sync", status_code=202)
def sync_now(project: Project, actor: Actor) -> dict[str, Any]:
    store = _store()
    if connection.read(store, project) is None:
        raise HTTPException(409, "Connect Jira first. A project admin can do that.")
    return {"started": start_sync(store, project)}


def start_sync(store: PlanningStore, project: str, *, full: bool = True) -> bool:
    """Read Jira in the background; False when it is being read already."""
    from runs.store import RunBusy, default_store

    run_id = f"pjs_{uuid4().hex}"
    try:
        default_store().claim(run_id, PLANNING_JIRA_SYNC, project, limits=[(f"{PLANNING_JIRA_SYNC}:{project}", 1)], trigger="manual" if full else "scheduled")
    except RunBusy:
        return False
    threading.Thread(target=_sync, name=run_id, daemon=True, args=(run_id, store, project, full)).start()
    return True


def _sync(run_id: str, store: PlanningStore, project: str, full: bool) -> None:
    from runs.store import default_store

    runs = default_store()
    try:
        sync(store, project, _client(store, project), full=full)
        runs.finish(run_id, SUCCEEDED)
    except RemoteError as exc:
        store.update("planning_jira", "project_id", project, project, {"last_error": str(exc)})
        runs.finish(run_id, FAILED, error=str(exc), error_code=exc.code)
    except Exception as exc:  # noqa: BLE001 — the run must not stay open; the error may quote an issue
        logger.warning("planning_jira_sync_failed project=%s error_type=%s", project, type(exc).__name__)
        store.update("planning_jira", "project_id", project, project, {"last_error": "Jira could not be read. DIA tries again in 10 minutes."})
        runs.finish(run_id, FAILED, error="Jira could not be read.", error_code=type(exc).__name__)


def sync_due() -> None:
    """Every connected project last tried more than ten minutes ago; each runs in its own thread."""
    store = PlanningStore()
    with store.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT project_id, last_try_at FROM planning_jira WHERE NOT paused")]
    late = (datetime.now(timezone.utc) - timedelta(minutes=SYNC_MINUTES)).isoformat()
    for row in rows:
        if (row["last_try_at"] or "") < late:
            start_sync(store, row["project_id"], full=False)
