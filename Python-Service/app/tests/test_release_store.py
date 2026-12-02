"""Release gate store: finding acceptances.

Contract: .archcore/release/release-readiness-gate.spec.md (clause 16, F7)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from release.store import ReleaseStore

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    return ReleaseStore(tmp_path / "release.sqlite")


def test_acceptance_recorded_with_expiry(store):
    accepted = store.accept("pizza", "chk_1", "fnd_a", user="user-1", reason="Expected: new field order.", now=NOW)
    assert accepted["project_id"] == "pizza" and accepted["check_id"] == "chk_1"
    assert accepted["finding_id"] == "fnd_a" and accepted["user"] == "user-1"
    assert accepted["reason"] == "Expected: new field order."
    assert accepted["created_at"] == NOW.isoformat()
    assert accepted["expires_at"] == (NOW + timedelta(days=14)).isoformat()

    # Valid until expiry, then no longer (F7); expired rows stay readable for audit.
    assert store.acceptance("pizza", "chk_1", "fnd_a", now=NOW + timedelta(days=13))["user"] == "user-1"
    assert store.acceptance("pizza", "chk_1", "fnd_a", now=NOW + timedelta(days=14)) is None
    assert [a["finding_id"] for a in store.acceptances("pizza", "chk_1", now=NOW + timedelta(days=15))] == []
    assert len(store.acceptances("pizza", "chk_1", now=NOW + timedelta(days=15), include_expired=True)) == 1

    # Bound to one check: the same finding id on another check is not accepted.
    assert store.acceptance("pizza", "chk_2", "fnd_a", now=NOW) is None
    assert store.acceptance("other", "chk_1", "fnd_a", now=NOW) is None

    # Accepting again replaces the earlier acceptance with a new reason and expiry.
    later = NOW + timedelta(days=1)
    store.accept("pizza", "chk_1", "fnd_a", user="user-2", reason="Re-checked.", days=3, now=later)
    current = store.acceptance("pizza", "chk_1", "fnd_a", now=later)
    assert (current["user"], current["reason"]) == ("user-2", "Re-checked.")
    assert current["expires_at"] == (later + timedelta(days=3)).isoformat()
    assert len(store.acceptances("pizza", "chk_1", now=later, include_expired=True)) == 1

    # A reason and an acting user are required; expiry stays within 1–90 days.
    for bad in ({"reason": "  "}, {"user": ""}, {"days": 0}, {"days": 91}):
        args = {"user": "user-1", "reason": "ok", "days": 14, **bad}
        with pytest.raises(ValueError):
            store.accept("pizza", "chk_1", "fnd_b", now=NOW, **args)
