"""What a person usually finishes in one period, from the status history of Jira issues
(.archcore/planning/planning.spec.md clauses 17-19). It is computed on request and never stored.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from statistics import median, quantiles
from typing import Any

SPRINTS, WEEKS, MIN_PERIODS = 6, 12, 3
ESTIMATED_SHARE = 0.8
KEPT_DAYS = 180  # older issues are deleted, so an older sprint would look empty
# A finished status that means the work was not done. Its issues are nobody's velocity.
DROPPED = re.compile(r"reject|cancel|declin|won'?t|duplicate|obsolete|abandon|invalid", re.I)


def finish_of(row: dict[str, Any], statuses: dict[str, dict[str, str]], names: dict[str, str]) -> dict[str, Any] | None:
    """When the issue was finished and by whom, or None. An issue that was reopened and finished again counts once, at the
    last finish; one that is open again does not count. ``names``: Jira user key -> name."""
    if row["category"] != "done" or row["type"].lower() == "epic" or DROPPED.search(row["status"]):
        return None

    def category(identity: Any) -> str:
        return statuses.get(str(identity), {}).get("category", "new")
    changes = json.loads(row["history_json"])
    moves = [change for change in changes if change[1] == "status"]
    at = next((change[0] for change in reversed(moves) if category(change[3]) == "done" and category(change[2]) != "done"), row["resolved_at"])
    if not at:
        return None
    # The assignee at that moment: before the first handover that came later, or today's when there was none.
    later = next((change for change in changes if change[1] == "assignee" and change[0] > at), None)
    person = names.get(later[2] or "") if later else row["assignee"]
    started = next((change[0] for change in moves if category(change[3]) == "indeterminate" and change[0] <= at), None)
    days = (datetime.fromisoformat(at) - datetime.fromisoformat(started)).total_seconds() / 86_400 if started else None
    return {"key": row["issue_key"], "at": at, "person": person, "points": row["points"], "days": days}


def periods(sprints: list[dict[str, Any]], now: datetime) -> tuple[str, list[tuple[str, str]]]:
    """The last closed sprints of the board that closed one most recently, or two-week periods; oldest first."""
    oldest = (now - timedelta(days=KEPT_DAYS)).isoformat(timespec="seconds")
    closed = sorted((row for row in sprints if row["state"] == "closed" and row["start_at"] and row["end_at"] and row["start_at"] >= oldest), key=lambda row: row["end_at"])
    if closed:
        board = closed[-1]["board_id"]
        found = [(row["start_at"], row["end_at"]) for row in closed if row["board_id"] == board][-SPRINTS:]
        if len(found) >= MIN_PERIODS:
            return "sprint", found
    edges = [(now - timedelta(weeks=weeks)).isoformat(timespec="seconds") for weeks in range(WEEKS, -1, -2)]
    return "two weeks", list(zip(edges, edges[1:]))


class Velocities:
    """The figures of one project at one moment. Points or issues are chosen for the whole project, so people are compared
    with the same unit."""

    def __init__(self, issues: list[dict[str, Any]], sprints: list[dict[str, Any]], statuses: dict[str, dict[str, str]], names: dict[str, str], now: datetime | None = None):
        now = now or datetime.now(timezone.utc)
        self.kind, self.spans = periods(sprints, now)
        finishes = [found for row in issues if (found := finish_of(row, statuses, names))]
        self.finishes = [row for row in finishes if self.spans[0][0] <= row["at"] <= self.spans[-1][1]]
        estimated = [row["points"] for row in self.finishes if row["points"]]
        self.unit = "points" if self.finishes and len(estimated) >= ESTIMATED_SHARE * len(self.finishes) else "issues"
        self.usual_size = median(estimated) if self.unit == "points" else 1

    def size(self, row: dict[str, Any]) -> float:
        return (row["points"] or self.usual_size) if self.unit == "points" else 1

    def of(self, name: str) -> dict[str, Any]:
        """The usual range of one person: the middle half of their periods, counted from the first one with a finish."""
        mine = [row for row in self.finishes if row["person"] == name]
        totals = [sum(self.size(row) for row in mine if start <= row["at"] < end) for start, end in self.spans]
        held = [index for index, total in enumerate(totals) if total]
        answer = {"unit": self.unit, "period": self.kind, "periods": len(held), "enough": len(held) >= MIN_PERIODS}
        if not answer["enough"]:
            return answer
        low, _middle, high = quantiles(totals[held[0]:], n=4, method="inclusive")
        days = [row["days"] for row in mine if row["days"] is not None]
        return answer | {"low": round(low, 1), "high": round(high, 1), "finished": len(mine), "cycle_days": round(median(days), 1) if days else None}
