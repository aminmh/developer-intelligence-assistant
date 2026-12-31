"""Coverage map, route verdicts, partial evidence, tier and baseline checklist.

Contract: @.archcore/regression/regression-check.spec.md clauses 6-9. Reads only normalized
records (impact rows, ``TestRecord``, ``RunHintRecord``, capability coverage) and plain project
files; never names a language or framework.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from regression.model import (CHANGED_EXPECTED, NOT_COVERED, SUSPECTED_REGRESSION, TIER_REPLAY, TIER_STATIC,
                              TIER_TELEMETRY, UNCHANGED)

# Worst first: a route takes the worst verdict among the changed symbols it depends on.
_SEVERITY = {SUSPECTED_REGRESSION: 0, NOT_COVERED: 1, CHANGED_EXPECTED: 2, UNCHANGED: 3}
NO_DYNAMIC_EVIDENCE = "no test, runtime span or replay result"

# What each capability gap takes away from the report (clause 7).
AFFECTS = {
    "route_analysis": "routes handled by changed code may be missing",
    "test_conventions": "tests that reach changed routes are not counted as coverage",
    "run_hints": "the baseline checklist has no framework-specific steps",
    "code_roles": "test and migration code cannot be told apart, so every changed symbol counts as production",
    "module_boundaries": "modules fall back to folder names, so rules that name layers cannot match",
}

# Plain files any project may have; read as data for the baseline checklist (clause 9).
NEUTRAL_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", ".env.example",
                 "Dockerfile", "package.json", "composer.json", "pyproject.toml", "requirements.txt", "go.mod",
                 "pom.xml", "build.gradle", "Gemfile", "Procfile")


def _worst(verdicts: list[str | None]) -> str:
    known = [v if v in _SEVERITY else NOT_COVERED for v in verdicts]
    return min(known, key=_SEVERITY.__getitem__) if known else NOT_COVERED


def _changed_ends(fqn: str, changed: set[str], impacted: list[dict[str, Any]]) -> set[str]:
    """Changed symbols ``fqn`` depends on: itself when changed, else the end of each via path."""
    if fqn in changed:
        return {fqn}
    return {row["via"][-1] for row in impacted if row.get("fqn") == fqn and row.get("via")
            and row["via"][-1] in changed}


def _tested_fqns(report: dict[str, Any]) -> set[str]:
    """Changed symbols a test reaches through the graph (impact stops its walk at tests)."""
    return {row["via"][-1] for row in report.get("impacted", []) if row.get("test") and row.get("via")}


def _test_reaches(route: dict[str, Any], tests: list[Any]) -> bool:
    from agent.core.evidence import reaches

    handler_class = (route.get("fqn") or "").split("::", 1)[0].lstrip("\\")
    for record in tests:
        for reference in getattr(record, "references", ()) or ():
            if reference.startswith("/") and reaches(route.get("path", ""), reference):
                return True
            if handler_class and reference.lstrip("\\") == handler_class:
                return True
    return False


def apply_coverage(report: dict[str, Any], *, tests: list[Any] | None = None,
                   replayed: set[str] | None = None, tests_of: Callable[[dict[str, Any]], list[Any]] | None = None) -> None:
    """Clause 6: route verdicts from their changed symbols, and the uncovered list.

    ``tests_of`` gives the tests that count for a route: with several applications, its own one's.

    ``replayed`` holds "METHOD template" keys of routes a replay compared. ``tests`` is None when the
    static evidence is not read again (a replay merge): each route then keeps its static coverage.
    """
    from regression.probes import _method

    recompute = tests is not None
    tests = tests or []
    replayed = replayed or set()
    from regression.roles import production_symbols

    symbols = production_symbols(report)  # triage clause 3: other roles get no verdict or uncovered entry
    by_fqn = {row["fqn"]: row for row in symbols}
    changed = set(by_fqn)
    impacted = report.get("impacted", [])
    tested = _tested_fqns(report)
    uncovered: list[dict[str, Any]] = []
    covered_symbols: set[str] = set()
    for route in report.get("routes", []):
        ends = _changed_ends(route.get("fqn", ""), changed, impacted)
        route["depends_on"] = sorted(ends)
        if route.get("verdict") is None:
            route["verdict"] = _worst([by_fqn[fqn].get("verdict") for fqn in ends])
        if recompute or "static_coverage" not in route:
            static = (["runtime"] if route.get("source") == "runtime" else []) + (
                ["test"] if _test_reaches(route, tests_of(route) if tests_of else tests) or ends & tested else [])
            route["static_coverage"] = static
        dynamic = list(route["static_coverage"])
        if f"{_method(route.get('method'))} {route.get('path', '')}" in replayed:
            dynamic.append("replay")
        route["coverage"] = dynamic
        if dynamic:
            covered_symbols |= ends
        else:
            uncovered.append({"kind": "route", "name": f"{route.get('method', '')} {route.get('path', '')}".strip(),
                              "path": route.get("handler_path", ""), "line": route.get("handler_line"),
                              "verdict": NOT_COVERED, "reason": NO_DYNAMIC_EVIDENCE})
    for row in symbols:
        if row.get("verdict") is None:
            row["verdict"] = NOT_COVERED
        dynamic = sorted({"test"} if row["fqn"] in tested else set()) + (
            ["route"] if row["fqn"] in covered_symbols else [])
        row["coverage"] = dynamic
        if not dynamic and row.get("change") != "removed":
            uncovered.append({"kind": "symbol", "name": row["fqn"], "path": row.get("path", ""),
                              "line": row.get("line"), "verdict": NOT_COVERED, "reason": NO_DYNAMIC_EVIDENCE})
    report["uncovered"] = uncovered


def partial_from(collections: dict[Any, Any]) -> list[dict[str, Any]]:
    """Clause 7: one row per capability not fully provided, naming what it takes away."""
    rows = []
    for capability, collection in sorted(collections.items(), key=lambda item: getattr(item[0], "value", str(item[0]))):
        coverage = collection.coverage()
        if coverage["status"] == "complete":
            continue
        name = coverage["capability"]
        reasons = [gap.get("reason", "") for gap in coverage.get("gaps") or []]
        if not coverage.get("detected_frameworks"):
            reasons.append("No framework plugin was detected for this revision.")
        providers = coverage.get("providers") or []
        # Partly provided: say who provided it, rather than claim the evidence is missing.
        affects = (f"provided by {', '.join(providers)}; other detected frameworks add nothing" if providers
                   else AFFECTS.get(name, "related evidence is incomplete"))
        rows.append({"capability": name, "status": coverage["status"], "affects": affects, "reasons": reasons})
    return rows


def _change_kind(old: str, new: str) -> str:
    from knowledge.model import parse_version

    before, after = parse_version(old), parse_version(new)
    if before is None or after is None:
        return "changed"
    if after < before:
        return "downgrade"
    return "major" if after[0] != before[0] else "minor" if after[1] != before[1] else "patch"


def package_changes(base: list[Any], candidate: list[Any]) -> list[dict[str, Any]]:
    """Packages whose locked version differs between the revisions, from ``INSTALLED_PACKAGES`` records."""
    before = {(r.ecosystem, r.name): r for r in base}
    after = {(r.ecosystem, r.name): r for r in candidate}
    rows = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old is not None and new is not None and old.version == new.version:
            continue
        change = "added" if old is None else "removed" if new is None else _change_kind(old.version, new.version)
        rows.append({"ecosystem": key[0], "name": key[1], "from": old.version if old else None,
                     "to": new.version if new else None, "change": change, "dev": (new or old).dev, "notes": None})
    return rows


def tier_for(report: dict[str, Any], *, replay_results: bool = False) -> str:
    """Clause 8: the evidence tier the check reached."""
    if replay_results and report.get("runtime_observed"):
        return TIER_TELEMETRY
    if replay_results:
        return TIER_REPLAY
    return TIER_STATIC


def _services(compose: str) -> list[str]:
    """Top-level service names of a compose file, read as text (no YAML execution)."""
    names, inside = [], False
    for line in compose.splitlines():
        if re.match(r"^services\s*:", line):
            inside = True
            continue
        if inside and re.match(r"^\S", line):
            break
        match = re.match(r"^ {2}([A-Za-z0-9_.-]+)\s*:", line) if inside else None
        if match:
            names.append(match.group(1))
    return names


def baseline_checklist(files: dict[str, str], hints: list[Any] | None = None) -> list[dict[str, Any]]:
    """Clause 9: steps to start a version, from plugin run hints and plain project files."""
    items: list[dict[str, Any]] = []
    for hint in hints or []:
        items.append({"kind": hint.kind, "name": hint.name, "detail": hint.detail, "file": hint.file,
                      "line": hint.line, "source": hint.framework})
    seen = {(item["kind"], item["name"]) for item in items}

    def add(kind: str, name: str, detail: str, file: str, line: int | None = None) -> None:
        if (kind, name) not in seen:
            seen.add((kind, name))
            items.append({"kind": kind, "name": name, "detail": detail, "file": file, "line": line,
                          "source": "project files"})

    for name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        if name in files:
            add("command", "docker compose up", "Start the services this compose file defines.", name)
            for service in _services(files[name]):
                add("service", service, "Service defined in the compose file.", name)
            break
    if "Dockerfile" in files:
        for number, line in enumerate(files["Dockerfile"].splitlines(), start=1):
            match = re.match(r"^\s*EXPOSE\s+(\d+)", line, re.I)
            if match:
                add("port", match.group(1), "Port the container exposes.", "Dockerfile", number)
    if ".env.example" in files:
        for number, line in enumerate(files[".env.example"].splitlines(), start=1):
            key = line.split("=", 1)[0].strip()
            if re.fullmatch(r"[A-Z][A-Z0-9_]*", key) and "=" in line and not line.split("=", 1)[1].strip():
                add("env", key, "Empty in .env.example; set it before starting.", ".env.example", number)
    manifests = [name for name in NEUTRAL_FILES if name in files and name not in (".env.example", "Dockerfile")
                 and not name.startswith(("docker-compose", "compose"))]
    for name in manifests:
        add("note", name, "Install dependencies declared here.", name)
    add("note", "same data", "Start base and candidate with the same database contents so responses compare.", "")
    return items
