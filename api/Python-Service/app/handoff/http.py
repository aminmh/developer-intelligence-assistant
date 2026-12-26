"""HTTP routes for project handoff (@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, Surface).

Internal routes: the web server authorizes the project and the caller's role before proxying here, and sends
the internal secret and the user's subject. Membership routes accept only the web server's own system user.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from handoff import assignments, holds, notes, transfers
from handoff import activity
from handoff.items import Stores
from handoff.store import HandoffStore
from modules.registry import ModuleOff

router = APIRouter(prefix="/handoff", tags=["Project Handoff"])
SYSTEM_USER = "system:handoff"
MAX_BODY_BYTES = 2_000_000


def _store() -> HandoffStore:
    try:
        return HandoffStore()
    except (sqlite3.Error, OSError) as exc:  # handoff F8
        raise HTTPException(503, "The handoff store cannot be read.") from exc


def _authorize(request: Request) -> str:
    from infra.internal_auth import authorize_user as authorize_internal

    return authorize_internal(request)


def _system(request: Request) -> None:
    if _authorize(request) != SYSTEM_USER:
        raise HTTPException(403, "Only the web server reports membership changes.")


def _project(project_id: str) -> None:
    from infra.internal_auth import require_project_id

    require_project_id(project_id)


async def _json(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, "The request is too large.")
    try:
        body = json.loads(raw or b"{}")
    except ValueError as exc:
        raise HTTPException(422, "The request must be JSON.") from exc
    if not isinstance(body, dict):
        raise HTTPException(422, "The request must be a JSON object.")
    return body


def _admin(request: Request) -> bool:
    """The web server sends the caller's project role; global administrators count as project admins."""
    return request.headers.get("x-project-role", "") == "admin"


def _stores() -> Stores:
    return Stores()


def _guard(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except (assignments.AssignmentError, notes.NoteError, transfers.TransferError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (notes.NoteForbidden, transfers.TransferForbidden) as exc:
        raise HTTPException(403, str(exc)) from exc
    except (notes.NoteNotFound, KeyError) as exc:
        raise HTTPException(404, "Not found.") from exc
    except ModuleOff as exc:
        raise HTTPException(503, f"Open items cannot be read. {exc}") from exc
    except sqlite3.Error as exc:
        raise HTTPException(503, "The handoff store cannot be read.") from exc


def _on_close(store: HandoffStore, assignment: dict[str, Any]) -> None:
    """Clauses 19 and 29: a closed assignment holds its end revision and gets a pending draft if none was written."""
    holds.hold(store, assignment["project_id"], assignment["end_revision_id"], "assignment_end",
               assignment["assignment_id"], assignment["subject"])
    notes.pending_draft_on_close(store, assignment, stores=_stores())


assignments.on_close(_on_close)
activity.register()  # agent activity in briefs and drafts (work-log spec 25-27)


@router.post("/memberships/events", summary="Apply one membership change from the web server")
async def membership_event(request: Request) -> dict[str, Any]:
    _system(request)
    body = await _json(request)
    return _guard(assignments.apply_membership, _store(), body.get("project_id"), body.get("subject"), body.get("role"))


@router.post("/memberships/reconcile", summary="Reconcile open assignments with the full membership list")
async def membership_reconcile(request: Request) -> dict[str, Any]:
    _system(request)
    body = await _json(request)
    memberships = body.get("memberships")
    if not isinstance(memberships, list):
        raise HTTPException(422, "memberships must be a list.")
    return _guard(assignments.reconcile, _store(), memberships)


@router.post("/identities/oidc", summary="Record the e-mail a member signed in with")
async def oidc_identity(request: Request) -> dict[str, Any]:
    _system(request)
    body = await _json(request)
    _guard(assignments.record_oidc_email, _store(), body.get("subject"), body.get("email"))
    return {"success": True}


@router.get("/projects/{project_id}/assignments", summary="List a project's assignments")
def list_assignments(project_id: str, request: Request) -> dict[str, Any]:
    _authorize(request)
    _project(project_id)
    return {"assignments": _guard(assignments.list_assignments, _store(), project_id)}


@router.get("/identities", summary="The caller's own commit addresses")
def get_identities(request: Request) -> dict[str, Any]:
    user = _authorize(request)
    return {"identities": _guard(assignments.identities, _store(), user)}


@router.put("/identities", summary="Add a commit address to the caller's own identities")
async def put_identity(request: Request) -> dict[str, Any]:
    user = _authorize(request)
    body = await _json(request)
    return {"identities": _guard(assignments.add_identity, _store(), user, body.get("email"))}


@router.delete("/identities", summary="Remove a commit address from the caller's own identities")
def delete_identity(request: Request, email: str = "") -> dict[str, Any]:
    user = _authorize(request)
    return {"identities": _guard(assignments.remove_identity, _store(), user, email)}


# --- notes (clauses 10-21) -------------------------------------------------------------------------------------


def _user_project(request: Request, project_id: str) -> str:
    user = _authorize(request)
    _project(project_id)
    return user


@router.get("/projects/{project_id}/notes", summary="List handoff notes: published, and drafts to their author and admins")
def list_notes(project_id: str, request: Request, since: str | None = None, limit: int = 100) -> dict[str, Any]:
    user = _user_project(request, project_id)
    return {"notes": _guard(notes.list_notes, _store(), project_id, user, admin=_admin(request), since=since, limit=limit)}


@router.post("/projects/{project_id}/notes", summary="Start a handoff: the caller's draft, created with references if missing")
def start_note(project_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    return _guard(notes.start_draft, _store(), project_id, user, stores=_stores())


@router.post("/projects/{project_id}/notes/agent-draft", summary="Save a draft written by the caller's coding agent")
async def agent_draft(project_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    body = await _json(request)
    return _guard(notes.save_agent_draft, _store(), project_id, user, body.get("sections"), body.get("refs"),
                  body.get("successor"), stores=_stores())


@router.get("/projects/{project_id}/notes/{note_id}", summary="Read one note with its version list")
def get_note(project_id: str, note_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    return _guard(notes.get_note, _store(), project_id, note_id, user, admin=_admin(request))


@router.patch("/projects/{project_id}/notes/{note_id}", summary="Edit a draft; the previous text is kept as a version")
async def edit_note(project_id: str, note_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    body = await _json(request)
    change = {key: body[key] for key in ("sections", "refs", "successor_sub") if key in body}
    return _guard(notes.edit_draft, _store(), project_id, note_id, user, change, admin=_admin(request),
                  drafted_by="person" if "sections" in change else None)


@router.post("/projects/{project_id}/notes/{note_id}/draft", summary="Draft the sections with DIA's model, or say why not")
def draft_note(project_id: str, note_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    return _guard(notes.draft_sections, _store(), project_id, note_id, user, admin=_admin(request))


@router.post("/projects/{project_id}/notes/{note_id}/publish", summary="Publish a note and record its baseline")
def publish_note(project_id: str, note_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    return _guard(notes.publish, _store(), project_id, note_id, user, admin=_admin(request))


@router.post("/projects/{project_id}/notes/{note_id}/withdraw", summary="Withdraw a note and release its hold")
def withdraw_note(project_id: str, note_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    return _guard(notes.withdraw, _store(), project_id, note_id, user, admin=_admin(request))


# --- transfers (clauses 22-28) ---------------------------------------------------------------------------------


@router.get("/projects/{project_id}/transfers/candidates", summary="A member's open items that can be transferred")
def transfer_candidates(project_id: str, request: Request, source: str = "") -> dict[str, Any]:
    user = _user_project(request, project_id)
    source = source or user
    if source != user and not _admin(request):
        raise HTTPException(403, "Only project admins list another member's items.")
    return {"items": _guard(transfers.candidates, _stores(), project_id, source)}


@router.post("/projects/{project_id}/transfers", summary="Move open items to a successor")
async def apply_transfer(project_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    body = await _json(request)
    return _guard(transfers.apply, _store(), _stores(), project_id, user, admin=_admin(request),
                  source_sub=body.get("source_sub") or user, target_sub=body.get("target_sub"), items=body.get("items"),
                  note_id=body.get("note_id"))


@router.post("/projects/{project_id}/transfers/{batch_id}/undo", summary="Undo a transfer where the owner is unchanged")
def undo_transfer(project_id: str, batch_id: str, request: Request) -> dict[str, Any]:
    user = _user_project(request, project_id)
    return _guard(transfers.undo, _store(), _stores(), project_id, batch_id, user, admin=_admin(request))


@router.get("/projects/{project_id}/unassigned", summary="Open items whose owner left the project (admins)")
def unassigned(project_id: str, request: Request) -> dict[str, Any]:
    _user_project(request, project_id)
    if not _admin(request):
        raise HTTPException(403, "Project admin access is required.")
    return {"items": _guard(transfers.unassigned, _store(), _stores(), project_id)}


@router.get("/projects/{project_id}/holds", summary="Active baseline holds of the project (admins)")
def list_holds(project_id: str, request: Request) -> dict[str, Any]:
    _user_project(request, project_id)
    if not _admin(request):
        raise HTTPException(403, "Project admin access is required.")
    return {"holds": _guard(holds.active_holds, _store(), project_id)}


# --- brief and project context (clauses 35-48) ----------------------------------------------------------------


@router.get("/projects/{project_id}/brief", summary="The caller's own re-entry brief")
def get_brief(project_id: str, request: Request, prose: bool = False) -> dict[str, Any]:
    from handoff.brief import compose

    user = _user_project(request, project_id)
    return _guard(compose, _store(), project_id, user, prose=prose)


@router.get("/projects/{project_id}/context", summary="Project context assembled from DIA's stores")
def get_context(project_id: str, request: Request) -> dict[str, Any]:
    from handoff.context import project_context

    _user_project(request, project_id)
    return project_context(project_id)


# --- agent work log (work-log spec 2-12) -------------------------------------------------------------------------


def _work_log_guard(call, *args, **kwargs):
    from handoff import work_log

    try:
        return call(*args, **kwargs)
    except work_log.WorkLogError as exc:  # the field is named, never the matched text (clause 4)
        raise HTTPException(422, {"message": str(exc), "field": exc.field, "reason": exc.reason}) from exc
    except work_log.WorkLogForbidden as exc:
        raise HTTPException(403, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "Not found.") from exc
    except sqlite3.Error as exc:  # F3: nothing was saved
        raise HTTPException(503, "The work log cannot be reached; nothing was saved.") from exc


@router.post("/projects/{project_id}/work-log", summary="Record a work-log entry for the caller")
async def record_work_log(project_id: str, request: Request) -> dict[str, Any]:
    from handoff import work_log

    user = _user_project(request, project_id)
    body = await request.json()
    return _work_log_guard(work_log.record, _store(), project_id, user, body)


@router.get("/projects/{project_id}/work-log", summary="Work-log entries of the project, newest first")
def list_work_log(project_id: str, request: Request, author: str | None = None, since: str | None = None,
                  limit: int = 50) -> dict[str, Any]:
    from handoff import work_log

    _user_project(request, project_id)
    listed = _work_log_guard(work_log.entries, _store(), project_id, author=author, since=since, limit=limit)
    return {"entries": activity.with_verdicts(project_id, listed)}


@router.patch("/projects/{project_id}/work-log/{entry_id}", summary="Edit the caller's own entry")
async def edit_work_log(project_id: str, entry_id: str, request: Request) -> dict[str, Any]:
    from handoff import work_log

    user = _user_project(request, project_id)
    body = await request.json()
    return _work_log_guard(work_log.edit, _store(), project_id, entry_id, user, body)


@router.delete("/projects/{project_id}/work-log/{entry_id}", summary="Erase an entry, keeping a tombstone")
def delete_work_log(project_id: str, entry_id: str, request: Request) -> dict[str, Any]:
    from handoff import work_log

    user = _user_project(request, project_id)
    return _work_log_guard(work_log.delete, _store(), project_id, entry_id, user, admin=_admin(request))
