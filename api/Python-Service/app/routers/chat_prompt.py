"""The chat system prompt: read it, change it (global administrators), restore the default."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException

from infra.settings import settings
from rag import system_prompt

router = APIRouter(prefix="/chat/system-prompt", tags=["Chat"])


def _authorize(secret: str | None) -> None:
    if secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")


@router.get("", summary="Get the chat system prompt (instructions, default and fixed guardrails)")
def get_system_prompt(x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None):
    _authorize(x_internal_secret)
    return system_prompt.config()


@router.put("", summary="Set the chat instructions; empty text restores the default")
def put_system_prompt(
    body: dict,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_global_admin: Annotated[str | None, Header(alias="X-Global-Admin")] = None,
):
    """The web server sets ``X-Global-Admin: true`` only after its own global-admin check."""
    _authorize(x_internal_secret)
    if x_global_admin != "true":
        raise HTTPException(status_code=403, detail="Only a global administrator can change the chat instructions.")
    if not isinstance(body, dict) or set(body) != {"instructions"}:
        raise HTTPException(status_code=422, detail="Send only instructions.")
    try:
        return system_prompt.set_instructions(body["instructions"])
    except system_prompt.SystemPromptError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
