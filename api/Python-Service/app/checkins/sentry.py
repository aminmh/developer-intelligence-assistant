"""Check-ins derived from synced Sentry issue summaries
(.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T2).

One check-in per project and Sentry issue (fingerprint ``sentry:<issue id>``). Evidence is the stored
issue summary and its permalink, never an event payload
(.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).
"""
from __future__ import annotations

from typing import Any, Iterable

from checkins.store import CheckInStore

ACTOR = "sentry"
_EVIDENCE_FIELDS = ("issue_id", "exception_type", "count", "first_seen", "last_seen", "permalink", "symbol_id",
                    "release", "environment", "revision_id")


def fingerprint(issue_id: str) -> str:
    return f"sentry:{issue_id}"


def evidence(issue: dict[str, Any]) -> dict[str, Any]:
    return {key: issue.get(key) for key in _EVIDENCE_FIELDS}


def title(issue: dict[str, Any]) -> str:
    message = (issue.get("normalized_message") or "").strip()
    return f"{issue['exception_type']}: {message}"[:300] if message else str(issue["exception_type"])[:300]


def derive_from_sentry(project_id: str, issues: Iterable[dict[str, Any]], store: CheckInStore) -> dict[str, int]:
    """Create a check-in for each new issue and refresh the evidence of known ones."""
    counts = {"created": 0, "updated": 0, "reopened": 0}
    for issue in issues:
        key = fingerprint(issue["issue_id"])
        existing = store.find(project_id, key)
        if existing is None:
            store.create(project_id, key, title=title(issue), kind="reactive", source="sentry", severity="medium",
                         evidence=evidence(issue), actor=ACTOR)
            counts["created"] += 1
            continue
        store.update(existing["id"], title=title(issue), evidence=evidence(issue), actor=ACTOR)
        counts["updated"] += 1
    return counts
