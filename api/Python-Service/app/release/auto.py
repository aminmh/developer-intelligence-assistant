"""Regression checks that start when a commit is indexed (.archcore/release/release-readiness-gate.spec.md, clause 24).

When a revision becomes ready, a static regression check starts against the baseline of each
environment that has a recorded baseline, so the gate's answer is usually ready before CI asks.
Only recorded baselines count: a team that records deploys uses the gate; a project whose
deployments are only seen by the runtime monitor spends no checks it never reads.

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
    return results


def start_checks_quietly(project_id: str, source_ref: str) -> None:
    """The indexing hook: start checks, log what happened, never raise."""
    try:
        for row in on_revision_ready(project_id, source_ref):
            logger.info("release_gate_auto_check project=%s environment=%s status=%s",
                        project_id, row["environment"], row["status"])
    except Exception:  # noqa: BLE001 — a release gate problem never fails indexing
        logger.warning("release_gate_auto_check_unavailable project=%s", project_id, exc_info=True)
