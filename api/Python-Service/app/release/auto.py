"""Regression checks that start when a commit is indexed (.archcore/release/release-readiness-gate.spec.md, clause 24).

When a revision becomes ready, a static regression check starts against the baseline of each
environment that has a recorded baseline, so the gate's answer is usually ready before CI asks.
A project with a Git source also gets checks for environments the runtime monitor sees running
exactly one commit, and a queued commit status per environment: DIA posts those statuses itself,
so their checks are read (.archcore/release/release-gate-automation.spec.md clauses 1-4). A project
without a Git source and without recorded baselines spends no checks nobody reads.

The regression check allows one active check per project, so a busy project is reported and the
remaining pairs start when the gate is read. Nothing here ever fails indexing.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from release.baseline import BaselineUnresolved, resolve_baseline
from release.store import ReleaseStore, default_store

logger = logging.getLogger(__name__)
STARTED_BY = "release-gate"


def _defaults(store: Any, registry: Any, checks: Any, starter: Any) -> tuple[Any, Any, Any, Callable[..., Any]]:
    if registry is None:
        from telemetry.registry import default_registry

        registry = default_registry()
    if checks is None:
        from regression.store import RegressionStore

        checks = RegressionStore()
    if starter is None:
        from regression.service import start_static

        starter = start_static
    return store or default_store(), registry, checks, starter


def on_revision_ready(project_id: str, source_ref: str, *, store: ReleaseStore | None = None, registry: Any = None,
                      checks: Any = None, starter: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    """Start a static check for each recorded baseline of the project; one row per environment."""
    from regression.service import RegressionBusy, RegressionRequestError, RegressionUnavailable
    from release.http import _pair_check

    store, registry, checks, starter = _defaults(store, registry, checks, starter)
    environments = [row["environment"] for row in store.baselines(project_id)]
    git_sourced = has_git_source(registry, project_id)
    if git_sourced:  # clause 2: environments the monitor sees running exactly one commit
        environments += [env for env in single_commit_environments(registry, project_id) if env not in environments]
    if not environments:
        return []
    candidate = registry.get(project_id, source_ref)
    candidate_rev = candidate.get("revision_id") if candidate.get("state") == "ready" else None
    if not candidate_rev or not candidate.get("commit_sha"):
        return []  # only indexed Git commits are compared

    results: list[dict[str, Any]] = []
    started: dict[str, str] = {}  # baseline revision -> check id, so environments sharing a baseline share a check
    busy = False
    for environment in environments:
        row: dict[str, Any] = {"environment": environment}
        try:
            base_rev = resolve_baseline(project_id, environment, store=store, registry=registry)["revision_id"]
        except BaselineUnresolved as exc:
            results.append({**row, "status": exc.reason})
            continue
        if not base_rev:
            results.append({**row, "status": "baseline_not_indexed"})
        elif base_rev == candidate_rev:
            results.append({**row, "status": "same_commit"})
        elif base_rev in started:
            results.append({**row, "status": "started", "check_id": started[base_rev]})
        elif existing := _pair_check(checks, project_id, base_rev, candidate_rev):
            results.append({**row, "status": "exists", "check_id": existing["check_id"]})
        elif busy:
            results.append({**row, "status": "busy"})
        else:
            try:
                check = starter(project_id, base_rev, candidate_rev, created_by=STARTED_BY, store=checks)
                started[base_rev] = check["check_id"]
                results.append({**row, "status": "started", "check_id": check["check_id"]})
            except RegressionBusy:
                busy = True
                results.append({**row, "status": "busy"})
            except (RegressionRequestError, RegressionUnavailable) as exc:
                results.append({**row, "status": "unavailable", "reason": str(exc)[:200]})
    if git_sourced:  # clause 3: DIA posts these; a busy pair starts when the queue is read
        for row in results:
            if row["status"] in ("started", "exists", "busy"):
                store.queue_status(project_id, row["environment"], candidate["commit_sha"])
    return results


def has_git_source(registry: Any, project_id: str) -> bool:
    try:
        return any(row.get("project_id") == project_id for row in registry.list_git_sources())
    except Exception:  # noqa: BLE001 — no Git source table: treat as none
        return False


def single_commit_environments(registry: Any, project_id: str) -> dict[str, str]:
    """Environment -> its one running commit, for environments running exactly one commit."""
    running: dict[str, set[str]] = {}
    for row in registry.running_deployments(project_id):
        if row.get("environment") and row.get("commit_sha"):
            running.setdefault(row["environment"], set()).add(row["commit_sha"])
    return {env: next(iter(commits)) for env, commits in sorted(running.items()) if len(commits) == 1}


MONITOR = "deployment-monitor"


def on_deployments_reported(project_id: str, *, store: ReleaseStore | None = None,
                            registry: Any = None) -> list[dict[str, Any]]:
    """Clause 4, F1: a recorded baseline follows the one commit the monitor sees running in its environment."""
    store = store or default_store()
    if registry is None:
        from telemetry.registry import default_registry

        registry = default_registry()
    running = single_commit_environments(registry, project_id)
    updated = []
    for row in store.baselines(project_id):
        commit = running.get(row["environment"])
        if commit and commit != row["commit_sha"]:
            updated.append(store.record_baseline(project_id, row["environment"], commit, user=MONITOR))
    return updated


def record_deployed_quietly(project_id: str) -> None:
    """The deployment-report hook: follow deploys, log what changed, never raise."""
    try:
        for row in on_deployments_reported(project_id):
            logger.info("release_gate_baseline_followed_deploy project=%s environment=%s commit=%s",
                        project_id, row["environment"], row["commit_sha"][:12])
    except Exception:  # noqa: BLE001 — a release gate problem never fails a deployment report
        logger.warning("release_gate_baseline_follow_unavailable project=%s", project_id, exc_info=True)


def start_checks_quietly(project_id: str, source_ref: str) -> None:
    """The indexing hook: start checks, log what happened, never raise."""
    try:
        for row in on_revision_ready(project_id, source_ref):
            logger.info("release_gate_auto_check project=%s environment=%s status=%s",
                        project_id, row["environment"], row["status"])
    except Exception:  # noqa: BLE001 — a release gate problem never fails indexing
        logger.warning("release_gate_auto_check_unavailable project=%s", project_id, exc_info=True)
