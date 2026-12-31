"""HTTP API of the Runtime pages: requests, screens, profiles, live updates and the ClickHouse settings."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from telemetry.http import authorize_internal, get_registry, get_storage
from telemetry.snapshot import validate_project_id, validate_revision_id, validate_scope

runtime_router = APIRouter(prefix="/telemetry/runtime", tags=["Runtime telemetry"])
MAX_PROFILE_BATCH_BYTES = 2 * 1024 * 1024
MAX_RUNTIME_SETUP_BYTES = 100 * 1024


@runtime_router.get("/unindexed-revisions")
def runtime_unindexed_revisions(request: Request) -> list[dict]:
    """Revisions that send traces but are not indexed, so Runtime can say which revision an application reports under."""
    authorize_internal(request)
    from telemetry.revision_activity import unindexed_revisions
    return unindexed_revisions(get_registry().runtime_projects())


@runtime_router.post("/profiles")
async def ingest_runtime_profiles(request: Request) -> dict:
    # Callers: the internal secret, or the project's own upload token (telemetry.profile_tokens), which only
    # covers that project's profiles. store_profiles rejects any entry of another project or revision.
    provided = request.headers.get("x-internal-secret", "")
    if not provided:
        raise HTTPException(401, "Internal service credentials required")
    internal = True
    try:
        authorize_internal(request)
    except HTTPException:
        internal = False
    raw = await request.body()
    if len(raw) > MAX_PROFILE_BATCH_BYTES:
        raise HTTPException(413, "Profile batch exceeds the configured size limit")
    try:
        payload = json.loads(raw)
        profiles = payload.get("profiles")
        if not isinstance(profiles, list) or not profiles or not isinstance(profiles[0], dict):
            raise ValueError("Profile batch is missing entries")
        project_id = profiles[0].get("project_id")
        revision_id = profiles[0].get("revision_id")
        from telemetry.snapshot import validate_project_id, validate_revision_id
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if not internal:
            from telemetry.profile_tokens import is_profile_token
            if not is_profile_token(provided, project_id):
                raise HTTPException(401, "Internal service credentials required")
        snapshot = get_registry().get_by_revision_id(project_id, revision_id)
        if snapshot is None:
            raise HTTPException(404, "Indexed revision was not found")
        commit_sha = snapshot.get("commit_sha")
        if not isinstance(commit_sha, str):
            raise HTTPException(404, "Indexed revision source was not found")
        from telemetry.profiles import store_profiles
        from telemetry.runtime import ClickHouseRuntime
        accepted = await run_in_threadpool(
            store_profiles, ClickHouseRuntime(), project_id, revision_id, commit_sha, profiles,
        )
    except HTTPException:
        raise
    except (ValueError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "Profile payload is invalid") from exc
    except Exception as exc:
        raise HTTPException(503, "Profile storage is unavailable") from exc
    from telemetry.events import publish_runtime_update
    publish_runtime_update()
    return {"accepted": accepted}


@runtime_router.get("/projects/{project_id}/snapshots/{commit_sha}")
def runtime_snapshot(project_id: str, commit_sha: str, request: Request) -> dict:
    authorize_internal(request)
    try:
        validate_scope(project_id, commit_sha)
        from telemetry.runtime import project_runtime
        return project_runtime(project_id, commit_sha, get_registry())
    except ValueError as exc:
        raise HTTPException(422, "Invalid project snapshot identity") from exc


@runtime_router.get("/projects/{project_id}/revisions/{revision_id}")
def runtime_revision(project_id: str, revision_id: str, request: Request) -> dict:
    authorize_internal(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        from telemetry.runtime import project_runtime_by_revision
        return project_runtime_by_revision(project_id, revision_id, get_registry())
    except ValueError as exc:
        raise HTTPException(422, "Invalid indexed revision identity") from exc
    except KeyError as exc:
        raise HTTPException(404, "Indexed revision was not found") from exc


@runtime_router.get("/projects/{project_id}/screens")
def runtime_screen_views(project_id: str, request: Request) -> dict:
    """Browser screen views of a project, with Web Vitals and the requests each one sent."""
    authorize_internal(request)
    from telemetry.browser import screen_views
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity") from exc
    return screen_views(project_id)


@runtime_router.get("/projects/{project_id}/screens-setup")
def runtime_screen_setup(project_id: str, request: Request) -> dict:
    """What the browser snippet has sent for a project, so the Live tab can say which setup step is missing."""
    authorize_internal(request)
    from telemetry.browser import screen_setup
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity") from exc
    return screen_setup(project_id)


@runtime_router.get("/projects/{project_id}/screens-setup/verify")
def runtime_screen_setup_verify(project_id: str, trace_id: str, request: Request, control_trace_id: str | None = None) -> dict:
    """The setup test views as stored, for the Live tab's "Test the setup" (spec live-screens-setup-adapts, clauses 11-15)."""
    authorize_internal(request)
    from telemetry.browser import verify_test_views
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity") from exc
    return verify_test_views(project_id, trace_id, control_trace_id)


@runtime_router.get("/projects/{project_id}/screen-comparison")
def runtime_screen_comparison(project_id: str, base: str, head: str, request: Request) -> dict:
    """Per-screen Web Vitals and developer measures of two revisions, with a verdict for each."""
    authorize_internal(request)
    from telemetry.browser import screen_comparison
    try:
        validate_project_id(project_id)
        return screen_comparison(project_id, base, head)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity, or the two revisions are not different revision IDs") from exc


@runtime_router.get("/projects/{project_id}/screens/{trace_id}")
def runtime_screen_view(project_id: str, trace_id: str, request: Request) -> dict:
    authorize_internal(request)
    from telemetry.browser import screen_view
    try:
        validate_project_id(project_id)
        return screen_view(project_id, trace_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project or trace identity") from exc


@runtime_router.get("/projects/{project_id}/revisions/{revision_id}/requests")
def runtime_requests(project_id: str, revision_id: str, request: Request, outcome: str = "all",
                     hide_unmatched_404: bool = False) -> dict:
    authorize_internal(request)
    from telemetry.runtime import REQUEST_OUTCOMES, ClickHouseRuntime
    if outcome not in REQUEST_OUTCOMES:
        raise HTTPException(422, "Request outcome filter must be all, errors, or slow")
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if get_registry().get_by_revision_id(project_id, revision_id) is None:
            raise HTTPException(404, "Indexed revision was not found")
        return ClickHouseRuntime().requests(project_id, revision_id, outcome, hide_unmatched_404=hide_unmatched_404)
    except ValueError as exc:
        raise HTTPException(422, "Invalid indexed revision identity") from exc


@runtime_router.get("/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}")
def runtime_request_detail(project_id: str, revision_id: str, trace_id: str, request: Request) -> dict:
    authorize_internal(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if not re.fullmatch(r"[0-9a-fA-F]{32}", trace_id):
            raise ValueError("Invalid trace ID")
        if get_registry().get_by_revision_id(project_id, revision_id) is None:
            raise HTTPException(404, "Indexed revision was not found")
        from telemetry.runtime import ClickHouseRuntime
        return ClickHouseRuntime().request_detail(project_id, revision_id, trace_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid request trace identity") from exc


@runtime_router.post("/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}/analysis")
async def runtime_request_analysis(
    project_id: str, revision_id: str, trace_id: str, request: Request, payload: dict = Body(...),
) -> dict:
    authorize_internal(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if not re.fullmatch(r"[0-9a-fA-F]{32}", trace_id):
            raise ValueError("Invalid trace ID")
        registry = get_registry()
        snapshot = registry.get_by_revision_id(project_id, revision_id)
        if snapshot is None:
            raise HTTPException(404, "Indexed revision was not found")
        provider = payload.get("provider") if isinstance(payload, dict) else None
        if provider not in {"local", "remote"}:
            raise HTTPException(422, "Choose a valid configured chat provider")
        from inspection.revisions import snapshot_definitions
        from telemetry.runtime import ClickHouseRuntime
        from runtime.model_json import AnalysisError
        from telemetry.analysis import analyze_request
        detail = await run_in_threadpool(ClickHouseRuntime().request_detail, project_id, revision_id, trace_id)
        revision = {**snapshot, "project_id": project_id, "archive_key": registry.archive_key(project_id, snapshot["commit_sha"])}
        if not revision.get("archive_key"):
            # Partial telemetry analysis remains available without source.
            revision.pop("archive_key", None)
        result = await run_in_threadpool(
            analyze_request, project_id, revision, detail, provider,
            definitions_loader=snapshot_definitions,
            archive_loader=get_storage().get_snapshot_archive,
        )
        return result
    except HTTPException:
        raise
    except ValueError as exc:
        from runtime.model_json import AnalysisError
        if isinstance(exc, AnalysisError):
            raise HTTPException(502, str(exc)) from exc
        raise HTTPException(422, "Invalid request analysis identity") from exc
    except Exception as exc:
        raise HTTPException(503, "Request analysis is temporarily unavailable. Retry the request.") from exc


@runtime_router.post("/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}/analysis/indexes")
async def runtime_request_index_analysis(
    project_id: str, revision_id: str, trace_id: str, request: Request, payload: dict = Body(...),
) -> dict:
    authorize_internal(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if not re.fullmatch(r"[0-9a-fA-F]{32}", trace_id):
            raise ValueError("Invalid trace ID")
        registry = get_registry()
        snapshot = registry.get_by_revision_id(project_id, revision_id)
        if snapshot is None:
            raise HTTPException(404, "Indexed revision was not found")
        provider = payload.get("provider") if isinstance(payload, dict) else None
        if provider not in {"local", "remote"}:
            raise HTTPException(422, "Choose a valid configured chat provider")
        from modules.registry import why_off
        if off := why_off("schema"):
            return {"status": "no_baseline", "findings": [], "coverage_gaps": [f"Indexes were not analyzed. {off}"]}
        from analysis.analysis_store import DB_PATH
        from analysis.index_baseline import resolve_baseline
        from analysis.schema_drafts import SchemaDraftStore
        from telemetry.index_analysis import analyze_indexes
        from inspection.revisions import snapshot_definitions
        from telemetry.runtime import ClickHouseRuntime
        detail = await run_in_threadpool(ClickHouseRuntime().request_detail, project_id, revision_id, trace_id)
        revision = {**snapshot, "project_id": project_id, "archive_key": registry.archive_key(project_id, snapshot["commit_sha"])}
        store = SchemaDraftStore(DB_PATH)
        return await run_in_threadpool(
            analyze_indexes, project_id, revision, detail, provider,
            baseline_loader=lambda pid, system, namespace, tables: resolve_baseline(store, pid, system, namespace, tables),
            definitions_loader=snapshot_definitions,
            archive_loader=get_storage().get_snapshot_archive,
        )
    except HTTPException:
        raise
    except ValueError as exc:
        from runtime.model_json import AnalysisError
        if isinstance(exc, AnalysisError):
            raise HTTPException(502, str(exc)) from exc
        raise HTTPException(422, "Invalid request analysis identity") from exc
    except Exception as exc:
        raise HTTPException(503, "Index analysis is temporarily unavailable. Retry the request.") from exc


@runtime_router.post("/projects/{project_id}/revisions/{revision_id}/requests/{trace_id}/analysis/diff")
async def runtime_request_diff_preview(
    project_id: str, revision_id: str, trace_id: str, request: Request, payload: dict = Body(...),
) -> dict:
    authorize_internal(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if not re.fullmatch(r"[0-9a-fA-F]{32}", trace_id):
            raise ValueError("Invalid trace ID")
        if len(json.dumps(payload, ensure_ascii=False)) > 100_000:
            raise HTTPException(413, "Selected finding exceeds the request limit")
        registry = get_registry()
        snapshot = registry.get_by_revision_id(project_id, revision_id)
        if snapshot is None:
            raise HTTPException(404, "Indexed revision was not found")
        from telemetry.analysis import preview_diff
        from telemetry.runtime import ClickHouseRuntime
        detail = await run_in_threadpool(ClickHouseRuntime().request_detail, project_id, revision_id, trace_id)
        revision = {**snapshot, "project_id": project_id,
                    "archive_key": registry.archive_key(project_id, snapshot["commit_sha"])}
        result = await run_in_threadpool(
            preview_diff, revision, payload.get("finding"), payload.get("analysis") or {}, detail,
            archive_loader=get_storage().get_snapshot_archive,
        )
        return result
    except HTTPException:
        raise
    except ValueError as exc:
        from runtime.model_json import AnalysisError
        if isinstance(exc, AnalysisError):
            raise HTTPException(422, str(exc)) from exc
        raise HTTPException(422, "Invalid request analysis identity") from exc
    except Exception as exc:
        raise HTTPException(503, "Diff preview is temporarily unavailable. Retry the request.") from exc


@runtime_router.delete("/projects/{project_id}/revisions/{revision_id}/requests")
def runtime_delete_requests(
    project_id: str,
    revision_id: str,
    request: Request,
    payload: dict = Body(...),
) -> dict:
    authorize_internal(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if get_registry().get_by_revision_id(project_id, revision_id) is None:
            raise HTTPException(404, "Indexed revision was not found")
        trace_ids = payload.get("trace_ids") if isinstance(payload, dict) else None
        if not isinstance(trace_ids, list) or not 1 <= len(trace_ids) <= 50:
            raise ValueError("Select between 1 and 50 request traces")
        from telemetry.runtime import ClickHouseRuntime
        result = ClickHouseRuntime().delete_requests(project_id, revision_id, trace_ids)
        from telemetry.events import publish_runtime_update
        publish_runtime_update()
        return result
    except ValueError as exc:
        raise HTTPException(422, "Invalid request trace selection") from exc
    except KeyError as exc:
        raise HTTPException(404, "Indexed revision was not found") from exc
    except RuntimeError as exc:
        raise HTTPException(503, "Request telemetry could not be deleted") from exc


@runtime_router.get("/settings")
def runtime_settings(request: Request) -> dict:
    authorize_internal(request)
    from telemetry.runtime import telemetry_settings
    return telemetry_settings(get_registry())


@runtime_router.put("/settings")
async def update_runtime_settings(request: Request) -> dict:
    authorize_internal(request)
    try:
        payload = await request.json()
        from telemetry.runtime import telemetry_settings, update_runtime_sampling_policy
        update_runtime_sampling_policy(payload, get_registry())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        from telemetry.policy import refresh_sampling_policy
        policy = await run_in_threadpool(refresh_sampling_policy, get_registry())
    except Exception:
        policy = {"pending": True}
    return {**telemetry_settings(get_registry()), "policy_refresh": policy}


async def _runtime_setup_payload(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_RUNTIME_SETUP_BYTES:
        raise HTTPException(413, "Remote setup request is too large")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "Remote setup request is invalid") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Remote setup request must be an object")
    return payload


@runtime_router.get("/settings/storage")
def runtime_storage_settings(request: Request) -> dict:
    authorize_internal(request)
    from telemetry.runtime_storage import storage_status
    return storage_status(get_registry())


@runtime_router.get("/host-metrics")
def runtime_host_metrics(request: Request) -> dict:
    authorize_internal(request)
    try:
        from telemetry.host_metrics import collect_host_metrics
        return collect_host_metrics(get_registry())
    except Exception as exc:
        raise HTTPException(503, "Runtime host metrics are unavailable") from exc


@runtime_router.put("/settings/storage/mode")
async def update_runtime_storage_mode(request: Request) -> dict:
    authorize_internal(request)
    payload = await _runtime_setup_payload(request)
    try:
        from telemetry.runtime_storage import set_storage_mode
        target = await run_in_threadpool(set_storage_mode, payload.get("mode"), get_registry())
        restart_requested = target.pop("collector_restart_requested", False)
        return {"target": target, "collector_restart_requested": restart_requested}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        mode = payload.get("mode")
        if mode in {"disabled", "local", "remote"}:
            detail = (
                "Runtime storage mode could not be applied. Start and verify its services with "
                f"`just runtime-storage {mode}`, then retry."
            )
        else:
            detail = "Runtime storage mode could not be applied."
        raise HTTPException(503, detail) from exc


@runtime_router.post("/settings/storage/host-key")
async def runtime_storage_host_key(request: Request) -> dict:
    authorize_internal(request)
    payload = await _runtime_setup_payload(request)
    try:
        from telemetry.runtime_provisioning import scan_host_key
        return await scan_host_key(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, "SSH host fingerprint could not be retrieved") from exc


@runtime_router.post("/settings/storage/test")
async def runtime_storage_test(request: Request) -> dict:
    authorize_internal(request)
    payload = await _runtime_setup_payload(request)
    try:
        from telemetry.runtime_provisioning import HostKeyMismatch, test_ssh_and_sudo
        return await test_ssh_and_sudo(payload)
    except HostKeyMismatch as exc:
        raise HTTPException(409, "SSH host fingerprint changed. Retrieve and confirm the new fingerprint before continuing.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc


@runtime_router.post("/settings/storage/install")
async def runtime_storage_install(request: Request) -> dict:
    authorize_internal(request)
    payload = await _runtime_setup_payload(request)
    try:
        from telemetry.runtime_provisioning import HostKeyMismatch, install_clickhouse
        return await install_clickhouse(payload, get_registry())
    except HostKeyMismatch as exc:
        raise HTTPException(409, "SSH host fingerprint changed. Retrieve and confirm the new fingerprint before continuing.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "Remote ClickHouse provisioning failed; the previous Runtime target remains active") from exc


@runtime_router.get("/events")
async def runtime_update_events(request: Request):
    authorize_internal(request)
    from telemetry.events import runtime_events
    return StreamingResponse(
        runtime_events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@runtime_router.get("/alert-settings")
def runtime_alert_settings(request: Request) -> dict:
    authorize_internal(request)
    from telemetry.alerts import alert_status
    return alert_status()


@runtime_router.put("/alert-settings")
def save_runtime_alert_settings(request: Request, payload: dict = Body(...)) -> dict:
    authorize_internal(request)
    from telemetry.alerts import alert_status, update_alert_settings
    try:
        update_alert_settings(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return alert_status()


@runtime_router.get("/alerts")
def runtime_alerts(request: Request, after: int | None = None) -> dict:
    """Alerts newer than the cursor ``after``, oldest first; without it only the current cursor."""
    authorize_internal(request)
    from telemetry.alert_store import AlertStore
    store = AlertStore()
    alerts = [] if after is None else store.after(after)
    return {"alerts": alerts, "cursor": alerts[-1]["seq"] if alerts else max(after or 0, store.latest_seq())}


@runtime_router.get("/alerts/unclaimed")
def runtime_unclaimed_alerts(request: Request, min_age: float = 10, max_age: float = 120) -> dict:
    """Alerts no browser has shown, for the desktop helper."""
    authorize_internal(request)
    from telemetry.alert_store import AlertStore
    return {"alerts": AlertStore().unclaimed(min_age, max_age)}


@runtime_router.get("/alerts/{alert_id}")
def runtime_alert(alert_id: str, request: Request) -> dict:
    authorize_internal(request)
    from telemetry.alert_store import AlertStore
    alert = AlertStore().get(alert_id)
    if alert is None:
        raise HTTPException(404, "Alert was not found")
    return alert


@runtime_router.post("/alerts/{alert_id}/claim")
def claim_runtime_alert(alert_id: str, request: Request, payload: dict = Body(...)) -> dict:
    authorize_internal(request)
    claimer = payload.get("claimer")
    if not isinstance(claimer, str) or not 1 <= len(claimer) <= 300:
        raise HTTPException(422, "Name who shows the alert")
    from telemetry.alert_store import AlertStore
    return {"claimed": AlertStore().claim(alert_id, claimer)}
