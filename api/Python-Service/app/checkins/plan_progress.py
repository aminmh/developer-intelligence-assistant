"""Whether the plan's evidence is still there, and what that does to its tasks
(.archcore/check-in-calendar/check-in-improvement-plan.spec.md).

Each evidence id is checked at its source: a check-in resolved by verification, a gate finding gone from a newer check
(or accepted), a code-quality finding gone from a newer report, a route back within 5% of its baseline, a Sentry
issue gone or quiet for 72 hours, a breaking contract change superseded. A source that cannot be read leaves its items
as they were; ``unknown`` never counts as resolved. A task closes when every item it cites is resolved, accepted or
dismissed, and reopens when one comes back.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from checkins import plan_outcomes as outcomes
from checkins.latency import RECOVERED_WITHIN_PCT
from checkins.plan_evidence import Period, Sources, cq_id, newest_done_check
from checkins.plan_store import CLOSING_STATES, PlanStore
from checkins.store import parse_time

logger = logging.getLogger(__name__)
SENTRY_QUIET_HOURS = 72


class _Lazy:
    """One read per source per refresh; a failing source answers None."""

    def __init__(self, read: Callable[[], Any], name: str):
        self.read, self.name, self.done, self.value = read, name, False, None

    def get(self) -> Any:
        if not self.done:
            self.done = True
            try:
                self.value = self.read()
            except Exception as exc:  # noqa: BLE001 — the items of this source keep their state
                logger.warning("improvement_plan_progress_source_unavailable source=%s error_type=%s", self.name,
                               type(exc).__name__)
        return self.value


def resolve_states(plan: dict[str, Any], evidence: list[dict[str, Any]], sources: Sources,
                   now: datetime | None = None) -> dict[str, str]:
    now = now or datetime.now(timezone.utc)
    project_id, generated = plan["project_id"], parse_time(plan["created_at"])

    def newer_check() -> dict[str, Any] | None:
        check = newest_done_check(sources, project_id)
        if check is None or parse_time(check.get("updated_at") or check["created_at"]) <= generated:
            return None
        return {f["acceptance_key"]: f for f in sources.gate_findings(check)}

    def newer_report() -> set[str] | None:
        report = next(iter(sources.reports(project_id)), None)
        if report is None or parse_time(report["created_at"]) <= generated:
            return None
        return {cq_id(f.get("rule"), f.get("file")) for f in sources.report_findings(project_id, report["report_id"])}

    checkins = _Lazy(lambda: {row["id"]: row for row in sources.checkins(project_id)}, "checkins")
    gate = _Lazy(newer_check, "gate")
    report = _Lazy(newer_report, "code_quality")
    routes = _Lazy(lambda: {row["route_id"]: row for row in sources.route_comparison(project_id).get("routes") or []},
                   "routes")
    issues = _Lazy(lambda: {issue["issue_id"]: issue for issue in sources.sentry_issues(project_id)}, "sentry")
    contracts = _Lazy(lambda: sources.contract_events(project_id), "contracts")

    states = {}
    for row in evidence:
        ref, source, previous = row["evidence_id"], row["source"], row["state"]
        key = ref.split(":", 1)[1]
        state = None
        if source == "checkins":
            found = checkins.get()
            if found is not None:
                current = found.get(key)
                state = ("unknown" if current is None else "resolved" if current["status"] == "resolved"
                         else "dismissed" if current["status"] == "dismissed" else "present")
        elif source == "gate":
            findings = gate.get()
            if findings is not None:
                finding = findings.get(key)
                state = "resolved" if finding is None else "accepted" if finding.get("acceptance") else "present"
        elif source == "code_quality":
            present = report.get()
            if present is not None:
                state = "present" if ref in present else "resolved"
        elif source == "routes":
            found = routes.get()
            if found is not None:
                current = found.get(key)
                state = ("unknown" if current is None else "resolved" if current["increase_pct"] < RECOVERED_WITHIN_PCT
                         else "present")
        elif source == "sentry":
            found = issues.get()
            if found is not None:
                issue = found.get(key)
                quiet = timedelta(hours=SENTRY_QUIET_HOURS)
                state = ("resolved" if issue is None or (now - generated >= quiet and issue.get("last_seen")
                                                         and now - parse_time(issue["last_seen"]) >= quiet) else "present")
        elif source == "contracts":
            events = contracts.get()
            if events is not None:
                source_id = row["baseline"]["facts"].get("source_id")
                newest = next((event for event in events if event["source_id"] == source_id), None)
                state = ("present" if newest is None or newest["event_id"] == key
                         or newest.get("max_severity") == "breaking" else "resolved")
        states[ref] = state or previous
    return states


def refresh(store: PlanStore, plan: dict[str, Any], sources: Sources, *, now: datetime | None = None,
            snapshot: bool = False) -> dict[str, Any]:
    """Recheck the evidence, close or reopen tasks, judge finished observation windows, and optionally add a snapshot."""
    now = now or datetime.now(timezone.utc)
    evidence = store.evidence(plan["plan_id"])
    states = resolve_states(plan, evidence, sources, now)
    store.set_evidence_states(plan["plan_id"], states)
    for row in evidence:
        row["state"] = states[row["evidence_id"]]
    by_id = {row["evidence_id"]: row for row in evidence}
    counts = {"closed": 0, "reopened": 0, "judged": 0}
    for task in store.tasks(plan["plan_id"]):
        if task["status"] == "dropped":
            continue
        linked = [by_id[ref]["state"] for ref in task["evidence_ids"] if ref in by_id]
        all_closed = bool(linked) and all(state in CLOSING_STATES for state in linked)
        if task["status"] != "done" and all_closed:
            try:
                before = outcomes.before_value(task, by_id, plan, sources, now)
            except Exception:  # noqa: BLE001 — the outcome is then not measurable
                before = {"kind": outcomes.measure_kind(task, by_id), "value": None}
            store.close_task(task["task_id"], done_at=now.isoformat(),
                             observed_until=outcomes.observed_until(now, plan).isoformat(), before=before)
            counts["closed"] += 1
        elif task["status"] == "done" and not all_closed:
            store.reopen_task(task["task_id"], note="Its evidence came back.")
            counts["reopened"] += 1
        elif task["status"] == "done" and task.get("outcome") == "pending" and task.get("observed_until") \
                and parse_time(task["observed_until"]) <= now:
            try:
                after = outcomes.after_value(task, by_id, plan, sources, now)
            except Exception:  # noqa: BLE001
                after = {"kind": (task.get("outcome_before") or {}).get("kind"), "value": None}
            verdict = outcomes.judge((task.get("outcome_before") or {}).get("value"), after.get("value"))
            store.set_outcome(task["task_id"], verdict, after)
            if verdict == "regressed":
                store.reopen_task(task["task_id"], note="Its metric got worse after the work.")
            counts["judged"] += 1
    if snapshot:
        window = Period.from_dict(plan["period"]).ending(now)
        store.add_snapshot(plan["plan_id"], outcomes.project_metrics(sources, plan["project_id"], window, evidence),
                           window.as_dict())
    return counts


def view(store: PlanStore, plan: dict[str, Any], sources: Sources, *, now: datetime | None = None) -> dict[str, Any]:
    """The plan as the UI shows it: tasks, evidence, scorecard (baseline against now) and the improvement summary."""
    now = now or datetime.now(timezone.utc)
    evidence = store.evidence(plan["plan_id"])
    tasks = store.tasks(plan["plan_id"])
    snapshots = store.snapshots(plan["plan_id"])
    baseline = snapshots[0]["metrics"] if snapshots else {}
    latest = snapshots[-1]["metrics"] if len(snapshots) > 1 else {}
    window = Period.from_dict(plan["period"]).ending(now)
    # cheap metrics live; the ones read from other stores come from the newest refresh snapshot
    current = {**{key: value for key, value in latest.items() if key not in outcomes.LIVE_METRICS},
               **outcomes.project_metrics(sources, plan["project_id"], window, evidence, with_sources=False)}
    done = [task for task in tasks if task["status"] == "done"]
    resolved = sum(1 for row in evidence if row["state"] in ("resolved", "accepted"))
    dismissed = sum(1 for row in evidence if row["state"] == "dismissed")
    risk_before = (baseline.get("weighted_risk") or {}).get("value")
    risk_now = (current.get("weighted_risk") or {}).get("value")
    summary = {"tasks": len([task for task in tasks if task["status"] != "dropped"]), "tasks_done": len(done),
               "improved": sum(1 for task in done if task.get("outcome") == "improved"),
               "pending": sum(1 for task in done if task.get("outcome") == "pending"),
               "evidence_total": len(evidence), "evidence_resolved": resolved, "evidence_dismissed": dismissed,
               "weighted_risk_change_pct": (round((risk_now - risk_before) / risk_before * 100, 1)
                                            if risk_before and risk_now is not None else None)}
    from checkins.plan_links import evidence_summary, issue_index

    by_id = {row["evidence_id"]: row for row in evidence}
    issues = issue_index(sources, plan["project_id"])
    for task in tasks:
        task["evidence_summary"] = evidence_summary(task["evidence_ids"], by_id, issues)
    return {"plan": plan, "tasks": tasks, "evidence": evidence, "summary": summary,
            "scorecard": outcomes.scorecard(baseline, current),
            "trend": [{"taken_at": row["taken_at"], "kind": row["kind"],
                       "metrics": {key: value.get("value") for key, value in row["metrics"].items()}} for row in snapshots]}
