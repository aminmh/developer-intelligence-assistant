"""Check-in rules (.archcore/check-in-calendar/check-in-rules.spec.md; plan T18–T19)."""
from __future__ import annotations

import pytest

from checkins.rules import DEFAULT_RULES, RuleError, RuleStore, parse_rule

GOOD = """
id: prod-errors
name: Production errors
when:
  event: new_issue
  environments: [production]
  min_events: 5
then:
  severity: high
  due_days: 1
  assign: [codeowners, project_owner]
verify:
  quiet_hours: 48
"""


def test_parser_normalizes_a_rule_and_fills_defaults():
    rule = parse_rule(GOOD)
    assert rule == {"id": "prod-errors", "name": "Production errors", "enabled": True,
                    "when": {"event": "new_issue", "environments": ["production"], "min_events": 5},
                    "then": {"severity": "high", "due_days": 1, "assign": ["codeowners", "project_owner"]},
                    "verify": {"quiet_hours": 48}}
    minimal = parse_rule("id: r\nname: R\nwhen: {event: issue_regression}\n")
    assert minimal["then"] == {"severity": "from_count", "due_days": None,
                               "assign": ["codeowners", "project_owner", "sync_owner"]}
    assert minimal["verify"] == {"quiet_hours": 72}


@pytest.mark.parametrize("text, problem", [
    ("- a list", "a mapping"),
    ("id: r\nname: R\nwhen: {event: new_issue}\npriority: 1\n", "priority"),
    ("id: R!\nname: R\nwhen: {event: new_issue}\n", "id"),
    ("id: r\nname: R\nwhen: {event: deploy_failed}\n", "deploy_failed"),
    ("id: r\nname: R\nwhen: {event: new_issue, min_events: 0}\n", "min_events"),
    ("id: r\nname: R\nwhen: {event: new_issue, min_increase_pct: 10}\n", "min_increase_pct"),
    ("id: r\nname: R\nwhen: {event: route_p95_regression, min_events: 3}\n", "min_events"),
    ("id: r\nname: R\nwhen: {event: new_issue}\nthen: {severity: urgent}\n", "severity"),
    ("id: r\nname: R\nwhen: {event: new_issue}\nthen: {due_days: 31}\n", "due_days"),
    ("id: r\nname: R\nwhen: {event: new_issue}\nthen: {assign: [oncall]}\n", "assign"),
    ("id: r\nname: R\nwhen: {event: new_issue}\nthen: {assign: []}\n", "assign"),
    ("id: r\nname: R\nwhen: {event: new_issue}\nverify: {quiet_hours: 0}\n", "quiet_hours"),
    ("id: r\nname: R\nwhen: {event: new_issue}\nenabled: maybe\n", "enabled"),
    ("id: r\nname: R\nwhen: {event: new_issue}\n# " + "x" * 9000, "8 KB"),
    ("id: r\nname: R\nwhen: [unclosed\n", "YAML"),
])
def test_parser_rejects_unknown_keys_events_and_ranges(text, problem):
    with pytest.raises(RuleError) as error:
        parse_rule(text)
    assert problem in str(error.value)


def test_default_templates():
    rules = [parse_rule(text) for text in DEFAULT_RULES]
    assert [(r["id"], r["when"]["event"], r["enabled"]) for r in rules] == [
        ("new-sentry-issue", "new_issue", True),
        ("sentry-issue-regression", "issue_regression", True),
        ("route-p95-regression", "route_p95_regression", False),
    ]
    assert rules[1]["then"]["severity"] == "high"
    assert rules[2]["when"]["min_increase_pct"] == 15


def _texts(*ids, event="new_issue"):
    return [f"id: {rule_id}\nname: {rule_id.title()}\nwhen: {{event: {event}}}\n" for rule_id in ids]


def test_project_without_saved_rules_gets_the_templates(tmp_path):
    store = RuleStore(tmp_path / "checkins.sqlite")
    rules = store.rules("pizza")
    assert [(r["id"], r["version"], r["is_default"]) for r in rules] == [
        ("new-sentry-issue", 0, True), ("sentry-issue-regression", 0, True), ("route-p95-regression", 0, True)]
    assert rules[0]["yaml"] == DEFAULT_RULES[0]


def test_saving_a_rule_keeps_earlier_versions(tmp_path):
    store = RuleStore(tmp_path / "checkins.sqlite")
    store.save_all("pizza", _texts("a", "b"), user="amin")
    changed = _texts("b")[0] + "enabled: false\n"
    store.save_all("pizza", [changed, *_texts("a")], user="sara")
    current = store.rules("pizza")
    assert [(r["id"], r["version"], r["enabled"], r["saved_by"]) for r in current] == [
        ("b", 2, False, "sara"), ("a", 1, True, "amin")]  # order follows the saved list; unchanged "a" keeps v1
    assert [(v["version"], v["enabled"]) for v in store.versions("pizza", "b")] == [(2, False), (1, True)]
    assert store.rule("pizza", "b", 1)["enabled"] is True
    store.save_all("pizza", _texts("a"), user="amin")
    assert [r["id"] for r in store.rules("pizza")] == ["a"]
    assert [v["deleted"] for v in store.versions("pizza", "b")] == [True, False, False]
    assert store.rules("other")[0]["is_default"] is True


def test_saving_validates_the_whole_set_first(tmp_path):
    store = RuleStore(tmp_path / "checkins.sqlite")
    store.save_all("pizza", _texts("a"), user="amin")
    for texts, problem in ((_texts("a", "a"), "twice"), ([*_texts("b"), "id: c\nname: C\nwhen: {event: nope}\n"], "nope"),
                           (_texts(*[f"r{i}" for i in range(51)]), "50")):
        with pytest.raises(RuleError) as error:
            store.save_all("pizza", texts, user="amin")
        assert problem in str(error.value)
    assert [r["id"] for r in store.rules("pizza")] == ["a"], "a refused save changes nothing"


# ---- source-event rules (.archcore/check-in-calendar/check-in-source-events.spec.md 6-8; plan T29) -------------------

def _event(type_, **details):
    return {"source": "github", "type": type_, "key": "k", "title": "t", "state": "active", "details": details}


def test_source_event_rules_match_their_filters():
    from checkins.rules import match_event

    ci = parse_rule("id: ci\nname: CI\nwhen: {event: ci_failed, branches: [main]}\n")
    assert match_event(ci, _event("ci_failed", branch="main"))
    assert not match_event(ci, _event("ci_failed", branch="feature/x"))
    assert not match_event(ci, _event("stale_pull_request", branch="main")), "the type must equal the rule's event"
    stale = parse_rule("id: stale\nname: Stale\nwhen: {event: stale_pull_request, min_age_days: 10}\n")
    assert match_event(stale, _event("stale_pull_request", age_days=10))
    assert not match_event(stale, _event("stale_pull_request", age_days=9))
    default_age = parse_rule("id: stale\nname: Stale\nwhen: {event: stale_pull_request}\n")
    assert not match_event(default_age, _event("stale_pull_request", age_days=6))
    assert match_event(default_age, _event("stale_pull_request", age_days=7))
    custom = parse_rule("id: backups\nname: Backups\nwhen: {event: custom_event, names: [backup_failed]}\n")
    assert match_event(custom, {**_event("custom_event", name="backup_failed"), "source": "custom"})
    assert not match_event(custom, {**_event("custom_event", name="disk_full"), "source": "custom"})
    any_custom = parse_rule("id: all\nname: All\nwhen: {event: custom_event}\n")
    assert match_event(any_custom, _event("custom_event", name="whatever"))
    dependabot = parse_rule("id: deps\nname: Deps\nenabled: false\nwhen: {event: dependabot_alert}\n")
    assert not match_event(dependabot, _event("dependabot_alert")), "disabled rules never match"
    assert not match_event(parse_rule("id: n\nname: N\nwhen: {event: new_issue}\n"), _event("ci_failed"))


@pytest.mark.parametrize("text, problem", [
    ("id: r\nname: R\nwhen: {event: new_issue, branches: [main]}\n", "branches"),
    ("id: r\nname: R\nwhen: {event: ci_failed, min_age_days: 3}\n", "min_age_days"),
    ("id: r\nname: R\nwhen: {event: stale_pull_request, min_age_days: 0}\n", "min_age_days"),
    ("id: r\nname: R\nwhen: {event: ci_failed, names: [x]}\n", "names"),
    ("id: r\nname: R\nwhen: {event: custom_event, names: []}\n", "names"),
    ("id: r\nname: R\nwhen: {event: ci_failed, min_events: 2}\n", "min_events"),
])
def test_source_event_filters_belong_to_their_events(text, problem):
    with pytest.raises(RuleError) as error:
        parse_rule(text)
    assert problem in str(error.value)
