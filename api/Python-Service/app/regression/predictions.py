"""Impact predictions an agent makes before changing code (agent-change-verification clause 12).

``get_impact`` runs the change impact engine on the code as it is now and stores a compact
prediction: the seed symbols, what depends on them, the routes and the tests that reach them.
A later verification whose intent names the prediction lists the predicted dependents that the
change neither modified nor reached with a test, so the agent knows what still needs checking.
"""

from __future__ import annotations

from typing import Any, Callable

from regression.service import RegressionRequestError, RegressionUnavailable, _run_impact

MAX_SEEDS = 50  # as inspection.impact_service.MAX_SYMBOLS
MAX_ROWS = 500


def _under(file: str, path: str) -> bool:
    """``path`` names ``file`` or a folder holding it, also below the archive's top folder
    (definitions keep ``project/app/...`` where reports say ``app/...``)."""
    folder = path.rstrip("/")
    wrapped = "/" + file
    return file == folder or wrapped.endswith("/" + folder) or ("/" + folder + "/") in wrapped


def _seeds_from_paths(project_id: str, revision_id: str, paths: list[str],
                      load: Callable[[str, str], Any]) -> tuple[list[str], bool]:
    """Symbol names defined in the given files or folders, at most ``MAX_SEEDS``."""
    definitions = load(project_id, revision_id).definitions
    prefixes = [p.strip().lstrip("./") for p in paths]
    names = sorted({d["name"] for d in definitions.values() if any(_under(d["file"], p) for p in prefixes)})
    return names[:MAX_SEEDS], len(names) > MAX_SEEDS


def _load_revision(project_id: str, revision_id: str) -> Any:
    from code_quality.rule_code import RevisionUnavailable, load_revision

    try:
        return load_revision(project_id, revision_id)
    except RevisionUnavailable as exc:
        raise RegressionUnavailable(str(exc)) from exc


def predict(project_id: str, revision_id: str, *, symbols: Any = None, paths: Any = None,
            impact: Callable[[str, str, dict[str, Any]], dict[str, Any]] = _run_impact,
            load: Callable[[str, str], Any] = _load_revision) -> dict[str, Any]:
    """The compact prediction for a planned change to ``symbols`` and/or the files under ``paths``."""
    for name, value in (("symbols", symbols), ("paths", paths)):
        if value is not None and (not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value)):
            raise RegressionRequestError(f"{name} must be a list of non-empty strings.")
    seeds = sorted({s.strip().lstrip("\\") for s in symbols or []})
    truncated = False
    if paths:
        from_paths, truncated = _seeds_from_paths(project_id, revision_id, paths, load)
        seeds = sorted(set(seeds) | set(from_paths))
    if not seeds:
        raise RegressionRequestError("Name the symbols or paths you plan to change; none were found.")
    if len(seeds) > MAX_SEEDS:
        seeds, truncated = seeds[:MAX_SEEDS], True
    from inspection.impact_service import ImpactRequestError, ImpactUnavailable

    try:
        raw = impact(project_id, revision_id, {"symbols": seeds})
    except ImpactRequestError as exc:
        raise RegressionRequestError(str(exc)) from exc
    except ImpactUnavailable as exc:
        raise RegressionUnavailable(str(exc)) from exc
    impacted = [{key: row.get(key) for key in ("fqn", "path", "line", "depth", "via", "test")}
                for row in raw.get("impacted") or []]
    return {
        "seeds": seeds,
        "seeds_truncated": truncated,
        "impacted": impacted[:MAX_ROWS],
        "routes": [{key: row.get(key) for key in ("method", "path", "fqn", "handler_path", "handler_line")}
                   for row in raw.get("routes") or []][:MAX_ROWS],
        "tests": [{key: row.get(key) for key in ("fqn", "path", "line")} for row in raw.get("tests") or []][:MAX_ROWS],
        "coverage": raw.get("coverage") or "unknown",
        "truncated": bool(raw.get("truncated")) or len(impacted) > MAX_ROWS,
    }


def _tested(report: dict[str, Any]) -> set[str]:
    """Symbols a test reaches in the actual check: every symbol on a test's impact path."""
    return {fqn for row in report.get("impacted") or [] if row.get("test") for fqn in row.get("via") or []}


def predicted_untouched(prediction: dict[str, Any], report: dict[str, Any]) -> list[dict[str, Any]]:
    """Predicted dependents the change did not modify and no test reaches: still to be checked by hand."""
    changed = {row.get("fqn") for row in report.get("symbols") or []}
    tested = _tested(report)
    seen: set[str] = set()
    out = []
    for row in prediction.get("impacted") or []:
        fqn = row.get("fqn")
        if not fqn or fqn in seen or row.get("test") or fqn in changed or fqn in tested:
            continue
        seen.add(fqn)
        out.append({"fqn": fqn, "path": row.get("path"), "line": row.get("line"), "depth": row.get("depth")})
    return out
