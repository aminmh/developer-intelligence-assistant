"""The evidence pack an improvement plan is written from (.archcore/check-in-calendar/check-in-improvement-plan.spec.md).

Each item has a stable id that survives a new report or check, so a later read can tell whether the problem is
still there: ``checkin:<id>``, ``gate:<acceptance_key>``, ``cq:<hash of rule and file>``, ``route:<route_id>``,
``sentry:<issue_id>`` and ``contract:<event_id>``. Only evidence observed inside the period the developer chose is
kept. A store that cannot be read is noted in the coverage and skipped; it never fails the pack.

``Sources`` is the one seam to the other stores; tests replace its methods.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable

from checkins.plan_priority import item_score
from checkins.store import CheckInStore, parse_time
from modules.registry import ModuleOff, require_on

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("open", "in_progress", "awaiting_verification", "snoozed")
SOURCE_CAPS = {"checkins": 60, "gate": 30, "code_quality": 30, "routes": 15, "sentry": 30, "contracts": 10}
SOURCES = tuple(SOURCE_CAPS)
MAX_ITEMS = 150
MAX_TITLE = 200
MIN_INCREASE_PCT = 15.0
DEFAULT_PERIOD_DAYS = 30
MAX_PERIOD_DAYS = 180
GATE_SEVERITY = {"blocker": "critical", "high": "high", "medium": "medium", "low": "low"}
CQ_SEVERITY = {"critical": "critical", "error": "high", "high": "high", "warning": "medium", "medium": "medium"}


class PlanInputError(ValueError):
    """The request cannot be planned as asked; the message is safe to show."""


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime

    @property
    def days(self) -> float:
        return max((self.end - self.start).total_seconds() / 86400, 0.0)

    def holds(self, value: str | None) -> bool:
        if not value:
            return False
        try:
            moment = parse_time(value)
        except (TypeError, ValueError):
            return False
        return self.start <= moment <= self.end

    def as_dict(self) -> dict[str, str]:
        return {"from": self.start.isoformat(), "to": self.end.isoformat()}

    @classmethod
    def from_dict(cls, value: dict[str, str]) -> "Period":
        return cls(parse_time(value["from"]), parse_time(value["to"]))

    def ending(self, end: datetime) -> "Period":
        """A window of the same length that ends at ``end``."""
        return Period(end - (self.end - self.start), end)


def parse_period(period_from: str | None, period_to: str | None, *, now: datetime | None = None) -> Period:
    """The developer's evidence period: whole UTC days, at most 180, ending no later than today (default: 30 days)."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    try:
        last = date.fromisoformat(period_to) if period_to else now.date()
        first = date.fromisoformat(period_from) if period_from else last - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
    except (TypeError, ValueError) as exc:
        raise PlanInputError("The evidence period needs dates as YYYY-MM-DD.") from exc
    if last > now.date():
        raise PlanInputError("The evidence period cannot end in the future.")
    if first > last:
        raise PlanInputError("The evidence period starts after it ends.")
    if (last - first).days + 1 > MAX_PERIOD_DAYS:
        raise PlanInputError(f"The evidence period is at most {MAX_PERIOD_DAYS} days.")
    end = min(datetime.combine(last, time.max, tzinfo=timezone.utc), now)
    return Period(datetime.combine(first, time.min, tzinfo=timezone.utc), end)


def redact(text: Any, limit: int = MAX_TITLE) -> str:
    from inspection.source_context import redact_source

    return " ".join(redact_source(str(text or "")).split())[:limit]


def cq_id(rule: Any, file: Any) -> str:
    """Rule and file only: the line moves with every edit above it, which must not look like a fix."""
    return "cq:" + hashlib.sha256(f"{rule or ''}\x1f{file or ''}".encode()).hexdigest()[:16]


class Sources:
    """Reads of the stores the plan draws on. Each method raises when its store is unavailable."""

    def __init__(self, store: CheckInStore):
        self.store = store

    def checkins(self, project_id: str) -> list[dict[str, Any]]:
        return self.store.list(project_id=project_id, limit=1000)

    def regression_checks(self, project_id: str) -> list[dict[str, Any]]:
        require_on("regression")
        from regression.store import RegressionStore

        return RegressionStore().list(project_id, limit=20)

    def gate_findings(self, check: dict[str, Any]) -> list[dict[str, Any]]:
        require_on("release-gate")
        from release.gate import evaluate
        from release.store import default_store

        return evaluate(check, store=default_store())["findings"]

    def reports(self, project_id: str) -> list[dict[str, Any]]:
        require_on("code-quality")
        from code_quality.service import ReportStore

        return ReportStore().history(project_id)

    def report_findings(self, project_id: str, report_id: str) -> list[dict[str, Any]]:
        """The report's open findings, without the ones reviewers marked false positive."""
        require_on("code-quality")
        from code_quality.ai_suggestions import plan_input
        from code_quality.false_positives import FalsePositiveStore
        from code_quality.service import ReportStore

        report = ReportStore().get_report(project_id, report_id) or {}
        return plan_input(report, FalsePositiveStore().active_for(project_id))["findings"]

    def route_comparison(self, project_id: str) -> dict[str, Any]:
        from checkins.latency import compare_routes, runtime_route_summary
        from telemetry.registry import default_registry

        return compare_routes(project_id, default_registry().project_revisions(project_id), runtime_route_summary)

    def sentry_issues(self, project_id: str) -> list[dict[str, Any]]:
        from telemetry.sentry.store import SentryIssueStore

        return SentryIssueStore().issues(project_id, limit=1000)

    def contract_events(self, project_id: str) -> list[dict[str, Any]]:
        """Committed contract changes of the contracts attached to the project, newest first."""
        require_on("frontend")
        from api_contracts.service import contract_service

        store = contract_service.store
        source_ids = sorted({row["source_id"] for row in store.list_attachments(project_id=project_id)})
        return store.list_events(source_ids, kinds=("contract",))


# ---- per-source readers ------------------------------------------------------------------------------------------------

def _overdue_days(due_at: str | None, now: datetime) -> float:
    if not due_at:
        return 0.0
    try:
        return max((now - parse_time(due_at)).total_seconds() / 86400, 0.0)
    except (TypeError, ValueError):
        return 0.0


def read_checkins(sources: Sources, project_id: str, period: Period, now: datetime) -> list[dict[str, Any]]:
    items = []
    for row in sources.checkins(project_id):
        if row["status"] not in ACTIVE_STATUSES or not (period.holds(row["created_at"]) or period.holds(row["updated_at"])):
            continue
        evidence = row.get("evidence") or {}
        items.append({"id": f"checkin:{row['id']}", "source": "checkins", "kind": f"checkin_{row['source']}",
                      "severity": row["severity"], "title": redact(row["title"]), "observed_at": row["updated_at"],
                      "facts": {"status": row["status"], "check_in_source": row["source"],
                                "reopen_count": row.get("reopen_count") or 0,
                                "overdue_days": round(_overdue_days(row.get("due_at"), now), 1),
                                "held": bool(row.get("held")), "owner_sub": row.get("owner_sub"),
                                "rule_id": row.get("rule_id"), "fingerprint": row.get("fingerprint"),
                                "event_count": evidence.get("count"), "increase_pct": evidence.get("increase_pct"),
                                "issue_id": evidence.get("issue_id"), "route_id": evidence.get("route_id")}})
    return items


def newest_done_check(sources: Sources, project_id: str) -> dict[str, Any] | None:
    return next((row for row in sources.regression_checks(project_id) if row.get("state") == "done" and row.get("report")),
                None)


def read_gate(sources: Sources, project_id: str, period: Period, now: datetime) -> list[dict[str, Any]]:
    check = newest_done_check(sources, project_id)
    if check is None or not period.holds(check.get("updated_at") or check.get("created_at")):
        return []
    items = []
    for finding in sources.gate_findings(check):
        if finding.get("acceptance"):
            continue  # a person already accepted it: nothing left to improve
        items.append({"id": f"gate:{finding['acceptance_key']}", "source": "gate", "kind": f"gate_{finding['category']}",
                      "severity": GATE_SEVERITY.get(finding.get("severity"), "low"),
                      "title": redact(finding.get("summary")), "observed_at": check.get("updated_at"),
                      "facts": {"effect": finding.get("effect"), "origin": finding.get("origin"),
                                "category": finding.get("category"), "check_id": check.get("check_id"),
                                "contract_source_ids": sorted({str(row["source_id"]) for row in finding.get("evidence") or []
                                                               if row.get("type") == "contract_diff"
                                                               and row.get("source_id")})}})
    return items


def newest_report(sources: Sources, project_id: str) -> dict[str, Any] | None:
    return next(iter(sources.reports(project_id)), None)


def read_code_quality(sources: Sources, project_id: str, period: Period, now: datetime) -> list[dict[str, Any]]:
    report = newest_report(sources, project_id)
    if report is None or not period.holds(report.get("created_at")):
        return []
    grouped: dict[str, dict[str, Any]] = {}
    for finding in sources.report_findings(project_id, report["report_id"]):
        identifier = cq_id(finding.get("rule"), finding.get("file"))
        if identifier in grouped:
            grouped[identifier]["facts"]["occurrences"] += 1
            continue
        grouped[identifier] = {
            "id": identifier, "source": "code_quality", "kind": f"cq_{finding.get('category') or 'finding'}",
            "severity": CQ_SEVERITY.get(str(finding.get("severity") or "").lower(), "low"),
            "title": redact(f"{finding.get('rule') or 'finding'} in {finding.get('file') or 'unknown file'}: "
                            f"{finding.get('message') or ''}"),
            "observed_at": report.get("created_at"),
            "facts": {"category": finding.get("category"), "rule": finding.get("rule"), "file": finding.get("file"),
                      "occurrences": 1, "report_id": report["report_id"]}}
    return list(grouped.values())


def _route_severity(increase: float) -> str:
    return "high" if increase >= 100 else "medium" if increase >= 50 else "low"


def read_routes(sources: Sources, project_id: str, period: Period, now: datetime) -> list[dict[str, Any]]:
    comparison = sources.route_comparison(project_id)
    if not comparison.get("baseline_revision") or not period.holds(comparison.get("current_revision_created_at")):
        return []
    tracked = {row["fingerprint"] for row in sources.checkins(project_id) if row["status"] in ACTIVE_STATUSES}
    items = []
    for row in comparison["routes"]:
        if row["increase_pct"] < MIN_INCREASE_PCT or f"route:{row['route_id']}" in tracked:
            continue
        items.append({"id": f"route:{row['route_id']}", "source": "routes", "kind": "route_latency",
                      "severity": _route_severity(row["increase_pct"]),
                      "title": redact(f"{row.get('method') or ''} {row.get('route') or row['route_id']} p95 up "
                                      f"{row['increase_pct']}%"),
                      "observed_at": comparison.get("current_revision_created_at"),
                      "facts": {"increase_pct": row["increase_pct"], "current_p95_ms": row["current_p95_ms"],
                                "baseline_p95_ms": row["baseline_p95_ms"], "route_id": row["route_id"],
                                "current_revision": comparison.get("current_revision")}})
    return items


def read_sentry(sources: Sources, project_id: str, period: Period, now: datetime) -> list[dict[str, Any]]:
    from checkins.policy import severity_for
    from checkins.sentry import fingerprint, in_backlog

    tracked = {row["fingerprint"] for row in sources.checkins(project_id)}
    cutoff = sources.store.backlog_cutoff(project_id)
    issues = [issue for issue in sources.sentry_issues(project_id)
              if period.holds(issue.get("last_seen")) and fingerprint(issue["issue_id"]) not in tracked]
    issues.sort(key=lambda issue: (-int(issue.get("count") or 0), str(issue["issue_id"])))
    return [{"id": f"sentry:{issue['issue_id']}", "source": "sentry", "kind": "sentry_untracked",
             "severity": severity_for(issue),
             "title": redact(f"{issue.get('exception_type') or 'Error'}: {issue.get('normalized_message') or ''}"),
             "observed_at": issue.get("last_seen"),
             "facts": {"event_count": int(issue.get("count") or 0), "first_seen": issue.get("first_seen"),
                       "environment": issue.get("environment"), "issue_id": issue["issue_id"],
                       "backlog": in_backlog(issue, cutoff)}} for issue in issues]


def read_contracts(sources: Sources, project_id: str, period: Period, now: datetime) -> list[dict[str, Any]]:
    newest_by_source: dict[str, str] = {}
    events = sources.contract_events(project_id)
    for event in events:  # newest first
        newest_by_source.setdefault(event["source_id"], event["event_id"])
    items = []
    for event in events:
        if (event.get("max_severity") != "breaking" or not period.holds(event.get("created_at"))
                or newest_by_source[event["source_id"]] != event["event_id"]):
            continue  # a later version of the contract supersedes an older break
        items.append({"id": f"contract:{event['event_id']}", "source": "contracts", "kind": "contract_breaking",
                      "severity": "high", "title": redact(f"Breaking change to contract {event['source_id']}"),
                      "observed_at": event.get("created_at"),
                      "facts": {"source_id": event["source_id"], "summary": event.get("summary") or {}}})
    return items


READERS: dict[str, Callable[[Sources, str, Period, datetime], list[dict[str, Any]]]] = {
    "checkins": read_checkins, "gate": read_gate, "code_quality": read_code_quality, "routes": read_routes,
    "sentry": read_sentry, "contracts": read_contracts}


def _not_in_gate(contracts: list[dict[str, Any]], items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Contract breaks the release gate already reports as ``api_compatibility`` findings are left out: one problem
    is one item, and the gate finding carries the blocking effect and the acceptance (spec clause 30)."""
    in_gate = {source_id for item in items if item["source"] == "gate"
               for source_id in item["facts"].get("contract_source_ids") or []}
    kept = [item for item in contracts if item["facts"].get("source_id") not in in_gate]
    return kept, len(contracts) - len(kept)


def collect_pack(project_id: str, period: Period, sources: Sources, *, now: datetime | None = None) -> dict[str, Any]:
    """Scored items, highest first, and per-source coverage: ok, empty (nothing in the period) or unavailable."""
    now = now or datetime.now(timezone.utc)
    items: list[dict[str, Any]] = []
    coverage: dict[str, dict[str, Any]] = {}
    for name, reader in READERS.items():
        try:
            found = reader(sources, project_id, period, now)
        except ModuleOff as exc:
            coverage[name] = {"status": "unavailable", "count": 0, "reason": str(exc)}
            continue
        except Exception as exc:  # noqa: BLE001 — one missing store never fails the plan (spec F1)
            logger.warning("improvement_plan_source_unavailable project=%s source=%s error_type=%s", project_id, name,
                           type(exc).__name__)
            coverage[name] = {"status": "unavailable", "count": 0, "reason": f"{name} could not be read."}
            continue
        for item in found:
            item["score"] = item_score(item)
        found.sort(key=lambda item: (-item["score"], item["id"]))
        kept = found[:SOURCE_CAPS[name]]
        covered = 0
        if name == "contracts":
            kept, covered = _not_in_gate(kept, items)
        # evidence the gate already carries still counts as found: the source is not "empty"
        coverage[name] = {"status": "ok" if kept or covered else "empty", "count": len(kept), "total": len(found)}
        if name == "contracts" and covered:
            coverage[name]["covered_by_gate"] = covered
        items.extend(kept)
    items.sort(key=lambda item: (-item["score"], item["id"]))
    return {"items": items[:MAX_ITEMS], "coverage": coverage}
