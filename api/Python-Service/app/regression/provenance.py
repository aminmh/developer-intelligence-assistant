"""What a regression report was computed from (@.archcore/regression/agent-change-verification.spec.md 17-19).

Every saved report records its base and candidate (commit SHA or working-tree signature), the rule
packs and engine that scanned them, the models that judged equivalence, the framework plugins that
provided capabilities, the knowledge records cited and the verdict policy. A value the check could
not learn is written as ``unknown``, never left out, so two reports can always be compared field by
field. ``fingerprint`` hashes everything but the time, so equal inputs give an equal fingerprint.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

PROVENANCE_VERSION = "1"
UNKNOWN = "unknown"


def revision_side(project_id: str, row: dict[str, Any] | None) -> dict[str, Any]:
    from telemetry.snapshot import runtime_reference

    if not row:
        return {"revision_id": UNKNOWN, "kind": UNKNOWN, "commit_sha": UNKNOWN}
    working_tree = row.get("source_kind") == "working_tree" or row.get("dirty") is True
    side = {"revision_id": row.get("revision_id") or UNKNOWN, "kind": "working_tree" if working_tree else "commit"}
    if working_tree:
        side["tree_signature"] = runtime_reference(project_id, row) or UNKNOWN
        side["base_commit_sha"] = row.get("base_commit_sha") or row.get("commit_sha") or UNKNOWN
    else:
        side["commit_sha"] = row.get("commit_sha") or UNKNOWN
    return side


def _rules(report: dict[str, Any]) -> dict[str, Any]:
    scan = report.get("static_rule_changes")
    if not isinstance(scan, dict):
        return {"state": UNKNOWN}
    if scan.get("state") != "done":
        return {"state": scan.get("state") or UNKNOWN, "reason": scan.get("reason") or UNKNOWN}
    return {"state": "done", "engine": scan.get("engine") or UNKNOWN, "builtin_rules": scan.get("builtin_rules") or UNKNOWN,
            "packs": sorted(({"rule_id": p.get("rule_id") or UNKNOWN, "content_hash": p.get("content_hash") or UNKNOWN}
                             for p in scan.get("rule_packs") or []), key=lambda p: p["rule_id"])}


def _models(report: dict[str, Any]) -> list[str]:
    seen = {f"{e.get('provider') or UNKNOWN}:{e.get('model') or UNKNOWN}"
            for row in report.get("symbols", []) for e in row.get("evidence", [])
            if e.get("kind") == "equivalence" and e.get("label")}
    return sorted(seen)


def _equivalence_models(report: dict[str, Any]) -> list[str]:
    """Models that judged; ``none`` when a review ran but judged nothing; ``unknown`` when none ran."""
    if not report.get("review"):
        return [UNKNOWN]
    return _models(report) or ["none"]


def _plugins(collections: dict[Any, Any]) -> dict[str, Any]:
    if not collections:
        return {"detected": UNKNOWN, "providers": {}}
    detected: set[str] = set()
    providers: dict[str, list[str]] = {}
    for capability, collection in collections.items():
        detected.update(getattr(collection, "detected", []) or [])
        name = getattr(capability, "value", str(capability))
        providers[name] = sorted(getattr(collection, "providers", []) or [])
    return {"detected": sorted(detected), "providers": dict(sorted(providers.items()))}


def _knowledge(report: dict[str, Any]) -> list[dict[str, Any]]:
    records = []
    for package in report.get("package_changes") or []:
        for note in ((package.get("notes") or {}).get("excerpts") or []):
            records.append({"package": package.get("name") or UNKNOWN, "provider": note.get("provider") or UNKNOWN,
                            "version_or_ref": note.get("version_or_ref") or UNKNOWN,
                            "source": note.get("path_or_url") or UNKNOWN})
    return sorted(records, key=lambda r: (r["package"], r["provider"], r["source"]))


def fingerprint(provenance: dict[str, Any]) -> str:
    stable = {key: value for key, value in provenance.items() if key not in ("created_at", "fingerprint")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build(project_id: str, report: dict[str, Any], base_row: dict[str, Any] | None,
          candidate_row: dict[str, Any] | None, collections: dict[Any, Any] | None) -> dict[str, Any]:
    """Clauses 17-18: the provenance block saved with a finished report."""
    from regression.findings import POLICY_VERSION

    impact = report.get("impact") or {}
    provenance = {
        "version": PROVENANCE_VERSION,
        "base": revision_side(project_id, base_row),
        "candidate": revision_side(project_id, candidate_row),
        "policy_version": POLICY_VERSION,
        "rules": _rules(report),
        "analyzers": {"impact": {"coverage": report.get("coverage") or UNKNOWN,
                                 "reasons": sorted(impact.get("coverage_reasons") or [])},
                      "equivalence_models": _equivalence_models(report)},
        "plugins": _plugins(collections or {}),
        "knowledge": _knowledge(report),
        "boundary_rules": sorted(report.get("boundary_rules") or [], key=lambda r: r["rule_id"]),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    provenance["fingerprint"] = fingerprint(provenance)
    return provenance
