"""Writing an improvement plan, and the weekly refresh (.archcore/check-in-calendar/check-in-improvement-plan.spec.md).

The weekly round rechecks every current plan whose newest snapshot is a week old: evidence states, task closes and
reopens, outcomes, and a new snapshot. It asks the model for a new version only where the project switched
auto-regenerate on, allows the remote model and has one configured.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable

from checkins import plan_outcomes as outcomes
from checkins.improvement_plan import candidate_owners, generate
from checkins.plan_evidence import Period, Sources, collect_pack
from checkins.plan_priority import PRIORITY_VERSION
from checkins.plan_progress import refresh
from checkins.plan_store import PlanStore
from checkins.store import CheckInStore

logger = logging.getLogger(__name__)


class NothingToPlan(ValueError):
    """No evidence in the period from any source."""


def create_plan(project_id: str, period: Period, *, checkin_store: CheckInStore, plan_store: PlanStore,
                sources: Sources, created_by: str, trigger: str = "manual",
                model_call: Callable[..., tuple[str, str, str]] | None = None,
                now: datetime | None = None) -> dict[str, Any]:
    """Collect the evidence, ask the model, and store the plan with its baseline. Raises NothingToPlan or PlanError."""
    now = now or datetime.now(timezone.utc)
    pack = collect_pack(project_id, period, sources, now=now)
    if not pack["items"]:
        raise NothingToPlan("Nothing to plan from yet: no source has evidence in this period.")
    owners = candidate_owners(checkin_store, project_id, pack["items"])
    result, model, provider = generate(pack, owners, period.as_dict(),
                                       **({"model_call": model_call} if model_call else {}))
    cited = {ref for task in result["tasks"] for ref in task["evidence_ids"]}
    evidence = [{"state": "present", "score": item["score"]} for item in pack["items"] if item["id"] in cited]
    baseline = outcomes.project_metrics(sources, project_id, period, evidence)
    return plan_store.save_plan(project_id, result, pack, period.as_dict(), model=model, provider=provider,
                                created_by=created_by, trigger=trigger, priority_version=PRIORITY_VERSION,
                                baseline=baseline, window=period.as_dict(), created_at=now.isoformat())


def _may_regenerate(project_id: str) -> bool:
    from infra import remote_consent
    from runtime import llm

    try:
        remote_consent.require_remote_source_allowed(project_id)
    except remote_consent.RemoteSourceNotAllowed:
        return False
    return llm.remote_configured()


def refresh_due_plans(checkin_store: CheckInStore, *, now: datetime | None = None,
                      sources: Sources | None = None, plan_store: PlanStore | None = None,
                      may_regenerate: Callable[[str], bool] = _may_regenerate,
                      model_call: Callable[..., tuple[str, str, str]] | None = None) -> dict[str, int]:
    now = now or datetime.now(timezone.utc)
    plans = plan_store or PlanStore(checkin_store.path)
    sources = sources or Sources(checkin_store)
    counts = {"refreshed": 0, "regenerated": 0, "failed": 0}
    for plan in plans.due_for_refresh(now):
        try:
            refresh(plans, plan, sources, now=now, snapshot=True)
            counts["refreshed"] += 1
            if plans.settings(plan["project_id"])["auto_regenerate"] and may_regenerate(plan["project_id"]):
                period = Period.from_dict(plan["period"]).ending(now)
                create_plan(plan["project_id"], period, checkin_store=checkin_store, plan_store=plans, sources=sources,
                            created_by="system:weekly", trigger="weekly", model_call=model_call, now=now)
                counts["regenerated"] += 1
        except Exception as exc:  # noqa: BLE001 — one project's failure never stops the round
            counts["failed"] += 1
            logger.warning("improvement_plan_weekly_failed project=%s error_type=%s", plan["project_id"],
                           type(exc).__name__)
    return counts
