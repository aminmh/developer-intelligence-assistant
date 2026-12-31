"""Work on one indexed revision from the Knowledge base: remove, re-index, cancel, continue and progress.

The paths start with ``/code-quality`` because the web server has always called them there.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from index.revision_removal import RevisionBusy, RevisionStorageUnavailable, remove_revision
from infra.internal_auth import authorize_user
from telemetry.snapshot import source_reference, validate_project_id, validate_revision_id

router = APIRouter(prefix="/code-quality", tags=["Code quality assessment"])
logger = logging.getLogger(__name__)


@router.delete("/projects/{project_id}/revisions/{revision_id}")
async def delete_revision(project_id: str, revision_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if not await run_in_threadpool(remove_revision, project_id, revision_id):
            raise HTTPException(404, "Project revision was not found.")
        return {"deleted": True}
    except HTTPException:
        raise
    except RevisionBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except RevisionStorageUnavailable as exc:
        logger.warning("revision_removal_storage_unavailable project=%s revision=%s error_type=%s", project_id, revision_id, type(exc.__cause__).__name__)
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    except Exception as exc:
        logger.exception("revision_removal_failed project=%s revision=%s", project_id, revision_id)
        raise HTTPException(503, "Revision removal is incomplete. Check storage availability and retry removal.") from exc


@router.post("/projects/{project_id}/revisions/{revision_id}/reindex")
async def reindex_revision(project_id: str, revision_id: str, request: Request) -> dict:
    """Rebuild a Git revision's vectors and graph from its stored source archive."""
    from telemetry.registry import default_registry

    authorize_user(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    registry = default_registry()
    item = await run_in_threadpool(registry.get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    outcome = await run_in_threadpool(registry.queue_reindex, project_id, source_reference(item))
    if outcome == "missing":
        raise HTTPException(409, "Only a Git revision with a stored source archive can be re-indexed.")
    if outcome == "busy":
        raise HTTPException(409, "This revision is already being indexed.")
    return {"queued": True, "revision_id": revision_id}


@router.post("/projects/{project_id}/revisions/{revision_id}/cancel-index")
async def cancel_revision_index(project_id: str, revision_id: str, request: Request) -> dict:
    """Stop a revision's unfinished index job. A running job stops at its next checkpoint."""
    from telemetry.registry import default_registry
    from telemetry.snapshot import Snapshot
    from index.job_status import cancel_for_collection

    authorize_user(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    registry = default_registry()
    item = await run_in_threadpool(registry.get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    # An uploaded archive indexes in its own thread, found through the collection its status file names.
    upload_stopped = await run_in_threadpool(
        cancel_for_collection, Snapshot.from_row(project_id, item).collection)
    queued_stopped = await run_in_threadpool(registry.cancel_index, project_id, source_reference(item))
    if not (upload_stopped or queued_stopped):
        raise HTTPException(409, "This revision is not being indexed.")
    return {"cancelled": True, "revision_id": revision_id}


@router.post("/projects/{project_id}/revisions/{revision_id}/continue-index")
async def continue_revision_index(project_id: str, revision_id: str, request: Request) -> dict:
    """Go on with the background stages that a user stopped, or that waited for an embedding model."""
    from telemetry.registry import default_registry

    authorize_user(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    registry = default_registry()
    item = await run_in_threadpool(registry.get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    if not await run_in_threadpool(registry.continue_index, project_id, source_reference(item)):
        raise HTTPException(409, "Nothing is left to continue for this revision.")
    return {"continued": True, "revision_id": revision_id}


@router.get("/projects/{project_id}/revisions/{revision_id}/index-progress")
async def revision_index_progress(project_id: str, revision_id: str, request: Request) -> dict:
    """Stage and overall percent of a revision's running index job, for the progress bar."""
    from telemetry.registry import default_registry

    authorize_user(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    registry = default_registry()
    item = await run_in_threadpool(registry.get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    return await run_in_threadpool(registry.index_progress, project_id, source_reference(item))


@router.get("/projects/{project_id}/revisions/{revision_id}/graph-gaps")
async def revision_graph_gaps(project_id: str, revision_id: str, request: Request) -> dict:
    """Where the revision's code graph is thin, per language, and calls seen running that it does not have
    (@.archcore/graph-gaps/graph-gaps.spec.md, clauses 13-18)."""
    from telemetry.registry import default_registry

    authorize_user(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    item = await run_in_threadpool(default_registry().get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    if item.get("state") != "ready":
        raise HTTPException(409, "The revision is not indexed yet.")

    def read() -> dict:
        from index.graph_gaps import load, with_leads
        from inspection.impact_service import _collection, _graph_query, _relative, _source_root

        root = _source_root(project_id, revision_id)
        leads = _graph_query().runtime_leads(_collection(project_id, item))
        return {"project_id": project_id, "revision_id": revision_id,
                **with_leads(load(item.get("source_archive_sha256")), leads, lambda path: _relative(path, root))}

    return await run_in_threadpool(read)
