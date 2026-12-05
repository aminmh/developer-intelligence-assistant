"""Check-in rules: YAML conditions deciding which signals become check-ins, and how
(.archcore/check-in-calendar/check-in-rules.spec.md).

A rule names one event (``new_issue``, ``issue_regression``, ``route_p95_regression``), optional filters, the
severity, due date and assignment order of the check-ins it opens, and their verification window.
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import yaml

from checkins.store import now_iso, store_path

MAX_RULE_BYTES = 8 * 1024
ISSUE_EVENTS = ("new_issue", "issue_regression")
# Normalized events from other sources (.archcore/check-in-calendar/check-in-source-events.spec.md).
SOURCE_EVENTS = ("ci_failed", "stale_pull_request", "dependabot_alert", "custom_event")
EVENTS = (*ISSUE_EVENTS, "route_p95_regression", *SOURCE_EVENTS)
DEFAULT_STALE_DAYS = 7
SEVERITIES = ("from_count", "critical", "high", "medium", "low")
ASSIGN_SOURCES = ("codeowners", "project_owner", "sync_owner")
DEFAULT_QUIET_HOURS = 72
_RULE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_TOP_KEYS = {"id", "name", "enabled", "when", "then", "verify"}
_WHEN_KEYS = {"event", "environments", "min_events", "min_increase_pct", "branches", "min_age_days", "names"}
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


def _names(value: Any, where: str, limit: int) -> list[str]:
    if (not isinstance(value, list) or not value or len(value) > 20
            or not all(isinstance(item, str) and 0 < len(item) <= limit for item in value)):
        raise RuleError(f"{where} must be a list of up to 20 names.")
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

    if "branches" in when_raw:
        if event != "ci_failed":
            raise RuleError("when.branches is only for ci_failed.")
        when["branches"] = _names(when_raw["branches"], "when.branches", 255)
    if "min_age_days" in when_raw:
        if event != "stale_pull_request":
            raise RuleError("when.min_age_days is only for stale_pull_request.")
        when["min_age_days"] = _integer(when_raw["min_age_days"], "when.min_age_days", 1, 365)
    if "names" in when_raw:
        if event != "custom_event":
            raise RuleError("when.names is only for custom_event.")
        when["names"] = _names(when_raw["names"], "when.names", 64)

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


# ---- versioned rules per project (spec clauses 1-2) ----------------------------------------------------------------------

MAX_RULES = 50


class RuleStore:
    """Every saved version of every rule, in ``checkins.sqlite``. A project that never saved rules gets the templates;
    once it saves, its own list (possibly empty) is what applies."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_rules (
                project_id TEXT NOT NULL, rule_id TEXT NOT NULL, version INTEGER NOT NULL, yaml_text TEXT,
                deleted INTEGER NOT NULL DEFAULT 0, saved_by TEXT NOT NULL, saved_at TEXT NOT NULL,
                PRIMARY KEY (project_id, rule_id, version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_rule_sets (
                project_id TEXT PRIMARY KEY, order_json TEXT NOT NULL, saved_by TEXT NOT NULL, saved_at TEXT NOT NULL)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _public(row: Any) -> dict[str, Any]:
        item = dict(row)
        deleted = bool(item["deleted"])
        base = {"version": item["version"], "deleted": deleted, "saved_by": item["saved_by"],
                "saved_at": item["saved_at"], "yaml": item["yaml_text"], "is_default": False}
        return base if deleted else {**parse_rule(item["yaml_text"]), **base}

    def rules(self, project_id: str) -> list[dict[str, Any]]:
        """The rules that apply now, in order."""
        with self._connect() as db:
            rule_set = db.execute("SELECT order_json FROM check_in_rule_sets WHERE project_id=?", (project_id,)).fetchone()
            if rule_set is None:
                return [{**parse_rule(text), "version": 0, "deleted": False, "saved_by": None, "saved_at": None,
                         "yaml": text, "is_default": True} for text in DEFAULT_RULES]
            current = []
            for rule_id in json.loads(rule_set["order_json"]):
                row = db.execute("SELECT * FROM check_in_rules WHERE project_id=? AND rule_id=? ORDER BY version DESC LIMIT 1",
                                 (project_id, rule_id)).fetchone()
                if row is not None and not row["deleted"]:
                    current.append(self._public(row))
        return current

    def versions(self, project_id: str, rule_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM check_in_rules WHERE project_id=? AND rule_id=? ORDER BY version DESC",
                              (project_id, rule_id)).fetchall()
        return [{**self._public(row), "id": rule_id} for row in rows]

    def rule(self, project_id: str, rule_id: str, version: int) -> dict[str, Any] | None:
        """One version of a rule; version 0 is the template of that id."""
        if version == 0:
            return next(({**parse_rule(t), "version": 0} for t in DEFAULT_RULES if parse_rule(t)["id"] == rule_id), None)
        with self._connect() as db:
            row = db.execute("SELECT * FROM check_in_rules WHERE project_id=? AND rule_id=? AND version=?",
                             (project_id, rule_id, version)).fetchone()
        return self._public(row) if row is not None and not row["deleted"] else None

    def save_all(self, project_id: str, texts: list[str], *, user: str) -> list[dict[str, Any]]:
        """Replace the project's rule list: validate all first, then version each changed rule and mark removed ones."""
        if not isinstance(texts, list) or len(texts) > MAX_RULES:
            raise RuleError(f"A project holds at most {MAX_RULES} rules.")
        parsed = [parse_rule(text) for text in texts]
        order = [rule["id"] for rule in parsed]
        duplicate = next((rule_id for rule_id in order if order.count(rule_id) > 1), None)
        if duplicate:
            raise RuleError(f"The rule id {duplicate} is used twice.")
        now = now_iso()
        with self._connect() as db:
            latest = {row["rule_id"]: row for row in db.execute(
                "SELECT r.* FROM check_in_rules r JOIN (SELECT rule_id, MAX(version) AS v FROM check_in_rules "
                "WHERE project_id=? GROUP BY rule_id) m ON r.rule_id=m.rule_id AND r.version=m.v WHERE r.project_id=?",
                (project_id, project_id))}
            for text, rule_id in zip(texts, order):
                last = latest.get(rule_id)
                if last is None or last["deleted"] or last["yaml_text"] != text:
                    db.execute("INSERT INTO check_in_rules (project_id, rule_id, version, yaml_text, saved_by, saved_at) "
                               "VALUES (?, ?, ?, ?, ?, ?)",
                               (project_id, rule_id, (last["version"] if last else 0) + 1, text, user, now))
            for rule_id, last in latest.items():
                if rule_id not in order and not last["deleted"]:
                    db.execute("INSERT INTO check_in_rules (project_id, rule_id, version, yaml_text, deleted, saved_by, "
                               "saved_at) VALUES (?, ?, ?, NULL, 1, ?, ?)",
                               (project_id, rule_id, last["version"] + 1, user, now))
            db.execute("INSERT INTO check_in_rule_sets (project_id, order_json, saved_by, saved_at) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT(project_id) DO UPDATE SET order_json=excluded.order_json, saved_by=excluded.saved_by, "
                       "saved_at=excluded.saved_at", (project_id, json.dumps(order), user, now))
        return self.rules(project_id)


# ---- matching (spec clauses 4-7) -----------------------------------------------------------------------------------------

def is_regressed(issue: dict[str, Any]) -> bool:
    return issue.get("substatus") == "regressed"


def match_issue(rule: dict[str, Any], issue: dict[str, Any], *, has_check_in: bool = False) -> bool:
    """Whether an enabled issue rule applies to a stored Sentry issue summary."""
    when = rule["when"]
    if not rule.get("enabled") or when["event"] not in ISSUE_EVENTS:
        return False
    if when["event"] == "new_issue" and has_check_in:
        return False
    if when["event"] == "issue_regression" and not is_regressed(issue):
        return False
    if when.get("environments") and issue.get("environment") not in when["environments"]:
        return False
    return int(issue.get("count") or 0) >= when.get("min_events", 1)


def first_match(rules: list[dict[str, Any]], issue: dict[str, Any], *, has_check_in: bool = False) -> dict[str, Any] | None:
    """The first rule in the project's order that applies (spec clause 5)."""
    return next((rule for rule in rules if match_issue(rule, issue, has_check_in=has_check_in)), None)


def match_event(rule: dict[str, Any], event: dict[str, Any]) -> bool:
    """Whether an enabled source-event rule applies to a normalized event (source-events spec 6-8)."""
    when = rule["when"]
    if not rule.get("enabled") or when["event"] not in SOURCE_EVENTS or when["event"] != event.get("type"):
        return False
    details = event.get("details") or {}
    if when.get("branches") and details.get("branch") not in when["branches"]:
        return False
    if when["event"] == "stale_pull_request" and float(details.get("age_days") or 0) < when.get("min_age_days",
                                                                                                  DEFAULT_STALE_DAYS):
        return False
    return not (when.get("names") and details.get("name") not in when["names"])
