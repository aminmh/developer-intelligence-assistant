"""Owner, severity and due-date policy for new check-ins
(.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T4; rules in .archcore/check-in-calendar/check-in-rules.spec.md).

[assumption] Severity follows the Sentry event count unless a rule sets it; the stored issue summary carries no
Sentry level. Due dates follow the PRD's severity table: critical the same day, high in 2 days; medium 5 and
low 7 days are this module's defaults. A rule's ``due_days`` overrides the table.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable, Iterable

# Lowest event count for each severity, highest first.
SEVERITY_BY_COUNT = (("critical", 1000), ("high", 100), ("medium", 10))
DUE_DAYS = {"critical": 0, "high": 2, "medium": 5, "low": 7}
# Subjects that start syncs on nobody's behalf, such as the web server's scheduler.
SYSTEM_PREFIX = "system:"
DEFAULT_ASSIGN = ("codeowners", "project_owner", "sync_owner")


def severity_for(issue: dict[str, Any]) -> str:
    count = int(issue.get("count") or 0)
    return next((name for name, floor in SEVERITY_BY_COUNT if count >= floor), "low")


def due_at(severity: str, now: datetime | None = None, days: int | None = None) -> str:
    """The end of the UTC day ``days`` (else ``DUE_DAYS[severity]``) days from now."""
    offset = DUE_DAYS[severity] if days is None else days
    day = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date() + timedelta(days=offset)
    return datetime.combine(day, time(23, 59, 59), tzinfo=timezone.utc).isoformat()


def _member(subject: str | None) -> str | None:
    return subject if subject and not subject.startswith(SYSTEM_PREFIX) else None


def assign_owner(order: Iterable[str], *, store: Any, project_id: str, sync_owner: str | None,
                 codeowners_owner: Callable[[], str | None] | None = None) -> str | None:
    """The first assignment source in ``order`` that yields a member; never a system subject (lifecycle 13)."""
    sources: dict[str, Callable[[], str | None]] = {
        "codeowners": codeowners_owner or (lambda: None),
        "project_owner": lambda: store.default_owner(project_id),
        "sync_owner": lambda: sync_owner,
    }
    for source in order:
        owner = _member(sources[source]())
        if owner:
            return owner
    return None


def owner_for(store: Any, project_id: str, sync_owner: str | None) -> str | None:
    """The project's default owner, else the person who started the sync (the default assign order without CODEOWNERS)."""
    return assign_owner(("project_owner", "sync_owner"), store=store, project_id=project_id, sync_owner=sync_owner)
