"""Owner and due-date policy for new check-ins (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T4)."""
from __future__ import annotations

from datetime import datetime, timezone

from checkins.policy import due_at, owner_for, severity_for
from checkins.store import CheckInStore
from tests.test_sentry_import import ISSUE, Fakes, _sentry

NOW = datetime(2026, 12, 5, 10, 30, tzinfo=timezone.utc)


def test_severity_and_due_date_follow_the_event_count():
    assert [severity_for({"count": n}) for n in (1, 10, 100, 1000)] == ["low", "medium", "high", "critical"]
    assert severity_for({"count": None}) == "low"
    assert due_at("critical", NOW) == "2026-12-05T23:59:59+00:00"  # same day
    assert due_at("high", NOW) == "2026-12-07T23:59:59+00:00"
    assert due_at("medium", NOW) == "2026-12-10T23:59:59+00:00"
    assert due_at("low", NOW) == "2026-12-12T23:59:59+00:00"


def test_owner_prefers_the_project_default_and_never_picks_the_scheduler(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    assert owner_for(store, "pizza", "amin") == "amin"
    assert owner_for(store, "pizza", "system:sentry-sync") is None
    assert owner_for(store, "pizza", None) is None
    store.set_default_owner("pizza", "sara")
    assert store.default_owner("pizza") == "sara"
    assert owner_for(store, "pizza", "amin") == "sara"
    store.set_default_owner("pizza", None)
    assert owner_for(store, "pizza", "amin") == "amin"


def test_owner_falls_back_to_sync_owner(tmp_path, monkeypatch):
    from telemetry.sentry import http

    fakes = Fakes(tmp_path, _sentry([ISSUE]))
    fakes.connect(monkeypatch)
    monkeypatch.setattr(http, "_deps", lambda: fakes.deps)
    done = http.start_sync("pizza", x_sentry_token="t", trigger="manual", background=False, x_user_id="amin")
    assert fakes.deps.runs.get(done["run_id"])["owner_sub"] == "amin"
    (check_in,) = CheckInStore(tmp_path / "checkins.sqlite").list(project_id="pizza")
    assert (check_in["owner_sub"], check_in["severity"]) == ("amin", "medium")  # ISSUE has 17 events
    assert check_in["due_at"].endswith("T23:59:59+00:00")


def test_scheduled_sync_leaves_new_checkins_unassigned(tmp_path, monkeypatch):
    from telemetry.sentry import http

    fakes = Fakes(tmp_path, _sentry([ISSUE]))
    fakes.connect(monkeypatch)
    monkeypatch.setattr(http, "_deps", lambda: fakes.deps)
    http.start_sync("pizza", x_sentry_token="t", trigger="scheduled", background=False,
                    x_user_id="system:sentry-sync")
    (check_in,) = CheckInStore(tmp_path / "checkins.sqlite").list(project_id="pizza")
    assert check_in["owner_sub"] is None and check_in["due_at"]
