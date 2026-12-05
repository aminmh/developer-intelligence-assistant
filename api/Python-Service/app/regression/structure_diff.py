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


def module_of(path: str, records: Iterable[Any], prefix: str = "") -> tuple[str, str]:
    """Clauses 1-2: ``(module, layer)`` of one file; the layer is empty for the fallback module."""
    relative = path[len(prefix):] if prefix and path.startswith(prefix) else path
    best = None
    for record in records:
        pattern = getattr(record, "pattern", "")
        if pattern and relative.startswith(pattern) and (best is None or len(pattern) > len(best.pattern)):
            best = record
    if best is not None:
        return best.module, best.layer
    folders = relative.split("/")[:-1]
    return ("/".join(folders[:2]) or "(root)"), ""


def module_edges(edges: list[dict[str, Any]], modules: list[Any], roles: list[Any],
                 prefix: str = "") -> dict[tuple[str, str], dict[str, Any]]:
    """Clause 3 and 12: dependency counts and examples per module pair, production code only."""
    pairs: dict[tuple[str, str], dict[str, Any]] = {}
    examples: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for edge in edges:
        if role_for(edge["source_file"], roles, prefix)[0] != PRODUCTION or \
                role_for(edge["target_file"], roles, prefix)[0] != PRODUCTION:
            continue
        source, source_layer = module_of(edge["source_file"], modules, prefix)
        target, target_layer = module_of(edge["target_file"], modules, prefix)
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


def _graph_edges(project_id: str, row: dict[str, Any]) -> list[dict[str, Any]] | None:
    from inspection.graph import InspectionGraph
    from inspection.impact_service import ImpactUnavailable, _collection

    try:
        return InspectionGraph().dependency_edges(_collection(project_id, row))
    except ImpactUnavailable:
        return None


def structure(project_id: str, base_row: dict[str, Any], candidate_row: dict[str, Any], *, modules: list[Any],
              roles: list[Any], prefix: str, rules: list[dict[str, Any]],
              edges: Callable[[str, dict[str, Any]], list[dict[str, Any]] | None] = _graph_edges) -> dict[str, Any]:
    """The report's ``module_edges`` and ``boundary_findings``, or ``unavailable`` with the reason (F1)."""
    from regression.boundaries import evaluate

    before, after = edges(project_id, base_row), edges(project_id, candidate_row)
    if before is None or after is None:
        side = "base" if before is None else "candidate"
        return {"state": "unavailable", "reason": f"The {side} revision's dependency graph could not be read."}
    base_pairs = module_edges(before, modules, roles, prefix)
    candidate_pairs = module_edges(after, modules, roles, prefix)
    return {"state": "done", "module_edges": diff(base_pairs, candidate_pairs),
            "boundary_findings": evaluate(rules, list(candidate_pairs.values()), set(base_pairs)),
            "rules": [{"rule_id": r["rule_id"], "version": r["version"]} for r in rules]}
