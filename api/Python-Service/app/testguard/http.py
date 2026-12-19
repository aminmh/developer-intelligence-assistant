"""HTTP route for the weakened-test check (@.archcore/agent-test-checks/agent-written-test-checks.spec.md, Surface).

The web server authorizes the project before proxying here; the route also requires the internal secret and user
identity, like the regression routes it sits next to. It reads findings only: nothing here accepts or dismisses one.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from regression.http import _authorize, _store
from regression.store import CheckNotFound

router = APIRouter(tags=["Test Changes"])


@router.get("/projects/{project_id}/regression-checks/{check_id}/test-changes",
            summary="Weakened tests in one regression check's pair of revisions")
async def test_changes(project_id: str, check_id: str, request: Request) -> Any:
    from testguard.service import section_for_check

    _authorize(request, project_id)

    def read() -> dict[str, Any]:
        try:
            return section_for_check(_store(), project_id, check_id)
        except CheckNotFound as exc:
            raise HTTPException(404, str(exc)) from exc

    return await run_in_threadpool(read)
