"""HTTP routes for regression checks (@.archcore/regression/regression-check.spec.md, Surface).

The web server authorizes the project before proxying here; these routes also require the
internal secret and user identity, like the other Code Quality routes.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from regression.model import verdict_counts
from regression.service import RegressionBusy, RegressionRequestError, RegressionUnavailable, start_static
from regression.store import CheckNotFound, RegressionStore

router = APIRouter(tags=["Regression Check"])
_cleaned = False


def _store() -> RegressionStore:
    global _cleaned
    store = RegressionStore()
    if not _cleaned:  # once per process; interrupted checks are failed at API startup by the run store
        _recordings().purge()
        _cleaned = True
    return store


def _authorize(request: Request, project_id: str) -> str:
    from infra.internal_auth import authorize_user as authorize_internal
    from infra.internal_auth import require_project_id

    user_id = authorize_internal(request)
    require_project_id(project_id)
    return user_id


def _summary(check: dict[str, Any]) -> dict[str, Any]:
    report = check["report"]
    return {key: check[key] for key in ("check_id", "project_id", "base_revision_id", "candidate_revision_id",
                                        "created_at", "updated_at", "state", "error")} | {
        "tier": report.get("tier"), "counts": verdict_counts(report), "uncovered": len(report.get("uncovered", []))}


@router.post("/projects/{project_id}/regression-checks", status_code=202,
             summary="Start a static regression check between a base and a candidate revision")
async def create_regression_check(project_id: str, request: Request) -> dict[str, Any]:
    user_id = _authorize(request, project_id)
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(422, "The request must be JSON.") from exc
    if not isinstance(body, dict):
        raise HTTPException(422, "The request must be a JSON object.")
    try:
        check = await run_in_threadpool(start_static, project_id, body.get("base_revision_id"),
                                        body.get("candidate_revision_id"), created_by=user_id, store=_store())
    except RegressionRequestError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RegressionUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except RegressionBusy as exc:
        raise HTTPException(409, {"detail": str(exc), "active_check_id": exc.check_id}) from exc
    return _summary(check)


@router.get("/projects/{project_id}/regression-checks", summary="List regression checks of a project")
def list_regression_checks(project_id: str, request: Request) -> dict[str, Any]:
    _authorize(request, project_id)
    return {"checks": [_summary(check) for check in _store().list(project_id)]}


@router.get("/projects/{project_id}/regression-checks/{check_id}",
            summary="Read one regression check: its summary and report without row arrays")
def get_regression_check(project_id: str, check_id: str, request: Request) -> dict[str, Any]:
    """Triage clause 7: rows come from ``/rows`` a page at a time; the stored report stays complete."""
    from regression.summary import build_summary, check_head

    _authorize(request, project_id)
    try:
        check = _store().get(project_id, check_id)
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    report = check["report"]
    return {**_summary(check), "report": check_head(report), "summary": build_summary(report)}


@router.get("/projects/{project_id}/regression-checks/{check_id}/rows",
            summary="Read one page of a regression report section, filtered")
def get_regression_rows(project_id: str, check_id: str, request: Request, section: str, verdict: str | None = None,
                        role: str | None = None, coverage: str | None = None, q: str | None = None,
                        sort: str = "severity", offset: int = 0, limit: int = 50) -> dict[str, Any]:
    """Triage clause 12 and failure clause 2: at most 100 rows per page, with the filtered total."""
    from regression.summary import RowsRequestError, rows

    _authorize(request, project_id)
    try:
        check = _store().get(project_id, check_id)
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    try:
        return rows(check["report"], section, verdict=verdict, role=role, coverage=coverage, q=q, sort=sort,
                    offset=offset, limit=limit)
    except RowsRequestError as exc:
        raise HTTPException(422, str(exc)) from exc


# --- agent verifications (@.archcore/regression/agent-change-verification.spec.md) -------------------

@router.post("/projects/{project_id}/verifications", status_code=202,
             summary="Verify a candidate revision (commit or working tree) against its base and declared intent")
async def create_verification(project_id: str, request: Request) -> dict[str, Any]:
    from regression import verification

    user_id = _authorize(request, project_id)
    body = await _body(request, 64 * 1024)
    store = _store()
    try:
        return await run_in_threadpool(lambda: verification.create(
            project_id, body.get("candidate_revision_id"), base_revision_id=body.get("base_revision_id"),
            intent=body.get("intent"), created_by=user_id, store=store, start=start_static))
    except RegressionRequestError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RegressionUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except RegressionBusy as exc:
        raise HTTPException(409, {"detail": str(exc), "active_check_id": exc.check_id}) from exc


@router.get("/projects/{project_id}/verifications/{verification_id}", summary="Read one verification and its verdict")
def get_verification(project_id: str, verification_id: str, request: Request) -> dict[str, Any]:
    from regression import verification

    _authorize(request, project_id)
    try:
        return verification.read(project_id, verification_id, store=_store())
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/projects/{project_id}/verifications/{verification_id}/test-results",
             summary="Upload JUnit XML results for a verification")
async def upload_test_results(project_id: str, verification_id: str, request: Request) -> dict[str, Any]:
    from regression import verification
    from regression.junit import MAX_BYTES

    user_id = _authorize(request, project_id)
    body = await _body(request, MAX_BYTES + 64 * 1024)
    try:
        return await run_in_threadpool(lambda: verification.add_test_results(
            project_id, verification_id, body.get("junit_xml"), uploaded_by=user_id, store=_store()))
    except RegressionRequestError as exc:
        raise HTTPException(422, str(exc)) from exc
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/projects/{project_id}/impact-predictions", status_code=201,
             summary="Predict the impact of a planned change to symbols or paths")
async def create_impact_prediction(project_id: str, request: Request) -> dict[str, Any]:
    from regression import verification

    user_id = _authorize(request, project_id)
    body = await _body(request, 64 * 1024)
    try:
        return await run_in_threadpool(lambda: verification.create_prediction(
            project_id, body.get("revision"), symbols=body.get("symbols"), paths=body.get("paths"),
            created_by=user_id, store=_store()))
    except RegressionRequestError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RegressionUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/projects/{project_id}/boundary-rules", summary="Read the project's module boundary rules")
def get_boundary_rules(project_id: str, request: Request) -> dict[str, Any]:
    _authorize(request, project_id)
    return _store().boundary_rules(project_id)


@router.put("/projects/{project_id}/boundary-rules", summary="Replace the project's module boundary rules")
async def put_boundary_rules(project_id: str, request: Request) -> dict[str, Any]:
    from regression.boundaries import BoundaryRuleError

    user_id = _authorize(request, project_id)
    body = await _body(request, 256 * 1024)
    try:
        return _store().put_boundary_rules(project_id, body.get("rules"), user_id)
    except BoundaryRuleError as exc:
        raise HTTPException(422, str(exc)) from exc


# --- upgrade baselines (@.archcore/regression/upgrade-baseline.spec.md) -----------------------------

@router.post("/projects/{project_id}/baselines", status_code=201,
             summary="Rank a revision's routes for an upgrade and save them as its baseline")
async def create_baseline(project_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    user_id = _authorize(request, project_id)
    body = await _body(request, 64 * 1024)
    try:
        return await run_in_threadpool(lambda: baselines.create(
            project_id, body.get("revision"), packages=body.get("packages"), created_by=user_id, store=_store()))
    except RegressionRequestError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RegressionUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/projects/{project_id}/baselines", summary="List the project's upgrade baselines, newest first")
def list_baselines(project_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    _authorize(request, project_id)
    return {"baselines": baselines.summaries(project_id, store=_store())}


@router.get("/projects/{project_id}/baselines/{baseline_id}", summary="Read one upgrade baseline")
def get_baseline(project_id: str, baseline_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    _authorize(request, project_id)
    try:
        return baselines.read(project_id, baseline_id, store=_store())
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@router.put("/projects/{project_id}/baselines/{baseline_id}/selection", summary="Choose the baseline's routes")
async def put_baseline_selection(project_id: str, baseline_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    _authorize(request, project_id)
    body = await _body(request, 256 * 1024)
    try:
        return baselines.select(project_id, baseline_id, body.get("selection"), store=_store())
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except RegressionRequestError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/projects/{project_id}/baselines/{baseline_id}/probes/generate",
             summary="Propose probes for the baseline's selected routes")
async def generate_baseline_probes(project_id: str, baseline_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    _authorize(request, project_id)
    store = _store()
    return await run_in_threadpool(_replay_call, lambda: baselines.propose_probes(project_id, baseline_id, store=store))


@router.put("/projects/{project_id}/baselines/{baseline_id}/probes", summary="Save the baseline's reviewed probes")
async def put_baseline_probes(project_id: str, baseline_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    _authorize(request, project_id)
    body = await _body(request)
    store = _store()
    return {"probes": _replay_call(lambda: baselines.save_probes(project_id, baseline_id, body.get("probes"), store=store))}


@router.put("/projects/{project_id}/baselines/{baseline_id}/replay-settings",
            summary="Save the baseline target, the disposable flag, reset path and ignore rules")
async def put_baseline_settings(project_id: str, baseline_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    _authorize(request, project_id)
    body = await _body(request)
    store = _store()
    return {"settings": _replay_call(lambda: baselines.save_settings(project_id, baseline_id, body, store=store))}


@router.post("/projects/{project_id}/baselines/{baseline_id}/runs", status_code=202,
             summary="Record the baseline on the running base version, in the background")
async def record_baseline(project_id: str, baseline_id: str, request: Request) -> dict[str, Any]:
    from regression import baselines

    user_id = _authorize(request, project_id)
    body = await _body(request)
    store = _store()
    return await run_in_threadpool(_replay_call, lambda: baselines.record(user_id, project_id, baseline_id, body,
                                                                         store=store, recordings=_recordings()))


@router.get("/projects/{project_id}/baselines/{baseline_id}/runs/{run_id}", summary="Read one baseline recording run")
def get_baseline_run(project_id: str, baseline_id: str, run_id: str, request: Request) -> dict[str, Any]:
    _authorize(request, project_id)
    run = _replay_call(lambda: _store().get_run(project_id, run_id))
    if run["check_id"] != baseline_id:
        raise HTTPException(404, "The run was not found for this baseline.")
    return run


@router.post("/projects/{project_id}/baselines/{baseline_id}/tests",
             summary="Characterization tests and a request file from the baseline's recording")
async def build_baseline_tests(project_id: str, baseline_id: str, request: Request) -> Any:
    from regression import baselines
    from regression.characterize import bundle_zip

    _authorize(request, project_id)
    store = _store()
    bundle = await run_in_threadpool(_replay_call, lambda: baselines.test_bundle(project_id, baseline_id, store=store,
                                                                                recordings=_recordings()))
    if request.query_params.get("format") == "zip":
        return Response(bundle_zip(bundle), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="baseline-tests-{baseline_id}.zip"'})
    return bundle


@router.delete("/projects/{project_id}/regression-checks/{check_id}", status_code=204, response_class=Response,
               summary="Delete one regression check")
def delete_regression_check(project_id: str, check_id: str, request: Request) -> Response:
    _authorize(request, project_id)
    try:
        _store().delete(project_id, check_id)
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    _recordings().delete_check(project_id, check_id)
    return Response(status_code=204)


# --- replay (spec clauses 10-18) -----------------------------------------------------------------------

def _recordings() -> Any:
    from regression.recordings import Recordings

    return Recordings()


def _replay_call(action: Any) -> Any:
    from regression.replay_service import ProbeError, ReplayError

    try:
        return action()
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except ProbeError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ReplayError as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


async def _body(request: Request, limit: int = 1024 * 1024) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(413, "The request is too large.")
    try:
        import json

        body = json.loads(raw or b"{}")
    except ValueError as exc:
        raise HTTPException(422, "The request must be JSON.") from exc
    if not isinstance(body, dict):
        raise HTTPException(422, "The request must be a JSON object.")
    return body


@router.get("/projects/{project_id}/regression-checks/{check_id}/replay",
            summary="Probes, replay settings and replay runs of a check")
def get_replay(project_id: str, check_id: str, request: Request) -> dict[str, Any]:
    from regression import replay_service

    _authorize(request, project_id)
    store = _store()
    return _replay_call(lambda: (store.get(project_id, check_id), replay_service.state(store, project_id, check_id))[1])


@router.put("/projects/{project_id}/regression-checks/{check_id}/probes", summary="Save the edited probe set")
async def put_probes(project_id: str, check_id: str, request: Request) -> dict[str, Any]:
    from regression.probes import validate_probes

    _authorize(request, project_id)
    body = await _body(request)
    store = _store()
    return {"probes": _replay_call(lambda: store.set_probes(project_id, check_id, validate_probes(body.get("probes"))))}


@router.post("/projects/{project_id}/regression-checks/{check_id}/probes/generate",
             summary="Propose probes for the report's routes")
async def generate_probes(project_id: str, check_id: str, request: Request) -> dict[str, Any]:
    from regression import replay_service

    _authorize(request, project_id)
    store = _store()
    return await run_in_threadpool(_replay_call, lambda: replay_service.generate(store, project_id, check_id))


@router.post("/projects/{project_id}/regression-checks/{check_id}/probes/import",
             summary="Import a HAR file or request list into the probe set")
async def import_probes(project_id: str, check_id: str, request: Request) -> dict[str, Any]:
    from regression import replay_service

    user_id = _authorize(request, project_id)
    body = await _body(request, limit=21 * 1024 * 1024)
    store = _store()

    def action() -> Any:
        store.get(project_id, check_id)
        target = replay_service.target_for(user_id, project_id, body.get("target_id"))
        return replay_service.import_into(store, project_id, check_id, body.get("text"), target,
                                          "replace" if body.get("mode") == "replace" else "append")

    return await run_in_threadpool(_replay_call, action)


@router.put("/projects/{project_id}/regression-checks/{check_id}/replay-settings",
            summary="Save replay targets, the disposable flag, reset path and ignore rules")
async def put_replay_settings(project_id: str, check_id: str, request: Request) -> dict[str, Any]:
    from regression import replay_service

    _authorize(request, project_id)
    body = await _body(request)
    store = _store()
    return {"settings": _replay_call(lambda: replay_service.save_settings(store, project_id, check_id, body))}


@router.post("/projects/{project_id}/regression-checks/{check_id}/replay-runs", status_code=202,
             summary="Record a baseline or replay the candidate in the background")
async def start_replay_run(project_id: str, check_id: str, request: Request) -> dict[str, Any]:
    from regression import replay_service

    user_id = _authorize(request, project_id)
    body = await _body(request)
    store = _store()
    return await run_in_threadpool(_replay_call, lambda: replay_service.run(store, user_id, project_id, check_id, body))


@router.get("/projects/{project_id}/regression-checks/{check_id}/replay-runs/{run_id}", summary="Read one replay run")
def get_replay_run(project_id: str, check_id: str, run_id: str, request: Request) -> dict[str, Any]:
    _authorize(request, project_id)
    run = _replay_call(lambda: _store().get_run(project_id, run_id))
    if run["check_id"] != check_id:
        raise HTTPException(404, "Replay run was not found for this check.")
    return run


# --- characterization tests (spec clauses 19-21) -------------------------------------------------------

@router.post("/projects/{project_id}/regression-checks/{check_id}/tests",
             summary="Characterization tests and a replayable request file for the check")
async def build_tests(project_id: str, check_id: str, request: Request) -> Any:
    from regression import replay_service
    from regression.characterize import bundle_zip

    _authorize(request, project_id)
    store = _store()
    bundle = await run_in_threadpool(_replay_call, lambda: replay_service.test_bundle(store, project_id, check_id))
    if request.query_params.get("format") == "zip":
        return Response(bundle_zip(bundle), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="regression-tests-{check_id}.zip"'})
    return bundle
