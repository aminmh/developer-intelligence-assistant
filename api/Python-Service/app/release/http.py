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
from urllib.parse import urlencode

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
            "policy_version": POLICY_VERSION, "findings": [], "acceptances": [], "suggestions": [], "drafted_rules": [],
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


def gate_link(project_id: str, candidate: str, environment: str, finding_id: str | None = None) -> str:
    """A relative link to the gate panel (automation spec 11-12); the web server or CI prefixes the origin."""
    query = {"tab": "code-quality", "panel": "release-gate", "project": project_id,
             "gate_candidate": candidate, "gate_env": environment}
    if finding_id:
        query["finding"] = finding_id
    return "/?" + urlencode(query)


def read_gate(project_id: str, candidate: str | None, environment: str, *, baseline: str | None = None,
              candidate_branch: str | None = None, baseline_branch: str | None = None,
              candidate_head: str | None = None, baseline_head: str | None = None, remote_note: str | None = None,
              fetching: str | None = None, git_source: str | None = None,
              user_id: str, can_start: bool) -> dict[str, Any]:
    """The gate with links: one to the panel, and one per finding that needs acceptance.

    Either side may name a branch instead of a commit (@.archcore/release/release-gate-branch-input.spec.md): it is
    resolved to one commit for this read, and the answer names both. Links and statuses carry the commit.
    """
    from release.branches import newest_on_branch
    from release.gate import NEEDS_ACCEPTANCE

    if candidate and candidate_branch:
        raise ValueError("Name the candidate as a commit or a branch, not both.")
    if baseline and baseline_branch:
        raise ValueError("Name the baseline as a commit or a branch, not both.")
    if not candidate and not candidate_branch:
        raise ValueError("Name a candidate commit or branch.")
    validate_environment(environment)
    registry = _registry() if candidate_branch or baseline_branch else None
    # The web server reports each branch's remote head when the project has a Git source (clause 4). A head that is
    # not indexed yet makes the read incomplete rather than comparing an older commit (clause 5).
    # A head the web server just started fetching, or one already queued or indexing, is `branch_indexing`
    # (clause 19); a head nobody fetched because the panel asks first is `branch_not_indexed` (clause 14).
    heads = {"candidate": (candidate_branch, candidate_head), "baseline": (baseline_branch, baseline_head)}
    started = {side.strip() for side in (fetching or "").split(",") if side.strip()}
    indexing, unfetched = [], []
    for side, (branch, head) in heads.items():
        if branch and head:
            validate_commit(project_id, head)
            state = registry.get(project_id, head).get("state")
            if state == "ready":
                continue
            if side in started or state not in (None, "awaiting_source", "failed"):
                indexing.append((side, branch, head))
            else:
                unfetched.append((side, branch, head))
    if unfetched:  # a decision is needed before anything else (clause 15)
        side, branch, head = unfetched[0]
        return _branch_pending(project_id, environment, side, branch, head, "branch_not_indexed",
                               f"The head of {branch} ({head[:12]}) is not indexed yet.")
    if indexing:
        side, branch, head = indexing[0]
        gate = _branch_indexing(project_id, environment, side, branch, head)
        gate["indexing"] = [_index_progress(registry, project_id, *pending) for pending in indexing]  # clause 20
        return gate
    no_source = git_source == "none"
    if candidate_branch:
        resolved = newest_on_branch(registry, project_id, candidate_branch, required=False)
        if resolved is None and not candidate_head:
            return _branch_unknown(project_id, environment, "candidate", candidate_branch, no_source)
        candidate = candidate_head or resolved["commit_sha"]
    if baseline_branch:
        resolved = newest_on_branch(registry, project_id, baseline_branch, required=False)
        if resolved is None and not baseline_head:
            return _branch_unknown(project_id, environment, "baseline", baseline_branch, no_source)
        baseline = baseline_head or resolved["commit_sha"]
    gate = _read_gate(project_id, candidate, environment, baseline=baseline, user_id=user_id, can_start=can_start)
    if candidate_branch and gate.get("candidate"):
        gate["candidate"]["branch"] = candidate_branch
    if baseline_branch and gate.get("baseline"):
        gate["baseline"].update(branch=baseline_branch, source="branch")
    if remote_note and (candidate_branch or baseline_branch):
        gate["remote_note"] = str(remote_note)[:240]  # F2: the remote could not be read; indexed commits were used
    gate["links"] = {"panel": gate_link(project_id, candidate, environment)}
    for finding in gate.get("findings") or []:
        if finding.get("effect") == NEEDS_ACCEPTANCE and finding.get("finding_id"):
            finding["link"] = gate_link(project_id, candidate, environment, finding["finding_id"])
    return gate


def _branch_unknown(project_id: str, environment: str, side: str, branch: str, no_source: bool = False) -> dict[str, Any]:
    """F1: no indexed commit is recorded on a named branch; never a pass. Without a Git source the answer says so,
    so the panel can offer to connect one (clause 18)."""
    unresolved = {"commit_sha": None, "revision_id": None, "branch": branch}
    message = (f"No indexed commit is recorded on branch {branch}, and the project has no Git source to fetch it from."
               if no_source else f"No indexed commit is recorded on branch {branch}.")
    return {**_incomplete("branch_unknown", message), "project_id": project_id, "environment": environment,
            "candidate": unresolved if side == "candidate" else None,
            "baseline": {**unresolved, "source": "branch"} if side == "baseline" else None, "links": {},
            **({"git_source": False} if no_source else {})}


def _index_progress(registry: Any, project_id: str, side: str, branch: str, head: str) -> dict[str, Any]:
    """Clause 20: where a pending head is. Before the fetched commit is registered there is no index job yet."""
    progress = registry.index_progress(project_id, head) if hasattr(registry, "index_progress") else {}
    state = progress.get("state")
    if state in (None, "missing", "awaiting_source"):
        return {"side": side, "branch": branch, "commit_sha": head, "state": "fetching",
                "stage": "Fetching from the Git source", "percent": 0, "detail": None}
    return {"side": side, "branch": branch, "commit_sha": head, "state": state,
            "stage": progress.get("stage") or "Queued", "percent": int(progress.get("percent") or 0),
            "detail": progress.get("detail")}


def _branch_indexing(project_id: str, environment: str, side: str, branch: str, head: str) -> dict[str, Any]:
    """Clause 19: the branch's remote head is being fetched or indexed; the next read compares it."""
    return _branch_pending(project_id, environment, side, branch, head, "branch_indexing",
                           f"The head of {branch} ({head[:12]}) is being indexed.")


def _branch_pending(project_id: str, environment: str, side: str, branch: str, head: str, reason: str,
                    message: str) -> dict[str, Any]:
    pending = {"commit_sha": head, "revision_id": None, "branch": branch}
    return {**_incomplete(reason, message), "project_id": project_id, "environment": environment,
            "candidate": pending if side == "candidate" else None,
            "baseline": {**pending, "source": "branch"} if side == "baseline" else None, "links": {}}


def _read_gate(project_id: str, candidate: str, environment: str, *, baseline: str | None = None,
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
async def get_release_gate(project_id: str, request: Request, environment: str, candidate: str | None = None,
                           baseline: str | None = None, candidate_branch: str | None = None,
                           baseline_branch: str | None = None, candidate_head: str | None = None,
                           baseline_head: str | None = None, remote_note: str | None = None,
                           fetching: str | None = None, git_source: str | None = None) -> dict[str, Any]:
    user_id = _authorize(request, project_id)
    can_start = request.headers.get("x-release-can-start", "").lower() == "true"
    try:
        return await run_in_threadpool(read_gate, project_id, candidate, environment, baseline=baseline,
                                       candidate_branch=candidate_branch, baseline_branch=baseline_branch,
                                       candidate_head=candidate_head, baseline_head=baseline_head,
                                       remote_note=remote_note, fetching=fetching, git_source=git_source,
                                       user_id=user_id, can_start=can_start)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/projects/{project_id}/release-branches",
            summary="Branches with an indexed commit, for the gate's branch choices")
async def get_release_branches(project_id: str, request: Request) -> dict[str, Any]:
    """Release-gate-branch-input clause 9, indexed half; the web server merges in the remote's branches."""
    from release.branches import indexed_branches

    _authorize(request, project_id)
    try:
        return {"branches": await run_in_threadpool(indexed_branches, _registry(), project_id)}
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


# --- commit statuses DIA posts, and deploy events (release-gate-automation spec 5-14) ------------------
# Only the web server calls these, with the internal secret: it holds the Git source token.

STATUS_STATES = {"pass": "success", "conditional": "pending", "block": "failure", "incomplete": "pending"}
STATUS_DESCRIPTIONS = {"pass": "Release gate passed.", "conditional": "Findings need acceptance.",
                       "block": "Confirmed findings block this release.", "incomplete": "The release gate has no answer yet."}
DEPLOY_EVENT_USER = "deployment-event"
STARTED_BY_GATE = "release-gate"


def _internal(request: Request) -> None:
    from telemetry.http import authorize_internal

    authorize_internal(request)


def _git_source(registry: Any, project_id: str) -> dict[str, Any] | None:
    return next((row for row in registry.list_git_sources() if row.get("project_id") == project_id), None)


def status_item(row: dict[str, Any], registry: Any) -> dict[str, Any] | None:
    """One queued status with the current gate outcome, or None when the project lost its Git source."""
    source = _git_source(registry, row["project_id"])
    if source is None:
        return None
    gate = read_gate(row["project_id"], row["commit_sha"], row["environment"], user_id=STARTED_BY_GATE, can_start=True)
    outcome = gate["outcome"]
    description = STATUS_DESCRIPTIONS.get(outcome, outcome)
    if outcome == INCOMPLETE and gate.get("reason"):
        description = f"{description} ({gate['reason']})"
    from telemetry.git_source import parse_remote

    remote = parse_remote(source.get("remote_url") or source["repository"])
    return {"project_id": row["project_id"], "environment": row["environment"], "commit_sha": row["commit_sha"],
            "outcome": outcome, "state": STATUS_STATES.get(outcome, "pending"), "context": f"release-gate/{row['environment']}",
            "description": description[:140], "link": gate["links"]["panel"],
            "posted_outcome": row.get("posted_outcome"), "attempts": row.get("attempts", 0),
            "git_source": {**{key: source.get(key) for key in ("repository", "remote_url", "credential_id", "user_id")},
                           "host": remote.host, "path": remote.path}}



def status_queue() -> list[dict[str, Any]]:
    """Clause 7: queued statuses whose outcome changed since the last post (clause 8)."""
    registry, releases = _registry(), _release_store()
    items = []
    for row in releases.pending_statuses():
        try:
            item = status_item(row, registry)
        except ValueError:
            continue
        if item and item["outcome"] != row.get("posted_outcome"):
            items.append(item)
    return items


@router.get("/release/status-queue", summary="Commit statuses for the web server to post")
async def get_status_queue(request: Request) -> dict[str, Any]:
    _internal(request)
    return {"items": await run_in_threadpool(status_queue)}


@router.post("/release/status-queue/ack", summary="Record a posted commit status, or why posting failed")
async def post_status_ack(request: Request) -> dict[str, Any]:
    _internal(request)
    body = await _json_body(request)
    fields = [body.get(key) for key in ("project_id", "environment", "commit_sha")]
    if not all(isinstance(value, str) and value for value in fields):
        raise HTTPException(422, "Name the project_id, environment and commit_sha of the status.")
    error = body.get("error") if isinstance(body.get("error"), str) else None
    found = _release_store().ack_status(*fields, state=str(body.get("state") or ""),
                                        outcome=str(body.get("outcome") or ""), error=error and error[:200])
    if not found:
        raise HTTPException(404, "No such queued status.")
    return {"acknowledged": True}


def record_deploy_event(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Clauses 5-6, F2: a successful deploy of a known commit records the environment's baseline."""
    repository, environment, commit = (body.get(key) for key in ("repository", "environment", "commit_sha"))
    if not all(isinstance(value, str) and value for value in (repository, environment, commit)):
        raise HTTPException(422, "Name the repository, environment and commit_sha of the deploy.")
    from telemetry.git_source import parse_remote

    try:  # GitHub sends owner/name, GitLab the project URL: both resolve to the stored repository key
        repository = parse_remote(repository).identity
    except ValueError:
        return 202, {"recorded": False, "reason": "unknown_repository"}
    registry = _registry()
    source = registry.git_source_for_repository(repository)
    if source is None:
        return 202, {"recorded": False, "reason": "unknown_repository"}
    project_id = source["project_id"]
    try:
        known = registry.get(project_id, commit).get("state") != "awaiting_source"
    except ValueError:
        known = False
    if not known:  # DIA never saw this commit pushed
        return 202, {"recorded": False, "reason": "unknown_commit"}
    try:
        return 201, {"recorded": True, **_release_store().record_baseline(project_id, environment, commit,
                                                                           user=DEPLOY_EVENT_USER)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/release/deploy-events", summary="Record the baseline a successful deploy reports")
async def post_deploy_event(request: Request):
    from fastapi.responses import JSONResponse

    _internal(request)
    body = await _json_body(request)
    status, payload = await run_in_threadpool(record_deploy_event, body)
    return JSONResponse(payload, status_code=status)
