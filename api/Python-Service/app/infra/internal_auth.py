"""Checks for the routes only the web server may call: the shared secret, the signed-in user and the project id."""
from __future__ import annotations

import hmac
import os

from fastapi import HTTPException, Request


def authorize_user(request: Request) -> str:
    expected = os.environ.get("RAG_CALLBACK_SECRET", "")
    supplied = request.headers.get("x-internal-secret", "")
    if (not expected or len(expected) < 32
            or not hmac.compare_digest(supplied.encode(), expected.encode())):
        raise HTTPException(401, "Internal service credentials required")
    user_id = request.headers.get("x-user-id", "")
    if not user_id or len(user_id) > 512:
        raise HTTPException(401, "Authenticated user identity required")
    return user_id


def require_project_id(project_id: str) -> None:
    from telemetry.snapshot import validate_project_id

    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
