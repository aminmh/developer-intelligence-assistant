"""Which revision of a project is live, and which is the newest.

An operator names what is live: a branch, a monitored environment, or both. A running copy is never taken as live on its
own, because a developer's machine or a staging server runs too. When the live version is not known the reason is given,
and the newest is never shown as live. Spec: @.archcore/linked-repositories/linked-repositories.spec.md
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

MAX_NAME = 200
NOT_CHOSEN = "No live branch or environment was chosen for it under Linked repositories."


class LiveVersionUnknown(LookupError):
    """The message says why, and is safe to show."""


def _stores(registry: Any, store: Any) -> tuple[Any, Any]:
    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if store is None:
        from projects.stack.store import default_store
        store = default_store()
    return registry, store


def _committed(project_id: str, registry: Any) -> list[dict[str, Any]]:
    """Ready revisions of a commit, newest commit first. A working tree is on a branch too, but nobody released it."""
    rows = [row for row in registry.project_revisions(project_id)
            if row.get("state") == "ready" and row.get("source_kind") == "git" and not row.get("dirty")]
    return sorted(rows, key=_when, reverse=True)


def _when(row: dict[str, Any]) -> datetime:
    """When it was committed. An old commit may be indexed late, so the time of indexing only stands in for it."""
    for value in ((row.get("commit") or {}).get("committed_at"), row.get("created_at")):
        try:
            found = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            continue
        return found if found.tzinfo else found.replace(tzinfo=timezone.utc)
    return datetime.min.replace(tzinfo=timezone.utc)


def _branch(row: dict[str, Any]) -> str | None:
    return (row.get("commit") or {}).get("branch")


def _branches(row: dict[str, Any]) -> list[str]:
    """Every branch the commit was synced from: a fast-forward puts the same commit on a second one."""
    return list(dict.fromkeys(name for name in (_branch(row), *(row.get("branches") or [])) if name))


def newest_revision(project_id: str, registry: Any) -> dict[str, Any] | None:
    """The newest commit, never somebody's working tree; an uploaded project has no commits, so its newest upload."""
    return next(iter(_committed(project_id, registry)), None) or registry.latest_ready(project_id)


def _running(project_id: str, environment: str, registry: Any) -> list[str]:
    return sorted({row["commit_sha"] for row in registry.running_deployments(project_id) if row["environment"] == environment})


def live_revision(project_id: str, *, registry: Any = None, store: Any = None) -> tuple[dict[str, Any], str]:
    """The live revision and how it was chosen. Raises :class:`LiveVersionUnknown`."""
    registry, store = _stores(registry, store)
    choice = store.live_choice(project_id)
    if not choice:
        raise LiveVersionUnknown(NOT_CHOSEN)
    rows, branch, environment = _committed(project_id, registry), choice["branch"], choice["environment"]
    if environment:
        running = _running(project_id, environment, registry)
        if len(running) > 1:
            raise LiveVersionUnknown(f"{len(running)} different commits are running in {environment}.")
        if running:
            found = next((row for row in rows if row["commit_sha"] == running[0]), None)
            if found is None:
                raise LiveVersionUnknown(f"The commit running in {environment} ({running[0][:8]}) is not indexed.")
            return found, f"running in {environment}"
        if not branch:
            raise LiveVersionUnknown(f"Runtime monitoring sees nothing running in {environment} now.")
    found = next((row for row in rows if branch in _branches(row)), None)
    if found is None:
        raise LiveVersionUnknown(f"No commit of {branch} is indexed.")
    return found, f"newest indexed commit on {branch}"


def _shown(row: dict[str, Any], chosen_by: str) -> dict[str, Any]:
    return {"revision_id": row["revision_id"], "commit_sha": row.get("commit_sha"), "branch": _branch(row),
            "committed_at": (row.get("commit") or {}).get("committed_at"), "chosen_by": chosen_by}


def versions(project_id: str, *, registry: Any = None, store: Any = None) -> dict[str, Any]:
    """``live`` and ``newest``, each None when unknown; ``live_unknown`` says why there is no live version."""
    registry, store = _stores(registry, store)
    newest = newest_revision(project_id, registry)
    result = {"live": None, "live_unknown": None, "newest": _shown(newest, "newest indexed revision") if newest else None}
    try:
        result["live"] = _shown(*live_revision(project_id, registry=registry, store=store))
    except LiveVersionUnknown as exc:
        result["live_unknown"] = str(exc)
    return result


def live_options(project_id: str, *, registry: Any = None, store: Any = None) -> dict[str, Any]:
    """What an operator can choose from, the choice, and what it means now."""
    registry, store = _stores(registry, store)
    choice = store.live_choice(project_id) or {}
    return {"project_id": project_id, "choice": {"branch": choice.get("branch"), "environment": choice.get("environment")},
            "branches": list(dict.fromkeys(name for row in _committed(project_id, registry) for name in _branches(row))),
            "environments": sorted({row["environment"] for row in registry.running_deployments(project_id) if row["environment"]}),
            **versions(project_id, registry=registry, store=store)}


def choose_live(project_id: str, branch: Any, environment: Any, *, user: str | None = None, store: Any = None) -> None:
    """Both None: the live version is unknown again. The branch may not be indexed yet."""
    for name in (branch, environment):
        if name is not None and (not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME or not name.isprintable()):
            raise ValueError("Give the name of a branch or an environment.")
    if store is None:
        from projects.stack.store import default_store
        store = default_store()
    store.choose_live(project_id, branch and branch.strip(), environment and environment.strip(), user)


def kept_revisions(project_id: str, *, registry: Any = None, store: Any = None) -> set[str]:
    """For revision cleanup: the live revision must outlive newer ones of other branches."""
    registry, store = _stores(registry, store)
    choice = store.live_choice(project_id)
    if not choice:
        return set()
    # The branch's newest too: it is live again as soon as monitoring stops reporting the environment.
    kept = set([row["revision_id"] for row in _committed(project_id, registry) if choice["branch"] in _branches(row)][:1])
    try:
        kept.add(live_revision(project_id, registry=registry, store=store)[0]["revision_id"])
    except LiveVersionUnknown:
        pass
    return kept
