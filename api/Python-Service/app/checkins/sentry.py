"""Check-ins derived from synced Sentry issue summaries
(.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T2).

One check-in per project and Sentry issue (fingerprint ``sentry:<issue id>``). Evidence is the stored
issue summary and its permalink, never an event payload
(.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).
"""
from __future__ import annotations

from typing import Any, Iterable

from checkins.policy import due_at, owner_for, severity_for
from checkins.store import CheckInStore, parse_time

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


def seen_since(issue: dict[str, Any], moment: str | None) -> bool:
    """True when Sentry last saw the issue after ``moment`` (an event arrived since then)."""
    if not moment or not issue.get("last_seen"):
        return False
    try:
        return parse_time(issue["last_seen"]) > parse_time(moment)
    except ValueError:
        return False


def derive_from_sentry(project_id: str, issues: Iterable[dict[str, Any]], store: CheckInStore, *,
                       owner_sub: str | None = None) -> dict[str, int]:
    """Create a check-in for each new issue, refresh the evidence of known ones, and reopen a resolved
    check-in whose issue recurred after it was resolved. A dismissed check-in stays dismissed.

    ``owner_sub`` is the subject that started the sync; the owner policy decides whether it owns new items.
    """
    counts = {"created": 0, "updated": 0, "reopened": 0}
    owner = owner_for(store, project_id, owner_sub)
    for issue in issues:
        key = fingerprint(issue["issue_id"])
        existing = store.find(project_id, key)
        if existing is None:
            severity = severity_for(issue)
            store.create(project_id, key, title=title(issue), kind="reactive", source="sentry", severity=severity,
                         evidence=evidence(issue), actor=ACTOR, owner_sub=owner, due_at=due_at(severity))
            counts["created"] += 1
            continue
        store.update(existing["id"], title=title(issue), evidence=evidence(issue), actor=ACTOR)
        if existing["status"] == "resolved" and seen_since(issue, existing["status_at"]):
            store.transition(existing["id"], "open", actor=ACTOR, reason="new_events")
            counts["reopened"] += 1
        else:
            counts["updated"] += 1
    return counts
