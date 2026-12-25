"""Rebuild the saved routing corrections with the current embedding provider.

Spec: .archcore/embeddings/route-feedback-rebuild.spec.md. The job is polled like any other embedding rebuild
(routers/embedding_jobs.py).
"""

from __future__ import annotations

import threading
import uuid

from fastapi import APIRouter, HTTPException

from infra.settings import settings

router = APIRouter(tags=["Embeddings"])
_feedback_lock = threading.Lock()


def _run_route_feedback_rebuild(job_id: str) -> None:
    from index.embedding_rebuild import write_status
    from rag.router import rebuild_feedback_collection

    try:
        def report(stage: str, indexed: int, total: int) -> None:
            write_status(job_id, status="running", stage=stage, total=total, indexed=indexed)

        result = rebuild_feedback_collection(progress=report)
        write_status(
            job_id, status="done", stage=result.get("stage", "complete"), total=result["total"],
            indexed=result["indexed"], collection_name=result["collection_name"],
        )
    except Exception as exc:  # noqa: BLE001 — status carries a retryable failure
        write_status(job_id, status="error", stage="error", error=str(exc)[:300])
    finally:
        _feedback_lock.release()


@router.post("/api/embeddings/rebuild-route-feedback")
def rebuild_route_feedback() -> dict:
    if settings.embedding_provider != "cohere":
        raise HTTPException(409, "Select Cohere as the embedding provider before rebuilding")
    if not _feedback_lock.acquire(blocking=False):
        raise HTTPException(409, "A route-feedback rebuild is already running")
    from index.embedding_rebuild import write_status

    job_id = str(uuid.uuid4())
    write_status(job_id, status="queued", stage="queued")
    threading.Thread(target=_run_route_feedback_rebuild, args=(job_id,), daemon=True).start()
    return {"success": True, "job_id": job_id, "status": "queued"}
