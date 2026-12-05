"""Check-in store: lifecycle transitions and the activity log
(.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T1)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from checkins.store import CheckInStore, InvalidTransition


def _store(tmp_path) -> CheckInStore:
    return CheckInStore(tmp_path / "checkins.sqlite")


def _create(store: CheckInStore, fingerprint: str = "sentry:42"):
    return store.create("pizza", fingerprint, title="TypeError in PaymentService::charge", kind="reactive",
                        source="sentry", severity="high", evidence={"issue_id": "42"}, actor="sentry")


def test_create_opens_a_check_in_once_per_fingerprint(tmp_path):
    store = _store(tmp_path)
    created = _create(store)
    assert (created["status"], created["reopen_count"], created["evidence"]) == ("open", 0, {"issue_id": "42"})
    assert store.find("pizza", "sentry:42")["id"] == created["id"]
    with pytest.raises(ValueError):
        _create(store)
    assert [a["action"] for a in store.activity(created["id"])] == ["created"]


def test_lifecycle_rejects_invalid_transition(tmp_path):
    store = _store(tmp_path)
    check_in = _create(store)
    with pytest.raises(InvalidTransition):
        store.transition(check_in["id"], "resolved", actor="amin")  # resolving needs verification first
    moved = store.transition(check_in["id"], "in_progress", actor="amin")
    moved = store.transition(moved["id"], "awaiting_verification", actor="amin")
    assert moved["status"] == "awaiting_verification" and moved["done_at"]
    resolved = store.transition(moved["id"], "resolved", actor="sentry")
    with pytest.raises(InvalidTransition):
        store.transition(resolved["id"], "in_progress", actor="amin")  # a resolved check-in only reopens
    log = store.activity(check_in["id"])
    assert [(a["from_status"], a["to_status"]) for a in log[1:]] == [
        ("open", "in_progress"), ("in_progress", "awaiting_verification"), ("awaiting_verification", "resolved")]


def test_reopen_counts_and_clears_the_done_mark(tmp_path):
    store = _store(tmp_path)
    check_in = _create(store)
    store.transition(check_in["id"], "awaiting_verification", actor="amin")
    store.transition(check_in["id"], "resolved", actor="sentry")
    reopened = store.transition(check_in["id"], "open", actor="sentry", reason="new_events")
    assert (reopened["status"], reopened["reopen_count"], reopened["done_at"]) == ("open", 1, None)
    assert store.activity(check_in["id"])[-1]["reason"] == "new_events"


def test_dismiss_needs_a_listed_reason_and_snooze_a_future_date(tmp_path):
    store = _store(tmp_path)
    check_in = _create(store)
    with pytest.raises(ValueError):
        store.transition(check_in["id"], "dismissed", actor="amin")
    with pytest.raises(ValueError):
        store.transition(check_in["id"], "dismissed", actor="amin", reason="bored")
    with pytest.raises(ValueError):
        store.transition(check_in["id"], "snoozed", actor="amin")
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with pytest.raises(ValueError):
        store.transition(check_in["id"], "snoozed", actor="amin", snooze_until=past)
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    snoozed = store.transition(check_in["id"], "snoozed", actor="amin", snooze_until=future)
    assert snoozed["snooze_until"] == future
    back = store.transition(check_in["id"], "open", actor="amin")
    dismissed = store.transition(back["id"], "dismissed", actor="amin", reason="noise", note="flaky upstream")
    assert (dismissed["dismiss_reason"], dismissed["dismiss_note"]) == ("noise", "flaky upstream")


def test_list_filters_by_project_status_and_owner(tmp_path):
    store = _store(tmp_path)
    first = _create(store, "sentry:1")
    _create(store, "sentry:2")
    store.create("other", "sentry:1", title="x", kind="reactive", source="sentry", severity="low",
                 evidence={}, actor="sentry")
    store.update(first["id"], owner_sub="amin")
    store.transition(first["id"], "in_progress", actor="amin")
    assert [c["fingerprint"] for c in store.list(project_id="pizza")] == ["sentry:1", "sentry:2"]
    assert [c["fingerprint"] for c in store.list(project_id="pizza", status="open")] == ["sentry:2"]
    assert [c["project_id"] for c in store.list(owner_sub="amin")] == ["pizza"]
    with pytest.raises(KeyError):
        store.get("ci_missing")


HYPOTHESIS = {"label": "hypothesis", "root_cause": "Null gateway result.", "confidence": "medium",
              "suggested_fix": "Check the result.", "steps": [], "evidence_refs": ["issue"], "source_available": True}


def test_analysis_replaces_previous_and_clears_rating(tmp_path):
    store = _store(tmp_path)
    check_in = _create(store)
    assert store.analysis(check_in["id"]) is None
    first = store.save_analysis(check_in["id"], HYPOTHESIS, model="gpt-6.1-terra", provider="remote")
    assert (first["root_cause"], first["model"], first["rating"]) == ("Null gateway result.", "gpt-6.1-terra", None)
    rated = store.rate_analysis(check_in["id"], "helpful", user="amin")
    assert (rated["rating"], rated["rated_by"]) == ("helpful", "amin")
    second = store.save_analysis(check_in["id"], {**HYPOTHESIS, "root_cause": "Stale cache."}, model="m", provider="remote")
    assert (second["root_cause"], second["rating"], second["rated_by"]) == ("Stale cache.", None, None)
    assert store.analysis(check_in["id"])["root_cause"] == "Stale cache."


def test_rating_needs_an_analysis_and_a_known_value(tmp_path):
    store = _store(tmp_path)
    check_in = _create(store)
    with pytest.raises(KeyError):
        store.rate_analysis(check_in["id"], "helpful", user="amin")
    store.save_analysis(check_in["id"], HYPOTHESIS, model="m", provider="remote")
    with pytest.raises(ValueError):
        store.rate_analysis(check_in["id"], "meh", user="amin")
    assert store.rate_analysis(check_in["id"], "not_helpful", user="amin")["rating"] == "not_helpful"
    with pytest.raises(KeyError):
        store.save_analysis("ci_missing", HYPOTHESIS, model="m", provider="remote")
