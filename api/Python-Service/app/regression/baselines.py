"""Upgrade baselines: rank a revision's routes and keep the developer's selection
(@.archcore/regression/upgrade-baseline.spec.md clauses 1, 9, F1, F3-F4).

One baseline per project and base revision (@.archcore/regression/replay-baselines-are-saved-per-base-revision.adr.md).
It is created before any candidate exists, from a ready committed revision; a working tree is never a base.
Recording, probes and reuse by checks build on this record (plan Phase 2).
"""

from __future__ import annotations

from typing import Any, Callable

from regression import ranking
from regression import service as _service
from regression.service import RegressionRequestError, RegressionUnavailable, is_working_tree
from regression.store import RegressionStore

MAX_PACKAGES = 20


def _packages(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and "/" in v and len(v) <= 214 for v in value):
        raise RegressionRequestError("packages must be a list of package names such as guzzlehttp/guzzle.")
    if len(value) > MAX_PACKAGES:
        raise RegressionRequestError(f"Choose at most {MAX_PACKAGES} packages.")
    return sorted(set(value))


def resolve_base(project_id: Any, revision: Any, registry: Any) -> str:
    """Clause 1, F1: the newest ready commit by default; a named revision id or commit SHA must be one."""
    if not isinstance(project_id, str) or not project_id:
        raise RegressionRequestError("project_id is required.")
    if revision in (None, ""):
        row = registry.latest_ready(project_id, ("git",))
        if not row:
            raise RegressionUnavailable("This project has no ready committed revision to take a baseline from.")
        return row["revision_id"]
    if revision == "working_tree":
        raise RegressionRequestError("A working tree cannot be a baseline; take it from a committed revision.")
    from regression.verification import resolve_candidate

    revision_id = resolve_candidate(project_id, revision, registry)
    row = registry.get_by_revision_id(project_id, revision_id) if isinstance(revision_id, str) else None
    if row is None:
        raise RegressionUnavailable(f"The revision {revision_id} does not exist for the project.")
    if row.get("state") != "ready":
        raise RegressionUnavailable(f"The revision {revision_id} is not ready.")
    if is_working_tree(row):
        raise RegressionRequestError("A working tree cannot be a baseline; take it from a committed revision.")
    return revision_id


def create(project_id: Any, revision: Any = None, *, packages: Any = None, created_by: str | None = None,
           store: RegressionStore | None = None, registry: Any = None,
           collect: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Rank the base revision's routes for the chosen packages and save them as its baseline."""
    chosen = _packages(packages)
    registry = registry or _service._registry()
    revision_id = resolve_base(project_id, revision, registry)
    ranked = (collect or ranking.collect)(project_id, revision_id, chosen)
    return view((store or RegressionStore()).put_baseline(project_id, revision_id, chosen, ranked["routes"],
                                                          ranked["signals"], created_by))


def select(project_id: str, baseline_id: str, selection: Any, *, store: RegressionStore | None = None) -> dict[str, Any]:
    """Clause 9, F4: store the routes the developer chose, by method and path."""
    store = store or RegressionStore()
    baseline = store.get_baseline(project_id, baseline_id)
    if not isinstance(selection, list) or not all(isinstance(s, dict) for s in selection):
        raise RegressionRequestError("selection must be a list of {method, path} objects.")
    if len(selection) > ranking.MAX_ROUTES:
        raise RegressionRequestError(f"Select at most {ranking.MAX_ROUTES} routes: a baseline holds 200 probes.")
    wanted = {(str(s.get("method") or "").upper(), str(s.get("path") or "")) for s in selection}
    known = {(r["method"], r["path"]) for r in baseline["routes"]}
    unknown = sorted(f"{m} {p}" for m, p in wanted - known)
    if unknown:
        raise RegressionRequestError(f"Not a route of this revision: {', '.join(unknown[:5])}.")
    routes = [{**r, "selected": (r["method"], r["path"]) in wanted} for r in baseline["routes"]]
    return view(store.save_baseline_routes(project_id, baseline_id, routes))


def read(project_id: str, baseline_id: str, *, store: RegressionStore | None = None) -> dict[str, Any]:
    return view((store or RegressionStore()).get_baseline(project_id, baseline_id))


def view(baseline: dict[str, Any]) -> dict[str, Any]:
    return {**baseline, "total": len(baseline["routes"]), "selected": sum(1 for r in baseline["routes"] if r.get("selected"))}
