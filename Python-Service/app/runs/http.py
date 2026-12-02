"""Internal listing of background analysis runs (.archcore/runs/analysis-run-store.spec.md clause 12).

The web server checks the user's read access to the project; this layer
requires the internal secret.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from runs.model import STATUSES
from runs.store import default_store
from telemetry.http import authorize_internal

router = APIRouter(prefix="/runs", tags=["Runs"], dependencies=[Depends(authorize_internal)])

_PUBLIC_FIELDS = ("id", "project_id", "revision_id", "base_revision_id", "analysis_type", "trigger", "status",
                  "stage", "percent", "detail", "attempts", "error_code", "error", "result_ref",
                  "cancel_requested", "created_at", "started_at", "finished_at")


@router.get("", summary="List a project's background analysis runs")
def list_runs(project_id: str = Query(..., min_length=1, max_length=200),
              type: str | None = Query(None, max_length=64),
              status: str | None = Query(None),
              limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {', '.join(STATUSES)}")
    runs = default_store().list(project_id=project_id, analysis_type=type, status=status, limit=limit)
    # Owners and concurrency keys stay internal: keys can carry a user key.
    return {"runs": [{field: run.get(field) for field in _PUBLIC_FIELDS} for run in runs]}
