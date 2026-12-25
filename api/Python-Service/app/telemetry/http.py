"""Project-scoped CI API. Disabled unless dedicated credentials are configured."""
from __future__ import annotations

import hmac
import json
import os
import re

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from telemetry.registry import SnapshotConflict, SnapshotRegistry, default_registry
from telemetry.snapshot import validate_project_id, validate_revision_id, validate_scope
from telemetry.source import MAX_ARCHIVE_BYTES, SourceService

router = APIRouter(prefix="/telemetry/projects", tags=["Telemetry snapshots"])
host_router = APIRouter(prefix="/telemetry/host", tags=["Telemetry deployments"])
runtime_router = APIRouter(prefix="/telemetry/runtime", tags=["Runtime telemetry"])
git_router = APIRouter(prefix="/telemetry/git", tags=["Git source synchronization"])
chat_router = APIRouter(prefix="/telemetry/chat", tags=["Chat revisions"])
MAX_HOST_REPORT_BYTES = 2 * 1024 * 1024
MAX_PROFILE_BATCH_BYTES = 2 * 1024 * 1024
MAX_RUNTIME_SETUP_BYTES = 100 * 1024
MAX_GIT_SOURCE_REQUEST_BYTES = 16 * 1024


async def _read_git_source_json(request: Request) -> dict:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_GIT_SOURCE_REQUEST_BYTES:
            raise HTTPException(413, "Git source request exceeds its size limit.")
    try:
        payload = json.loads(body)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "Git source request must contain valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "Git source request must contain a JSON object.")
    return payload


def authorize(request: Request, project_id: str) -> None:
    try:
        credentials = json.loads(os.environ.get("TELEMETRY_CI_PROJECT_TOKENS", "{}"))
        expected = credentials.get(project_id) if isinstance(credentials, dict) else None
    except (ValueError, TypeError):
        expected = None
    header = request.headers.get("authorization", "")
    provided = header.removeprefix("Bearer ") if header.startswith("Bearer ") else ""
    if (not isinstance(expected, str) or len(expected) < 32
            or not hmac.compare_digest(provided.encode(), expected.encode())):
        raise HTTPException(401, "Valid project-scoped CI credentials required")


def get_registry() -> SnapshotRegistry:
    return default_registry()


def get_storage():
    from index.storage import storage
    return storage


def authorize_internal(request: Request) -> None:
    expected = os.environ.get("RAG_CALLBACK_SECRET", "")
    provided = request.headers.get("x-internal-secret", "")
    if (not expected or len(expected) < 32
            or not hmac.compare_digest(provided.encode(), expected.encode())):
        raise HTTPException(401, "Internal service credentials required")


def _git_user(request: Request) -> str:
    authorize_internal(request)
    user_id = request.headers.get("x-user-id", "")
    if not user_id or len(user_id) > 512:
        raise HTTPException(401, "Authenticated user identity required")
    return user_id


@git_router.get("/projects/{project_id}")
def git_source_status(project_id: str, request: Request) -> dict:
    from telemetry.git_source import GitSourceService
    user_id = _git_user(request)
    try:
        status = GitSourceService().status(user_id, project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity") from exc
    return {"source": status}


@git_router.put("/projects/{project_id}")
async def configure_git_source(project_id: str, request: Request) -> dict:
    from telemetry.git_source import GitSourceService
    user_id = _git_user(request)
    try:
        payload = await _read_git_source_json(request)
        donor = payload.get("reuse_credential_from")
        source = GitSourceService().configure(
            user_id, project_id, payload.get("repository"), payload.get("branch"),
            reuse_credential_from=donor if isinstance(donor, str) and donor else None,
            fresh_credential=payload.get("fresh_credential") is True)
        return {"source": {key: source.get(key) for key in (
            "project_id", "repository", "branch", "status", "credential_id", "updated_at")}}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("Git source configuration failed for project=%s", project_id)
        raise HTTPException(503, "Git source configuration could not be saved.") from exc


@git_router.get("/credential-sources")
def git_credential_sources(repository: str, request: Request, project_id: str | None = None) -> dict:
    """The user's other projects whose Git source is on this repository's host, so one saved token can be reused."""
    from telemetry.git_source import GitSourceService
    user_id = _git_user(request)
    try:
        rows = GitSourceService().same_host_sources(user_id, repository, project_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"sources": [{"project_id": row["project_id"], "repository": row["repository"],
                         "credential_id": row["credential_id"]} for row in rows]}


@git_router.post("/inspect")
async def inspect_git_remote(request: Request) -> dict:
    """Branches and a short summary of a repository URL, so the developer picks a branch before saving."""
    from telemetry.git_source import GitSourceService, GitSyncError
    _git_user(request)
    payload = await _read_git_source_json(request)
    token = payload.get("token")
    try:
        return await run_in_threadpool(GitSourceService().inspect, payload.get("repository"), token if isinstance(token, str) else None)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except GitSyncError as exc:
        raise HTTPException(422 if exc.code in {"git_host_blocked", "git_host_unresolved", "git_credential_invalid", "git_token_required",
                                         "git_token_rejected", "git_access_forbidden", "git_repository_not_found",
                                         "git_ssh_key_rejected", "git_host_key_mismatch"} else 502,
                            str(exc)) from exc


@git_router.post("/projects/{project_id}/sync")
async def synchronize_git_source(project_id: str, request: Request) -> dict:
    from telemetry.git_source import GitSourceService, GitSyncError
    user_id = _git_user(request)
    try:
        payload = await _read_git_source_json(request)
        pushed_by = payload.get("pushed_by") if isinstance(payload.get("pushed_by"), str) else None
        result = await run_in_threadpool(lambda: GitSourceService().synchronize(
            user_id, project_id, payload.get("token"), pushed_by=pushed_by, token_username=payload.get("token_username")))
        return result
    except GitSyncError as exc:
        raise HTTPException(422 if exc.code in {"git_source_missing", "git_credential_invalid"} else 503,
                            str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid Git source identity") from exc


@git_router.get("/sources")
def git_sources(request: Request) -> dict:
    """Configured Git sources for the web server's scheduled reconcile (missed webhooks)."""
    authorize_internal(request)
    return {"sources": [{"project_id": row["project_id"], "user_id": row["user_id"],
                         "repository": row["repository"], "branch": row["branch"],
                         "credential_id": row["credential_id"], "remote_url": row["remote_url"]}
                        for row in get_registry().list_git_sources()]}


_BRANCH_FETCHES: set[tuple[str, str]] = set()


def _start_branch_fetch(work) -> None:
    """Run an on-demand branch fetch off the request thread; failures leave the branch unindexed."""
    import threading

    threading.Thread(target=work, daemon=True, name="gate-branch-fetch").start()


@git_router.post("/projects/{project_id}/branch-head")
async def gate_branch_head(project_id: str, request: Request) -> dict:
    """A branch's remote head and whether it is indexed; an unindexed head is fetched once in the background
    (@.archcore/release/release-gate-branch-input.spec.md clauses 4-5, F1-F2). ``x-user-id`` names the source owner."""
    from telemetry.git_source import GitSourceService, GitSyncError, validate_branch
    user_id = _git_user(request)
    payload = await _read_git_source_json(request)
    token = payload.get("token") if isinstance(payload.get("token"), str) and payload.get("token") else None
    try:
        branch = validate_branch(payload.get("branch"))
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    service = GitSourceService()
    try:
        head = await run_in_threadpool(service.branch_head, user_id, project_id, branch, token)
    except GitSyncError as exc:
        if exc.code == "git_source_missing":
            raise HTTPException(404, str(exc)) from exc
        return {"branch": branch, "head": None, "state": "unreachable", "reason": str(exc)[:240]}
    if head is None:
        return {"branch": branch, "head": None, "state": "missing", "reason": ""}
    state = get_registry().get(project_id, head).get("state")
    if state == "ready":
        return {"branch": branch, "head": head, "state": "indexed", "reason": ""}
    if state not in (None, "awaiting_source", "failed"):
        return {"branch": branch, "head": head, "state": "indexing", "reason": ""}
    key = (project_id, head)
    if key in _BRANCH_FETCHES:  # already being fetched: indexing, never a new question (clause 19)
        return {"branch": branch, "head": head, "state": "fetching", "reason": ""}
    if payload.get("fetch") is False:
        # The panel asks the user first when its picker is on an older revision (branch-input clause 14).
        return {"branch": branch, "head": head, "state": "not_indexed", "reason": ""}
    _BRANCH_FETCHES.add(key)

    def work() -> None:
        try:
            service.fetch_branch(user_id, project_id, branch, token)
        except Exception:  # noqa: BLE001 — the next gate read sees the head still unindexed and retries
            pass
        finally:
            _BRANCH_FETCHES.discard(key)

    _start_branch_fetch(work)
    return {"branch": branch, "head": head, "state": "fetching", "reason": ""}


@git_router.get("/webhook-target")
def git_webhook_target(repository: str, request: Request) -> dict:
    authorize_internal(request)
    from telemetry.git_source import GitSourceService
    try:
        source = GitSourceService().source_for_repository(repository)
    except ValueError as exc:
        raise HTTPException(422, "Invalid repository identity") from exc
    if source is None:
        raise HTTPException(404, "No configured project uses this repository.")
    from telemetry.webhook_secrets import provider_for, verification_material
    # The source's own secret material, when it has one (git-source-handshake clauses 5-7); without it the
    # web server verifies with the provider's environment secret. Internal callers only.
    material = verification_material(source, get_registry().root) or {"provider": provider_for(source)}
    return {"project_id": source["project_id"], "user_id": source["user_id"],
            "repository": source["repository"], "branch": source["branch"],
            "credential_id": source["credential_id"], "remote_url": source.get("remote_url"), **material}


@git_router.post("/projects/{project_id}/webhook-secret")
def generate_webhook_secret(project_id: str, request: Request) -> dict:
    """A new webhook secret for the caller's source of this project, returned this once (clauses 1-4)."""
    from telemetry.webhook_secrets import WebhookSecretUnavailable, generate_secret, provider_for
    user_id = _git_user(request)
    registry = get_registry()
    try:
        secret = generate_secret(registry, user_id, project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity") from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except WebhookSecretUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    source = registry.get_git_source(user_id, project_id)
    return {"secret": secret, "provider": provider_for(source), "set_at": source["webhook_secret_set_at"]}


@git_router.put("/projects/{project_id}/webhook-secret")
async def store_webhook_secret(project_id: str, request: Request) -> dict:
    """Keep the secret the web server just registered with the provider, and the hook id (clause 12)."""
    from telemetry.webhook_secrets import WebhookSecretUnavailable, store_secret
    user_id = _git_user(request)
    payload = await _read_git_source_json(request)
    hook_id = payload.get("hook_id")
    try:
        store_secret(get_registry(), user_id, project_id, payload.get("secret"),
                     str(hook_id)[:64] if isinstance(hook_id, (str, int)) else None)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except WebhookSecretUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"set_at": get_registry().get_git_source(user_id, project_id)["webhook_secret_set_at"]}


@git_router.get("/webhook-address")
def get_webhook_address(request: Request) -> dict:
    """The address providers call, when an administrator saved one (git-source-handshake clause 16)."""
    authorize_internal(request)
    from telemetry.webhook_secrets import webhook_address
    return webhook_address(get_registry())


@git_router.put("/webhook-address")
async def put_webhook_address(request: Request) -> dict:
    """Save or clear the address; the web server allows this to global administrators only."""
    from telemetry.webhook_secrets import save_webhook_address
    user_id = _git_user(request)
    payload = await _read_git_source_json(request)
    try:
        return save_webhook_address(get_registry(), payload.get("url"), user_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@git_router.post("/webhook-verified", status_code=204, response_class=Response)
async def webhook_verified(request: Request) -> Response:
    """The web server verified a webhook for this repository (clause 8)."""
    authorize_internal(request)
    payload = await _read_git_source_json(request)
    repository = payload.get("repository")
    if not isinstance(repository, str) or not repository or len(repository) > 512:
        raise HTTPException(422, "Invalid repository identity")
    get_registry().mark_webhook_verified(repository)
    return Response(status_code=204)


@runtime_router.get("/projects")
def runtime_projects(request: Request) -> list[dict]:
    authorize_internal(request)
    from telemetry.revision_activity import with_activity
    return with_activity(get_registry().runtime_projects())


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
        from telemetry.analysis import AnalysisError, analyze_request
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
        from telemetry.analysis import AnalysisError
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
        from telemetry.analysis import AnalysisError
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
        from telemetry.analysis import AnalysisError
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


def check_request(request: Request, project_id: str, commit_sha: str) -> None:
    authorize(request, project_id)
    try:
        validate_scope(project_id, commit_sha)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{project_id}/snapshots/{commit_sha}")
def status(project_id: str, commit_sha: str, request: Request) -> dict:
    check_request(request, project_id, commit_sha)
    return get_registry().get(project_id, commit_sha)


@router.put("/{project_id}/snapshots/{commit_sha}/source")
async def upload(project_id: str, commit_sha: str, request: Request) -> dict:
    check_request(request, project_id, commit_sha)
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/zip":
        raise HTTPException(415, "Send repository-root ZIP bytes as application/zip")
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > MAX_ARCHIVE_BYTES:
            raise HTTPException(413, "Source archive exceeds limit")
        data.extend(block)
    from telemetry.commit_meta import decode_header
    commit = decode_header(request.headers.get("x-commit-meta"))
    index_now = request.query_params.get("index") == "now"
    service = SourceService(get_registry(), get_storage())
    try:
        result = await run_in_threadpool(lambda: service.upload(project_id, commit_sha, bytes(data),
                                                                commit=commit, index_now=index_now))
    except SnapshotConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return result


@router.put("/{project_id}/snapshots/{commit_sha}/contracts/{source_ref}")
async def upload_generated_contract(project_id: str, commit_sha: str, source_ref: str, request: Request) -> dict:
    """A contract document the project generated for this commit (CI or the index hook), with the upload token."""
    check_request(request, project_id, commit_sha)
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > 10 * 1024 * 1024:
            raise HTTPException(413, "The contract document exceeds 10 MB")
        data.extend(block)
    from api_contracts.service import ContractInputError, contract_service
    try:
        return await run_in_threadpool(contract_service.receive_generated, project_id, source_ref, commit_sha, bytes(data))
    except ContractInputError as exc:
        raise HTTPException(422, str(exc)) from exc


def _host_scopes() -> dict:
    try:
        value = json.loads(os.environ.get("TELEMETRY_HOST_SCOPES", "{}"))
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _host_identity(request: Request) -> tuple[str, dict]:
    # Ingress must remove this header from client requests and set it only from
    # the verified mTLS peer certificate.
    fingerprint = request.headers.get("x-verified-client-cert-sha256", "").lower().replace(":", "")
    scopes = _host_scopes()
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint) or fingerprint not in scopes:
        raise HTTPException(401, "Verified host certificate required")
    configured = scopes[fingerprint]
    if not isinstance(configured, dict):
        raise HTTPException(403, "Host has no deployment scope")
    return fingerprint, configured


@host_router.post("/deployments")
async def report_deployments(request: Request) -> dict:
    host_id, scope = _host_identity(request)
    payload = bytearray()
    async for block in request.stream():
        if len(payload) + len(block) > MAX_HOST_REPORT_BYTES:
            raise HTTPException(413, "Deployment report exceeds limit")
        payload.extend(block)
    try:
        body = json.loads(payload)
        containers = body["containers"]
        inventory = body.get("inventory", False)
    except (ValueError, KeyError, TypeError):
        raise HTTPException(422, "Invalid deployment report")
    if not isinstance(containers, list) or len(containers) > 2000 or not isinstance(inventory, bool):
        raise HTTPException(422, "Invalid deployment report")
    allowed = scope.get("projects", {})
    if not isinstance(allowed, dict):
        raise HTTPException(403, "Host has no deployment scope")
    clean = []
    for item in containers:
        if not isinstance(item, dict):
            raise HTTPException(422, "Invalid deployment record")
        # Deliberately project only the approved fields; never persist raw Docker labels.
        record = {name: item.get(name) for name in
                  ("container_id", "project_id", "environment", "service", "commit_sha", "image_id", "state")}
        try:
            if (not isinstance(record["container_id"], str) or not re.fullmatch(r"[0-9a-f]{12,64}", record["container_id"])
                    or not isinstance(record["image_id"], str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", record["image_id"])
                    or record["state"] not in {"running", "stopped"}):
                raise ValueError
            validate_scope(record["project_id"], record["commit_sha"])
            if not isinstance(record["environment"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", record["environment"]):
                raise ValueError
            if not isinstance(record["service"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", record["service"]):
                raise ValueError
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid deployment record")
        envs = allowed.get(record["project_id"], [])
        if not isinstance(envs, list) or not all(isinstance(value, str) for value in envs):
            raise HTTPException(403, "Host has no deployment scope")
        if record["environment"] not in envs:
            raise HTTPException(403, "Deployment is outside host scope")
        clean.append(record)
    event_id = body.get("event_id")
    registry = get_registry()
    if event_id is not None:
        if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", event_id):
            raise HTTPException(422, "Invalid event ID")
        if registry.has_event(host_id, event_id):
            return {"accepted": True, "duplicate": True}
    pairs, changed = registry.report_deployment_changes(host_id, clean, inventory=inventory)
    if changed:
        # Agents report the same inventory every few seconds; only a real change should refresh open views.
        from telemetry.events import publish_runtime_update
        publish_runtime_update()
    queued = sum(registry.queue_if_deployable(project, commit) for project, commit in pairs)
    if changed:  # recorded release baselines follow the one commit an environment now runs
        from release.auto import record_deployed_quietly

        for project in sorted({record["project_id"] for record in clean}):
            record_deployed_quietly(project)
    if event_id is not None:
        registry.mark_event(host_id, event_id)
    return {"accepted": True, "containers": len(clean), "queued": queued}


@chat_router.get("/revisions")
def chat_revisions(request: Request) -> dict:
    """Ready revisions per project, newest first, for the chat picker; the web server filters by access."""
    authorize_internal(request)
    from rag.revision_source import revision_label

    return {"projects": [{"project_id": project_id,
                          "revisions": [revision_label(row, "pinned") for row in rows]}
                         for project_id, rows in sorted(get_registry().ready_revisions_by_project().items())]}


def _existing_collections() -> set[str] | None:
    """Qdrant collection names, or None when Qdrant cannot be reached."""
    try:
        from qdrant_client import QdrantClient

        from infra.settings import settings
        kwargs = {"url": settings.qdrant_url, "timeout": 5}
        if settings.qdrant_api_key:
            kwargs["api_key"] = settings.qdrant_api_key
        return {item.name for item in QdrantClient(**kwargs).get_collections().collections}
    except Exception:  # noqa: BLE001 — the switcher falls back to registry state
        return None


def project_scope(registry: SnapshotRegistry, collections: set[str] | None) -> list[dict]:
    """Projects with their revisions; a ready revision whose vectors are gone is not indexed."""
    from rag.revision_source import revision_label

    projects = []
    for project_id, rows in sorted(registry.revisions_by_project().items()):
        revisions = []
        for row in rows:
            collection = row.get("collection_name")
            ready = row.get("state") == "ready"
            indexed = ready and (collections is None or (bool(collection) and collection in collections))
            revisions.append({**revision_label(row, "pinned"), "state": row.get("state"), "indexed": indexed,
                              "error_code": row.get("error_code"), "vectors_missing": ready and not indexed})
        projects.append({"project_id": project_id, "revisions": revisions,
                         "indexed": any(item["indexed"] for item in revisions)})
    return projects


@chat_router.get("/scope")
def chat_scope(request: Request) -> dict:
    """Every project and revision for the app-wide switcher; the web server filters by access."""
    authorize_internal(request)
    collections = _existing_collections()
    return {"projects": project_scope(get_registry(), collections), "vectors_checked": collections is not None}


working_tree_router = APIRouter(prefix="/telemetry/working-tree", tags=["Working-tree sync"])


@working_tree_router.post("/projects/{project_id}/grants")
async def create_working_tree_grant(project_id: str, request: Request) -> dict:
    """Called by the web server after it checked the user's project access."""
    from telemetry.working_tree import GrantError, WorkingTreeGrants

    authorize_internal(request)
    payload = await _read_git_source_json(request)
    try:
        return {"grant": WorkingTreeGrants(get_registry()).create(project_id, payload.get("user"))}
    except (GrantError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@working_tree_router.get("/projects/{project_id}/grants")
def list_working_tree_grants(project_id: str, request: Request) -> dict:
    from telemetry.working_tree import WorkingTreeGrants

    authorize_internal(request)
    try:
        return {"grants": WorkingTreeGrants(get_registry()).list(project_id)}
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity") from exc


@working_tree_router.delete("/projects/{project_id}/grants/{grant_id}")
def revoke_working_tree_grant(project_id: str, grant_id: str, request: Request) -> dict:
    from telemetry.working_tree import WorkingTreeGrants

    authorize_internal(request)
    try:
        return {"revoked": WorkingTreeGrants(get_registry()).revoke(project_id, grant_id)}
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity") from exc


@working_tree_router.post("/grants/{grant_id}/verify")
async def verify_working_tree_grant(grant_id: str, request: Request) -> dict:
    """Resolve a helper's grant token to its project and granting user (the web server re-checks access)."""
    from telemetry.working_tree import WorkingTreeGrants

    authorize_internal(request)
    payload = await _read_git_source_json(request)
    grant = WorkingTreeGrants(get_registry()).verify(grant_id, payload.get("token"))
    if grant is None:
        raise HTTPException(401, "The working-tree grant is invalid or revoked.")
    return {"grant": grant}


@working_tree_router.post("/grants/{grant_id}/upload")
async def upload_working_tree(grant_id: str, request: Request) -> dict:
    """Stage one working-tree archive (raw ZIP body) for the grant's project."""
    from telemetry.working_tree import GrantError, WorkingTreeGrants, validate_base_commit

    authorize_internal(request)
    grants = WorkingTreeGrants(get_registry())
    grant = grants.get(grant_id)
    if grant is None or grant["revoked_at"]:
        raise HTTPException(401, "The working-tree grant is invalid or revoked.")
    try:
        base_commit = validate_base_commit(request.headers.get("x-base-commit"))
    except GrantError as exc:
        raise HTTPException(422, str(exc)) from exc
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_ARCHIVE_BYTES:
            raise HTTPException(413, "The working-tree archive exceeds the 64 MiB limit.")
    try:
        result = await run_in_threadpool(SourceService(get_registry(), get_storage()).upload_working_tree,
                                         grant["project_id"], bytes(body), base_commit)
    except SnapshotConflict as exc:
        grants.record_upload(grant_id, "conflict", None)
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        grants.record_upload(grant_id, "rejected", None)
        raise HTTPException(422, str(exc)) from exc
    grants.record_upload(grant_id, result.get("state", "queued"), result.get("revision_id"))
    return {"revision": {key: result.get(key) for key in ("revision_id", "state", "source_kind", "base_commit_sha")}}
