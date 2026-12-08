"""Check-ins derived from synced Sentry issue summaries
(.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T2).

One check-in per project and Sentry issue (fingerprint ``sentry:<issue id>``). Evidence is the stored
issue summary and its permalink, never an event payload
(.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).
"""
from __future__ import annotations

from typing import Any, Callable, Iterable

from checkins.policy import assign_owner, due_at, severity_for
from checkins.store import CheckInStore, parse_time

ACTOR = "sentry"
_EVIDENCE_FIELDS = ("issue_id", "exception_type", "count", "first_seen", "last_seen", "permalink", "symbol_id",
                    "release", "environment", "revision_id")


def fingerprint(issue_id: str) -> str:
    return f"sentry:{issue_id}"


def evidence(issue: dict[str, Any]) -> dict[str, Any]:
    return {key: issue.get(key) for key in _EVIDENCE_FIELDS}


def title(issue: dict[str, Any]) -> str:
    message = (issue.get("normalized_message") or "").strip()
    return f"{issue['exception_type']}: {message}"[:300] if message else str(issue["exception_type"])[:300]


def seen_since(issue: dict[str, Any], moment: str | None) -> bool:
    """True when Sentry last saw the issue after ``moment`` (an event arrived since then)."""
    if not moment or not issue.get("last_seen"):
        return False
    try:
        return parse_time(issue["last_seen"]) > parse_time(moment)
    except ValueError:
        return False


def in_backlog(issue: dict[str, Any], cutoff: str | None) -> bool:
    """True when Sentry first saw the issue before the project's first sync (check-in-rules spec 23)."""
    if not cutoff or not issue.get("first_seen"):
        return False
    try:
        return parse_time(issue["first_seen"]) < parse_time(cutoff)
    except ValueError:
        return False


def derive_from_sentry(project_id: str, issues: Iterable[dict[str, Any]], store: CheckInStore, *,
                       owner_sub: str | None = None, rules: list[dict[str, Any]] | None = None,
                       codeowners: Callable[[dict[str, Any]], str | None] | None = None) -> dict[str, int]:
    """Open check-ins for issues the project's enabled rules match, refresh the evidence of known ones, and reopen a
    resolved check-in whose issue recurred or that Sentry marks regressed under an enabled regression rule.
    A dismissed check-in stays dismissed (.archcore/check-in-calendar/check-in-rules.spec.md 4-10).

    ``owner_sub`` is the subject that started the sync; ``codeowners`` maps an issue to its mapped CODEOWNERS member.

    Issues Sentry first saw before the project's first sync are backlog: they open a check-in only when Sentry marks
    them regressed and a regression rule matches; the rest are left to the improvement plan (spec 23-25).
    """
    from checkins.rules import RuleStore, first_match, is_regressed, match_issue

    if rules is None:
        rules = RuleStore(store.path).rules(project_id)
    counts = {"created": 0, "updated": 0, "reopened": 0, "backlog": 0}
    cutoff = store.start_backlog(project_id)
    regression_rules = [rule for rule in rules if rule["when"]["event"] == "issue_regression"]
    for issue in issues:
        key = fingerprint(issue["issue_id"])
        existing = store.find(project_id, key)
        if existing is None:
            backlog = in_backlog(issue, cutoff)
            rule = first_match(regression_rules if backlog else rules, issue)
            if rule is None and backlog:
                counts["backlog"] += 1
                continue
            if rule is not None:
                _create(store, project_id, key, issue, rule, owner_sub, codeowners)
                counts["created"] += 1
            continue
        store.update(existing["id"], title=title(issue), evidence=evidence(issue), actor=ACTOR)
        regressed = is_regressed(issue) and any(
            match_issue(rule, issue, has_check_in=True) for rule in rules if rule["when"]["event"] == "issue_regression")
        if existing["status"] == "resolved" and (seen_since(issue, existing["status_at"]) or regressed):
            store.transition(existing["id"], "open", actor=ACTOR, reason="regressed" if regressed else "new_events")
            counts["reopened"] += 1
        else:
            counts["updated"] += 1
    return counts


def _create(store: CheckInStore, project_id: str, key: str, issue: dict[str, Any], rule: dict[str, Any],
            sync_owner: str | None, codeowners: Callable[[dict[str, Any]], str | None] | None) -> None:
    then = rule["then"]
    severity = severity_for(issue) if then["severity"] == "from_count" else then["severity"]
    owner = assign_owner(then["assign"], store=store, project_id=project_id, sync_owner=sync_owner,
                         codeowners_owner=(lambda: codeowners(issue)) if codeowners else None)
    store.create(project_id, key, title=title(issue), kind="reactive", source="sentry", severity=severity,
                 evidence=evidence(issue), actor=ACTOR, owner_sub=owner, due_at=due_at(severity, days=then["due_days"]),
                 rule_id=rule["id"], rule_version=rule.get("version"), quiet_hours=rule["verify"]["quiet_hours"])
