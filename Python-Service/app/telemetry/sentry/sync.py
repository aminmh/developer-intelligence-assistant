"""One Sentry error sync for one project, recorded as a ``sentry_sync`` run
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 4–19, F1–F3)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable
from uuid import uuid4

from runs.model import SENTRY_SYNC
from runs.store import RunStore
from telemetry.sentry.client import SentryClient, SentryRateLimited
from telemetry.sentry.connection import SentryConnectionStore, SentryError
from telemetry.sentry.errors import summarize
from telemetry.sentry.resolve import SymbolIndex, resolve_revision
from telemetry.sentry.store import SentryIssueStore, write_exception_vectors, write_symbol_errors

logger = logging.getLogger(__name__)


def _definitions(project_id: str, revision: dict[str, Any]) -> list[dict[str, Any]]:
    from telemetry.runtime import snapshot_definitions
    from telemetry.snapshot import runtime_reference

    reference = runtime_reference(project_id, revision)
    return snapshot_definitions(project_id, reference) if reference else []


def _symbol_collection(project_id: str, revision: dict[str, Any]) -> str:
    from telemetry.snapshot import Snapshot

    return "sym_" + Snapshot.from_row(project_id, revision).collection


@dataclass
class SyncDeps:
    """Seams for tests; production uses the defaults."""
    connections: SentryConnectionStore = field(default_factory=SentryConnectionStore)
    issues: SentryIssueStore = field(default_factory=SentryIssueStore)
    runs: RunStore | None = None
    registry: Any = None
    client: Callable[[str, str], SentryClient] = SentryClient
    definitions: Callable[[str, dict[str, Any]], list[dict[str, Any]]] = _definitions
    symbol_collection: Callable[[str, dict[str, Any]], str] = _symbol_collection
    write_vectors: Callable[..., int] = write_exception_vectors
    write_symbols: Callable[..., int] = write_symbol_errors

    def __post_init__(self) -> None:
        if self.runs is None:
            self.runs = RunStore(self.issues.path.with_name("runs.sqlite"))
        if self.registry is None:
            from telemetry.registry import default_registry

            self.registry = default_registry()


def claim_sync(project_id: str, deps: SyncDeps, *, trigger: str = "manual", owner_sub: str | None = None) -> str:
    """Claim the project's ``sentry_sync`` run; one at a time per project (clause 18). Raises ``RunBusy``."""
    run_id = "ss_" + uuid4().hex
    deps.runs.claim(run_id, SENTRY_SYNC, project_id, limits=[(f"sentry:{project_id}", 1)],
                    trigger=trigger, owner_sub=owner_sub)
    return run_id


def run_sync(project_id: str, token: str, run_id: str, deps: SyncDeps) -> dict[str, Any]:
    """Import new or changed unresolved issues, then refresh vectors and symbol properties."""
    connection = deps.connections.get(project_id)
    if connection is None:
        deps.runs.finish(run_id, "failed", error="Connect a Sentry project first.", error_code="sentry_not_connected")
        return {"status": "failed", "error_code": "sentry_not_connected"}
    client = deps.client(connection["base_url"], token)
    cursor = deps.issues.cursor(project_id)
    revisions: dict[str, dict[str, Any]] = {}
    indexes: dict[str, SymbolIndex | None] = {}
    stored: dict[str, set[str]] = {}  # revision id -> issue ids stored by this sync
    newest: str | None = None
    result: dict[str, Any] = {"stored": 0, "skipped": 0, "unresolved_frames": 0, "release_unmatched": 0}
    status, error, error_code = "succeeded", None, None
    try:
        for issue in client.issues(connection["organization"], connection["sentry_project"], since=cursor):
            try:
                event = client.latest_event(connection["organization"], issue["id"])
            except SentryError as exc:
                if exc.code in ("sentry_credentials", "sentry_rate_limited"):
                    raise
                result["skipped"] += 1  # F3
                continue
            summary = summarize(issue, event)
            if not summary["issue_id"]:
                result["skipped"] += 1
                continue
            revision, unmatched = resolve_revision(deps.registry, project_id, summary["release"],
                                                   summary["release_commit"])
            revision_id = (revision or {}).get("revision_id")
            if revision_id and revision_id not in indexes:
                revisions[revision_id] = revision
                try:
                    indexes[revision_id] = SymbolIndex(deps.definitions(project_id, revision))
                except Exception:  # noqa: BLE001 — F2: store the issue, frames stay unresolved
                    logger.warning("sentry_definitions_unavailable project=%s", project_id, exc_info=True)
                    indexes[revision_id] = None
            index = indexes.get(revision_id or "")
            summary["frames"] = [index.resolve(f) if index else {**f, "symbol_id": None, "unresolved": True}
                                 for f in summary["frames"]]
            result["unresolved_frames"] += sum(1 for f in summary["frames"] if f["unresolved"])
            result["release_unmatched"] += int(unmatched)
            deps.issues.upsert(project_id, summary, revision_id, unmatched)
            stored.setdefault(revision_id or "", set()).add(summary["issue_id"])
            if summary["last_seen"] and (newest is None or summary["last_seen"] > newest):
                newest = summary["last_seen"]
    except SentryRateLimited as exc:
        error, error_code = str(exc), exc.code  # clause 4: keep what was stored, keep the cursor
    except SentryError as exc:
        status, error, error_code = "failed", str(exc), exc.code  # F1 and other refusals
    result["stored"] = sum(len(ids) for ids in stored.values())
    deps.runs.progress(run_id, stage="symbols", percent=90, detail=f"{result['stored']} issues stored")

    # Clause 19: the cursor moves only when the whole listing was read and stored.
    if status == "succeeded" and error_code is None and client.listing_complete and newest:
        deps.issues.set_cursor(project_id, newest)

    for revision_id in sorted(r for r in stored if r):
        revision = revisions[revision_id]
        issues = deps.issues.issues(project_id, revision_id=revision_id, limit=1000)
        try:
            deps.write_vectors(project_id, [i for i in issues if i["issue_id"] in stored[revision_id]], revisions)
        except Exception:  # noqa: BLE001 — vectors are retried on the next sync
            logger.warning("sentry_vectors_failed project=%s", project_id, exc_info=True)
            result["vectors_failed"] = True
        try:
            deps.write_symbols(deps.symbol_collection(project_id, revision),
                               deps.issues.symbol_errors(project_id, revision_id))
        except Exception:  # noqa: BLE001 — F2
            logger.warning("sentry_symbols_failed project=%s", project_id, exc_info=True)
            result["symbols_failed"] = True
    deps.runs.finish(run_id, status, error=error, error_code=error_code)
    return {"status": status, "error_code": error_code, "error": error, **result}
