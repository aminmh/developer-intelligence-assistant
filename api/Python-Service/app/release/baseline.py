"""Deployed baseline of a release gate (.archcore/release/release-readiness-gate.spec.md, clauses 2–4, F2–F3).

The baseline is the commit the candidate would replace. In order: the commit named in the
request, the one an operator recorded for the environment, then the single commit the
runtime monitor reports running there. Several running commits with nothing named or
recorded is ambiguous, never a guess; nothing at all is unknown. Both make the gate
``incomplete``.
"""
from __future__ import annotations

from typing import Any

from release.store import ReleaseStore, default_store, validate_commit, validate_environment

BASELINE_UNKNOWN = "baseline_unknown"
BASELINE_AMBIGUOUS = "baseline_ambiguous"


class BaselineUnresolved(LookupError):
    """No single baseline commit; ``reason`` is the gate's ``incomplete`` reason."""

    def __init__(self, reason: str, message: str, deployed_commits: list[str] | None = None):
        super().__init__(message)
        self.reason = reason
        self.deployed_commits = deployed_commits or []


def _registry() -> Any:
    from telemetry.registry import default_registry

    return default_registry()


def _revision_id(registry: Any, project_id: str, commit_sha: str) -> str | None:
    """The commit's ready revision, or None when it is not indexed (the gate decides what that means)."""
    row = registry.get(project_id, commit_sha)
    return row.get("revision_id") if row.get("state") == "ready" else None


def resolve_baseline(project_id: str, environment: str, *, requested: str | None = None,
                     store: ReleaseStore | None = None, registry: Any = None) -> dict[str, Any]:
    """The baseline commit, its ready revision (or None) and where it came from."""
    validate_environment(environment)
    store = store or default_store()
    registry = registry or _registry()
    extra: dict[str, Any] = {}
    if requested is not None:
        validate_commit(project_id, requested)
        commit_sha, source = requested, "request"
    elif recorded := store.baseline(project_id, environment):
        commit_sha, source = recorded["commit_sha"], "recorded"
        extra = {"recorded_by": recorded["user"], "recorded_at": recorded["recorded_at"]}
    else:
        running = sorted({row["commit_sha"] for row in registry.running_deployments(project_id)
                          if row.get("environment") == environment and row.get("commit_sha")})
        if not running:
            raise BaselineUnresolved(BASELINE_UNKNOWN, f"No baseline is named, recorded or running in {environment}.")
        if len(running) > 1:
            raise BaselineUnresolved(BASELINE_AMBIGUOUS,
                                     f"{len(running)} commits run in {environment}; name or record the baseline.",
                                     running)
        commit_sha, source = running[0], "deployment"
    return {"commit_sha": commit_sha, "revision_id": _revision_id(registry, project_id, commit_sha),
            "source": source, **extra}


def recorded_revisions(project_id: str) -> set[str]:
    """The indexed revisions of the project's recorded baselines; retention keeps them for the gate."""
    registry = _registry()
    rows = [registry.get(project_id, row["commit_sha"]) for row in default_store().baselines(project_id)]
    return {row["revision_id"] for row in rows if row.get("revision_id")}
