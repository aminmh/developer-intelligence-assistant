"""HTTP route of the release gate (.archcore/release/release-readiness-gate.spec.md, clauses 1, 5–6, F1).

The web server authorizes the project before proxying here (session or IDE token, clause 17);
this route also requires the internal secret and user identity, like the regression routes.
The web server sets ``x-release-can-start: true`` only for callers that may start a check;
a teammate token never does, so its reads start nothing.

Every resolvable request answers 200 with an outcome: a CI job reads ``outcome``, and an
``incomplete`` outcome names its reason rather than failing the request.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from regression.service import RegressionBusy, RegressionRequestError, RegressionUnavailable, start_static
from release.baseline import BaselineUnresolved, resolve_baseline
from release.gate import CHECKS, INCOMPLETE, POLICY_VERSION, UNAVAILABLE, evaluate
from release.store import ReleaseStore, default_store, validate_commit, validate_environment

router = APIRouter(tags=["Release Gate"])


# --- dependencies (replaced in tests) -----------------------------------------------------------------

def _registry() -> Any:
    from telemetry.registry import default_registry

    return default_registry()


def _regression_store() -> Any:
    from regression.store import RegressionStore

    return RegressionStore()


def _release_store() -> ReleaseStore:
    return default_store()


def _authorize(request: Request, project_id: str) -> str:
    from regression.http import _authorize as authorize

    return authorize(request, project_id)


# --- the gate -----------------------------------------------------------------------------------------

def _incomplete(reason: str, message: str, check_id: str | None = None) -> dict[str, Any]:
    return {"outcome": INCOMPLETE, "reason": reason, "message": message, "check_id": check_id,
            "policy_version": POLICY_VERSION, "findings": [], "acceptances": [],
            "checks": [{"name": name, "status": UNAVAILABLE, "reason": message} for name in CHECKS]}


def _pair_check(store: Any, project_id: str, base_revision_id: str, candidate_revision_id: str) -> dict | None:
    """The newest finished check of the pair, else the newest unfinished one, else the newest failed one."""
    pair = [c for c in store.list(project_id, limit=200)
            if c["base_revision_id"] == base_revision_id and c["candidate_revision_id"] == candidate_revision_id]
    for states in (("done",), ("pending", "running"), ("failed",)):
        found = next((c for c in pair if c["state"] in states), None)  # newest first
        if found:
            return found
    return None


def read_gate(project_id: str, candidate: str, environment: str, *, baseline: str | None = None,
              user_id: str, can_start: bool) -> dict[str, Any]:
    """Clauses 1–6: resolve both commits, then evaluate an existing check or start one."""
    validate_commit(project_id, candidate)
    validate_environment(environment)
    registry, releases = _registry(), _release_store()
    row = registry.get(project_id, candidate)
    candidate_rev = row.get("revision_id") if row.get("state") == "ready" else None
    framing = {"project_id": project_id, "environment": environment,
               "candidate": {"commit_sha": candidate, "revision_id": candidate_rev}, "baseline": None}

    if candidate_rev is None:  # F1
        return {**_incomplete("candidate_not_indexed", "The candidate commit has no ready revision."), **framing}
    try:
        resolved = resolve_baseline(project_id, environment, requested=baseline, store=releases, registry=registry)
    except BaselineUnresolved as exc:  # F2–F3
        return {**_incomplete(exc.reason, str(exc)), **framing, "deployed_commits": exc.deployed_commits}
    framing["baseline"] = resolved
    if resolved["revision_id"] is None:
        return {**_incomplete("baseline_not_indexed", "The baseline commit has no ready revision."), **framing}

    checks = _regression_store()
    check = _pair_check(checks, project_id, resolved["revision_id"], candidate_rev)
    if check is None:
        if not can_start:
            return {**_incomplete("check_missing", "No regression check exists for this baseline and candidate."),
                    **framing}
        try:
            check = start_static(project_id, resolved["revision_id"], candidate_rev, created_by=user_id, store=checks)
        except RegressionBusy as exc:
            return {**_incomplete("check_busy", str(exc), exc.check_id or None), **framing}
        except (RegressionRequestError, RegressionUnavailable) as exc:
            return {**_incomplete("check_unavailable", str(exc)), **framing}
    return {**evaluate(check, store=releases), **framing}


@router.get("/projects/{project_id}/release-gate",
            summary="Release readiness of a candidate commit against what runs in an environment")
async def get_release_gate(project_id: str, request: Request, candidate: str, environment: str,
                           baseline: str | None = None) -> dict[str, Any]:
    user_id = _authorize(request, project_id)
    can_start = request.headers.get("x-release-can-start", "").lower() == "true"
    try:
        return await run_in_threadpool(read_gate, project_id, candidate, environment, baseline=baseline,
                                       user_id=user_id, can_start=can_start)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


# --- recorded baselines and acceptances (clauses 16, 20) ---------------------------------------------
# The web server lets only operators and admins in a browser session reach these (F6).

async def _json_body(request: Request) -> dict[str, Any]:
    from regression.http import _body

    return await _body(request, limit=64 * 1024)


@router.put("/projects/{project_id}/release-baselines/{environment}",
            summary="Record the commit that runs in an environment")
async def put_release_baseline(project_id: str, environment: str, request: Request) -> dict[str, Any]:
    user_id = _authorize(request, project_id)
    body = await _json_body(request)
    try:
        return _release_store().record_baseline(project_id, environment, body.get("commit_sha"), user=user_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def accept_finding(project_id: str, body: dict[str, Any], *, user_id: str) -> dict[str, Any]:
    """Accept one ``needs_acceptance`` finding of a finished check; a block is never accepted."""
    from regression.store import CheckNotFound

    from release.gate import NEEDS_ACCEPTANCE, findings_from_report

    check_id, finding_id = body.get("check_id"), body.get("finding_id")
    if not isinstance(check_id, str) or not isinstance(finding_id, str):
        raise HTTPException(422, "Name the check_id and finding_id to accept.")
    try:
        check = _regression_store().get(project_id, check_id)
    except CheckNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    if check["state"] != "done":
        raise HTTPException(409, "Only findings of a finished check can be accepted.")
    finding = next((f for f in findings_from_report(check["report"]) if f["finding_id"] == finding_id), None)
    if finding is None:
        raise HTTPException(404, "The finding does not exist on this check.")
    if finding["effect"] != NEEDS_ACCEPTANCE:
        raise HTTPException(409, f"A finding with effect {finding['effect']} cannot be accepted.")
    days = body.get("days", 14)
    if not isinstance(days, int) or isinstance(days, bool):
        raise HTTPException(422, "days must be a whole number.")
    try:
        return _release_store().accept(project_id, check_id, finding_id, user=user_id,
                                       reason=body.get("reason") if isinstance(body.get("reason"), str) else "",
                                       days=days, acceptance_key=finding["acceptance_key"],
                                       base_revision_id=check["base_revision_id"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/projects/{project_id}/release-gate/acceptances", status_code=201,
             summary="Accept a finding that needs acceptance, with a reason and an expiry")
async def post_release_acceptance(project_id: str, request: Request) -> dict[str, Any]:
    user_id = _authorize(request, project_id)
    body = await _json_body(request)
    return await run_in_threadpool(accept_finding, project_id, body, user_id=user_id)
