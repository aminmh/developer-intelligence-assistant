"""Check-ins from source events (.archcore/check-in-calendar/check-in-source-events.spec.md; plan T30-T31)."""
from __future__ import annotations

import pytest

from checkins.events import EventError, derive_from_events, normalize_event
from checkins.rules import parse_rule
from checkins.store import CheckInStore

RULES = [parse_rule("id: ci\nname: CI\nwhen: {event: ci_failed, branches: [main]}\nthen: {severity: high, assign: [project_owner]}\n"),
         parse_rule("id: stale\nname: Stale\nwhen: {event: stale_pull_request}\n"),
         parse_rule("id: custom\nname: Custom\nwhen: {event: custom_event}\n")]


def _ci(state="active", branch="main", key="workflow:7:main"):
    return normalize_event({"source": "github", "type": "ci_failed", "key": key, "state": state,
                            "title": "CI failed on main", "url": "https://github.com/acme/pizza/actions/runs/1",
                            "occurred_at": "2026-12-05T10:00:00Z", "details": {"branch": branch, "workflow": "CI"}})


def _pr(number, age_days, state="active"):
    return normalize_event({"source": "github", "type": "stale_pull_request", "key": f"pr:{number}", "state": state,
                            "title": f"PR #{number} waits for review", "url": f"https://github.com/acme/pizza/pull/{number}",
                            "details": {"age_days": age_days}})


@pytest.fixture()
def store(tmp_path):
    result = CheckInStore(tmp_path / "checkins.sqlite")
    result.set_default_owner("pizza", "sara")
    return result


def test_active_event_creates_only_under_a_matching_rule(store):
    counts = derive_from_events("pizza", "github", [_ci(), _ci(branch="dev", key="workflow:7:dev"), _pr(5, 2)], store, rules=RULES)
    assert counts == {"created": 1, "updated": 0, "reopened": 0, "resolved": 0}
    (check_in,) = store.list(project_id="pizza")
    assert (check_in["fingerprint"], check_in["source"], check_in["severity"], check_in["owner_sub"], check_in["rule_id"]) == (
        "github:ci_failed:workflow:7:main", "github", "high", "sara", "ci")
    assert check_in["evidence"]["url"] == "https://github.com/acme/pizza/actions/runs/1"
    assert derive_from_events("pizza", "github", [_ci()], store, rules=RULES)["updated"] == 1


def test_recovered_event_resolves_and_missing_keys_recover_complete_types(store):
    derive_from_events("pizza", "github", [_ci(), _pr(5, 30), _pr(6, 30)], store, rules=RULES)
    snoozed = store.find("pizza", "github:stale_pull_request:pr:6")
    from datetime import datetime, timedelta, timezone

    store.transition(snoozed["id"], "snoozed", actor="amin",
                     snooze_until=(datetime.now(timezone.utc) + timedelta(days=2)).isoformat())
    counts = derive_from_events("pizza", "github", [_ci(state="recovered")], store, rules=RULES)
    assert counts["resolved"] == 1
    ci = store.find("pizza", "github:ci_failed:workflow:7:main")
    assert ci["status"] == "resolved"
    assert [a["to_status"] for a in store.activity(ci["id"])][-2:] == ["awaiting_verification", "resolved"]
    assert store.activity(ci["id"])[-1]["reason"] == "source_recovered"
    # PR 5 stays open, PR 6 was merged: a complete batch of open PRs no longer lists it.
    counts = derive_from_events("pizza", "github", [_pr(5, 31)], store, rules=RULES, complete_types=["stale_pull_request"])
    assert counts["resolved"] == 1
    assert store.find("pizza", "github:stale_pull_request:pr:6")["status"] == "resolved"
    assert store.find("pizza", "github:stale_pull_request:pr:5")["status"] == "open"
    assert store.find("pizza", "github:ci_failed:workflow:7:main")["status"] == "resolved", "other types are untouched"


def test_failure_after_recovery_reopens_and_dismissed_stays(store):
    derive_from_events("pizza", "github", [_ci()], store, rules=RULES)
    derive_from_events("pizza", "github", [_ci(state="recovered")], store, rules=RULES)
    assert derive_from_events("pizza", "github", [_ci()], store, rules=RULES)["reopened"] == 1
    check_in = store.find("pizza", "github:ci_failed:workflow:7:main")
    assert store.activity(check_in["id"])[-1]["reason"] == "regressed"
    store.transition(check_in["id"], "dismissed", actor="amin", reason="noise")
    derive_from_events("pizza", "github", [_ci(state="recovered")], store, rules=RULES)
    derive_from_events("pizza", "github", [_ci()], store, rules=RULES)
    assert store.get(check_in["id"])["status"] == "dismissed"


def test_event_severity_is_used_when_the_rule_says_from_count(store):
    event = normalize_event({"source": "custom", "type": "custom_event", "key": "backup-db1", "state": "active",
                             "title": "Nightly backup failed", "severity": "critical", "details": {"name": "backup_failed"}})
    derive_from_events("pizza", "custom", [event], store, rules=RULES)
    assert store.find("pizza", "custom:custom_event:backup-db1")["severity"] == "critical"


@pytest.mark.parametrize("raw, problem", [
    ({"type": "ci_failed", "key": "k", "state": "active", "title": "t"}, "source"),
    ({"source": "github", "type": "new_issue", "key": "k", "state": "active", "title": "t"}, "type"),
    ({"source": "github", "type": "ci_failed", "key": "", "state": "active", "title": "t"}, "key"),
    ({"source": "github", "type": "ci_failed", "key": "k", "state": "gone", "title": "t"}, "state"),
    ({"source": "github", "type": "ci_failed", "key": "k", "state": "active", "title": ""}, "title"),
    ({"source": "github", "type": "ci_failed", "key": "k", "state": "active", "title": "t", "url": "javascript:x"}, "url"),
    ({"source": "github", "type": "ci_failed", "key": "k", "state": "active", "title": "t", "severity": "huge"}, "severity"),
    ({"source": "github", "type": "ci_failed", "key": "k", "state": "active", "title": "t", "details": {"x": "y" * 3000}}, "2 KB"),
])
def test_malformed_events_are_refused(raw, problem):
    with pytest.raises(EventError) as error:
        normalize_event(raw)
    assert problem in str(error.value)


# ---- internal events route (spec F3; plan T31) -----------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from checkins import http
    from checkins.rules import RuleStore

    store = CheckInStore(tmp_path / "checkins.sqlite")
    RuleStore(store.path).save_all("pizza", ["id: ci\nname: CI\nwhen: {event: ci_failed}\n"], user="amin")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 32)
    app = FastAPI()
    app.include_router(http.router)
    test_client = TestClient(app)
    test_client.headers.update({"x-internal-secret": "s" * 32})
    test_client.store = store
    return test_client


EVENT = {"source": "github", "type": "ci_failed", "key": "workflow:7:main", "state": "active", "title": "CI failed"}


def test_events_route_applies_a_batch(client):
    response = client.post("/checkins/projects/pizza/events", json={"source": "github", "events": [EVENT]})
    assert response.status_code == 200
    assert response.json()["counts"] == {"created": 1, "updated": 0, "reopened": 0, "resolved": 0}
    done = client.post("/checkins/projects/pizza/events",
                       json={"source": "github", "events": [], "complete_types": ["ci_failed"]})
    assert done.json()["counts"]["resolved"] == 1


def test_events_route_rejects_malformed_batches(client):
    for body in ({"source": "gitlab", "events": [EVENT]},
                 {"source": "custom", "events": [EVENT]},  # an event of another source
                 {"source": "github", "events": [EVENT, {**EVENT, "state": "gone"}]},
                 {"source": "github", "events": [EVENT], "complete_types": ["new_issue"]},
                 {"source": "github", "events": [EVENT] * 201}):
        response = client.post("/checkins/projects/pizza/events", json=body)
        assert response.status_code in (400, 422), body
    assert client.store.list(project_id="pizza") == [], "a refused batch changes nothing"
    assert client.post("/checkins/projects/../events", json={"source": "github", "events": []}).status_code in (400, 404, 405)
