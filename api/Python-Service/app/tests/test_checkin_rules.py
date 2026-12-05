"""Check-in rules (.archcore/check-in-calendar/check-in-rules.spec.md; plan T18–T19)."""
from __future__ import annotations

import pytest

from checkins.rules import DEFAULT_RULES, RuleError, parse_rule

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
