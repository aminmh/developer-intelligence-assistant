"""Where to test first: routes, pages and files ranked by risk and missing tests.

Spec: @.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md (clauses 1-6). Four factors, each scaled to
0..1 against the project's own maximum:

- churn: commits that touched the handler's file in the stored Git history;
- complexity: cyclomatic complexity of the handler function (or the file's most complex function);
- errors: Sentry events whose in-app frames point at the handler's file (log-scaled);
- untested: no test of the project reaches the route.

``risk`` is the weighted mean of the factors that are available (a missing factor is left out and named, never
counted as zero). ``priority`` is risk, cut to a third for routes a test already reaches. Every row carries its
reasons in words, so the developer can disagree with a rank.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from bootstrap.churn import FileChurn
from bootstrap.complexity import FileComplexity

WEIGHTS = {"churn": 0.4, "complexity": 0.3, "errors": 0.3}
CONSUMER_WEIGHT = 0.3        # front-end components and pages calling a route (spec agent-written-test-checks#41)
TESTED_FACTOR = 1 / 3
MAX_ROWS = 200
MAX_FILE_ROWS = 30
SOURCE_SUFFIXES = (".php", ".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".vue")
_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec|specs|e2e|cypress|fixtures|migrations|seeds|seeders|database|"
                        r"vendor|node_modules|config)(/|$)|(\.|_)(test|spec)\.|^test_|/test_", re.IGNORECASE)


@dataclass
class Evidence:
    """What the ranking reads; any part can be missing and is then named in ``notes``."""

    files: set[str]
    routes: list[Any]                       # RouteRecord
    pages: list[Any]                        # PageRecord
    tests: list[Any]                        # TestRecord
    complexity: dict[str, FileComplexity]
    churn: dict[str, FileChurn] | None      # None: no Git history for this revision
    errors: dict[str, dict[str, int]] | None  # file → {"issues", "events"}; None: Sentry not connected
    history: dict[str, Any] | None = None   # {"commits", "since", "shallow"}
    consumers: list[dict[str, Any]] | None = None   # testguard.crossapp.consumer_views; None: no front end linked


def handler_file(record: Any, files: set[str]) -> tuple[str, str | None]:
    """(file that holds the handler, function name) for a route; the route's own file when unresolved.

    Handlers name a class or module path: ``App\\Http\\Controllers\\UserController@show`` (Laravel),
    ``App\\Controller\\UserController::show`` (Symfony), ``app\\views\\detail`` (Python), ``UsersController::find``
    (NestJS), ``app/api/orders/route.ts::GET`` (Next.js). Trailing parts of the path are matched against
    the revision's files, case-insensitively for the first folder (``App`` is ``app/`` in PSR-4 projects).
    """
    handler = getattr(record, "handler", None) or ""
    function = None
    owner = handler
    for separator in ("::", "@"):
        if separator in owner:
            owner, function = owner.rsplit(separator, 1)
            break
    if owner in files:
        return owner, function
    parts = [p for p in re.split(r"[\\/]", owner) if p]
    by_stem: dict[str, list[str]] = {}
    for path in files:
        if path.endswith(SOURCE_SUFFIXES):
            by_stem.setdefault(path.rsplit(".", 1)[0].lower(), []).append(path)
    for drop_last in (False, True):
        names = parts[:-1] if drop_last else parts
        if drop_last and parts and function is None:
            function = parts[-1]     # a module-level function: app\views\detail → app/views.py, detail
        for start in range(len(names)):
            stem = "/".join(names[start:]).lower()
            matches = [path for key, paths in by_stem.items() if key == stem or key.endswith("/" + stem)
                       for path in paths] if stem else []
            if len(matches) == 1:
                return matches[0], function
            if matches:
                break
    return getattr(record, "file", "") or "", function


def _reaches(route_path: str, reference: str) -> bool:
    from agent.core.evidence import reaches

    return reference.startswith("/") and reaches(route_path, reference)


def names_file(reference: str, file: str) -> bool:
    """Whether what a test refers to (a file, a dotted Python name, a PHP class) is defined in ``file``."""
    if not file or not reference or reference.startswith("/"):
        return False
    if reference == file:
        return True
    parts = file.rsplit(".", 1)[0].split("/")
    if file.endswith(".php") and "/" not in reference:
        # PSR-4: the first namespace segment stands for a source folder, the rest mirrors the folders below it.
        name = reference.lstrip("\\").split("\\")
        below = name[1:]
        if parts == name or not below or parts[-len(below):] != below:
            return parts == name
        root = parts[:-len(below)]
        return not root or root[-1] == name[0] or root[-1][:1].islower()
    if file.endswith(".py") and "/" not in reference:
        # ``app.prices``, or a name in it: ``app.prices.total``, ``app.prices.Cart.total``.
        name = reference.split(".")
        package = parts[-1] == "__init__"
        module = parts[:-1] if package else parts
        if len(module) > 1 and name[-len(module):] == module:
            return True
        for taken in range(len(name), max(0, len(name) - (1 if package else 3)), -1):
            if module[-taken:] == name[:taken] and (taken > 1 or len(module) == 1 or module[:-1] == ["src"]):
                return True
    return False


def _tested(path: str, file: str, tests: list[Any]) -> list[str]:
    """Test files that reach a route by its path, or refer to its handler's file, module or class."""
    return list(dict.fromkeys(test.file for test in tests
                              if any(_reaches(path, reference) or names_file(reference, file) for reference in test.references)))


def _scale(value: float, top: float) -> float:
    return 0.0 if top <= 0 else min(1.0, value / top)


def _words_complexity(entry: FileComplexity | None, function: str | None) -> tuple[int, str | None]:
    if entry is None:
        return 0, None
    unit = entry.of(function)
    return (unit.complexity, unit.name) if unit else (entry.total, None)


def rank(evidence: Evidence) -> dict[str, Any]:
    notes: list[str] = []
    available = {"complexity": True, "churn": evidence.churn is not None, "errors": evidence.errors is not None}
    if evidence.churn is None:
        notes.append("No Git history is stored for this revision, so change frequency is left out. Sync the project "
                     "from Git to add it.")
    if evidence.errors is None:
        notes.append("Sentry is not connected for this project, so production errors are left out.")
    churn = evidence.churn or {}
    errors = evidence.errors or {}
    units: list[dict[str, Any]] = []
    for record in evidence.routes:
        file, function = handler_file(record, evidence.files)
        for method in record.methods:
            units.append({"kind": "route", "method": method, "path": record.path, "handler": record.handler,
                          "file": file, "function": function, "declared_in": f"{record.file}:{record.line}",
                          "framework": record.framework})
    for page in evidence.pages:
        units.append({"kind": "page", "method": "PAGE", "path": page.path, "handler": page.component,
                      "file": page.file, "function": page.component, "declared_in": f"{page.file}:{page.line}",
                      "framework": page.framework})
    seen: set[tuple[str, str]] = set()
    unique = []
    for unit in units:
        key = (unit["method"], unit["path"])
        if key not in seen:
            seen.add(key)
            unique.append(unit)
    units = unique
    for unit in units:
        unit["complexity"], unit["complex_unit"] = _words_complexity(evidence.complexity.get(unit["file"]), unit["function"])
        entry = churn.get(unit["file"])
        unit["commits"], unit["last_changed"] = (entry.commits, entry.last_changed) if entry else (0, None)
        found = errors.get(unit["file"]) or {}
        unit["issues"], unit["events"] = found.get("issues", 0), found.get("events", 0)
        unit["tested_by"] = _tested(unit["path"], unit["file"], evidence.tests) if unit["kind"] == "route" else []
        unit["consumers"] = _consumers(unit, evidence.consumers) if unit["kind"] == "route" else []
        unit["callers"] = sum(len(u["components"]) + len(u["pages"]) for u in unit["consumers"])
    tops = {"churn": max((u["commits"] for u in units), default=0),
            "complexity": max((u["complexity"] for u in units), default=0),
            "errors": max((math.log1p(u["events"]) for u in units), default=0),
            "consumers": max((u["callers"] for u in units), default=0)}
    weights = {name: weight for name, weight in WEIGHTS.items() if available[name]}
    if evidence.consumers:
        weights["consumers"] = CONSUMER_WEIGHT
    total_weight = sum(weights.values()) or 1
    for unit in units:
        factors = {"churn": _scale(unit["commits"], tops["churn"]),
                   "complexity": _scale(unit["complexity"], tops["complexity"]),
                   "errors": _scale(math.log1p(unit["events"]), tops["errors"]),
                   "consumers": _scale(unit["callers"], tops["consumers"])}
        risk = sum(factors[name] * weight for name, weight in weights.items()) / total_weight
        untested = not unit["tested_by"]
        unit["factors"] = {name: round(factors[name], 3) for name in weights}
        unit["risk"] = round(100 * risk)
        unit["priority"] = round(100 * risk * (1 if untested else TESTED_FACTOR))
        unit["reasons"] = _reasons(unit, evidence.history)
    units.sort(key=lambda u: (-u["priority"], -u["risk"], u["path"], u["method"]))
    for index, unit in enumerate(units, start=1):
        unit["rank"] = index
    handler_files = {u["file"] for u in units}
    files = _file_rows(evidence, handler_files, churn, errors, weights)
    return {"routes": [u for u in units if u["kind"] == "route"][:MAX_ROWS],
            "pages": [u for u in units if u["kind"] == "page"][:MAX_ROWS],
            "files": files, "factors": {name: name in weights for name in (*WEIGHTS, *(
                ("consumers",) if evidence.consumers is not None else ()))},
            "weights": weights, "history": evidence.history, "notes": notes,
            "counts": {"routes": sum(1 for u in units if u["kind"] == "route"),
                       "untested_routes": sum(1 for u in units if u["kind"] == "route" and not u["tested_by"]),
                       "pages": sum(1 for u in units if u["kind"] == "page")}}


def _reasons(unit: dict[str, Any], history: dict[str, Any] | None) -> list[str]:
    reasons = []
    if unit["commits"]:
        window = f" of the last {history['commits']} commits" if history and history.get("commits") else ""
        reasons.append(f"changed in {unit['commits']}{window} (last {unit['last_changed']})")
    if unit["complexity"]:
        where = f" in {unit['complex_unit']}" if unit["complex_unit"] else ""
        reasons.append(f"complexity {unit['complexity']}{where}")
    if unit["events"]:
        reasons.append(f"{unit['events']} Sentry event(s) in {unit['issues']} issue(s) point at {unit['file']}")
    if unit["kind"] == "route":
        reasons.append("no test reaches it" if not unit["tested_by"] else
                       f"reached by {len(unit['tested_by'])} test file(s), e.g. {unit['tested_by'][0]}")
    else:
        reasons.append("a page: test it in a browser")
    for usage in unit.get("consumers") or []:
        names = ", ".join(c["name"] for c in usage["components"][:3])
        reasons.append(f"called by {len(usage['components'])} component(s) and {len(usage['pages'])} page(s) in "
                       f"{usage['project_id']}" + (f", e.g. {names}" if names else ""))
        if usage["fields"]:
            more = len(usage["fields"]) - 8
            reasons.append(f"{usage['project_id']} reads {', '.join(usage['fields'][:8])}"
                           + (f" and {more} more" if more > 0 else ""))
    return reasons


def _consumers(unit: dict[str, Any], views: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not views:
        return []
    from testguard.crossapp import route_usage

    return [usage for view in views if (usage := route_usage(view, unit["method"], unit["path"]))]


def _file_rows(evidence: Evidence, handler_files: set[str], churn: dict[str, FileChurn],
               errors: dict[str, dict[str, int]], weights: dict[str, float]) -> list[dict[str, Any]]:
    """Risky source files that no route or page reaches (jobs, commands, services): candidates for symbol tests.

    Front ends call routes, so the consumer weight does not apply here (spec agent-written-test-checks#41).
    """
    weights = {name: weight for name, weight in weights.items() if name in WEIGHTS}
    total_weight = sum(weights.values())
    candidates = [path for path in evidence.files if path.endswith(SOURCE_SUFFIXES) and not _TEST_PATH.search(path)
                  and path not in handler_files]
    rows = []
    for path in candidates:
        entry = evidence.complexity.get(path)
        changed = churn.get(path)
        found = errors.get(path) or {}
        rows.append({"file": path, "complexity": entry.total if entry else 0,
                     "most_complex": (entry.of(None).name if entry and entry.of(None) else None),
                     "commits": changed.commits if changed else 0,
                     "last_changed": changed.last_changed if changed else None,
                     "events": found.get("events", 0)})
    tops = {"churn": max((r["commits"] for r in rows), default=0),
            "complexity": max((r["complexity"] for r in rows), default=0),
            "errors": max((math.log1p(r["events"]) for r in rows), default=0)}
    for row in rows:
        factors = {"churn": _scale(row["commits"], tops["churn"]), "complexity": _scale(row["complexity"], tops["complexity"]),
                   "errors": _scale(math.log1p(row["events"]), tops["errors"])}
        row["risk"] = round(100 * sum(factors[n] * w for n, w in weights.items()) / total_weight)
    rows = [row for row in rows if row["risk"] > 0]
    rows.sort(key=lambda r: (-r["risk"], r["file"]))
    return rows[:MAX_FILE_ROWS]


def errors_by_file(issues: list[dict[str, Any]], files: set[str]) -> dict[str, dict[str, int]]:
    """Sentry issues → {revision file: {"issues", "events"}} by the paths of their in-app frames."""
    lowered = {path.lower(): path for path in files}
    result: dict[str, dict[str, int]] = {}
    for issue in issues:
        hit: set[str] = set()
        for frame in issue.get("frames") or []:
            path = str(frame.get("path") or "").replace("\\", "/").lstrip("./").lower()
            if not path:
                continue
            parts = path.split("/")
            for start in range(len(parts)):
                candidate = "/".join(parts[start:])
                if candidate in lowered:
                    hit.add(lowered[candidate])
                    break
        for file in hit:
            row = result.setdefault(file, {"issues": 0, "events": 0})
            row["issues"] += 1
            row["events"] += int(issue.get("count") or 0)
    return result
