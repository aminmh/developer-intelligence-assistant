"""Verification of Sentry check-ins marked done (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T5).

A check-in awaiting verification reopens when its Sentry issue has an event after the done mark, and
resolves once the quiet window has passed with none. The sync imports unresolved issues only, so "no
newer last-seen time in the issue store" is the signal that the problem stayed fixed.

Resolving needs a complete issue listing: a partial or rate-limited sync could have missed the event that
would keep the check-in open. A newer event reopens on any successful sync, since it is proof on its own.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from checkins.sentry import ACTOR, seen_since
from checkins.store import CheckInStore, parse_time

# [assumption] The PRD's open question puts 72 hours as the default window for exceptions.
QUIET_WINDOW_HOURS = 72.0


def verify_sentry(project_id: str, store: CheckInStore, issues: dict[str, dict[str, Any]], *, complete: bool,
                  now: datetime | None = None, quiet_hours: float = QUIET_WINDOW_HOURS) -> dict[str, int]:
    """Reopen or resolve the project's Sentry check-ins awaiting verification.

    ``issues`` maps a Sentry issue id to its stored summary; ``complete`` says whether this sync read the
    whole issue listing.
    """
    moment = now or datetime.now(timezone.utc)
    counts = {"resolved": 0, "reopened": 0, "waiting": 0}
    for check_in in store.list(project_id=project_id, status="awaiting_verification", limit=1000):
        if check_in["source"] != "sentry" or not check_in["done_at"]:
            continue
        issue = issues.get(str(check_in["evidence"].get("issue_id")))
        if issue and seen_since(issue, check_in["done_at"]):
            store.transition(check_in["id"], "open", actor=ACTOR, reason="verification_failed")
            counts["reopened"] += 1
        elif complete and moment - parse_time(check_in["done_at"]) >= timedelta(
                hours=check_in.get("quiet_hours") or quiet_hours):  # the rule's window, else the default
            store.transition(check_in["id"], "resolved", actor=ACTOR, reason="quiet_window")
            counts["resolved"] += 1
        else:
            counts["waiting"] += 1
    return counts
