"""HTTP routes for project handoff (@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, Surface).

Internal routes: the web server authorizes the project and the caller's role before proxying here, and sends
the internal secret and the user's subject. Membership routes accept only the web server's own system user.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from handoff import assignments
from handoff.store import HandoffStore

router = APIRouter(prefix="/handoff", tags=["Project Handoff"])
SYSTEM_USER = "system:handoff"
MAX_BODY_BYTES = 2_000_000


def _store() -> HandoffStore:
    try:
        return HandoffStore()
    except (sqlite3.Error, OSError) as exc:  # handoff F8
        raise HTTPException(503, "The handoff store cannot be read.") from exc


def _authorize(request: Request) -> str:
    from code_quality.http import _authorize as authorize_internal

    return authorize_internal(request)


def _system(request: Request) -> None:
    if _authorize(request) != SYSTEM_USER:
        raise HTTPException(403, "Only the web server reports membership changes.")


def _project(project_id: str) -> None:
    from code_quality.http import _performance_project

    _performance_project(project_id)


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


def _guard(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except assignments.AssignmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except sqlite3.Error as exc:
        raise HTTPException(503, "The handoff store cannot be read.") from exc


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
