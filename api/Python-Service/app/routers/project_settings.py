"""Project settings and uploads several features read: live targets, the analyzer worker, front-end tool reports.

The paths start with ``/code-quality`` because the web server and CI have always called them there.
"""
from __future__ import annotations

import json
import re
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from analyzer_worker.client import RemoteWorkerError, capability_snapshot, check_worker, get_worker_fingerprint
from analyzer_worker.settings import (
    ExternalAnalyzerError, ExternalAnalyzerSettingsStore, effective_worker_target, normalize_settings,
)
from infra.internal_auth import authorize_user, require_project_id
from infra.live_targets import PerformanceError
from infra.target_settings import TargetStore
from projects.ui_source.frontend_reports import ToolReportStore, parse_report
from telemetry.snapshot import validate_project_id

router = APIRouter(prefix="/code-quality", tags=["Code quality assessment"])
MAX_PERFORMANCE_REQUEST_BYTES = 100_000
MAX_EXTERNAL_ANALYZER_REQUEST_BYTES = 8_000
MAX_TOOL_REPORT_BYTES = 21 * 1024 * 1024    # the web server caps the report itself at 20 MB
_COMMIT_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


def target_uuid(value, label: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, f"Invalid performance {label} identity.") from exc


async def read_performance_payload(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_PERFORMANCE_REQUEST_BYTES:
        raise HTTPException(413, "Performance request exceeds the size limit.")
    try:
        payload = json.loads(raw or b"{}")
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Performance request must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Performance request settings are invalid.")
    return payload


@router.get("/projects/{project_id}/performance/targets")
def list_performance_targets(project_id: str, request: Request) -> dict:
    user_id = authorize_user(request)
    require_project_id(project_id)
    return {"targets": TargetStore().targets(user_id, project_id)}


@router.post("/projects/{project_id}/performance/targets")
async def save_performance_target(project_id: str, request: Request) -> dict:
    user_id = authorize_user(request)
    require_project_id(project_id)
    payload = await read_performance_payload(request)
    if payload.get("target_id") is not None:
        payload["target_id"] = target_uuid(payload["target_id"], "target")
    try:
        return {"target": TargetStore().save_target(user_id, project_id, payload)}
    except PerformanceError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/projects/{project_id}/performance/targets/{target_id}")
def get_performance_target(project_id: str, target_id: str, request: Request) -> dict:
    user_id = authorize_user(request)
    require_project_id(project_id)
    target = TargetStore().get_target(user_id, project_id, target_uuid(target_id, "target"))
    if target is None:
        raise HTTPException(404, "Performance target was not found.")
    return {"target": target}


@router.delete("/projects/{project_id}/performance/targets/{target_id}")
def delete_performance_target(project_id: str, target_id: str, request: Request) -> dict:
    user_id = authorize_user(request)
    require_project_id(project_id)
    if not TargetStore().delete_target(user_id, project_id, target_uuid(target_id, "target")):
        raise HTTPException(404, "Performance target was not found.")
    return {"deleted": True}


@router.get("/projects/{project_id}/external-analyzers")
def get_external_analyzer_settings(project_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    settings = ExternalAnalyzerSettingsStore().get(project_id)
    return {"settings": settings, "capabilities": capability_snapshot(settings)}


@router.post("/projects/{project_id}/external-analyzers/worker/check")
async def check_external_analyzer_worker(project_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > 4_000:
            raise HTTPException(413, "Worker settings exceed the size limit.")
        payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict):
            raise HTTPException(422, "Worker settings are invalid.")
        submitted_worker = payload.get("worker", {})
        if not isinstance(submitted_worker, dict):
            raise ExternalAnalyzerError("Worker settings must be an object.")
        # This endpoint checks capabilities only and never transfers source.
        # Keep it independent from the project's separate source-consent gate.
        normalized = normalize_settings({"worker": {
            **submitted_worker,
            "enabled": False,
            "source_transfer_consent": False,
        }})
        worker = normalized["worker"]
        if not worker["endpoint"] or not worker["certificate_sha256"]:
            raise ExternalAnalyzerError("Enter the worker HTTPS address and certificate fingerprint before testing.")
        target = {"enabled": True, "endpoint": worker["endpoint"],
                  "certificate_sha256": worker["certificate_sha256"],
                  "source_transfer_consent": False}
        return check_worker(target)
    except HTTPException:
        raise
    except (ExternalAnalyzerError, RemoteWorkerError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "Worker settings are invalid.") from exc


@router.post("/projects/{project_id}/external-analyzers/worker/fingerprint")
async def get_external_analyzer_worker_fingerprint(project_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > 4_000:
            raise HTTPException(413, "Worker settings exceed the size limit.")
        payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict) or set(payload) != {"endpoint"}:
            raise HTTPException(422, "Provide only the analyzer worker HTTPS endpoint.")
        normalized = normalize_settings({"worker": {
            "endpoint": payload.get("endpoint"),
            "enabled": False,
            "source_transfer_consent": False,
        }})["worker"]
        if not normalized["endpoint"]:
            raise ExternalAnalyzerError("Enter the worker HTTPS address before fetching its fingerprint.")
        return await run_in_threadpool(get_worker_fingerprint, normalized["endpoint"])
    except HTTPException:
        raise
    except (ExternalAnalyzerError, RemoteWorkerError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "Worker endpoint is invalid.") from exc


@router.put("/projects/{project_id}/external-analyzers")
async def put_external_analyzer_settings(project_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > MAX_EXTERNAL_ANALYZER_REQUEST_BYTES:
            raise HTTPException(413, "External analyzer settings exceed the size limit.")
        payload = json.loads(raw)
        store = ExternalAnalyzerSettingsStore()
        settings = normalize_settings(payload, store.get(project_id))
        target = effective_worker_target(settings)
        if settings.get("worker", {}).get("enabled"):
            try:
                check_worker(target)
            except RemoteWorkerError as exc:
                raise HTTPException(422, str(exc)) from exc
        settings = store.save(project_id, settings)
        return {"settings": settings, "capabilities": capability_snapshot(settings)}
    except HTTPException:
        raise
    except ExternalAnalyzerError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "External analyzer settings are invalid.") from exc


@router.post("/projects/{project_id}/tool-reports")
async def post_tool_report(project_id: str, request: Request) -> dict:
    """Store a front-end tool report the project's CI produced for a commit (spec frontend-tool-reports)."""
    uploader = authorize_user(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    raw = await request.body()
    if len(raw) > MAX_TOOL_REPORT_BYTES:
        raise HTTPException(413, "The tool report exceeds the size limit.")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "The tool report request must be JSON.") from exc
    commit, kind = payload.get("commit") if isinstance(payload, dict) else None, payload.get("kind") if isinstance(payload, dict) else None
    if not isinstance(commit, str) or not _COMMIT_SHA.match(commit):
        raise HTTPException(400, "Name the full commit SHA.")
    try:
        rows = parse_report(str(kind), payload.get("report"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await run_in_threadpool(ToolReportStore().put, project_id, commit, str(kind), rows, uploader)
    return {"stored": True, "kind": kind, "commit": commit, "rows": len(rows)}
