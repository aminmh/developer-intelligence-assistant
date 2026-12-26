"""Internal check-in endpoints (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T6).

The web server checks project access and names the acting user in ``X-User-Id``; this service trusts the
internal secret only, like the Sentry endpoints. Only verification resolves a check-in, so ``resolved`` is
not a status a caller can set.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from checkins.store import STATUSES, CheckInStore, InvalidTransition
from telemetry.http import authorize_internal

router = APIRouter(prefix="/checkins", tags=["Check-ins"], dependencies=[Depends(authorize_internal)])

UserId = Annotated[str | None, Header(alias="X-User-Id", max_length=255)]


class TransitionBody(BaseModel):
    status: Literal["open", "in_progress", "awaiting_verification", "snoozed", "dismissed"]
    reason: str | None = Field(None, max_length=64)
    note: str | None = Field(None, max_length=2000)
    snooze_until: str | None = Field(None, max_length=64)


def _store() -> CheckInStore:
    return CheckInStore()


def _project(project_id: str) -> str:
    from telemetry.snapshot import validate_project_id

    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return project_id


def _check_in(store: CheckInStore, check_in_id: str) -> dict[str, Any]:
    try:
        return store.get(check_in_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Check-in not found.") from exc


@router.get("")
def list_check_ins(project_id: str | None = Query(None, max_length=128),
                   owner_sub: str | None = Query(None, max_length=255),
                   status: str | None = Query(None, max_length=32),
                   limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail=f"Unknown check-in status: {status}.")
    project = _project(project_id) if project_id is not None else None
    return {"check_ins": _store().list(project_id=project, owner_sub=owner_sub, status=status, limit=limit)}


@router.get("/{check_in_id}")
def get_check_in(check_in_id: str) -> dict[str, Any]:
    store = _store()
    check_in = _check_in(store, check_in_id)
    return {"check_in": check_in, "activity": store.activity(check_in_id)}


@router.post("/{check_in_id}/transition")
def transition_check_in(check_in_id: str, body: TransitionBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Move a check-in for a user: start, mark done (awaiting verification), snooze, dismiss or reopen."""
    if not x_user_id:
        raise HTTPException(status_code=400, detail="A check-in move needs the acting user (X-User-Id).")
    store = _store()
    _check_in(store, check_in_id)
    try:
        check_in = store.transition(check_in_id, body.status, actor=x_user_id, reason=body.reason, note=body.note,
                                    snooze_until=body.snooze_until)
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"check_in": check_in}


@router.get("/projects/{project_id}/owner")
def get_default_owner(project_id: str) -> dict[str, Any]:
    return {"owner_sub": _store().default_owner(_project(project_id))}


@router.put("/projects/{project_id}/owner")
def set_default_owner(project_id: str, owner_sub: str | None = Body(None, embed=True, max_length=255)) -> dict[str, Any]:
    """The owner new check-ins of the project get; null clears it."""
    store = _store()
    store.set_default_owner(_project(project_id), owner_sub or None)
    return {"owner_sub": store.default_owner(project_id)}


# ---- AI root cause (.archcore/check-in-calendar/check-in-root-cause.spec.md) --------------------------------------------

class RatingBody(BaseModel):
    rating: Literal["helpful", "not_helpful"]


def _issue(project_id: str, issue_id: str) -> dict[str, Any] | None:
    from telemetry.sentry.store import SentryIssueStore

    return next((row for row in SentryIssueStore().issues(project_id, limit=1000) if row["issue_id"] == issue_id), None)


def _analysis_deps() -> dict[str, Any]:
    from index.storage import storage
    from telemetry.registry import default_registry
    from inspection.revisions import snapshot_definitions, snapshot_symbol_definitions

    return {"registry": default_registry(), "definitions_loader": snapshot_definitions,
            "symbol_loader": snapshot_symbol_definitions,
            "archive_loader": storage.get_snapshot_archive}


def _labelled(analysis: dict[str, Any] | None) -> dict[str, Any] | None:
    return {**analysis, "label": "hypothesis"} if analysis else None


@router.get("/{check_in_id}/analysis")
def get_analysis(check_in_id: str) -> dict[str, Any]:
    store = _store()
    _check_in(store, check_in_id)
    return {"analysis": _labelled(store.analysis(check_in_id))}


@router.post("/{check_in_id}/analysis")
def start_analysis(check_in_id: str, x_user_id: UserId = None) -> dict[str, Any]:
    """Ask the remote model for a root-cause hypothesis of a Sentry check-in and store it."""
    import logging

    from checkins.root_cause import RootCauseError, analyze, gather_sources
    from infra import remote_consent
    from runtime import llm

    store = _store()
    check_in = _check_in(store, check_in_id)
    if check_in["source"] != "sentry":
        raise HTTPException(status_code=400, detail="Only check-ins from Sentry can be analyzed.")
    try:
        remote_consent.require_remote_source_allowed(check_in["project_id"])
    except remote_consent.RemoteSourceNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not llm.remote_configured():
        raise HTTPException(status_code=503, detail="No remote model is configured for analyses.")
    issue = _issue(check_in["project_id"], str(check_in["evidence"].get("issue_id") or ""))
    if issue is None:
        raise HTTPException(status_code=404, detail="The Sentry issue of this check-in is no longer stored.")
    deps = _analysis_deps()
    model_call = deps.pop("model_call", None)
    sources, _available = gather_sources(check_in["project_id"], issue, **deps)
    try:
        result, model, provider = analyze(issue, sources, **({"model_call": model_call} if model_call else {}))
    except RootCauseError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — the model's error text may echo the prompt; log the type only
        logging.getLogger(__name__).warning("checkin_analysis_failed check_in=%s error_type=%s", check_in_id,
                                            type(exc).__name__)
        raise HTTPException(status_code=502, detail="The model could not be reached. Try again.") from exc
    saved = store.save_analysis(check_in_id, result, model=model, provider=provider)
    store.log(check_in_id, x_user_id or "system", "analyzed")
    return {"analysis": _labelled(saved)}


@router.put("/{check_in_id}/analysis/rating")
def rate_analysis(check_in_id: str, body: RatingBody, x_user_id: UserId = None) -> dict[str, Any]:
    if not x_user_id:
        raise HTTPException(status_code=400, detail="A rating needs the rating user (X-User-Id).")
    store = _store()
    _check_in(store, check_in_id)
    try:
        return {"analysis": _labelled(store.rate_analysis(check_in_id, body.rating, user=x_user_id))}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="This check-in has no analysis to rate.") from exc


# ---- rules, dry runs and the owner map (.archcore/check-in-calendar/check-in-rules.spec.md) --------------------------

DRY_RUN_DAYS = 7


class RulesBody(BaseModel):
    rules: list[str] = Field(max_length=50)


class DryRunBody(BaseModel):
    rule: str = Field(max_length=16_384)


class OwnerMapBody(BaseModel):
    owner_map: dict[str, str]


def _rule_store():
    from checkins.rules import RuleStore

    return RuleStore(_store().path)


def _recent_issues(project_id: str) -> list[dict[str, Any]]:
    from telemetry.sentry.store import SentryIssueStore

    return SentryIssueStore().issues(project_id, limit=1000)


@router.get("/projects/{project_id}/rules")
def list_rules(project_id: str) -> dict[str, Any]:
    return {"rules": _rule_store().rules(_project(project_id))}


@router.put("/projects/{project_id}/rules")
def save_rules(project_id: str, body: RulesBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Replace the project's rule list; each changed rule becomes a new version (spec 2, F1)."""
    from checkins.rules import RuleError

    if not x_user_id:
        raise HTTPException(status_code=400, detail="Saving rules needs the acting user (X-User-Id).")
    try:
        return {"rules": _rule_store().save_all(_project(project_id), body.rules, user=x_user_id)}
    except RuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class DraftBody(BaseModel):
    description: str = Field(..., min_length=1, max_length=1500)


@router.post("/projects/{project_id}/rules/draft")
def draft_rule_from_description(project_id: str, body: DraftBody) -> dict[str, Any]:
    """Ask the remote model for rule YAML that matches a description; the rule is returned, never saved."""
    import logging

    from checkins.rule_draft import RuleDraftError, draft_rule
    from infra import remote_consent
    from runtime import llm

    project = _project(project_id)
    try:
        remote_consent.require_remote_source_allowed(project)
    except remote_consent.RemoteSourceNotAllowed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not llm.remote_configured():
        raise HTTPException(status_code=503, detail="No remote model is configured for drafting rules.")
    taken = [rule["id"] for rule in _rule_store().rules(project)]
    try:
        return draft_rule(body.description, taken, model_call=_draft_model_call())
    except RuleDraftError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — the model's error text may echo the prompt; log the type only
        logging.getLogger(__name__).warning("checkin_rule_draft_failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="The model could not be reached. Try again.") from exc


def _draft_model_call():
    from runtime.llm import complete_with_model

    return lambda prompt, **kwargs: tuple(complete_with_model(prompt, **kwargs))


@router.get("/projects/{project_id}/rules/stats")
def rules_stats(project_id: str) -> dict[str, Any]:
    """Opened, dismissed and resolved check-ins per rule, with rules that need tuning flagged (digest spec 6-7)."""
    from checkins.stats import rule_stats

    return {"stats": rule_stats(_store(), _project(project_id))}


@router.get("/projects/{project_id}/rules/{rule_id}/versions")
def rule_versions(project_id: str, rule_id: str) -> dict[str, Any]:
    return {"versions": _rule_store().versions(_project(project_id), rule_id[:64])}


@router.post("/projects/{project_id}/rules/dry-run")
def dry_run_rule(project_id: str, body: DryRunBody) -> dict[str, Any]:
    """The stored issues seen in the last 7 days that the rule would act on; nothing is created (spec 14, F3)."""
    from datetime import datetime, timedelta, timezone

    from checkins.rules import RuleError, match_issue, parse_rule
    from checkins.sentry import fingerprint, in_backlog
    from checkins.store import parse_time

    project = _project(project_id)
    try:
        rule = {**parse_rule(body.rule), "enabled": True}  # a disabled rule can be tried before it is switched on
    except RuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    store = _store()
    if rule["when"]["event"] == "route_p95_regression":
        return _dry_run_routes(project, rule, store)
    since = datetime.now(timezone.utc) - timedelta(days=DRY_RUN_DAYS)
    recent = [issue for issue in _recent_issues(project)
              if issue.get("last_seen") and parse_time(issue["last_seen"]) >= since]
    matches, backlog = [], 0
    cutoff = store.backlog_cutoff(project)
    for issue in recent:
        existing = store.find(project, fingerprint(issue["issue_id"]))
        if not match_issue(rule, issue, has_check_in=existing is not None):
            continue
        if existing is None and rule["when"]["event"] != "issue_regression" and in_backlog(issue, cutoff):
            backlog += 1  # older than the project's first sync: left to the improvement plan (spec 23)
            continue
        if existing is not None and existing["status"] != "resolved":
            continue  # already tracked and open: the rule would change nothing
        matches.append({"issue_id": issue["issue_id"], "exception_type": issue.get("exception_type"),
                        "environment": issue.get("environment"), "count": issue.get("count"),
                        "last_seen": issue.get("last_seen"), "action": "reopen" if existing else "create"})
    return {"rule": rule, "checked": len(recent), "days": DRY_RUN_DAYS, "matches": matches, "backlog": backlog}


def _route_comparison(project_id: str) -> dict[str, Any]:
    from checkins.latency import compare_routes, runtime_route_summary
    from telemetry.registry import default_registry

    return compare_routes(project_id, default_registry().project_revisions(project_id), runtime_route_summary)


def _dry_run_routes(project_id: str, rule: dict[str, Any], store: Any) -> dict[str, Any]:
    """The routes a route rule would open trend check-ins for now (check-in-rules spec 19)."""
    from checkins.latency import regressions
    from modules.registry import ModuleOff

    try:
        comparison = _route_comparison(project_id)
    except ModuleOff as exc:
        raise HTTPException(status_code=503, detail=f"The rule cannot be tried without route latency. {exc}") from exc
    except Exception as exc:  # noqa: BLE001 — Runtime data missing: say so instead of claiming no regressions
        raise HTTPException(status_code=503, detail="Route latency is unavailable, so the rule cannot be tried.") from exc
    matches = []
    for row in regressions(comparison, rule["when"].get("min_increase_pct", 15)):
        existing = store.find(project_id, f"route:{row['route_id']}")
        if existing is not None and existing["status"] != "resolved":
            continue
        matches.append({**row, "action": "reopen" if existing else "create"})
    return {"rule": rule, "checked": len(comparison["routes"]), "matches": matches,
            "current_revision": comparison["current_revision"], "baseline_revision": comparison["baseline_revision"]}


@router.get("/projects/{project_id}/owner-map")
def get_owner_map(project_id: str) -> dict[str, Any]:
    return {"owner_map": _store().owner_map(_project(project_id))}


@router.put("/projects/{project_id}/owner-map")
def save_owner_map(project_id: str, body: OwnerMapBody) -> dict[str, Any]:
    try:
        return {"owner_map": _store().set_owner_map(_project(project_id), body.owner_map)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---- Sentry backlog (.archcore/check-in-calendar/check-in-rules.spec.md 23-26) ------------------------------------------

BACKLOG_SAMPLE = 10


class BacklogBody(BaseModel):
    expected: int = Field(ge=1, le=100_000)


@router.get("/projects/{project_id}/backlog")
def get_backlog(project_id: str) -> dict[str, Any]:
    """Untouched check-ins of issues Sentry saw before the project's first sync, which the plan can take over."""
    store = _store()
    project = _project(project_id)
    items = store.untouched_backlog(project)
    return {"cutoff": store.backlog_cutoff(project), "count": len(items),
            "sample": [{key: item[key] for key in ("id", "title", "severity", "due_at", "held")}
                       for item in sorted(items, key=lambda row: row["title"])[:BACKLOG_SAMPLE]]}


@router.post("/projects/{project_id}/backlog/release")
def release_backlog(project_id: str, body: BacklogBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Take untouched backlog check-ins off the calendar; their issues stay in Sentry for the improvement plan.

    ``expected`` is the count the person confirmed: if the backlog changed since, nothing is removed (409).
    """
    import logging

    if not x_user_id:
        raise HTTPException(status_code=400, detail="Moving the backlog needs the acting user (X-User-Id).")
    store = _store()
    project = _project(project_id)
    items = store.untouched_backlog(project)
    if len(items) != body.expected:
        raise HTTPException(status_code=409, detail=f"The backlog now holds {len(items)} check-ins, not "
                                                    f"{body.expected}. Review it again before moving it.")
    removed = store.remove_untouched_backlog(project, [item["id"] for item in items])
    logging.getLogger(__name__).info("checkin_backlog_released project=%s user=%s removed=%s", project, x_user_id,
                                     removed)
    return {"removed": removed, "count": len(store.untouched_backlog(project))}


# ---- source events (.archcore/check-in-calendar/check-in-source-events.spec.md) -----------------------------------------

class EventsBody(BaseModel):
    source: str = Field(max_length=32)
    events: list[dict[str, Any]] = Field(max_length=200)
    complete_types: list[str] = Field(default_factory=list, max_length=8)


@router.post("/projects/{project_id}/events")
def post_events(project_id: str, body: EventsBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Apply one batch of source events; the whole batch is validated before anything changes (spec F3)."""
    from checkins.events import SOURCES, EventError, derive_from_events, normalize_event
    from checkins.rules import SOURCE_EVENTS

    project = _project(project_id)
    if body.source not in SOURCES:
        raise HTTPException(status_code=400, detail=f"source must be one of {', '.join(SOURCES)}.")
    unknown = [type_ for type_ in body.complete_types if type_ not in SOURCE_EVENTS]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown complete type: {unknown[0]}.")
    try:
        events = [normalize_event(raw) for raw in body.events]
    except EventError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if any(event["source"] != body.source for event in events):
        raise HTTPException(status_code=400, detail="Every event in a batch must come from the batch's source.")
    counts = derive_from_events(project, body.source, events, _store(), complete_types=body.complete_types,
                                sync_owner=x_user_id)
    return {"counts": counts}



# ---- the daily digest and the weekly budget (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md) ------

class DigestBody(BaseModel):
    email: str = Field(max_length=254)
    hour_utc: int
    weekly_budget: int | None = None


def _acting_user(x_user_id: str | None) -> str:
    if not x_user_id:
        raise HTTPException(status_code=400, detail="The digest belongs to the acting user (X-User-Id).")
    return x_user_id


@router.get("/digest/subscription")
def get_digest_subscription(x_user_id: UserId = None) -> dict[str, Any]:
    from checkins.digest import DigestSubscriptions, smtp_settings

    user = _acting_user(x_user_id)
    store = _store()
    return {"subscription": DigestSubscriptions(store.path).subscription(user), "weekly_budget": store.weekly_budget(user),
            "smtp_configured": smtp_settings() is not None}


@router.put("/digest/subscription")
def save_digest_subscription(body: DigestBody, x_user_id: UserId = None) -> dict[str, Any]:
    """Subscribe the acting user to the daily digest and set their weekly budget (spec F3)."""
    from checkins.digest import DigestSubscriptions, smtp_settings

    user = _acting_user(x_user_id)
    store = _store()
    subscriptions = DigestSubscriptions(store.path)
    try:
        subscriptions.validate(body.email, body.hour_utc)  # check everything before writing anything
        if body.weekly_budget is not None:
            store.set_weekly_budget(user, body.weekly_budget)
        subscription = subscriptions.subscribe(user, body.email, body.hour_utc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"subscription": subscription, "weekly_budget": store.weekly_budget(user),
            "smtp_configured": smtp_settings() is not None}


@router.delete("/digest/subscription")
def delete_digest_subscription(x_user_id: UserId = None) -> dict[str, Any]:
    from checkins.digest import DigestSubscriptions

    return {"unsubscribed": DigestSubscriptions(_store().path).unsubscribe(_acting_user(x_user_id))}


@router.get("/digest/preview")
def preview_digest(x_user_id: UserId = None) -> dict[str, Any]:
    """What the acting user's next digest would say, whether or not SMTP is configured."""
    from datetime import datetime, timedelta, timezone

    from checkins.digest import DigestSubscriptions, build_digest
    from checkins.store import parse_time

    user = _acting_user(x_user_id)
    store = _store()
    subscription = DigestSubscriptions(store.path).subscription(user)
    now = datetime.now(timezone.utc)
    since = parse_time(subscription["last_sent_at"]) if subscription and subscription["last_sent_at"] else now - timedelta(days=1)
    digest = build_digest(store, user, since=since, now=now, app_url=_app_url())
    return {"subject": digest["subject"], "text": digest["text"], "count": digest["count"]}


def _app_url() -> str:
    import os

    return os.environ.get("CHECKIN_APP_URL") or os.environ.get("WEB_ORIGIN") or "http://localhost:3000"
