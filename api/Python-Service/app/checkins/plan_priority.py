"""Computed priority of improvement-plan evidence and tasks
(.archcore/check-in-calendar/check-in-improvement-plan.spec.md; the score is code, never the model's call:
.archcore/check-in-calendar/improvement-plan-priority-is-computed-and-tasks-close-on-evidence.adr.md).

An item scores by severity, how often it came back, how overdue it is, how many users it touches and whether it
holds up a release. A task scores by its worst item plus a quarter of the rest, then falls in a band; the model may
order tasks inside a band but never moves one to another band.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

PRIORITY_VERSION = 1
SEVERITY_POINTS = {"critical": 40.0, "high": 20.0, "medium": 8.0, "low": 3.0}
GATE_POINTS = {"blocks": 25.0, "needs_acceptance": 10.0}
BANDS = (("P0", 60.0), ("P1", 25.0), ("P2", 0.0))
MAX_TASK_SCORE = 500.0


def item_score(item: dict[str, Any]) -> float:
    facts = item.get("facts") or {}
    severity = SEVERITY_POINTS.get(str(item.get("severity")), SEVERITY_POINTS["low"])
    recurrence = min(1 + 0.5 * max(0, int(facts.get("reopen_count") or 0)), 2.5)
    origin = 0.75 if facts.get("origin") == "inferred" else 1.0
    overdue = min(2.0 * max(0.0, float(facts.get("overdue_days") or 0)), 20.0)
    impact = 5 * math.log10(max(0, int(facts.get("event_count") or 0)) + 1)
    impact += min(max(0.0, float(facts.get("increase_pct") or 0)) / 5, 15.0)
    gate = GATE_POINTS.get(str(facts.get("effect")), 0.0)
    return round(severity * recurrence * origin + overdue + impact + gate, 2)


def task_score(scores: Iterable[float]) -> float:
    ordered = sorted((float(score) for score in scores), reverse=True)
    if not ordered:
        return 0.0
    return round(min(ordered[0] + 0.25 * sum(ordered[1:]), MAX_TASK_SCORE), 2)


def band(score: float) -> str:
    return next(name for name, floor in BANDS if score >= floor)


def band_rank(name: str) -> int:
    return [label for label, _ in BANDS].index(name)
