"""Verification of check-ins marked done (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T5)."""
from __future__ import annotations

from datetime import timedelta

from checkins.store import CheckInStore, parse_time
from checkins.verification import verify_sentry
from tests.test_sentry_import import ISSUE, Fakes, _sentry


def _done(tmp_path) -> tuple[CheckInStore, dict]:
    store = CheckInStore(tmp_path / "checkins.sqlite")
    check_in = store.create("pizza", "sentry:42", title="TypeError", kind="reactive", source="sentry",
                            severity="high", evidence={"issue_id": "42"}, actor="sentry")
    return store, store.transition(check_in["id"], "awaiting_verification", actor="amin")


def _iso(moment) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_quiet_window_resolves_checkin(tmp_path):
    store, done = _done(tmp_path)
    marked = parse_time(done["done_at"])
    quiet = {"42": {"issue_id": "42", "last_seen": _iso(marked - timedelta(hours=1))}}
    counts = verify_sentry("pizza", store, quiet, complete=True, now=marked + timedelta(hours=73))
    assert counts == {"resolved": 1, "reopened": 0, "waiting": 0}
    resolved = store.get(done["id"])
    assert (resolved["status"], resolved["done_at"]) == ("resolved", done["done_at"])
    last = store.activity(done["id"])[-1]
    assert (last["actor"], last["to_status"], last["reason"]) == ("sentry", "resolved", "quiet_window")


def test_window_not_elapsed_keeps_waiting(tmp_path):
    store, done = _done(tmp_path)
    marked = parse_time(done["done_at"])
    counts = verify_sentry("pizza", store, {}, complete=True, now=marked + timedelta(hours=71))
    assert counts == {"resolved": 0, "reopened": 0, "waiting": 1}
    assert store.get(done["id"])["status"] == "awaiting_verification"


def test_events_during_window_reopen(tmp_path):
    store, done = _done(tmp_path)
    marked = parse_time(done["done_at"])
    noisy = {"42": {"issue_id": "42", "last_seen": _iso(marked + timedelta(hours=5))}}
    counts = verify_sentry("pizza", store, noisy, complete=False, now=marked + timedelta(hours=80))
    assert counts == {"resolved": 0, "reopened": 1, "waiting": 0}
    reopened = store.get(done["id"])
    assert (reopened["status"], reopened["reopen_count"], reopened["done_at"]) == ("open", 1, None)
    assert store.activity(done["id"])[-1]["reason"] == "verification_failed"


def test_incomplete_listing_never_resolves(tmp_path):
    store, done = _done(tmp_path)
    marked = parse_time(done["done_at"])
    counts = verify_sentry("pizza", store, {}, complete=False, now=marked + timedelta(days=30))
    assert counts["resolved"] == 0 and store.get(done["id"])["status"] == "awaiting_verification"


def test_sync_resolves_after_the_quiet_window(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    import sqlite3

    def sync():
        fakes = Fakes(tmp_path, _sentry([ISSUE]))
        fakes.connect(monkeypatch)
        return run_sync("pizza", "t", claim_sync("pizza", fakes.deps), fakes.deps)

    sync()
    store = CheckInStore(tmp_path / "checkins.sqlite")
    check_in = store.transition(store.find("pizza", "sentry:42")["id"], "awaiting_verification", actor="amin")
    assert check_in["quiet_hours"] == 72  # from the default new-issue rule
    # Marked done four days ago: past the 72-hour window. ISSUE was last seen before that.
    with sqlite3.connect(tmp_path / "checkins.sqlite") as db:
        db.execute("UPDATE check_ins SET done_at=? WHERE id=?", ("2026-12-01T09:00:00+00:00", check_in["id"]))
    result = sync()
    assert result["verification"] == {"resolved": 1, "reopened": 0, "waiting": 0}
    assert store.get(check_in["id"])["status"] == "resolved"


def test_rule_quiet_hours_set_the_window(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    check_in = store.create("pizza", "sentry:42", title="TypeError", kind="reactive", source="sentry", severity="high",
                            evidence={"issue_id": "42"}, actor="sentry", quiet_hours=24)
    done = store.transition(check_in["id"], "awaiting_verification", actor="amin")
    marked = parse_time(done["done_at"])
    assert verify_sentry("pizza", store, {}, complete=True, now=marked + timedelta(hours=25))["resolved"] == 1
