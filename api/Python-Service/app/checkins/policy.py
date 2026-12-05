"""Owner, severity and due-date policy for new check-ins
(.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T4).

[assumption] Severity follows the Sentry event count until rules (Phase 4) can set it; the stored issue
summary carries no Sentry level. Due dates follow the PRD's severity table: critical the same day,
high in 2 days; medium 5 and low 7 days are this module's defaults.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any

# Lowest event count for each severity, highest first.
SEVERITY_BY_COUNT = (("critical", 1000), ("high", 100), ("medium", 10))
DUE_DAYS = {"critical": 0, "high": 2, "medium": 5, "low": 7}
# Subjects that start syncs on nobody's behalf, such as the web server's scheduler.
SYSTEM_PREFIX = "system:"


def severity_for(issue: dict[str, Any]) -> str:
    count = int(issue.get("count") or 0)
    return next((name for name, floor in SEVERITY_BY_COUNT if count >= floor), "low")


def due_at(severity: str, now: datetime | None = None) -> str:
    """The end of the UTC day that is ``DUE_DAYS[severity]`` days from now."""
    day = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date() + timedelta(days=DUE_DAYS[severity])
    return datetime.combine(day, time(23, 59, 59), tzinfo=timezone.utc).isoformat()


def owner_for(store: Any, project_id: str, sync_owner: str | None) -> str | None:
    """The project's default owner, else the person who started the sync; never a system subject."""
    default = store.default_owner(project_id)
    if default:
        return default
    if sync_owner and not sync_owner.startswith(SYSTEM_PREFIX):
        return sync_owner
    return None
