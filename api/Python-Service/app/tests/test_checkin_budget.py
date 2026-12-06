"""Weekly noise budget (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md 1-5; plan T41)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from checkins.store import CheckInStore


def _create(store: CheckInStore, n: int, *, owner: str | None = "amin", severity: str = "medium"):
    return store.create("pizza", f"sentry:{n}", title=f"Issue {n}", kind="reactive", source="sentry", severity=severity,
                        evidence={}, actor="sentry", owner_sub=owner)


def test_check_ins_past_the_weekly_budget_are_held(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    assert store.weekly_budget("amin") == 10
    store.set_weekly_budget("amin", 3)
    created = [_create(store, n) for n in range(5)]
    assert [c["held"] for c in created] == [False, False, False, True, True]
    critical = _create(store, 99, severity="critical")
    assert critical["held"] is False, "critical check-ins always get through"
    unassigned = _create(store, 100, owner=None)
    assert unassigned["held"] is False, "unassigned check-ins never count"
    assert [c["held"] for c in (_create(store, 200, owner="sara"),)] == [False], "budgets are per owner"


def test_last_weeks_check_ins_do_not_count(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    store.set_weekly_budget("amin", 1)
    old = _create(store, 1)
    last_week = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE check_ins SET created_at=? WHERE id=?", (last_week, old["id"]))
    assert _create(store, 2)["held"] is False


def test_starting_a_held_check_in_releases_it(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    store.set_weekly_budget("amin", 1)
    _create(store, 1)
    held = _create(store, 2)
    assert held["held"] is True
    assert store.transition(held["id"], "in_progress", actor="amin")["held"] is False
    assert [c["fingerprint"] for c in store.list(owner_sub="amin", held=True)] == []


@pytest.mark.parametrize("budget", [0, 101, "ten"])
def test_budget_range(tmp_path, budget):
    with pytest.raises(ValueError):
        CheckInStore(tmp_path / "checkins.sqlite").set_weekly_budget("amin", budget)
