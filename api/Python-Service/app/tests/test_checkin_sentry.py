"""Check-ins derived from Sentry syncs (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T2–T3).

Drives the real ``run_sync`` with the Sentry import test doubles; check-ins land beside the issue store.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from checkins.store import CheckInStore
from tests.test_sentry_import import ISSUE, Fakes, _sentry


def _sync(tmp_path, monkeypatch, issues, **sentry):
    from telemetry.sentry.sync import claim_sync, run_sync

    fakes = Fakes(tmp_path, _sentry(issues, **sentry))
    fakes.connect(monkeypatch)
    return run_sync("pizza", "t", claim_sync("pizza", fakes.deps), fakes.deps), fakes


def _checkins(tmp_path) -> CheckInStore:
    return CheckInStore(tmp_path / "checkins.sqlite")


SECOND = {**ISSUE, "id": "43", "count": "3", "lastSeen": "2026-11-26T08:00:00Z"}


def test_sync_creates_one_checkin_per_issue(tmp_path, monkeypatch):
    result, _ = _sync(tmp_path, monkeypatch, [ISSUE, SECOND])
    assert result["status"] == "succeeded"
    assert result["checkins"] == {"created": 2, "updated": 0, "reopened": 0}
    items = _checkins(tmp_path).list(project_id="pizza")
    assert sorted(c["fingerprint"] for c in items) == ["sentry:42", "sentry:43"]
    first = next(c for c in items if c["fingerprint"] == "sentry:42")
    assert (first["kind"], first["source"], first["status"]) == ("reactive", "sentry", "open")
    assert first["evidence"]["issue_id"] == "42" and first["evidence"]["count"] == 17
    assert first["evidence"]["permalink"] == ISSUE["permalink"]
    assert first["evidence"]["symbol_id"] == "App\\Services\\PaymentService::charge"
    assert first["title"].startswith(first["evidence"]["exception_type"])
    # Summaries only: no raw message or user data reaches the check-in store.
    assert b"jane.doe" not in (tmp_path / "checkins.sqlite").read_bytes()


def test_resync_updates_instead_of_duplicating(tmp_path, monkeypatch):
    _sync(tmp_path, monkeypatch, [ISSUE])
    result, _ = _sync(tmp_path, monkeypatch, [{**ISSUE, "count": "40", "lastSeen": "2026-11-28T10:00:00Z"}])
    assert result["checkins"] == {"created": 0, "updated": 1, "reopened": 0}
    (only,) = _checkins(tmp_path).list(project_id="pizza")
    assert (only["evidence"]["count"], only["evidence"]["last_seen"]) == (40, "2026-11-28T10:00:00Z")
    assert [a["action"] for a in _checkins(tmp_path).activity(only["id"])] == ["created"]


def test_failed_sync_changes_no_checkin(tmp_path, monkeypatch):
    result, _ = _sync(tmp_path, monkeypatch, [ISSUE], issue_status=401)
    assert result["status"] == "failed" and "checkins" not in result
    assert _checkins(tmp_path).list(project_id="pizza") == []


def _resolve(store: CheckInStore, fingerprint: str) -> dict:
    check_in = store.find("pizza", fingerprint)
    store.transition(check_in["id"], "awaiting_verification", actor="amin")
    return store.transition(check_in["id"], "resolved", actor="sentry")


def _after_now(hours: int = 1) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_new_events_reopen_resolved_checkin(tmp_path, monkeypatch):
    _sync(tmp_path, monkeypatch, [ISSUE])
    resolved = _resolve(_checkins(tmp_path), "sentry:42")
    result, _ = _sync(tmp_path, monkeypatch, [{**ISSUE, "count": "18", "lastSeen": _after_now()}])
    assert result["checkins"] == {"created": 0, "updated": 0, "reopened": 1}
    reopened = _checkins(tmp_path).get(resolved["id"])
    assert (reopened["status"], reopened["reopen_count"], reopened["evidence"]["count"]) == ("open", 1, 18)
    last = _checkins(tmp_path).activity(resolved["id"])[-1]
    assert (last["actor"], last["action"], last["reason"]) == ("sentry", "reopened", "new_events")


def test_old_events_keep_a_resolved_checkin_resolved(tmp_path, monkeypatch):
    _sync(tmp_path, monkeypatch, [ISSUE])
    resolved = _resolve(_checkins(tmp_path), "sentry:42")
    result, _ = _sync(tmp_path, monkeypatch, [ISSUE])  # last seen before the resolution
    assert result["checkins"]["reopened"] == 0
    assert _checkins(tmp_path).get(resolved["id"])["status"] == "resolved"


def test_dismissed_checkin_stays_dismissed_on_new_events(tmp_path, monkeypatch):
    _sync(tmp_path, monkeypatch, [ISSUE])
    store = _checkins(tmp_path)
    check_in = store.transition(store.find("pizza", "sentry:42")["id"], "dismissed", actor="amin", reason="noise")
    result, _ = _sync(tmp_path, monkeypatch, [{**ISSUE, "lastSeen": _after_now()}])
    assert result["checkins"] == {"created": 0, "updated": 1, "reopened": 0}
    assert _checkins(tmp_path).get(check_in["id"])["status"] == "dismissed"


def test_checkin_errors_never_fail_the_sync(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    fakes = Fakes(tmp_path, _sentry([ISSUE]))
    fakes.connect(monkeypatch)

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk full")

    fakes.deps.derive_checkins = broken
    result = run_sync("pizza", "t", claim_sync("pizza", fakes.deps), fakes.deps)
    assert (result["status"], result["stored"], result.get("checkins_failed")) == ("succeeded", 1, True)
