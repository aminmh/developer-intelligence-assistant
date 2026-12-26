"""The computed score of a candidate and the order of the list
(.archcore/planning/planning.spec.md clauses 7-9; the model never ranks:
.archcore/planning/planning-is-two-modules-and-ranks-in-code.adr.md).

A score has five parts, and each says in words where its points come from. Candidates that cannot start yet come after
the ready ones, whatever their score. Equal scores are ordered by due date, title and id, so the same inputs always give
the same order.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from planning.values import size_days

PRIORITY_VERSION = 1
GOAL_POINTS = {"high": 30.0, "medium": 20.0, "low": 10.0}
MAX_GOAL_POINTS = 45.0
DUE_POINTS = ((0, 30.0), (7, 26.0), (14, 20.0), (30, 12.0), (90, 5.0))
OVERDUE_POINTS = 35.0
PRIORITY_POINTS = {"highest": 25.0, "high": 18.0, "medium": 10.0, "low": 4.0}
MAX_EVIDENCE_POINTS = 25.0
SMALL_DAYS, MEDIUM_DAYS = 2.0, 5.0
SOON_DAYS = 14


def _part(name: str, points: float, reason: str) -> dict[str, Any]:
    return {"part": name, "points": round(points, 1), "reason": reason}


def _goals(goals: list[dict[str, Any]]) -> dict[str, Any]:
    if not goals:
        return _part("goals", 0, "Linked to no goal.")
    named = ", ".join(f"“{goal['title']}” ({goal['importance']})" for goal in goals)
    return _part("goals", min(sum(GOAL_POINTS[goal["importance"]] for goal in goals), MAX_GOAL_POINTS), f"Serves {named}.")


def _date(due_on: str | None, today: date) -> dict[str, Any]:
    if not due_on:
        return _part("date", 0, "No due date.")
    left = (date.fromisoformat(due_on) - today).days
    if left < 0:
        return _part("date", OVERDUE_POINTS, f"{-left} {'day' if left == -1 else 'days'} overdue ({due_on}).")
    points = next((points for days, points in DUE_POINTS if left <= days), 0.0)
    return _part("date", points, "Due today." if not left else f"Due in {left} {'day' if left == 1 else 'days'} ({due_on}).")


def _priority(priority: str | None) -> dict[str, Any]:
    return _part("priority", PRIORITY_POINTS.get(priority or "", 0), f"Priority {priority}." if priority else "No priority given.")


def _evidence(score: float | None, count: int) -> dict[str, Any]:
    if score is None:
        return _part("evidence", 0, "No problem found by DIA is linked to it.")
    return _part("evidence", min(score / 3, MAX_EVIDENCE_POINTS),
                 f"DIA found {'a problem' if count == 1 else f'{count} problems'} with an evidence score of {score:g}.")


def size_group(size: str | None) -> str | None:
    if not size:
        return None
    days = size_days(size)
    amount = days if days is not None else float(size[:-1])
    return "small" if amount <= SMALL_DAYS else "medium" if amount <= MEDIUM_DAYS else "large"


def _size(size: str | None) -> dict[str, Any]:
    group = size_group(size)
    if not group:
        return _part("size", 0, "Size unknown.")
    return _part("size", {"small": 6.0, "medium": 3.0, "large": 0.0}[group], f"{group.capitalize()} task ({describe_size(size)}).")


def describe_size(size: str | None) -> str:
    if not size:
        return "unknown"
    if size.endswith("d"):
        return f"{size[:-1]} {'day' if size == '1d' else 'days'}"
    return f"{size[:-1]} {'point' if size == '1p' else 'points'}" if size.endswith("p") else size


def not_ready(candidate: dict[str, Any], today: date) -> str | None:
    """Why work cannot start now, or None."""
    if candidate["status"] == "blocked":
        return "It is blocked or on hold."
    if candidate["blocked_by"]:
        return f"It waits for {', '.join(candidate['blocked_by'])} in Jira."
    if candidate["start_on"] and date.fromisoformat(candidate["start_on"]) > today + timedelta(days=SOON_DAYS):
        return f"It is planned to start on {candidate['start_on']}."
    return None


def rank(candidates: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The candidates with their score, its parts and whether they can start, in order."""
    rows = []
    for candidate in candidates:
        parts = [_goals(candidate["goals"]), _date(candidate["due_on"], today), _priority(candidate["priority"]),
                 _evidence(candidate["evidence_score"], candidate["evidence_count"]), _size(candidate["size"])]
        rows.append(candidate | {"parts": parts, "score": round(sum(part["points"] for part in parts), 1),
                                 "waits": not_ready(candidate, today)})
    rows.sort(key=lambda row: (row["waits"] is not None, -row["score"], row["due_on"] or "9999", row["title"].casefold(), row["id"]))
    return rows


def fit(rows: list[dict[str, Any]], capacity_days: float | None) -> None:
    """Mark, from the top, which tasks fit in the available days. A task without a size in days is never guessed."""
    left = capacity_days
    for row in rows:
        days = size_days(row["size"])
        if left is None or row["waits"]:
            row["fit"] = None
        elif days is None:
            row["fit"] = "unknown"
        elif days <= left:
            row["fit"], left = "fits", left - days
        else:
            row["fit"] = "over"
