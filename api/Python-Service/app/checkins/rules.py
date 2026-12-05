"""Check-in rules: YAML conditions deciding which signals become check-ins, and how
(.archcore/check-in-calendar/check-in-rules.spec.md).

A rule names one event (``new_issue``, ``issue_regression``, ``route_p95_regression``), optional filters, the
severity, due date and assignment order of the check-ins it opens, and their verification window.
"""
from __future__ import annotations

import re
from typing import Any

import yaml

MAX_RULE_BYTES = 8 * 1024
EVENTS = ("new_issue", "issue_regression", "route_p95_regression")
ISSUE_EVENTS = ("new_issue", "issue_regression")
SEVERITIES = ("from_count", "critical", "high", "medium", "low")
ASSIGN_SOURCES = ("codeowners", "project_owner", "sync_owner")
DEFAULT_QUIET_HOURS = 72
_RULE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_TOP_KEYS = {"id", "name", "enabled", "when", "then", "verify"}
_WHEN_KEYS = {"event", "environments", "min_events", "min_increase_pct"}
_THEN_KEYS = {"severity", "due_days", "assign"}
_VERIFY_KEYS = {"quiet_hours"}

DEFAULT_RULES = (
    """id: new-sentry-issue
name: New Sentry issue
enabled: true
when:
  event: new_issue
then:
  severity: from_count
  assign: [codeowners, project_owner, sync_owner]
verify:
  quiet_hours: 72
""",
    """id: sentry-issue-regression
name: Sentry issue regression
enabled: true
when:
  event: issue_regression
then:
  severity: high
  assign: [codeowners, project_owner, sync_owner]
verify:
  quiet_hours: 72
""",
    """id: route-p95-regression
name: Route p95 regression against the previous revision
enabled: false
when:
  event: route_p95_regression
  min_increase_pct: 15
then:
  severity: medium
  due_days: 7
  assign: [codeowners, project_owner]
verify:
  quiet_hours: 72
""",
)


class RuleError(ValueError):
    """Invalid rule YAML; the message names the first problem (spec F1)."""


def _mapping(value: Any, where: str, allowed: set[str], *, required: bool = False) -> dict[str, Any]:
    if value is None and not required:
        return {}
    if not isinstance(value, dict):
        raise RuleError(f"{where} must be a mapping.")
    unknown = sorted(str(key) for key in value if key not in allowed)
    if unknown:
        raise RuleError(f"{where} has unknown keys: {', '.join(unknown)}.")
    return value


def _integer(value: Any, where: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise RuleError(f"{where} must be a whole number from {low} to {high}.")
    return value


def parse_rule(text: str) -> dict[str, Any]:
    """Validate rule YAML and return the normalized rule with defaults filled in."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_RULE_BYTES:
        raise RuleError("A rule must be YAML text of at most 8 KB.")
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise RuleError(f"The rule is not valid YAML: {str(exc).splitlines()[0][:200]}") from exc
    top = _mapping(raw, "The rule", _TOP_KEYS, required=True)
    rule_id = top.get("id")
    if not isinstance(rule_id, str) or not _RULE_ID.fullmatch(rule_id):
        raise RuleError("id must be 1-64 lowercase letters, digits or dashes.")
    name = top.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise RuleError("name must be text of at most 120 characters.")
    enabled = top.get("enabled", True)
    if not isinstance(enabled, bool):
        raise RuleError("enabled must be true or false.")

    when_raw = _mapping(top.get("when"), "when", _WHEN_KEYS, required=True)
    event = when_raw.get("event")
    if event not in EVENTS:
        raise RuleError(f"when.event must be one of {', '.join(EVENTS)}; got {event!r}.")
    when: dict[str, Any] = {"event": event}
    if "environments" in when_raw:
        environments = when_raw["environments"]
        if (not isinstance(environments, list) or not environments or len(environments) > 20
                or not all(isinstance(e, str) and 0 < len(e) <= 64 for e in environments)):
            raise RuleError("when.environments must be a list of up to 20 environment names.")
        when["environments"] = environments
    if "min_events" in when_raw:
        if event not in ISSUE_EVENTS:
            raise RuleError("when.min_events is only for issue events.")
        when["min_events"] = _integer(when_raw["min_events"], "when.min_events", 1, 1_000_000)
    if "min_increase_pct" in when_raw:
        if event != "route_p95_regression":
            raise RuleError("when.min_increase_pct is only for route_p95_regression.")
        when["min_increase_pct"] = _integer(when_raw["min_increase_pct"], "when.min_increase_pct", 1, 1000)

    then_raw = _mapping(top.get("then"), "then", _THEN_KEYS)
    severity = then_raw.get("severity", "from_count")
    if severity not in SEVERITIES:
        raise RuleError(f"then.severity must be one of {', '.join(SEVERITIES)}.")
    due_days = then_raw.get("due_days")
    if due_days is not None:
        due_days = _integer(due_days, "then.due_days", 0, 30)
    assign = then_raw.get("assign", list(ASSIGN_SOURCES))
    if (not isinstance(assign, list) or not assign or len(set(assign)) != len(assign)
            or any(source not in ASSIGN_SOURCES for source in assign)):
        raise RuleError(f"then.assign must list some of {', '.join(ASSIGN_SOURCES)}, each once.")

    verify_raw = _mapping(top.get("verify"), "verify", _VERIFY_KEYS)
    quiet_hours = _integer(verify_raw.get("quiet_hours", DEFAULT_QUIET_HOURS), "verify.quiet_hours", 1, 720)
    return {"id": rule_id, "name": name.strip(), "enabled": enabled, "when": when,
            "then": {"severity": severity, "due_days": due_days, "assign": assign},
            "verify": {"quiet_hours": quiet_hours}}
