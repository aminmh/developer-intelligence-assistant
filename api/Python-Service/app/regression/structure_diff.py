"""Module dependency diff between two revisions (@.archcore/regression/dependency-and-boundary-diff.spec.md 1-5, 11-12, F1-F2).

Every production symbol belongs to a module: the longest matching ``ModuleRecord`` from the
framework plugins, else the first two segments of its folder. Static dependency edges from the
stored symbol graph are counted per module pair on each revision; pairs only the candidate has are
added, pairs only the base has are removed. Edges from test, migration or generated code are left
out. Nothing is parsed again: edges come from the graph alone. The core never names a framework.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable, Iterable

from regression.roles import PRODUCTION, role_for

MAX_EXAMPLES = 5
MAX_LISTED = 500
MAX_SUGGESTIONS = 5
MIN_SUGGESTION_EDGES = 2


def module_of(path: str, records: Iterable[Any], prefix: str = "", apps: Iterable[str] = ()) -> tuple[str, str]:
    """Clauses 1-2: ``(module, layer)`` of one file; the layer is empty for the fallback module. ``apps`` are the
    folders of the applications below ``prefix``: a fallback module is named from its application's folder."""
    relative = path[len(prefix):] if prefix and path.startswith(prefix) else path
    best = None
    for record in records:
        pattern = getattr(record, "pattern", "")
        if pattern and relative.startswith(pattern) and (best is None or len(pattern) > len(best.pattern)):
            best = record
    if best is not None:
        return best.module, best.layer
    app = max((folder for folder in apps if relative.startswith(folder)), key=len, default="")
    folders = relative[len(app):].split("/")[:-1]
    return ("/".join(folders[:2]) or "(root)"), ""


def module_edges(edges: list[dict[str, Any]], modules: list[Any], roles: list[Any],
                 prefix: str = "", apps: Iterable[str] = ()) -> dict[tuple[str, str], dict[str, Any]]:
    """Clause 3 and 12: dependency counts and examples per module pair, production code only."""
    pairs: dict[tuple[str, str], dict[str, Any]] = {}
    examples: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for edge in edges:
        if role_for(edge["source_file"], roles, prefix)[0] != PRODUCTION or \
                role_for(edge["target_file"], roles, prefix)[0] != PRODUCTION:
            continue
        source, source_layer = module_of(edge["source_file"], modules, prefix, apps)
        target, target_layer = module_of(edge["target_file"], modules, prefix, apps)
        if source == target:
            continue
        key = (source, target)
        row = pairs.setdefault(key, {"from": source, "to": target, "from_layer": source_layer,
                                     "to_layer": target_layer, "count": 0})
        row["count"] += 1
        examples[key].add((edge.get("source") or edge["source_file"], edge.get("target") or edge["target_file"]))
    for key, row in pairs.items():
        row["examples"] = [{"source": s, "target": t} for s, t in sorted(examples[key])[:MAX_EXAMPLES]]
    return pairs


def diff(base: dict[tuple[str, str], dict[str, Any]], candidate: dict[tuple[str, str], dict[str, Any]]) -> dict[str, Any]:
    """Clauses 4-5: module pairs only the candidate has, and only the base has."""
    added = [candidate[key] for key in sorted(set(candidate) - set(base))]
    removed = [base[key] for key in sorted(set(base) - set(candidate))]
    return {"added": added[:MAX_LISTED], "removed": removed[:MAX_LISTED],
            "counts": {"added": len(added), "removed": len(removed), "unchanged": len(set(base) & set(candidate))},
            "truncated": len(added) > MAX_LISTED or len(removed) > MAX_LISTED}


def _slug(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-")[:28] or "x"


def suggest_rules(base: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    """Gap handling clause 7: ``forbid`` rules that keep the base revision's dependency direction.

    Works on layers when both ends of an edge have one, else on modules. When the base depends from A
    on B at least ``MIN_SUGGESTION_EDGES`` times and never from B on A, it proposes forbidding B → A.
    Suggestions are proposals for a person to save; nothing evaluates them (clause 8).
    """
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for row in base.values():
        layered = bool(row.get("from_layer") and row.get("to_layer"))
        source, target = (row["from_layer"], row["to_layer"]) if layered else (row["from"], row["to"])
        if source != target:
            counts[(source, target)] += row.get("count", 0)
    out = []
    for (source, target), count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        if count < MIN_SUGGESTION_EDGES or (target, source) in counts:
            continue
        out.append({"rule_id": f"keep-{_slug(source)}-over-{_slug(target)}"[:64], "from": target, "to": source,
                    "kind": "forbid", "severity": "warning",
                    "message": f"{target} must not depend on {source}; today only {source} depends on {target}.",
                    "basis": {"direction_kept": f"{source} → {target}", "base_edges": count}})
        if len(out) >= MAX_SUGGESTIONS:
            break
    return out


def _graph_edges(project_id: str, row: dict[str, Any]) -> list[dict[str, Any]] | None:
    from inspection.graph import InspectionGraph
    from inspection.impact_service import ImpactUnavailable, _collection

    try:
        return InspectionGraph().dependency_edges(_collection(project_id, row))
    except ImpactUnavailable:
        return None


def _references_gap(row: dict[str, Any]) -> str | None:
    from telemetry.registry import default_registry

    return default_registry().references_gap(row["revision_id"])


# A revision with a language server's edges and one without always differ, whatever changed in the source.
_GAPS = {"pending": "References of the {side} revision are still being found in the background. Run the check again "
                    "when its index is complete.",
         "failed": "References of the {side} revision could not be found. They are tried again in the background.",
         "stopped": "Finding references of the {side} revision was stopped. Re-index it to compare its dependencies."}


def structure(project_id: str, base_row: dict[str, Any], candidate_row: dict[str, Any], *, modules: list[Any],
              roles: list[Any], prefix: str, rules: list[dict[str, Any]], apps: Iterable[str] = (),
              edges: Callable[[str, dict[str, Any]], list[dict[str, Any]] | None] = _graph_edges,
              references_gap: Callable[[dict[str, Any]], str | None] = _references_gap) -> dict[str, Any]:
    """The report's ``module_edges`` and ``boundary_findings``, or ``unavailable`` with the reason (F1)."""
    from regression.boundaries import evaluate

    for side, row in (("candidate", candidate_row), ("base", base_row)):
        gap = references_gap(row)
        if gap:
            return {"state": "unavailable", "reason": _GAPS[gap].format(side=side)}
    before, after = edges(project_id, base_row), edges(project_id, candidate_row)
    if before is None or after is None:
        side = "base" if before is None else "candidate"
        return {"state": "unavailable", "reason": f"The {side} revision's dependency graph could not be read."}
    base_pairs = module_edges(before, modules, roles, prefix, apps)
    candidate_pairs = module_edges(after, modules, roles, prefix, apps)
    return {"state": "done", "module_edges": diff(base_pairs, candidate_pairs),
            "boundary_findings": evaluate(rules, list(candidate_pairs.values()), set(base_pairs)),
            "rules": [{"rule_id": r["rule_id"], "version": r["version"]} for r in rules],
            "suggestions": [] if rules else suggest_rules(base_pairs)}
