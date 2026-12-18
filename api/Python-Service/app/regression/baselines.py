"""Upgrade baselines: rank a revision's routes, keep the developer's selection, propose probes for it, record
it, and render characterization tests from it (@.archcore/regression/upgrade-baseline.spec.md clauses 1, 9-12, 15,
F1, F3-F5).

One baseline per project and base revision (@.archcore/regression/replay-baselines-are-saved-per-base-revision.adr.md).
It is created before any candidate exists, from a ready committed revision; a working tree is never a base.
Its probes, settings, runs and recordings use the replay tables and folders of checks, keyed by the ``bl_`` id, so
a check whose base is the revision replays against it without a copy (clauses 13-14, ``replay.saved_baseline``).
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
    store = store or RegressionStore()
    return view(store.put_baseline(project_id, revision_id, chosen, ranked["routes"], ranked["signals"], created_by), store)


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
    return view(store.save_baseline_routes(project_id, baseline_id, routes), store)


def read(project_id: str, baseline_id: str, *, store: RegressionStore | None = None) -> dict[str, Any]:
    store = store or RegressionStore()
    return view(store.get_baseline(project_id, baseline_id), store)


def summaries(project_id: str, *, store: RegressionStore | None = None) -> list[dict[str, Any]]:
    """The project's baselines without their route lists, newest first, with their newest recording."""
    store = store or RegressionStore()
    out = []
    for baseline in store.list_baselines(project_id):
        recorded = store.latest_run(project_id, baseline["baseline_id"], "baseline")
        out.append({key: baseline[key] for key in ("baseline_id", "revision_id", "packages", "signals", "created_at",
                                                    "updated_at")}
                   | {"total": len(baseline["routes"]), "selected": sum(1 for r in baseline["routes"] if r.get("selected")),
                      "probes": len(store.get_probes(project_id, baseline["baseline_id"])),
                      "recorded_at": recorded["finished_at"] if recorded else None})
    return out


def view(baseline: dict[str, Any], store: RegressionStore | None = None) -> dict[str, Any]:
    out = {**baseline, "total": len(baseline["routes"]), "selected": sum(1 for r in baseline["routes"] if r.get("selected"))}
    if store is not None:
        out |= {"probes": store.get_probes(baseline["project_id"], baseline["baseline_id"]),
                "settings": store.get_settings(baseline["project_id"], baseline["baseline_id"]),
                "runs": store.runs(baseline["project_id"], baseline["baseline_id"])}
    return out


# --- probes (clause 10) -------------------------------------------------------------------------------------

def selected_routes(baseline: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in baseline["routes"] if r.get("selected")]


def propose_probes(project_id: str, baseline_id: str, *, store: RegressionStore | None = None,
                   hints: Callable[[str, str], list[dict[str, Any]]] | None = None,
                   model_call: Callable[..., Any] | None = None,
                   docs: Callable[[str, str, str], dict[str, Any] | None] | None = None) -> dict[str, Any]:
    """Clause 10: probes for the selected routes only, from the base revision; the developer reviews before saving."""
    from regression import replay_service
    from regression.equivalence import _provider
    from regression.probes import PROBE_DOCS_TOPIC, ProbeError, build_from_routes

    store = store or RegressionStore()
    baseline = store.get_baseline(project_id, baseline_id)
    routes = [{"method": r["method"], "path": r["path"]} for r in selected_routes(baseline)]
    if not routes:
        raise ProbeError("Select routes before proposing probes.")
    revision_id = baseline["revision_id"]
    try:
        excerpts = (hints or replay_service._candidate_hints)(project_id, revision_id)
    except Exception:  # noqa: BLE001 — probes can still be built from route templates
        excerpts = []
    try:
        documentation = (docs or replay_service._framework_docs)(project_id, revision_id, PROBE_DOCS_TOPIC)
    except Exception:  # noqa: BLE001 — probes are still built without the guides
        documentation = None
    cites = [item["cite"] for item in (documentation or {}).get("untrusted_documentation", [])]
    return build_from_routes(routes, excerpts, model_call=model_call, provider=_provider(project_id),
                             documentation=documentation) | {"hint_files": [e["file"] for e in excerpts],
                                                             "documentation": cites}


def save_probes(project_id: str, baseline_id: str, probes: Any, *, store: RegressionStore | None = None) -> list[dict[str, Any]]:
    """The reviewed probe set; at most 200, as for a check."""
    from regression.probes import validate_probes

    store = store or RegressionStore()
    return store.set_probes(project_id, baseline_id, validate_probes(probes))


def save_settings(project_id: str, baseline_id: str, value: Any, *, store: RegressionStore | None = None) -> dict[str, Any]:
    """The baseline target, the disposable flag, a reset path and ignore rules; checks reuse the ignore rules."""
    from regression import replay_service

    store = store or RegressionStore()
    store.require_owner(project_id, baseline_id)
    settings = replay_service.save_settings(store, project_id, baseline_id, value)
    settings.pop("candidate_target_id", None)
    return store.set_settings(project_id, baseline_id, settings)


# --- recording (clauses 11-12, F5) ----------------------------------------------------------------------------

def record(user_id: str, project_id: str, baseline_id: str, body: dict[str, Any], *,
           store: RegressionStore | None = None, targets: Any = None, recordings: Any = None,
           background: bool = True, sender: Any = None) -> dict[str, Any]:
    """Send every probe twice to the base version and keep only the newest completed recording.

    A failed run (an unreachable target, a failed reset) drops its own partial files and leaves the earlier
    recording in place.
    """
    from regression import replay, replay_service
    from regression.probes import ProbeError
    from regression.recordings import Recordings

    store = store or RegressionStore()
    store.get_baseline(project_id, baseline_id)
    recordings = recordings or Recordings()
    settings = store.get_settings(project_id, baseline_id)
    target = replay_service.target_for(user_id, project_id, body.get("target_id") or settings.get("baseline_target_id"),
                                       targets)
    token = body.get("bearer_token") if target.get("auth_mode") == "bearer" else None
    if target.get("auth_mode") == "bearer" and not (isinstance(token, str) and token):
        raise ProbeError("This target needs its Bearer token.")

    def keep_newest(project: str, owner: str) -> None:
        newest = store.latest_run(project, owner, "baseline")
        for run_id in store.delete_runs_except(project, owner, newest["run_id"]) if newest else []:
            recordings.delete_run(project, owner, run_id)

    options: dict[str, Any] = {"token": token, "recordings": recordings, "background": background, "user_id": user_id,
                               "on_done": keep_newest, "on_failed": recordings.delete_run}
    if sender is not None:
        options["sender"] = sender
    return replay.start(store, project_id, baseline_id, "baseline", target, **options)


# --- characterization tests (clause 15) -----------------------------------------------------------------------

def test_bundle(project_id: str, baseline_id: str, *, store: RegressionStore | None = None, recordings: Any = None,
                material: Callable[..., tuple[Any, ...]] | None = None) -> dict[str, Any]:
    """Route tests and the request file from the newest recording, without any check."""
    from regression import replay_service
    from regression.characterize import build_bundle
    from regression.probes import ProbeError
    from regression.recordings import Recordings

    store = store or RegressionStore()
    recordings = recordings or Recordings()
    baseline = store.get_baseline(project_id, baseline_id)
    run = store.latest_run(project_id, baseline_id, "baseline")
    if run is None:
        raise ProbeError("Record the baseline before generating tests from it.")
    notes: list[str] = []
    try:
        templates, _bodies, *rest = (material or replay_service._base_material)(project_id, baseline["revision_id"], [])
        installed = rest[0] if rest else {}
    except Exception:  # noqa: BLE001 — the request file still works without templates
        templates, installed = [], {}
        notes.append("The base revision's source could not be read, so only the request file is included.")
    routes = [{"method": r["method"], "path": r["path"],
               "static_coverage": ["test"] if "test" in (r.get("coverage") or []) else []}
              for r in selected_routes(baseline)]
    owner = {"check_id": baseline_id, "base_revision_id": baseline["revision_id"], "candidate_revision_id": None,
             "report": {"routes": routes, "symbols": []}}
    bundle = build_bundle(owner, store.get_probes(project_id, baseline_id), run,
                          lambda run_id, probe_id: recordings.load(project_id, baseline_id, run_id, probe_id, 1),
                          store.get_settings(project_id, baseline_id), templates, notes=notes, installed=installed)
    return {**bundle, "notes": [*notes, *(row["reason"] for row in bundle["partial"])], "baseline_id": baseline_id}
