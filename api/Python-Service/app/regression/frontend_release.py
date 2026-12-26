"""Front-end facts that change between a deployed commit and a release candidate.

Spec: @.archcore/frontend-assist/frontend-release-checks.spec.md

Compares two UI maps, the tool reports CI uploaded for both commits, and their front-end checks: bundle growth,
environment variables, routes and their guards, newly vulnerable packages, and newly used deprecated APIs. A fact
that needs a report or a check a commit lacks is listed under `not_measured`, never read as no change.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from projects.ui_source.frontend_reports import growth_between

MAX_ROWS = 50


def _routes(ui_map: dict[str, Any]) -> dict[str, set[str]]:
    guards: dict[str, set[str]] = {}
    for route in ui_map.get("routes") or []:
        guards.setdefault(route["path"], set()).update(route.get("guards") or [])
    return guards


def frontend_release_facts(base_map: dict[str, Any], head_map: dict[str, Any], base_reports: dict[str, Any],
                           head_reports: dict[str, Any], base_checks: dict[str, Any] | None,
                           head_checks: dict[str, Any] | None) -> dict[str, Any]:
    """The front-end release facts of a candidate against its base."""
    not_measured: list[str] = []
    facts: dict[str, Any] = {"available": True}

    base_bundle, head_bundle = base_reports.get("bundle"), head_reports.get("bundle")
    for label, report in (("base", base_bundle), ("candidate", head_bundle)):
        if report is None:
            not_measured.append(f"bundle: {label}")
    facts["bundle"] = growth_between(base_bundle["rows"], head_bundle["rows"]) if base_bundle and head_bundle \
        else {"measured": False}

    base_vars = {item["name"] for item in base_map.get("env_vars") or []}
    head_vars = {item["name"] for item in head_map.get("env_vars") or []}
    facts["env_vars"] = {"added": sorted(head_vars - base_vars), "removed": sorted(base_vars - head_vars)}

    base_routes, head_routes = _routes(base_map), _routes(head_map)
    facts["routes"] = {
        "added": sorted(head_routes.keys() - base_routes.keys())[:MAX_ROWS],
        "removed": sorted(base_routes.keys() - head_routes.keys())[:MAX_ROWS],
        "guards_changed": [{"path": path, "base": sorted(base_routes[path]), "head": sorted(head_routes[path])}
                           for path in sorted(base_routes.keys() & head_routes.keys())
                           if base_routes[path] != head_routes[path]][:MAX_ROWS]}

    base_audit, head_audit = base_reports.get("npm-audit"), head_reports.get("npm-audit")
    for label, report in (("base", base_audit), ("candidate", head_audit)):
        if report is None:
            not_measured.append(f"npm-audit: {label}")
    if base_audit and head_audit:
        known = {(row["package"], row["severity"]) for row in base_audit["rows"]}
        facts["vulnerabilities"] = {"measured": True, "new": [
            {key: row[key] for key in ("package", "severity", "title", "range", "fix_available")}
            for row in head_audit["rows"] if (row["package"], row["severity"]) not in known][:MAX_ROWS]}
    else:
        facts["vulnerabilities"] = {"measured": False}

    for label, checks in (("base", base_checks), ("candidate", head_checks)):
        if checks is None:
            not_measured.append(f"deprecated: {label}")
    if base_checks is not None and head_checks is not None:
        def deprecated(checks: dict[str, Any]) -> list[dict[str, Any]]:
            return [f for f in checks.get("findings") or [] if str(f.get("rule", "")).startswith("deprecated/")]
        before = Counter((f["rule"], f["file"]) for f in deprecated(base_checks))
        seen: Counter = Counter()
        new = []
        for finding in deprecated(head_checks):
            key = (finding["rule"], finding["file"])
            seen[key] += 1
            if seen[key] > before[key]:                          # more uses of it in this file than the base had
                new.append({key_: finding[key_] for key_ in ("rule", "file", "line", "message")})
        facts["deprecated"] = {"measured": True, "new": new[:MAX_ROWS]}
    else:
        facts["deprecated"] = {"measured": False}
    facts["not_measured"] = not_measured
    return facts
