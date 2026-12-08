"""Check-ins derived from Sentry syncs (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T2–T3).

Drives the real ``run_sync`` with the Sentry import test doubles; check-ins land beside the issue store.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from checkins.store import CheckInStore, parse_time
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
    assert result["checkins"] == {"created": 2, "updated": 0, "reopened": 0, "backlog": 0}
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
    assert result["checkins"] == {"created": 0, "updated": 1, "reopened": 0, "backlog": 0}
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
    assert result["checkins"] == {"created": 0, "updated": 0, "reopened": 1, "backlog": 0}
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
    assert result["checkins"] == {"created": 0, "updated": 1, "reopened": 0, "backlog": 0}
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


# ---- rules decide (.archcore/check-in-calendar/check-in-rules.spec.md 4-10; plan T20) -------------------------------

def _rules(tmp_path, *texts):
    from checkins.rules import RuleStore

    RuleStore(tmp_path / "checkins.sqlite").save_all("pizza", list(texts), user="amin")


NEW_IN_STAGING = "id: staging-only\nname: Staging\nwhen: {event: new_issue, environments: [staging]}\n"
REGRESSION = "id: regressions\nname: Regressions\nwhen: {event: issue_regression}\nthen: {severity: critical}\n"


def test_issue_matching_no_enabled_rule_creates_no_checkin(tmp_path, monkeypatch):
    disabled = "id: switched-off\nname: Switched-off rule\nenabled: false\nwhen: {event: new_issue}\n"
    _rules(tmp_path, NEW_IN_STAGING, disabled)
    result, _ = _sync(tmp_path, monkeypatch, [ISSUE])  # ISSUE happened in production
    assert result["checkins"] == {"created": 0, "updated": 0, "reopened": 0, "backlog": 0}
    assert _checkins(tmp_path).list(project_id="pizza") == []


def test_first_matching_rule_sets_severity_due_owner_and_window(tmp_path, monkeypatch):
    first = ("id: prod\nname: Prod\nwhen: {event: new_issue, environments: [production], min_events: 10}\n"
             "then: {severity: critical, due_days: 3, assign: [sync_owner]}\nverify: {quiet_hours: 24}\n")
    second = "id: everything\nname: Everything\nwhen: {event: new_issue}\nthen: {severity: low}\n"
    _rules(tmp_path, first, second)
    store = _checkins(tmp_path)
    store.set_default_owner("pizza", "sara")  # not in the rule's assign list, so not used
    from telemetry.sentry.sync import claim_sync, run_sync

    fakes = Fakes(tmp_path, _sentry([ISSUE]))
    fakes.connect(monkeypatch)
    run_sync("pizza", "t", claim_sync("pizza", fakes.deps, owner_sub="amin"), fakes.deps)
    (check_in,) = store.list(project_id="pizza")
    assert (check_in["severity"], check_in["owner_sub"], check_in["rule_id"], check_in["rule_version"],
            check_in["quiet_hours"]) == ("critical", "amin", "prod", 1, 24)
    created, due = parse_time(check_in["created_at"]), parse_time(check_in["due_at"])
    assert (due.date() - created.date()).days == 3


def test_regression_rule_creates_and_reopens(tmp_path, monkeypatch):
    _rules(tmp_path, NEW_IN_STAGING, REGRESSION)
    regressed = {**ISSUE, "substatus": "regressed"}
    result, _ = _sync(tmp_path, monkeypatch, [regressed])
    assert result["checkins"]["created"] == 1
    store = _checkins(tmp_path)
    check_in = store.find("pizza", "sentry:42")
    assert (check_in["rule_id"], check_in["severity"]) == ("regressions", "critical")
    _resolve(store, "sentry:42")
    result, _ = _sync(tmp_path, monkeypatch, [regressed])  # same last-seen time, but Sentry says regressed
    assert result["checkins"]["reopened"] == 1
    assert store.activity(check_in["id"])[-1]["reason"] == "regressed"


def test_regressed_issue_stays_resolved_without_an_enabled_regression_rule(tmp_path, monkeypatch):
    _sync(tmp_path, monkeypatch, [ISSUE])
    _resolve(_checkins(tmp_path), "sentry:42")
    _rules(tmp_path, "id: all\nname: All\nwhen: {event: new_issue}\n")
    result, _ = _sync(tmp_path, monkeypatch, [{**ISSUE, "substatus": "regressed"}])
    assert result["checkins"]["reopened"] == 0
    assert _checkins(tmp_path).find("pizza", "sentry:42")["status"] == "resolved"


# ---- the backlog goes to the plan, not the calendar (.archcore/check-in-calendar/check-in-rules.spec.md 23-26) -------

FIRST_SYNC = "2026-12-01T00:00:00+00:00"  # after ISSUE was first seen (2026-11-20)
NEW_ISSUE = {**ISSUE, "id": "77", "firstSeen": "2026-12-02T08:00:00Z", "lastSeen": "2026-12-02T09:00:00Z"}


def test_issues_older_than_the_first_sync_open_no_check_ins(tmp_path, monkeypatch):
    _checkins(tmp_path).start_backlog("pizza", FIRST_SYNC)
    result, _ = _sync(tmp_path, monkeypatch, [ISSUE, NEW_ISSUE])
    assert result["checkins"] == {"created": 1, "updated": 0, "reopened": 0, "backlog": 1}
    assert [c["fingerprint"] for c in _checkins(tmp_path).list(project_id="pizza")] == ["sentry:77"]


def test_a_backlog_issue_that_regresses_opens_a_check_in_under_a_regression_rule(tmp_path, monkeypatch):
    _rules(tmp_path, "id: everything\nname: Everything\nwhen: {event: new_issue}\n", REGRESSION)
    _checkins(tmp_path).start_backlog("pizza", FIRST_SYNC)
    result, _ = _sync(tmp_path, monkeypatch, [{**ISSUE, "substatus": "regressed"}])
    assert result["checkins"]["created"] == 1
    (check_in,) = _checkins(tmp_path).list(project_id="pizza")
    assert (check_in["rule_id"], check_in["severity"]) == ("regressions", "critical")


def test_the_cutoff_is_set_once_from_the_first_check_in_or_the_first_sync(tmp_path):
    store = _checkins(tmp_path)
    assert store.backlog_cutoff("pizza") is None
    assert store.start_backlog("pizza", "2026-12-05T10:00:00+00:00") == "2026-12-05T10:00:00+00:00"
    assert store.start_backlog("pizza", "2026-12-09T10:00:00+00:00") == "2026-12-05T10:00:00+00:00"
    # a project connected before this change: its first Sentry check-in marks the first sync
    first = store.create("older", "sentry:1", title="E", kind="reactive", source="sentry", severity="low",
                         evidence={}, actor="sentry")
    assert store.start_backlog("older", "2026-12-09T10:00:00+00:00") == first["created_at"]


def test_only_untouched_backlog_check_ins_are_moved_off_the_calendar(tmp_path):
    store = _checkins(tmp_path)
    store.start_backlog("pizza", "2026-12-02T00:00:00+00:00")  # the first sync
    old = {"first_seen": "2026-11-01T00:00:00Z"}

    def make(n, evidence):
        return store.create("pizza", f"sentry:{n}", title=f"E{n}", kind="reactive", source="sentry",
                            severity="low", evidence=evidence, actor="sentry")

    untouched, moved, analyzed = make(1, old), make(2, old), make(3, old)
    newer = make(4, {"first_seen": "2026-12-03T00:00:00Z"})
    store.transition(moved["id"], "in_progress", actor="amin")
    store.save_analysis(analyzed["id"], {"root_cause": "x"}, model="m", provider="remote")
    assert [c["id"] for c in store.untouched_backlog("pizza")] == [untouched["id"]]
    assert store.remove_untouched_backlog("pizza", [untouched["id"], moved["id"], newer["id"]]) == 1
    assert {c["id"] for c in store.list(project_id="pizza")} == {moved["id"], analyzed["id"], newer["id"]}
    assert store.activity(untouched["id"]) == []
