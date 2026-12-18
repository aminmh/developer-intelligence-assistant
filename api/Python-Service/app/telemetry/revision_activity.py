"""Which revision of a project is sending traces: the answer to "which revision did I set Runtime up with?".

A project can hold many indexed revisions, but the application reports under the one named in its
``INDEXER_REVISION_ID``. Runtime lists the revisions the registry knows; this adds, per revision, when the last
server span arrived and how many there were in the last 30 days, so the picker can mark the revision that is
actually receiving traces and point to it when another one is selected.
"""

from __future__ import annotations

import re
import time
from typing import Any

WINDOW_DAYS = 30
CACHE_SECONDS = 20.0
_PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_REVISION_ID = re.compile(r"^rev_[0-9a-f]{32}$")
_cache: dict[tuple[str, ...], tuple[float, dict[tuple[str, str], dict[str, Any]]]] = {}


def _runtime(runtime: Any) -> Any:
    if runtime is not None:
        return runtime
    from telemetry.runtime import ClickHouseRuntime

    return ClickHouseRuntime()


def revision_activity(project_ids: list[str], *, runtime: Any = None, now: float | None = None) -> dict[tuple[str, str], dict[str, Any]]:
    """``{(project_id, revision_id): {"last_span_at": ISO time, "server_spans": count}}``; empty when unreadable.

    Telemetry being down must never break the project list, so every failure answers with no activity.
    """
    ids = sorted({value for value in project_ids if _PROJECT_ID.fullmatch(value or "")})
    if not ids:
        return {}
    clock = time.monotonic() if now is None else now
    key = tuple(ids)
    cached = _cache.get(key)
    if cached and clock - cached[0] < CACHE_SECONDS and runtime is None:
        return cached[1]
    try:
        runtime = _runtime(runtime)
        if not runtime.configured:
            return {}
        table = f"`{runtime.database}`.`{runtime.table}`"
        quoted = ", ".join(f"'{value}'" for value in ids)      # each ID matched the pattern above
        rows = runtime.unscoped_rows(
            "SELECT ProjectId AS project_id, RevisionId AS revision_id, "
            "toString(max(Timestamp), 'UTC') AS last_span_at, count() AS server_spans "
            f"FROM {table} WHERE ProjectId IN ({quoted}) AND Eligible AND SpanKind = 'Server' "
            f"AND Timestamp >= now() - INTERVAL {WINDOW_DAYS} DAY GROUP BY ProjectId, RevisionId LIMIT 5000")
    except Exception:  # noqa: BLE001 - the inventory stays usable without activity
        return {}
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        project, revision, last = row.get("project_id"), row.get("revision_id"), row.get("last_span_at")
        if not (isinstance(project, str) and isinstance(revision, str) and _REVISION_ID.fullmatch(revision) and isinstance(last, str)):
            continue
        result[(project, revision)] = {"last_span_at": last.replace(" ", "T").split(".")[0] + "Z", "server_spans": int(row.get("server_spans") or 0)}
    if runtime is not None:
        _cache[key] = (clock, result)
    return result


def with_activity(projects: list[dict], *, runtime: Any = None) -> list[dict]:
    """The registry's project records, each revision with its ``telemetry`` activity (null when it sent nothing)."""
    activity = revision_activity([str(item.get("project_id") or "") for item in projects if item.get("revision_id")], runtime=runtime)
    return [{**item, "telemetry": activity.get((item.get("project_id"), item.get("revision_id")))} if item.get("revision_id") else item
            for item in projects]


def unindexed_revisions(projects: list[dict], *, runtime: Any = None) -> list[dict]:
    """Revisions that sent traces but that the registry does not know: removed, or never indexed.

    This is the case behind "Runtime shows nothing": the application's ``INDEXER_REVISION_ID`` names a revision that
    is not indexed (any more), so no revision in the picker can match its traces. Newest first.
    """
    known = {(str(item.get("project_id")), str(item.get("revision_id"))) for item in projects if item.get("revision_id")}
    project_ids = sorted({str(item.get("project_id") or "") for item in projects if item.get("revision_id")})
    activity = revision_activity(project_ids, runtime=runtime)
    rows = [{"project_id": project, "revision_id": revision, **info} for (project, revision), info in activity.items() if (project, revision) not in known]
    return sorted(rows, key=lambda row: row["last_span_at"], reverse=True)
