"""Rank every route of a revision for an upgrade baseline (@.archcore/regression/upgrade-baseline.spec.md 2-8, F2).

A route scores higher when it reaches code that uses a package the developer will upgrade (3), when
no test or runtime traffic covers it (2), and by its share of recent traffic (up to 1) [assumption: weights].
Every point comes with its reason, so the developer sees why a route is on the list. A missing signal
(no telemetry, no test conventions, no package usage) never stops the ranking; it is recorded instead.
"""

from __future__ import annotations

from typing import Any, Callable

PRESELECT = 50  # [assumption] spec clause 8
MAX_ROUTES = 200  # the probe limit per baseline (spec F4)
MAX_SEEDS = 50  # as inspection.impact_service.MAX_SYMBOLS
W_PACKAGE, W_UNTESTED, W_TRAFFIC = 3.0, 2.0, 1.0


def route_key(method: Any, path: Any) -> tuple[str, str]:
    """``(METHOD, /path/{})``: case, leading slash and placeholder names do not matter."""
    from projects.api_paths import path_key  # the same normalization runtime span matching uses

    return str(method or "ANY").upper(), path_key(path)


def handler_fqn(route: dict[str, Any]) -> str | None:
    from inspection.impact import _action_fqn

    return route.get("fqn") or _action_fqn(route.get("action") or "")


def _lookup(index: dict[tuple[str, str], Any], method: Any, path: Any) -> Any:
    method_key, path_key = route_key(method, path)
    return index.get((method_key, path_key)) or index.get(("ANY", path_key))


def rank(routes: list[dict[str, Any]], *, tests: list[Any] | None, traffic: list[dict[str, Any]] | None,
         package_routes: dict[tuple[str, str], set[str]] | None, preselect: int = PRESELECT) -> list[dict[str, Any]]:
    """Clauses 3-8: every route with its score, reasons and preselection, highest score first.

    ``tests`` is None when test conventions are unknown, ``traffic`` None when telemetry is unavailable,
    ``package_routes`` None when no packages were chosen or usage is unknown; each then adds nothing.
    """
    from regression.coverage import _test_reaches

    by_route: dict[tuple[str, str], dict[str, Any]] = {}
    for row in traffic or []:
        key = route_key(row.get("method"), row.get("route"))
        seen = by_route.setdefault(key, {"requests": 0, "p95_ms": None, "failures": 0})
        seen["requests"] += int(row.get("requests") or 0)
        seen["failures"] += int(row.get("failures") or 0)
        seen["p95_ms"] = max(filter(None, [seen["p95_ms"], row.get("p95_ms")]), default=None)
    busiest = max((row["requests"] for row in by_route.values()), default=0)
    ranked = []
    for route in routes:
        method, path = str(route.get("method") or "ANY").upper(), str(route.get("path") or "")
        fqn = handler_fqn(route)
        seen = _lookup(by_route, method, path) or {"requests": 0, "p95_ms": None, "failures": 0}
        packages = sorted(_lookup(package_routes or {}, method, path) or [])
        coverage = (["test"] if tests and _test_reaches({"path": path, "fqn": fqn}, tests) else []) + \
            (["runtime"] if seen["requests"] else [])
        score, reasons = 0.0, []
        if packages:
            score += W_PACKAGE
            reasons.append({"reason": "reaches_package", "detail": f"Reaches code using {', '.join(packages)}."})
        if not coverage:
            score += W_UNTESTED
            reasons.append({"reason": "untested", "detail": "No test or runtime traffic covers this route."})
        if busiest and seen["requests"]:
            share = seen["requests"] / busiest
            score += W_TRAFFIC * share
            reasons.append({"reason": "traffic", "detail": f"{seen['requests']} recent requests."})
        ranked.append({"method": method, "path": path, "handler": fqn, "file": route.get("file"),
                       "line": route.get("line"), "score": round(score, 3), "reasons": reasons,
                       "requests": seen["requests"], "p95_ms": seen["p95_ms"], "failures": seen["failures"],
                       "coverage": coverage, "packages": packages})
    ranked.sort(key=lambda row: (-row["score"], -row["requests"], row["path"], row["method"]))
    for index, row in enumerate(ranked):
        row["selected"] = index < preselect
    return ranked


# --- collecting the signals for one revision -----------------------------------------------------------

def _routes(project_id: str, revision_id: str) -> list[dict[str, Any]]:
    from projects.backend_routes import routes_for_revision

    return list(routes_for_revision(project_id, revision_id).get("routes") or [])


def _traffic(project_id: str, revision_id: str) -> dict[str, Any]:
    from modules.registry import why_off

    if off := why_off("runtime"):
        return {"available": False, "reason": off}
    from telemetry.runtime import ClickHouseRuntime

    return ClickHouseRuntime().summary(project_id, revision_id, set())


def _evidence(project_id: str, revision_id: str) -> dict[Any, Any]:
    import io
    import zipfile

    from agent.core.capability import Capability
    from agent.core.evidence import archive_context, collect_capabilities
    from inspection.revisions import load_revision

    archive = load_revision(project_id, revision_id).archive_loader()
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        names = [info.filename for info in bundle.infolist() if not info.is_dir()]
    with archive_context(archive, names) as context:
        return collect_capabilities(context, {Capability.TEST_CONVENTIONS, Capability.INSTALLED_PACKAGES,
                                              Capability.PACKAGE_USAGE})


def _impact(project_id: str, revision_id: str, args: dict[str, Any]) -> dict[str, Any]:
    from inspection.impact_service import run_impact

    return run_impact(project_id, revision_id, args)


def _signal(collection: Any, name: str) -> str:
    if collection is None:
        return f"{name} could not be read for this revision"
    status = getattr(collection, "status", "unavailable")
    if status == "unavailable":
        reasons = [gap.get("reason", "") for gap in getattr(collection, "gaps", []) or []]
        return "; ".join(r for r in reasons if r) or f"no detected framework provides {name}"
    return "available"


def collect(project_id: str, revision_id: str, packages: list[str], *,
            routes: Callable[[str, str], list[dict[str, Any]]] = _routes,
            traffic: Callable[[str, str], dict[str, Any]] = _traffic,
            evidence: Callable[[str, str], dict[Any, Any]] = _evidence,
            impact: Callable[[str, str, dict[str, Any]], dict[str, Any]] = _impact,
            preselect: int = PRESELECT) -> dict[str, Any]:
    """The ranked routes of one revision for the chosen packages, and the state of each signal."""
    from agent.core.capability import Capability

    from regression.service import RegressionRequestError

    all_routes = routes(project_id, revision_id)
    try:
        collections = evidence(project_id, revision_id)
    except Exception:  # noqa: BLE001 — ranking stands on the other signals; the gap is recorded
        collections = {}
    tests_collection = collections.get(Capability.TEST_CONVENTIONS)
    installed = {p.name for p in getattr(collections.get(Capability.INSTALLED_PACKAGES), "records", []) or []}
    if packages and installed:
        missing = sorted(set(packages) - installed)
        if missing:  # failure clause 3
            raise RegressionRequestError(f"Not installed in this revision: {', '.join(missing)}.")
    signals = {"coverage": _signal(tests_collection, "test conventions")}

    try:
        runtime = traffic(project_id, revision_id)
    except Exception:  # noqa: BLE001
        runtime = {"available": False, "reason": "Runtime telemetry could not be read."}
    signals["traffic"] = "available" if runtime.get("available") else (runtime.get("reason") or "unavailable")

    package_routes: dict[tuple[str, str], set[str]] | None = None
    if not packages:
        signals["package_usage"] = "no packages chosen"
    else:
        usage = collections.get(Capability.PACKAGE_USAGE)
        signals["package_usage"] = _signal(usage, "package usage")
        if signals["package_usage"] == "available":
            package_routes, signals["package_usage"] = _package_routes(
                project_id, revision_id, [u for u in usage.records if u.package in packages], impact)
    ranked = rank(all_routes, tests=getattr(tests_collection, "records", None),
                  traffic=runtime.get("routes") if runtime.get("available") else None,
                  package_routes=package_routes, preselect=preselect)
    return {"revision_id": revision_id, "packages": sorted(packages), "routes": ranked, "signals": signals,
            "total": len(ranked), "selected": sum(1 for r in ranked if r["selected"])}


def _package_routes(project_id: str, revision_id: str, usage: list[Any],
                    impact: Callable[[str, str, dict[str, Any]], dict[str, Any]]
                    ) -> tuple[dict[tuple[str, str], set[str]], str]:
    """Routes that reach each chosen package: the impact walk from the symbols that use it (clause 6)."""
    by_package: dict[str, list[str]] = {}
    for row in usage:
        by_package.setdefault(row.package, [])
        if row.symbol not in by_package[row.package]:
            by_package[row.package].append(row.symbol)
    found: dict[tuple[str, str], set[str]] = {}
    truncated = []
    for package, symbols in sorted(by_package.items()):
        if len(symbols) > MAX_SEEDS:
            truncated.append(package)
        try:
            report = impact(project_id, revision_id, {"symbols": symbols[:MAX_SEEDS]})
        except Exception:  # noqa: BLE001 — one package's walk failing leaves the others
            truncated.append(package)
            continue
        for route in report.get("routes") or []:
            found.setdefault(route_key(route.get("method"), route.get("path")), set()).add(package)
    state = "available" if not truncated else f"partial: usage of {', '.join(sorted(set(truncated)))} was cut short"
    return found, state
