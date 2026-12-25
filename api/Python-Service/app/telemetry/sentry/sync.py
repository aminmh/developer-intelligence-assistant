"""One Sentry error sync for one project, recorded as a ``sentry_sync`` run
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 4–19, F1–F3)."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable
from uuid import uuid4

from runs.model import SENTRY_SYNC
from runs.store import RunStore
from telemetry.sentry.client import SentryClient, SentryRateLimited
from telemetry.sentry.connection import SentryConnectionStore, SentryError
from telemetry.sentry.errors import summarize
from telemetry.sentry.resolve import SymbolIndex, resolve_revision
from telemetry.sentry.spans import HandlerIndex
from telemetry.sentry.store import SentryIssueStore, write_exception_vectors, write_symbol_errors

logger = logging.getLogger(__name__)


def _definitions(project_id: str, revision: dict[str, Any]) -> list[dict[str, Any]]:
    from inspection.revisions import snapshot_definitions
    from telemetry.snapshot import runtime_reference

    reference = runtime_reference(project_id, revision)
    return snapshot_definitions(project_id, reference) if reference else []


def _routes(project_id: str, revision: dict[str, Any]) -> list[dict[str, Any]]:
    from projects.backend_routes import routes_for_revision

    return routes_for_revision(project_id, revision["revision_id"]).get("routes") or []


_TRANSACTION = re.compile(r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(\S.*)$")
_GUESS_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def handler_for_transaction(handlers: HandlerIndex, transaction: str) -> str | None:
    """The controller symbol behind a request name: ``GET /api/x``, a bare path or a controller action."""
    found = _TRANSACTION.match(transaction.strip())
    if found:
        return handlers.handler(found.group(1), found.group(2), transaction) or handlers.named(found.group(2))
    if transaction.startswith("/"):  # no method named: the first route with that path
        return next((symbol for method in _GUESS_METHODS if (symbol := handlers.handler(method, transaction))), None)
    if "\\" in transaction and ("::" in transaction or "@" in transaction):  # a controller action names its handler
        return handlers.handler("ANY", "", transaction)
    return handlers.named(transaction)  # a Symfony route name; a console command or a custom name matches nothing


def _span_writer():
    from telemetry.sentry.spans import SpanWriter

    return SpanWriter()


def _symbol_collection(project_id: str, revision: dict[str, Any]) -> str:
    from telemetry.snapshot import Snapshot

    return "sym_" + Snapshot.from_row(project_id, revision).collection


def _derive_checkins(project_id: str, issues: list[dict[str, Any]], store: Any, *,
                     owner_sub: str | None = None, codeowners: Callable[[dict[str, Any]], str | None] | None = None,
                     ) -> dict[str, int]:
    from checkins.sentry import derive_from_sentry

    return derive_from_sentry(project_id, issues, store, owner_sub=owner_sub, codeowners=codeowners)


def _route_summary(project_id: str, revision_id: str) -> list[dict[str, Any]]:
    from checkins.latency import runtime_route_summary

    return runtime_route_summary(project_id, revision_id)


def _snapshot_archive(key: str) -> bytes:
    from index.storage import get_storage

    return get_storage().get_snapshot_archive(key)


def _verify_checkins(project_id: str, issues: dict[str, dict[str, Any]], store: Any, *, complete: bool,
                     quiet_hours: float) -> dict[str, int]:
    from checkins.verification import verify_sentry

    return verify_sentry(project_id, store, issues, complete=complete, quiet_hours=quiet_hours)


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
    routes: Callable[[str, dict[str, Any]], list[dict[str, Any]]] = _routes
    span_writer: Callable[[], Any] = _span_writer
    traces: bool = True
    checkins: Any = None  # CheckInStore beside the issue store by default
    derive_checkins: Callable[..., dict[str, int]] = _derive_checkins
    verify_checkins: Callable[..., dict[str, int]] = _verify_checkins
    checkin_quiet_hours: float = 72.0
    archive_loader: Callable[[str], bytes] = _snapshot_archive  # snapshot ZIPs, for CODEOWNERS
    route_summary: Callable[[str, str], list[dict[str, Any]]] = _route_summary  # route p95 per revision

    def __post_init__(self) -> None:
        if self.runs is None:
            self.runs = RunStore(self.issues.path.with_name("runs.sqlite"))
        if self.checkins is None:
            from checkins.store import CheckInStore

            self.checkins = CheckInStore(self.issues.path.with_name("checkins.sqlite"))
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
    handler_indexes: dict[str, HandlerIndex | None] = {}  # one route index per revision, built when first needed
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
            if summary.get("transaction") and not summary["frames"] and revision:
                # A slow query has no stack: the request it ran in leads to the code (spans.HandlerIndex).
                if revision_id not in handler_indexes:
                    try:
                        handler_indexes[revision_id] = HandlerIndex(deps.routes(project_id, revision))
                    except Exception:  # noqa: BLE001 — the issue is stored without a handler
                        logger.warning("sentry_routes_unavailable project=%s", project_id, exc_info=True)
                        handler_indexes[revision_id] = None
                handlers = handler_indexes[revision_id]
                summary["handler_symbol_id"] = handler_for_transaction(handlers, summary["transaction"]) if handlers else None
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

    # Check-ins follow a successful sync only; a failed sync changes none. Their errors never fail the sync.
    if status == "succeeded":
        stored_ids = set().union(*stored.values()) if stored else set()
        try:
            known = {i["issue_id"]: i for i in deps.issues.issues(project_id, limit=1000)}
            synced = [issue for issue_id, issue in known.items() if issue_id in stored_ids]
            from checkins.codeowners import codeowners_resolver

            owner_sub = deps.runs.get(run_id).get("owner_sub")
            codeowners = codeowners_resolver(project_id, deps.checkins, registry=deps.registry,
                                             archive_loader=deps.archive_loader)
            result["checkins"] = deps.derive_checkins(project_id, synced, deps.checkins, owner_sub=owner_sub,
                                                      codeowners=codeowners)
            complete = error_code is None and bool(client.listing_complete)
            result["verification"] = deps.verify_checkins(project_id, known, deps.checkins, complete=complete,
                                                           quiet_hours=deps.checkin_quiet_hours)
        except Exception:  # noqa: BLE001 — check-ins are refreshed on the next sync
            logger.warning("sentry_checkins_failed project=%s", project_id, exc_info=True)
            result["checkins_failed"] = True
        try:
            _latency_check(project_id, deps, run_id, result)
        except Exception:  # noqa: BLE001 — check-in-rules F4-F5: no check-in changes, the sync keeps its status
            logger.warning("sentry_checkin_latency_failed project=%s", project_id, exc_info=True)
            result["latency_failed"] = True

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
    if status == "succeeded" and error_code is None and deps.traces:
        deps.runs.progress(run_id, stage="traces", percent=92)
        try:
            result["traces"] = sync_traces(project_id, connection, client, deps)
        except SentryRateLimited as exc:
            error, error_code = str(exc), exc.code
        except Exception as exc:  # noqa: BLE001 — F4: errors stay imported; traces retry next sync
            logger.warning("sentry_traces_failed project=%s", project_id, exc_info=True)
            result["traces"] = {"error": str(exc)[:300]}
            error, error_code = f"Traces could not be imported: {str(exc)[:200]}", "sentry_traces_failed"
        traces = result.get("traces") or {}
        if "stored" in traces:
            deps.runs.progress(run_id, detail=f"{result['stored']} issues, {traces['stored']} traces stored")
    deps.runs.finish(run_id, status, error=error, error_code=error_code)
    return {"status": status, "error_code": error_code, "error": error, **result}


def sync_traces(project_id: str, connection: dict[str, Any], client: SentryClient, deps: SyncDeps) -> dict[str, Any]:
    """Import new server traces as span rows (clauses 20–29). Raises when the span table is unusable (F4)."""
    from telemetry.sentry.spans import HandlerIndex, hour_of, trace_rows

    writer = deps.span_writer()
    cursor = deps.issues.trace_cursor(project_id)
    revisions: dict[str, tuple[dict[str, Any], bool]] = {}
    contexts: dict[str, tuple[SymbolIndex | None, HandlerIndex | None]] = {}
    result = {"stored": 0, "spans": 0, "skipped": 0, "already_imported": 0, "collector_hours": 0, "release_unmatched": 0}
    advance_to, contiguous = None, True
    rate = connection.get("traces_sample_rate")
    try:
        for row in client.transactions(connection["organization"], connection["sentry_project"], since=cursor):
            trace_id, seen = str(row.get("trace") or "").lower(), str(row.get("timestamp") or "")
            release = str(row.get("release") or "") or None
            if release not in revisions:
                revisions[release] = resolve_revision(deps.registry, project_id, release, None)
            revision, unmatched = revisions[release]
            if revision is None:
                result["skipped"] += 1
                contiguous = False
                continue
            revision_id = revision["revision_id"]
            if revision_id not in contexts:
                try:
                    symbols = SymbolIndex(deps.definitions(project_id, revision))
                except Exception:  # noqa: BLE001 — spans keep their routes and tables without method links
                    symbols = None
                try:
                    handlers = HandlerIndex(deps.routes(project_id, revision))
                except Exception:  # noqa: BLE001 — route-level evidence without handlers
                    handlers = None
                contexts[revision_id] = (symbols, handlers)
            if trace_id and trace_id in writer.imported_traces(project_id, revision_id, [trace_id]):
                result["already_imported"] += 1
            else:
                try:
                    tree = client.trace(connection["organization"], trace_id)
                except SentryError as exc:
                    if exc.code in ("sentry_credentials", "sentry_rate_limited"):
                        raise
                    result["skipped"] += 1
                    contiguous = False
                    continue
                symbols, handlers = contexts[revision_id]
                rows = trace_rows(tree, trace_id=trace_id, project_id=project_id, revision=revision, symbols=symbols,
                                  handlers=handlers, sample_rate=rate)
                if rows:
                    ordered = sorted(hour_of(r) for r in rows)
                    busy = writer.collector_hours(project_id, revision_id, ordered[0], ordered[-1])
                    kept = [r for r in rows if hour_of(r) not in busy]  # clause 27
                    result["collector_hours"] += len(rows) - len(kept)
                    result["spans"] += writer.write(kept)
                result["stored"] += 1
                result["release_unmatched"] += int(unmatched)
            if contiguous and seen:
                advance_to = seen
    finally:
        # Clause 28: every transaction up to here had its trace stored, even when a rate limit cut the sync short.
        if advance_to:
            deps.issues.set_trace_cursor(project_id, advance_to)
    return result


def _latency_check(project_id: str, deps: SyncDeps, run_id: str, result: dict[str, Any]) -> None:
    """Trend check-ins from route p95 changes, only when the project enables a route rule (check-in-rules 15-18)."""
    from checkins.latency import compare_routes, derive_latency
    from checkins.rules import RuleStore

    rules = RuleStore(deps.checkins.path).rules(project_id)
    if not any(rule.get("enabled") and rule["when"]["event"] == "route_p95_regression" for rule in rules):
        return
    comparison = compare_routes(project_id, deps.registry.project_revisions(project_id), deps.route_summary)
    result["latency"] = derive_latency(project_id, deps.checkins, rules, comparison,
                                       sync_owner=deps.runs.get(run_id).get("owner_sub"))
