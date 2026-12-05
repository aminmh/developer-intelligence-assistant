"""Per-rule check-in stats (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md 6-7).

How many check-ins each rule opened, how they ended, and how long fixing took; a rule whose check-ins are mostly
dismissed is flagged for tuning (PRD FR-9).
"""
from __future__ import annotations

from statistics import median
from typing import Any

from checkins.store import CheckInStore, parse_time

TUNING_MIN_OPENED = 5
TUNING_DISMISS_RATE = 0.5


def rule_stats(store: CheckInStore, project_id: str) -> list[dict[str, Any]]:
    by_rule: dict[str, list[dict[str, Any]]] = {}
    for check_in in store.list(project_id=project_id, limit=1000):
        if check_in.get("rule_id"):
            by_rule.setdefault(check_in["rule_id"], []).append(check_in)
    rows = []
    for rule_id, items in sorted(by_rule.items()):
        dismissed = sum(1 for item in items if item["status"] == "dismissed")
        resolved = [item for item in items if item["status"] == "resolved"]
        hours = [(parse_time(item["status_at"]) - parse_time(item["created_at"])).total_seconds() / 3600
                 for item in resolved]
        rate = round(dismissed / len(items), 2)
        rows.append({"rule_id": rule_id, "opened": len(items), "dismissed": dismissed, "resolved": len(resolved),
                     "open": len(items) - dismissed - len(resolved), "dismiss_rate": rate,
                     "median_hours_to_resolve": round(median(hours), 1) if hours else None,
                     "needs_tuning": len(items) >= TUNING_MIN_OPENED and rate >= TUNING_DISMISS_RATE})
    return rows
