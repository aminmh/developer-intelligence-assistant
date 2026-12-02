"""HTTP surface for the inspection package (/api/inspect/*).

Endpoints are thin stateless facades over InspectionService. Query params
carry the ``collection`` of a revision's symbol graph (``sym_snapshot_<key>``,
as listed by ``/projects``). A bare project ``stem`` is no longer turned into a
collection: filename-keyed graphs are retired
(.archcore/knowledge-base/project-scoped-graph-identity.spec.md clause 14).

Tier-2/3 file reads accept absolute paths — intended for agent/orchestrator
use on already-extracted workspaces. Every failure surfaces as an explicit
HTTP 4xx/5xx JSON, never a silent partial answer.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from inspection.service import InspectionService, inspection_service

router = APIRouter(prefix="/api/inspect", tags=["Inspection"])


def _service() -> InspectionService:
    return inspection_service()


def _body(payload: dict, *keys: str) -> tuple:
    """Extract required string keys or raise 400."""
    missing = [k for k in keys if not isinstance(payload.get(k), str) or not payload.get(k)]
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing or invalid: {', '.join(missing)}")
    return tuple(payload[k] for k in keys)


def _collection(payload: dict) -> str:
    collection = payload.get("collection")
    if isinstance(collection, str) and collection:
        return collection
    if payload.get("stem"):
        raise HTTPException(status_code=400, detail="Symbol graphs are addressed by revision collection, not by stem")
    raise HTTPException(status_code=400, detail="Missing or invalid: collection")


@router.post("/index", summary="Build the symbol graph of one registered project revision")
def inspect_index(payload: dict) -> dict[str, Any]:
    project_dir, project_id, revision_id = _body(payload, "project_dir", "project_id", "revision_id")
    snapshot = _revision_snapshot(project_id, revision_id)
    exclude = payload.get("exclude")
    excludes = (
        [e for e in exclude if isinstance(e, str) and e]
        if isinstance(exclude, list)
        else None
    )
    return _service().index(project_dir, snapshot.key, exclude=excludes, snapshot=snapshot)


def _revision_snapshot(project_id: str, revision_id: str):
    """The registered revision a symbol graph is built for (spec clause 8)."""
    from telemetry.registry import default_registry
    from telemetry.snapshot import Snapshot

    try:
        row = default_registry().get_by_revision_id(project_id, revision_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not row:
        raise HTTPException(status_code=404, detail="Unknown project revision")
    return Snapshot.from_row(project_id, row)


@router.post("/skeleton", summary="Tier-2 API surface of one file (no bodies)")
def inspect_skeleton(payload: dict) -> dict[str, Any]:
    (file_path,) = _body(payload, "file")
    return _service().skeleton(file_path)


@router.post("/attributes", summary="Tier-3 attributes + docblock tags of a file")
def inspect_attributes(payload: dict) -> list[dict[str, Any]]:
    (file_path,) = _body(payload, "file")
    class_name = payload.get("class")
    return _service().attributes(file_path, class_name if isinstance(class_name, str) else None)


@router.post("/method", summary="Tier-3 exact single-method source")
def inspect_method(payload: dict) -> dict[str, Any]:
    file_path, method = _body(payload, "file", "method")
    found = _service().method(file_path, method)
    if found is None:
        raise HTTPException(status_code=404, detail=f"Method {method} not found in {file_path}")
    return found


@router.post("/symbol", summary="Tier-4 resolve a symbol (fqn first, then by name)")
def inspect_symbol(payload: dict) -> list[dict[str, Any]]:
    collection = _collection(payload)
    (symbol,) = _body(payload, "symbol")
    return _service().resolve_symbol(collection, symbol)


@router.get("/projects", summary="List indexed symbol projects")
def inspect_projects() -> list[dict[str, Any]]:
    return _service().list_projects()


@router.get("/definitions", summary="List extracted definitions")
def inspect_definitions(
    stem: str | None = None,
    collection: str | None = None,
    search: str = "",
    kind: str = "",
    file: str = "",
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    payload = {"stem": stem, "collection": collection}
    resolved = _collection(payload)
    return _service().list_definitions(
        resolved,
        search=search,
        kind=kind,
        file=file,
        offset=offset,
        limit=limit,
    )


@router.post("/implementations", summary="Tier-4 concrete implementations of a type")
def inspect_implementations(payload: dict) -> list[dict[str, Any]]:
    collection = _collection(payload)
    (fqn,) = _body(payload, "fqn")
    return _service().find_implementations(collection, fqn)


@router.post("/references", summary="Tier-4 use-sites of a symbol")
def inspect_references(payload: dict) -> list[dict[str, Any]]:
    collection = _collection(payload)
    (fqn,) = _body(payload, "fqn")
    return _service().find_references(collection, fqn)


@router.post("/call-hierarchy", summary="Tier-4 callees + callers of a method")
def inspect_call_hierarchy(payload: dict) -> dict[str, Any]:
    collection = _collection(payload)
    (fqn,) = _body(payload, "fqn")
    return _service().call_hierarchy(collection, fqn)
