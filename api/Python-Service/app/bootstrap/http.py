"""HTTP routes for the legacy test bootstrapper (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md, Surface).

The web server authorizes the project before proxying here; these routes also require the internal secret and
user identity, like the regression routes they sit next to.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from bootstrap.service import BootstrapError
from regression.http import _authorize, _body, _store
from regression.store import CheckNotFound

router = APIRouter(tags=["Test Bootstrapper"])
MAX_UPLOAD_BYTES = 11 * 1024 * 1024   # a 10 MB report plus its JSON wrapping


def _call(action: Any) -> Any:
    from regression.service import RegressionUnavailable

    try:
        return action()
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except BootstrapError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RegressionUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/projects/{project_id}/test-priorities", summary="Where to test first on one revision")
async def test_priorities(project_id: str, request: Request, revision_id: str) -> Any:
    from bootstrap.service import priorities

    _authorize(request, project_id)
    if not revision_id or len(revision_id) > 128:
        raise HTTPException(422, "revision_id is required.")
    return await run_in_threadpool(_call, lambda: priorities(project_id, revision_id))


@router.post("/projects/{project_id}/regression-checks/{check_id}/reports", status_code=201,
             summary="Upload a test, coverage or mutation report from the developer's own run")
async def upload_report(project_id: str, check_id: str, request: Request) -> Any:
    from bootstrap.service import upload_report as upload

    user_id = _authorize(request, project_id)
    body = await _body(request, MAX_UPLOAD_BYTES)
    return await run_in_threadpool(_call, lambda: upload(_store(), project_id, check_id, body, user_id))


@router.get("/projects/{project_id}/regression-checks/{check_id}/reports", summary="Reports uploaded for a check")
async def list_reports(project_id: str, check_id: str, request: Request) -> Any:
    from bootstrap.service import list_reports as listed

    _authorize(request, project_id)
    return await run_in_threadpool(_call, lambda: {"reports": listed(_store(), project_id, check_id)})


@router.delete("/projects/{project_id}/regression-checks/{check_id}/reports/{report_id}", status_code=204,
               response_class=Response, summary="Delete an uploaded report")
async def delete_report(project_id: str, check_id: str, report_id: str, request: Request) -> Response:
    _authorize(request, project_id)
    await run_in_threadpool(_call, lambda: _store().delete_report(project_id, check_id, report_id))
    return Response(status_code=204)


@router.get("/projects/{project_id}/regression-checks/{check_id}/verification",
            summary="Generated-test verdicts, change coverage and tests to run, from uploaded reports")
async def verification(project_id: str, check_id: str, request: Request) -> Any:
    from bootstrap.service import verification as verify

    _authorize(request, project_id)
    return await run_in_threadpool(_call, lambda: verify(_store(), project_id, check_id))
