"""How an improvement plan shows the project getting better (.archcore/check-in-calendar/check-in-improvement-plan.spec.md).

Two measures, both computed, never the model's:

* the project scorecard: each metric over the plan's evidence period (the baseline) and over the same-length
  window ending now;
* each finished task's outcome: its own metric before the work and over an observation window after it closed.

Nothing unknown is shown as better: a value that could not be read is ``available: false`` and a task without data on
both sides, or with fewer than 3 days of it, is ``not_measurable``.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median
from typing import Any

from checkins.plan_evidence import ACTIVE_STATUSES, Period, Sources, cq_id, newest_done_check
from checkins.store import parse_time
from modules.registry import ModuleOff

# key -> (direction, label); direction says which way is better.
METRICS: dict[str, tuple[str, str]] = {
    "weighted_risk": ("lower", "Weighted risk of the plan's evidence"),
    "evidence_resolved": ("higher", "Share of the plan's evidence resolved"),
    "active_checkins": ("lower", "Active check-ins"),
    "critical_high_checkins": ("lower", "Active critical and high check-ins"),
    "overdue_checkins": ("lower", "Overdue check-ins"),
    "median_hours_to_resolve": ("lower", "Median hours to resolve"),
    "reopen_rate": ("lower", "Reopen rate"),
    "dismiss_rate": ("lower", "Dismiss rate"),
    "cq_overall_score": ("higher", "Code quality score"),
    "cq_lowest_category": ("higher", "Lowest code quality category score"),
    "gate_blocking": ("lower", "Release gate blocking findings"),
    "gate_needs_acceptance": ("lower", "Release gate findings awaiting acceptance"),
    "slow_routes": ("lower", "Routes with p95 up 15% or more"),
    "worst_p95_increase_pct": ("lower", "Largest route p95 increase (%)"),
    "untracked_sentry_issues": ("lower", "Sentry issues seen without a check-in"),
}
LIVE_METRICS = ("weighted_risk", "evidence_resolved", "active_checkins", "critical_high_checkins", "overdue_checkins",
                "median_hours_to_resolve", "reopen_rate", "dismiss_rate")
IMPROVED_BY = 0.2
MIN_DAYS = 3.0
MIN_WINDOW_DAYS, MAX_WINDOW_DAYS = 7, 14


def _metric(key: str, value: Any) -> dict[str, Any]:
    return {"value": value, "available": value is not None, "direction": METRICS[key][0], "label": METRICS[key][1]}


def _unavailable(keys: tuple[str, ...], exc: Exception | None = None) -> dict[str, dict[str, Any]]:
    off = {"reason": str(exc)} if isinstance(exc, ModuleOff) else {}
    return {key: {**_metric(key, None), **off} for key in keys}


def _in(window: Period, value: str | None) -> bool:
    return window.holds(value)


# ---- the scorecard ----------------------------------------------------------------------------------------------------

def evidence_metrics(evidence: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    total = len(evidence)
    present = [row for row in evidence if row["state"] in ("present", "unknown")]
    closed = sum(1 for row in evidence if row["state"] in ("resolved", "accepted"))
    return {"weighted_risk": _metric("weighted_risk", round(sum(row["score"] for row in present), 1)),
            "evidence_resolved": _metric("evidence_resolved", round(closed / total, 2) if total else None)}


def checkin_metrics(rows: list[dict[str, Any]], window: Period) -> dict[str, dict[str, Any]]:
    active = [row for row in rows if row["status"] in ACTIVE_STATUSES]
    overdue = [row for row in active if row.get("due_at") and parse_time(row["due_at"]) < window.end]
    resolved = [row for row in rows if row["status"] == "resolved" and _in(window, row["status_at"])]
    hours = [(parse_time(row["status_at"]) - parse_time(row["created_at"])).total_seconds() / 3600 for row in resolved]
    touched = [row for row in rows if _in(window, row["updated_at"])]
    closed = [row for row in rows if row["status"] in ("resolved", "dismissed") and _in(window, row["status_at"])]
    return {
        "active_checkins": _metric("active_checkins", len(active)),
        "critical_high_checkins": _metric("critical_high_checkins",
                                          sum(1 for row in active if row["severity"] in ("critical", "high"))),
        "overdue_checkins": _metric("overdue_checkins", len(overdue)),
        "median_hours_to_resolve": _metric("median_hours_to_resolve", round(median(hours), 1) if hours else None),
        "reopen_rate": _metric("reopen_rate", round(sum(1 for row in touched if row.get("reopen_count")) / len(touched), 2)
                               if touched else None),
        "dismiss_rate": _metric("dismiss_rate", round(sum(1 for row in closed if row["status"] == "dismissed")
                                                      / len(closed), 2) if closed else None),
    }


def source_metrics(sources: Sources, project_id: str, window: Period) -> dict[str, dict[str, Any]]:
    """The metrics read from other stores; each group is unavailable on its own when its store fails."""
    result: dict[str, dict[str, Any]] = {}
    try:
        report = next((row for row in sources.reports(project_id) if parse_time(row["created_at"]) <= window.end), None)
        scores = [value.get("score") for value in ((report or {}).get("categories") or {}).values()
                  if isinstance(value, dict) and isinstance(value.get("score"), (int, float))]
        result["cq_overall_score"] = _metric("cq_overall_score", (report or {}).get("overall_score"))
        result["cq_lowest_category"] = _metric("cq_lowest_category", min(scores) if scores else None)
    except Exception as exc:  # noqa: BLE001
        result.update(_unavailable(("cq_overall_score", "cq_lowest_category"), exc))
    try:
        check = newest_done_check(sources, project_id)
        findings = [f for f in sources.gate_findings(check) if not f.get("acceptance")] if check else None
        result["gate_blocking"] = _metric("gate_blocking", None if findings is None else
                                          sum(1 for f in findings if f.get("effect") == "blocks"))
        result["gate_needs_acceptance"] = _metric("gate_needs_acceptance", None if findings is None else
                                                  sum(1 for f in findings if f.get("effect") == "needs_acceptance"))
    except Exception as exc:  # noqa: BLE001
        result.update(_unavailable(("gate_blocking", "gate_needs_acceptance"), exc))
    try:
        comparison = sources.route_comparison(project_id)
        rows = comparison["routes"] if comparison.get("baseline_revision") else None
        result["slow_routes"] = _metric("slow_routes", None if rows is None else
                                        sum(1 for row in rows if row["increase_pct"] >= 15))
        result["worst_p95_increase_pct"] = _metric("worst_p95_increase_pct", None if not rows else
                                                   max(row["increase_pct"] for row in rows))
    except Exception as exc:  # noqa: BLE001
        result.update(_unavailable(("slow_routes", "worst_p95_increase_pct"), exc))
    try:
        from checkins.sentry import fingerprint

        tracked = {row["fingerprint"] for row in sources.checkins(project_id)}
        result["untracked_sentry_issues"] = _metric("untracked_sentry_issues", sum(
            1 for issue in sources.sentry_issues(project_id)
            if _in(window, issue.get("last_seen")) and fingerprint(issue["issue_id"]) not in tracked))
    except Exception:  # noqa: BLE001
        result.update(_unavailable(("untracked_sentry_issues",)))
    return result


def project_metrics(sources: Sources, project_id: str, window: Period, evidence: list[dict[str, Any]], *,
                    with_sources: bool = True) -> dict[str, dict[str, Any]]:
    metrics = {**evidence_metrics(evidence)}
    try:
        metrics.update(checkin_metrics(sources.checkins(project_id), window))
    except Exception:  # noqa: BLE001
        metrics.update(_unavailable(LIVE_METRICS[2:]))
    if with_sources:
        metrics.update(source_metrics(sources, project_id, window))
    return metrics


def scorecard(baseline: dict[str, dict[str, Any]], now: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Baseline against now, metric by metric; a delta only when both sides are known."""
    rows = []
    for key, (direction, label) in METRICS.items():
        before, after = (baseline.get(key) or {}).get("value"), (now.get(key) or {}).get("value")
        delta = round(after - before, 2) if before is not None and after is not None else None
        better = None if not delta else (delta < 0) == (direction == "lower")
        rows.append({"key": key, "label": label, "direction": direction, "baseline": before, "now": after,
                     "delta": delta, "better": better})
    return rows


# ---- per-task outcome --------------------------------------------------------------------------------------------------

def observation_days(period: Period) -> int:
    return int(min(max(round(period.days), MIN_WINDOW_DAYS), MAX_WINDOW_DAYS))


def measure_kind(task: dict[str, Any], evidence: dict[str, dict[str, Any]]) -> str:
    kinds = []
    for ref in task["evidence_ids"]:
        row = evidence.get(ref)
        if row is None:
            continue
        facts = row["baseline"]["facts"]
        if row["source"] == "sentry" or facts.get("check_in_source") == "sentry":
            kinds.append("sentry")
        elif row["source"] == "routes" or facts.get("check_in_source") == "runtime":
            kinds.append("route")
        elif row["source"] == "checkins":
            kinds.append("recurrence")
        else:
            kinds.append({"code_quality": "code_quality", "gate": "gate", "contracts": "contract"}[row["source"]])
    order = ("sentry", "route", "recurrence", "code_quality", "gate", "contract")
    return max(order, key=lambda kind: (kinds.count(kind), -order.index(kind))) if kinds else "recurrence"


def _issue_ids(task: dict[str, Any], evidence: dict[str, dict[str, Any]]) -> list[str]:
    ids = []
    for ref in task["evidence_ids"]:
        facts = (evidence.get(ref) or {}).get("baseline", {}).get("facts", {})
        if facts.get("issue_id"):
            ids.append(str(facts["issue_id"]))
    return ids


def _route_ids(task: dict[str, Any], evidence: dict[str, dict[str, Any]]) -> list[str]:
    return [str(facts["route_id"]) for facts in ((evidence.get(ref) or {}).get("baseline", {}).get("facts", {})
                                                 for ref in task["evidence_ids"]) if facts.get("route_id")]


def _linked(task: dict[str, Any], evidence: dict[str, dict[str, Any]], source: str) -> list[dict[str, Any]]:
    return [evidence[ref] for ref in task["evidence_ids"] if ref in evidence and evidence[ref]["source"] == source]


def before_value(task: dict[str, Any], evidence: dict[str, dict[str, Any]], plan: dict[str, Any], sources: Sources,
                 now: datetime) -> dict[str, Any]:
    """What the task's metric was before the work, recorded when the task closes."""
    kind = measure_kind(task, evidence)
    period = Period.from_dict(plan["period"])
    generated = parse_time(plan["created_at"])
    if kind == "sentry":
        ids = set(_issue_ids(task, evidence))
        issues = [issue for issue in sources.sentry_issues(plan["project_id"]) if issue["issue_id"] in ids]
        rates = []
        for issue in issues:
            first = parse_time(issue["first_seen"]) if issue.get("first_seen") else period.start
            days = (generated - first).total_seconds() / 86400
            if days >= MIN_DAYS:
                rates.append(_baseline_count(evidence, issue["issue_id"]) / days)
        return {"kind": kind, "value": round(sum(rates), 2) if rates else None, "unit": "events/day",
                "counts_at_close": {issue["issue_id"]: int(issue.get("count") or 0) for issue in issues}}
    if kind == "route":
        values = [float(row["baseline"]["facts"].get("current_p95_ms") or 0) for row in _linked(task, evidence, "routes")]
        values += [float(row["baseline"]["facts"].get("current_p95_ms") or 0) for row in _linked(task, evidence, "checkins")]
        values = [value for value in values if value > 0]
        return {"kind": kind, "value": round(max(values), 1) if values else None, "unit": "ms p95"}
    if kind == "recurrence":
        count = _recurrences(task, evidence, sources, plan["project_id"], period)
        return {"kind": kind, "value": round(count / period.days, 3) if period.days >= MIN_DAYS else None,
                "unit": "check-ins/day"}
    if kind == "code_quality":
        value = sum(int(row["baseline"]["facts"].get("occurrences") or 1) for row in _linked(task, evidence, "code_quality"))
        return {"kind": kind, "value": value, "unit": "findings"}
    if kind == "gate":
        return {"kind": kind, "value": len(_linked(task, evidence, "gate")), "unit": "findings"}
    return {"kind": kind, "value": len(_linked(task, evidence, "contracts")), "unit": "breaking changes"}


def _baseline_count(evidence: dict[str, dict[str, Any]], issue_id: str) -> int:
    for row in evidence.values():
        facts = row["baseline"]["facts"]
        if str(facts.get("issue_id")) == issue_id:
            return int(facts.get("event_count") or 0)
    return 0


def _recurrences(task: dict[str, Any], evidence: dict[str, dict[str, Any]], sources: Sources, project_id: str,
                 window: Period) -> int:
    """Check-ins of the task's rules (or its own check-ins, without a rule) created in the window."""
    linked = _linked(task, evidence, "checkins")
    rules = {row["baseline"]["facts"].get("rule_id") for row in linked} - {None}
    fingerprints = {row["baseline"]["facts"].get("fingerprint") for row in linked} - {None}
    return sum(1 for row in sources.checkins(project_id) if _in(window, row["created_at"])
               and (row.get("rule_id") in rules or row.get("fingerprint") in fingerprints))


def after_value(task: dict[str, Any], evidence: dict[str, dict[str, Any]], plan: dict[str, Any], sources: Sources,
                now: datetime) -> dict[str, Any]:
    """The task's metric over its observation window, which ran from closing to ``observed_until``."""
    before = task.get("outcome_before") or {}
    kind = before.get("kind") or measure_kind(task, evidence)
    window = Period(parse_time(task["done_at"]), min(parse_time(task["observed_until"]), now))
    project_id = plan["project_id"]
    if kind == "sentry":
        counts = before.get("counts_at_close") or {}
        issues = {issue["issue_id"]: issue for issue in sources.sentry_issues(project_id) if issue["issue_id"] in counts}
        if window.days < MIN_DAYS or not counts or len(issues) != len(counts):
            return {"kind": kind, "value": None}
        added = sum(max(0, int(issues[ref].get("count") or 0) - count) for ref, count in counts.items())
        return {"kind": kind, "value": round(added / window.days, 2), "unit": "events/day"}
    if kind == "route":
        ids = set(_route_ids(task, evidence))
        comparison = sources.route_comparison(project_id)
        values = [row["current_p95_ms"] for row in comparison.get("routes") or [] if row["route_id"] in ids]
        return {"kind": kind, "value": round(max(values), 1) if values else None, "unit": "ms p95"}
    if kind == "recurrence":
        if window.days < MIN_DAYS:
            return {"kind": kind, "value": None}
        count = _recurrences(task, evidence, sources, project_id, window)
        return {"kind": kind, "value": round(count / window.days, 3), "unit": "check-ins/day"}
    if kind == "code_quality":
        report = next(iter(sources.reports(project_id)), None)
        if report is None or parse_time(report["created_at"]) <= parse_time(task["done_at"]):
            return {"kind": kind, "value": None}
        wanted = set(task["evidence_ids"])
        found = sources.report_findings(project_id, report["report_id"])
        return {"kind": kind, "value": sum(1 for f in found if cq_id(f.get("rule"), f.get("file")) in wanted),
                "unit": "findings"}
    if kind == "gate":
        check = newest_done_check(sources, project_id)
        if check is None or parse_time(check.get("updated_at") or check["created_at"]) <= parse_time(task["done_at"]):
            return {"kind": kind, "value": None}
        keys = {ref.removeprefix("gate:") for ref in task["evidence_ids"] if ref.startswith("gate:")}
        return {"kind": kind, "value": sum(1 for f in sources.gate_findings(check)
                                           if f["acceptance_key"] in keys and not f.get("acceptance")),
                "unit": "findings"}
    sources_of = {row["baseline"]["facts"].get("source_id") for row in _linked(task, evidence, "contracts")}
    events = [event for event in sources.contract_events(project_id) if event["source_id"] in sources_of
              and event.get("max_severity") == "breaking" and _in(window, event.get("created_at"))]
    return {"kind": kind, "value": len(events), "unit": "breaking changes"}


def judge(before: Any, after: Any) -> str:
    """Lower is better for every task metric."""
    if before is None or after is None:
        return "not_measurable"
    if after == 0 and before > 0:
        return "improved"
    if before > 0 and after <= before * (1 - IMPROVED_BY):
        return "improved"
    if after > 0 and (before == 0 or after >= before * (1 + IMPROVED_BY)):
        return "regressed"
    return "unchanged"


def observed_until(done_at: datetime, plan: dict[str, Any]) -> datetime:
    return done_at + timedelta(days=observation_days(Period.from_dict(plan["period"])))
