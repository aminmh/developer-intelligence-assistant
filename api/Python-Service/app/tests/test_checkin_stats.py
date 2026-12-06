"""Per-rule stats (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md 6-7; plan T42)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from checkins.stats import rule_stats
from checkins.store import CheckInStore


def _opened(store: CheckInStore, n: int, rule: str):
    return store.create("pizza", f"sentry:{n}", title=f"Issue {n}", kind="reactive", source="sentry", severity="low",
                        evidence={}, actor="sentry", rule_id=rule, rule_version=1)


def _resolve_after(store: CheckInStore, check_in: dict, hours: float):
    store.transition(check_in["id"], "awaiting_verification", actor="amin")
    store.transition(check_in["id"], "resolved", actor="sentry")
    created = datetime.now(timezone.utc) - timedelta(hours=hours)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE check_ins SET created_at=? WHERE id=?", (created.isoformat(), check_in["id"]))


def test_rules_mostly_dismissed_are_flagged(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    noisy = [_opened(store, n, "noisy") for n in range(6)]
    for check_in in noisy[:3]:
        store.transition(check_in["id"], "dismissed", actor="amin", reason="noise")
    useful = [_opened(store, 100 + n, "useful") for n in range(5)]
    for check_in, hours in zip(useful[:3], (2, 10, 30)):
        _resolve_after(store, check_in, hours)
    store.transition(useful[3]["id"], "dismissed", actor="amin", reason="duplicate")
    few = [_opened(store, 200 + n, "new-rule") for n in range(2)]
    for check_in in few:
        store.transition(check_in["id"], "dismissed", actor="amin", reason="noise")
    store.create("pizza", "manual:1", title="No rule", kind="recurring", source="manual", severity="low",
                 evidence={}, actor="amin")
    stats = {row["rule_id"]: row for row in rule_stats(store, "pizza")}
    assert set(stats) == {"noisy", "useful", "new-rule"}, "check-ins without a rule are not a rule's"
    assert {k: stats["noisy"][k] for k in ("opened", "dismissed", "resolved", "open", "dismiss_rate", "needs_tuning")} == {
        "opened": 6, "dismissed": 3, "resolved": 0, "open": 3, "dismiss_rate": 0.5, "needs_tuning": True}
    useful_row = stats["useful"]
    assert (useful_row["resolved"], useful_row["dismissed"], useful_row["needs_tuning"]) == (3, 1, False)
    assert 9.5 <= useful_row["median_hours_to_resolve"] <= 10.5
    assert stats["new-rule"]["needs_tuning"] is False, "too few check-ins to judge"
    assert stats["noisy"]["median_hours_to_resolve"] is None
    assert rule_stats(store, "other") == []


def test_stats_route(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from checkins import http

    store = CheckInStore(tmp_path / "checkins.sqlite")
    _opened(store, 1, "noisy")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 32)
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app, headers={"x-internal-secret": "s" * 32})
    body = client.get("/checkins/projects/pizza/rules/stats").json()
    assert [row["rule_id"] for row in body["stats"]] == ["noisy"]
