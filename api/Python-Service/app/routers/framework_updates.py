"""Framework release check: its report, its schedule, and "Update now" (global administrators).

Decision: framework-plugins-declare-verified-version-ranges (decision 6). The web server sets
``X-Global-Admin: true`` only after its own global-admin check.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException

from framework_updates import service
from infra.settings import settings

router = APIRouter(prefix="/framework-updates", tags=["Framework support"])


def _authorize(secret: str | None, global_admin: str | None = None, *, admin: bool = False) -> None:
    if secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    if admin and global_admin != "true":
        raise HTTPException(status_code=403, detail="Only a global administrator can change the framework release check.")


@router.get("", summary="Framework release check: schedule, whether it runs, and the latest report")
def get_status(x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None):
    _authorize(x_internal_secret)
    return service.status()


@router.put("/settings", summary="Set how often the framework release check runs (off, daily, weekly, monthly)")
def put_settings(
    body: dict,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_global_admin: Annotated[str | None, Header(alias="X-Global-Admin")] = None,
):
    _authorize(x_internal_secret, x_global_admin, admin=True)
    if not isinstance(body, dict) or set(body) != {"frequency"}:
        raise HTTPException(status_code=422, detail="Send only frequency.")
    try:
        service.set_frequency(body["frequency"])
    except service.FrameworkCheckError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return service.status()


@router.post("/check", status_code=202, summary="Check for framework releases now (\"Update now\")")
def post_check(
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_global_admin: Annotated[str | None, Header(alias="X-Global-Admin")] = None,
):
    _authorize(x_internal_secret, x_global_admin, admin=True)
    try:
        service.start("manual")
    except service.FrameworkCheckBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return service.status()
